from dataclasses import asdict, replace
from datetime import date
from io import BytesIO

import pytest
from openpyxl import load_workbook
from psycopg import sql

from procurement.adapters.files import SheetReader
from procurement.adapters.pilot import PilotFiles, template
from procurement.domain.errors import Failure
from procurement.domain.pilot import compare
from procurement.repository.access import AccessRepository
from procurement.service.pilot import MAX_FILE
from scripts.pilot import compare as command
from tests.test_catalog import staff
from tests.test_enrollment import activate
from tests.test_enrollment import enrollment as enrollment
from tests.test_pilot import SAMPLE

ENDPOINT = "/v1/analytics/pilot"


def fill(content: bytes, update=None):
    book = load_workbook(BytesIO(content))
    sheet = book["Замеры"]
    for n, seconds in enumerate((1000, 700), 2):
        for column, value in {
            "A": "Закрытые",
            "D": "a" * 64,
            "E": "2022-10-10",
            "F": 3,
            "G": 5,
            "H": 1,
            "I": seconds,
            "J": 1,
            "K": 0,
            "L": int(n == 2),
            "M": 0,
        }.items():
            sheet[f"{column}{n}"] = value
    for cell, value in (update or {}).items():
        sheet[cell] = value
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def test_template_upload_roles_cli_parity_and_no_storage(enrollment, db, tmp_path):
    org, code, browser, _ = enrollment
    owner = browser()
    activate(owner, code)
    manager = staff(owner, browser, "lead", ["manager"], "fasteners")
    other = staff(owner, browser, "finance", ["accountant"], "fasteners")
    blank = ENDPOINT + ".xlsx"
    upload = {"file": ("sample.csv", SAMPLE.read_bytes())}
    assert browser().get(blank).status_code == 401
    assert other.get(blank).status_code == 403
    assert other.post(ENDPOINT, files=upload).status_code == 403
    assert other.post(blank, files=upload).status_code == 403
    assert owner.post(ENDPOINT, files=upload, headers={"X-Procurement": "0"}).status_code == 403
    response = owner.post(ENDPOINT, files=upload).raise_for_status()
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == command(SAMPLE)
    training = owner.post(blank, files=upload).raise_for_status()
    sheet = load_workbook(BytesIO(training.content)).active
    assert "Учебный" in sheet["A1"].value and sheet["B12"].value == "Не оценивается"
    data = manager.get(blank).raise_for_status().content
    form = load_workbook(BytesIO(data)).active
    assert form.title == "Замеры"
    assert form["A2"].value is None and form["A3"].value is None
    assert form["C2"].value == "Вручную" and form["C3"].value == "В кабинете"
    path = tmp_path / "pilot.xlsx"
    path.write_bytes(fill(data))
    files = {"file": (path.name, path.read_bytes())}
    report = manager.post(ENDPOINT, files=files).raise_for_status().json()
    assert report == command(path)
    assert report["pilot_target"] is True and report["saved_seconds"] == 300
    assert report["manual"]["missed"] == 1 and report["cabinet"]["missed"] == 0
    book = load_workbook(BytesIO(manager.post(blank, files=files).raise_for_status().content))
    assert book.active["B11"].value == 30 and book.active["B12"].value == "Выполнен"
    assert all(c.data_type != "f" for sheet in book for row in sheet for c in row)
    assert all("a" * 64 not in str(c.value) for sheet in book for row in sheet for c in row)
    for change in ({"K3": 1}, {"I3": 701}):
        bad = manager.post(ENDPOINT, files={"file": (path.name, fill(data, change))}).json()
        assert bad["pilot_target"] is False
    assert manager.post(ENDPOINT, files={"file": ("big.csv", b"a" * (MAX_FILE + 1))}).status_code == 422
    with db.transaction(org) as store:
        for name in ("files", "usage_entries", "jobs", "requests"):
            query = sql.SQL("SELECT count(*) n FROM {}").format(sql.Identifier(name))
            assert store.one(query)["n"] == 0


@pytest.mark.parametrize(
    "change,issue",
    [
        ({"I2": "=500+500"}, "строке 2"),
        ({"K2": 1.1}, "строке 2"),
        ({"I2": True}, "строке 2"),
        ({"B2": "директор"}, "строке 2"),
        ({"A3": "Учебные"}, "происхождения"),
        ({"D2": "b" * 64}, "scope"),
        ({"E3": "2022-10-11"}, "day"),
        ({"E3": "2023-01-01"}, "будущем"),
        ({"M3": None}, "строке 3"),
        ({"I3": "9999999999"}, "строке 3"),
        ({"D3": "=1"}, "строке 3"),
    ],
)
def test_reject_incomplete_or_incomparable_workbook(change, issue):
    files = PilotFiles(SheetReader())
    with pytest.raises(ValueError, match=issue):
        compare(files.read(fill(template(), change), "pilot.xlsx"), date(2022, 12, 31))


def test_limit_and_no_partial_result():
    rows = SAMPLE.read_bytes().splitlines()
    files = PilotFiles(SheetReader())
    with pytest.raises(ValueError, match="1 000 пар"):
        files.read(b"\n".join([rows[0], *rows[1:] * 1001]), "pilot.csv")
    with pytest.raises(Failure):
        files.read(SAMPLE.read_bytes(), "pilot.xlsx")
    good = files.read(SAMPLE.read_bytes(), "pilot.csv")
    assert asdict(compare(good, date(2022, 12, 31))) == command(SAMPLE)
    with pytest.raises(ValueError, match="строке 32"):
        files.read(b"\n".join([rows[0], *rows[1:] * 15, b"missing,cells"]), "pilot.csv")
    with pytest.raises(ValueError, match="счётчики"):
        compare([replace(good[0], wrong=2), good[1]], date(2022, 12, 31))


def test_pilot_throttle_before_parsing(enrollment, monkeypatch):
    _, code, browser, _ = enrollment
    owner = browser()
    activate(owner, code)
    calls = []
    allow = AccessRepository.allow

    def limit(self, key, bound):
        if not key.startswith("pilot:"):
            return allow(self, key, bound)
        calls.append((key, bound))
        return False

    monkeypatch.setattr(AccessRepository, "allow", limit)
    blank = ENDPOINT + ".xlsx"
    assert owner.get(blank).status_code == 429
    for path in (ENDPOINT, blank):
        assert owner.post(path, files={"file": ("unreadable.xlsx", b"bad")}).status_code == 429
    assert calls == [("pilot:director", 20)] * 3
