import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from time import monotonic

import psycopg
from cryptography.fernet import InvalidToken

from procurement.adapters.files import S3
from procurement.runtime import endpoint
from scripts.archive import Archive, pg_environment, snapshot, tables, validate_file


def isolation(db: str, objects: S3, manifest: dict, confirmation: str):
    bucket = objects.bucket
    if (
        db == manifest["source"]
        or bucket == manifest["bucket"]
        or not db.endswith("_restore")
        or not bucket.endswith("-restore")
        or confirmation != f"{db}/{bucket}"
    ):
        raise ValueError("Нужны новые БД *_restore и бакет *-restore с явным подтверждением")
    if objects.client.list_objects_v2(Bucket=bucket, MaxKeys=1).get("KeyCount", 0):
        raise ValueError("Целевой бакет занят")
    versions = objects.client.list_object_versions(Bucket=bucket, MaxKeys=1)
    if versions.get("Versions") or versions.get("DeleteMarkers"):
        raise ValueError("Обнаружена история целевого бакета")


def pause(conn):
    totals = {}
    if conn.execute("SELECT to_regclass('public.enrollments')").fetchone()[0]:
        totals["enrollments"] = conn.execute("DELETE FROM enrollments").rowcount
    for table, command in [
        ("sessions", "DELETE FROM sessions"),
        ("connectors", "DELETE FROM connectors"),
        (
            "members",
            "UPDATE members SET epoch=epoch+1, last_counter=greatest(last_counter,floor(extract(epoch from now())/30)::bigint)",
        ),
        ("organizations", "UPDATE organizations SET enabled=false WHERE enabled"),
    ]:
        totals[table] = conn.execute(command).rowcount
    return totals


def restore(archive: Archive, dsn: str, objects: S3, confirmation: str, org: str = "") -> dict:
    manifest = archive.inspect()
    with pg_environment(dsn) as (db, env):
        isolation(db, objects, manifest, confirmation)
        with psycopg.connect(dsn) as conn:
            if (
                tables(conn)
                or conn.execute(
                    "SELECT 1 FROM pg_class WHERE relnamespace='public'::regnamespace"
                ).fetchone()
            ):
                raise ValueError("Целевая база занята")
        for item, data in archive.files(manifest):
            objects.client.put_object(
                Bucket=objects.bucket,
                Key=item["org"] + "/" + item["digest"],
                Body=data,
                ContentType="application/octet-stream",
                IfNoneMatch="*",
            )
            validate_file(item, objects.get(item["org"], item["digest"]))
        command = [
            "pg_restore",
            "--dbname",
            db,
            "--no-password",
            "--no-owner",
            "--exit-on-error",
            "--single-transaction",
        ]
        with subprocess.Popen(command, stdin=subprocess.PIPE, env=env) as proc:
            if proc.stdin is None:
                raise RuntimeError("Нет потока восстановления")
            with proc.stdin:
                for part in archive.stream(manifest):
                    proc.stdin.write(part)
            if proc.wait() != 0:
                raise RuntimeError("Команда восстановления завершилась ошибкой")
    with psycopg.connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SET LOCAL row_security=off")
        counts = snapshot(conn)
        if counts != manifest["tables"]:
            raise ValueError("Содержимое таблиц не совпадает. Запуск запрещён")
        if org and conn.execute("SELECT 1 FROM organizations WHERE org<>%s", (org,)).fetchone():
            raise ValueError("В копии есть данные другой организации. Запуск запрещён")
        held = pause(conn)
    return {**summary(manifest), "quarantine": held}


def summary(manifest):
    rows = manifest["tables"]
    return {
        "snapshot": manifest["snapshot"],
        "profiled": "profile" in manifest,
        "tables": len(rows),
        "rows": sum(total for total, _ in rows.values()),
        "files": len(manifest["objects"]),
        "drafts": rows["drafts"][0],
        "receipts": rows["receipts"][0],
        "acceptances": rows["acceptances"][0] if "acceptances" in rows else 0,
    }


def reconcile(conn, org: str, records: list[dict]) -> dict:
    if not conn.info.dbname.endswith("_restore"):
        raise ValueError("Используйте изолированное восстановление")
    if not conn.execute("SELECT 1 FROM organizations WHERE org=%s AND NOT enabled", (org,)).fetchone():
        raise ValueError("Ожидалась приостановленная организация")
    return compare_records(conn, org, records)


def compare_records(conn, org: str, records: list[dict]) -> dict:
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        raise ValueError("Нужен массив подтверждений")
    external = {}
    for entry in records:
        if (
            set(entry) != {"key", "number", "posted"}
            or type(entry["posted"]) is not bool
            or not isinstance(entry["key"], str)
            or not entry["key"]
            or not isinstance(entry["number"], str)
            or not entry["number"]
            or entry["key"] in external
        ):
            raise ValueError("Недопустимый формат или повтор внешнего ключа")
        external[entry["key"]] = (entry["number"], entry["posted"])
    internal = {
        key: (number, posted) if number else None
        for key, number, posted in conn.execute(
            "SELECT d.id,r.number,r.posted FROM drafts d LEFT JOIN receipts r ON r.org=d.org AND r.draft=d.id WHERE d.org=%s",
            (org,),
        )
    }
    counts: Counter[str] = Counter()
    for key in internal.keys() | external.keys():
        if key not in internal:
            counts["extra_external"] += 1
        elif key not in external:
            counts["unconfirmed" if internal[key] is None else "missing_external"] += 1
        elif internal[key] != external[key]:
            counts["conflict"] += 1
        else:
            counts["matched"] += 1
    return dict(counts)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("backup", "verify", "restore", "compare"))
    parser.add_argument("path", type=Path)
    parser.add_argument("--target", default="")
    parser.add_argument("--org")
    parser.add_argument("--profile-stdin", action="store_true")
    args = parser.parse_args()
    start = monotonic()
    if args.action == "compare":
        from procurement.runtime import database_url

        with psycopg.connect(database_url(os.environ["RESTORE_DSN"])) as conn:
            result = reconcile(conn, args.org, json.loads(args.path.read_text()))
        print(json.dumps(result, sort_keys=True))
        if set(result) - {"matched"}:
            raise SystemExit(2)
        return
    settings = json.loads(sys.stdin.buffer.read(1024)) if args.profile_stdin else {}
    if "key" in settings and args.action != "verify":
        raise ValueError("Внешний ключ допустим только для проверки")
    profile = settings.get("profile", "")
    if args.profile_stdin and not profile:
        raise ValueError("Требуется идентификатор комплекта восстановления")
    key = settings.get("key") or os.environ["BACKUP_KEY"]
    archive = Archive(args.path, key.encode(), profile)
    if args.action == "verify":
        report = summary(archive.inspect())
    else:
        objects = S3(endpoint(os.environ["S3_ENDPOINT"]), os.environ["S3_BUCKET"])
        if args.action == "backup":
            report = summary(archive.create(os.environ["BACKUP_DSN"], objects))
        else:
            report = restore(archive, os.environ["RESTORE_DSN"], objects, args.target, args.org or "")
    print(json.dumps({**report, "elapsed_s": round(monotonic() - start, 3)}, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except InvalidToken:
        sys.exit("Копия повреждена или не совпадает ключ архива")
    except ValueError as error:
        sys.exit(str(error))
