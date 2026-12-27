import json
from pathlib import Path

import pytest
import yaml

from procurement.domain.types import Actor, Failure, Role
from procurement.runtime import database_url, endpoint, secure
from scripts.bootstrap import complete
from scripts.guard import inspect_file
from scripts.start import configure


def test_secrets_are_component_scoped(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    for value in (
        {"APP_ENV": "lab"},
        {"LD_PRELOAD": "unexpected"},
        {"MFA_KEY": "wrong-role"},
        {"MIGRATION_URL": "db"},
        {"WORKER_ORGS": []},
        [],
    ):
        with pytest.raises(ValueError):
            configure("worker", value)
    with pytest.raises(ValueError):
        configure("bootstrap", {})
    with pytest.raises(ValueError):
        configure("api", {"ML_URL": "https://model.example"})
    monkeypatch.setenv("APP_ENV", "dev")
    with pytest.raises(ValueError):
        secure()


def test_encrypted_services(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    for url in (
        "http://objects",
        "https:",
        "https://objects?secret",
        "https://name@" + "objects",
        "https://objects:0",
        "https://a\\x",
    ):
        with pytest.raises(ValueError):
            endpoint(url)
    assert endpoint("https://objects:8443") == "https://objects:8443"
    for dsn in [
        "dbname=orders",
        "host=db sslmode=require",
        "host=/private/db hostaddr=127.0.0.1",
        "host=db,/x sslmode=verify-full",
        "service=other host=db sslmode=verify-full",
    ]:
        with pytest.raises(ValueError):
            database_url(dsn)
    assert database_url("host=/private/db")
    assert database_url("postgresql://db/orders?sslmode=verify-full")
    monkeypatch.setenv("APP_ENV", "lab")
    assert endpoint("http://objects:8333") and database_url("host=db")


@pytest.mark.parametrize("role", [Role.SUPPORT, Role.ANALYST, Role.CONNECTOR])
def test_separate_duties(role):
    actor = Actor("t", "support", frozenset({Role.BUYER, role}), mfa=True)
    with pytest.raises(Failure, match="отдельные"):
        actor.require(Role.BUYER)


def test_idempotent_seed(tmp_path):
    users = {"admin", "buyer", "lead", "finance", "analyst", "support", "bridge"}
    path = tmp_path / "list.json"
    assert not complete(users, True, path)
    path.write_text(
        json.dumps(
            {login: dict(org="demo", login=login, password="temp", seed="test") for login in users}
        )
    )
    assert complete(users | {"new"}, True, path)
    assert not complete(users, False, path)
    assert not complete(users - {"buyer"}, True, path)


@pytest.mark.parametrize("path", ["deploy/compose.yaml", "deploy/nginx.conf"])
def test_no_deployment_comments(path):
    with pytest.raises(ValueError, match="Комментарий"):
        inspect_file(path, b"# comment")


def test_lab_builds_each_image_only_once():
    services = yaml.safe_load(Path("deploy/compose.yaml").read_text())["services"]
    built = [service["image"] for service in services.values() if "build" in service]
    assert len(built) == len(set(built)) == 5
    assert services["worker"]["image"] == services["api"]["image"]
    assert services["worker"]["pull_policy"] == "never"
    assert services["login"]["image"] == services["bootstrap"]["image"]
