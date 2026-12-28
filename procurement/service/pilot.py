from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from procurement.domain.errors import Failure
from procurement.domain.pilot import Observation, PilotReport, compare
from procurement.domain.types import Actor, Role

MAX_FILE = 1024 * 1024


class PilotStore(Protocol):
    def check_actor(self, actor: Actor) -> None: ...
    def allow(self, key: str, limit: int) -> bool: ...


class PilotDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[PilotStore]: ...


class Measurements(Protocol):
    def read(self, data: bytes, name: str) -> list[Observation]: ...
    def template(self) -> bytes: ...
    def export(self, result: PilotReport) -> bytes: ...


@dataclass(frozen=True)
class Pilot:
    database: PilotDatabase
    files: Measurements

    def authorize(self, actor: Actor) -> None:
        actor.require(Role.OWNER, Role.MANAGER, privileged=True)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            allowed = store.allow("pilot:" + actor.user, 20)
        if not allowed:
            raise Failure("За минуту доступно до 20 операций с замерами", 429)

    def template(self, actor: Actor) -> bytes:
        self.authorize(actor)
        return self.files.template()

    def evaluate(self, actor: Actor, name: str, data: bytes, today: date) -> PilotReport:
        self.authorize(actor)
        if not 0 < len(data) <= MAX_FILE:
            raise Failure("Для замеров нужен файл размером до 1 МиБ")
        try:
            return compare(self.files.read(data, name), today)
        except ValueError as error:
            raise Failure(str(error)) from error

    def export(self, actor: Actor, name: str, data: bytes, today: date) -> bytes:
        return self.files.export(self.evaluate(actor, name, data, today))
