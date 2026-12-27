from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from procurement.domain.catalog import Assortment
from procurement.domain.company import Preferences
from procurement.domain.rules import move
from procurement.domain.types import Actor, Approval, Failure, Phase, Revision, Role
from procurement.service.approval import releasable
from procurement.service.ports import Procurement, Snapshot


class RequestChanges(Procurement, Protocol):
    def preferences(self) -> Preferences: ...
    def assortment(self) -> Assortment: ...
    def create(self, request: Revision, title: str) -> None: ...
    def update_quantity(self, actor: Actor, snapshot: Snapshot, code: str, quantity: int) -> int: ...


class RequestDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[RequestChanges]: ...


@dataclass(frozen=True)
class RequestsService:
    database: RequestDatabase

    def create(self, actor: Actor, request: Revision, title: str) -> None:
        actor.require(Role.BUYER)
        if request.number != 1 or request.author != actor.user or not title.strip():
            raise Failure("Некорректная новая заявка")
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            store.preferences().validate_request(request.suppliers)
            if store.assortment().get(request.category) != request.definition:
                raise Failure("Уточните описание категории заявки", 409)
            store.create(request, title)

    def quantity(self, actor: Actor, request_id: str, revision: int, code: str, quantity: int) -> int:
        actor.require(Role.BUYER)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            current = store.load_revision(request_id, revision, True)
            if current.phase in {Phase.EXPORTING, Phase.SENT, Phase.RECEIVED}:
                raise Failure("После передачи заказа нужна новая заявка", 409)
            line = next((line for line in current.revision.lines if line.code == code), None)
            if not line:
                raise Failure("Строка не найдена", 404)
            if line.quantity == quantity:
                return revision
            return store.update_quantity(actor, current, code, quantity)

    def submit(
        self, actor: Actor, request_id: str, revision: int, scenario: str, note: str, today: date
    ) -> Phase:
        actor.require(Role.BUYER)
        if not note.strip():
            raise Failure("Укажите обоснование")
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            current = store.load_revision(request_id, revision, True)
            phase = move(current.phase, Phase.PENDING, actor)
            releasable(store, current, scenario, today)
            store.save(actor, request_id, Approval(scenario, revision, actor.user, note), phase)
            return phase
