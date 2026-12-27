import hashlib
import json
from pathlib import Path

import pytest

from scripts.pilot import compare

SAMPLE = Path("examples/pilot.csv")


def test_synthetic_boundary_and_provenance():
    files = [
        hashlib.sha256(Path(f"examples/{name}.csv").read_bytes()).hexdigest()
        for name in ("demand", "a", "b", "c")
    ]
    scope = hashlib.sha256(json.dumps(files, separators=(",", ":")).encode()).hexdigest()
    assert SAMPLE.read_text().count(scope) == 2
    report = compare(SAMPLE)
    assert report["reduction_percent"] == 30 and report["numerical_target"]
    assert report["pilot_target"] is None and report["manual"]["missed"] == 1


@pytest.mark.parametrize(
    "old,new,issue",
    [
        ("1,3,1,700", "1,4,1,700", "lists"),
        ("1,3,1,700", "1,3,0,700", "disputed"),
        ("700,1,0", "700,1,2", "счётчики"),
        ("synthetic,C01,cabinet", "closed,C01,cabinet", "происхождения"),
        ("700,1,0", "0,1,0", "поля"),
        (",cabinet,", ",manual,", "Повтор"),
        ("case,method", "case,case", "заголовок"),
    ],
)
def test_bad_input(tmp_path, old, new, issue):
    path = tmp_path / "case.csv"
    path.write_text(SAMPLE.read_text().replace(old, new))
    with pytest.raises(ValueError, match=issue):
        compare(path)


def test_paired_only_and_no_error_increase(tmp_path):
    path = tmp_path / "record.csv"
    lines = SAMPLE.read_text().splitlines()
    path.write_text("\n".join(lines[:2]))
    with pytest.raises(ValueError, match="второй"):
        compare(path)
    path.write_text(SAMPLE.read_text().replace("700,1,0", "700,1,1"))
    assert not compare(path)["numerical_target"]
    path.write_text(SAMPLE.read_text().replace("700,1,0", "701,1,0"))
    assert not compare(path)["numerical_target"]
    path.write_text(SAMPLE.read_text() + "\n".join(lines[1:]).replace("C01", "C02"))
    with pytest.raises(ValueError, match="одного раза"):
        compare(path)


def test_weighted_time_and_threshold_before_rounding(tmp_path):
    path = tmp_path / "case.csv"
    first = SAMPLE.read_text().replace("synthetic", "closed")
    second = "\n".join(first.splitlines()[1:]).replace("C01", "C02")
    digest = first.splitlines()[1].split(",")[3]
    second = second.replace(digest, "0" * 64).replace(",1000,", ",9000,").replace(",700,", ",6301,")
    path.write_text(first + second)
    report = compare(path)
    assert report["pairs"] == 2 and report["reduction_percent"] == 29.99
    assert report["pilot_target"] is False
    path.write_text(first + second.replace(",6301,", ",6300,"))
    assert compare(path)["pilot_target"] is True
