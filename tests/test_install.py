import ast
import json
import ssl
import stat
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from scripts import install, install_engine, install_recovery, install_upkeep
from scripts.install_config import (
    BASE_IMAGES,
    COMPONENTS,
    ROOT,
    binding,
    credentials,
    load_keys,
    location,
    networks,
    operation_keys,
    private,
    recovery_keys,
    tls_files,
    verify_tls,
)
from scripts.install_engine import Installation, pin_images
from scripts.install_recovery import archive, installed_profile, preflight, profile, resume
from scripts.installation_tls import identity
from scripts.start import ALLOWED


def images():
    return {name: "sha256:" + str(i) * 64 for i, name in enumerate((*COMPONENTS, *BASE_IMAGES), 1)}


def instance(path, phase="ready"):
    return Installation(
        path,
        {
            "images": images(),
            "project": "procurement-company-" + "a" * 16,
            "phase": phase,
            "db": "orders",
            "bucket": "inputs",
        },
    )


def test_same_database_and_objects_as_ci_without_demo_data():
    spec = yaml.safe_load((ROOT / "deploy/company.yaml").read_text())
    services = spec["services"]
    lab = yaml.safe_load((ROOT / "deploy/compose.yaml").read_text())["services"]
    assert {lab["db"]["image"], lab["objects"]["image"]} == set(BASE_IMAGES.values())
    assert services["db"]["network_mode"] == "none"
    assert "--auth-local=scram-sha-256" in services["db"]["environment"]["POSTGRES_INITDB_ARGS"]
    assert services["objects"]["networks"] == ["vault"]
    assert spec["networks"]["backend"]["internal"] and spec["networks"]["vault"]["internal"]
    assert {k for k, s in services.items() if s.get("ports")} == {"web"}
    for component in ("api", "worker"):
        assert services[component]["environment"]["APP_ENV"] == "production"
        assert services[component]["networks"] == ["backend"]
        assert services[component]["cap_drop"] == ["ALL"]
        assert services[component]["read_only"] and services[component]["healthcheck"]
    assert not set(("bootstrap", "login", "inference", "training")) & services.keys()
    for name in (
        "provision",
        "onboard",
        "check",
        "recovery",
        "resume",
        "monitor",
        "lifecycle",
        "export",
    ):
        assert services[name]["profiles"] == ["maintenance"]
        assert services[name]["logging"]["driver"] == "none"
    assert services["monitor"]["network_mode"] == "none"
    assert services["lifecycle"]["network_mode"] == "none"
    assert services["export"]["networks"] == ["backend"]
    assert services["monitor"]["secrets"] == [{"source": "monitor", "target": "runtime"}, "files-cert"]


def test_installer_cli_supports_python_310():
    for path in [
        *(ROOT / "scripts").glob("install*.py"),
        ROOT / "scripts/observations.py",
        ROOT / "scripts/portability.py",
    ]:
        if path.name != "installation_tls.py":
            ast.parse(path.read_text(), feature_version=(3, 10))


def test_distinct_credential_sets_and_keyring(tmp_path):
    keys = recovery_keys("factory", "owner", "Europe/Moscow")
    instance = credentials(tmp_path, keys, False)
    assert instance["org"] == "factory" and instance["phase"] == "new"
    assert load_keys(tmp_path / "keyring.json") == keys
    configs = {}
    for name in (
        "provision",
        "probe",
        "onboard",
        "api",
        "worker",
        "resume",
        "recovery",
        "monitor",
        "lifecycle",
        "export",
    ):
        path = tmp_path / name
        config = json.loads(path.read_text())
        assert not config.keys() - ALLOWED[name]
        assert stat.S_IMODE(path.stat().st_mode) == 0o444
        configs[name] = config
    assert "RESTORE_DSN" not in configs["recovery"]
    assert set(configs["monitor"]) == {"MONITOR_DSN"}
    assert set(configs["lifecycle"]) == {"LIFECYCLE_DSN"}
    assert "procurement_export" in configs["export"]["EXPORT_DSN"]
    assert configs["export"]["AWS_ACCESS_KEY_ID"] != configs["probe"]["AWS_ACCESS_KEY_ID"]
    access = json.loads((tmp_path / "objects").read_text())["identities"]
    assert [i["actions"] for i in access if i["name"] == "export"] == [["Read:" + instance["bucket"]]]
    assert configs["provision"]["APP_PASSWORD"] != configs["provision"]["MONITOR_PASSWORD"]
    assert configs["provision"]["MONITOR_PASSWORD"] in configs["monitor"]["MONITOR_DSN"]
    operation_keys(tmp_path, instance["db"])
    assert json.loads((tmp_path / "monitor").read_text()) == configs["monitor"]
    assert configs["worker"]["WORKER_ORGS"] == "factory"
    assert "ML_URL" not in configs["api"]
    assert {k for k, v in configs.items() if keys["mfa"] in v.values()} == {"api"}
    assert {k for k, v in configs.items() if keys["archive"] in v.values()} == {"recovery"}
    assert "MIGRATION_URL" not in configs["onboard"] and len(configs["onboard"]) == 2
    assert "S3_ENDPOINT" not in configs["onboard"]
    assert configs["probe"]["S3_ENDPOINT"].startswith("https://")
    assert keys["archive"] != keys["mfa"]
    target = tmp_path / "new"
    target.mkdir(mode=0o700)
    restored = credentials(target, keys, True)
    assert restored["db"].endswith("_restore") and restored["bucket"].endswith("-restore")
    assert restored["project"] != instance["project"]
    assert (target / "db").read_bytes() != (tmp_path / "db").read_bytes()
    assert json.loads((target / "api").read_text())["MFA_KEY"] == keys["mfa"]
    (tmp_path / "keyring.json").chmod(0o644)
    with pytest.raises(ValueError):
        load_keys(tmp_path / "keyring.json")


def test_company_networks():
    assert networks(None) == {}
    isolated = networks("10.55.21.0/24")["networks"]
    assert [network["ipam"]["config"][0]["subnet"] for network in isolated.values()] == [
        "10.55.21.0/26",
        "10.55.21.64/26",
        "10.55.21.128/26",
    ]
    for bad in ("8.8.8.0/24", "10.0.0.1/24", "172.15.0.0/24", "192.168.0.0/16", "127.0.0.0/24"):
        with pytest.raises(ValueError):
            networks(bad)


def test_installation_paths_and_network_restrictions(tmp_path):
    for unsafe in (ROOT, ROOT / "deploy/secrets", tmp_path / "x:y", tmp_path / "a$b"):
        with pytest.raises(ValueError):
            location(unsafe)
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        private(tmp_path)
    for address in ("0.0.0.0", "10.0.0.2", "::1", "not-an-ip"):
        with pytest.raises(ValueError):
            binding(address, 443, None, None, None)
    for domain in ("bad/host", "bad host", "example.com;quit", "x:8181", ""):
        with pytest.raises(ValueError):
            binding("127.0.0.1", 443, domain, tmp_path, tmp_path)
    for org, login, zone in (("x.y", "a", "UTC"), ("abc", "a/b", "UTC"), ("abc", "a", "not_a_zone")):
        with pytest.raises(ValueError):
            recovery_keys(org, login, zone)


def test_tls_roots_are_independent_and_key_replacement_is_prechecked(tmp_path):
    local = binding("127.0.0.1", 18769, None, None, None)
    pairs = {name: identity(name) for name in ("files", "localhost")}
    tls_files(tmp_path, local, pairs, None, None, None)
    assert (tmp_path / "files-key").read_text() != (tmp_path / "site-key").read_text()
    cert, secret, ca = [tmp_path / ("site-" + suffix) for suffix in ("cert", "key", "ca")]
    verify_tls(cert, secret, ca, "localhost")
    with pytest.raises(ssl.SSLCertVerificationError):
        verify_tls(cert, secret, tmp_path / "files-ca", "localhost")
    with pytest.raises(ssl.SSLError):
        verify_tls(cert, tmp_path / "files-key", ca, "localhost")
    public = binding("0.0.0.0", 443, "purchases.example", cert, secret)
    with pytest.raises(ssl.SSLCertVerificationError):
        tls_files(tmp_path, public, pairs, cert, secret, ca)
    assert cert.read_text() == pairs["localhost"]["cert"]
    assert secret.read_text() == pairs["localhost"]["key"]
    assert "purchases.example" not in (tmp_path / "site.conf").read_text()


def test_images_pinned_and_missing_volumes_stop_before_creation(tmp_path, monkeypatch):
    docker = Mock(return_value=b"")
    monkeypatch.setattr(install_engine, "docker", docker)
    with pytest.raises(ValueError):
        pin_images({"web": "latest"})
    assert not docker.called
    with pytest.raises(ValueError, match="том"):
        instance(tmp_path).start_services("db")
    assert all(call.args[:2] == ("volume", "ls") for call in docker.call_args_list)
    tags = images()
    monkeypatch.setattr(install_engine, "image_id", lambda name: "sha256:" + name.split("content-")[-1])
    assert pin_images(tags) == tags
    assert sum(c.args[:2] == ("image", "tag") for c in docker.call_args_list) == 5


def test_recovery_must_not_overwrite_data_or_bypass_quarantine(tmp_path):
    app = instance(tmp_path)
    with pytest.raises(ValueError):
        archive(app, "backup", tmp_path / "copy")
    with pytest.raises(ValueError):
        archive(app, "restore", tmp_path.parent / "test")
    with pytest.raises(ValueError):
        resume(app, tmp_path / "none", "test")
    for phase in ("quarantine", "restoring", "suspended", "suspending", "reopening"):
        with pytest.raises(ValueError):
            instance(tmp_path, phase).start()


def test_failed_backup_restarts_current_services_without_applying_update(tmp_path, monkeypatch):
    app = instance(tmp_path)
    monkeypatch.setattr(Installation, "check", Mock())
    app.assert_volumes = Mock()
    app.compose = Mock()
    monkeypatch.setattr(install_upkeep, "prepare_images", lambda local: images())
    monkeypatch.setattr(install_upkeep, "archive", Mock(side_effect=RuntimeError("test")))
    with pytest.raises(RuntimeError):
        install_upkeep.upgrade(app, tmp_path / "copy", True)
    assert app.state["phase"] == "ready"
    assert [call.args[0] for call in app.compose.call_args_list] == ["stop", "start"]
    assert not (tmp_path / "instance.json").exists()


def test_restore_profile_matches_live_settings_even_after_keyring_moved(tmp_path):
    keys = recovery_keys("factory", "owner", "UTC")
    state = credentials(tmp_path, keys, False)
    app = Installation(tmp_path, {**state, "images": images()})
    assert installed_profile(app) == profile(keys)
    assert profile(dict(reversed(keys.items()))) == profile(keys)
    for field in ("mfa", "archive", "org", "login", "zone"):
        assert profile({**keys, field: "another"}) != profile(keys)
    changed = recovery_keys("factory", "owner", "UTC")
    ring = tmp_path / "keyring.json"
    ring.rename(tmp_path / "moved")
    assert installed_profile(app) == profile(keys)
    ring.write_text(json.dumps(changed))
    ring.chmod(0o400)
    with pytest.raises(ValueError, match="не совпадают"):
        installed_profile(app)


def test_restore_preflight_keeps_secrets_out_of_arguments_and_target_free(tmp_path, monkeypatch):
    source = tmp_path / "snapshot"
    home = tmp_path / "copy"
    source.mkdir(mode=0o700)
    keys = recovery_keys("factory", "owner", "UTC")
    args = SimpleNamespace(
        folder=source,
        listen="127.0.0.1",
        port=18769,
        domain=None,
        cert=None,
        key=None,
        network=None,
        ca=None,
        local_images=True,
    )
    docker = Mock(side_effect=subprocess.CalledProcessError(1, ["docker"]))
    monkeypatch.setattr(install_recovery, "docker", docker)
    monkeypatch.setattr(install, "prepare_images", lambda local: images())
    with pytest.raises(ValueError, match="каталогом data"):
        preflight("image", home, source, keys)
    with pytest.raises(ValueError, match="Разделите"):
        preflight("image", source / "inside", source, keys)
    assert not docker.called
    (source / "data").mkdir()
    with pytest.raises(subprocess.CalledProcessError):
        install.create(home, args, keys, restore=True)
    assert not home.exists() and docker.call_count == 1
    command = docker.call_args
    assert "--network=none" in command.args and "--read-only" in command.args
    assert str(source) + ":/snapshot:ro" in command.args
    assert all(v not in str(command.args) for v in (keys["mfa"], keys["archive"], keys["org"]))
    assert json.loads(command.kwargs["data"]) == {"key": keys["archive"], "profile": profile(keys)}
    docker.side_effect = None
    docker.return_value = b'{"profiled":true,"snapshot":"test"}'
    preflight("image", home, source, keys)
    assert not home.exists()


def test_interrupted_resume_can_be_repeated_only_with_same_ticket(tmp_path):
    app = instance(tmp_path, "quarantine")
    app.state["org"] = "factory"
    app.start_services = Mock()
    app.start = Mock()
    app.check = Mock()
    app.task = Mock(side_effect=[RuntimeError("interrupted"), None])
    records = tmp_path / "records.json"
    records.write_text("[]")
    with pytest.raises(RuntimeError):
        resume(app, records, "ticket-123")
    assert json.loads((tmp_path / "instance.json").read_text())["phase"] == "quarantine"
    with pytest.raises(ValueError, match="прежним"):
        resume(app, records, "wrong")
    assert not app.start.called and app.task.call_count == 1
    resume(app, records, "ticket-123")
    assert app.check.called and app.start.called
    assert app.state["phase"] == "ready" and app.state["operation"] is None
