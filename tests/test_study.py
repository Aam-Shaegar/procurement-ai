from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import psycopg
import pytest
from openpyxl import load_workbook

from procurement.domain.study import study
from procurement.domain.types import Allocation, Failure, Money, Policy, Scenario
from procurement.repository.settlement import SettlementRepository
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from tests.test_catalog import staff
from tests.test_company import company
from tests.test_domain import REQUEST
from tests.test_enrollment import activate
from tests.test_enrollment import enrollment as enrollment

DAY = "2022-10-10"
DUE = "2022-10-31"


def test_historical_purchase_uses_only_original_prices_and_cannot_create_orders(
    enrollment, db, monkeypatch
):
    org, code, browser, services = enrollment
    owner = browser()
    activate(owner, code)
    buyer = staff(owner, browser, "buyer", ["buyer", "expert"], "fasteners")
    lead = staff(owner, browser, "lead", ["manager"], "fasteners")
    finance = staff(owner, browser, "finance", ["accountant"], "fasteners")

    def upload(name):
        data = Path(f"examples/{name}.csv").read_bytes()
        file = buyer.post("/v1/files", files={"file": (name + ".csv", data)}).raise_for_status().json()
        return file, {k: file["preview"][0][k] for k in ("sheet", "header", "mapping")}

    file, layout = upload("demand")
    payload = {
        "id": "H1",
        "title": "Проверка болтов",
        "warehouse": "main",
        "pilot_date": DAY,
        "due": DUE,
        "suppliers": ["А", "Б", "В"],
        "file_id": file["id"],
        "layout": layout,
    }
    for change in (
        {"due": "2022-10-01"},
        {
            "pilot_date": str(services.today() + timedelta(days=2)),
            "due": str(services.today() + timedelta(days=3)),
        },
    ):
        assert buyer.post("/v1/requests", json={**payload, **change}).status_code == 422
    assert buyer.post("/v1/requests", json=payload).status_code == 201
    assert buyer.get("/v1/requests").json()[0]["pilot_date"] == DAY
    blocked = Mock(side_effect=AssertionError("Закрытая заявка не обращается к рабочим подсказкам"))
    for name in ("identities", "template", "history_prices"):
        monkeypatch.setattr(SettlementRepository, name, blocked)
    monkeypatch.setattr(type(services.reviews.ranker), "score", blocked)
    worker = ImportWorker(services.imports, SizeIndex)
    version = {"request_id": "H1", "revision": 1}
    for source, supplier in zip(("a", "b", "c"), payload["suppliers"], strict=True):
        file, layout = upload(source)
        request = {
            **version,
            "file_id": file["id"],
            "layout": layout,
            "digest": file["digest"],
            "terms": {
                "supplier": supplier,
                "valid": DAY,
                "arrival": DUE,
                "freight": {"amount": "1800" if supplier == "А" else "0"},
                "included": True,
                "vat": 0,
            },
        }
        early = {**request, "terms": {**request["terms"], "arrival": "2022-10-09"}}
        assert buyer.post("/v1/imports", json=early).status_code == 422
        job = buyer.post("/v1/imports", json=request).raise_for_status().json()
        assert worker.run(org)
        report = buyer.get(job["report"]).raise_for_status().json()
        assert report["state"] == "done" and report["result"]["template"] == 0
        version["revision"] = report["result"]["revision"]
    matched = buyer.post("/v1/matches", json={**version, "code": "M8-40"}).raise_for_status().json()
    assert matched["mode"] == "rules"
    for pair in matched["pairs"]:
        if pair["offer"]["sku"] in ("A-88", "B-88"):
            choice = {
                "offer": pair["offer"]["id"],
                "code": "M8-40",
                "note": "Проверен паспорт",
                "verdict": "exact",
            }
            answer = buyer.post("/v1/reviews", json={**version, "choices": [choice]}).raise_for_status()
            version["revision"] = answer.json()["revision"]
    assert version["revision"] == 6
    blocked.assert_not_called()
    for key, objective in (("current", "current"), ("minimum", "cost"), ("other", "suppliers")):
        task = (
            buyer.post(
                "/v1/scenarios", json={**version, "key": key, "policy": {"objective": objective}}
            )
            .raise_for_status()
            .json()
        )
        assert services.calculations.run(org, services.today())
        assert buyer.get(task["report"]).json()["state"] == "done"
    details = lead.get("/v1/requests/H1").raise_for_status().json()
    assert (
        details["request"]["pilot_date"] == DAY
        and details["summary"]["covered"] == 1
        and details["summary"]["expired"] == 0
    )
    scenarios = {s["id"]: s for s in details["scenarios"]}
    assert Decimal(scenarios["minimum"]["body"]["total"]["amount"]) == 10000
    assert Decimal(scenarios["minimum"]["baseline"]) == 10800 and scenarios["minimum"]["active"]
    query = {"revision": 6, "scenario": "minimum"}
    path = "/v1/requests/H1/comparison.xlsx"
    assert finance.get(path, params=query).status_code == 403
    result = lead.get(path, params=query).raise_for_status()
    book = load_workbook(BytesIO(result.content))
    assert "Не является заказом" in book.active["A1"].value
    assert book.active["B4"].value == "10.10.2022"
    assert book.active["B20"].value == 800 and book["Результат"]["B3"].value == "Б"
    assert book.active["B26"].value == "current"
    digest = book.active["B25"].value
    assert len(digest) == 64 and all(c.data_type != "f" for sheet in book for row in sheet for c in row)
    other = buyer.get(path, params={**query, "scenario": "other"}).raise_for_status()
    assert load_workbook(BytesIO(other.content)).active["B25"].value == digest
    blank = "/v1/requests/H1/measurements.xlsx"
    assert finance.get(blank, params=query).status_code == 403
    paired = load_workbook(BytesIO(buyer.get(blank, params=query).raise_for_status().content))
    assert paired.sheetnames == ["Замеры", "Как заполнить"]
    for row in (2, 3):
        assert paired.active[f"A{row}"].value is None
        assert list(paired.active.values)[row - 1][3:7] == (digest, DAY, 1, 3)
    assert not any(
        "Мастерская" in str(cell.value) or "M8-40" in str(cell.value) or "10800" == str(cell.value)
        for sheet in paired
        for row in sheet
        for cell in row
    )
    assert buyer.get(path, params={**query, "revision": 5}).status_code == 409
    decision = {**version, "scenario": "minimum", "comment": "Не отправлять"}
    assert buyer.post("/v1/submissions", json=decision).status_code == 409
    assert lead.post("/v1/approvals", json={**decision, "approve": True}).status_code == 409
    assert finance.get("/v1/orders.xlsx", params={**version, "scenario": "minimum"}).status_code == 409

    def attempt(channel):
        return finance.post(
            "/v1/exports",
            json={**version, "scenario": "minimum", "channel": channel, "key": "blocked"},
        )

    assert attempt("onec").status_code == 403
    settings = {**company(owner), "onec": True}
    assert owner.put("/v1/settings/company", json=settings).status_code == 204
    for channel in ("file", "onec"):
        assert attempt(channel).status_code == 409
    metrics = owner.get("/v1/analytics").json()
    assert metrics["requests"] == metrics["completed"] == metrics["pairs"] == metrics["manual"] == 0
    with db.transaction(org) as store:
        for name in ("identities", "templates", "drafts", "exports", "decisions"):
            assert (
                store.one(
                    psycopg.sql.SQL("SELECT count(*) n FROM {}").format(psycopg.sql.Identifier(name))
                )["n"]
                == 0
            )
        assert store.one("SELECT count(*) n FROM usage_entries")["n"] == 3
        assert store.one("SELECT count(*) n FROM events WHERE kind='prediction'")["n"] == 0
        assert store.one("SELECT count(*) n FROM events WHERE kind='pilot_matches'")["n"] == 1
        with pytest.raises(psycopg.errors.CheckViolation), store.db.transaction():
            store.db.execute("UPDATE requests SET phase='pending' WHERE id='H1'")
        with pytest.raises(psycopg.errors.RaiseException), store.db.transaction():
            store.db.execute("UPDATE requests SET pilot_date=NULL WHERE id='H1'")


def test_pilot_fingerprint_depends_on_inputs_and_not_random_ids():
    day = date(2022, 10, 10)
    request = replace(REQUEST, pilot_date=day)
    result = Scenario("partial", (), Money(Decimal(0)), 0, Decimal(0), {}, {})
    price = {"digest": "c" * 64, "terms": {"supplier": "А"}, "layout": {"sheet": "Лист 1"}, "errors": 0}

    def compute(change=request, policy=None, source=price):
        return study(
            change, "choice", policy or Policy(), result, Decimal(3), "base", "a" * 64, [source]
        )

    report = compute()
    assert report.missing == ("Б", "В") and report.difference is None
    other_id = replace(request, id="new", number=8, lines=(replace(request.lines[0], source="FILE2"),))
    assert compute(other_id).scope == report.scope
    for variant in (
        compute(replace(request, pilot_date=day - timedelta(days=1))),
        compute(policy=Policy(split=True)),
        compute(source={**price, "digest": "b" * 64}),
        compute(replace(request, lines=(replace(request.lines[0], quantity=111),))),
    ):
        assert variant.scope != report.scope
    with pytest.raises(Failure):
        compute(REQUEST)


def test_difference_requires_complete_estimate_and_clean_import():
    day = date(2022, 10, 10)
    request = replace(REQUEST, pilot_date=day, suppliers=("А",))
    line = Allocation("M8", "one", "А", "A-88", 12, 1200, Decimal(9000), Decimal(1800), day)
    full = Scenario("optimal", (line,), Money(Decimal(10800)), 0, Decimal(0), {}, {})

    def difference(result=full, errors=0, baseline=Decimal(10000)):
        price = {"digest": "a" * 64, "terms": {"supplier": "А"}, "layout": {}, "errors": errors}
        value = study(request, "choice", Policy(), result, baseline, "base", "b" * 64, [price])
        return value.difference

    assert difference() == -800
    assert difference(errors=1) is None
    assert difference(baseline=None) is None
    assert difference(replace(full, uncovered={"M8": 1})) is None
    assert difference(replace(full, rows=())) is None
    for status in ("incomplete", "partial", "timeout", "infeasible"):
        assert difference(replace(full, status=status)) is None
