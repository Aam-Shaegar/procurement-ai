import argparse
import os
from datetime import date
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from procurement.domain.types import Failure, Money
from procurement.repository.accounts import Accounts
from procurement.runtime import database_url


def subscribe(
    dsn: str,
    org: str,
    reference: str,
    name: str,
    effective: date,
    allowance: int,
    monthly: Decimal,
    setup: Decimal,
) -> None:
    if (
        effective.day != 1
        or not reference.strip()
        or not name.strip()
        or len(name) > 100
        or not 0 <= allowance <= 100000000
    ):
        raise Failure("Проверьте начало месяца, тариф, основание и лимит")
    Money(monthly)
    Money(setup)
    with psycopg.connect(database_url(dsn), row_factory=dict_row, connect_timeout=5) as conn:
        conn.execute(
            "SELECT set_config('app.org',%s,true),set_config('TimeZone',%s,true)",
            (org, os.getenv("APP_ZONE", "Europe/Moscow")),
        )
        store = Accounts(conn, org)
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s),hashtext('usage'))", (org,))
        store.one("SELECT org FROM organizations WHERE org=%s AND enabled", (org,))
        if effective < store.period():
            raise Failure("Нельзя менять прошлый месяц")
        old = conn.execute(
            "SELECT name,effective,allowance,monthly,setup FROM contracts WHERE org=%s AND reference=%s",
            (org, reference),
        ).fetchone()
        expected = dict(
            name=name, effective=effective, allowance=allowance, monthly=monthly, setup=setup
        )
        if old:
            if old != expected:
                raise Failure("Основание уже использовано с другими условиями", 409)
            return
        contract = conn.execute(
            "SELECT max(effective) latest FROM contracts WHERE org=%s", (org,)
        ).fetchone()
        if contract["latest"] is not None and (setup > 0 or effective <= contract["latest"]):
            raise Failure("Последующий тариф вводится позже и без платы за подключение", 409)
        used = store.one(
            "SELECT coalesce(sum(lines),0) total FROM usage_entries WHERE org=%s AND period=%s",
            (org, effective),
        )["total"]
        if used > allowance:
            raise Failure("Лимит ниже начисленного объёма", 409)
        conn.execute(
            "INSERT INTO contracts(org,reference,name,effective,allowance,monthly,setup) VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (org, reference, name, effective, allowance, monthly, setup),
        )
        store.event(
            "contract-admin",
            "contract",
            org,
            {"effective": effective.isoformat(), "allowance": allowance},
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--effective", type=date.fromisoformat, required=True)
    parser.add_argument("--allowance", type=int, required=True)
    parser.add_argument("--monthly", type=Decimal, required=True)
    parser.add_argument("--setup", type=Decimal, default=Decimal(0))
    subscribe(os.environ["CONTRACT_DSN"], **vars(parser.parse_args()))
