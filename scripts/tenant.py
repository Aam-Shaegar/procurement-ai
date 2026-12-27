import argparse
import hashlib
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql

from procurement.adapters.files import S3
from procurement.runtime import database_url, endpoint
from scripts.archive import new_folder, tables, validate_file
from scripts.recovery import reconcile

ORDER = (
    "enrollments",
    "access_windows",
    "sessions",
    "connectors",
    "seen",
    "notices",
    "outbox",
    "events",
    "arrivals",
    "acceptances",
    "receipts",
    "drafts",
    "exports",
    "decisions",
    "scenarios",
    "reviews",
    "identities",
    "errors",
    "candidates",
    "offers",
    "usage_entries",
    "jobs",
    "revisions",
    "items",
    "catalogs",
    "requests",
    "templates",
    "files",
    "contracts",
    "members",
    "warehouses",
    "organizations",
)
SKIP = {"sessions", "access_windows", "connectors", "outbox", "enrollments"}


@contextmanager
def tenant(dsn: str, org: str, *, require_suspended=False):
    if not re.fullmatch(r"[\w-]{1,64}", org):
        raise ValueError("Неверный код организации")
    with psycopg.connect(database_url(dsn)) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        conn.execute("SET LOCAL lock_timeout='10s'")
        conn.execute("SELECT set_config('app.org',%s,true)", (org,))
        if conn.info.user == "procurement_app" or set(tables(conn)) - {"migrations"} != set(ORDER):
            raise ValueError("Нужны служебная роль и проверенная версия схемы")
        row = conn.execute(
            "SELECT enabled FROM organizations WHERE org=%s FOR UPDATE", (org,)
        ).fetchone()
        if not row:
            raise ValueError("Организация не найдена")
        if require_suspended and row[0]:
            raise ValueError("Сначала приостановите организацию")
        yield conn


def access(conn, org: str, enabled: bool, ticket: str, external: list[dict] | None = None) -> None:
    if not re.fullmatch(r"[\w.-]{3,80}", ticket):
        raise ValueError("Укажите основание операции")
    if enabled and conn.info.dbname.endswith("_restore"):
        if external is None or set(reconcile(conn, org, external)) - {"matched"}:
            raise ValueError("Нужен подтверждённый результат внешней сверки")
    if not conn.execute(
        "UPDATE organizations SET enabled=%s WHERE org=%s AND enabled<>%s", (enabled, org, enabled)
    ).rowcount:
        raise ValueError("Организация уже в указанном состоянии")
    conn.execute("UPDATE members SET epoch=epoch+1 WHERE org=%s", (org,))
    conn.execute("DELETE FROM sessions WHERE org=%s", (org,))
    conn.execute("DELETE FROM connectors WHERE org=%s", (org,))
    conn.execute("DELETE FROM enrollments WHERE org=%s", (org,))
    event = conn.execute(
        "INSERT INTO events(org,actor,kind,subject,details) VALUES(%s,current_user,%s,%s,jsonb_build_object('ticket',%s::text)) RETURNING id",
        (org, "resumed" if enabled else "suspended", org, ticket),
    ).fetchone()[0]
    conn.execute("INSERT INTO outbox(org,event) VALUES(%s,%s)", (org, event))


def dataset(conn, org: str, path: Path | None):
    hashes = {}
    for name in ORDER:
        if name in SKIP:
            continue
        query = sql.SQL(
            "SELECT (to_jsonb(t)-'password_hash'-'second_factor'-'last_counter')::text COLLATE \"C\" AS entry FROM {} t WHERE org=%s ORDER BY entry"
        ).format(sql.Identifier(name))
        digest = hashlib.sha256()
        count = 0
        with conn.cursor(name="export_rows") as rows:
            rows.execute(query, (org,))
            output = (path / (name + ".jsonl")).open("xb") if path else None
            try:
                for (line,) in rows:
                    data = (line + "\n").encode()
                    digest.update(data)
                    count += 1
                    if output:
                        output.write(data)
            finally:
                if output:
                    output.close()
        hashes[name] = [count, digest.hexdigest()]
    return hashes


def inventory(conn, org):
    return [
        {"org": org, "digest": digest, "length": length}
        for digest, length in conn.execute(
            "SELECT digest,length FROM files WHERE org=%s ORDER BY digest", (org,)
        )
    ]


def export(conn, objects: S3, org: str, folder: Path) -> dict:
    new_folder(folder)
    new_folder(folder / "originals")
    items = inventory(conn, org)
    for item in items:
        data = objects.get(org, item["digest"])
        validate_file(item, data)
        (folder / "originals" / item["digest"]).write_bytes(data)
    report = {"version": 1, "org": org, "tables": dataset(conn, org, folder), "files": items}
    (folder / "manifest.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    return report


def object_history(objects: S3, org: str):
    client = objects.client
    args = {"Bucket": objects.bucket, "Prefix": org + "/"}
    versioning = client.get_bucket_versioning(Bucket=objects.bucket)
    versioned = versioning.get("Status") in {"Enabled", "Suspended"}
    pages = client.get_paginator("list_object_versions" if versioned else "list_objects_v2")
    entries = []
    for page in pages.paginate(**args):
        for kind in ("Versions", "DeleteMarkers") if versioned else ("Contents",):
            for item in page.get(kind, []):
                if not item["Key"].startswith(args["Prefix"]):
                    raise ValueError("Область бакета не совпадает с организацией")
                entry = {"Key": item["Key"]}
                if versioned:
                    entry["VersionId"] = item["VersionId"]
                entries.append(entry)
    return entries


def erase(conn, objects: S3, org: str, folder: Path, ticket: str, confirmation: str = "") -> dict:
    if not re.fullmatch(r"[\w.-]{3,80}", ticket):
        raise ValueError("Требуется основание удаления")
    if (
        conn.execute(
            "SELECT 1 FROM organizations WHERE org=%s AND NOT enabled FOR UPDATE", (org,)
        ).fetchone()
        is None
    ):
        raise ValueError("Приостановите обслуживание")
    report = json.loads((folder / "manifest.json").read_text())
    if (
        report.get("org") != org
        or report.get("tables") != dataset(conn, org, None)
        or report.get("files") != inventory(conn, org)
    ):
        raise ValueError("Данные изменились после выгрузки")
    for item in report["files"]:
        validate_file(item, (folder / "originals" / item["digest"]).read_bytes())
    for name, (_, expected) in report["tables"].items():
        with (folder / (name + ".jsonl")).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Выгрузка повреждена")
    entries = object_history(objects, org)
    receipt = {"ticket": ticket, "entries": len(entries), "tables": len(ORDER), "mode": "preview"}
    if not confirmation:
        return receipt
    if confirmation != org + "/" + ticket:
        raise ValueError("Подтверждение не соответствует основанию и организации")
    conn.execute("UPDATE requests SET selected=NULL WHERE org=%s", (org,))
    for name in ORDER:
        conn.execute(sql.SQL("DELETE FROM {} WHERE org=%s").format(sql.Identifier(name)), (org,))
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    for entry in entries:
        objects.client.delete_object(Bucket=objects.bucket, **entry)
    if object_history(objects, org):
        raise RuntimeError("Удаление объектов не подтверждено")
    return {**receipt, "mode": "erased"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("suspend", "resume", "export", "erase"))
    parser.add_argument("--org", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--confirm", default="")
    parser.add_argument("--external", type=Path)
    args = parser.parse_args()
    action = args.action
    with tenant(
        os.environ["TENANT_DSN"], args.org, require_suspended=action in {"export", "erase"}
    ) as conn:
        if action in {"suspend", "resume"}:
            external = json.loads(args.external.read_text()) if args.external else None
            access(conn, args.org, action == "resume", args.ticket, external)
            result = {"mode": action, "ticket": args.ticket}
        else:
            if not args.folder:
                raise ValueError("Задайте закрытый каталог выгрузки")
            objects = S3(endpoint(os.environ["S3_ENDPOINT"]), os.environ["S3_BUCKET"])
            if action == "export":
                report = export(conn, objects, args.org, args.folder)
                result = {
                    "ticket": args.ticket,
                    "files": len(report["files"]),
                    "tables": len(report["tables"]),
                }
            else:
                result = erase(conn, objects, args.org, args.folder, args.ticket, args.confirm)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
