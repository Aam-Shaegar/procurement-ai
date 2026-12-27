from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from procurement.domain.types import Actor, Role


class Views(Protocol):
    def check_actor(self, actor: Actor) -> None: ...
    def profile(self, actor: Actor) -> dict: ...
    def queue(self, login: str, warehouse: str, phase: str, search: str, offset: int) -> list[dict]: ...
    def workspace(self, request_id: str, login: str) -> dict: ...
    def matrix(
        self,
        request_id: str,
        revision: int,
        search: str,
        scope: str,
        order: str,
        offset: int,
        limit: int,
    ) -> dict: ...
    def recent_jobs(self) -> list[dict]: ...
    def template(self, supplier: str, category: str = "fasteners") -> dict | None: ...


class ViewDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[Views]: ...


READ = (Role.BUYER, Role.OPERATOR, Role.MANAGER, Role.EXPERT, Role.ACCOUNTANT)


@dataclass(frozen=True)
class Cabinet:
    database: ViewDatabase

    def profile(self, actor: Actor) -> dict:
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.profile(actor)

    def queue(self, actor: Actor, warehouse: str, phase: str, search: str, offset: int) -> list[dict]:
        actor.require(*READ)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.queue(actor.user, warehouse, phase, search, offset)

    def workspace(self, actor: Actor, request_id: str) -> dict:
        actor.require(*READ)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.workspace(request_id, actor.user)

    def matrix(
        self,
        actor: Actor,
        request_id: str,
        revision: int,
        search: str,
        scope: str,
        order: str,
        offset: int,
        limit: int,
    ) -> dict:
        actor.require(*READ)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.matrix(request_id, revision, search, scope, order, offset, limit)

    def template(self, actor: Actor, supplier: str, category: str = "fasteners") -> dict | None:
        actor.require(Role.BUYER, Role.OPERATOR)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.template(supplier, category)

    def jobs(self, actor: Actor) -> list[dict]:
        actor.require(Role.SUPPORT, Role.OWNER)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.recent_jobs()
