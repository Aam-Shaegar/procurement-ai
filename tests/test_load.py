import pytest

from scripts.load import SUPPLIERS, files, summary


def test_pr10_source_size():
    demand, vendors = files("fixture")
    assert len(demand.splitlines()) == 5001
    assert set(vendors) == set(SUPPLIERS) and len(set(vendors.values())) == 15
    assert all(len(rows.splitlines()) == 10001 for rows in vendors.values())


def record(index, seconds):
    return {
        "run": f"test-{index}",
        "index": index,
        "modified": False,
        "commit": "a" * 40,
        "platform": "test",
        "python": "test",
        "workers": 3,
        "browser": {"version": "test", "shown": 50},
        "rows": 5000,
        "reports": 15,
        "processed": 150000,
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
        {"run": "test-1"},
        {"reports": 14},
        {"modified": True},
        {"commit": "b" * 40},
        {"pass": True},
    ):
        with pytest.raises(ValueError):
            summary([*rows[:19], {**rows[19], **fields}])
