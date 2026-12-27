import json
import runpy
import sys
from pathlib import Path

import psycopg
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


def test_inference_has_no_external_network_or_public_binding():
    spec = yaml.safe_load(Path("deploy/runtime.yaml").read_text())
    model = spec["services"]["inference"]
    gateway = spec["services"]["model-gateway"]
    assert model["networks"] == ["model"] and spec["networks"]["model"]["internal"]
    assert "ports" not in model
    assert gateway["networks"] == ["model", "model_ingress"]
    assert gateway["ports"] == ["127.0.0.1:${INFERENCE_PORT:-18021}:8080"]
    assert gateway["profiles"] == model["profiles"] == ["inference"]


@pytest.mark.parametrize("path", ["deploy/compose.yaml", "deploy/nginx.conf", "deploy/inference.conf"])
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


@pytest.mark.parametrize(
    "path,variable",
    [
        ("procurement/repository/migrate.py", "MIGRATION_URL"),
        ("scripts/contract.py", "CONTRACT_DSN"),
        ("scripts/probe.py", "DATABASE_URL"),
        ("scripts/probe.py", "S3_ENDPOINT"),
    ],
)
def test_direct_commands_validate_before_connecting(path, variable, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Подключение до проверки адресов")

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("S3_ENDPOINT", "https://objects.example")
    monkeypatch.setenv("DATABASE_URL", "host=db sslmode=verify-full")
    monkeypatch.setenv(variable, "http://objects.example" if variable == "S3_ENDPOINT" else "host=db")
    monkeypatch.setattr(psycopg, "connect", forbidden)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            path,
            "--org",
            "org",
            "--reference",
            "case-17",
            "--name",
            "Учебный",
            "--effective",
            "2026-01-01",
            "--allowance",
            "10",
            "--monthly",
            "1",
        ],
    )
    with pytest.raises(ValueError, match="PostgreSQL|HTTPS"):
        runpy.run_path(path, run_name="__main__")
