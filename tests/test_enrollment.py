from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from time import time
from types import SimpleNamespace
from uuid import uuid4

import pyotp
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from procurement.adapters.ranking import RemoteRanker
from procurement.app import assemble, build
from procurement.domain.types import Failure, Role
from procurement.repository.access import AccessRepository
from procurement.service.access import split
from procurement.service.enrollment import authorize_company
from scripts.code import active_code
from tests.wire import Wire


@pytest.fixture
def enrollment(db, imports):
    services = assemble(db, imports.objects, RemoteRanker("", ""), Fernet.generate_key().decode())
    app = Wire(build(db, imports.objects, services))
    org = uuid4().hex

    def browser():
        return TestClient(app, base_url="https://testserver", headers={"X-Procurement": "1"})

    with db.transaction(org) as store:
        code = authorize_company(store, org, "director")
    return org, code, browser, services


def prepare(client, code):
    response = client.post("/v1/enrollments/prepare", json={"code": code})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    data = response.json()
    assert pyotp.parse_uri(data["uri"]).secret == data["seed"]
    body = {"code": code, "proof": data["proof"], "password": uuid4().hex}
    if data["company"]:
        body["company"] = {"name": "Мастерская", "warehouse": "Южный", "division": "Сборка"}
    return body, data["seed"]


def activate(client, code):
    data, seed = prepare(client, code)
    data["otp"] = active_code(seed)
    result = client.post("/v1/enrollments/complete", json=data)
    assert result.status_code == 201 and "Secure" in result.headers["set-cookie"]
    return data


def invite(client, login="purchaser"):
    response = client.post(
        "/v1/settings/invitations",
        json={"login": login, "roles": ["buyer", "expert"], "limit": "0"},
    )
    assert response.status_code == 201
    return response.json()["code"]


def test_company_and_staff_need_no_shared_password(db, enrollment):
    org, code, browser, _ = enrollment
    owner = browser()
    assert owner.get("/v1/me").status_code == 401
    first = activate(owner, code)
    profile = owner.get("/v1/me").json()
    assert profile["name"] == "Мастерская" and profile["actor"]["org"] == org
    assert profile["warehouses"] == [{"id": "main", "name": "Южный", "division": "Сборка"}]
    assert profile["actor"]["roles"] == ["owner"]
    assert owner.post("/v1/enrollments/complete", json=first).status_code == 403
    with pytest.raises(Failure, match="существует"), db.transaction(org) as store:
        authorize_company(store, org, "someone")
    token = invite(owner)
    details = owner.get("/v1/settings").json()
    assert details["invitations"][0]["login"] == "purchaser"
    assert token not in str(details) and split(token)[1] not in str(details)
    staff = browser()
    accepted = activate(staff, token)
    assert staff.get("/v1/settings").status_code == 403
    assert staff.get("/v1/requests").json() == []
    assert staff.get("/v1/me").json()["actor"]["user"] == "purchaser"
    assert owner.get("/v1/settings").json()["invitations"] == []
    with db.transaction(org) as store:
        assert not store.db.execute("SELECT * FROM enrollments").fetchall()
        events = str(store.db.execute("SELECT * FROM events").fetchall())
        assert all(value not in events for value in (token, accepted["password"], accepted["proof"]))
        assert store.one("SELECT count(*) n FROM organizations")["n"] == 1
        assert store.one("SELECT count(*) n FROM requests")["n"] == 0
    with db.transaction(uuid4().hex) as store:
        assert not store.db.execute("SELECT * FROM members").fetchall()


def test_enrollment_invalid_expired_and_revoked(enrollment, db):
    org, code, browser, _ = enrollment
    owner = browser()
    data, seed = prepare(owner, code)
    wrong = str((int(active_code(seed)) + 1) % 1000000).zfill(6)
    assert owner.post("/v1/enrollments/complete", json={**data, "otp": wrong}).status_code == 422
    with db.transaction(org) as store:
        assert not store.db.execute("SELECT * FROM organizations").fetchall()
    activate(owner, code)
    buyer = browser()
    token = invite(owner)
    other = invite(owner, "second")
    body, seed = prepare(buyer, token)
    body["otp"] = active_code(seed)
    assert buyer.post("/v1/enrollments/complete", json={**body, "code": other}).status_code == 422
    assert (
        buyer.post("/v1/enrollments/complete", json={**body, "company": data["company"]}).status_code
        == 422
    )
    assert owner.delete("/v1/settings/invitations/purchaser").status_code == 204
    assert buyer.post("/v1/enrollments/complete", json=body).status_code == 403
    with db.transaction(org) as store:
        store.db.execute("UPDATE enrollments SET expires=now()-interval '1 minute'")
    assert buyer.post("/v1/enrollments/prepare", json={"code": other}).status_code == 403
    assert invite(owner, "second") != other
    assert buyer.post("/v1/enrollments/prepare", json={"code": other}).status_code == 403
    assert (
        owner.post(
            "/v1/settings/invitations", json={"login": "director", "roles": ["owner"], "limit": "0"}
        ).status_code
        == 409
    )
    assert (
        owner.post(
            "/v1/settings/invitations", json={"login": "c", "roles": ["connector"], "limit": "0"}
        ).status_code
        == 422
    )


def test_company_activation_only_once(enrollment):
    org, code, browser, _ = enrollment
    one, two = browser(), browser()
    body, seed = prepare(one, code)
    body["otp"] = active_code(seed)
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(lambda c: c.post("/v1/enrollments/complete", json=body).status_code, (one, two))
        )
    assert sorted(results) == [201, 403]
    assert sorted(c.get("/v1/me").status_code for c in (one, two)) == [200, 401]


def test_inviter_loses_authority(db, enrollment):
    org, code, browser, services = enrollment
    owner = browser()
    activate(owner, code)
    token = invite(owner)
    data, seed = prepare(browser(), token)
    with db.transaction(org) as store:
        old = store.actor("director", True)
        replacement = replace(old, user="other")
        store.add_member(replacement, "disabled", "", old.user)
    services.access.update(replacement, replace(old, roles=frozenset({Role.BUYER})), True)
    result = browser().post("/v1/enrollments/complete", json={**data, "otp": active_code(seed)})
    assert result.status_code == 403
    with db.transaction(org) as store:
        assert not store.db.execute("SELECT * FROM members WHERE login='purchaser'").fetchall()


def test_only_latest_owner_code_works_and_proof_expires(db, enrollment):
    org, first, browser, services = enrollment
    owner = browser()
    with db.transaction(org) as store:
        second = authorize_company(store, org, "директор:2")
    prepare_url = "/v1/enrollments/prepare"
    for value in (first, "unknown", second.replace(org, "other")):
        result = owner.post(prepare_url, json={"code": value})
        assert result.status_code == 403 and value not in result.text
    data, seed = prepare(owner, second)
    cipher = services.enrollment.factors.cipher
    proof = data["proof"].encode()
    data["proof"] = cipher.encrypt_at_time(cipher.decrypt(proof), int(time()) - 605).decode()
    data["otp"] = active_code(seed)
    answer = owner.post("/v1/enrollments/complete", json=data)
    assert answer.status_code == 422 and seed not in answer.text
    data = activate(owner, second)
    assert owner.get("/v1/me").json()["actor"]["user"] == "директор:2"
    assert owner.post(prepare_url, json={"code": second}).status_code == 403


def test_registration_rolls_back_and_used_totp_cannot_login(db, enrollment, monkeypatch):
    org, code, browser, _ = enrollment
    owner = browser()
    data, seed = prepare(owner, code)
    data["company"]["purchase"] = True
    now = int(time())
    data["otp"] = pyotp.TOTP(seed).at(now)

    def unavailable(*args):
        raise Failure("Сеанс создать не удалось", 503)

    monkeypatch.setattr("procurement.adapters.auth.time", SimpleNamespace(time=lambda: now))
    with monkeypatch.context() as rollback:
        rollback.setattr(AccessRepository, "start_session", unavailable)
        assert owner.post("/v1/enrollments/complete", json=data).status_code == 503
    with db.transaction(org) as store:
        assert store.one("SELECT count(*) n FROM enrollments")["n"] == 1
        for table in ("organizations", "warehouses", "members", "events", "sessions"):
            assert store.one(f"SELECT count(*) n FROM {table}")["n"] == 0
    assert owner.post("/v1/enrollments/complete", json=data).status_code == 201
    assert sorted(owner.get("/v1/me").json()["actor"]["roles"]) == [
        "buyer",
        "expert",
        "operator",
        "owner",
    ]
    assert owner.delete("/v1/sessions").status_code == 204
    login = dict(org=org, login="director", password=data["password"], otp=data["otp"])
    assert owner.post("/v1/sessions", json=login).status_code == 401
    now += 30
    login["otp"] = pyotp.TOTP(seed).at(now)
    assert owner.post("/v1/sessions", json=login).status_code == 201


def test_limits_and_alternative_provisioning(enrollment, monkeypatch):
    _, code, browser, _ = enrollment
    owner = browser()
    activate(owner, code)
    token = invite(owner)
    client = browser()
    allow = AccessRepository.allow

    def thirteenth(store, key, limit):
        assert key == "enroll:purchaser" and limit == 12
        assert all(allow(store, key, limit) for _ in range(12))
        return allow(store, key, limit)

    with monkeypatch.context() as limited:
        limited.setattr(AccessRepository, "allow", thirteenth)
        result = client.post("/v1/enrollments/prepare", json={"code": token})
    assert result.status_code == 429
    result = owner.post(
        "/v1/settings/members",
        json={"login": "purchaser", "password": uuid4().hex, "roles": ["buyer"], "limit": "0"},
    )
    assert result.status_code == 201
    assert owner.get("/v1/settings").json()["invitations"] == []
    assert client.post("/v1/enrollments/prepare", json={"code": token}).status_code == 403
    for login in (".", ".."):
        assert (
            owner.post(
                "/v1/settings/invitations", json={"login": login, "roles": ["expert"], "limit": "0"}
            ).status_code
            == 422
        )
