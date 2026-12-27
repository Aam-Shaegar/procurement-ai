import argparse
import hashlib
import json
import math
import os
import platform
import time
from collections import Counter
from pathlib import Path

import numpy as np
import scipy
from scipy.optimize import minimize

from procurement.domain.quality import blockers, wilson
from procurement.domain.types import RULES
from procurement.ml.assessment import restrictions, retrieval
from procurement.ml.corpus import SEED, read, synthetic, validate
from procurement.ml.ranker import FEATURE_VERSION, FEATURES, features, predict, probability

DIGITS = 12


def coefficient(value: float) -> float:
    return round(float(value), DIGITS) or 0.0


def dataset(rows: list[dict], part: str):
    selected = [r for r in rows if r["split"] == part]
    return np.array([features(r["reference"], r["offer"]) for r in selected]), np.array(
        [float(r["label"] == "exact") for r in selected]
    )


def fit(x, y, regularization: float, calibrate: bool = False):
    def objective(params):
        scores = x @ params[:-1] + params[-1]
        loss = (
            np.logaddexp(0, scores).sum()
            - y @ scores
            + regularization * (params[:-1] @ params[:-1]) / 2
        )
        residual = probability(scores) - y
        return float(loss), np.r_[x.T @ residual + regularization * params[:-1], residual.sum()]

    result = minimize(
        objective,
        np.zeros(x.shape[1] + 1),
        jac=True,
        method="L-BFGS-B",
        bounds=[(0.001, None), (None, None)] if calibrate else None,
    )
    if not result.success:
        raise RuntimeError(result.message)
    return result.x


def metrics(y, scores, cut: float, allowed=True) -> dict:
    take = (scores >= cut) & allowed
    n = int(take.sum())
    good = int(y[take].sum())
    return {
        "n": len(y),
        "accepted": n,
        "false": n - good,
        "precision": good / n if n else None,
        "lower95": wilson(good, n),
        "coverage": n / len(y),
        "brier": float(np.mean((scores - y) ** 2)),
    }


def train(rows: list[dict], output: Path, hourly: float | None = None) -> dict:
    start = time.perf_counter()
    validate(rows)
    if hourly is not None and (not math.isfinite(hourly) or hourly < 0):
        raise ValueError("Укажите неотрицательную стоимость часа в рублях")
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    x, y = dataset(rows, "train")
    weights = fit(x, y, 1.0)
    x, y = dataset(rows, "calibration")
    scale, shift = fit((x @ weights[:-1] + weights[-1])[:, None], y, 0.2, True)
    model = {
        "schema": FEATURE_VERSION,
        "features": list(FEATURES),
        "rules": RULES,
        "data_hash": digest,
        "seed": SEED,
        "weights": [coefficient(v) for v in weights[:-1]],
        "bias": coefficient(weights[-1]),
        "scale": coefficient(scale),
        "shift": coefficient(shift),
    }
    x, y = dataset(rows, "validation")
    p = predict(model, x)

    def cost(t):
        return 100 * ((p >= t) & (y == 0)).sum() + ((p < t) & (y == 1)).sum()

    cut = float(min(np.linspace(0.5, 1, 501), key=lambda t: (cost(t), -t)))
    model["threshold"] = cut
    model["version"] = (
        "rank-"
        + hashlib.sha256(json.dumps(model, sort_keys=True, allow_nan=False).encode()).hexdigest()[:12]
    )
    weights_json = json.dumps(model, sort_keys=True, allow_nan=False).encode()
    sha = hashlib.sha256(weights_json).hexdigest()
    x, y = dataset(rows, "test")
    before = time.perf_counter()
    scores = predict(model, x)
    duration = time.perf_counter() - before
    held = [r for r in rows if r["split"] == "test"]
    checks, allowed = restrictions(held, scores, cut)
    quality = metrics(y, scores, cut, allowed)
    recall, segments = retrieval(held, model)
    suppliers = np.array([r["supplier"] for r in held])
    by_supplier = {}
    for i, group in enumerate(sorted(set(suppliers))):
        mask = suppliers == group
        by_supplier[f"new-{i + 1}"] = {
            **metrics(y[mask], scores[mask], cut, allowed[mask]),
            "retrieved": segments.get(str(group), {}),
        }
    report = {
        "origin": "synthetic" if all(r["origin"] == "synthetic-v1" for r in rows) else "restricted",
        "model": model["version"],
        "artifact": sha,
        "split": dict(Counter(r["split"] for r in rows)),
        "cut": cut,
        "test": quality,
        "new_suppliers": by_supplier,
        "baseline": metrics(y, x[:, 0], 1),
        "recall20": recall,
        "rules": {**checks, "version": RULES},
        "raw": metrics(y, scores, cut),
        "uncalibrated_brier": float(np.mean((probability(x @ weights[:-1] + weights[-1]) - y) ** 2)),
        "seed": SEED,
        "data_hash": digest,
        "schema": FEATURE_VERSION,
        "features": list(FEATURES),
        "labels": dict(Counter(r["label"] for r in held)),
        "solver": {
            "algorithm": "L-BFGS-B",
            "decimal_places": DIGITS,
            "regularization": 1.0,
            "calibration": 0.2,
            "false_cost": 100,
            "missed_cost": 1,
        },
        "scipy": scipy.__version__,
        "cpu_count": os.cpu_count(),
        "auto_enabled": False,
        "hardware": platform.machine(),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "seconds": time.perf_counter() - start,
        "inference_ms": duration * 1000,
        "hourly_rub": hourly,
    }
    report["estimated_rub"] = report["seconds"] * hourly / 3600 if hourly is not None else None
    report["blockers"] = blockers(report)
    output.mkdir(parents=True, exist_ok=True)
    bundle = {
        "ranker.json": weights_json,
        "report.json": json.dumps(report, indent=2, allow_nan=False).encode(),
        "ranker.sha256": (sha + "\n").encode(),
    }
    for name, value in bundle.items():
        temporary = output / (name + ".tmp")
        temporary.write_bytes(value)
        temporary.replace(output / name)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--hourly-rub", type=float)
    args = parser.parse_args()
    rows = read(args.data) if args.data else synthetic()
    print(json.dumps(train(rows, args.out, args.hourly_rub), indent=2))
