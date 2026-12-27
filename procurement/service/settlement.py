from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from procurement.domain.reporting import PeriodReport, bounds, results, summarize_period
from procurement.domain.rules import move
from procurement.domain.settlement import Acceptance, Reconciliation, reconcile, summarize
from procurement.domain.types import Actor, Failure, Phase, Role


class DeliveryStore(Protocol):
    def check_actor(self, actor: Actor) -> None: ...
    def receipt_for_update(self, key: str) -> dict: ...
    def acceptance(self, key: str) -> Acceptance | None: ...
    def save_fact(self, actor: Actor, command: Acceptance, result: Reconciliation) -> None: ...
    def reconcile_request(self, request_id: str) -> dict: ...
    def close_request(
        self, actor: Actor, request_id: str, command: Acceptance, complete: bool
    ) -> None: ...
    def observations(self) -> dict: ...
    def closed_orders(self, start: date, end: date) -> list[dict]: ...
    def company_title(self) -> str: ...


class DeliveryDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[DeliveryStore]: ...


def report(store: DeliveryStore, request_id: str) -> dict:
    item = store.reconcile_request(request_id)
    return {**item, "totals": summarize(item["suppliers"], item["planned"], item["baseline"])}


@dataclass(frozen=True)
class Settlement:
    database: DeliveryDatabase

    def record(self, actor: Actor, command: Acceptance, today: date, external: bool = False) -> dict:
        if external:
            actor.require(Role.CONNECTOR)
        else:
            actor.require(Role.ACCOUNTANT, privileged=True)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            entry = store.receipt_for_update(command.draft)
            request_id = entry["request_id"]
            if external and entry["channel"] != "onec":
                raise Failure("Заказ передан файлами", 403)
            previous = store.acceptance(command.key)
            if previous:
                if previous != command:
                    raise Failure("Этот ключ использован для другой приёмки", 409)
                return report(store, request_id)
            phase = Phase(entry["phase"])
            if phase not in {Phase.SENT, Phase.RECEIVED}:
                raise Failure("Дождитесь всех непроведённых черновиков", 409)
            if entry["version"] != command.previous:
                raise Failure("Приёмка уже изменилась. Обновите отчёт", 409, current=entry["version"])
            result = reconcile(entry["draft"].rows, command, entry["created"], today)
            store.save_fact(actor, command, result)
            output = report(store, request_id)
            complete = output["totals"]["complete"]
            if complete and phase == Phase.SENT:
                move(phase, Phase.RECEIVED, actor)
            store.close_request(actor, request_id, command, complete)
            return output

    def order(self, actor: Actor, key: str) -> dict:
        actor.require(Role.CONNECTOR)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            entry = store.receipt_for_update(key)
            if entry["channel"] != "onec" or entry["phase"] not in {Phase.SENT, Phase.RECEIVED}:
                raise Failure("Заказ не готов к сверке", 409)
            return {
                "schema_version": 1,
                "organization": actor.org,
                "draft": entry["draft"],
                "number": entry["number"],
                "version": entry["version"],
            }

    def view(self, actor: Actor, request_id: str) -> dict:
        actor.require(Role.ACCOUNTANT, Role.BUYER, Role.MANAGER)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return report(store, request_id)

    def period(
        self, actor: Actor, today: date, start: date | None = None, end: date | None = None
    ) -> PeriodReport:
        actor.require(Role.OWNER, Role.ANALYST, Role.ACCOUNTANT, Role.MANAGER)
        start, end = bounds(today, start, end)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            name = store.company_title()
            orders = store.closed_orders(start, end)
        return summarize_period(name, today, start, end, orders)

    def analytics(self, actor: Actor) -> dict:
        actor.require(Role.OWNER, Role.ANALYST, Role.ACCOUNTANT, Role.MANAGER)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            facts = store.observations()
        orders = facts.pop("orders")
        quantities: dict[str, dict[str, int]] = {}
        for order in orders:
            grouped = quantities.setdefault(order["unit"], {"missing": 0, "excess": 0})
            for key in ("missing", "excess"):
                grouped[key] += int(order[key])
        totals = results(orders)
        return {
            **facts,
            "completed": totals.completed,
            "comparable": totals.comparable,
            "realized": totals.savings,
            "actual": totals.actual,
            "missing": quantities.get("шт", {}).get("missing", 0),
            "excess": quantities.get("шт", {}).get("excess", 0),
            "by_unit": quantities,
            "late": totals.late,
            "currency": "RUB",
            "manual_ratio": facts["manual"] / facts["pairs"] if facts["pairs"] else None,
            "correction_ratio": facts["amended"] / facts["manual"] if facts["manual"] else None,
        }
