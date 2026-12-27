from dataclasses import replace
from pathlib import Path

import pytest

from procurement.domain.imports import ImportCommand, Layout
from procurement.domain.types import Failure
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from procurement.service.requests import RequestsService
from tests.conftest import setup_tenant
from tests.test_domain import REQUEST
from tests.test_sheets import TERMS, workbook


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
    original = imports.objects.get(buyer.org, command.digest)
    try:
        imports.objects.put(buyer.org, command.digest, b"changed")
        assert ImportWorker(imports, SizeIndex).run(buyer.org)
        with db.transaction(buyer.org) as store:
            assert store.job_report(job)["state"] == "failed"
            assert not store.db.execute("SELECT id FROM offers").fetchall()
    finally:
        imports.objects.put(buyer.org, command.digest, original)


def test_template_changed_between_requests(db, tenant, imports):
    buyer, _ = tenant
    RequestsService(db).create(buyer, replace(REQUEST, id="18", number=1), "Вторая заявка")
    first = file_command(imports, buyer, workbook())
    second = replace(file_command(imports, buyer, workbook(True)), request_id="18")
    previous = imports.enqueue(buyer, first)
    key = imports.enqueue(buyer, second)
    worker = ImportWorker(imports, SizeIndex)
    assert worker.run(buyer.org) and worker.run(buyer.org)
    with db.transaction(buyer.org) as store:
        assert store.job_report(previous)["state"] == "done"
        report = store.job_report(key)
        assert report["state"] == "failed" and report["result"]["status"] == 409
        assert store.template("А")["mapping"]["price"] == 3
        assert store.current("18").batches == {}
        assert store.one("SELECT count(*) n FROM usage_entries")["n"] == 1
    with pytest.raises(Failure, match="структура"):
        imports.enqueue(buyer, second)
    assert imports.enqueue(buyer, replace(second, accept_changes=True)) == key
    assert worker.run(buyer.org)
    with db.transaction(buyer.org) as store:
        assert store.job_report(key)["result"]["template"] == 2
        assert store.template("А")["mapping"]["price"] == 2
        assert store.current("18").batches == {"А": key}
        assert store.one("SELECT count(*) n FROM usage_entries")["n"] == 2
