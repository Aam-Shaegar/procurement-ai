from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from procurement.domain.types import Actor, Role

AUDIENCE = {
    "pending": (Role.MANAGER,),
    "approved": (Role.BUYER, Role.ACCOUNTANT),
    "review": (Role.BUYER, Role.EXPERT),
    "revision": (Role.BUYER, Role.MANAGER, Role.EXPERT),
    "job_failed": (Role.BUYER, Role.OPERATOR),
    "receipt": (Role.ACCOUNTANT,),
    "sent": (Role.BUYER, Role.ACCOUNTANT),
    "arrival": (Role.BUYER, Role.ACCOUNTANT),
    "received": (Role.BUYER, Role.MANAGER, Role.ACCOUNTANT),
    "limit": (Role.OWNER,),
    "contract": (Role.OWNER,),
    "connector_rotated": (Role.OWNER,),
    "rights": (Role.OWNER,),
    "credentials_rotated": (Role.OWNER,),
}


class OperationsStore(Protocol):
    def check_actor(self, actor: Actor) -> None: ...
    def billing(self) -> dict: ...
    def distribute(self, groups: dict) -> bool: ...
    def messages(self, login: str, kinds: list[str]) -> dict: ...
    def read(self, login: str, through: int) -> None: ...
    def health(self) -> dict: ...


class OperationsDB(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[OperationsStore]: ...


@dataclass(frozen=True)
class Operations:
    database: OperationsDB

    def billing(self, actor: Actor) -> dict:
        actor.require(Role.OWNER, Role.ACCOUNTANT, privileged=True)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.billing()

    def publish(self, org: str) -> bool:
        with self.database.transaction(org) as store:
            return store.distribute(AUDIENCE)

    def inbox(self, actor: Actor, through: int = 0) -> dict:
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            allowed = [k for k, roles in AUDIENCE.items() if actor.roles.intersection(roles)]
            if through:
                store.read(actor.user, through)
            return store.messages(actor.user, allowed)

    def health(self, actor: Actor) -> dict:
        actor.require(Role.OWNER, Role.SUPPORT)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.health()
