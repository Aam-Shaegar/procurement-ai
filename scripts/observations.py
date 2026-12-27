import calendar
import json
import os
import stat
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from math import ceil
from pathlib import Path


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


def write(record: dict, ledger: Path):
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
    descriptor = os.open(ledger, flags, 0o600)
    with os.fdopen(descriptor, "a") as out:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Нужен закрытый журнал владельца")
        print(json.dumps(record, default=str), file=out)


def month(lines, period: str, now: datetime) -> dict:
    first = datetime.strptime(period, "%Y-%m").replace(tzinfo=timezone.utc)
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
