import os
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from procurement.adapters.ranking import RemoteRanker, relevance
from procurement.adapters.solver import IntegerCart
from procurement.domain.prices import Price, compare
from procurement.domain.types import Failure, Money, Policy, Verdict
from procurement.service.approval import ApproveScenario
from procurement.service.calculations import Calculations
from procurement.service.carts import CalculateCart
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from procurement.service.ports import ApprovalCommand, Calculation
from procurement.service.requests import RequestsService
from procurement.service.reviews import Review, ReviewService
from tests.test_domain import TODAY
from tests.test_imports import file_command
from tests.test_sheets import TERMS, workbook


def prepared(db, tenant, imports):
    buyer, manager = tenant
    with db.transaction(buyer.org) as store:
        store.db.execute(
            "UPDATE members SET roles=ARRAY['buyer','expert','accountant'] WHERE login='buyer'"
        )
        expert = store.actor("buyer", True)
    worker = ImportWorker(imports, SizeIndex)
    service = ReviewService(db, RemoteRanker("", ""), relevance)
    for i, (name, supplier) in enumerate(zip("abc", "АБВ", strict=True), 1):
        terms = replace(
            TERMS, supplier=supplier, freight=TERMS.freight if i == 1 else Money(Decimal(0))
        )
        data = workbook() if i == 1 else Path(f"examples/{name}.csv").read_bytes()
        command = file_command(imports, expert, data, i, "a.xlsx" if i == 1 else name + ".csv", terms)
        imports.enqueue(expert, command)
        assert worker.run(expert.org)
    version = 4
    for pair in service.match(expert, "17", version, "M8")["pairs"]:
        if pair.offer.supplier != "В":
            choice = Review("M8", pair.offer.id, Verdict.EXACT, "Проверил паспорт")
            version = service.review(expert, "17", version, [choice])
    return expert, manager, version


def calculated(db, tenant, imports):
    buyer, manager, version = prepared(db, tenant, imports)
    queue = Calculations(db, CalculateCart(db, IntegerCart()))
    for key, tolerance in [("S8", 5), ("S9", 0)]:
        command = Calculation("17", version, Policy(tolerance), key)
        assert queue.enqueue(buyer, command) == key
        assert queue.enqueue(buyer, command) == key
        assert queue.run(buyer.org, TODAY)
        assert queue.report(buyer, key)["state"] == "done"
    with db.transaction(buyer.org) as store:
        assert store.scenario("17", version, "S8")[1].total.amount == 10000
        assert store.scenario("17", version, "S9")[1].total.amount == 10800
        assert len(store.scenario("17", version, "S8")[1].reasons) == 2
    RequestsService(db).submit(buyer, "17", version, "S8", "Экономия 800", TODAY)
    approval = ApprovalCommand("17", version, "S8", "Подтверждаю", True)
    ApproveScenario(db).execute(manager, approval, TODAY)
    return buyer, manager, version


def test_pr01_pr02_to_approval(db, tenant, imports):
    buyer, manager, version = calculated(db, tenant, imports)
    RequestsService(db).quantity(buyer, "17", version, "M8", 1250)
    with pytest.raises(Failure, match="изменилась"):
        ApproveScenario(db).execute(
            manager, ApprovalCommand("17", version, "S8", "Подтверждаю", True), TODAY
        )


def test_compare():
    observations = [Price(str(i), Decimal(v)) for i, v in enumerate([99, 101, 100])]
    assert compare(Decimal(100), observations)["status"] == "typical"
    assert compare(Decimal(200), observations)["sources"] == ["0", "1", "2"]
    assert compare(Decimal(200), observations[:2])["status"] == "insufficient"


@pytest.mark.parametrize(
    "field,value",
    [("{total,amount}", "1.00"), ("{rows,0,delivery}", "20.00"), ("{rows,0,sku}", "другой")],
)
def test_export_recomputes_order_before_release(db, tenant, imports, field, value):
    from procurement.adapters.spreadsheet import WorkbookExport
    from procurement.service.exchange import Exchange

    buyer, _, version = calculated(db, tenant, imports)
    with psycopg.connect(os.environ["TEST_ADMIN_DSN"]) as repair:
        assert repair.info.dbname.endswith("_test")
        assert (
            repair.execute(
                "UPDATE scenarios SET body=jsonb_set(body,%s::text[],to_jsonb(%s::text)) WHERE org=%s AND id='S8'",
                (field, value, buyer.org),
            ).rowcount
            == 1
        )
    with pytest.raises(Failure, match="повторную проверку") as error:
        Exchange(db, WorkbookExport()).export(buyer, "17", version, "S8", "E1", TODAY)
    assert error.value.status == 409
    with db.transaction(buyer.org) as store:
        assert store.head("17")["phase"] == "approved"
        assert not store.list_drafts("17")
