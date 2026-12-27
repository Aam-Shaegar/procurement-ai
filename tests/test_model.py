import asyncio
import copy
import hashlib
import json
from dataclasses import replace

import httpx
import numpy as np
import pytest

from procurement.adapters.ranking import RemoteRanker, descriptor
from procurement.domain.quality import wilson
from procurement.domain.rules import judge
from procurement.domain.types import Verdict
from procurement.ml.corpus import synthetic, validate
from procurement.ml.ranker import FEATURE_VERSION, features, load, predict
from procurement.ml.server import create
from procurement.ml.train import coefficient, train
from procurement.service.matching import SizeIndex
from tests.test_domain import LINE, A, B, C
from tests.wire import Wire


def test_coefficient_precision():
    assert coefficient(-7.371005219728986) == coefficient(-7.371005219729001)
    assert coefficient(1e-14) == 0
    assert coefficient(0.9901) != coefficient(0.9902)


def test_model_requires_compatible_rules_and_exact_version(tmp_path):
    train(synthetic(30), tmp_path)
    path = tmp_path / "ranker.json"
    original = json.loads(path.read_bytes())
    for fields in (
        {"rules": "fasteners-1"},
        {"schema": "pairs-1"},
        {"version": "rank-000000000000"},
        {"bias": 0.1},
    ):
        raw = json.dumps({**original, **fields}).encode()
        path.write_bytes(raw)
        with pytest.raises(ValueError):
            load(path, hashlib.sha256(raw).hexdigest())


def test_pitch_feature_uses_millimetres():
    left = descriptor(LINE)
    right = descriptor(A)
    left["spec"]["pitch"] = "1.25"
    for value, expected in [("1.250", 1), ("1.5", -1), (None, 0)]:
        right["spec"]["pitch"] = value
        assert features(left, right)[-2] == expected


def test_pr03_pr05():
    index = SizeIndex((LINE,), [{"sku": A.sku, "code": LINE.code, "spec": LINE.spec}])
    assert index.candidates(A)[0].verdict == Verdict.EXACT
    assert index.candidates(B)[0].verdict == Verdict.REVIEW
    assert index.candidates(replace(C, sku=A.sku))[0].verdict == Verdict.REJECT
    assert RemoteRanker("", "").score(LINE, [A, B]) == ("rules", {})
    assert judge(LINE, C, Verdict.EXACT, "v1", 0.999).verdict == Verdict.REJECT


def test_no_leakage():
    rows = synthetic(30)
    for key in ["supplier", "family", "date", "reference"]:
        bad = copy.deepcopy(rows)
        bad[-1][key] = rows[0][key]
        with pytest.raises(ValueError):
            validate(bad)
    assert wilson(0, 0) == 0
    assert wilson(48, 48) < 0.995


def test_model_reproduction(tmp_path, monkeypatch):
    data = synthetic(60)
    trained = train(data, tmp_path)
    assert trained["artifact"] == train(data, tmp_path / "replay")["artifact"]
    assert trained["auto_enabled"] is False
    path = tmp_path / "ranker.json"
    with pytest.raises(ValueError):
        load(path, "0" * 64)
    model = load(path, trained["artifact"])
    monkeypatch.setenv("MODEL_PATH", str(path))
    monkeypatch.setenv("MODEL_SHA256", trained["artifact"])
    token = "x" * 32
    monkeypatch.setenv("ML_TOKEN", token)
    batch = {
        "request_id": "r",
        "schema_version": FEATURE_VERSION,
        "reference": descriptor(LINE),
        "offers": [descriptor(A), descriptor(C)],
    }

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=Wire(create())), base_url="http://test"
        ) as client:
            assert (await client.get("/ready")).json()["schema"] == FEATURE_VERSION
            response = await client.post(
                "/ml/v1/score-pairs", json=batch, headers={"Authorization": "wrong"}
            )
            assert response.status_code == 403
            response = await client.post(
                "/ml/v1/score-pairs", json=batch, headers={"Authorization": "Bearer " + token}
            )
            assert response.status_code == 200
            return response.json()

    response = asyncio.run(run())
    expected = predict(
        model, np.array([features(batch["reference"], offer) for offer in batch["offers"]])
    )
    assert [row["score"] for row in response["pairs"]] == pytest.approx(expected)
    assert expected[0] > expected[1]
