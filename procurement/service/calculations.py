from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from procurement.domain.types import Actor, Failure, Phase, Role
from procurement.service.ports import Calculate, Calculation, RequestRepository


class Queue(RequestRepository, Protocol):
    def schedule(self, actor: Actor, command: Calculation) -> str: ...
    def take_calculation(self) -> tuple[str, int, Calculation] | None: ...
    def actor(self, login: str, mfa: bool = False) -> Actor: ...
    def fail_job(self, key: str, attempt: int, error: Failure) -> None: ...
    def job_report(self, key: str, offset: int = 0) -> dict: ...
    def change_job(self, actor: Actor, key: str, action: str) -> None: ...


class QueueDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[Queue]: ...


@dataclass(frozen=True)
class Calculations:
    database: QueueDatabase
    service: Calculate

    def enqueue(self, actor: Actor, command: Calculation) -> str:
        actor.require(Role.BUYER)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            current = store.load_revision(command.request_id, command.revision)
            if current.phase not in {Phase.REVIEW, Phase.READY}:
                raise Failure("Сначала проверьте заявку", 409)
            return store.schedule(actor, command)

    def report(self, actor: Actor, key: str, offset: int = 0) -> dict:
        actor.require(Role.BUYER, Role.OPERATOR, Role.MANAGER, Role.SUPPORT, Role.EXPERT)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            report = store.job_report(key, offset)
        if actor.roles == {Role.SUPPORT}:
            return {
                k: report[k]
                for k in ("id", "kind", "state", "processed", "errors", "attempt", "created", "updated")
            }
        return report

    def manage(self, actor: Actor, key: str, action: str) -> None:
        actor.require(Role.BUYER, Role.OPERATOR)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            store.change_job(actor, key, action)

    def run(self, org: str, today: date) -> bool:
        with self.database.transaction(org) as store:
            job = store.take_calculation()
        if job is None:
            return False
        login, attempt, command = job
        try:
            with self.database.transaction(org) as store:
                actor = store.actor(login)
            self.service.execute(actor, command, today, attempt=attempt)
        except Failure as error:
            with self.database.transaction(org) as store:
                store.fail_job(command.key, attempt, error)
        return True
