import json
import os
import subprocess
import sys
import time
from pathlib import Path

import boto3
import psycopg
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from psycopg import sql

from procurement.adapters.files import S3
from procurement.repository.migrate import migrate
from scripts.probe import check


def storage():
    endpoint = os.environ["S3_ENDPOINT"]
    bucket = os.environ["S3_BUCKET"]
    setup = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.environ["SETUP_ID"],
        aws_secret_access_key=os.environ["SETUP_SECRET"],
        config=Config(
            connect_timeout=2,
            read_timeout=5,
            retries={"total_max_attempts": 1},
            s3={"addressing_style": "path"},
        ),
    )
    for attempt in range(45):
        try:
            if bucket not in {b["Name"] for b in setup.list_buckets()["Buckets"]}:
                setup.create_bucket(Bucket=bucket)
            break
        except BotoCoreError, ClientError:
            if attempt == 44:
                raise
            time.sleep(2)
    check(S3(endpoint, bucket))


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
