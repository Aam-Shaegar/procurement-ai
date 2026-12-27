import argparse
import calendar
import hashlib
import json
import os
import ssl
import stat
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from math import ceil
from pathlib import Path
from time import monotonic

import httpx
import psycopg
from psycopg.rows import dict_row

from procurement.repository.operations import OperationsRepository
from procurement.runtime import database_url, endpoint


def health(dsn: str, org: str):
    with psycopg.connect(database_url(dsn), row_factory=dict_row, connect_timeout=3) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout='5s'")
        conn.execute("SELECT set_config('app.org',%s,true)", (org,))
        store = OperationsRepository(conn, org)
        if store.one(
            "SELECT rolsuper OR rolbypassrls AS unsafe FROM pg_roles WHERE rolname=current_user"
        )["unsafe"]:
            raise ValueError("Для наблюдения нужна роль с защитой строк")
        if not conn.execute("SELECT 1 FROM organizations WHERE enabled").fetchone():
            raise ValueError("Организация недоступна")
        return store.health()


def alarms(metrics: dict) -> list[str]:
    conditions = {
        "lease": metrics["abandoned"] > 0,
        "queue": metrics["age"] >= 300,
        "job": metrics["failed"] > 0,
        "calculation": metrics["solver_p95"] >= 120,
        "outbox": metrics["backlog"] >= 200,
        "connector": metrics["reconciliation"] > 0,
        "model": metrics["model_failures"] > 0,
        "quality": metrics["processed"] > 0 and metrics["errors"] * 100 >= 2 * metrics["processed"],
    }
    return [name for name, active in conditions.items() if active]


def storage_cost(size: int, rate: Decimal | None):
    if rate is None:
        return None
    if not rate.is_finite() or not 0 <= rate <= 1_000_000 or size < 0:
        raise ValueError("Проверьте размер или ставку хранения")
    return (rate * size / (1024**3)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def recovery_lag(now: datetime, durable: datetime):
    if durable.utcoffset() is None or durable > now:
        raise ValueError("Нужна подтверждённая точка с часовым поясом до момента пробы")
    seconds = (now - durable).total_seconds()
    level = (
        "stop" if seconds >= 900 else "page" if seconds >= 600 else "warn" if seconds >= 300 else "ok"
    )
    return seconds, level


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


def write(record: dict, ledger: Path):
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
    descriptor = os.open(ledger, flags, 0o600)
    with os.fdopen(descriptor, "a") as out:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Нужен закрытый журнал владельца")
        print(json.dumps(record, default=str), file=out)


def month(lines, period: str, now: datetime) -> dict:
    first = datetime.strptime(period, "%Y-%m").replace(tzinfo=UTC)
    required = calendar.monthrange(first.year, first.month)[1] * 24 * 60
    end = first + timedelta(minutes=required)
    slots: dict[int, tuple[bool, float]] = {}
    scopes = set()
    for line in lines:
        record = json.loads(line)
        at = datetime.fromisoformat(record["at"])
        if at.utcoffset() is None or at > now:
            raise ValueError("Проверьте время в журнале")
        if first <= at < end:
            scopes.add(record["scope"])
            index = int((at - first).total_seconds() // 60)
            ready, latency = record["ready"], record["ms"]
            if (
                type(ready) is not bool
                or type(latency) not in (int, float)
                or not 0 <= latency < float("inf")
            ):
                raise ValueError("Некорректная запись наблюдения")
            prior, delay = slots.get(index, (True, 0.0))
            slots[index] = prior and ready, max(delay, latency)
    if len(scopes) > 1:
        raise ValueError("Нельзя смешивать точки наблюдения")
    good = sum(ready for ready, _ in slots.values())
    observed = len(slots)
    delays = sorted(value for _, value in slots.values())
    complete = end <= now and observed == required
    return {
        "period": period,
        "minutes": required,
        "missing": required - observed,
        "observed": observed,
        "unavailable": observed - good,
        "observed_percent": round(100 * good / observed, 6) if observed else None,
        "p95_ms": delays[ceil(0.95 * observed) - 1] if observed else None,
        "complete": complete,
        "target_met": good * 1000 >= 999 * required if complete else None,
    }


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
    args = parser.parse_args()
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
