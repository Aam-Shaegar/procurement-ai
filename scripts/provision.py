import argparse
import os
import re
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql

from procurement.repository.migrate import migrate
from procurement.runtime import database_url, secure
from scripts.storage import storage


def provision(empty: bool, existing: bool) -> None:
    if not secure():
        raise ValueError("Нужен изолированный контур компании")
    ZoneInfo(os.environ["APP_ZONE"])
    url = database_url(os.environ["MIGRATION_URL"])
    with psycopg.connect(url, connect_timeout=5) as conn:
        if (
            not re.fullmatch(r"pa_[a-f0-9]{16}(_restore)?", conn.info.dbname)
            or conn.info.host != "/var/run/postgresql"
            or conn.execute("SHOW listen_addresses").fetchone()[0]
            or conn.execute(
                "SELECT 1 FROM pg_hba_file_rules WHERE type='local' AND auth_method <> 'scram-sha-256' OR error IS NOT NULL"
            ).fetchone()
        ):
            raise ValueError("Проверьте изоляцию и настройки входа PostgreSQL")
        conn.execute("SELECT pg_advisory_xact_lock(792501)")
        if existing and not conn.execute("SELECT to_regclass('public.migrations')").fetchone()[0]:
            raise ValueError("Отсутствует ожидаемая база. Восстановите согласованную копию")
        row = conn.execute(
            "SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,rolreplication,rolcanlogin FROM pg_roles WHERE rolname='procurement_app'"
        ).fetchone()
        if row is None:
            if existing:
                raise ValueError("Отсутствует роль действующей установки")
            conn.execute(
                sql.SQL("CREATE ROLE procurement_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(
                    sql.Literal(os.environ["APP_PASSWORD"])
                )
            )
        elif row != (False, False, False, False, False, True):
            raise ValueError("Проверьте полномочия роли приложения")
    with psycopg.connect(database_url(os.environ["DATABASE_URL"]), connect_timeout=5) as conn:
        if conn.info.user != "procurement_app":
            raise ValueError("Ожидалась прикладная роль")
    if not empty:
        print("Применено миграций", len(migrate(url)))
    storage(existing=existing)
    print("База и хранилище компании готовы")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--empty", action="store_true")
    modes.add_argument("--existing", action="store_true")
    args = parser.parse_args()
    provision(args.empty, args.existing)
