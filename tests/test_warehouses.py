from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import pytest

from procurement.domain.types import Failure
from procurement.service.enrollment import authorize_company
from procurement.service.requests import RequestsService
from tests.test_company import company
from tests.test_domain import REQUEST
from tests.test_enrollment import activate, invite
from tests.test_enrollment import enrollment as enrollment

LOCATION = "/v1/settings/warehouse"
MAIN = {"id": "main", "name": "Южный", "division": "Сборка"}
BRANCH = {"id": "branch", "name": "Западный", "division": "Запчасти"}


def edit(warehouse, version, preferred=False, active=True, create=False):
    return dict(
        warehouse=warehouse, config_version=version, preferred=preferred, active=active, create=create
    )


def test_location_history_outlives_move_and_archival(enrollment, db):
    org, code, browser, _ = enrollment
    owner, buyer = browser(), browser()
    activate(owner, code)
    activate(buyer, invite(owner))
    with db.transaction(org) as store:
        actor = store.actor("purchaser", True)
    request = replace(REQUEST, number=1, author="purchaser", warehouse="main")
    operations = RequestsService(db)
    operations.create(actor, request, "Закупка до переименования")
    operations.create(actor, replace(request, id="18"), "Прежняя версия")
    with db.transaction(org) as store:
        store.db.execute(
            "UPDATE requests SET warehouse_name=NULL,warehouse_division=NULL,company_name=NULL WHERE id='18'"
        )
    assert buyer.put(LOCATION, json=edit(BRANCH, 1, create=True)).status_code == 403
    assert owner.put(LOCATION, json=edit(MAIN, 1, active=False)).status_code == 409
    assert owner.put(LOCATION, json=edit(BRANCH, 1)).status_code == 404
    assert owner.put(LOCATION, json=edit(BRANCH, 1, create=True)).status_code == 204
    assert owner.put(LOCATION, json=edit(BRANCH, 2, create=True)).status_code == 409
    profile = buyer.get("/v1/me").json()
    assert profile["default_warehouse"] == "main"
    assert profile["warehouses"] == [MAIN, BRANCH]
    assert owner.put(LOCATION, json=edit(BRANCH, 2, preferred=True)).status_code == 204
    renamed = {**MAIN, "name": "Новый южный", "division": "Отгрузка"}
    assert owner.put(LOCATION, json=edit(renamed, 3)).status_code == 204
    assert (
        owner.put("/v1/settings/company", json={**company(owner), "name": "Другая вывеска"}).status_code
        == 204
    )
    operations.create(actor, replace(request, id="19"), "После переименования")
    assert owner.put(LOCATION, json=edit(renamed, 5, active=False)).status_code == 204
    profile = buyer.get("/v1/me").json()
    assert profile["default_warehouse"] == "branch"
    assert profile["warehouses"] == [BRANCH]
    assert profile["archived_warehouses"] == [renamed]
    with pytest.raises(Failure, match="действующий склад"):
        operations.create(actor, replace(request, id="20"), "Новая")
    queue = buyer.get("/v1/requests", params={"warehouse": "main"}).json()
    assert {q["id"]: q["warehouse_name"] for q in queue} == {
        "17": "Южный",
        "18": "Южный",
        "19": "Новый южный",
    }
    assert buyer.get("/v1/requests/17").json()["request"]["warehouse_division"] == "Сборка"
    with db.transaction(org) as store:
        for ident in ("17", "18"):
            saved = store.workbook_info(ident)
            assert saved["warehouse"] == "Южный" and saved["division"] == "Сборка"
            assert saved["company"] == "Мастерская"
        assert store.workbook_info("19")["warehouse"] == "Новый южный"
        assert store.workbook_info("19")["company"] == "Другая вывеска"
        assert store.one("SELECT count(*) n FROM events WHERE kind='warehouse_updated'")["n"] == 4
    assert owner.put(LOCATION, json=edit(renamed, 6, preferred=True)).status_code == 204
    operations.create(actor, replace(request, id="20"), "Возврат в работу")
    assert buyer.get("/v1/me").json()["archived_warehouses"] == []
    with db.transaction(uuid4().hex) as store:
        other_code = authorize_company(store, store.org, "director")
    other = browser()
    activate(other, other_code)
    assert other.get("/v1/me").json()["warehouses"] == [MAIN]
    assert other.put(LOCATION, json=edit(BRANCH, 1)).status_code == 404


def test_location_validation_and_competing_owners(enrollment):
    _, code, browser, _ = enrollment
    user = browser()
    activate(user, code)
    valid = edit(BRANCH, 1, create=True, preferred=True)
    for invalid in (
        {"warehouse": {**BRANCH, "id": " "}},
        {"warehouse": {**BRANCH, "division": "x\u0000"}},
        {"config_version": True},
        {"preferred": 1},
        {"active": "false"},
        {"active": False},
    ):
        assert user.put(LOCATION, json={**valid, **invalid}).status_code == 422
    second = browser()
    second.cookies.update(user.cookies)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda p: p.put(LOCATION, json=valid).status_code, (user, second)))
    assert sorted(results) == [204, 409]
    assert user.get("/v1/settings").json()["default_warehouse"] == "branch"
    assert user.put(LOCATION, json=edit(BRANCH, 2, active=False)).status_code == 409
    assert company(user)["config_version"] == 2
