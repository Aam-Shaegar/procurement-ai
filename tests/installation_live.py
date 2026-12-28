import json
import os
import re
import socket
import ssl
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from scripts.code import active_code
from scripts.install_config import ROOT, recovery_keys
from scripts.install_engine import Installation


def available():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def client(path: Path):
    info = json.loads((path / "instance.json").read_text())
    context = ssl.create_default_context(cafile=path / "site-ca")
    return httpx.Client(
        base_url=f"https://localhost:{info['port']}",
        verify=context,
        trust_env=False,
        timeout=15,
        headers={"X-Procurement": "1"},
    )


def install(folder: Path, *args, fail=False, answers=None):
    package = Path(os.environ.get("TEST_KIT", ROOT)).resolve()
    if args[0] in ("init", "setup", "restore"):
        key = "TEST_RESTORE_NETWORK" if args[0] == "restore" else "TEST_INSTALL_NETWORK"
        if block := os.environ.get(key):
            args = (*args, "--network", block)
    proc = subprocess.run(
        [
            os.environ.get("TEST_INSTALL_PYTHON", sys.executable),
            "-m",
            "scripts.install",
            "--home",
            str(folder),
            *args,
        ],
        cwd=package,
        input=answers.encode() if answers else None,
        capture_output=True,
        timeout=420,
    )
    if bool(proc.returncode) != fail:
        pytest.fail(f"{args[0]} завершился с кодом {proc.returncode}. {proc.stderr.decode()[-1500:]}")
    return proc.stdout.decode()


def fixture(path: Path, org: str):
    state = json.loads((path / "instance.json").read_text())
    if not state["local"] or state["org"] != org or state["listen"] != "127.0.0.1":
        raise RuntimeError("Ожидалась отдельная тестовая установка")
    return Installation(path, state)


def test_lifecycle(tmp_path):
    org = "sample" + uuid4().hex[:12]
    source = tmp_path / "source"
    copy = tmp_path / "copy"
    archive = tmp_path / "archive"
    marker = tmp_path / "list.json"
    ledger = tmp_path / "probes.jsonl"
    try:
        install(source, "init", "--org", org, "--local-images", "--port", available())
        install(source, "check")
        status = json.loads(install(source, "monitor"))
        assert status["ready"] and status["company"] == "pending" and not status["alerts"]
        assert status["site_certificate_days"] > 350 and status["files_certificate_days"] > 350
        assert status["recovery"] == "unknown"
        text = install(source, "invite")
        code = re.search(org + r"[.][A-Za-z0-9_-]{43}", text)[0]
        password = uuid4().hex
        with client(source) as owner:
            assert owner.get("/v1/me").status_code == 401
            assert owner.get("/third-party.json").status_code == 200
            icon = owner.get("/mark.svg").raise_for_status()
            assert icon.content == (ROOT / "web/public/mark.svg").read_bytes()
            seed = owner.post("/v1/enrollments/prepare", json=dict(code=code)).raise_for_status().json()
            body = dict(
                code=code,
                proof=seed["proof"],
                password=password,
                otp=active_code(seed["seed"]),
                company=dict(
                    name="Тестовая компания", warehouse="Основной", division="Отдел", purchase=True
                ),
            )
            enrolled = owner.post("/v1/enrollments/complete", json=body).raise_for_status()
            assert enrolled.status_code == 201
            assert {"secure", "httponly", "samesite=strict"} <= set(
                enrolled.headers["set-cookie"].lower().split("; ")
            )
            assert owner.get("/v1/requests").json() == []
            upload = (
                owner.post(
                    "/v1/files",
                    files={"file": ("demand.csv", (ROOT / "examples/demand.csv").read_bytes())},
                )
                .raise_for_status()
                .json()
            )
            layout = {field: upload["preview"][0][field] for field in ("sheet", "header", "mapping")}
            order = {
                "file_id": upload["id"],
                "id": "TEST-1",
                "title": "Проверка",
                "due": str(date.today() + timedelta(days=10)),
                "warehouse": "main",
                "layout": layout,
                "suppliers": ["Склад"],
            }
            assert owner.post("/v1/requests", json=order).status_code == 201
            assert (
                owner.post(
                    "/v1/settings/invitations", json=dict(login="expert", limit="0", roles=["expert"])
                ).status_code
                == 201
            )
            install(source, "invite", fail=True)
            active = json.loads(install(source, "monitor", "--ledger", ledger, "--rub-per-gib", "10"))
            assert active["company"] == "active" and not active["alerts"]
            assert active["metrics"]["object_bytes"] == len((ROOT / "examples/demand.csv").read_bytes())
            assert active["storage_rub_month"] == "0.00"
            assert all(
                value not in ledger.read_text()
                for value in (org, password, code, seed["seed"], "TEST-1", upload["digest"])
            )
            install(source, "stop")
            offline = json.loads(install(source, "monitor", "--ledger", ledger, fail=True))
            assert (
                not offline["ready"]
                and "unavailable" in offline["alerts"]
                and "worker" in offline["missing"]
            )
            report = json.loads(install(source, "month", offline["at"][:7], ledger, fail=True))
            assert report["unavailable"] == 1 and report["target_met"] is None
            install(source, "start")
            assert owner.get("/v1/requests").raise_for_status().json()[0]["id"] == "TEST-1"
            install(source, "backup", archive)
            install(source, "verify", archive)
            install(source, "backup", archive, fail=True)
            damaged = tmp_path / "wrong-keys.json"
            original = json.loads((source / "keyring.json").read_text())
            alternative = recovery_keys(org, "director", "Europe/Moscow")
            for field in ("mfa", "archive"):
                damaged.write_text(json.dumps({**original, field: alternative[field]}))
                damaged.chmod(0o600)
                install(
                    copy,
                    "restore",
                    archive,
                    "--keyring",
                    damaged,
                    "--local-images",
                    "--port",
                    available(),
                    fail=True,
                )
                assert not copy.exists()
            install(
                source,
                "restore",
                archive,
                "--keyring",
                source / "keyring.json",
                "--local-images",
                fail=True,
            )
            install(
                copy,
                "restore",
                archive,
                "--keyring",
                source / "keyring.json",
                "--local-images",
                "--port",
                available(),
            )
            assert fixture(copy, org).state["phase"] == "quarantine"
            install(copy, "start", fail=True)
            marker.write_text(json.dumps([{"key": "extra", "number": "123", "posted": False}]))
            install(copy, "resume", "--ticket", "sample-123", "--records", marker, fail=True)
            assert fixture(copy, org).state["phase"] == "quarantine"
            marker.write_text("[]")
            install(copy, "resume", "--ticket", "sample-other", "--records", marker, fail=True)
            assert fixture(copy, org).state["phase"] == "quarantine"
            counter = int(time.time()) // 30
            install(copy, "resume", "--ticket", "sample-123", "--records", marker)
            install(copy, "check")
            with marker.open("rb") as stream:
                fixture(copy, org).task(
                    "resume",
                    "resume",
                    "--org=" + org,
                    "--ticket=sample-123",
                    stdin=stream,
                    capture=True,
                )
            recovered = json.loads(install(copy, "monitor"))
            assert recovered["company"] == "active" and recovered["scope"] != active["scope"]
            assert recovered["metrics"]["object_bytes"] == active["metrics"]["object_bytes"]
            with client(copy) as restored:
                restored.cookies.update(owner.cookies)
                assert restored.get("/v1/me").status_code == 401
                while int(time.time()) // 30 <= counter:
                    time.sleep(0.5)
                login = {
                    "org": org,
                    "login": "director",
                    "password": password,
                    "otp": active_code(seed["seed"]),
                }
                assert restored.post("/v1/sessions", json=login).status_code == 201
                assert not restored.get("/v1/settings").json()["invitations"]
                assert restored.get("/v1/requests").json()[0]["id"] == "TEST-1"
                assert restored.get("/v1/files/" + upload["id"]).json()["digest"] == upload["digest"]
            assert owner.get("/v1/settings").json()["invitations"][0]["login"] == "expert"
            command = ("recover-owner", "--ticket", "help-123", "--login")
            install(source, *command, "director", fail=True)
            install(source, *command, "expert", "--identity-checked", fail=True)
            assert owner.get("/v1/me").status_code == 200
            text = install(source, *command, "director", "--identity-checked")
            assert owner.get("/v1/me").status_code == 401
            recovery = re.search(org + r"[.][A-Za-z0-9_-]{43}", text)[0]
            reset = dict(code=recovery)
            data = owner.post("/v1/enrollments/prepare", json=reset).raise_for_status().json()
            assert data["recovery"] and not data["company"]
            reset.update(password=uuid4().hex, proof=data["proof"], otp=active_code(data["seed"]))
            assert owner.post("/v1/enrollments/complete", json=reset).status_code == 201
            assert owner.post("/v1/enrollments/complete", json=reset).status_code == 403
            assert owner.get("/v1/settings").json()["invitations"] == []
            assert owner.get("/v1/requests").json()[0]["id"] == "TEST-1"
            target = tmp_path / "transfer"
            request = ("export", target, "--ticket", "sample-closure")
            install(source, *request, fail=True)
            assert not target.exists()
            install(source, "suspend", "--ticket", "sample-closure")
            assert fixture(source, org).state["phase"] == "suspended"
            install(source, "start", fail=True)
            stopped = json.loads(install(source, "monitor", fail=True))
            assert stopped["company"] == "suspended" and not stopped["ready"]
            result = json.loads(install(source, *request))
            assert (
                result["files"] == 1 and result["org"] == org and result["ticket"] == "sample-closure"
            )
            assert json.loads((target / "receipt.json").read_text()) == result
            install(source, *request, fail=True)
            handed = target / "data"
            users = (handed / "members.jsonl").read_text()
            assert not any(
                key in users
                for key in (
                    "password_hash",
                    "second_factor",
                    "last_counter",
                    password,
                    code,
                    reset["password"],
                    data["seed"],
                )
            )
            assert (handed / "originals" / upload["digest"]).read_bytes() == (
                ROOT / "examples/demand.csv"
            ).read_bytes()
            checked = json.loads(
                install(
                    tmp_path / "absent", "verify-export", handed, "--sha256", result["manifest_sha256"]
                )
            )
            assert checked["rows"] == result["rows"] and checked["org"] == org
            install(source, "verify-export", handed, "--sha256", "1" * 64, fail=True)
            install(source, "reopen", "--ticket", "sample-open")
            assert owner.get("/v1/me").status_code == 401
            assert json.loads(install(source, "monitor"))["company"] == "active"
    finally:
        for folder in (copy, source):
            if (folder / "instance.json").is_file():
                fixture(folder, org).compose("down", "--volumes")


def test_restore_before_activation(tmp_path):
    org = "pending" + uuid4().hex[:12]
    source, copy = tmp_path / "source", tmp_path / "copy"
    archive = tmp_path / "archive"
    records = tmp_path / "records.json"
    records.write_text("[]")
    try:
        setup = install(source, "setup", "--local-images", answers=f"{org}\n\n\n\n{available()}\nда\n")
        assert "Кабинет проверен" in setup and "Ввести приглашение" in setup
        assert not re.search(org + r"[.][A-Za-z0-9_-]{43}", setup)
        old = re.search(org + r"[.][A-Za-z0-9_-]{43}", install(source, "invite"))[0]
        install(source, "backup", archive)
        install(source, "stop")
        install(
            copy,
            "restore",
            archive,
            "--keyring",
            source / "keyring.json",
            "--local-images",
            "--port",
            available(),
        )
        assert fixture(copy, org).state["phase"] == "quarantine"
        install(copy, "resume", "--records", records, "--ticket", "pending-001")
        assert json.loads(install(copy, "monitor"))["company"] == "pending"
        with client(copy) as owner:
            assert owner.post("/v1/enrollments/prepare", json=dict(code=old)).status_code == 403
            new = re.search(org + r"[.][A-Za-z0-9_-]{43}", install(copy, "invite"))[0]
            assert new != old
            assert owner.post("/v1/enrollments/prepare", json=dict(code=new)).is_success
    finally:
        for folder in (copy, source):
            if (folder / "instance.json").is_file():
                fixture(folder, org).compose("down", "--volumes")
