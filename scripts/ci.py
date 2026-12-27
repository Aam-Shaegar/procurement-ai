import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
import yaml
from defusedxml.ElementTree import parse
from psycopg import sql
from psycopg.conninfo import make_conninfo

from scripts.bootstrap import storage
from scripts.contracts import coverage
from scripts.lab import generate


def compose_file(work: Path) -> Path:
    source = yaml.safe_load(Path("deploy/compose.yaml").read_text())
    services = {}
    secrets = {}
    for key, port in (("db", 5432), ("objects", 8333)):
        service = source["services"][key]
        service.pop("networks")
        service["ports"] = [f"127.0.0.1::{port}"]
        services[key] = service
        secrets[key] = {"file": str(work / "access" / key)}
    services["db"]["environment"]["POSTGRES_DB"] = "procurement_test"
    spec = {"services": services, "volumes": {"database": {}, "objects": {}}, "secrets": secrets}
    path = work / "stack.json"
    path.write_text(json.dumps(spec))
    return path


def port(compose: list[str], service: str, internal: str) -> str:
    location = subprocess.check_output([*compose, "port", service, internal], text=True).strip()
    host, value = location.rsplit(":", 1)
    if host != "127.0.0.1" or not 1 <= int(value) <= 65535:
        raise RuntimeError("Ожидался порт на loopback")
    return value


def environment(work: Path, compose: list[str]) -> dict[str, str]:
    settings = json.loads((work / "access" / "bootstrap").read_text())
    settings["S3_ENDPOINT"] = "http://127.0.0.1:" + port(compose, "objects", "8333")
    with patch.dict(os.environ, settings):
        storage()
    params = dict(host="127.0.0.1", dbname="procurement_test", port=port(compose, "db", "5432"))
    admin = make_conninfo(**params, user="postgres", password=(work / "access" / "db").read_text())
    password = settings["APP_PASSWORD"]
    with psycopg.connect(admin, connect_timeout=5) as conn:
        conn.execute(
            sql.SQL("CREATE ROLE procurement_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(
                sql.Literal(password)
            )
        )
    app = make_conninfo(**params, user="procurement_app", password=password)
    keep = {
        "PATH",
        "HOME",
        "LANG",
        "LC_ALL",
        "TMPDIR",
        "CI",
        "CHROMIUM_PATH",
        "PLAYWRIGHT_BROWSERS_PATH",
        "E2E_PORT",
    }
    return {
        **{k: v for k, v in os.environ.items() if k in keep},
        **{k: v for k, v in settings.items() if k.startswith(("AWS_", "S3_"))},
        "APP_ENV": "test",
        "TEST_DSN": app,
        "TEST_HTTP_AUDIT": str(work / "observed"),
        "TEST_ADMIN_DSN": admin,
        "PYTEST_ADDOPTS": f'--tb=short --junitxml="{work / "results.xml"}"',
    }


def tests(work: Path, env: dict[str, str]):
    subprocess.run(["make", "check"], check=True, env=env)
    cases = parse(work / "results.xml").findall(".//testcase")
    if not cases or any(case.find("skipped") is not None for case in cases):
        raise RuntimeError("Требуется полный прогон без пропусков")
    subprocess.run([sys.executable, "-m", "scripts.e2e"], check=True, env=env)
    print("Маршрутов с успешным ответом по схеме", coverage(work / "observed"))


def load(env: dict[str, str], report: Path, runs: int):
    command = [sys.executable, "-m", "scripts.load"]
    subprocess.run([*command, "--runs", str(runs), "--report", str(report)], check=True, env=env)
    if runs == 20:
        subprocess.run([*command, "--summary", str(report)], check=True, env=env)


def verify(load_report: Path | None, runs: int):
    subprocess.run(["make", "web"], check=True)
    with tempfile.TemporaryDirectory() as root:
        work = Path(root)
        generate(work / "access", "procurement-load" if load_report else "procurement-test")
        project = "procurement-check-" + uuid4().hex[:12]
        compose = ["docker", "compose", "-p", project, "-f", str(compose_file(work))]
        try:
            subprocess.run([*compose, "up", "-d", "--wait", "--wait-timeout", "90"], check=True)
            env = environment(work, compose)
            if load_report:
                load(env, load_report, runs)
            else:
                tests(work, env)
        finally:
            subprocess.run([*compose, "down", "--volumes"], check=True)
        archive = str(work / "sources.zip")
        subprocess.run(["git", "archive", "--format=zip", "-o", archive, "HEAD"], check=True)
        subprocess.run([sys.executable, "scripts/guard.py", archive], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--load-report", type=Path)
    parser.add_argument("--runs", type=int, choices=range(1, 21), default=20)
    args = parser.parse_args()
    if args.runs != 20 and not args.load_report:
        parser.error("--runs требует --load-report")
    verify(args.load_report, args.runs)
