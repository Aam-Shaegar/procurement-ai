import os
from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest

from procurement.adapters.files import S3, SheetReader
from procurement.domain.types import Actor, Role
from procurement.repository.base import Database
from procurement.repository.calculations import CalculationRepository
from procurement.repository.migrate import migrate
from procurement.service.imports import Imports
from procurement.service.requests import RequestsService
from tests.test_domain import BUYER, REQUEST


@pytest.fixture(scope="session")
def db():
    if not os.getenv("TEST_DSN"):
        pytest.skip("Для интеграции нужен TEST_DSN")
    admin = os.environ["TEST_ADMIN_DSN"]
    with psycopg.connect(admin) as conn:
        assert conn.info.dbname.endswith("_test")
    migrate(admin, 1)
    migrate(admin)
    assert migrate(admin) == []
    database = Database(os.environ["TEST_DSN"], CalculationRepository)
    database.open()
    yield database
    database.close()


def setup_tenant(db):
    org = uuid4().hex
    buyer = replace(BUYER, org=org)
    manager = Actor(org, "lead", frozenset({Role.MANAGER}), Decimal(100000), mfa=True)
    with db.transaction(org) as store:
        store.db.execute("INSERT INTO organizations(name,quota) VALUES('Испытания',200000)")
        store.db.execute("INSERT INTO warehouses(id,name,division) VALUES('Центр','Центр','Отдел')")
        for actor in [buyer, manager]:
            store.db.execute(
                "INSERT INTO members(login,roles,max_amount,category,password_hash) VALUES(%s,%s,%s,%s,'disabled')",
                (actor.user, list(actor.roles), actor.limit, actor.category),
            )
    RequestsService(db).create(buyer, replace(REQUEST, number=1), "Тест")
    return buyer, manager


@pytest.fixture
def tenant(db):
    return setup_tenant(db)


@pytest.fixture
def imports(db):
    bucket = os.getenv("S3_BUCKET", "")
    if not bucket.endswith("-test"):
        pytest.skip("Требуется тестовый бакет S3")
    return Imports(db, S3(os.environ["S3_ENDPOINT"], bucket), SheetReader())
