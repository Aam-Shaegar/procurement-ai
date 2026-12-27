import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import Mock, call

import psycopg
import pytest

from scripts.install_transfer import deliver, reopen, suspend
from scripts.lifecycle import readiness
from scripts.portability import FIELDS, inspect_export
from scripts.provision import grant_transfer, login_role
from scripts.tenant import dataset
from tests.test_install import instance


def transfer(tmp_path):
    folder = tmp_path / "package"
    folder.mkdir()
    original = folder / "originals"
    original.mkdir()
    content = "Строка,Сумма\nУчебный пример,1\n".encode()
    name = hashlib.sha256(content).hexdigest()
    (original / name).write_bytes(content)
    item = {"org": "one", "digest": name, "length": len(content)}
    entries = {"files": item, "organizations": {"org": "one"}}
    tables = {}
    for table in FIELDS:
        data = (json.dumps(entries[table]) + "\n").encode() if table in entries else b""
        (folder / (table + ".jsonl")).write_bytes(data)
        tables[table] = [int(bool(data)), hashlib.sha256(data).hexdigest()]
    record = {"org": "one", "tables": tables, "version": 1, "files": [item]}
    (folder / "manifest.json").write_text(json.dumps(record))
    return folder, record


@pytest.mark.parametrize(
    "change",
    [
        "foreign",
        "length",
        "credentials",
        "tamper",
        "manifest",
        "link",
        "hidden",
        "extra",
        "missing",
        "original",
    ],
)
def test_verify_export_rejects_damage_confusion_and_credential_material(tmp_path, change):
    folder, record = transfer(tmp_path)
    receipt = inspect_export(folder)
    assert receipt["tables"] == len(FIELDS) and receipt["files"] == 1 and receipt["rows"] == 2
    assert inspect_export(folder, receipt["manifest_sha256"]) == receipt
    name = record["files"][0]["digest"]
    checksum = None
    if change == "foreign":
        (folder / "offers.jsonl").write_text('{"org":"other"}\n')
    elif change == "length":
        record["files"][0]["length"] += 1
    elif change == "credentials":
        (folder / "members.jsonl").write_text('{"org":"one","second_factor":"private"}\n')
    elif change == "tamper":
        (folder / "files.jsonl").write_text("")
    elif change == "manifest":
        checksum = "0" * 64
    elif change == "link":
        copy = tmp_path / "outside"
        (folder / "originals" / name).rename(copy)
        (folder / "originals" / name).symlink_to(copy)
    elif change == "hidden":
        (folder / "sessions.jsonl").touch()
    elif change == "extra":
        (folder / "originals" / "extra").touch()
    elif change == "missing":
        (folder / "members.jsonl").rename(tmp_path / "missing")
    elif change == "original":
        (folder / "originals" / name).write_bytes(b"changed")
    (folder / "manifest.json").write_text(json.dumps(record))
    with pytest.raises(ValueError):
        inspect_export(folder, checksum)


def test_standalone_verifier_runs_in_an_empty_directory_without_dependencies(tmp_path):
    folder, _ = transfer(tmp_path)
    receipt = inspect_export(folder)
    tool = tmp_path / "verify.py"
    tool.write_bytes(Path("scripts/portability.py").read_bytes())
    command = [sys.executable, "-IS", tool, folder, "--sha256", receipt["manifest_sha256"]]
    answer = subprocess.run(command, cwd=tmp_path, check=True, capture_output=True)
    assert json.loads(answer.stdout) == receipt
    (folder / "jobs.jsonl").write_text("wrong")
    failed = subprocess.run(command, cwd=tmp_path, capture_output=True)
    assert failed.returncode != 0 and not failed.stdout


def test_roles_restricted_to_export_or_switch(tenant):
    org = tenant[0].org
    with psycopg.connect(os.environ["TEST_ADMIN_DSN"]) as conn, conn.transaction(force_rollback=True):
        assert conn.info.dbname.endswith("_test")
        for role in ("procurement_lifecycle", "procurement_export"):
            assert not conn.execute("SELECT FROM pg_roles WHERE rolname=%s", (role,)).fetchall()
            login_role(conn, role, token_urlsafe(32), False)
        grant_transfer(conn)
        conn.execute("SELECT set_config('app.org',%s,true)", (org,))
        conn.execute("SET LOCAL ROLE procurement_export")
        hashes = dataset(conn, org, None)
        assert hashes["members"][0] == 2 and hashes["organizations"][0] == 1
        for statement in (
            "SELECT password_hash FROM members",
            "SELECT last_counter FROM members",
            "SELECT second_factor FROM members",
            "SELECT * FROM connectors",
            "SELECT * FROM sessions",
            "SELECT * FROM enrollments",
            "UPDATE organizations SET enabled=false WHERE false",
            "DELETE FROM requests WHERE false",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                conn.execute(statement)
        conn.execute("RESET ROLE")
        conn.execute("SET LOCAL ROLE procurement_lifecycle")
        assert readiness(conn) == "available"
        for statement in (
            "SELECT * FROM files",
            "SELECT * FROM offers",
            "SELECT * FROM members",
            "UPDATE members SET enabled=true WHERE false",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                conn.execute(statement)


@pytest.mark.parametrize("blocked", ["busy", "unconfirmed"])
def test_pending_work_does_not_suspend_or_export(tmp_path, blocked):
    app = instance(tmp_path)
    app.state["org"] = "one"
    (tmp_path / "lifecycle").touch()
    app.assert_volumes = Mock()
    app.start_services = Mock()
    app.task = Mock(return_value=json.dumps({"ticket": "case-1", "state": blocked}))
    app.stop_app = Mock()
    with pytest.raises(ValueError):
        suspend(app, "case-1")
    app.stop_app.assert_not_called()
    assert app.state["phase"] == "ready"
    with pytest.raises(ValueError):
        deliver(app, "case-1", tmp_path / "anything")
    assert not (tmp_path / "anything").exists()


def test_retry_interrupted_suspend_uses_original_ticket(tmp_path):
    app = instance(tmp_path)
    app.state["org"] = "one"
    (tmp_path / "lifecycle").touch()
    app.start_services = Mock()
    app.assert_volumes = Mock()
    app.stop_app = Mock()
    app.task = Mock(
        side_effect=[
            json.dumps({"state": "available", "ticket": "case-1"}),
            OSError("failure"),
            json.dumps({"state": "suspended", "ticket": "case-1"}),
        ]
    )
    with pytest.raises(OSError):
        suspend(app, "case-1")
    assert app.state["phase"] == "suspending"
    with pytest.raises(ValueError, match="прежний"):
        suspend(app, "case-2")
    with pytest.raises(ValueError):
        reopen(app, "case-2", None)
    suspend(app, "case-1")
    assert app.state["phase"] == "suspended" and app.state["operation"] is None
    assert app.stop_app.call_args_list == [call(), call()]
