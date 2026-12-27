import hashlib
import json
import subprocess
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from time import monotonic

from scripts.install_config import location
from scripts.install_engine import NETWORK_ERRORS, Installation
from scripts.observations import alarms, month, recovery_lag, storage_cost, write

PROBE_FAILURES = NETWORK_ERRORS + (ValueError, KeyError)
SERVICE_FAILURES = (OSError, ValueError, KeyError, subprocess.SubprocessError)


def sample(app: Installation, rate: Decimal | None = None, durable: datetime | None = None) -> dict:
    state = app.state
    now = datetime.now(timezone.utc)
    target = f"local/{state['project']}/{state['host']}:{state['port']}"
    scope = hashlib.sha256(target.encode()).hexdigest()[:20]
    storage_cost(0, rate)
    alerts: list[str] = []
    data: dict = {"at": now.isoformat(), "scope": scope, "phase": state["phase"], "alerts": alerts}
    if durable is not None:
        age, level = recovery_lag(now, durable)
        data["backup_seconds"] = age
        if level != "ok":
            alerts.append("recovery_" + level)
    else:
        level = "unknown"
    data["recovery"] = level
    start = monotonic()
    try:
        status, ready, days = app.probe_site()
        data["site_certificate_days"] = days
        if days < 30:
            alerts.append("site_certificate")
    except PROBE_FAILURES:
        status, ready = None, False
    data.update(http=status, ready=ready, ms=round((monotonic() - start) * 1000, 1))
    if not ready:
        alerts.append("unavailable")
    if data["ms"] >= 2000:
        alerts.append("latency")
    try:
        missing, faults = app.service_issues()
        data.update(missing=missing, unhealthy=faults)
        if missing or faults:
            alerts.append("services")
        if "db" in missing or "db" in faults or state["phase"] not in ("ready", "suspended"):
            alerts.append("metrics_unavailable")
            return data
        info = json.loads(
            app.task("monitor", "monitor", "metrics", "--org=" + state["org"], capture=True)
        )
        data["company"] = info["company"]
        data["files_certificate_days"] = info["files_certificate_days"]
        if data["files_certificate_days"] < 30:
            alerts.append("files_certificate")
        if info["company"] == "active":
            metrics = info["metrics"]
            data["storage_rub_month"] = storage_cost(metrics["object_bytes"], rate)
            alerts.extend(alarms(metrics))
            data["metrics"] = metrics
        elif info["company"] != "pending":
            alerts.append("suspended")
    except SERVICE_FAILURES:
        alerts.append("metrics_unavailable")
    return data


def probe(app: Installation, ledger: Path | None, rate: Decimal | None, durable: datetime | None):
    data = sample(app, rate, durable)
    if ledger:
        path = location(ledger)
        if path.is_relative_to(app.path):
            raise ValueError("Разделите файлы наблюдений и папку настроек")
        write(data, path)
    print(json.dumps(data, default=str))
    if data["alerts"]:
        raise SystemExit(2)


def report(ledger: Path, period: str):
    with location(ledger).open() as source:
        data = month(source, period, datetime.now(timezone.utc))
    print(json.dumps(data))
    if data["target_met"] is not True:
        raise SystemExit(2)
