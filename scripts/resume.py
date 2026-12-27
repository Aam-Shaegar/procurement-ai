import argparse
import json
import os
import sys

from scripts.tenant import access, tenant


def main():
    parser = argparse.ArgumentParser(description="Сверка и открытие восстановленной организации")
    parser.add_argument("--org", required=True)
    parser.add_argument("--ticket", required=True)
    args = parser.parse_args()
    records = json.load(sys.stdin)
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        raise ValueError("Нужен массив подтверждений")
    dsn = os.environ["RESTORE_DSN"]
    with tenant(dsn, args.org, require_suspended=True) as conn:
        if not conn.info.dbname.endswith("_restore"):
            raise ValueError("Ожидалась выделенная база восстановления")
        access(conn, args.org, True, args.ticket, records)
    print("Сверка завершена. Компания активна, прежние сеансы и ключи коннектора отозваны")


if __name__ == "__main__":
    main()
