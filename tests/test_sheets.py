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
