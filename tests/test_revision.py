from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from procurement.adapters.ranking import RemoteRanker, relevance
from procurement.adapters.solver import IntegerCart
from procurement.adapters.spreadsheet import WorkbookExport
from procurement.domain.types import Failure, Phase, Policy, Verdict
from procurement.service.approval import ApproveScenario
from procurement.service.carts import CalculateCart
from procurement.service.exchange import Exchange
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from procurement.service.ports import ApprovalCommand, Calculation
from procurement.service.requests import RequestsService
from procurement.service.reviews import Review, ReviewService
from tests.test_domain import REQUEST, TODAY
from tests.test_exchange import accounts
from tests.test_imports import file_command
from tests.test_sheets import TERMS


def test_pr07_exact_versions_price_change_and_new_approval(db, tenant, imports):
    buyer, manager = tenant
    with db.transaction(buyer.org) as store:
        store.db.execute(
            "UPDATE members SET roles=ARRAY['buyer','expert','accountant'] WHERE login='buyer'"
        )
        member = store.actor("buyer", True)
    _, bridge = accounts(db, buyer.org)
    requests = RequestsService(db)
    worker = ImportWorker(imports, SizeIndex)
    reviews = ReviewService(db, RemoteRanker("", ""), relevance)
    carts = CalculateCart(db, IntegerCart())
    approvals = ApproveScenario(db)
    exchange = Exchange(db, WorkbookExport())

    def upload(identifier, key, supplier, number, price=None):
        data = Path(f"examples/{key}.csv").read_bytes()
        if price:
            data = data.replace(b";750;", f";{price};".encode())
        cmd = file_command(
            imports, member, data, number, key + ".csv", replace(TERMS, supplier=supplier)
        )
        imports.enqueue(member, replace(cmd, request_id=identifier))
        assert worker.run(member.org)

    requests.create(member, replace(REQUEST, id="previous", number=1), "Первая закупка")
    upload("previous", "a", "А", 1)
    (pair,) = reviews.match(member, "previous", 2, "M8")["pairs"]
    reviews.review(
        member, "previous", 2, [Review("M8", pair.offer.id, Verdict.EXACT, "Проверил паспорт")]
    )
    for i, (key, supplier) in enumerate(zip("abc", "АБВ", strict=True), 1):
        upload("17", key, supplier, i)

    def send(version, key, expected):
        result = carts.execute(member, Calculation("17", version, Policy(5), key), TODAY)
        assert result.total.amount == Decimal(expected)
        assert requests.submit(member, "17", version, key, "Проверено", TODAY) == Phase.PENDING
        return ApprovalCommand("17", version, key, "Согласовано", True)

    old = send(4, "S4", 10800)
    with db.transaction(manager.org) as store:
        assert store.load_revision("17", 4).selected == "S4"
    assert requests.quantity(member, "17", 4, "M8", 1250) == 5
    with pytest.raises(Failure) as stale:
        approvals.execute(manager, old, TODAY)
    assert stale.value.status == 409 and stale.value.details["current"] == 5
    assert stale.value.details["changes"][0]["changes"]["quantity"] == {"before": 1200, "after": 1250}
    for number in [4, 5]:
        with pytest.raises(Failure) as blocked:
            exchange.export(member, "17", number, "S4", "export", TODAY)
        assert blocked.value.status == 409
    assert not exchange.pending(bridge)
    awaiting = send(5, "S5", 11550)
    assert (
        approvals.execute(manager, replace(awaiting, approve=False, comment="Проверьте цену"), TODAY)
        == Phase.REVIEW
    )
    upload("17", "a", "А", 5, 790)
    with pytest.raises(Failure) as replaced:
        approvals.execute(manager, awaiting, TODAY)
    assert replaced.value.status == 409 and replaced.value.details["current"] == 6
    current = send(6, "S6", 12070)
    for _ in range(2):
        assert approvals.execute(manager, current, TODAY) == Phase.APPROVED
    with db.transaction(manager.org) as store:
        assert store.one("SELECT count(*) n FROM decisions WHERE phase='approved'")["n"] == 1
        assert store.scenario("17", 4, "S4")[1].total.amount == 10800
        assert store.scenario("17", 5, "S5")[1].total.amount == 11550
    assert not exchange.pending(bridge)
