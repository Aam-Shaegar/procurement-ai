import secrets
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from procurement.adapters.ranking import RemoteRanker, descriptor, relevance
from procurement.adapters.solver import IntegerCart
from procurement.domain.types import Policy, Verdict
from procurement.ml.corpus import synthetic
from procurement.ml.ranker import FEATURE_VERSION
from procurement.ml.server import create
from procurement.ml.train import train
from procurement.service.cabinet import Cabinet
from procurement.service.carts import CalculateCart
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from procurement.service.ports import Calculation
from procurement.service.requests import RequestsService
from procurement.service.reviews import Review, ReviewService
from tests.serve import local_api, serve
from tests.test_domain import LINE, REQUEST, TODAY, A, C
from tests.test_imports import file_command


@contextmanager
def version(path, monkeypatch):
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("MODEL_PATH", str(path / "ranker.json"))
    monkeypatch.setenv("MODEL_SHA256", (path / "ranker.sha256").read_text().strip())
    monkeypatch.setenv("ML_TOKEN", token)
    with serve(create()) as port:
        yield RemoteRanker(f"http://127.0.0.1:{port}", token)


def test_pr05_rollback_and_independent_workers(db, tenant, imports, tmp_path, monkeypatch):
    buyer, _ = tenant
    with db.transaction(buyer.org) as store:
        store.db.execute("UPDATE members SET roles=ARRAY['buyer','expert'] WHERE login='buyer'")
        expert = store.actor("buyer", True)
    worker = ImportWorker(imports, SizeIndex)
    initial = Path("examples/a.csv").read_bytes()
    imports.enqueue(expert, file_command(imports, expert, initial, name="a.csv"))
    assert worker.run(expert.org)
    rules = ReviewService(db, RemoteRanker("", ""), relevance)
    (pair,) = rules.match(expert, "17", 2, "M8")["pairs"]
    rules.review(expert, "17", 2, [Review("M8", pair.offer.id, Verdict.EXACT, "Проверил паспорт")])
    other = replace(LINE, code="M10", name="Болт М10×40 8.8", spec=replace(LINE.spec, diameter=10))
    RequestsService(db).create(
        expert, replace(REQUEST, id="18", number=1, lines=(LINE, other)), "Повтор"
    )
    data = initial.rstrip() + ("\nNEW;Болт М10×40 8.8;100;700;20\n").encode()
    command = replace(file_command(imports, expert, data, name="d.csv"), request_id="18")
    imports.enqueue(expert, command)
    assert worker.run(expert.org)
    previous = train(synthetic(30), tmp_path / "previous")
    fresh = train(synthetic(60), tmp_path / "new")
    assert previous["model"] != fresh["model"]

    def score(ranker):
        service = ReviewService(db, ranker, relevance)
        return [service.match(expert, "18", 2, code) for code in ("M8", "M10")]

    predictions = []
    for path, report in [("previous", previous), ("new", fresh), ("previous", previous)]:
        with version(tmp_path / path, monkeypatch) as ranker:
            before = score(ranker)
            assert all(row["mode"] == "shadow" and row["model"] == report["model"] for row in before)
            predictions.append(ranker.score(LINE, [A, C]))
        down = score(ranker)
        assert [r["mode"] for r in down] == ["unavailable", "unavailable"]
        assert [r["pairs"] for r in before] == [r["pairs"] for r in down]
        assert [r["pairs"][0].verdict for r in down] == [Verdict.EXACT, Verdict.REVIEW]
    assert predictions[0] == predictions[2] and predictions[0] != predictions[1]
    result = CalculateCart(db, IntegerCart()).execute(
        expert, Calculation("18", 2, Policy(), "offline"), TODAY
    )
    assert result.uncovered == {"M10": 1200}
    assert Cabinet(db).workspace(expert, "18")["summary"]["covered"] == 1
    with db.transaction(expert.org) as store:
        rows = store.db.execute(
            "SELECT details FROM events WHERE subject='18' AND kind='prediction' ORDER BY id"
        ).fetchall()
        assert sum(r["details"]["model"] == fresh["model"] for r in rows) == 2
        assert sum(r["details"]["model"] == "unavailable" for r in rows) == 6


def test_inference_contract(tmp_path, monkeypatch):
    train(synthetic(30), tmp_path)
    with version(tmp_path, monkeypatch) as ranker:
        payload = {
            "request_id": "r",
            "schema_version": FEATURE_VERSION,
            "reference": descriptor(LINE),
            "offers": [descriptor(A), descriptor(C)],
        }

        def post(data):
            return httpx.post(
                ranker.url + "/ml/v1/score-pairs",
                json=data,
                headers={"Authorization": "Bearer " + ranker.token},
                trust_env=False,
            )

        valid = post(payload).raise_for_status().json()
        assert valid["required_strength"] == "8.8" and valid["pairs"][1]["mismatches"] == ["strength"]
        assert post(dict(payload, schema_version="unknown")).status_code == 409
        assert post(dict(payload, offers=[descriptor(C)] * 2)).status_code == 422
        assert post(dict(payload, offers=[descriptor(A)] * 101)).status_code == 422
        malformed = post(dict(payload, reference=dict(descriptor(LINE), price="private-amount")))
        assert malformed.status_code == 422 and "private-amount" not in malformed.text
        assert replace(ranker, token="invalid").score(LINE, [A]) == ("unavailable", {})


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "missing",
        "nan",
        "boolean",
        "range",
        "wrong_version",
        "wrong_key",
        "wrong_artifact",
        "wrong_strength",
        "wrong_reference",
    ],
)
def test_response_validation(change, monkeypatch):
    def post(url, **kwargs):
        row = {"offer": A.id, "score": 0.5, "strength": A.spec.strength}
        data = {
            "request_id": kwargs["json"]["request_id"],
            "model_version": "rank-000000000001",
            "artifact": "a" * 64,
            "required_strength": LINE.spec.strength,
            "pairs": [row],
        }
        if change == "duplicate":
            data["pairs"].append(row)
        elif change == "missing":
            row["offer"] = "wrong"
        elif change == "wrong_version":
            data["model_version"] = ""
        elif change == "wrong_key":
            data["request_id"] = "another"
        elif change == "wrong_strength":
            row["strength"] = "5.8"
        elif change == "wrong_reference":
            data["required_strength"] = "5.8"
        elif change == "wrong_artifact":
            data["artifact"] = ""
        else:
            row["score"] = {"boolean": True, "range": 1.1, "nan": "NaN"}[change]
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    assert RemoteRanker("https://model.example", "test").score(LINE, [A]) == ("unavailable", {})


def test_controlled_group_hash_expiry_and_impact(db, tenant, imports, tmp_path, monkeypatch):
    import hashlib
    import json
    import os
    from datetime import UTC, datetime, timedelta

    from procurement.adapters.ranking import trial_configuration
    from procurement.domain.types import RULES
    from scripts.impact import impact
    from tests.test_cart_pipeline import prepared

    monkeypatch.setenv("APP_ENV", "test")
    buyer, _, revision = prepared(db, tenant, imports)
    report = train(synthetic(30), tmp_path)
    record = {
        "report": report,
        "ticket": "TEST-1",
        "organizations": [buyer.org],
        "until": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        "checks": dict(
            independent=True, parity=True, outage=True, reviewed_shadow=True, audit_sample=True
        ),
    }

    def load():
        text = json.dumps(record)
        return trial_configuration(text, hashlib.sha256(text.encode()).hexdigest())

    with pytest.raises(ValueError, match="манифест"):
        trial_configuration("{}", "0" * 64)
    with pytest.raises(ValueError, match="Качество"):
        load()
    record["report"] = {
        "origin": "restricted",
        "test": {"n": 2000, "accepted": 800, "false": 0},
        "recall20": {"candidate": 1, "runtime": 1},
        "rules": {"violations": 0, "prohibited": 90, "version": RULES},
        "schema": FEATURE_VERSION,
        "model": report["model"],
        "artifact": report["artifact"],
    }
    record["checks"]["outage"] = False
    with pytest.raises(ValueError, match="отказов"):
        load()
    record["checks"]["outage"] = True
    trial = load()
    assert trial.includes(buyer.org, report["model"], datetime.now(UTC))
    assert not trial.includes("another", report["model"], datetime.now(UTC))
    assert not trial.includes(buyer.org, report["model"], trial.until)
    with version(tmp_path, monkeypatch) as ranker:
        mismatch = replace(ranker, pinned="0" * 64)
        assert mismatch.score(LINE, [A]) == ("unavailable", {})

        def match(policy):
            return ReviewService(db, replace(ranker, pinned=trial.artifact), relevance, policy).match(
                buyer, "17", revision, "M8"
            )

        assert match(replace(trial, organizations=frozenset({"other"})))["mode"] == "shadow"
        result = match(trial)
        assert result["mode"] == "trial"
        assert {p.offer.sku: p.verdict for p in result["pairs"]}["C-58"] == Verdict.REJECT
        assert match(None)["mode"] == "shadow"
    with db.transaction(buyer.org) as store:
        assert store.head("17")["number"] == revision
    file = tmp_path / "audit"
    info = impact(os.environ["TEST_DSN"], buyer.org, report["model"], file)
    assert info["predictions"] == 3 and info["trial"] == 1
    assert "scores" not in file.read_text() and "token" not in file.read_text()


def test_model_validates_certificate_with_configured_root(monkeypatch, tmp_path):
    path = tmp_path / "weights"
    report = train(synthetic(), path)
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("MODEL_PATH", str(path / "ranker.json"))
    monkeypatch.setenv("MODEL_SHA256", (path / "ranker.sha256").read_text().strip())
    monkeypatch.setenv("ML_TOKEN", token)
    with local_api(tmp_path, create()) as port:
        url = f"https://127.0.0.1:{port}"
        assert RemoteRanker(url, token).score(LINE, [A]) == ("unavailable", {})
        monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "input.crt"))
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
        monkeypatch.delenv("NO_PROXY", raising=False)
        model, scores = RemoteRanker(url, token).score(LINE, [A])
        assert model == report["model"] and 0 <= scores[A.id] <= 1
