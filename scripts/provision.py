import argparse
import os
import re
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql

from procurement.repository.migrate import migrate
from procurement.runtime import database_url, secure
from scripts.storage import storage

METRICS = {
    "organizations": "enabled",
    "jobs": "state,kind,processed,errors,created,updated,lease",
    "outbox": "sent",
    "drafts": "state",
    "receipts": "created",
    "access_windows": "minute_slot,subject",
    "events": "kind,recorded,details",
    "files": "length",
}


def login_role(conn, name: str, password: str, required: bool):
    row = conn.execute(
        """SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,rolreplication,rolcanlogin,
        EXISTS(SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid)
        FROM pg_roles WHERE rolname=%s""",
        (name,),
    ).fetchone()
    if row is None:
        if required:
            raise ValueError("Отсутствует роль действующей установки")
        conn.execute(
            sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(
                sql.Identifier(name), sql.Literal(password)
            )
        )
    elif row != (False, False, False, False, False, True, False):
        raise ValueError("Проверьте полномочия роли " + name)


def grant_metrics(conn):
    conn.execute("ALTER ROLE procurement_monitor SET default_transaction_read_only TO on")
    conn.execute("GRANT USAGE ON SCHEMA public TO procurement_monitor")
    for table, names in METRICS.items():
        fields = sql.SQL(",").join(sql.Identifier(name) for name in names.split(","))
        conn.execute(
            sql.SQL("GRANT SELECT ({}) ON {} TO procurement_monitor").format(
                fields, sql.Identifier(table)
            )
        )


def grant_transfer(conn):
    from scripts.portability import FIELDS, MEMBER_FIELDS

    conn.execute("ALTER ROLE procurement_export SET default_transaction_read_only TO on")
    conn.execute("GRANT USAGE ON SCHEMA public TO procurement_lifecycle,procurement_export")
    for name in sorted(FIELDS - {"members"}):
        conn.execute(sql.SQL("GRANT SELECT ON {} TO procurement_export").format(sql.Identifier(name)))
    fields = sql.SQL(",").join(sql.Identifier(name) for name in MEMBER_FIELDS)
    conn.execute(sql.SQL("GRANT SELECT ({}) ON members TO procurement_export").format(fields))
    for permissions in (
        "SELECT(org,enabled), UPDATE(enabled) ON organizations",
        "SELECT(org,epoch), UPDATE(epoch) ON members",
        "SELECT(org), DELETE ON sessions",
        "SELECT(org), DELETE ON connectors",
        "SELECT(org), DELETE ON enrollments",
        "SELECT(org,state) ON jobs",
        "SELECT(org,state,id) ON drafts",
        "SELECT(org,draft,number,posted) ON receipts",
        "INSERT, SELECT(id,org,kind,details) ON events",
        "INSERT ON outbox",
    ):
        conn.execute(sql.SQL("GRANT {} TO procurement_lifecycle").format(sql.SQL(permissions)))


def provision(empty: bool, existing: bool) -> None:
    if not secure():
        raise ValueError("Нужен изолированный контур компании")
    ZoneInfo(os.environ["APP_ZONE"])
    url = database_url(os.environ["MIGRATION_URL"])
    with psycopg.connect(url, connect_timeout=5) as conn:
        if (
            not re.fullmatch(r"pa_[a-f0-9]{16}(_restore)?", conn.info.dbname)
            or conn.info.host != "/var/run/postgresql"
            or conn.execute("SHOW listen_addresses").fetchone() != ("",)
            or conn.execute(
                "SELECT 1 FROM pg_hba_file_rules WHERE type='local' AND auth_method <> 'scram-sha-256' OR error IS NOT NULL"
            ).fetchone()
        ):
            raise ValueError("Проверьте изоляцию и настройки входа PostgreSQL")
        conn.execute("SELECT pg_advisory_xact_lock(792501)")
        if existing and conn.execute(
            "SELECT to_regclass('public.migrations') IS NOT NULL"
        ).fetchone() != (True,):
            raise ValueError("Отсутствует ожидаемая база. Восстановите согласованную копию")
        login_role(conn, "procurement_app", os.environ["APP_PASSWORD"], existing)
        login_role(conn, "procurement_monitor", os.environ["MONITOR_PASSWORD"], False)
        login_role(conn, "procurement_lifecycle", os.environ["LIFECYCLE_PASSWORD"], False)
        login_role(conn, "procurement_export", os.environ["EXPORT_PASSWORD"], False)
    with psycopg.connect(database_url(os.environ["DATABASE_URL"]), connect_timeout=5) as conn:
        if conn.info.user != "procurement_app":
            raise ValueError("Ожидалась прикладная роль")
    if not empty:
        print("Применено миграций", len(migrate(url)))
        with psycopg.connect(url, connect_timeout=5) as conn:
            grant_metrics(conn)
            grant_transfer(conn)
    storage(existing=existing)
    print("База и хранилище компании готовы")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--empty", action="store_true")
    modes.add_argument("--existing", action="store_true")
    args = parser.parse_args()
    provision(args.empty, args.existing)
