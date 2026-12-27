import os
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

import psycopg
import pytest
from openpyxl import load_workbook

from procurement.adapters.results import period_workbook
from procurement.adapters.spreadsheet import WorkbookExport
from procurement.domain.reporting import bounds, summarize_period
from procurement.domain.settlement import Acceptance, Arrival
from procurement.domain.types import Failure, Receipt, Role
from procurement.service.exchange import Exchange
from procurement.service.settlement import Settlement
from tests.conftest import setup_tenant
from tests.test_domain import TODAY
from tests.test_exchange import accounts, split_purchase

END = date(2024, 3, 5)
START = date(2023, 12, 31)


def test_period_bounds():
    assert bounds(END, None, None) == (date(2023, 4, 1), END)
    assert bounds(END, END, END) == (END, END)
    assert bounds(END, date(2019, 4, 1), END) == (date(2019, 4, 1), END)
    for start, end in (
        (END, START),
        (START, None),
        (None, END),
        (START, END + timedelta(days=1)),
        (date(1899, 12, 31), date(1900, 1, 1)),
        (date(2019, 3, 31), END),
    ):
        with pytest.raises(Failure):
            bounds(END, start, end)


def test_report_distinguishes_negative_zero_and_absent_savings():
    order = {
        "closed": START,
        "baseline": Decimal("12.35"),
        "actual": Decimal("12.35"),
        "planned": Decimal("10.50"),
        "missing": 0,
        "excess": 0,
        "late": 1,
    }
    rows = [
        order,
        {**order, "closed": date(2024, 2, 29), "actual": Decimal("12.39")},
        {**order, "closed": END, "excess": 1},
        {**order, "closed": END, "missing": 4},
        {**order, "closed": END, "missing": 3, "baseline": None},
    ]
    report = summarize_period("=7*9", END, START, END, rows)
    assert [m.month.month for m in report.months] == [12, 1, 2, 3]
    assert [m.totals.savings for m in report.months] == [0, None, Decimal("-0.04"), None]
    assert [m.totals.completed for m in report.months] == [1, 0, 1, 3]
    totals = report.totals
    assert (totals.completed, totals.comparable, totals.without_baseline, totals.different_volume) == (
        5,
        2,
        1,
        2,
    )
    assert totals.late == 5 and totals.planned == Decimal("52.50")
    assert totals.actual == Decimal("61.79") and totals.baseline == Decimal("24.70")
    assert totals.matched_actual == Decimal("24.74") and totals.savings == Decimal("-0.04")
    book = load_workbook(BytesIO(period_workbook(report)))
    assert book.sheetnames == ["Итоги", "По месяцам", "Как читать"]
    assert book.active["A1"].value == "=7*9" and book.active["A1"].data_type == "s"
    assert book.active["B14"].value == -0.04
    assert [row[-1] for row in list(book["По месяцам"].values)[1:]] == [0, None, -0.04, None]
    assert all(c.data_type != "f" for sheet in book for row in sheet for c in row)
    empty = summarize_period("Пусто", END, START, END, [])
    assert empty.totals.actual == 0 and empty.totals.savings is None
    sheet = load_workbook(BytesIO(period_workbook(empty))).active
    assert sheet["B14"].value is None and sheet["B6"].value == 0


def test_reporting_date_is_stable_across_receipt_changes_and_scoped_to_company(db, tenant, imports):
    buyer, manager, version = split_purchase(db, tenant, imports)
    owner, bridge = accounts(db, buyer.org)
    exchange = Exchange(db, WorkbookExport())
    receipts = exchange.export(buyer, "17", version, "split", "out", TODAY)
    for draft in receipts:
        exchange.confirm(bridge, Receipt(draft["id"], "Z-" + draft["supplier"]))
    service = Settlement(db)
    with db.transaction(buyer.org) as store:
        today = store.one("SELECT current_date today")["today"]
        analyst = replace(manager, user="analyst", roles=frozenset({Role.ANALYST}))
        store.add_member(analyst, "disabled", "", buyer.user)
    for i, doc in enumerate(service.view(manager, "17")["suppliers"]):
        (p,) = doc["plan"]
        row = Arrival(
            p["code"], p["offer"], p["units"], Decimal(p["goods"]), Decimal(p["delivery"]), today
        )
        fact = Acceptance(f"F{i}", doc["id"], "Акт" + str(i), 0, (row,))
        service.record(bridge, fact, TODAY, True)
        assert service.period(analyst, today, today, today).totals.completed == i
    last = today.replace(day=1) - timedelta(days=1)
    with psycopg.connect(os.environ["TEST_ADMIN_DSN"]) as conn:
        assert conn.info.dbname.endswith("_test")
        conn.execute(
            """UPDATE acceptances SET recorded=(CASE WHEN id='F1' THEN %s::date ELSE %s::date END
             + time '12:00') AT TIME ZONE %s WHERE org=%s""",
            (last, last.replace(day=1) - timedelta(days=1), db.zone, buyer.org),
        )
    corrected = replace(
        fact, key="Z", previous=1, note="Доставка", rows=(replace(row, delivery=row.delivery + 10),)
    )
    service.record(bridge, corrected, TODAY, True)
    period = service.period(analyst, today)
    assert period == service.period(manager, today) == service.period(owner, today)
    assert period.totals.actual == service.analytics(analyst)["actual"] == 11060
    assert period.months[-2].totals == period.totals and period.totals.without_baseline == 1
    assert period.months[-1].totals.completed == 0
    assert service.period(analyst, today, last, last).totals == period.totals
    assert service.period(analyst, today, today, today).totals.completed == 0
    _, other = setup_tenant(db)
    assert service.period(other, today).totals.completed == 0
    with pytest.raises(Failure, match="прав"):
        service.period(bridge, today)
    with pytest.raises(Failure, match="Права изменились"):
        service.period(replace(analyst, epoch=analyst.epoch + 1), today)
