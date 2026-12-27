from datetime import UTC, datetime, timedelta
from functools import lru_cache
from hashlib import sha256

import pytest

from scripts.load import SUPPLIERS, files, summary


def test_pr10_source_size():
    demand, vendors = files("fixture")
    assert len(demand.splitlines()) == 5001
    assert set(vendors) == set(SUPPLIERS) and len(set(vendors.values())) == 15
    assert all(len(rows.splitlines()) == 10001 for rows in vendors.values())


@lru_cache(maxsize=20)
def source(seed):
    demand, vendors = files(seed)
    bodies = [demand, *vendors.values()]
    digests = sorted(sha256(body).hexdigest() for body in bodies)
    return sum(map(len, bodies)), sha256("".join(digests).encode()).hexdigest()


def record(index, seconds):
    seed = f"{index:08x}"
    size, digest = source(seed)
    return {
        "run": f"pr10_{index:032x}",
        "start": (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=11 * index)).isoformat(),
        "source_sha256": digest,
        "bytes": size,
        "db_bytes": 380000000,
        "first_code": f"{seed}-0",
        "last_code": f"{seed}-4999",
        "index": index,
        "modified": False,
        "commit": "a" * 40,
        "platform": "test",
        "python": "test",
        "workers": 3,
        "browser": {"version": "test", "shown": 50, "ms": 1000},
        "uploads": 10,
        "imports": seconds - 14,
        "matrix": 1,
        "browser_total": 3,
        "rows": 5000,
        "reports": 15,
        "processed": 150000,
        "errors": 0,
        "billed": 150000,
        "candidates": 75000,
        "seconds": seconds,
        "pass": seconds <= 600,
    }


def test_one_slow_run_and_invalid_reports():
    rows = [record(i, 600) for i in range(1, 20)]
    with pytest.raises(ValueError, match="20"):
        summary(rows)
    rows.append(record(20, 600.001))
    result = summary(rows)
    assert result["target_met"] and result["p95_s"] == 600 and result["passed"] == 19
    assert not summary([*rows[:18], record(19, 601), rows[19]])["target_met"]
    for fields in (
        {"run": rows[0]["run"]},
        {"reports": 14},
        {"modified": True},
        {"commit": "b" * 40},
        {"pass": True},
    ):
        with pytest.raises(ValueError):
            summary([*rows[:19], {**rows[19], **fields}])


@pytest.mark.parametrize(
    "change",
    [
        {"run": "duplicate"},
        {"first_code": "other-0"},
        {"last_code": "other-4999"},
        {"seconds": True},
        {"uploads": -1},
        {"imports": 123},
        {"browser_total": 0.001},
        {"start": "2026-01-01T00:00:00"},
        {"start": "2026-01-01T00:01:00+00:00"},
        {"source_sha256": f"{1:064x}"},
        {"errors": 1},
        {"billed": 149999},
    ],
)
def test_inconsistent_pr10_evidence_is_rejected(change):
    rows = [record(i, 600) for i in range(1, 21)]
    with pytest.raises(ValueError):
        summary([*rows[:-1], {**rows[-1], **change}])


def test_integrity_of_pr10_series():
    rows = [record(i, 600) for i in range(1, 21)]
    for change in (
        {"source_sha256": rows[0]["source_sha256"]},
        {"run": "pr10_1" + rows[-1]["run"][6:-8] + rows[0]["run"][-8:]},
        {"bytes": rows[-1]["bytes"] - 1},
        {"db_bytes": 0},
        {"start": (datetime.fromisoformat(rows[-2]["start"]) + timedelta(seconds=3)).isoformat()},
        {"browser": {**rows[-1]["browser"], "ms": 4000}},
        {"seconds": float("inf")},
        {"matrix": float("nan")},
        {"matrix": False},
    ):
        with pytest.raises(ValueError):
            summary([*rows[:-1], {**rows[-1], **change}])
    for key, value in (("commit", "invalid"), ("workers", True), ("python", "")):
        with pytest.raises(ValueError):
            summary([{**row, key: value} for row in rows])
