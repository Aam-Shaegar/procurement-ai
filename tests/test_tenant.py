import os
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from procurement.adapters.spreadsheet import WorkbookExport
from procurement.domain.types import Failure, Receipt
from procurement.service.exchange import Exchange
from procurement.service.operations import Operations
from scripts.tenant import ORDER, access, erase, export
from scripts.tenant import tenant as maintenance
from tests.conftest import setup_tenant
from tests.test_domain import TODAY
from tests.test_exchange import accounts
from tests.test_settlement import approved_baseline


def test_private_exit(db, tenant, imports, tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    dsn = os.environ["TEST_ADMIN_DSN"]
    buyer, _, version = approved_baseline(db, tenant, imports)
    org = buyer.org
    admin, _ = accounts(db, org)
    exchange = Exchange(db, WorkbookExport())
    token = exchange.token(admin, "bridge")
    bridge = exchange.authenticate(token)
    (draft,) = exchange.export(buyer, "17", version, "S8", "exit", TODAY)
    exchange.confirm(bridge, Receipt(draft["id"], "D-1"))
    other, _ = setup_tenant(db)
    original = Path("examples/b.csv").read_bytes()
    source = imports.upload(other, "b.csv", original)
    imports.upload(buyer, "b.csv", original)
    with (
        pytest.raises(ValueError, match="приостановите"),
        maintenance(dsn, org, require_suspended=True),
    ):
        pytest.fail()
    with maintenance(dsn, org) as conn:
        access(conn, org, False, "lab-stop")
    with pytest.raises(Failure):
        exchange.authenticate(token)
    with pytest.raises(Failure):
        exchange.status(buyer, "17")
    assert not Operations(db).publish(org)
    with maintenance(dsn, org) as conn:
        access(conn, org, True, "lab-reconnect")
    with pytest.raises(Failure):
        exchange.authenticate(token)
    with pytest.raises(Failure, match="Права изменились"):
        exchange.status(buyer, "17")
    with db.transaction(org) as store:
        buyer = store.actor(buyer.user, True)
    assert exchange.status(buyer, "17")[0]["number"] == "D-1"
    with maintenance(dsn, org) as conn:
        access(conn, org, False, "lab-stop-2")
    path = tmp_path / "export"
    objects = imports.objects
    with maintenance(dsn, org, require_suspended=True) as conn:
        report = export(conn, objects, org, path)
        assert not {"sessions", "connectors", "access_windows", "enrollments"}.intersection(
            report["tables"]
        )
        data = (path / "members.jsonl").read_text()
        assert "password_hash" not in data and "second_factor" not in data and other.org not in data
        assert report["tables"]["receipts"][0] == 1
        assert (path / "originals" / source["digest"]).read_bytes() == original
        assert erase(conn, objects, org, path, "lab-end")["mode"] == "preview"
        with pytest.raises(ValueError, match="Подтверждение"):
            erase(conn, objects, org, path, "lab-end", other.org + "/lab-end")
        assert objects.get(org, source["digest"]) == original
        assert erase(conn, objects, org, path, "lab-end", org + "/lab-end")["mode"] == "erased"
    with psycopg.connect(dsn) as conn:
        for table in ORDER:
            assert not conn.execute(
                sql.SQL("SELECT 1 FROM {} WHERE org=%s").format(sql.Identifier(table)), (org,)
            ).fetchone()
    with pytest.raises(Failure):
        objects.get(org, source["digest"])
    assert objects.get(other.org, source["digest"]) == original
    with db.transaction(other.org) as store:
        assert store.head("17")["number"] == 1
