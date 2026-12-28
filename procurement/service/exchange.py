import secrets
from collections import defaultdict
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import uuid4

from procurement.domain.catalog import Assortment, Category
from procurement.domain.rules import move
from procurement.domain.study import Study, study
from procurement.domain.types import Actor, Allocation, Draft, Failure, Phase, Receipt, Revision, Role
from procurement.service.access import digest, split
from procurement.service.approval import releasable
from procurement.service.ports import OrderGateway, Procurement


class ExchangeStore(Procurement, Protocol):
    def study_inputs(
        self, request_id: str, revision: int, scenario: str, batches: list[str]
    ) -> dict: ...
    def assortment(self) -> Assortment: ...
    def workbook_info(self, request_id: str) -> dict: ...
    def require_onec(self) -> None: ...
    def event(self, actor: str, kind: str, subject: str, details: dict) -> int: ...
    def register_connector(self, actor: Actor, login: str, secret: str) -> None: ...
    def connector(self, hashed: str) -> Actor: ...
    def allow(self, key: str, limit: int) -> bool: ...
    def existing(self, scenario: str) -> dict | None: ...
    def create_export(
        self, actor: Actor, key: str, request_id: str, drafts: list[Draft], channel: str
    ) -> None: ...
    def restart(self, actor: Actor, key: str) -> None: ...
    def list_drafts(self, request_id: str) -> list[dict]: ...
    def outstanding(self) -> list[dict]: ...
    def acknowledge(self, actor: Actor, receipt: Receipt, error: str, channel: str) -> dict: ...


class ExchangeDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[ExchangeStore]: ...


@dataclass(frozen=True)
class OrderInfo:
    request: Revision
    title: str
    company: str
    warehouse: str
    division: str


class Spreadsheet(Protocol):
    def measurements(self, scope: str, day: date, lines: int, lists: int) -> bytes: ...
    def comparison(self, info: OrderInfo, data: Study) -> bytes: ...
    def template(
        self, definition: Category | None, demand: bool, request: Revision | None
    ) -> bytes: ...
    def generate(
        self,
        request_id: str,
        revision: int,
        scenario: str,
        rows: tuple[Allocation, ...],
        info: OrderInfo | None = None,
    ) -> bytes: ...


def deliver(gateway: OrderGateway, draft: Draft, reconcile_only: bool = False) -> Receipt:
    existing = gateway.lookup(draft.key)
    if existing is None and reconcile_only:
        raise Failure("Срок действия истёк. Разрешена только сверка", 409)
    result = existing if existing else gateway.submit(draft)
    if result.key != draft.key or not result.number:
        raise Failure("Квитанция не соответствует операции", 409)
    return result


@dataclass(frozen=True)
class Exchange:
    database: ExchangeDatabase
    spreadsheet: Spreadsheet

    def template(
        self, actor: Actor, category: str, demand: bool, request_id: str | None, revision: int | None
    ) -> bytes:
        if request_id:
            actor.require(Role.BUYER, Role.OPERATOR)
        else:
            actor.require(Role.BUYER, Role.OPERATOR, Role.OWNER)
        if (request_id is None) != (revision is None) or demand and request_id:
            raise Failure("Укажите заявку и её версию только для бланка поставщика")
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            definition = store.assortment().get(category, active=False)
            request = None
            if request_id and revision:
                request = store.load_revision(request_id, revision).revision
                if request.category != category:
                    raise Failure("Категория не совпадает с заявкой", 409)
            store.event(
                actor.user,
                "blank_workbook",
                request_id or category,
                {"demand": demand, "revision": revision, "category": category},
            )
        return self.spreadsheet.template(definition, demand, request)

    def token(self, actor: Actor, login: str) -> str:
        actor.require(Role.OWNER, privileged=True)
        secret = secrets.token_urlsafe(32)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            store.require_onec()
            store.register_connector(actor, login, digest(secret))
        return actor.org + "." + secret

    def authenticate(self, token: str) -> Actor:
        org, hashed = split(token)
        with self.database.transaction(org) as store:
            member = store.connector(hashed)
            store.require_onec()
            allowed = store.allow("bridge:" + member.user, 240)
        if not allowed:
            raise Failure("Лимит обмена исчерпан", 429)
        return member

    def comparison(
        self, actor: Actor, request_id: str, revision: int, scenario: str, *, measurements: bool = False
    ) -> bytes:
        actor.require(Role.MANAGER, Role.BUYER, privileged=True)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            current = store.load_revision(request_id, revision, True)
            request = current.revision
            if not request.pilot_date:
                raise Failure("Отчёт предназначен для разбора закрытой закупки", 409)
            policy, result = store.scenario(request_id, revision, scenario)
            inputs = store.study_inputs(request_id, revision, scenario, list(current.batches.values()))
            data = study(request, scenario, policy, result, **inputs)
            if measurements and (data.missing or any(p["errors"] for p in data.prices)):
                raise Failure("Для замеров нужны все прайсы без ошибок импорта", 409)
            info = OrderInfo(request, **store.workbook_info(request_id))
            store.event(
                actor.user,
                "pilot_measurements" if measurements else "pilot_report",
                request_id,
                {"scenario": scenario, "revision": revision, "scope": data.scope},
            )
        if measurements:
            return self.spreadsheet.measurements(
                data.scope, request.pilot_date, len(request.lines), len(data.prices)
            )
        return self.spreadsheet.comparison(info, data)

    def download(
        self,
        actor: Actor,
        request_id: str,
        revision: int,
        scenario: str,
        today: date,
        supplier: str = "",
    ) -> bytes:
        actor.require(Role.ACCOUNTANT, Role.BUYER, Role.MANAGER, privileged=True)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            current = store.load_revision(request_id, revision, True)
            if current.selected != scenario or current.phase not in {
                Phase.APPROVED,
                Phase.EXPORTING,
                Phase.SENT,
                Phase.RECEIVED,
            }:
                raise Failure("Выгрузка доступна только по утверждённой версии", 409)
            result = releasable(store, current, scenario, today)
            rows = tuple(r for r in result.rows if not supplier or r.supplier == supplier)
            if not rows:
                raise Failure("У поставщика нет строк", 404)
            info = OrderInfo(current.revision, **store.workbook_info(request_id))
            store.event(
                actor.user, "workbook", request_id, {"scenario": scenario, "supplier": supplier}
            )
        return self.spreadsheet.generate(request_id, revision, scenario, rows, info)

    def export(
        self,
        actor: Actor,
        request_id: str,
        revision: int,
        scenario: str,
        key: str,
        today: date,
        channel: str = "onec",
    ) -> list[dict]:
        actor.require(Role.ACCOUNTANT, privileged=True)
        if channel not in {"file", "onec"}:
            raise Failure("Неизвестный канал заказа")
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            if channel == "onec":
                store.require_onec()
            current = store.load_revision(request_id, revision, True)
            if channel == "onec" and current.revision.category != "fasteners":
                raise Failure(
                    "Для этой категории используйте XLSX. Коннектор поддерживает только крепёж", 409
                )
            if current.selected != scenario:
                raise Failure("Выберите согласованный сценарий", 409)
            previous = store.existing(scenario)
            if previous:
                if previous["id"] != key or previous["channel"] != channel:
                    raise Failure("Для этой версии уже есть экспорт", 409, key=previous["id"])
                if current.phase == Phase.EXPORTING:
                    releasable(store, current, scenario, today)
                    store.restart(actor, key)
                return store.list_drafts(request_id)
            move(current.phase, Phase.EXPORTING, actor)
            result = releasable(store, current, scenario, today)
            groups: dict[str, list[Allocation]] = defaultdict(list)
            for row in result.rows:
                groups[row.supplier].append(row)
            drafts = [
                Draft(
                    str(uuid4()), scenario, revision, supplier, current.revision.warehouse, tuple(rows)
                )
                for supplier, rows in groups.items()
            ]
            store.create_export(actor, key, request_id, drafts, channel)
            return store.list_drafts(request_id)

    def status(self, actor: Actor, request_id: str) -> list[dict]:
        actor.require(Role.BUYER, Role.MANAGER, Role.ACCOUNTANT)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.list_drafts(request_id)

    def pending(self, actor: Actor) -> list[dict]:
        actor.require(Role.CONNECTOR)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            store.require_onec()
            return store.outstanding()

    def confirm(self, actor: Actor, receipt: Receipt, error: str = "") -> dict:
        actor.require(Role.CONNECTOR)
        if bool(error.strip()) == bool(receipt.number.strip()) or receipt.posted and error:
            raise Failure("Передайте номер документа или ошибку")
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            store.require_onec()
            return store.acknowledge(actor, receipt, error, "onec")

    def confirm_file(self, actor: Actor, receipt: Receipt) -> dict:
        actor.require(Role.ACCOUNTANT, privileged=True)
        if not receipt.number.strip() or receipt.posted:
            raise Failure("Нужен номер непроведённого заказа")
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.acknowledge(actor, receipt, "", "file")
