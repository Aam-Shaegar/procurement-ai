from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from threading import Event

import psycopg
import pytest

from procurement.domain.types import Failure, Money, Phase, Policy, Scenario
from procurement.service.approval import ApproveScenario
from procurement.service.ports import ApprovalCommand, Calculation
from procurement.service.requests import RequestsService
from tests.conftest import setup_tenant
from tests.test_domain import TODAY


def test_isolated_and_atomic(db, tenant):
    buyer, _ = tenant
    other, _ = setup_tenant(db)
    service = RequestsService(db)
    assert service.quantity(buyer, "17", 1, "M8", 432) == 2
    with db.transaction(other.org) as store:
        assert store.load_revision("17", 1).revision.lines[0].quantity == 1200
        assert not store.db.execute("SELECT * FROM items WHERE org=%s", (buyer.org,)).fetchall()
        assert store.one("SELECT count(*) n FROM requests")["n"] == 1
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction(buyer.org) as store:
        store.db.execute(
            "INSERT INTO warehouses(org,id,name,division) VALUES(%s,'1','2','3')", (other.org,)
        )
    with pytest.raises(Failure), db.transaction(buyer.org) as store:
        store.event("buyer", "must_rollback", "17", {})
        store.load_revision("17", 1, True)
    with db.transaction(buyer.org) as store:
        assert store.one("SELECT count(*) n FROM events")["n"] == 2
        assert store.one("SELECT count(*) n FROM outbox")["n"] == 2
    with db.pool.connection() as conn:
        assert not conn.execute("SELECT * FROM items").fetchall()


def test_concurrent_revision(db, tenant):
    buyer, manager = tenant
    with db.transaction(buyer.org) as store:
        store.db.execute("UPDATE requests SET phase='review'")
        for n in range(1, 4):
            previous = store.load_revision("17", n, True)
            store.update_quantity(buyer, previous, "M8", 1200 + n)
        store.db.execute("UPDATE requests SET phase='pending'")
    started = Event()

    def approve():
        started.set()
        with pytest.raises(Failure) as failure:
            ApproveScenario(db).execute(
                manager, ApprovalCommand("17", 4, "S8", "Согласовано", True), TODAY
            )
        return failure.value

    with ThreadPoolExecutor() as pool:
        with db.transaction(buyer.org) as store:
            current = store.load_revision("17", 4, True)
            task = pool.submit(approve)
            assert started.wait(2)
            store.update_quantity(buyer, current, "M8", 1440)
        error = task.result(timeout=5)
    assert error.status == 409 and error.details["current"] == 5
    assert error.details["changes"][0]["changes"]["quantity"] == {"before": 1203, "after": 1440}
    with db.transaction(buyer.org) as store:
        assert store.load_revision("17", 5).selected is None
        assert not store.db.execute("SELECT * FROM decisions").fetchall()


def test_version_and_outbox(db, tenant):
    buyer, _ = tenant
    command = Calculation("17", 1, Policy(), "S8")
    result = Scenario("infeasible", (), Money(Decimal(0)), 0, Decimal(0), {"M8": 1200}, {})
    with db.transaction(buyer.org) as store:
        store.db.execute("UPDATE requests SET phase='review'")
        store.save_scenario(buyer, command, result)
        store.save_scenario(buyer, command, result)
        assert store.scenario("17", 1, "S8") == (command.policy, result)
        assert store.load_revision("17", 1).phase == Phase.READY
        assert store.one("SELECT count(*) n FROM outbox")["n"] == 2
    RequestsService(db).quantity(buyer, "17", 1, "M8", 99)
    with pytest.raises(Failure), db.transaction(buyer.org) as store:
        store.save_scenario(buyer, replace(command, key="S9"), result)
    with db.transaction(buyer.org) as store:
        assert store.one("SELECT count(*) n FROM scenarios")["n"] == 1
