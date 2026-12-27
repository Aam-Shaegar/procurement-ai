from dataclasses import replace

import pytest

from procurement.adapters.solver import IntegerCart
from procurement.domain.types import Failure, Policy
from procurement.service.calculations import Calculations
from procurement.service.carts import CalculateCart
from procurement.service.ports import Calculation
from tests.test_cart_pipeline import prepared
from tests.test_domain import TODAY


def queue(db, tenant, imports):
    owner, _, version = prepared(db, tenant, imports)
    service = Calculations(db, CalculateCart(db, IntegerCart()))
    command = Calculation("17", version, Policy(5), "queued")
    service.enqueue(owner, command)
    return owner, service, command


def test_replaced_worker_cannot_finish(db, tenant, imports):
    buyer, service, command = queue(db, tenant, imports)
    with db.transaction(buyer.org) as store:
        _, first, _ = store.take_calculation()
    service.manage(buyer, command.key, "cancel")
    service.manage(buyer, command.key, "retry")
    with db.transaction(buyer.org) as store:
        _, second, _ = store.take_calculation()
        assert second == first + 1
    with pytest.raises(Failure, match="изменено"):
        service.service.execute(buyer, command, TODAY, attempt=first)
    with db.transaction(buyer.org) as store:
        assert not store.db.execute("SELECT id FROM scenarios").fetchall()
        assert store.job_report(command.key)["state"] == "running"
    assert service.service.execute(buyer, command, TODAY, attempt=second).total.amount == 10000
    with db.transaction(buyer.org) as store:
        assert store.job_report(command.key)["state"] == "done"
        assert store.one("SELECT count(*) n FROM scenarios")["n"] == 1


def test_interrupted_jobs_stop_and_explicit_retry(db, tenant, imports):
    buyer, service, command = queue(db, tenant, imports)
    for expected in [1, 2, 3]:
        with db.transaction(buyer.org) as store:
            _, attempt, _ = store.take_calculation()
            assert attempt == expected
            store.db.execute(
                "UPDATE jobs SET lease=now()-interval '1 second' WHERE id=%s", (command.key,)
            )
    assert not service.run(buyer.org, TODAY)
    report = service.report(buyer, command.key)
    assert report["state"] == "failed" and report["attempt"] == 3
    assert "прерыван" in report["result"]["message"]
    service.manage(buyer, command.key, "retry")
    with pytest.raises(Failure):
        service.enqueue(buyer, replace(command, policy=Policy(0)))
    assert service.run(buyer.org, TODAY)
    report = service.report(buyer, command.key)
    assert report["state"] == "done" and report["attempt"] == 4
