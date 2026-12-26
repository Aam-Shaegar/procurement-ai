from dataclasses import replace
from uuid import uuid4

import pyotp
import pytest
from cryptography.fernet import Fernet

from procurement.adapters.auth import Passwords
from procurement.domain.types import Actor, Failure, Organization, Role, Warehouse
from procurement.service.access import Access


def test_access_and_revocation(db):
    org = uuid4().hex
    owner = Actor(org, "owner", frozenset({Role.OWNER}), mfa=True)
    password = uuid4().hex
    access = Access(db, Passwords(Fernet.generate_key().decode()))
    seed = access.provision(
        Organization(org, "Тест"), Warehouse("A", "Центр", "Снабжение"), owner, password
    )
    otp = pyotp.TOTP(seed).now()
    first = access.login(org, "owner", password, otp, "local")
    with pytest.raises(Failure):
        access.login(org, "owner", password, otp, "local")
    assert access.session(first) == owner
    member = replace(owner, user="buyer", roles=frozenset({Role.BUYER}))
    second = access.invite(owner, member, password)
    session = access.login(org, "buyer", password, pyotp.TOTP(second).now(), "local")
    assert access.session(session) == member
    with pytest.raises(Failure):
        access.settings(member)
    access.update(owner, member, False)
    with pytest.raises(Failure, match="отозвана"):
        access.session(session)
    access.logout(first)
    with pytest.raises(Failure):
        access.session(first)
