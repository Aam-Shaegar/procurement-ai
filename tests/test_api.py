import asyncio
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from procurement.adapters.ranking import RemoteRanker
from procurement.app import assemble, build
from procurement.domain.types import Actor, Failure, Organization, Role, Warehouse
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from scripts.code import active_code
from tests.wire import Wire


def test_http_flow(db, imports):
    services = assemble(db, imports.objects, RemoteRanker("", ""), Fernet.generate_key().decode())
    app = Wire(build(db, imports.objects, services, False))
    password = uuid4().hex
    org = uuid4().hex
    owner = Actor(
        org,
        "buyer",
        frozenset({Role.OWNER, Role.BUYER, Role.EXPERT, Role.MANAGER}),
        Decimal(50000),
        mfa=True,
    )
    seed = services.access.provision(
        Organization(org, "Тест"), Warehouse("north", "Север", "А"), owner, password
    )
    manager = replace(owner, user="lead", roles=frozenset({Role.MANAGER}))
    second = services.access.invite(owner, manager, password)
    worker = ImportWorker(services.imports, SizeIndex)

    async def run():
        def client():
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
                headers={"X-Procurement": "1"},
            )

        async with client() as buyer, client() as lead:
            assert (await buyer.get("/ready")).status_code == 200
            for header, code in [
                ({"content-length": "n/a"}, 400),
                ({"transfer-encoding": "chunked"}, 400),
                ({"content-length": str(18 * 1024 * 1024)}, 413),
            ]:
                assert (await buyer.post("/v1/files", headers=header)).status_code == code
            assert (await buyer.get("/v1/me")).status_code == 401
            for account, login, key in [(buyer, "buyer", seed), (lead, "lead", second)]:
                reply = await account.post(
                    "/v1/sessions",
                    json={
                        "org": org,
                        "login": login,
                        "password": password,
                        "otp": active_code(key),
                    },
                )
                assert reply.status_code == 201, reply.text
                assert (await account.get("/v1/me")).json()["actor"]["user"] == login

            async def upload(name):
                response = await buyer.post(
                    "/v1/files", files={"file": (name, Path("examples", name).read_bytes())}
                )
                assert response.status_code == 201, response.text
                file = response.json()
                return file, {k: file["preview"][0][k] for k in ("sheet", "header", "mapping")}

            assert (await buyer.get("/live")).json()["status"] == "ok"
            assert (await lead.get("/v1/settings")).status_code == 403
            warehouse = {"id": "south", "name": "Юг", "division": "Цех"}
            assert (
                await buyer.put(
                    "/v1/settings", json={"quota": 500, "separate": True, "warehouse": warehouse}
                )
            ).status_code == 204
            settings = (await buyer.get("/v1/settings")).json()
            assert warehouse in settings["warehouses"] and settings["organization"]["quota"] == 500
            file, layout = await upload("demand.csv")
            assert (await lead.get("/v1/files/" + file["id"])).status_code == 403
            assert (await buyer.get("/v1/files/" + file["id"])).json() == file
            day = str(date.today() + timedelta(days=14))
            request = {
                "id": "17",
                "title": "Проверка",
                "warehouse": "north",
                "suppliers": ["А"],
                "due": day,
                "file_id": file["id"],
                "layout": layout,
            }
            assert (await lead.post("/v1/requests", json=request)).status_code == 403
            saved = await buyer.post("/v1/requests", json=request)
            assert saved.status_code == 201, saved.text
            assert (await lead.get("/v1/requests")).json()[0]["unread"]
            file, layout = await upload("a.csv")
            version = {"request_id": "17", "revision": 1}
            command = {
                **version,
                "file_id": file["id"],
                "digest": file["digest"],
                "layout": layout,
                "terms": {
                    "supplier": "А",
                    "included": True,
                    "vat": 0,
                    "valid": day,
                    "arrival": day,
                    "freight": {"amount": "1800"},
                },
            }
            excessive = {**command, "terms": {**command["terms"], "order_min": "1e100"}}
            assert (await buyer.post("/v1/imports", json=excessive)).status_code == 422
            queued = await buyer.post("/v1/imports", json=command)
            assert queued.status_code == 202, queued.text
            address = queued.json()["report"]
            assert (await buyer.post(address + "/cancel")).status_code == 204
            assert (await buyer.get(address)).json()["state"] == "cancelled"
            assert (await buyer.post(address + "/retry")).status_code == 204
            assert worker.run(org)
            assert (await buyer.get(queued.json()["report"])).json()["state"] == "done"
            template = await buyer.get("/v1/templates", params={"supplier": "А"})
            assert template.json()["mapping"] == layout["mapping"]
            version["revision"] = 2
            result = await buyer.get("/v1/requests/17/matrix?revision=2&scope=review")
            assert result.status_code == 200, result.text
            cell = result.json()["rows"][0]
            command = {**version, "code": cell["code"]}
            found = await buyer.post("/v1/matches", json=command)
            assert found.json()["count"] == 1
            missing = await buyer.post("/v1/matches", json={**command, "offer": "unknown"})
            assert missing.status_code == 404
            key = cell["pairs"][0]["offer"]["id"]
            detail = await buyer.post("/v1/matches", json={**command, "offer": key})
            assert detail.status_code == 200 and detail.json()["pairs"][0]["offer"]["id"] == key
            review = await buyer.post(
                "/v1/reviews",
                json={
                    **version,
                    "choices": [
                        {
                            "code": cell["code"],
                            "offer": cell["pairs"][0]["offer"]["id"],
                            "verdict": "exact",
                            "note": "Проверено",
                        }
                    ],
                },
            )
            assert review.status_code == 200, review.text
            version["revision"] = 3
            scenario = await buyer.post(
                "/v1/scenarios", json={**version, "key": "S8", "policy": {"tolerance": 5}}
            )
            assert scenario.status_code == 202, scenario.text
            assert services.calculations.run(org, services.today())
            decision = {**version, "scenario": "S8", "comment": "Проверено"}
            assert (await buyer.post("/v1/submissions", json=decision)).status_code == 200
            assert (await lead.get("/v1/requests/17")).json()["request"]["phase"] == "pending"
            approval = {**decision, "approve": True}
            assert (await buyer.post("/v1/approvals", json=approval)).status_code == 403
            assert (
                await buyer.patch(
                    "/v1/requests", json={**version, "code": cell["code"], "quantity": 1300}
                )
            ).status_code == 200
            conflict = await lead.post("/v1/approvals", json=approval)
            assert (
                conflict.status_code == 409
                and conflict.json()["changes"][0]["changes"]["quantity"]["after"] == 1300
            )
            assert (await lead.delete("/v1/sessions")).status_code == 204
            assert (await lead.get("/v1/me")).status_code == 401
            credentials = await buyer.post(
                "/v1/settings/members/lead/credentials", json={"password": uuid4().hex}
            )
            assert credentials.status_code == 201 and credentials.json()["totp_seed"] != second
            updated = await buyer.put(
                "/v1/settings/members", json={"login": "lead", "limit": 0, "roles": ["analyst"]}
            )
            assert updated.status_code == 204
            people = (await buyer.get("/v1/settings")).json()["members"]
            assert next(item["roles"] for item in people if item["login"] == "lead") == ["analyst"]

    asyncio.run(run())


def test_numeric_and_boolean_command_fields_are_distinct():
    from procurement.transport.api import NewImport
    from procurement.transport.commands import CalculateInput

    version = {"request_id": "17", "revision": 1}
    draft = {
        **version,
        "file_id": "X",
        "digest": "a" * 64,
        "layout": {"sheet": "A", "header": 1, "mapping": {"name": 1}},
    }
    terms = {
        "supplier": "А",
        "valid": "2027-01-01",
        "arrival": "2027-01-01",
        "included": True,
        "vat": 10,
        "freight": None,
    }
    for change in ({"order_min": "1e100"}, {"vat": True}, {"included": "false"}):
        with pytest.raises((Failure, ValidationError)):
            NewImport.model_validate({**draft, "terms": {**terms, **change}})
    for change in ({"tolerance": True}, {"split": "false"}, {"seconds": True}):
        with pytest.raises((Failure, ValidationError)):
            CalculateInput.model_validate({**version, "key": "S8", "policy": change})
    for layout in ({"header": True}, {"mapping": {"name": False}}):
        with pytest.raises(ValidationError):
            NewImport.model_validate({**draft, "terms": terms, "layout": {**draft["layout"], **layout}})
    with pytest.raises(ValidationError):
        NewImport.model_validate({**draft, "terms": terms, "accept_changes": "yes"})


def test_control_flags_follow_boolean_schema():
    from procurement.transport.api import Acknowledgement, Member, Rules

    for command, data in (
        (Member, {"login": "buyer", "roles": ["buyer"], "limit": 0, "enabled": "on"}),
        (Rules, {"quota": 1, "separate": 0}),
        (Acknowledgement, {"key": "receipt", "number": "1", "posted": "true"}),
    ):
        with pytest.raises(ValidationError):
            command.model_validate(data)
