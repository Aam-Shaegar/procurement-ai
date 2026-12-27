from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from procurement.adapters.auth import Passwords
from procurement.adapters.spreadsheet import WorkbookExport
from procurement.domain.company import Preferences, Supplier
from procurement.domain.types import Actor, Failure, Receipt, Role
from procurement.service.access import Access
from procurement.service.enrollment import authorize_company
from procurement.service.exchange import Exchange
from procurement.service.requests import RequestsService
from tests.test_cart_pipeline import calculated
from tests.test_domain import TODAY
from tests.test_enrollment import activate, invite
from tests.test_enrollment import enrollment as enrollment
from tests.test_exchange import accounts


def company(client):
    data = client.get("/v1/settings").raise_for_status().json()
    return {
        "config_version": data["organization"]["config_version"],
        "name": data["organization"]["name"],
        **data["preferences"],
    }


def supplier():
    return {
        "name": "Поставка, центр",
        "vat": 12,
        "included": False,
        "freight": "600.00",
        "currency": "RUB",
        "order_min": "1234",
    }


def test_file_first_and_supplier_settings(enrollment, db):
    org, code, browser, _ = enrollment
    admin = browser()
    activate(admin, code)
    path = "/v1/settings/company"
    defaults = company(admin)
    assert defaults["onec"] is False
    assert defaults["suppliers"] == [] and defaults["restricted"] is False
    config = {**defaults, "name": "Новая компания", "suppliers": [supplier()], "restricted": True}
    config["policy"] = {**defaults["policy"], "tolerance": 2, "penalty": "3.14", "split": True}
    assert admin.put(path, json=config).status_code == 204
    profile = admin.get("/v1/me").json()
    assert profile["name"] == config["name"]
    assert profile["config_version"] == 2
    assert profile["preferences"]["suppliers"] == [supplier()]
    assert profile["preferences"]["policy"]["penalty"] == "3.14"
    stale = admin.put(path, json=defaults)
    assert stale.status_code == 409 and stale.json()["current"] == 2
    assert (
        admin.put("/v1/settings", json={"separate": False, "quota": 4, "config_version": 1}).status_code
        == 409
    )
    assert company(admin)["config_version"] == 2
    assert (
        admin.put("/v1/settings", json={"separate": True, "quota": 20, "config_version": 2}).status_code
        == 204
    )
    assert company(admin)["config_version"] == 3
    buyer = browser()
    activate(buyer, invite(admin))
    assert buyer.get("/v1/me").json()["preferences"] == profile["preferences"]
    assert buyer.put(path, json=config).status_code == 403
    for role in ["support", "analyst"]:
        token = (
            admin.post("/v1/settings/invitations", json={"login": role, "roles": [role], "limit": "0"})
            .raise_for_status()
            .json()["code"]
        )
        observer = browser()
        activate(observer, token)
        assert "preferences" not in observer.get("/v1/me").json()
        assert observer.get("/v1/settings").status_code == 403
    with db.transaction(org) as store:
        assert store.settings()["preferences"].suppliers[0].freight == Decimal("600")
        assert store.one("SELECT count(*) n FROM events WHERE kind='company_updated'")["n"] == 1
    other = uuid4().hex
    with db.transaction(other) as store:
        second = authorize_company(store, other, "first")
    another = browser()
    activate(another, second)
    assert company(another) == defaults


def test_settings_are_atomic_and_checked(enrollment):
    _, code, browser, _ = enrollment
    admin = browser()
    activate(admin, code)
    path = "/v1/settings/company"
    defaults = company(admin)
    for invalid in (
        {"onec": "true"},
        {"name": " "},
        {"config_version": True},
        {"name": "x\u0000y"},
        {"suppliers": [supplier(), {**supplier(), "name": "ПОСТАВКА,   центр"}]},
        {"suppliers": [{**supplier(), "currency": "other"}]},
        {"suppliers": [{**supplier(), "vat": True}]},
        {"suppliers": [{**supplier(), "freight": "1.234"}]},
        {"suppliers": [{**supplier(), "order_min": -5}]},
        {"suppliers": [{**supplier(), "included": 1}]},
        {"restricted": True},
        {"policy": {**defaults["policy"], "tolerance": 101}},
        {"policy": {**defaults["policy"], "seconds": True}},
        {"policy": {**defaults["policy"], "penalty": -1}},
        {"policy": {**defaults["policy"], "split": "false"}},
    ):
        assert admin.put(path, json={**defaults, **invalid}).status_code == 422
    assert company(admin) == defaults
    assert (
        admin.put(
            "/v1/settings",
            json={
                "quota": 100,
                "separate": True,
                "warehouse": {"id": "more", "name": "Склад", "division": "  "},
            },
        ).status_code
        == 422
    )
    assert company(admin) == defaults

    def save(name):
        return admin.put(path, json={**defaults, "name": name}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(save, ["Первая", "Вторая"])) == [204, 409]
    assert company(admin)["config_version"] == 2


def test_onec_only_with_explicit_access_and_no_unresolved_drafts(db, tenant, imports):
    buyer, _, version = calculated(db, tenant, imports)
    owner, bridge = accounts(db, buyer.org)
    access = Access(db, Passwords(Fernet.generate_key().decode()))
    assert access.settings(owner)["preferences"].onec
    exchange = Exchange(db, WorkbookExport())
    token = exchange.token(owner, "bridge")
    no_bridge = Preferences(onec=False)
    access.company(owner, 1, "Центр", no_bridge)
    with pytest.raises(Failure, match="отозван"):
        exchange.authenticate(token)
    with pytest.raises(Failure, match="отключён"):
        exchange.token(owner, "bridge")
    with pytest.raises(Failure, match="отключён"):
        exchange.pending(bridge)
    with pytest.raises(Failure, match="отключён"):
        exchange.export(buyer, "17", version, "S8", "attempt", TODAY)
    assert exchange.download(buyer, "17", version, "S8", TODAY)
    access.company(owner, 2, "Центр", Preferences(onec=True))
    with pytest.raises(Failure, match="отозван"):
        exchange.authenticate(token)
    new = exchange.token(owner, "bridge")
    (draft,) = exchange.export(buyer, "17", version, "S8", "attempt", TODAY)
    with pytest.raises(Failure, match="квитанции"):
        access.company(owner, 3, "Центр", no_bridge)
    exchange.confirm(exchange.authenticate(new), Receipt(draft["id"], "D-1"))
    access.company(owner, 3, "Центр", no_bridge)
    assert exchange.status(buyer, "17")[0]["number"] == "D-1"
    with pytest.raises(Failure, match="отозван"):
        exchange.authenticate(new)


def test_controlled_supplier_directory_preserves_past_requests(db, tenant):
    org = tenant[0].org
    with db.transaction(org) as store:
        buyer = store.actor("buyer", True)
        request = store.load_revision("17", 1).revision
        store.add_member(Actor(org, "head", frozenset({Role.OWNER})), "disabled", "", "buyer")
        head = store.actor("head", True)
    access = Access(db, Passwords(Fernet.generate_key().decode()))
    access.company(
        head, 1, "Склад", Preferences(suppliers=(Supplier("Склад, север"),), restricted=True)
    )
    requests = RequestsService(db)
    with pytest.raises(Failure, match="справочника"):
        requests.create(buyer, replace(request, id="18"), "Проверка")
    with pytest.raises(Failure, match="повторяйте"):
        requests.create(buyer, replace(request, id="18", suppliers=("А", "а")), "Проверка")
    requests.create(buyer, replace(request, id="18", suppliers=("Склад, север",)), "Проверка")
    with db.transaction(org) as store:
        assert store.load_revision("17", 1).revision == request


def test_stale_tab_cannot_act_under_a_new_identity(enrollment):
    _, code, browser, _ = enrollment
    owner = browser()
    activate(owner, code)
    old = owner.get("/v1/me").headers["X-Cabinet"]
    other = browser()
    activate(other, invite(owner))
    headers = {"X-Cabinet": old}
    for path in ("/v1/me", "/v1/requests"):
        assert other.get(path, headers=headers).status_code == 401
    assert other.delete("/v1/sessions", headers=headers).status_code == 401
    current = other.get("/v1/me")
    assert current.json()["actor"]["user"] == "purchaser" and current.headers["X-Cabinet"] != old
    assert (
        other.delete("/v1/sessions", headers={"X-Cabinet": current.headers["X-Cabinet"]}).status_code
        == 204
    )
