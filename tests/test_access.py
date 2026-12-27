from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from queue import Queue
from time import monotonic, sleep
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from procurement.adapters.auth import Passwords
from procurement.domain.types import Actor, Failure, Organization, Role, Warehouse
from procurement.service.access import Access
from scripts.code import active_code


def test_access_and_revocation(db):
    org = uuid4().hex
    owner = Actor(org, "owner", frozenset({Role.OWNER}), mfa=True)
    password = uuid4().hex
    access = Access(db, Passwords(Fernet.generate_key().decode()))
    seed = access.provision(
        Organization(org, "Тест"), Warehouse("A", "Центр", "Снабжение"), owner, password
    )
    otp = active_code(seed)
    first = access.login(org, "owner", password, otp, "local")
    with pytest.raises(Failure):
        access.login(org, "owner", password, otp, "local")
    assert access.session(first) == owner
    member = replace(owner, user="buyer", roles=frozenset({Role.BUYER}))
    second = access.invite(owner, member, password)
    session = access.login(org, "buyer", password, active_code(second), "local")
    assert access.session(session) == member
    with pytest.raises(Failure):
        access.settings(member)
    access.update(owner, member, False)
    with pytest.raises(Failure, match="отозвана"):
        access.session(session)
    access.logout(first)
    with pytest.raises(Failure):
        access.session(first)


def test_audited_credentials_and_inactive_invite(db):
    org = uuid4().hex
    owner = Actor(org, "owner", frozenset({Role.OWNER}), mfa=True)
    old = uuid4().hex
    fresh = uuid4().hex
    service = Access(db, Passwords(Fernet.generate_key().decode()))
    service.provision(Organization(org, "Тест"), Warehouse("A", "Центр", "Отдел"), owner, old)
    buyer = replace(owner, user="buyer", roles=frozenset({Role.BUYER}))
    original = service.invite(owner, buyer, old, enabled=False)
    with pytest.raises(Failure):
        service.login(org, "buyer", old, active_code(original), "local")
    with pytest.raises(Failure):
        service.rotate(owner, "owner", fresh)
    with pytest.raises(Failure):
        service.rotate(buyer, "owner", fresh)
    service.update(owner, buyer, True)
    session = service.login(org, "buyer", old, active_code(original), "local")
    previous = service.session(session)
    seed = service.rotate(owner, "buyer", fresh)
    assert seed != original
    with pytest.raises(Failure):
        service.session(session)
    with pytest.raises(Failure):
        service.login(org, "buyer", old, active_code(seed), "local")
    with pytest.raises(Failure, match="Права изменились"), db.transaction(org) as store:
        store.check_actor(previous)
    active = service.login(org, "buyer", fresh, active_code(seed), "local")
    assert service.session(active).epoch > previous.epoch
    with db.transaction(org) as store:
        audit = store.one("SELECT actor,subject,details FROM events WHERE kind='credentials_rotated'")
        assert audit == {"actor": "owner", "subject": "buyer", "details": {}}
    with pytest.raises(Failure, match="код организации"):
        service.provision(
            Organization("цех", "Тест"),
            Warehouse("A", "Центр", "Отдел"),
            replace(owner, org="цех"),
            old,
        )


def test_code_spans_boundary(monkeypatch):
    import pyotp

    from scripts import code

    seed = pyotp.random_base32()
    moments = iter([599.92, 600.02])
    waited = []
    monkeypatch.setattr(code, "time", lambda: next(moments))
    monkeypatch.setattr(code, "sleep", waited.append)
    assert code.active_code(seed) == pyotp.TOTP(seed).at(600)
    assert waited == pytest.approx([0.1])


@pytest.mark.parametrize("channel", ["session", "connector"])
@pytest.mark.parametrize("operation", ["change_access", "revoke_key", "disable", "rollback"])
def test_authority_cannot_cross_revocation(db, tenant, channel, operation):
    buyer, _ = tenant
    owner = Actor(buyer.org, "owner", frozenset({Role.OWNER}), mfa=True)
    bridge = Actor(buyer.org, "bridge", frozenset({Role.CONNECTOR}))
    digest = uuid4().hex
    target = buyer if channel == "session" else bridge
    with db.transaction(buyer.org) as store:
        store.add_member(owner, "disabled", "", buyer.user)
        if channel == "session":
            store.start_session(buyer.user, digest, 1, buyer.epoch)
        else:
            store.add_member(bridge, "disabled", "", owner.user)
            store.register_connector(owner, bridge.user, digest)
    started = Queue()

    def concurrent_read():
        with db.transaction(buyer.org) as store:
            started.put(store.db.info.backend_pid)
            return store.resolve(digest) if channel == "session" else store.connector(digest)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with (
            db.transaction(buyer.org) as store,
            store.db.transaction(force_rollback=operation == "rollback"),
        ):
            changed = (
                replace(target, roles=frozenset({Role.MANAGER})) if channel == "session" else target
            )
            if operation == "revoke_key":
                if channel == "session":
                    store.logout(digest)
                else:
                    store.register_connector(owner, bridge.user, uuid4().hex)
            else:
                store.change_access(owner, changed, operation != "disable")
            pending = pool.submit(concurrent_read)
            pid = started.get(timeout=5)
            until = monotonic() + 3
            while not store.one("SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s)) AS locked", (pid,))[
                "locked"
            ]:
                assert monotonic() < until and not pending.done()
                sleep(0.01)
        if operation == "rollback":
            assert pending.result(timeout=5) == replace(target, mfa=channel == "session")
            return
        with pytest.raises(Failure) as denied:
            pending.result(timeout=5)
    assert denied.value.status == 401
