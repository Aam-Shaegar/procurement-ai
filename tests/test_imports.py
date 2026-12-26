import os
from dataclasses import replace
from pathlib import Path

import pytest

from procurement.adapters.files import S3, SheetReader
from procurement.domain.imports import ImportCommand, Layout
from procurement.domain.types import Failure
from procurement.service.imports import Imports, ImportWorker
from procurement.service.matching import SizeIndex
from tests.conftest import setup_tenant
from tests.test_sheets import TERMS, workbook


@pytest.fixture
def imports(db):
    bucket = os.getenv("S3_BUCKET", "")
    if not bucket.endswith("-test"):
        pytest.skip("Требуется тестовый бакет S3")
    return Imports(db, S3(os.environ["S3_ENDPOINT"], bucket), SheetReader())


def file_command(imports, buyer, data, revision=1, name="a.xlsx", terms=TERMS):
    file = imports.upload(buyer, name, data)
    page = file["preview"][0]
    layout = Layout(page["sheet"], page["header"], page["mapping"])
    return ImportCommand("17", revision, file["id"], file["digest"], layout, terms)


def test_pr04_and_idempotency(db, tenant, imports):
    buyer, _ = tenant
    worker = ImportWorker(imports, SizeIndex)
    first = file_command(imports, buyer, workbook())
    key = imports.enqueue(buyer, first)
    assert worker.run(buyer.org)
    assert imports.enqueue(buyer, first) == key
    with db.transaction(buyer.org) as store:
        report = store.job_report(key)
        assert report["state"] == "done" and report["processed"] == 1
        assert report["result"]["revision"] == 2
        (pair,) = store.for_snapshot(store.load_revision("17", 2))
        assert pair.offer.price.amount == 750
    changed = file_command(imports, buyer, workbook(True, True), 2)
    with pytest.raises(Failure, match="структура") as conflict:
        imports.enqueue(buyer, changed)
    assert conflict.value.status == 409
    updated = imports.enqueue(buyer, replace(changed, accept_changes=True))
    assert worker.run(buyer.org)
    with db.transaction(buyer.org) as store:
        report = store.job_report(updated)
        assert report["state"] == "done" and report["result"]["template"] == 2
        assert report["errors"] == 1 and report["issues"][0]["detail"][0]["cell"] == "C3"
        (pair,) = store.for_snapshot(store.load_revision("17", 3))
        assert pair.offer.price is None and pair.offer.source == "Прайс!C3"
    other, _ = setup_tenant(db)
    with pytest.raises(Failure, match="не найден"):
        imports.enqueue(other, changed)
    with db.transaction(other.org) as store:
        assert not store.db.execute("SELECT id FROM offers").fetchall()


def test_resume(db, tenant, imports):
    buyer, _ = tenant
    command = file_command(imports, buyer, Path("examples/c.csv").read_bytes(), name="c.csv")
    key = imports.enqueue(buyer, command)

    class Crash(SizeIndex):
        seen = 0

        def candidates(self, offer):
            self.seen += 1
            if self.seen == 2:
                raise RuntimeError("interrupted")
            return super().candidates(offer)

    with pytest.raises(RuntimeError, match="interrupted"):
        ImportWorker(imports, Crash, 1).run(buyer.org)
    with db.transaction(buyer.org) as store:
        assert store.job_report(key)["processed"] == 1
        assert store.load_revision("17", 1).batches == {}
        store.db.execute("UPDATE jobs SET lease=now()-interval '1 second'")
    assert ImportWorker(imports, SizeIndex, 1).run(buyer.org)
    with db.transaction(buyer.org) as store:
        report = store.job_report(key)
        assert (report["attempt"], report["processed"], report["state"]) == (2, 2, "done")
        assert store.one("SELECT count(*) n FROM offers")["n"] == 2
        assert len(store.for_snapshot(store.load_revision("17", 2))) == 2


def test_bad_digest(db, tenant, imports):
    buyer, _ = tenant
    command = file_command(imports, buyer, Path("examples/b.csv").read_bytes(), name="b.csv")
    with pytest.raises(Failure, match="сумма"):
        imports.enqueue(buyer, replace(command, digest="0" * 64))
    job = imports.enqueue(buyer, command)
    imports.objects.put(buyer.org, command.digest, b"changed")
    assert ImportWorker(imports, SizeIndex).run(buyer.org)
    with db.transaction(buyer.org) as store:
        assert store.job_report(job)["state"] == "failed"
        assert not store.db.execute("SELECT id FROM offers").fetchall()
