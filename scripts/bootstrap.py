import json
import os
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import sql

from procurement.repository.migrate import migrate
from scripts.storage import storage


def complete(existing: set[str], ready: bool, path: Path) -> bool:
    initial = {"admin", "buyer", "lead", "finance", "analyst", "support", "bridge"}
    if not (initial <= existing and ready and path.is_file()):
        return False
    accounts = json.loads(path.read_text())
    return set(accounts) == initial and all(
        entry["login"] == name and entry["org"] == "demo" and entry["password"] and entry["seed"]
        for name, entry in accounts.items()
    )


def prepare():
    if os.getenv("APP_ENV") != "lab":
        raise RuntimeError("Начальные данные разрешены только на учебном стенде")
    url = os.environ["MIGRATION_URL"]
    with psycopg.connect(url) as conn:
        if conn.info.host != "db" or conn.info.dbname != "orders":
            raise ValueError("Ожидалась учебная база")
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='procurement_app'").fetchone():
            conn.execute(
                sql.SQL("CREATE ROLE procurement_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(
                    sql.Literal(os.environ["APP_PASSWORD"])
                )
            )
    print("Миграции", migrate(url))
    storage()
    path = Path("/accounts/demo.json")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute("SELECT set_config('app.org','demo',true)")
        existing = {row[0] for row in conn.execute("SELECT login FROM members")}
        ready = conn.execute("SELECT 1 FROM requests WHERE id='17'").fetchone()
    if complete(existing, bool(ready), path):
        print("Учебная организация уже существует")
        return
    if existing or path.exists():
        raise RuntimeError("Восстановите согласованную пару данных и файла доступа")
    for secret in ("SETUP_ID", "SETUP_SECRET", "MIGRATION_URL", "APP_PASSWORD"):
        os.environ.pop(secret, None)
    subprocess.run([sys.executable, "-m", "scripts.demo", "--out", path], check=True, timeout=180)


if __name__ == "__main__":
    prepare()
