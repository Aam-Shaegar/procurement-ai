import argparse
import json
import os
import sys
from pathlib import Path

from procurement.adapters.files import S3
from procurement.runtime import endpoint
from scripts.portability import inspect_export, validate_ticket
from scripts.recovery import compare_records
from scripts.tenant import access, export, tenant


def readiness(conn) -> str:
    if conn.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running') LIMIT 1").fetchone():
        return "busy"
    if conn.execute(
        """SELECT 1 FROM drafts d LEFT JOIN receipts r ON (r.org,r.draft)=(d.org,d.id)
        WHERE d.state<>'received' OR r.draft IS NULL OR r.posted LIMIT 1"""
    ).fetchone():
        return "unconfirmed"
    return "available"


def switch(conn, org: str, enabled: bool, ticket: str, records: list[dict] | None = None) -> str:
    validate_ticket(ticket)
    if conn.info.user != "procurement_lifecycle":
        raise ValueError("Нужна служебная роль управления доступом")
    state = conn.execute("SELECT enabled FROM organizations WHERE org=%s", (org,)).fetchone()
    if not state:
        raise ValueError("Организация не найдена")
    kind = "resumed" if enabled else "suspended"
    if state[0] == enabled:
        last = conn.execute(
            """SELECT kind,details->>'ticket' FROM events WHERE org=%s
            AND kind IN ('suspended','resumed') ORDER BY id DESC LIMIT 1""",
            (org,),
        ).fetchone()
        if last == (kind, ticket):
            if enabled and conn.info.dbname.endswith("_restore"):
                if records is None or set(compare_records(conn, org, records)) - {"matched"}:
                    raise ValueError("Повтор открытия требует совпадающего реестра подтверждений")
            return kind
        raise ValueError("Состояние изменено другой операцией. Проверьте журнал")
    if not enabled:
        status = readiness(conn)
        if status != "available":
            return status
    elif records is not None and not conn.info.dbname.endswith("_restore"):
        raise ValueError("Внешняя сверка допустима в восстановленном контуре")
    access(conn, org, enabled, ticket, records)
    return kind


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("prepare", "suspend", "reopen", "export"))
    parser.add_argument("--org", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--records", action="store_true")
    args = parser.parse_args()
    validate_ticket(args.ticket)
    org = args.org
    if args.action == "export":
        path = Path("/transfer/data")
        with tenant(os.environ["EXPORT_DSN"], org, require_suspended=True, read_only=True) as conn:
            if conn.info.user != "procurement_export":
                raise ValueError("Нужна отдельная роль выгрузки")
            objects = S3(endpoint(os.environ["S3_ENDPOINT"]), os.environ["S3_BUCKET"])
            export(conn, objects, org, path)
        result = inspect_export(path)
    else:
        external = None
        if args.records:
            external = json.load(sys.stdin)
            if (
                args.action != "reopen"
                or not isinstance(external, list)
                or not all(isinstance(row, dict) for row in external)
            ):
                raise ValueError("Проверьте массив подтверждений")
        with tenant(os.environ["LIFECYCLE_DSN"], org) as conn:
            if args.action == "prepare":
                status = conn.execute(
                    "SELECT enabled FROM organizations WHERE org=%s", (org,)
                ).fetchone()
                state = readiness(conn) if status and status[0] else "inactive"
            else:
                state = switch(conn, org, args.action == "reopen", args.ticket, external)
        result = {"state": state}
    print(json.dumps({**result, "ticket": args.ticket}))


if __name__ == "__main__":
    main()
