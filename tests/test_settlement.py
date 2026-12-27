from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from procurement.adapters.solver import IntegerCart
from procurement.adapters.spreadsheet import WorkbookExport
from procurement.domain.settlement import Acceptance, Arrival, reconcile
from procurement.domain.types import Allocation, Failure, Policy, Receipt, Role
from procurement.service.approval import ApproveScenario
from procurement.service.carts import CalculateCart
from procurement.service.exchange import Exchange
from procurement.service.ports import ApprovalCommand, Calculation
from procurement.service.requests import RequestsService
from procurement.service.settlement import Settlement
from tests.test_cart_pipeline import prepared
from tests.test_domain import LINE, TODAY
from tests.test_exchange import accounts, split_purchase


def test_reconcile_dates_units_and_money():
    plan = Allocation("B", "X", "Б", "B-88", 5, 1250, D(10000), D(0), TODAY)
    row = Arrival("B", "X", 1200, D(9720), D(200), TODAY + timedelta(days=2))
    fact = Acceptance("F", "doc", "invoice", 0, (row,))
    result = reconcile((plan,), fact, TODAY, row.arrived)
    assert (result.missing, result.late, result.actual) == (50, 1, 9920)
    assert result.differences[0].unit_price_delta == D("0.1")
    assert result.differences[0].late == 2
    with pytest.raises(Failure, match="Дата"):
        reconcile((plan,), fact, TODAY, TODAY)
    with pytest.raises(Failure, match="ровно"):
        reconcile((plan,), replace(fact, rows=(row, row)), TODAY, row.arrived)
    with pytest.raises(Failure, match="нулевой"):
        replace(row, units=0)
    with pytest.raises(Failure, match="исправления"):
        reconcile((plan,), replace(fact, previous=1), TODAY, row.arrived)


def approved_baseline(db, tenant, imports):
    buyer, manager, version = prepared(db, tenant, imports)
    calc = CalculateCart(db, IntegerCart())
    for name, obj in [("base", "current"), ("S8", "cost")]:
        result = calc.execute(buyer, Calculation("17", version, Policy(objective=obj), name), TODAY)
        assert result.total.amount == (10800 if obj == "current" else 10000)
    RequestsService(db).submit(buyer, "17", version, "S8", "Экономия", TODAY)
    ApproveScenario(db).execute(
        manager, ApprovalCommand("17", version, "S8", "Согласовано", True), TODAY
    )
    return buyer, manager, version


def test_realized_savings_revision_and_analytics(db, tenant, imports):
    buyer, manager, version = approved_baseline(db, tenant, imports)
    owner, bridge = accounts(db, buyer.org)
    exchange = Exchange(db, WorkbookExport())
    (draft,) = exchange.export(buyer, "17", version, "S8", "file", TODAY, "file")
    service = Settlement(db)
    exchange.confirm_file(buyer, Receipt(draft["id"], "Ф-1"))
    report = service.view(manager, "17")
    assert report["totals"]["savings"] is None and report["baseline"] == 10800
    (plan,) = report["suppliers"][0]["plan"]
    row = Arrival("M8", plan["offer"], 1250, D(10000), D(0), date.today() + timedelta(days=1))
    fact = Acceptance("F1", draft["id"], "Акт 1", 0, (row,))
    with pytest.raises(Failure, match="файлами"):
        service.record(bridge, fact, TODAY, True)
    with pytest.raises(Failure, match="прав"):
        service.record(manager, fact, TODAY)
    saved = service.record(buyer, fact, TODAY)
    assert service.record(buyer, fact, TODAY) == saved
    assert saved["totals"]["savings"] == 800
    assert service.analytics(owner)["realized"] == 800
    with pytest.raises(Failure, match="ключ"):
        service.record(buyer, replace(fact, reference="Другой"), TODAY)
    with pytest.raises(Failure, match="изменилась"):
        service.record(buyer, replace(fact, key="F2"), TODAY)
    shortage = replace(row, units=1200, goods=D(9500))
    correction = replace(fact, key="F2", previous=1, note="Уточнение", rows=(shortage,))
    amended = service.record(buyer, correction, TODAY)
    assert amended["totals"]["missing"] == 50 and amended["totals"]["savings"] is None
    assert len(amended["history"]) == 2 and amended["totals"]["deviation"] == -500
    with db.transaction(buyer.org) as store:
        assert store.head("17")["phase"] == "received"
        analyst = replace(manager, user="analyst", roles=frozenset({Role.ANALYST}))
        store.add_member(analyst, "disabled", "", buyer.user)
    analytics = service.analytics(analyst)
    assert (
        analytics["actual"] == 9500
        and analytics["completed"] == 1
        and analytics["comparable"] == 0
        and analytics["realized"] is None
    )
    assert analytics["manual_ratio"] == 0.5 and analytics["correction_ratio"] == 0
    with pytest.raises(Failure):
        service.view(analyst, "17")
    with pytest.raises(Failure):
        exchange.status(analyst, "17")


def test_two_supplier_receipt_only_latest_history(db, tenant, imports):
    buyer, manager, version = split_purchase(db, tenant, imports)
    _, bridge = accounts(db, buyer.org)
    exchange = Exchange(db, WorkbookExport())
    receipts = exchange.export(buyer, "17", version, "split", "out", TODAY)
    for d in receipts:
        exchange.confirm(bridge, Receipt(d["id"], "D-" + d["supplier"]))
    service = Settlement(db)
    with db.transaction(buyer.org) as store:
        current = store.one("SELECT current_date today")["today"]
    for i, doc in enumerate(service.view(manager, "17")["suppliers"]):
        (p,) = doc["plan"]
        row = Arrival(p["code"], p["offer"], p["units"], D(p["goods"]), D(p["delivery"]), current)
        fact = Acceptance(f"F{i}", doc["id"], "Акт" + str(i), 0, (row,))
        out = service.record(bridge, fact, TODAY, True)
        assert out["totals"]["complete"] == bool(i)
    assert out["totals"]["actual"] == 11050 and out["totals"]["savings"] is None
    with db.transaction(buyer.org) as store:
        prices = store.history_prices("18", "Центр", LINE)
        assert prices[100][0].amount == D("7.50")
        assert store.history_prices("17", "Центр", LINE) == {}
        assert store.history_prices("18", "Юг", LINE) == {}


def test_matching_baseline_and_timed_out_order(db, tenant, imports):
    buyer, manager, version = prepared(db, tenant, imports)
    calc = CalculateCart(db, IntegerCart())
    for name, policy in [
        ("usual", Policy(objective="current")),
        ("same", Policy(penalty=D("0.00"))),
        ("strict", Policy(0)),
        ("penalty", Policy(penalty=D("1.00"))),
        ("split", Policy(split=True)),
        ("late", Policy(seconds=1e-10)),
    ]:
        calc.execute(buyer, Calculation("17", version, policy, name), TODAY)
    with db.transaction(buyer.org) as store:
        options = {s["id"]: s for s in store.workspace("17", "lead")["scenarios"]}
    assert options["same"]["baseline"] == 10800 and options["same"]["reference_scenario"] == "usual"
    for name in ("strict", "penalty", "split"):
        assert options[name]["baseline"] is None
    limited = options["late"]
    assert limited["active"] and limited["body"]["status"] == "feasible"
    assert D(limited["body"]["gap"]) == 800 and D(limited["body"]["bound"]) == 10000
    assert any("C-58" in reason and "5.8" in reason for reason in limited["body"]["reasons"].values())
    RequestsService(db).submit(buyer, "17", version, "same", "По согласованным условиям", TODAY)
    ApproveScenario(db).execute(
        manager, ApprovalCommand("17", version, "same", "Проверено", True), TODAY
    )
    exchange = Exchange(db, WorkbookExport())
    exchange.export(buyer, "17", version, "same", "E", TODAY, "file")
    assert Settlement(db).view(manager, "17")["baseline"] == options["same"]["baseline"]
