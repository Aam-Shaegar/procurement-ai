from decimal import Decimal
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import openpyxl
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from procurement.adapters.ranking import RemoteRanker
from procurement.app import assemble, build
from procurement.domain.types import Actor, Organization, Role, Warehouse
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from scripts.code import active_code
from tests.test_domain import TODAY
from tests.wire import Wire


def spreadsheet(title, rows):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = title
    sheet.append(["Контрольный пример"])
    for row in rows:
        sheet.append(row)
    buf = BytesIO()
    workbook.save(buf)
    return buf.getvalue()


def journey(db, imports, services):
    org = "trace" + uuid4().hex
    owner = Actor(org, "owner", frozenset({Role.OWNER}), mfa=True)
    password = uuid4().hex
    seed = services.access.provision(
        Organization(org, "Разбор"), Warehouse("Центр", "Склад", "Цех"), owner, password
    )
    app = Wire(build(db, imports.objects, services))

    def login(user, pwd, secret):
        client = TestClient(app, base_url="https://testserver", headers={"X-Procurement": "1"})
        response = client.post(
            "/v1/sessions",
            json={"org": org, "login": user, "password": pwd, "otp": active_code(secret)},
        )
        assert response.status_code == 201
        return client

    admin = login(owner.user, password, seed)

    def member(user, roles):
        pwd = uuid4().hex
        result = admin.post(
            "/v1/settings/members",
            json={"login": user, "roles": roles, "password": pwd, "limit": "20000.00"},
        )
        assert result.status_code == 201
        if roles != ["connector"]:
            return login(user, pwd, result.json()["totp_seed"])

    buyer = member("buyer", ["buyer", "expert"])
    manager = member("lead", ["manager"])
    finance = member("finance", ["accountant"])
    member("bridge", ["connector"])
    token = admin.post("/v1/settings/connectors/bridge").raise_for_status().json()["token"]

    def upload(title, rows):
        response = buyer.post("/v1/files", files={"file": (title + ".xlsx", spreadsheet(title, rows))})
        assert response.status_code == 201
        file = response.json()
        layout = {key: file["preview"][0][key] for key in ("sheet", "header", "mapping")}
        assert layout["header"] == 2
        return file, layout

    def demand(count):
        file, layout = upload(
            "Потребность",
            [["Код", "Наименование", "Количество", "Единица"], ["M8", "Болт М8×40 8.8", count, "шт"]],
        )
        return buyer.post(
            "/v1/requests",
            json={
                "file_id": file["id"],
                "layout": layout,
                "id": "17",
                "due": str(TODAY),
                "title": "Болты",
                "suppliers": ["А", "Б", "В"],
                "warehouse": "Центр",
                "budget": "12000",
            },
        )

    invalid = demand("=12*100")
    assert invalid.status_code == 422 and "строка 3" in invalid.json()["message"]
    assert buyer.get("/v1/requests").json() == []
    assert demand(1200).status_code == 201
    worker = ImportWorker(imports, SizeIndex)
    version = {"request_id": "17", "revision": 1}
    for path, supplier in zip(("a", "b", "c"), ("А", "Б", "В"), strict=True):
        rows = [row.split(";") for row in Path("examples", path + ".csv").read_text().splitlines()]
        file, layout = upload("Прайс " + supplier, rows)
        command = {
            **version,
            "file_id": file["id"],
            "digest": file["digest"],
            "layout": layout,
            "terms": {
                "supplier": supplier,
                "valid": str(TODAY),
                "arrival": str(TODAY),
                "freight": {"amount": "1800" if path == "a" else "0"},
                "included": True,
                "vat": 0,
            },
        }
        job = buyer.post("/v1/imports", json=command)
        assert job.status_code == 202, job.text
        assert worker.run(org)
        report = buyer.get(job.json()["report"]).json()
        assert report["state"] == "done"
        assert buyer.post("/v1/imports", json=command).json() == job.json()
        version["revision"] = report["result"]["revision"]
    matched = buyer.post("/v1/matches", json={**version, "code": "M8"}).raise_for_status().json()
    assert matched["line"]["source"].endswith("Потребность!C3")
    candidates = {p["offer"]["sku"]: p for p in matched["pairs"]}
    assert candidates["B-88"]["offer"]["source"] == "Прайс Б!D3"
    assert candidates["C-58"]["verdict"] == "reject" and candidates["C-00"]["verdict"] == "review"

    def confirm(sku):
        return buyer.post(
            "/v1/reviews",
            json={
                **version,
                "choices": [
                    {
                        "code": "M8",
                        "offer": candidates[sku]["offer"]["id"],
                        "verdict": "exact",
                        "note": "Паспорт сопоставлен",
                    }
                ],
            },
        )

    assert confirm("C-58").status_code == 422
    for sku in ["A-88", "B-88"]:
        version["revision"] = confirm(sku).raise_for_status().json()["revision"]
    assert version["revision"] == 6
    for key, policy in [
        ("base", {"objective": "current"}),
        ("S8", {"tolerance": 5}),
        ("S9", {"tolerance": 0}),
    ]:
        body = {**version, "policy": policy, "key": key}
        queued = buyer.post("/v1/scenarios", json=body)
        assert queued.status_code == 202
        assert services.calculations.run(org, services.today())
        assert buyer.get(queued.json()["report"]).json()["state"] == "done"
        assert buyer.post("/v1/scenarios", json=body).json() == queued.json()
    detail = manager.get("/v1/requests/17").json()
    scenarios = {s["id"]: s["body"] for s in detail["scenarios"]}
    for key, supplier, packs, total, extra in [
        ("base", "А", 12, 10800, 0),
        ("S8", "Б", 5, 10000, 50),
        ("S9", "А", 12, 10800, 0),
    ]:
        result = scenarios[key]
        (row,) = result["rows"]
        assert (row["supplier"], row["packs"], Decimal(result["total"]["amount"]), result["extra"]) == (
            supplier,
            packs,
            total,
            extra,
        )
    decision = {**version, "scenario": "S8", "comment": "Экономия 800"}
    assert buyer.post("/v1/submissions", json=decision).json()["phase"] == "pending"
    for _ in range(2):
        assert (
            manager.post("/v1/approvals", json={**decision, "approve": True}).json()["phase"]
            == "approved"
        )
    post = {**version, "scenario": "S8", "key": "pr08"}
    result = finance.post("/v1/exports", json=post).raise_for_status().json()
    assert finance.post("/v1/exports", json=post).json() == result
    with db.transaction(org) as store:
        actor = store.actor("finance", True)
        assert store.one("SELECT count(*) n FROM decisions WHERE phase='approved'")["n"] == 1
        assert store.one("SELECT sum(lines) n FROM usage_entries")["n"] == 4
        assert store.one("SELECT count(*) n FROM drafts")["n"] == 1
    for client in (admin, buyer, manager, finance):
        client.delete("/v1/sessions").raise_for_status()
        client.close()
    print(
        "Трасса XLSX",
        invalid.status_code,
        invalid.json()["message"],
        "Потребность!C3",
        matched["line"]["quantity"],
        "Прайс Б!D3",
        candidates["B-88"]["offer"]["price"]["amount"],
        "C-58",
        candidates["C-58"]["reason"],
        "ревизия",
        version["revision"],
        "S8 10000 S9 10800",
        matched["mode"],
        matched["model"],
        "учёт 4",
    )
    return actor, token, version["revision"]


def test_pr01_to_draft(db, imports):
    services = assemble(db, imports.objects, RemoteRanker("", ""), Fernet.generate_key().decode())
    actor, token, rev = journey(db, imports, services)
    bridge = services.exchange.authenticate(token)
    (draft,) = services.exchange.pending(bridge)
    assert draft["revision"] == rev and draft["warehouse"] == "Центр"
    assert actor.org == bridge.org
