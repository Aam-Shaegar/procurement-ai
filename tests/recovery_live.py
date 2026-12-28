import json
import os
import secrets
from contextlib import contextmanager
from time import monotonic

import psycopg
import pytest
from cryptography.fernet import Fernet, InvalidToken
from psycopg import sql
from psycopg.conninfo import make_conninfo

from procurement.adapters.files import S3
from scripts.archive import Archive
from scripts.recovery import reconcile, restore
from scripts.resume import release


@contextmanager
def separate_restore(imports):
    admin = os.environ["TEST_ADMIN_DSN"]
    if os.getenv("APP_ENV") != "test" or not imports.objects.bucket.endswith("-test"):
        raise ValueError("Разрешена только учебная копия")
    prefix = "trial" + secrets.token_hex(8)
    db = prefix + "_restore"
    objects = S3(os.environ["S3_ENDPOINT"], prefix + "-restore")
    with psycopg.connect(admin, autocommit=True) as conn:
        if not conn.info.dbname.endswith("_test"):
            raise ValueError("Нужна отдельная тестовая БД")
        source = make_conninfo(admin, host=conn.info.host, port=conn.info.port, user=conn.info.user)
        target = make_conninfo(source, dbname=db)
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(db)))
        try:
            objects.client.create_bucket(Bucket=objects.bucket)
            try:
                yield source, target, objects, db + "/" + objects.bucket
            finally:
                for page in objects.client.get_paginator("list_objects_v2").paginate(
                    Bucket=objects.bucket
                ):
                    for row in page.get("Contents", []):
                        objects.client.delete_object(Bucket=objects.bucket, Key=row["Key"])
                objects.client.delete_bucket(Bucket=objects.bucket)
        finally:
            conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(db)))


def drill(tmp_path, imports, external: dict):
    with separate_restore(imports) as (source, target, objects, confirmation):
        archive = Archive(tmp_path / "snapshot", Fernet.generate_key())
        initial = monotonic()
        manifest = archive.create(source, imports.objects)
        copied = monotonic()
        part = archive.path / "db-0"
        original = part.read_bytes()
        part.write_bytes(original[:10])
        with pytest.raises(InvalidToken):
            restore(archive, target, objects, confirmation)
        assert not objects.client.list_objects_v2(Bucket=objects.bucket).get("KeyCount", 0)
        part.write_bytes(original)
        started = monotonic()
        result = restore(archive, target, objects, confirmation)
        result["restore_seconds"] = round(monotonic() - started, 3)
        result["backup_seconds"] = round(copied - initial, 3)
        result["comparison"] = 0
        with psycopg.connect(target) as conn:
            assert not conn.execute(
                "SELECT 1 FROM sessions UNION ALL SELECT 1 FROM connectors UNION ALL SELECT 1 FROM enrollments UNION ALL SELECT 1 FROM organizations WHERE enabled"
            ).fetchone()
            for org, records in external.items():
                assert reconcile(conn, org, records) == {"matched": len(records)}
                assert reconcile(conn, org, records[:-1]).get("missing_external") == 1
                conflict = [dict(row, posted=not row["posted"]) for row in records]
                assert reconcile(conn, org, conflict) == {"conflict": len(records)}
                for bad in (None, {}, "", [None], [""]):
                    with pytest.raises(ValueError, match="массив"):
                        reconcile(conn, org, bad)
                result["comparison"] += len(records)
            assert (
                conn.execute("SELECT count(*) FROM usage_entries").fetchone()[0]
                == manifest["tables"]["usage_entries"][0]
            )
        with pytest.raises(ValueError, match="занят"):
            restore(archive, target, objects, confirmation)
        for org, records in external.items():
            with psycopg.connect(target) as conn:
                assert release(conn, org, "resume-101", records) == "active"
            with psycopg.connect(target) as conn:
                assert release(conn, org, "resume-101", records) == "repeated"
                for ticket, bad in (("other", records), ("resume-101", records[:-1])):
                    with pytest.raises(ValueError, match="реестр"):
                        release(conn, org, ticket, bad)
                assert (
                    conn.execute(
                        "SELECT count(*) FROM events WHERE org=%s AND kind='resumed' AND details->>'ticket'='resume-101'",
                        (org,),
                    ).fetchone()[0]
                    == 1
                )
                with pytest.raises(ValueError):
                    release(conn, "missing-company", "resume-101", [])
        print("Пробное восстановление", json.dumps(result, sort_keys=True))
    return result


def test_restore(tmp_path, imports, tenant):
    from procurement.adapters.spreadsheet import WorkbookExport
    from procurement.domain.types import Receipt
    from procurement.service.exchange import Exchange
    from tests.test_domain import TODAY
    from tests.test_exchange import accounts
    from tests.test_settlement import approved_baseline

    db = imports.database
    buyer, _, version = approved_baseline(db, tenant, imports)
    owner, bridge = accounts(db, buyer.org)
    exchange = Exchange(db, WorkbookExport())
    token = exchange.token(owner, "bridge")
    bridge = exchange.authenticate(token)
    (draft,) = exchange.export(buyer, "17", version, "S8", "restore", TODAY)
    key = draft["id"]
    exchange.confirm(bridge, Receipt(key, "D-01", False))
    record = {"key": key, "number": "D-01", "posted": False}
    result = drill(tmp_path, imports, {buyer.org: [record]})
    assert result["comparison"] == 1
