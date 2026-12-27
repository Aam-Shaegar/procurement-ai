from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import time
from types import SimpleNamespace
from uuid import uuid4

import pyotp
import pytest

from procurement.domain.types import Failure
from procurement.service.enrollment import recover_account
from scripts.code import active_code
from tests.test_enrollment import activate, invite, prepare
from tests.test_enrollment import enrollment as enrollment

RECOVERY = "/v1/settings/members/purchaser/recovery"
CHECKED = {"ticket": "user-123", "identity_checked": True}


def test_reissue_to_employee_cannot_grant_more_rights(enrollment, db):
    org, code, browser, _ = enrollment
    owner, staff = browser(), browser()
    activate(owner, code)
    activate(staff, invite(owner))
    before = staff.get("/v1/me").json()["actor"]
    for invalid in (False, 1, 1.0, "true", None):
        body = {**CHECKED, "identity_checked": invalid}
        assert owner.post(RECOVERY, json=body).status_code == 422
    assert owner.post(RECOVERY, json={**CHECKED, "ticket": ""}).status_code == 422
    assert owner.post(RECOVERY.replace("purchaser", "director"), json=CHECKED).status_code == 403
    assert staff.post(RECOVERY.replace("purchaser", "director"), json=CHECKED).status_code == 403
    assert staff.get("/v1/me").status_code == 200
    with pytest.raises(Failure), db.transaction(org) as store:
        recover_account(store, org, "purchaser", "help-123")
    issued = owner.post(RECOVERY, json=CHECKED)
    assert issued.status_code == 201 and issued.headers["cache-control"] == "no-store"
    reset = issued.json()["code"]
    assert staff.get("/v1/me").status_code == 401
    assert owner.get("/v1/settings").json()["invitations"][0]["recovery"]
    assert browser().post("/v1/enrollments/prepare", json={"code": reset}).json()["recovery"]
    replacement = owner.post(RECOVERY, json=CHECKED).json()["code"]
    assert browser().post("/v1/enrollments/prepare", json={"code": reset}).status_code == 403
    one, two = browser(), browser()
    payload, seed = prepare(one, replacement)
    assert "company" not in payload
    payload["otp"] = active_code(seed)
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(
                lambda client: client.post("/v1/enrollments/complete", json=payload).status_code,
                (one, two),
            )
        )
    assert sorted(results) == [201, 403]
    changed = (one, two)[results.index(201)].get("/v1/me").json()["actor"]
    for field in ("user", "roles", "category", "limit", "org"):
        assert changed[field] == before[field]
    assert changed["epoch"] > before["epoch"]
    assert not owner.get("/v1/settings").json()["invitations"]
    with db.transaction(org) as store:
        events = str(store.db.execute("SELECT actor,kind,details FROM events").fetchall())
        assert "recovery_issued" in events and "user-123" in events
        assert all(value not in events for value in (reset, replacement, seed, payload["password"]))


def test_operator_can_recover_only_active_owner_and_preserves_company(enrollment, db):
    org, code, browser, _ = enrollment
    owner = browser()
    activate(owner, code)
    pending = invite(owner)
    with db.transaction(org) as store:
        grant = recover_account(store, org, "director", "case-34")
        assert store.credentials("director")["second_factor"] is None
        assert not store.db.execute("SELECT 1 FROM sessions").fetchall()
    assert owner.get("/v1/me").status_code == 401
    assert browser().post("/v1/enrollments/prepare", json={"code": pending}).status_code == 403
    new = browser()
    data = activate(new, grant["code"])
    assert "company" not in data
    profile = new.get("/v1/me").json()
    assert profile["name"] == "Мастерская" and profile["actor"]["roles"] == ["owner"]
    assert new.get("/v1/settings").status_code == 200
    assert new.post("/v1/enrollments/complete", json=data).status_code == 403
    with db.transaction(org) as store:
        assert store.one("SELECT count(*) n FROM organizations")["n"] == 1
        assert store.one("SELECT count(*) n FROM members")["n"] == 1
        assert (
            store.one("SELECT actor FROM events WHERE kind='recovery_issued'")["actor"]
            == "system/operator"
        )


def test_recovery_revocation_and_disabled_member(enrollment):
    _, code, browser, _ = enrollment
    owner = browser()
    activate(owner, code)
    activate(browser(), invite(owner))
    for action in ("withdraw", "disable"):
        token = owner.post(RECOVERY, json=CHECKED).json()["code"]
        body, seed = prepare(browser(), token)
        if action == "withdraw":
            assert owner.delete("/v1/settings/invitations/purchaser").status_code == 204
        else:
            assert (
                owner.put(
                    "/v1/settings/members",
                    json={"login": "purchaser", "roles": ["buyer"], "enabled": False, "limit": "0"},
                ).status_code
                == 204
            )
        assert (
            browser()
            .post("/v1/enrollments/complete", json={**body, "otp": active_code(seed)})
            .status_code
            == 403
        )
    assert owner.post(RECOVERY, json=CHECKED).status_code == 403


def test_personal_password_and_new_phone_are_bound_to_live_session(enrollment, db, monkeypatch):
    org, code, browser, _ = enrollment
    owner = browser()
    body, first_seed = prepare(owner, code)
    now = int(time())
    monkeypatch.setattr("procurement.adapters.auth.time", SimpleNamespace(time=lambda: now))
    original_otp = pyotp.TOTP(first_seed).at(now)
    assert owner.post("/v1/enrollments/complete", json={**body, "otp": original_otp}).status_code == 201
    previous = browser()
    previous.cookies.update(owner.cookies)
    personal = "/v1/me/security"
    factor = "/v1/me/factor"
    assert browser().post(factor).status_code == 401
    assert browser().post(personal, json={"current": "x", "otp": "123456"}).status_code == 401
    pending = invite(owner)
    new_password = uuid4().hex
    change = {"current": body["password"], "otp": original_otp, "password": new_password}
    assert owner.post(personal, json=change).status_code == 403
    old_factor = owner.post(factor).raise_for_status().json()
    now += 30
    change["otp"] = pyotp.TOTP(first_seed).at(now)
    assert owner.post(personal, json={**change, "current": "incorrect"}).status_code == 403
    assert owner.post(personal, json={**change, "password": body["password"]}).status_code == 422
    assert owner.post(personal, json=change).status_code == 201
    assert previous.get("/v1/me").status_code == 401
    assert owner.get("/v1/me").status_code == 200
    assert browser().post("/v1/enrollments/prepare", json={"code": pending}).status_code == 403
    login = dict(org=org, login="director", password=new_password, otp=change["otp"])
    assert browser().post("/v1/sessions", json=login).status_code == 401
    now += 30
    replace = {"current": new_password, "otp": pyotp.TOTP(first_seed).at(now)}
    assert owner.post(personal, json=replace).status_code == 422
    foreign = {
        **replace,
        "proof": old_factor["proof"],
        "new_otp": pyotp.TOTP(old_factor["seed"]).at(now),
    }
    assert owner.post(personal, json=foreign).status_code == 422
    response = owner.post(factor)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    fresh = response.json()
    replace.update(proof=fresh["proof"], new_otp=pyotp.TOTP(fresh["seed"]).at(now))
    previous.cookies.update(owner.cookies)
    assert owner.post(personal, json=replace).status_code == 201
    assert previous.get("/v1/me").status_code == 401
    now += 30
    login.update(otp=pyotp.TOTP(fresh["seed"]).at(now))
    assert (
        browser().post("/v1/sessions", json={**login, "password": body["password"]}).status_code == 401
    )
    assert browser().post("/v1/sessions", json=login).status_code == 201
    with db.transaction(org) as store:
        events = str(store.db.execute("SELECT actor,kind,details FROM events").fetchall())
        assert all(
            value not in events for value in (new_password, first_seed, fresh["seed"], fresh["proof"])
        )
        assert store.one("SELECT count(*) n FROM events WHERE kind='credentials_rotated'")["n"] == 2


def test_two_tabs_cannot_change_credentials_twice(enrollment, db, monkeypatch):
    org, code, browser, _ = enrollment
    one, two = browser(), browser()
    now = int(time())
    monkeypatch.setattr("procurement.adapters.auth.time", SimpleNamespace(time=lambda: now))
    data, seed = prepare(one, code)
    assert (
        one.post("/v1/enrollments/complete", json={**data, "otp": pyotp.TOTP(seed).at(now)}).status_code
        == 201
    )
    two.cookies.update(one.cookies)
    now += 30
    changes = dict(current=data["password"], otp=pyotp.TOTP(seed).at(now), password=uuid4().hex)
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(lambda c: c.post("/v1/me/security", json=changes).status_code, (one, two))
        )
    assert results.count(201) == 1 and set(results) <= {201, 401, 403}
    with db.transaction(org) as store:
        assert store.one("SELECT count(*) n FROM sessions")["n"] == 1
        assert store.one("SELECT count(*) n FROM events WHERE kind='credentials_rotated'")["n"] == 1


def test_owners_cannot_revoke_each_other_simultaneously(enrollment, db):
    org, code, browser, _ = enrollment
    director, deputy = browser(), browser()
    activate(director, code)
    grant = director.post(
        "/v1/settings/invitations",
        json={"login": "deputy", "roles": ["owner"], "limit": "0"},
    ).raise_for_status()
    activate(deputy, grant.json()["code"])
    start = Barrier(2, timeout=5)

    def request_reset(client, target):
        start.wait()
        return client.post(RECOVERY.replace("purchaser", target), json=CHECKED).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(request_reset, (director, deputy), ("deputy", "director")))
    assert results.count(201) == 1 and set(results) <= {201, 401, 403}
    assert sorted(client.get("/v1/me").status_code for client in (director, deputy)) == [200, 401]
    with db.transaction(org) as store:
        assert store.one("SELECT count(*) n FROM members WHERE second_factor IS NOT NULL")["n"] == 1
        assert store.one("SELECT count(*) n FROM events WHERE kind='recovery_issued'")["n"] == 1
