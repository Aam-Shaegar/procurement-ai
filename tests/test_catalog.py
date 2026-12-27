from dataclasses import replace
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook

from procurement.domain.catalog import Assortment, CatalogSpec, Category
from procurement.domain.imports import Layout
from procurement.domain.normalize import demand_lines, preview, validate_layout
from procurement.domain.rules import judge
from procurement.domain.types import Failure, Line, Verdict
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from tests.test_domain import LINE, REQUEST, TODAY, A
from tests.test_enrollment import activate
from tests.test_enrollment import enrollment as enrollment
from tests.test_journey import spreadsheet

CABLE = Category("cable", "Кабель", "м", ("Сечение, мм²", "Материал"))
SPEC = CatalogSpec("cable", "м", "C-2", (("Сечение, мм²", "2.5"), ("Материал", "Cu")))
WIRE = Line("C-2", "Кабель силовой", 100, SPEC, "м")
DEMAND = ["Код", "Наименование", "Единица", "Количество", "Сечение, мм²", "Материал"]
PRICE = ["Артикул", "Название", "Единица", "Фасовка", "Цена", "Остаток", "Сечение, мм²", "Материал"]


@pytest.mark.parametrize(
    "changes",
    [
        {"code": "fasteners"},
        {"code": "none"},
        {"code": "all"},
        {"code": "9id"},
        {"code": "a/b"},
        {"name": "Крепёж"},
        {"name": "=SUM(1)"},
        {"unit": " "},
        {"unit": "м\u0000"},
        {"unit": "а" * 25},
        {"fields": ()},
        {"fields": ("Марка", "марка.")},
        {"fields": ("Шаг", "Кол-во")},
        {"fields": ("Stock",)},
        {"fields": ("Код заказчика",)},
        {"fields": ("+опасное",)},
        {"fields": tuple(str(i) for i in range(9))},
    ],
)
def test_invalid_category(changes):
    with pytest.raises(Failure):
        replace(CABLE, **changes)


def test_archive_is_not_a_schema_rewrite():
    enabled = Assortment((CABLE,), ("fasteners", "cable"), "cable")
    archived = replace(enabled, active=("fasteners",), default="fasteners")
    enabled.replace_by(archived)
    with pytest.raises(Failure, match="недоступна"):
        archived.get("cable")
    assert archived.get("cable", active=False) == CABLE
    for changes in (
        {"active": ()},
        {"default": "absent"},
        {"categories": (CABLE, CABLE)},
        {"categories": (CABLE, replace(CABLE, code="other"))},
    ):
        with pytest.raises(Failure):
            replace(enabled, **changes)
    with pytest.raises(Failure, match="описания"):
        enabled.replace_by(replace(enabled, categories=(replace(CABLE, unit="км"),)))


def test_explicit_code_does_not_override_attributes_or_units():
    offer = replace(A, spec=SPEC)
    assert judge(WIRE, offer, None).verdict == Verdict.REVIEW
    assert judge(WIRE, offer, Verdict.EXACT).verdict == Verdict.EXACT
    for changed in (
        replace(SPEC, reference="other"),
        replace(SPEC, unit="мм"),
        replace(SPEC, category="wire"),
        replace(SPEC, properties=(("Сечение, мм²", "2.5"), ("Материал", "cu"))),
        replace(SPEC, properties=(("Другая характеристика", "2.5"), ("Материал", "Cu"))),
    ):
        for verdict in (Verdict.EXACT, Verdict.ANALOG):
            assert judge(WIRE, replace(offer, spec=changed), verdict).verdict == Verdict.REJECT
    blank = replace(SPEC, properties=(("Сечение, мм²", "2.5"), ("Материал", "")))
    assert judge(WIRE, replace(offer, spec=blank), Verdict.ANALOG).verdict == Verdict.REVIEW
    assert judge(LINE, offer, Verdict.EXACT).verdict == Verdict.REJECT
    assert judge(WIRE, A, Verdict.EXACT).verdict == Verdict.REJECT
    with pytest.raises(Failure):
        replace(REQUEST, lines=(WIRE,))
    with pytest.raises(Failure):
        replace(REQUEST, category=CABLE.code, definition=CABLE, lines=(LINE, WIRE))
    with pytest.raises(Failure):
        replace(WIRE, unit="км")
    with pytest.raises(Failure):
        replace(WIRE, spec=blank)


def test_attributes_identify_a_single_candidate_without_guessing():
    offer = replace(A, spec=replace(SPEC, reference=""))
    index = SizeIndex((WIRE,), [{"code": "C-2", "spec": SPEC, "sku": offer.sku}])
    (pair,) = index.candidates(offer)
    assert pair.code == WIRE.code and pair.offer.spec == SPEC and pair.verdict == Verdict.REVIEW
    other = replace(WIRE, code="C-3", spec=replace(SPEC, reference="C-3"))
    ambiguous = SizeIndex((WIRE, other), [])
    assert ambiguous.candidates(offer) == ()
    assert ambiguous.candidates(replace(offer, spec=replace(SPEC, reference="C-5"))) == ()
    assert ambiguous.candidates(replace(offer, spec=SPEC))[0].code == "C-2"


def test_catalog_demand_requires_exact_unit_and_columns():
    rows = [DEMAND, ["C-2", "Кабель силовой", "м", "100", "2.5", "Cu"]]
    sheet = preview({"Лист": rows}, CABLE, True)[0]
    layout = Layout(sheet["sheet"], sheet["header"], sheet["mapping"])
    assert demand_lines(layout, rows, "id", CABLE) == (replace(WIRE, source="id/Лист!D2"),)
    for index, value in [(2, "М"), (2, "мм"), (3, "9.5"), (4, ""), (5, "=A2")]:
        record = rows[1].copy()
        record[index] = value
        with pytest.raises(Failure, match="строка 2"):
            demand_lines(layout, [DEMAND, record], "id", CABLE)
    with pytest.raises(Failure, match="Материал"):
        validate_layout(
            replace(layout, mapping={k: v for k, v in layout.mapping.items() if k != "field_2"}),
            rows,
            True,
            CABLE,
        )
    with pytest.raises(Failure):
        validate_layout(layout, rows, True)


def catalog_changes(version=1):
    return {
        "config_version": version,
        "default": "cable",
        "active": ["cable", "fasteners"],
        "categories": [
            {"code": "cable", "name": "Кабель", "unit": "м", "fields": ["Сечение, мм²", "Материал"]}
        ],
    }


def staff(owner, browser, name, roles, category="cable"):
    result = owner.post(
        "/v1/settings/invitations",
        json={"login": name, "roles": roles, "limit": "20000", "category": category},
    )
    person = browser()
    activate(person, result.raise_for_status().json()["code"])
    return person


def test_company_custom_category_through_xlsx_and_receipt(enrollment, db, monkeypatch):
    org, code, browser, services = enrollment
    owner = browser()
    activate(owner, code)
    path = "/v1/settings/assortment"
    assert owner.put(path, json=catalog_changes()).status_code == 204
    assert owner.put(path, json=catalog_changes()).status_code == 409
    assert (
        owner.put(
            path,
            json={
                **catalog_changes(2),
                "categories": [],
                "active": ["fasteners"],
                "default": "fasteners",
            },
        ).status_code
        == 409
    )
    assert (
        owner.post(
            "/v1/settings/invitations",
            json={"login": "lead", "limit": "5000", "roles": ["manager"], "category": "absent"},
        ).status_code
        == 404
    )
    buyer = staff(owner, browser, "buyer", ["buyer", "operator", "expert"])
    manager = staff(owner, browser, "lead", ["manager"])
    finance = staff(owner, browser, "settle", ["accountant"])
    limited = staff(owner, browser, "other-lead", ["manager"], "fasteners")
    assert buyer.put(path, json=catalog_changes(2)).status_code == 403
    assert buyer.get("/v1/me").json()["assortment"]["default"] == "cable"

    def forbidden(*args):
        raise AssertionError("Пользовательские характеристики не передают модели крепежа")

    monkeypatch.setattr(type(services.reviews.ranker), "score", forbidden)
    monkeypatch.setattr("procurement.adapters.ranking.features", forbidden)

    def upload(title, rows, demand=False):
        file = (
            buyer.post(
                "/v1/files",
                params={"category": "cable", "demand": demand},
                files={"file": (title + ".xlsx", spreadsheet(title, rows))},
            )
            .raise_for_status()
            .json()
        )
        page = file["preview"][0]
        assert page["mapping"]["field_1"] == page["headers"].index("Сечение, мм²")
        assert page["mapping"]["field_2"] == page["headers"].index("Материал")
        return file, {k: page[k] for k in ("sheet", "header", "mapping")}

    file, layout = upload(
        "Потребность", [DEMAND, ["C-2", "Кабель силовой", "м", "100", "2.5", "Cu"]], True
    )
    request = {
        "category": "cable",
        "file_id": file["id"],
        "layout": layout,
        "id": "W",
        "due": str(TODAY),
        "title": "Линия освещения",
        "suppliers": ["Склад", "Завод"],
        "warehouse": "main",
    }
    assert buyer.post("/v1/requests", json={**request, "warehouse": "nowhere"}).status_code == 422
    assert buyer.post("/v1/requests", json=request).status_code == 201
    assert buyer.get("/v1/requests").json()[0]["category"] == "cable"
    blank = "/v1/templates.xlsx"
    assert manager.get(blank).status_code == 403
    assert buyer.get(blank, params={"revision": 1}).status_code == 422
    assert buyer.get(blank, params={"request_id": "W", "revision": 1}).status_code == 409
    assert (
        buyer.get(blank, params={"request_id": "W", "revision": 2, "category": "cable"}).status_code
        == 409
    )
    workbook = load_workbook(
        BytesIO(
            buyer.get(blank, params={"category": "cable", "demand": True}).raise_for_status().content
        )
    )
    assert workbook.active.max_row == 1
    assert [cell.value for cell in workbook.active[1]] == DEMAND
    workbook.active.append(["0002", "Контрольная позиция", "м", 20, "2.5", "Cu"])
    sample = BytesIO()
    workbook.save(sample)
    test_file = (
        buyer.post(
            "/v1/files?category=cable&demand=true", files={"file": ("проверка.xlsx", sample.getvalue())}
        )
        .raise_for_status()
        .json()
    )
    assert test_file["preview"][0]["sample"][1][0] == "0002"
    workbook = load_workbook(
        BytesIO(
            buyer.get(blank, params={"category": "cable", "request_id": "W", "revision": 1})
            .raise_for_status()
            .content
        )
    )
    assert workbook.sheetnames == ["Прайс", "Позиции заявки", "Как заполнить"]
    assert workbook.active.max_row == 1 and workbook.active["G1"].value == "Код заказчика"
    assert [cell.value for cell in workbook["Позиции заявки"][2]] == [
        "C-2",
        "Кабель силовой",
        "м",
        100,
        "2.5",
        "Cu",
    ]
    assert all("Завод" not in str(c.value) for ws in workbook for row in ws for c in row)
    assert (
        owner.put(
            path, json={**catalog_changes(2), "active": ["fasteners"], "default": "fasteners"}
        ).status_code
        == 204
    )
    assert buyer.post("/v1/requests", json={**request, "id": "NEW"}).status_code == 409
    worker = ImportWorker(services.imports, SizeIndex)
    version = {"request_id": "W", "revision": 1}

    def process(vendor, rows):
        file, layout = upload("Прайс", rows)
        result = buyer.post(
            "/v1/imports",
            json={
                **version,
                "file_id": file["id"],
                "digest": file["digest"],
                "layout": layout,
                "terms": {
                    "supplier": vendor,
                    "valid": str(TODAY),
                    "arrival": str(services.today()),
                    "freight": {"amount": "0"},
                    "included": True,
                    "vat": 0,
                },
            },
        )
        assert result.status_code == 202, result.text
        assert worker.run(org)
        report = buyer.get(result.json()["report"]).json()
        assert report["state"] == "done"
        version["revision"] = report["result"]["revision"]
        return report

    report = process(
        "Склад",
        [
            PRICE,
            ["W1", "Кабель", "м", "50", "1250", "10", "2.5", "Cu"],
            ["W2", "Кабель", "м", "50", "100", "10", "1.5", "Cu"],
        ],
    )
    assert report["errors"] == 1 and report["issues"][0]["detail"][0]["cell"] == "A4"
    report = process(
        "Завод",
        [
            [*PRICE, "Код заказчика"],
            ["W3", "Кабель", "м", "100", "2100", "5", "2.5", "Cu", "C-2"],
            ["W4", "Кабель", "м", "100", "250", "5", "2.5", "Al", "C-2"],
            ["W5", "Кабель", "км", "1", "1", "10", "2.5", "Cu", "C-2"],
            ["W6", "Кабель", "м", "100", "500", "3", "2.5", "Cu", "absent"],
        ],
    )
    assert report["errors"] == 1 and report["issues"][0]["detail"][0]["cell"] == "I6"
    assert buyer.get("/v1/templates", params={"supplier": "Склад"}).json() is None
    assert (
        buyer.get("/v1/templates", params={"supplier": "Склад", "category": "cable"}).json()["version"]
        == 1
    )
    match = buyer.post("/v1/matches", json={**version, "code": "C-2"}).raise_for_status().json()
    assert match["mode"] == "rules" and match["model"] == match["evidence"]["rules"] == "catalog-1"
    pairs = {row["offer"]["sku"]: row for row in match["pairs"]}
    assert set(pairs) == {"W1", "W3", "W4", "W5"}
    assert pairs["W1"]["verdict"] == "review" and pairs["W3"]["verdict"] == "review"

    def decide(sku):
        return buyer.post(
            "/v1/reviews",
            json={
                **version,
                "choices": [
                    {
                        "code": "C-2",
                        "offer": pairs[sku]["offer"]["id"],
                        "verdict": "exact",
                        "note": "Характеристики проверены",
                    }
                ],
            },
        )

    for sku in ("W4", "W5"):
        assert pairs[sku]["verdict"] == "reject" and decide(sku).status_code == 422
    for sku in ("W1", "W3"):
        version["revision"] = decide(sku).raise_for_status().json()["revision"]
    with db.transaction(org) as store:
        assert store.one("SELECT count(*) n FROM identities")["n"] == 0
        assert store.one("SELECT count(*) n FROM candidates WHERE rules='catalog-1'")["n"] == 4
    for key, objective in (("current", "current"), ("plan", "cost")):
        result = buyer.post(
            "/v1/scenarios",
            json={**version, "policy": {"objective": objective, "tolerance": 0}, "key": key},
        )
        assert result.status_code == 202
        assert services.calculations.run(org, services.today())
        assert buyer.get(result.json()["report"]).json()["state"] == "done"
    decision = {**version, "scenario": "plan", "comment": "Точное совпадение, одна бухта"}
    assert buyer.post("/v1/submissions", json=decision).json()["phase"] == "pending"
    assert limited.post("/v1/approvals", json={**decision, "approve": True}).status_code == 403
    assert limited.post("/v1/approvals", json={**decision, "approve": False}).status_code == 403
    assert (
        manager.post("/v1/approvals", json={**decision, "approve": True}).json()["phase"] == "approved"
    )
    post = {**version, "scenario": "plan", "key": "order1"}
    assert finance.post("/v1/exports", json=post).status_code == 403
    settings = owner.get("/v1/settings").json()
    change = {
        **settings["preferences"],
        "onec": True,
        "name": "После переименования",
        "config_version": 3,
    }
    assert owner.put("/v1/settings/company", json=change).status_code == 204
    assert finance.post("/v1/exports", json=post).status_code == 409
    (packet,) = finance.post("/v1/exports", json={**post, "channel": "file"}).raise_for_status().json()
    assert packet["supplier"] == "Завод"
    response = finance.get("/v1/orders.xlsx", params={**version, "scenario": "plan"})
    book = load_workbook(BytesIO(response.raise_for_status().content))
    assert book.active["K3"].value == 2100 and book.active["H2"].value == 100
    assert book.active["H1"].value == "Количество, м"
    assert [c.value for c in book.active[2][12:]] == ["Кабель силовой", "м", "2.5", "Cu"]
    assert book["Реквизиты заявки"]["B1"].value == "Мастерская"
    assert book["Реквизиты заявки"]["B3"].value == "Кабель"
    assert (
        finance.post("/v1/file-receipts", json={"key": packet["id"], "number": "S-1"}).status_code
        == 200
    )
    fact = {
        "key": "received",
        "draft": packet["id"],
        "reference": "R-1",
        "previous": 0,
        "rows": [
            {
                "code": "C-2",
                "offer": pairs["W3"]["offer"]["id"],
                "units": 100,
                "goods": "2100",
                "delivery": "0",
                "arrived": str(services.today()),
            }
        ],
    }
    report = finance.post("/v1/acceptances", json=fact).raise_for_status().json()
    assert Decimal(report["totals"]["savings"]) == 400
    assert buyer.get("/v1/requests/W").json()["request"]["phase"] == "received"
    results = owner.get("/v1/analytics").json()
    assert (
        results["by_unit"] == {"м": {"missing": 0, "excess": 0}} and Decimal(results["realized"]) == 400
    )
    period = "/v1/analytics/period"
    today = str(services.today())
    params = {"start": today, "end": today}
    for extension in ("", ".xlsx"):
        assert buyer.get(period + extension).status_code == 403
        assert owner.get(period + extension, params={"start": today}).status_code == 422
    analyst = staff(owner, browser, "totals", ["analyst"], "none")
    response = analyst.get(period, params=params).raise_for_status()
    data = response.json()
    assert data["company"] == "После переименования"
    assert len(data["months"]) == 1 and data["months"][0]["totals"] == data["totals"]
    assert Decimal(data["totals"]["savings"]) == 400
    document = analyst.get(period + ".xlsx", params=params).raise_for_status()
    summary = load_workbook(BytesIO(document.content))
    assert summary.active["A1"].value == data["company"]
    assert summary["По месяцам"]["K2"].value == 400
    all_cells = str([row for sheet in summary for row in sheet.values])
    for secret in ["Завод", packet["id"], fact["reference"], pairs["W3"]["offer"]["id"]]:
        assert secret not in response.text and secret not in all_cells


def test_catalog_normalizes_composed_unicode_in_schema_and_cells():
    category = Category("test", "Рулонный", "слои\u0306", ("Краи\u0306",))
    assert category.unit == "слой" and category.fields == ("Край",)
    sheets = {
        "CSV": [DEMAND[:4] + ["Краи\u0306"], ["00", "Материал", "слои\u0306", "5", "ровныи\u0306"]]
    }
    page = preview(sheets, category, True)[0]
    layout = Layout("CSV", page["header"], page["mapping"])
    (line,) = demand_lines(layout, sheets["CSV"], "file", category)
    assert line.spec.fits(category) and line.spec.properties == (("Край", "ровный"),)
