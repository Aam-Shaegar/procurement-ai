import re
import secrets
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from procurement.domain.catalog import label
from procurement.domain.types import Actor, Failure, Organization, Role, Warehouse
from procurement.service.access import AccessStore, check_category, check_issuer, digest, split


@dataclass(frozen=True)
class CompanyInput:
    name: str
    warehouse: str
    division: str
    purchase: bool = False


class Factors(Protocol):
    def begin(self, binding: str, account: str) -> dict[str, str]: ...
    def finish(self, binding: str, proof: str, otp: str, password: str) -> tuple[str, str, int]: ...


class EnrollmentStore(AccessStore, Protocol):
    def recover(self, login: str, issuer: Actor | None, ticket: str, hashed: str) -> datetime: ...
    def authorize(self, member: Actor, issuer: Actor | None, hashed: str) -> datetime: ...
    def withdraw(self, actor: Actor, login: str) -> None: ...
    def enrollment(self, hashed: str) -> dict: ...
    def consume(self, hashed: str) -> None: ...


class EnrollmentDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[EnrollmentStore]: ...


def authorize_company(store: EnrollmentStore, org: str, login: str) -> str:
    if (
        not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", org)
        or not re.fullmatch(r"[\w.:-]{1,96}", login)
        or login in {".", ".."}
    ):
        raise Failure("Проверьте код организации и логин владельца")
    value = secrets.token_urlsafe(32)
    store.authorize(Actor(org, login, frozenset({Role.OWNER})), None, digest(value))
    return org + "." + value


def recover_account(
    store: EnrollmentStore, org: str, login: str, ticket: str, issuer: Actor | None = None
) -> dict:
    if issuer:
        issuer.require(Role.OWNER, privileged=True)
        if issuer.org != org or issuer.user == login:
            raise Failure("Укажите другого участника своей компании", 403)
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", org) or not re.fullmatch(r"[\w.:-]{1,96}", login):
        raise Failure("Проверьте код организации и логин")
    if not re.fullmatch(r"[\w.-]{3,80}", ticket):
        raise Failure("Укажите номер обращения от 3 до 80 символов без пробелов")
    if issuer:
        check_issuer(store, issuer, login)
    value = secrets.token_urlsafe(32)
    expires = store.recover(login, issuer, ticket, digest(value))
    return {"code": org + "." + value, "expires": expires}


@dataclass(frozen=True)
class Enrollment:
    database: EnrollmentDatabase
    factors: Factors

    def invite(self, actor: Actor, member: Actor) -> dict:
        actor.require(Role.OWNER, privileged=True)
        member.check_roles()
        if not member.roles or member.org != actor.org or Role.CONNECTOR in member.roles:
            raise Failure("Для приглашения нужны роли сотрудника этой организации")
        value = secrets.token_urlsafe(32)
        with self.database.transaction(actor.org) as store:
            check_issuer(store, actor, member.user)
            check_category(store, member)
            expires = store.authorize(member, actor, digest(value))
        return {"code": actor.org + "." + value, "expires": expires}

    def withdraw(self, actor: Actor, login: str) -> None:
        actor.require(Role.OWNER, privileged=True)
        with self.database.transaction(actor.org) as store:
            check_issuer(store, actor, login)
            store.withdraw(actor, login)

    def recover(self, actor: Actor, login: str, ticket: str) -> dict:
        with self.database.transaction(actor.org) as store:
            return recover_account(store, actor.org, login, ticket, actor)

    def verify(self, code: str) -> tuple[str, str, dict]:
        try:
            org, hashed = split(code)
        except Failure as error:
            raise Failure("Проверьте приглашение или запросите новое", 403) from error
        with self.database.transaction(org) as store:
            row = store.enrollment(hashed)
            allowed = store.allow("enroll:" + row["login"], 12)
        if not allowed:
            raise Failure("Повторите подключение через минуту", 429)
        return org, hashed, row

    def prepare(self, code: str) -> dict:
        org, hashed, row = self.verify(code)
        login = row["login"]
        return {
            "org": org,
            "login": login,
            "company": row["issuer"] is None and row["recovery_epoch"] is None,
            "recovery": row["recovery_epoch"] is not None,
            "roles": row["roles"],
            "expires": row["expires"],
            **self.factors.begin(org + "." + hashed, org + "/" + login),
        }

    def complete(
        self, code: str, proof: str, password: str, otp: str, company: CompanyInput | None
    ) -> str:
        org, hashed, row = self.verify(code)
        if not 14 <= len(password) <= 256 or not password.strip():
            raise Failure("Задайте пароль от 14 до 256 знаков")
        if (row["issuer"] is None and row["recovery_epoch"] is None) != (company is not None):
            raise Failure("Проверьте назначение приглашения")
        if company:
            for value in (company.name, company.warehouse, company.division):
                label(value)
        encoded, encrypted, counter = self.factors.finish(org + "." + hashed, proof, otp, password)
        value = secrets.token_urlsafe(32)
        with self.database.transaction(org) as store:
            current = store.enrollment(hashed)
            roles = frozenset(Role(role) for role in current["roles"])
            store.consume(hashed)
            if company:
                if company.purchase:
                    roles = roles.union({Role.BUYER, Role.OPERATOR, Role.EXPERT})
                store.bootstrap(
                    Organization(org, company.name, onec=False),
                    Warehouse("main", company.warehouse, company.division),
                )
            member = Actor(org, current["login"], roles, current["max_amount"], current["category"])
            member.check_roles()
            if current["recovery_epoch"] is not None:
                store.rotate_credentials(member.user, encoded, encrypted, member.user)
                epoch = current["recovery_epoch"] + 1
            else:
                store.add_member(member, encoded, encrypted, current["issuer"] or member.user)
                epoch = member.epoch
            store.start_session(member.user, digest(value), counter, epoch)
        return org + "." + value
