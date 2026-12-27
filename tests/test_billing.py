import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from procurement.domain.types import Failure
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from scripts.contract import subscribe
from tests.test_imports import file_command
from tests.test_sheets import TERMS, workbook


def test_cancel_limit_retry_no_double_charge(db, tenant, imports):
    buyer, _ = tenant
    worker = ImportWorker(imports, SizeIndex)
    cmd = file_command(imports, buyer, workbook())
    job = imports.enqueue(buyer, cmd)
    with db.transaction(buyer.org) as store:
        store.change_job(buyer, job, "cancel")
        store.set_rules(True, 0, "buyer")
    assert not worker.run(buyer.org)
    with db.transaction(buyer.org) as store:
        assert store.billing()["used"] == 0
        store.change_job(buyer, job, "retry")
    assert worker.run(buyer.org)
    with db.transaction(buyer.org) as store:
        assert store.head("17")["number"] == 1
        report = store.job_report(job)
        assert report["state"] == "failed" and report["result"]["required"] == 1
        assert store.billing()["entries"] == []
        store.set_rules(True, 2, "buyer")
        store.change_job(buyer, job, "retry")
    assert worker.run(buyer.org)
    assert imports.enqueue(buyer, cmd) == job
    bad = file_command(imports, buyer, workbook(formula=True), 2)
    imports.enqueue(buyer, bad)
    assert worker.run(buyer.org)
    with db.transaction(buyer.org) as store:
        billing = store.billing()
        assert billing["used"] == 1 and sorted(e["lines"] for e in billing["entries"]) == [0, 1]
        assert store.one("SELECT count(*) n FROM offers")["n"] == 2
        assert store.head("17")["number"] == 3
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction(buyer.org) as store:
        store.db.execute("DELETE FROM usage_entries")


def test_contract_and_concurrent_limit(db, tenant, imports):
    buyer, _ = tenant
    with db.transaction(buyer.org) as store:
        period = store.period()
    params = (
        os.environ["TEST_ADMIN_DSN"],
        buyer.org,
        "test-1",
        "Старт",
        period,
        1,
        Decimal(50),
        Decimal(80),
    )
    subscribe(*params)
    subscribe(*params)
    with pytest.raises(Failure, match="другими условиями"):
        subscribe(*params[:-1], Decimal(100))
    for label, supplier in zip("ab", "АБ", strict=True):
        cmd = file_command(
            imports,
            buyer,
            Path("examples/" + label + ".csv").read_bytes(),
            name=label + ".csv",
            terms=replace(TERMS, supplier=supplier),
        )
        imports.enqueue(buyer, cmd)
    with ThreadPoolExecutor(2) as pool:
        assert all(pool.map(ImportWorker(imports, SizeIndex).run, [buyer.org, buyer.org]))
    with db.transaction(buyer.org) as store:
        assert sorted(row["state"] for row in store.recent_jobs()) == ["done", "failed"]
        billing = store.billing()
        assert billing["used"] == billing["capacity"] == 1
        assert billing["amount"] == 130
        next_month = period.replace(
            year=period.year + (period.month == 12), month=period.month % 12 + 1
        )
        assert store.plan(next_month)["setup"] == 0
        assert store.one("SELECT count(*) n FROM events WHERE kind='limit'")["n"] == 1
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction(buyer.org) as store:
        store.db.execute("DELETE FROM contracts")
