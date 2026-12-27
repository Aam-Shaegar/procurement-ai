import copy
import json
from datetime import date

import numpy as np
import pytest

from procurement.domain.quality import blockers, wilson
from procurement.ml.assessment import restrictions
from procurement.ml.corpus import prepare, read, synthetic, validate
from procurement.ml.train import train


def licensed_fixture():
    return [
        dict(
            row,
            origin="fixture",
            experts=["one", "two"],
            permission="test-only",
            adjudicated=True,
            features_as_of=row["date"],
            license="fixture",
        )
        for row in synthetic(30)
    ]


def test_preparation_and_rights(tmp_path):
    path = tmp_path / "labels"
    output = tmp_path / "release"
    rows = licensed_fixture()
    dates = [
        max(date.fromisoformat(r["date"]) for r in rows if r["split"] == part)
        for part in ["train", "calibration", "validation"]
    ]
    for row in rows:
        del row["split"]
    path.write_text("\n".join(json.dumps(r) for r in reversed(rows)))
    assert prepare(path, output, dates) == {
        "train": 48,
        "calibration": 24,
        "validation": 24,
        "test": 24,
    }
    assert output.stat().st_mode & 0o777 == 0o600
    checked = read(output)
    validate(checked)
    with pytest.raises(FileExistsError):
        prepare(path, output, dates)
    for replacement in [
        {"experts": "ab"},
        {"experts": ["one", "ONE"]},
        {"adjudicated": "false"},
        {"features_as_of": "2025-01-01"},
        {"license": ""},
        {"date": "2099-01-01"},
        {"label": "invented"},
        {"origin": "synthetic-v1"},
        {"future_receipt": "accepted"},
    ]:
        broken = copy.deepcopy(checked)
        broken[0].update(replacement)
        with pytest.raises(ValueError):
            validate(broken)
    path.write_text(json.dumps(synthetic()[0]))
    with pytest.raises(ValueError):
        read(path)


def test_duplicate_and_candidate_leakage():
    rows = synthetic(30)
    with pytest.raises(ValueError, match="Дублирование"):
        validate(rows + [rows[0]])
    contaminated = copy.deepcopy(rows)
    contaminated[-1]["offer"] = rows[0]["offer"]
    with pytest.raises(ValueError, match="Утечка"):
        validate(contaminated)


def test_model_never_overrides_rules(tmp_path):
    dataset = synthetic(30)
    guard, mask = restrictions(dataset, np.ones(len(dataset)), 0.99)
    assert guard == {"violations": 0, "filtered": 90, "prohibited": 90}
    assert mask.sum() == 30
    quality = train(dataset, tmp_path, 3600)
    assert quality["estimated_rub"] == quality["seconds"]
    assert quality["blockers"] == ["synthetic", "precision", "coverage"]
    assert quality["recall20"]["runtime"] == quality["recall20"]["candidate"] == 1.0
    assert not quality["auto_enabled"]


def test_quality_limits():
    assert wilson(764, 764) < 0.995 <= wilson(765, 765)
    report = {
        "origin": "restricted",
        "test": {"n": 2000, "accepted": 800, "false": 0},
        "recall20": {"candidate": 0.99, "runtime": 1},
        "rules": {"prohibited": 1, "violations": 0},
    }
    assert not blockers(report)
    for part, key, value, reason in [
        ("test", "false", 1, "precision"),
        ("test", "accepted", 799, "coverage"),
        ("recall20", "runtime", 0.989, "recall-runtime"),
        ("recall20", "candidate", 0.989, "recall-candidate"),
        ("rules", "violations", 1, "mandatory"),
        ("rules", "prohibited", 0, "mandatory"),
    ]:
        example = copy.deepcopy(report)
        example[part][key] = value
        assert reason in blockers(example)


@pytest.mark.parametrize("forbidden", [True, 1.5, float("nan")])
def test_prohibition_checks_require_real_counts(forbidden):
    report = {
        "origin": "restricted",
        "test": {"n": 2000, "accepted": 800, "false": 0},
        "recall20": {"candidate": 1, "runtime": 1},
        "rules": {"prohibited": forbidden, "violations": 0},
    }
    with pytest.raises(ValueError):
        blockers(report)


def test_inconsistent_exact_label_cannot_train():
    rows = licensed_fixture()
    rows[0]["offer"]["spec"]["strength"] = "9.8"
    with pytest.raises(ValueError, match="идентичности"):
        validate(rows)
