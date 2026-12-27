import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from stat import S_IMODE

import httpx
import pytest

from scripts.monitor import alarms, health, month, recovery_lag, sample, storage_cost, write

START = datetime(2026, 2, 1, tzinfo=UTC)
END = datetime(2026, 3, 1, tzinfo=UTC)


def minute(index, ok=True, scope="a", delay=3.0):
    return json.dumps(
        {"scope": scope, "at": (START + timedelta(minutes=index)).isoformat(), "ready": ok, "ms": delay}
    )


@pytest.mark.parametrize("failures,met", [(40, True), (41, False)])
def test_availability_threshold(failures, met):
    lines = (minute(i, i >= failures) for i in range(28 * 1440))
    report = month(lines, "2026-02", END)
    assert report["complete"] and report["target_met"] is met
    assert report["minutes"] == 40320 and report["unavailable"] == failures


def test_missing_repeated_and_cross_scope_samples():
    lines = [minute(-1), minute(0, False, delay=5.0), minute(0), minute(1)]
    report = month(lines, "2026-02", END)
    assert report["missing"] == 40318 and report["observed_percent"] == 50
    assert report["p95_ms"] == 5 and not report["complete"] and report["target_met"] is None
    with pytest.raises(ValueError, match="смешивать"):
        month([*lines, minute(1, scope="b")], "2026-02", END)
    with pytest.raises(ValueError, match="время"):
        month([minute(5)], "2026-02", START)
    with pytest.raises(ValueError, match="запись"):
        month([minute(0, ok="False")], "2026-02", END)
    assert month([], "2026-02", END)["observed_percent"] is None


def test_probe_with_closed_storage(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        raise httpx.TimeoutException("internal-diagnostic")

    monkeypatch.setattr(httpx, "get", offline)
    monkeypatch.delenv("MONITOR_DSN", raising=False)
    record = sample("https://cabinet.example", "example-tenant")
    assert not record["ready"] and record["alerts"] == ["unavailable", "metrics_unavailable"]
    ledger = tmp_path / "metrics"
    write(record, ledger)
    assert S_IMODE(ledger.stat().st_mode) == 0o600
    for private in ("internal-diagnostic", "example-tenant", "cabinet.example"):
        assert private not in ledger.read_text()
    ledger.chmod(0o644)
    with pytest.raises(ValueError, match="закрытый журнал"):
        write(record, ledger)
    assert len(ledger.read_text().splitlines()) == 1


def test_alerts_and_read_only_metrics(db, tenant, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    org = tenant[0].org
    metrics = health(os.environ["TEST_DSN"], org)
    assert set(
        alarms({**metrics, "age": 300, "failed": 1, "processed": 100, "errors": 2, "model_failures": 1})
    ) == {"queue", "job", "quality", "model"}
    assert "price" not in metrics and metrics["object_bytes"] == 0
    with pytest.raises(ValueError, match="защитой"):
        health(os.environ["TEST_ADMIN_DSN"], org)
    with pytest.raises(ValueError, match="недоступна"):
        health(os.environ["TEST_DSN"], org + "other")


def test_cost_and_archive_age():
    assert storage_cost(64, None) is None
    assert storage_cost(2**29, Decimal("1.11")) == Decimal("0.56")
    with pytest.raises(ValueError):
        storage_cost(1024, Decimal("-1"))
    for seconds, level in [(299, "ok"), (300, "warn"), (600, "page"), (900, "stop")]:
        assert recovery_lag(END, END - timedelta(seconds=seconds)) == (seconds, level)
    with pytest.raises(ValueError):
        recovery_lag(START, END)


def test_health_certificate_and_proxy_isolation(tmp_path, monkeypatch):
    from fastapi import FastAPI

    from tests.serve import local_api

    api = FastAPI()

    @api.get("/ready")
    def ready():
        return {"status": "ok"}

    with local_api(tmp_path, api) as port:
        url = f"https://127.0.0.1:{port}"
        assert not sample(url)["ready"]
        monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "input.crt"))
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
        monkeypatch.delenv("NO_PROXY", raising=False)
        record = sample(url)
        assert record["ready"] and record["http"] == 200
