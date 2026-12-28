import argparse
import json
import os
import sys

from scripts.portability import validate_ticket
from scripts.recovery import compare_records
from scripts.tenant import access, tenant


def release(conn, org: str, ticket: str, records: list[dict]) -> str:
    validate_ticket(ticket)
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        raise ValueError("Нужен массив подтверждений")
    if not conn.info.dbname.endswith("_restore"):
        raise ValueError("Ожидалась выделенная база восстановления")
    state = conn.execute("SELECT enabled FROM organizations WHERE org=%s", (org,)).fetchone()
    if not state:
        if (
            records
            or conn.execute(
                """SELECT 1 FROM organizations UNION ALL SELECT 1 FROM members
               UNION ALL SELECT 1 FROM files UNION ALL SELECT 1 FROM drafts LIMIT 1"""
            ).fetchone()
        ):
            raise ValueError("Копия не принадлежит указанной компании или реестр не пуст")
        return "empty"
    if state[0]:
        previous = conn.execute(
            """SELECT kind,details->>'ticket' FROM events WHERE org=%s
            AND kind IN ('suspended','resumed') ORDER BY id DESC LIMIT 1""",
            (org,),
        ).fetchone()
        if previous != ("resumed", ticket) or set(compare_records(conn, org, records)) - {"matched"}:
            raise ValueError("Не совпадают номер обращения или реестр подтверждений")
        return "repeated"
    access(conn, org, True, ticket, records)
    return "active"


def main():
    parser = argparse.ArgumentParser(description="Сверка и открытие восстановленной организации")
    parser.add_argument("--org", required=True)
    parser.add_argument("--ticket", required=True)
    args = parser.parse_args()
    records = json.load(sys.stdin)
    dsn = os.environ["RESTORE_DSN"]
    with tenant(dsn, args.org, allow_unregistered=True) as conn:
        result = release(conn, args.org, args.ticket, records)
    if result == "empty":
        print("Копия до активации. Выпустите новое приглашение владельца")
    else:
        print("Сверка завершена. Компания активна, прежние сеансы и ключи коннектора отозваны")


if __name__ == "__main__":
    main()
