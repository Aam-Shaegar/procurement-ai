import hashlib
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import date
from typing import Protocol

from procurement.domain.catalog import Assortment, Category
from procurement.domain.imports import ImportCommand, Layout, Parsed
from procurement.domain.normalize import address, demand_lines, parse_offer, preview, validate_layout
from procurement.domain.types import Actor, Failure, Line, Offer, Pair, Phase, Role
from procurement.service.ports import ObjectStore, RequestRepository, Snapshot


@dataclass(frozen=True)
class Job:
    id: str
    actor: str
    processed: int
    attempt: int
    command: ImportCommand
    catalog: str


class Reader(Protocol):
    def read(self, data: bytes, name: str, sheet: str = "") -> dict[str, list[list[str]]]: ...


class Association(Protocol):
    def candidates(self, offer: Offer) -> tuple[Pair, ...]: ...


class ImportStore(RequestRepository, Protocol):
    def register_file(
        self, actor: Actor, digest: str, name: str, size: int, sheets: list[dict]
    ) -> dict: ...
    def file(self, file_id: str) -> dict: ...
    def assortment(self) -> Assortment: ...
    def import_profile(self, request_id: str) -> tuple[Category | None, date | None]: ...
    def template(self, supplier: str, category: str = "fasteners") -> dict | None: ...
    def queue_import(
        self, actor: Actor, command: ImportCommand, headers: list[str], template_version: int
    ) -> str: ...
    def claim_import(self) -> Job | None: ...
    def actor(self, login: str, mfa: bool = False) -> Actor: ...
    def checkpoint(self, job: Job, rows: list[Parsed], custom: bool = False) -> None: ...
    def complete_import(self, job: Job, current: Snapshot) -> None: ...
    def fail_job(self, key: str, attempt: int, error: Failure) -> None: ...
    def current(self, request_id: str) -> Snapshot: ...
    def identities(self, supplier: str) -> list[dict]: ...


class ImportDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[ImportStore]: ...


def suggested(store: ImportStore, saved: dict, category: str, demand: bool) -> dict:
    if category == "fasteners":
        return saved
    definition = store.assortment().get(category, active=False)
    sample = {page["sheet"]: page["sample"] for page in saved["preview"]}
    return {**saved, "preview": preview(sample, definition, demand)}


@dataclass(frozen=True)
class Imports:
    database: ImportDatabase
    objects: ObjectStore
    reader: Reader

    def upload(
        self, actor: Actor, name: str, data: bytes, category: str = "fasteners", demand: bool = False
    ) -> dict:
        actor.require(Role.BUYER, Role.OPERATOR)
        if not name or len(name) > 200 or any(c in name for c in "/\\\0"):
            raise Failure("Укажите имя файла без пути")
        digest = hashlib.sha256(data).hexdigest()
        sheets = preview(self.reader.read(data, name))
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            saved = store.register_file(actor, digest, name, len(data), sheets)
            result = suggested(store, saved, category, demand)
            self.objects.put(actor.org, digest, data)
            return result

    def metadata(
        self, actor: Actor, file_id: str, category: str = "fasteners", demand: bool = False
    ) -> dict:
        actor.require(Role.BUYER, Role.OPERATOR)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return suggested(store, store.file(file_id), category, demand)

    def contents(self, actor: Actor, file_id: str, sheet: str) -> list[list[str]]:
        actor.require(Role.BUYER, Role.OPERATOR)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            file = store.file(file_id)
        data = self.objects.get(actor.org, file["digest"])
        if hashlib.sha256(data).hexdigest() != file["digest"]:
            raise Failure("Не совпала контрольная сумма исходного файла", 409)
        return self.reader.read(data, file["original"], sheet)[sheet]

    def definition(self, actor: Actor, category: str) -> Category | None:
        actor.require(Role.BUYER)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.assortment().get(category)

    def demand(
        self, actor: Actor, file_id: str, layout: Layout, definition: Category | None = None
    ) -> tuple[Line, ...]:
        actor.require(Role.BUYER)
        return demand_lines(layout, self.contents(actor, file_id, layout.sheet), file_id, definition)

    def enqueue(self, actor: Actor, command: ImportCommand) -> str:
        actor.require(Role.BUYER, Role.OPERATOR)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            file = store.file(command.file_id)
            if file["digest"] != command.digest:
                raise Failure("Контрольная сумма изменилась", 409)
            page = next((s for s in file["preview"] if s["sheet"] == command.layout.sheet), None)
            if not page:
                raise Failure("Лист не найден")
            definition, pilot_date = store.import_profile(command.request_id)
            if pilot_date and command.terms.arrival < pilot_date:
                raise Failure("Дата поставки не может быть раньше даты сравнения цен")
            headers = validate_layout(command.layout, page["sample"], definition=definition)
            template = (
                None
                if pilot_date
                else store.template(
                    command.terms.supplier, definition.code if definition else "fasteners"
                )
            )
            if (
                template
                and (template["headers"] != headers or template["mapping"] != command.layout.mapping)
                and not command.accept_changes
            ):
                raise Failure(
                    "Изменилась структура прайса. Проверьте колонки",
                    409,
                    template=template,
                    headers=headers,
                )
            return store.queue_import(actor, command, headers, template["version"] if template else 0)


def editable(snapshot: Snapshot, supplier: str) -> None:
    if snapshot.phase in {Phase.EXPORTING, Phase.SENT, Phase.RECEIVED}:
        raise Failure("Заказ уже передан", 409)
    if supplier not in snapshot.revision.suppliers:
        raise Failure("Поставщик вне заявки", 403)


@dataclass(frozen=True)
class ImportWorker:
    imports: Imports
    index: Callable[[tuple[Line, ...], list[dict]], Association]
    chunk: int = 500

    def run(self, org: str) -> bool:
        with self.imports.database.transaction(org) as store:
            job = store.claim_import()
        if job is None:
            return False
        try:
            self.process(org, job)
        except Failure as error:
            with self.imports.database.transaction(org) as store:
                store.fail_job(job.id, job.attempt, error)
        return True

    def process(self, org: str, job: Job) -> None:
        command = job.command
        supplier = command.terms.supplier
        with self.imports.database.transaction(org) as store:
            actor = store.actor(job.actor)
            snapshot = store.current(command.request_id)
            editable(snapshot, supplier)
            definition = snapshot.revision.definition
            identities = (
                [] if definition or snapshot.revision.pilot_date else store.identities(supplier)
            )
        if snapshot.catalog != job.catalog:
            raise Failure("Изменился каталог. Повторите импорт", 409)
        layout = command.layout
        rows = self.imports.contents(actor, command.file_id, layout.sheet)
        validate_layout(layout, rows, definition=definition)
        search = self.index(snapshot.revision.lines, identities)
        for start in range(layout.header + job.processed, len(rows), self.chunk):
            batch = []
            for n, row in enumerate(rows[start : start + self.chunk], start + 1):
                parsed = parse_offer(
                    row, layout, command.terms, snapshot.revision.warehouse, job.id, n, definition
                )
                if parsed.offer:
                    pairs = search.candidates(parsed.offer)
                    if definition and not pairs:
                        key = "reference" if "reference" in layout.mapping else "sku"
                        index = layout.mapping[key]
                        issue = {
                            "sheet": layout.sheet,
                            "cell": address(index, n),
                            "field": key,
                            "value": row[index] if index < len(row) else "",
                            "message": "Нет такого кода в заявке"
                            if key == "reference"
                            else "Нет единственного совпадения свойств и единицы. Добавьте колонку «Код заказчика»",
                        }
                        parsed = replace(parsed, offer=None, issues=[*parsed.issues, issue])
                    else:
                        parsed = replace(
                            parsed, offer=pairs[0].offer if definition else parsed.offer, pairs=pairs
                        )
                batch.append(parsed)
            with self.imports.database.transaction(org) as store:
                store.check_actor(actor)
                store.checkpoint(job, batch, definition is not None)
        with self.imports.database.transaction(org) as store:
            store.check_actor(actor)
            current = store.current(command.request_id)
            editable(current, supplier)
            if current.catalog != job.catalog:
                raise Failure("Изменился каталог во время импорта", 409)
            store.complete_import(job, current)
