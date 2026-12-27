from io import BytesIO
from pathlib import Path

import openpyxl
import pytest

from procurement.adapters.files import SheetReader
from procurement.domain.imports import Layout, Terms
from procurement.domain.normalize import (
    address,
    demand_lines,
    parse_offer,
    preview,
    specification,
    validate_layout,
)
from procurement.domain.types import Failure
from tests.test_domain import TODAY, A

TERMS = Terms("А", TODAY, TODAY, A.freight, True, 0)


def workbook(swapped=False, formula=False):
    book = openpyxl.Workbook()
    book.active.title = "Письмо"
    book.active.append(["Цены приведены за упаковку"])
    page = book.create_sheet("Прайс")
    page.append(["Для закупщика"])
    headers = ["Артикул", "Название", "Фасовка", "Цена", "Остаток"]
    row = ["A-88", "Болт М8×40 8.8", 100, "=75*10" if formula else 750, 50]
    if swapped:
        headers[2:4] = headers[2:4][::-1]
        row[2:4] = row[2:4][::-1]
    page.append(headers)
    page.append(row)
    data = BytesIO()
    book.save(data)
    return data.getvalue()


def layout_of(sheets):
    first = preview(sheets)[0]
    return Layout(first["sheet"], first["header"], first["mapping"])


def test_pr04_preview():
    reader = SheetReader()
    original = reader.read(workbook(), "a.xlsx")
    changed = reader.read(workbook(True, True), "a.xlsx")
    old = layout_of(original)
    new = layout_of(changed)
    assert old.sheet == "Прайс" and old.header == 2
    assert old.mapping["price"] == 3 and new.mapping["price"] == 2
    rows = changed["Прайс"]
    validate_layout(new, rows)
    parsed = parse_offer(rows[2], new, TERMS, "Центр", "id", 3)
    assert parsed.offer.price is None and parsed.offer.pack == 100
    assert parsed.issues[0]["cell"] == "C3"
    assert parsed.issues[0]["value"] == "=75*10"
    assert address(26, 3) == "AA3"
    with pytest.raises(Failure):
        validate_layout(Layout("Прайс", 2, {"sku": 1}), rows)


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("a.csv", b""),
        ("a.csv", b"PK123"),
        ("a.xlsm", b"x"),
        ("a.xlsx", b"not-zip"),
        ("x.csv", b"a" * 2049),
    ],
)
def test_bad_files(filename, data):
    with pytest.raises(Failure):
        SheetReader().read(data, filename)


def test_demand():
    data = Path("examples/demand.csv").read_bytes()
    sheets = SheetReader().read(data, "q.csv")
    layout = layout_of(sheets)
    (line,) = demand_lines(layout, sheets["CSV"], "id")
    assert line.quantity == 1200 and line.spec == A.spec
    rows = sheets["CSV"]
    rows[1][2:] = ["1,2", "тыс. шт."]
    assert demand_lines(layout, rows, "id")[0].quantity == 1200
    rows[1][2:] = ["5", "уп"]
    with pytest.raises(Failure):
        demand_lines(layout, rows, "id")


def test_conflicting_grade():
    with pytest.raises(Failure):
        specification({"name": "Болт M8x40 5.8", "strength": "8.8"})
    assert specification({"name": "Болт М8х1,25х40 8.8"}).strength == "8.8"


def test_last_allowed_header_and_duplicate_price():
    rows = (
        ("Оглавление\n" * 24) + "Артикул;Название;Фасовка;Цена;Остаток\nA;Болт М8×40 8.8;100;750;20\n"
    ).encode()
    result = preview(SheetReader().read(rows, "a.csv"))[0]
    assert result["header"] == 25
    assert result["sample"][25][3] == "750"
    layout = Layout("CSV", result["header"], result["mapping"])
    assert validate_layout(layout, result["sample"]) == result["headers"]
    with pytest.raises(Failure):
        Layout("CSV", 26, result["mapping"])
    ambiguous = [result["headers"] + ["Цена за упаковку"], result["sample"][25] + ["900"]]
    page = preview({"CSV": ambiguous})[0]
    assert "price" not in page["mapping"]
    with pytest.raises(Failure, match="Цена"):
        validate_layout(Layout("CSV", 1, page["mapping"]), ambiguous)


@pytest.mark.parametrize(
    "title",
    [
        "Болт М8×40 класс 8.8 / 5.8",
        "Болт М8×40 или М8×60 8.8",
        "Болт М8×40 8.8 DIN 933 DIN 931",
    ],
)
def test_ambiguous_specification_needs_clarification(title):
    with pytest.raises(Failure, match="Неоднознач"):
        specification({"name": title})


def test_pitch_spelling_and_standard():
    spec = specification(
        {"name": "Болт М8×1,25×40 8.8 DIN-933", "pitch": "1.250", "standard": "DIN 933"}
    )
    assert str(spec.pitch) == "1.250" and spec.standard == "din933"
    assert specification({"name": "Болт М8×40 8.8 ГОСТ 7798-70"}).standard == "гост7798-70"


def test_identifiers_fit_the_api_and_detail_matches_the_cell():
    headers = ["Артикул", "Название", "Фасовка", "Цена", "Остаток", "Минимум", "Кратность"]
    line = ["A", "Болт М8×40 8.8", "100", "750", "20", "1", "1"]
    layout = layout_of({"CSV": [headers, line]})
    for i, bad in [(0, "X" * 257), (2, "100000001"), (4, "100000001"), (5, "0"), (6, "0")]:
        broken = line.copy()
        broken[i] = bad
        problem = parse_offer(broken, layout, TERMS, "Центр", "job", 2)
        assert not problem.offer and problem.issues[0]["cell"] == address(i, 2)
    demand = [["Код", "Название", "Количество"], ["X" * 96, line[1], "1200"]]
    source = layout_of({"CSV": demand})
    assert demand_lines(source, demand, "file")[0].code == "X" * 96
    demand[1][0] += "X"
    with pytest.raises(Failure, match="96"):
        demand_lines(source, demand, "file")


@pytest.mark.parametrize("separator,inside", [(";", ","), (",", ";"), ("\t", ",")])
def test_csv_quoted_separators_and_comma_prices(separator, inside):
    title = inside.join(["Медь"] * 15)
    values = ["Артикул", "Название", "Фасовка", "Цена", "Остаток"]
    row = ["C-1", f'"{title}"', "100", '"2 100,01"', "8"]
    table = "\n".join((separator.join(values), separator.join(row)))
    sheets = SheetReader().read(table.encode("cp1251"), "q.csv")
    layout = layout_of(sheets)
    assert sheets["CSV"][1][1] == title
    assert sheets["CSV"][1][3] == "2 100,01"
    assert parse_offer(sheets["CSV"][1], layout, TERMS, "Центр", "job", 2).issues == []


def test_price_grouping_and_unit_mixup():
    table = [
        ["Артикул", "Название", "Фасовка", "Цена", "Остаток"],
        ["A", "Болт М8×40 8.8", "100", "1\u202f500,00 ₽", "1 000"],
    ]
    layout = layout_of({"CSV": table})
    parsed = parse_offer(table[1], layout, TERMS, "Центр", "job", 2)
    assert not parsed.issues and parsed.offer.stock == 1000 and parsed.offer.price.amount == 1500
    for i, bad in [(2, "10 0"), (3, "12 34,50"), (4, "2 ₽")]:
        broken = table[1].copy()
        broken[i] = bad
        issue = parse_offer(broken, layout, TERMS, "Центр", "job", 2).issues[0]
        assert issue["cell"] == address(i, 2)
