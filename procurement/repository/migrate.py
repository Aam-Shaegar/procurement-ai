import hashlib
import os
from pathlib import Path

import psycopg
from psycopg import sql

from procurement.runtime import database_url

IMMUTABLE = {
    "items",
    "catalogs",
    "revisions",
    "scenarios",
    "decisions",
    "events",
    "offers",
    "reviews",
    "candidates",
    "templates",
    "errors",
    "exports",
    "usage_entries",
    "acceptances",
    "arrivals",
    "receipts",
}


def migrate(dsn: str, through: int | None = None, role: str = "procurement_app") -> list[str]:
    applied = []
    with psycopg.connect(database_url(dsn), connect_timeout=5) as db:
        db.execute("SELECT pg_advisory_xact_lock(792501)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS migrations(name text PRIMARY KEY, digest text NOT NULL, applied timestamptz DEFAULT now())"
        )
        installed: dict[str, str] = dict(db.execute("SELECT name,digest FROM migrations").fetchall())
        for path in sorted((Path(__file__).resolve().parents[2] / "migrations").glob("*.sql")):
            if through and int(path.stem.split("_")[0]) > through:
                continue
            content = path.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            if path.name in installed:
                if installed[path.name] != digest:
                    raise RuntimeError(f"Миграция изменена: {path.name}")
                continue
            db.execute(sql.SQL(content.decode()))
            db.execute("INSERT INTO migrations(name,digest) VALUES(%s,%s)", (path.name, digest))
            applied.append(path.name)
        tables = db.execute(
            "SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind='r' AND NOT relrowsecurity AND relname<>'migrations'"
        ).fetchall()
        for (name,) in tables:
            table = sql.Identifier(name)
            db.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(table))
            db.execute(sql.SQL("ALTER TABLE {} FORCE ROW LEVEL SECURITY").format(table))
            db.execute(
                sql.SQL(
                    "CREATE POLICY isolate ON {} USING(org=tenant()) WITH CHECK(org=tenant())"
                ).format(table)
            )
            grant = (
                sql.SQL("SELECT,INSERT")
                if name in IMMUTABLE
                else sql.SQL("SELECT,INSERT,UPDATE,DELETE")
            )
            if name == "contracts":
                grant = sql.SQL("SELECT")
            db.execute(sql.SQL("GRANT {} ON {} TO {}").format(grant, table, sql.Identifier(role)))
    return applied


if __name__ == "__main__":
    print(migrate(os.environ["MIGRATION_URL"]))
