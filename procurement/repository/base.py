import os
from contextlib import contextmanager
from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import TypeAdapter

from procurement.domain.types import Actor, Failure, Role


def body(value: Any) -> Jsonb:
    return Jsonb(TypeAdapter(type(value)).dump_python(value, mode="json"))


class Base:
    def __init__(self, db: Connection[dict[str, Any]], org: str):
        self.db = db
        self.org = org

    def one(self, query: Any, params=()) -> dict[str, Any]:
        row = self.db.execute(query, params).fetchone()
        if row is None:
            raise Failure("Объект не найден", 404)
        return row

    def event(self, actor: str, kind: str, subject: str, details: dict, occurred=None) -> int:
        event = self.one(
            "INSERT INTO events(actor,kind,subject,details,occurred) VALUES(%s,%s,%s,%s,coalesce(%s,now())) RETURNING id",
            (actor, kind, subject, Jsonb(details), occurred),
        )["id"]
        self.db.execute("INSERT INTO outbox(event) VALUES(%s)", (event,))
        return event

    def actor(self, login: str, mfa: bool = False) -> Actor:
        row = self.db.execute(
            """SELECT m.login,m.roles,m.max_amount,m.category,m.epoch
            FROM organizations o JOIN members m USING(org)
            WHERE m.login=%s AND m.enabled AND o.enabled FOR SHARE""",
            (login,),
        ).fetchone()
        if not row:
            raise Failure("Доступ отозван", 403)
        return self.member_actor(row, mfa)

    def member_actor(self, row: dict[str, Any], mfa: bool) -> Actor:
        return Actor(
            self.org,
            row["login"],
            frozenset(Role(role) for role in row["roles"]),
            row["max_amount"],
            row["category"],
            mfa,
            row["epoch"],
        )

    def check_actor(self, actor: Actor) -> None:
        if actor != self.actor(actor.user, actor.mfa):
            raise Failure("Права изменились", 403)


class Database[T: Base]:
    def __init__(self, dsn: str, repository: type[T], size: int = 8):
        self.repository = repository
        self.zone = os.getenv("APP_ZONE", "Europe/Moscow")
        self.pool: ConnectionPool[Connection[dict[str, Any]]] = ConnectionPool(
            dsn,
            min_size=1,
            max_size=size,
            timeout=5,
            kwargs={"row_factory": dict_row, "connect_timeout": 5},
            open=False,
        )

    def open(self):
        self.pool.open(wait=True, timeout=10)
        with self.pool.connection() as conn:
            role = conn.execute(
                "SELECT rolsuper OR rolbypassrls AS unsafe FROM pg_roles WHERE rolname=current_user"
            ).fetchone()
            if not role or role["unsafe"]:
                raise RuntimeError("Роль приложения обходит защиту строк")

    def close(self):
        self.pool.close()

    @contextmanager
    def transaction(self, org: str):
        if not org:
            raise Failure("Не указана организация", 403)
        with self.pool.connection() as conn, conn.transaction():
            conn.execute(
                "SELECT set_config('app.org',%s,true), set_config('TimeZone',%s,true)", (org, self.zone)
            )
            conn.execute("SET LOCAL lock_timeout='5s'")
            conn.execute("SET LOCAL statement_timeout='60s'")
            yield self.repository(conn, org)
