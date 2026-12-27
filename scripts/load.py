import argparse
import json
import os
import platform
import secrets
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import median
from uuid import uuid4

import httpx
import psycopg
from cryptography.fernet import Fernet
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from procurement.adapters.ranking import RemoteRanker
from procurement.app import assemble, build, dependencies
from procurement.domain.types import Actor, Organization, Role, Warehouse
from procurement.repository.migrate import migrate
from procurement.transport.api import COOKIE
from scripts.code import active_code
from tests.serve import serve

SUPPLIERS = [f"V{i:02}" for i in range(1, 16)]


def files(seed):
    def item(i):
        return f"Болт М{4 + i % 25}×{10 + i // 25} 8.8"

    demand = "Код;Наименование;Количество;Единица\n" + "".join(
        f"{seed}-{i};{item(i)};1200;шт\n" for i in range(5000)
    )
    vendors = {}
    for j, supplier in enumerate(SUPPLIERS):
        rows = "Артикул;Название;Фасовка;Цена;Остаток\n" + "".join(
            f"{supplier}-{seed}-{i};{item(i)};100;{750 + j + i % 3};50\n" for i in range(10000)
        )
        vendors[supplier] = rows.encode()
    return demand.encode(), vendors


def fingerprint(digests):
    return sha256("".join(sorted(digests)).encode()).hexdigest()


@lru_cache(maxsize=20)
def source_manifest(seed):
    demand, vendors = files(seed)
    bodies = [demand, *vendors.values()]
    return sum(map(len, bodies)), fingerprint(sha256(body).hexdigest() for body in bodies)


@contextmanager
def empty_db():
    admin = os.environ["TEST_ADMIN_DSN"]
    app = os.environ["TEST_DSN"]
    if os.environ.get("APP_ENV") not in {"test", "lab"} or not os.environ["S3_BUCKET"].endswith(
        "-load"
    ):
        raise ValueError("Нужны учебная среда и отдельный бакет с окончанием -load")
    with psycopg.connect(admin, autocommit=True) as conn, psycopg.connect(app) as check:
        if not conn.info.dbname.endswith("_test") or check.info.dbname != conn.info.dbname:
            raise ValueError("Для создания испытательной БД используйте отдельную базу *_test")
        name = "pr10_" + uuid4().hex
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        try:
            migrate(make_conninfo(admin, dbname=name))
            os.environ["DATABASE_URL"] = make_conninfo(app, dbname=name)
            yield name
        finally:
            conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


@contextmanager
def workers(org, count):
    processes = []
    try:
        for _ in range(count):
            env = {**os.environ, "WORKER_ORGS": org, "OPENBLAS_NUM_THREADS": "1"}
            for key in ("TEST_DSN", "TEST_ADMIN_DSN", "MIGRATION_URL", "CONTRACT_DSN", "MFA_KEY"):
                env.pop(key, None)
            processes.append(subprocess.Popen([sys.executable, "-m", "procurement.worker"], env=env))
        yield processes
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait(timeout=45)


def browser(port: int, session: str, first: str):
    keep = {"PATH", "HOME", "TMPDIR", "LANG", "CHROMIUM_PATH", "PLAYWRIGHT_BROWSERS_PATH"}
    result = subprocess.check_output(
        ["node", "web/load.mjs"],
        input=json.dumps({"port": port, "name": COOKIE, "session": session, "first": first}),
        text=True,
        env={k: v for k, v in os.environ.items() if k in keep},
        timeout=120,
    )
    return json.loads(result)


def once(count):
    with empty_db() as org:
        database, objects = dependencies()
        secret = Fernet.generate_key().decode()
        os.environ["MFA_KEY"] = secret
        services = assemble(database, objects, RemoteRanker("", ""), secret)
        app = build(database, objects, services, secure=False)
        owner = Actor(org, "load", frozenset({Role.OWNER, Role.BUYER}), mfa=True)
        password = secrets.token_urlsafe(24)
        keys = set()
        try:
            database.open()
            with (
                serve(app) as port,
                httpx.Client(
                    base_url=f"http://127.0.0.1:{port}",
                    headers={"X-Procurement": "1"},
                    timeout=90,
                    trust_env=False,
                ) as client,
            ):
                seed = services.access.provision(
                    Organization(org, "PR10"), Warehouse("A", "Центр", "Тест"), owner, password
                )
                client.post(
                    "/v1/sessions",
                    json={
                        "org": org,
                        "login": owner.user,
                        "password": password,
                        "otp": active_code(seed),
                    },
                ).raise_for_status()
                due = (services.today() + timedelta(days=14)).isoformat()

                def upload(name, data):
                    result = (
                        client.post("/v1/files", files={"file": (name + ".csv", data, "text/csv")})
                        .raise_for_status()
                        .json()
                    )
                    keys.add(result["digest"])
                    page = result["preview"][0]
                    return {
                        "file_id": result["id"],
                        "digest": result["digest"],
                        "layout": {k: page[k] for k in ("sheet", "header", "mapping")},
                    }

                demand, vendors = files(org[-8:])
                started = datetime.now(UTC)
                begin = time.perf_counter()
                source = upload("demand", demand)
                source.pop("digest")
                client.post(
                    "/v1/requests",
                    json={
                        "id": "17",
                        "title": "PR-10",
                        "warehouse": "A",
                        "due": due,
                        "suppliers": SUPPLIERS,
                        **source,
                    },
                ).raise_for_status()
                jobs = set()
                for supplier, rows in vendors.items():
                    command = {
                        "request_id": "17",
                        "revision": 1,
                        **upload(supplier, rows),
                        "terms": {
                            "supplier": supplier,
                            "valid": due,
                            "arrival": due,
                            "included": True,
                            "vat": 0,
                            "freight": {"amount": "1800.00"},
                        },
                    }
                    job = client.post("/v1/imports", json=command).raise_for_status().json()
                    jobs.add(job["job"])
                assert len(keys) == 16 and len(jobs) == 15
                queued = time.perf_counter()
                with workers(org, count) as children:
                    while True:
                        with database.transaction(org) as store:
                            status = store.recent_jobs()
                        if any(j["state"] in {"cancelled", "failed"} for j in status):
                            raise RuntimeError("Остановлен один из импортов")
                        if all(j["state"] == "done" for j in status):
                            break
                        if time.perf_counter() - begin > 900 or any(
                            p.poll() is not None for p in children
                        ):
                            raise TimeoutError("Не все импорты завершены")
                        time.sleep(0.25)
                    complete = time.perf_counter()
                    work = client.get("/v1/requests/17").raise_for_status().json()
                    page = (
                        client.get("/v1/requests/17/matrix?revision=16&limit=50")
                        .raise_for_status()
                        .json()
                    )
                    api_ready = time.perf_counter()
                    displayed = browser(port, client.cookies[COOKIE], org[-8:] + "-0")
                    ready = time.perf_counter()
                    tail = (
                        client.get("/v1/requests/17/matrix?revision=16&limit=50&offset=4950")
                        .raise_for_status()
                        .json()
                    )
                    assert len(tail["rows"]) == 50 and tail["rows"][-1]["ordinal"] == 5000
                    assert (
                        tail["rows"][-1]["code"] == org[-8:] + "-4999"
                        and len(tail["rows"][-1]["pairs"]) == 15
                    )
                    assert work["summary"]["total"] == page["count"] == 5000 and len(page["rows"]) == 50
                    assert all(len(row["pairs"]) == 15 for row in page["rows"])
                    assert set(work["request"]["batches"]) == set(SUPPLIERS)
                    assert {j["id"] for j in work["jobs"]} == jobs
                    assert all(
                        j["processed"] == 10000 and j["errors"] == 0 and j["state"] == "done"
                        for j in work["jobs"]
                    )
                    with database.transaction(org) as store:
                        matrix = store.one(
                            "SELECT count(*) n,count(distinct code) lines FROM candidates"
                        )
                        assert matrix == {"n": 75000, "lines": 5000}
                        assert not store.db.execute(
                            "SELECT code FROM candidates GROUP BY code HAVING count(*)<>15 OR count(distinct batch)<>15 LIMIT 1"
                        ).fetchone()
                        billed = store.billing()["used"]
                        assert billed == 150000
                        size = store.one("SELECT pg_database_size(current_database()) bytes")["bytes"]
                    return {
                        "run": org,
                        "start": started.isoformat(),
                        "seconds": ceil((ready - begin) * 1000) / 1000,
                        "uploads": round(queued - begin, 3),
                        "imports": round(complete - queued, 3),
                        "matrix": round(api_ready - complete, 3),
                        "browser": displayed,
                        "browser_total": round(ready - api_ready, 3),
                        "first_code": page["rows"][0]["code"],
                        "last_code": tail["rows"][-1]["code"],
                        "bytes": len(demand) + sum(map(len, vendors.values())),
                        "source_sha256": fingerprint(keys),
                        "rows": page["count"],
                        "reports": len(work["jobs"]),
                        "processed": sum(job["processed"] for job in status),
                        "errors": sum(job["errors"] for job in status),
                        "billed": billed,
                        "candidates": matrix["n"],
                        "db_bytes": size,
                        "workers": count,
                        "pass": ready - begin <= 600,
                    }
        finally:
            database.close()
            for digest in keys:
                objects.delete(org, digest)


class Browser(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    version: str = Field(min_length=1)
    shown: int
    ms: PositiveInt


class Measurement(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    run: str = Field(pattern=r"^pr10_[a-f0-9]{32}$")
    index: PositiveInt
    commit: str = Field(pattern=r"^[a-f0-9]{40}$")
    modified: bool
    workers: int = Field(ge=1, le=8)
    platform: str = Field(min_length=1)
    python: str = Field(min_length=1)
    start: str
    seconds: float = Field(gt=0)
    uploads: float = Field(gt=0)
    imports: float = Field(gt=0)
    matrix: float = Field(gt=0)
    browser_total: float = Field(gt=0)
    browser: Browser
    passed: bool = Field(alias="pass")
    first_code: str
    last_code: str
    source_sha256: str
    bytes: PositiveInt
    db_bytes: PositiveInt
    rows: int
    reports: int
    processed: int
    errors: int
    billed: int
    candidates: int

    def environment(self):
        return self.commit, self.workers, self.python, self.platform, self.browser.version

    def verify(self) -> datetime:
        seed = self.run[-8:]
        if (
            self.first_code != seed + "-0"
            or self.last_code != seed + "-4999"
            or (self.bytes, self.source_sha256) != source_manifest(seed)
        ):
            raise ValueError("Файлы и коды матрицы не соответствуют прогону")
        if (
            self.rows,
            self.reports,
            self.processed,
            self.errors,
            self.billed,
            self.candidates,
            self.browser.shown,
        ) != (5000, 15, 150000, 0, 150000, 75000, 50):
            raise ValueError("Матрица неполна или расходится с учётом")
        start = datetime.fromisoformat(self.start)
        elapsed = self.uploads + self.imports + self.matrix + self.browser_total
        if (
            start.utcoffset() != timedelta(0)
            or abs(elapsed - self.seconds) > 0.003 + 1e-9
            or self.browser.ms > self.browser_total * 1000 + 2
            or self.passed != (self.seconds <= 600)
        ):
            raise ValueError("Неверное время или отметка результата")
        return start


def summary(records: list[dict]) -> dict:
    if len(records) != 20:
        raise ValueError("Нужны 20 независимых прогонов по порядку")
    rows = [Measurement.model_validate(row) for row in records]
    first = rows[0]
    seen = set()
    previous_start = None
    previous_seconds = 0.0
    for index, row in enumerate(rows, start=1):
        if row.modified or row.environment() != first.environment():
            raise ValueError("Нужны одинаковая версия, чистое дерево и один стенд")
        start = row.verify()
        if row.index != index or row.source_sha256 in seen:
            raise ValueError("Пропуск или повтор испытания")
        if previous_start and (start - previous_start).total_seconds() + 0.001 < previous_seconds:
            raise ValueError("Прогоны пересекаются во времени")
        previous_start, previous_seconds = start, row.seconds
        seen.add(row.source_sha256)
    times = sorted(r.seconds for r in rows)
    passed = sum(1 for r in rows if r.passed)
    return {
        "commit": first.commit,
        "count": len(times),
        "passed": passed,
        "target_met": passed >= 19,
        "min_s": times[0],
        "median_s": round(median(times), 4),
        "p95_s": times[18],
        "max_s": times[-1],
    }


def main():
    if not __debug__:
        raise RuntimeError("Испытания требуют включённых проверок Python")
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, choices=range(1, 21), default=20)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=3)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--single", action="store_true")
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if args.summary:
        with args.summary.open() as source:
            report = summary([json.loads(line) for line in source])
        print(json.dumps(report))
        if not report["target_met"]:
            raise SystemExit(2)
        return
    if args.single:
        print(json.dumps(once(args.workers)))
        return
    if not args.report:
        parser.error("Нужен новый путь --report вне Git")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    modified = bool(subprocess.check_output(["git", "status", "--porcelain"]))
    passed = 0
    with args.report.open("x") as report:
        os.fchmod(report.fileno(), 0o600)
        for index in range(args.runs):
            if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != commit:
                raise RuntimeError("Версия изменилась во время серии")
            modified = modified or bool(subprocess.check_output(["git", "status", "--porcelain"]))
            result = subprocess.check_output(
                [sys.executable, "-m", "scripts.load", "--single", "--workers", str(args.workers)],
                text=True,
                timeout=1100,
            )
            if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != commit:
                raise RuntimeError("Версия изменилась во время импорта")
            modified = modified or bool(subprocess.check_output(["git", "status", "--porcelain"]))
            row = {
                **json.loads(result),
                "index": index + 1,
                "commit": commit,
                "modified": modified,
                "platform": platform.platform(),
                "python": platform.python_version(),
            }
            print(json.dumps(row), file=report, flush=True)
            passed += int(row["pass"])
            print(index + 1, row["seconds"], row["matrix"], passed, flush=True)
    if args.runs == 20 and passed < 19:
        raise SystemExit("Менее 19 испытаний уложились в 600 секунд")


if __name__ == "__main__":
    main()
