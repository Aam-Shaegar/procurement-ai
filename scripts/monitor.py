import argparse
import hashlib
import json
import os
import ssl
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from time import monotonic

import httpx
import psycopg
from psycopg.rows import dict_row

from procurement.repository.operations import OperationsRepository
from procurement.runtime import database_url, endpoint
from scripts.observations import alarms, month, recovery_lag, storage_cost, write


def inspect_company(dsn: str, org: str) -> dict:
    with psycopg.connect(database_url(dsn), row_factory=dict_row, connect_timeout=3) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout='5s'")
        conn.execute("SELECT set_config('app.org',%s,true)", (org,))
        store = OperationsRepository(conn, org)
        if store.one(
            "SELECT rolsuper OR rolbypassrls AS unsafe FROM pg_roles WHERE rolname=current_user"
        )["unsafe"]:
            raise ValueError("Для наблюдения нужна роль с защитой строк")
        company = conn.execute("SELECT enabled FROM organizations").fetchone()
        if not company:
            return {"company": "pending"}
        if not company["enabled"]:
            return {"company": "suspended"}
        return {"company": "active", "metrics": store.health()}


def health(dsn: str, org: str):
    status = inspect_company(dsn, org)
    if "metrics" not in status:
        raise ValueError("Организация недоступна")
    return status["metrics"]


def local_metrics(org: str) -> dict:
    from cryptography import x509

    record = inspect_company(os.environ["MONITOR_DSN"], org)
    cert = x509.load_pem_x509_certificate(Path("/run/secrets/files-cert").read_bytes())
    record["files_certificate_days"] = (cert.not_valid_after_utc - datetime.now(UTC)).days
    return record


def sample(
    url: str, org: str = "", rate: Decimal | None = None, durable: datetime | None = None
) -> dict:
    target = endpoint(url).rstrip("/") + "/ready"
    now = datetime.now(UTC)
    scope = hashlib.sha256((target + "\0" + org).encode()).hexdigest()[:20]
    start = monotonic()
    status = None
    ok = False
    try:
        answer = httpx.get(
            target,
            trust_env=False,
            verify=ssl.create_default_context(),
            timeout=httpx.Timeout(5, connect=2),
        )
        status = answer.status_code
        if status == 200:
            payload = answer.json()
            ok = isinstance(payload, dict) and payload.get("status") == "ok"
    except httpx.HTTPError, ValueError:
        ok = False
    elapsed = round((monotonic() - start) * 1000, 1)
    alerts = [] if ok else ["unavailable"]
    if elapsed >= 2000:
        alerts.append("latency")
    data = {
        "at": now.isoformat(),
        "scope": scope,
        "ready": ok,
        "http": status,
        "ms": elapsed,
        "alerts": alerts,
    }
    if durable:
        lag, level = recovery_lag(now, durable)
        data["backup_seconds"] = lag
        if level != "ok":
            alerts.append("recovery_" + level)
    if org:
        try:
            metrics = health(os.environ["MONITOR_DSN"], org)
        except KeyError, psycopg.Error, ValueError:
            alerts.append("metrics_unavailable")
        else:
            data["metrics"] = metrics
            data["storage_rub_month"] = storage_cost(metrics["object_bytes"], rate)
            alerts.extend(alarms(metrics))
    return data


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    probe = commands.add_parser("sample")
    probe.add_argument("--url", required=True)
    probe.add_argument("--org", default="")
    probe.add_argument("--rub-per-gib", type=Decimal)
    probe.add_argument("--durable-through", type=datetime.fromisoformat)
    probe.add_argument("--ledger", type=Path)
    report = commands.add_parser("month")
    report.add_argument("period")
    report.add_argument("ledger", type=Path)
    commands.add_parser("metrics").add_argument("--org", required=True)
    args = parser.parse_args()
    if args.action == "metrics":
        print(json.dumps(local_metrics(args.org), default=str))
        return
    if args.action == "sample":
        data = sample(args.url, args.org, args.rub_per_gib, args.durable_through)
        if args.ledger:
            write(data, args.ledger)
    else:
        with args.ledger.open() as lines:
            data = month(lines, args.period, datetime.now(UTC))
    print(json.dumps(data, default=str))
    if data.get("alerts") or data.get("target_met", True) is not True:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
