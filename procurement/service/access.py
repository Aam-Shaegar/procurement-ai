import hashlib
import re
import secrets
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from procurement.domain.catalog import Assortment, label
from procurement.domain.company import Preferences
from procurement.domain.types import Actor, Failure, Organization, Role, Warehouse


class Credentials(Protocol):
    def hash_password(self, password: str) -> str: ...
    def begin(self, binding: str, account: str) -> dict[str, str]: ...
    def finish(self, binding: str, proof: str, otp: str, password: str) -> tuple[str, str, int]: ...
    def issue(self, password: str) -> tuple[str, str, str]: ...
    def authenticate(self, password: str, otp: str, entry: dict | None) -> int | None: ...


class AccessStore(Protocol):
    def lock_login(self, login: str, *others: str) -> None: ...
    def bootstrap(self, organization: Organization, warehouse: Warehouse) -> None: ...
    def add_member(
        self, member: Actor, password_hash: str, encrypted: str, by: str, enabled: bool = True
    ) -> None: ...
    def rotate_credentials(self, login: str, password_hash: str, encrypted: str, by: str) -> None: ...
    def credentials(self, login: str) -> dict | None: ...
    def start_session(self, login: str, digest: str, counter: int, epoch: int) -> None: ...
    def resolve(self, digest: str) -> Actor: ...
    def logout(self, digest: str) -> None: ...
    def change_access(self, by: Actor, member: Actor, enabled: bool) -> None: ...
    def check_actor(self, actor: Actor) -> None: ...
    def settings(self) -> dict: ...
    def add_warehouse(self, warehouse: Warehouse, by: str) -> None: ...
    def save_warehouse(
        self, actor: Actor, warehouse: Warehouse, active: bool, preferred: bool, create: bool
    ) -> None: ...
    def set_rules(self, separate: bool, quota: int, by: str) -> None: ...
    def lock_company(self, actor: Actor, version: int | None) -> None: ...
    def save_preferences(self, actor: Actor, name: str, preferences: Preferences) -> None: ...
    def assortment(self) -> Assortment: ...
    def save_assortment(self, actor: Actor, assortment: Assortment) -> None: ...
    def allow(self, key: str, limit: int) -> bool: ...


class AccessDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[AccessStore]: ...


def check_category(store: AccessStore, member: Actor) -> None:
    if member.category not in {"none", "all", "fasteners"}:
        store.assortment().get(member.category, active=False)


def check_issuer(store: AccessStore, actor: Actor, login: str) -> None:
    store.lock_login(actor.user, login)
    store.check_actor(actor)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def split(token: str) -> tuple[str, str]:
    org, sep, value = token.partition(".")
    if not sep or len(value) != 43 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", org):
        raise Failure("Войдите в кабинет", 401)
    return org, digest(value)


@dataclass(frozen=True)
class ChangeCredentials:
    current: str
    otp: str
    password: str | None = None
    proof: str | None = None
    new_otp: str | None = None


def binding(actor: Actor, token: str) -> str:
    org, hashed = split(token)
    if not actor.mfa or org != actor.org:
        raise Failure("Требуется подтверждённая сессия", 403)
    return digest(f"security/{org}/{actor.user}/{actor.epoch}/{hashed}")


@dataclass(frozen=True)
class Access:
    database: AccessDatabase
    passwords: Credentials

    def provision(
        self, organization: Organization, warehouse: Warehouse, owner: Actor, password: str
    ) -> str:
        owner.check_roles()
        if (
            owner.org != organization.id
            or Role.OWNER not in owner.roles
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", owner.org)
            or not 14 <= len(password) <= 256
            or not password.strip()
            or not re.fullmatch(r"[\w.:-]{1,96}", owner.user)
            or owner.user in {".", ".."}
        ):
            raise Failure("Проверьте код организации, роль и длину пароля")
        hashed, encrypted, seed = self.passwords.issue(password)
        with self.database.transaction(organization.id) as store:
            store.bootstrap(organization, warehouse)
            store.add_member(owner, hashed, encrypted, owner.user)
        return seed

    def invite(self, owner: Actor, member: Actor, password: str, enabled: bool = True) -> str:
        owner.require(Role.OWNER, privileged=True)
        member.check_roles()
        if (
            member.org != owner.org
            or not member.roles
            or not 14 <= len(password) <= 256
            or not password.strip()
        ):
            raise Failure("Пароль от 14 знаков, нужны организация и роли")
        hashed, encrypted, seed = self.passwords.issue(password)
        with self.database.transaction(owner.org) as store:
            check_issuer(store, owner, member.user)
            check_category(store, member)
            store.add_member(member, hashed, encrypted, owner.user, enabled)
        return seed

    def rotate(self, owner: Actor, login: str, password: str) -> str:
        owner.require(Role.OWNER, privileged=True)
        if login == owner.user or not 14 <= len(password) <= 256 or not password.strip():
            raise Failure("Укажите другого участника и новый пароль от 14 до 256 знаков", 403)
        hashed, encrypted, seed = self.passwords.issue(password)
        with self.database.transaction(owner.org) as store:
            check_issuer(store, owner, login)
            store.rotate_credentials(login, hashed, encrypted, owner.user)
        return seed

    def update(self, actor: Actor, member: Actor, enabled: bool) -> None:
        actor.require(Role.OWNER, privileged=True)
        member.check_roles()
        if member.user == actor.user or member.org != actor.org or not member.roles:
            raise Failure("Нельзя менять собственные полномочия или организацию", 403)
        with self.database.transaction(actor.org) as store:
            check_issuer(store, actor, member.user)
            check_category(store, member)
            store.change_access(actor, member, enabled)

    def login(self, org: str, login: str, password: str, otp: str, client: str) -> str:
        with self.database.transaction(org) as store:
            allowed = (
                store.allow("sign-total", 120)
                and store.allow("sign:" + digest(login), 8)
                and store.allow("client:" + digest(client), 60)
            )
            row = store.credentials(login) if allowed else None
        if not allowed:
            raise Failure("Повторите вход через минуту", 429)
        counter = self.passwords.authenticate(password, otp, row)
        if counter is None or not row:
            raise Failure("Неверные данные входа или код уже применён", 401)
        value = secrets.token_urlsafe(32)
        with self.database.transaction(org) as store:
            store.start_session(login, digest(value), counter, row["epoch"])
        return org + "." + value

    def session(self, token: str) -> Actor:
        org, hashed = split(token)
        with self.database.transaction(org) as store:
            actor = store.resolve(hashed)
            allowed = store.allow("member:" + actor.user, 360)
        if not allowed:
            raise Failure("Слишком много запросов", 429)
        return actor

    def logout(self, token: str) -> None:
        org, hashed = split(token)
        with self.database.transaction(org) as store:
            store.logout(hashed)

    def prepare_factor(self, actor: Actor, token: str) -> dict:
        key = binding(actor, token)
        return self.passwords.begin(key, f"{actor.org}/{actor.user} · {key[:6]}")

    def change_credentials(self, actor: Actor, token: str, change: ChangeCredentials) -> str:
        key = binding(actor, token)
        _, hashed = split(token)
        if (change.proof is None) != (change.new_otp is None) or (
            not change.proof and not change.password
        ):
            raise Failure("Укажите новый пароль или подтвердите новый второй фактор")
        if change.password is not None and (
            not 14 <= len(change.password) <= 256
            or not change.password.strip()
            or change.password == change.current
        ):
            raise Failure("Укажите новый пароль от 14 до 256 знаков, отличный от прежнего")
        with self.database.transaction(actor.org) as store:
            allowed = store.allow("security:" + actor.user, 6)
            entry = store.credentials(actor.user) if allowed else None
        if not allowed:
            raise Failure("Повторите изменение через минуту", 429)
        counter = self.passwords.authenticate(change.current, change.otp, entry)
        if counter is None or not entry or entry["epoch"] != actor.epoch:
            raise Failure("Проверьте текущий пароль и новый код из прежней записи приложения", 403)
        password = change.password or change.current
        if change.proof and change.new_otp:
            encoded, encrypted, new_counter = self.passwords.finish(
                key, change.proof, change.new_otp, password
            )
        else:
            encoded = self.passwords.hash_password(password)
            encrypted = entry["second_factor"]
            new_counter = counter
        value = secrets.token_urlsafe(32)
        with self.database.transaction(actor.org) as store:
            store.lock_login(actor.user)
            if store.resolve(hashed) != actor:
                raise Failure("Сеанс изменился", 401)
            fresh = store.credentials(actor.user)
            if fresh is None or fresh["last_counter"] >= counter:
                raise Failure("Этот код уже использован. Дождитесь следующего кода", 403)
            store.rotate_credentials(actor.user, encoded, encrypted, actor.user)
            store.start_session(actor.user, digest(value), new_counter, actor.epoch + 1)
        return actor.org + "." + value

    def settings(self, actor: Actor) -> dict:
        actor.require(Role.OWNER, privileged=True)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            return store.settings()

    def company(self, actor: Actor, version: int, name: str, preferences: Preferences) -> None:
        actor.require(Role.OWNER, privileged=True)
        label(name)
        with self.database.transaction(actor.org) as store:
            store.lock_company(actor, version)
            store.save_preferences(actor, name, preferences)

    def assortment(self, actor: Actor, version: int, assortment: Assortment) -> None:
        actor.require(Role.OWNER, privileged=True)
        with self.database.transaction(actor.org) as store:
            store.lock_company(actor, version)
            store.assortment().replace_by(assortment)
            store.save_assortment(actor, assortment)

    def warehouse(
        self,
        actor: Actor,
        version: int,
        warehouse: Warehouse,
        active: bool,
        preferred: bool,
        create: bool,
    ) -> None:
        actor.require(Role.OWNER, privileged=True)
        for value in (warehouse.id, warehouse.name, warehouse.division):
            label(value)
        if not active and (preferred or create):
            raise Failure("Основной или новый склад должен быть действующим")
        with self.database.transaction(actor.org) as store:
            store.lock_company(actor, version)
            store.save_warehouse(actor, warehouse, active, preferred, create)

    def configure(
        self,
        actor: Actor,
        separate: bool,
        quota: int,
        warehouse: Warehouse | None,
        version: int | None = None,
    ) -> None:
        actor.require(Role.OWNER, privileged=True)
        if warehouse:
            for value in (warehouse.id, warehouse.name, warehouse.division):
                label(value)
        with self.database.transaction(actor.org) as store:
            store.lock_company(actor, version)
            store.set_rules(separate, quota, actor.user)
            if warehouse:
                store.add_warehouse(warehouse, actor.user)
