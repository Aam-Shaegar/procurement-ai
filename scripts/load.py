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
from math import ceil, isfinite
from pathlib import Path
from statistics import median
from uuid import uuid4

import httpx
import psycopg
from cryptography.fernet import Fernet
from psycopg import sql
from psycopg.conninfo import make_conninfo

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
                        assert store.billing()["used"] == 150000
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
                        "rows": page["count"],
                        "reports": len(work["jobs"]),
                        "processed": sum(job["processed"] for job in status),
                        "candidates": matrix["n"],
                        "db_bytes": size,
                        "workers": count,
                        "pass": ready - begin <= 600,
                    }
        finally:
            database.close()
            for digest in keys:
                objects.delete(org, digest)


def summary(records: list[dict]) -> dict:
    if (
        len(records) != 20
        or len({r["run"] for r in records}) != 20
        or [row["index"] for row in records] != list(range(1, 21))
    ):
        raise ValueError("Нужны 20 независимых прогонов по порядку")
    first = records[0]
    for row in records:
        if (
            row["modified"] is not False
            or any(row[k] != first[k] for k in ("commit", "workers", "python", "platform"))
            or row["browser"]["version"] != first["browser"]["version"]
        ):
            raise ValueError("Нужны одинаковая версия, чистое дерево и один стенд")
        if (
            row["rows"],
            row["reports"],
            row["processed"],
            row["candidates"],
            row["browser"]["shown"],
        ) != (5000, 15, 150000, 75000, 50):
            raise ValueError("Матрица неполна")
        seconds = row["seconds"]
        if not isfinite(seconds) or seconds <= 0 or row["pass"] is not (seconds <= 600):
            raise ValueError("Неверное время или отметка результата")
    times = sorted(r["seconds"] for r in records)
    passed = sum(1 for r in records if r["pass"])
    return {
        "commit": first["commit"],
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
