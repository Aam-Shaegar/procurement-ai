import argparse
import hashlib
import json
import math
import platform
import random
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

from procurement.ml.ranker import FEATURE_VERSION, FEATURES, features, predict, probability

SEED = 1729
SPLITS = ("train", "calibration", "validation", "test")
OUTCOMES = ("exact", "analog", "incompatible", "unknown")


def synthetic(families: int = 240) -> list[dict]:
    randomizer = random.Random(SEED)
    result = []
    for index in range(families):
        split = SPLITS[max(0, index * 5 // families - 1)]
        diameter = 6 + 2 * (index % 12)
        length = 20 + 5 * (index // 12)
        sku = f"M{diameter}-{length}"
        spec = {
            "kind": "болт",
            "diameter": diameter,
            "length": length,
            "strength": "8.8",
            "coating": "цинк",
            "standard": "din933",
        }
        ref = {"sku": sku, "name": f"Болт М{diameter}×{length} 8.8 оцинкованный DIN 933", "spec": spec}
        for label in OUTCOMES:
            changed = spec.copy()
            if label == "unknown":
                changed["strength"] = None
            elif label == "incompatible":
                changed["strength"] = "5.8"
            elif label == "analog":
                changed["coating"] = "никель"
            word = randomizer.choice(["Болт", "bolt", "Болты"])
            coating = "Zn" if changed["coating"] == "цинк" else "никель"
            offer = {
                "sku": sku if randomizer.random() < 0.25 else "S-" + sku,
                "name": f"{word} M{diameter}x{length} {changed['strength'] or ''} DIN933 {coating}",
                "spec": changed,
            }
            result.append(
                {
                    "split": split,
                    "family": sku,
                    "supplier": f"{split}-{index % 3}",
                    "date": str(date(2024, 1, 1) + timedelta(days=index)),
                    "label": label,
                    "reference": ref,
                    "offer": offer,
                    "origin": "synthetic-v1",
                    "permission": "synthetic",
                    "purpose": "matching",
                }
            )
    return result


def validate(rows: list[dict]) -> None:
    families: set[str] = set()
    suppliers: set[str] = set()
    fingerprints: set[str] = set()
    last = date.min
    for part in SPLITS:
        subset = [r for r in rows if r["split"] == part]
        if {r["label"] for r in subset} != set(OUTCOMES):
            raise ValueError("Нужны все четыре исхода в каждой части")
        dates = [date.fromisoformat(r["date"]) for r in subset]
        group = {r["family"] for r in subset}
        vendors = {r["supplier"] for r in subset}
        hashes = {json.dumps(r["reference"]["spec"], sort_keys=True) for r in subset}
        if group & families or vendors & suppliers or fingerprints & hashes or min(dates) <= last:
            raise ValueError("Утечка между частями набора")
        families.update(group)
        suppliers.update(vendors)
        fingerprints.update(hashes)
        last = max(dates)
    for row in rows:
        if (
            row["split"] not in SPLITS
            or not all(row.get(k) for k in ("origin", "permission", "supplier", "family"))
            or row.get("purpose") != "matching"
        ):
            raise ValueError("Не установлено происхождение или разрешение")
        if row["origin"] != "synthetic-v1" and (
            len(set(row.get("experts", []))) < 2 or not row.get("adjudicated")
        ):
            raise ValueError("Нужна независимая экспертная проверка")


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


def wilson(good: int, n: int) -> float:
    if n == 0:
        return 0
    p = good / n
    z = 1.959963984540054
    return (p + z * z / (2 * n) - z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / (1 + z * z / n)


def metrics(y, scores, cut: float) -> dict:
    take = scores >= cut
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


def retrieval(rows, model):
    positives = [r for r in rows if r["split"] == "test" and r["label"] == "exact"]
    pool = [r for r in rows if r["split"] == "test"]
    hits: Counter[str] = Counter()
    for target in positives:
        x = np.array([features(target["reference"], candidate["offer"]) for candidate in pool])
        for method, scores in {
            "sku": x[:, 0],
            "lexical": x[:, 1],
            "vector": x[:, 2],
            "hybrid": 0.35 * x[:, 1] + 0.35 * x[:, 2] + 0.3 * predict(model, x),
        }.items():
            top = np.argsort(-scores, kind="stable")[:20]
            hits[method] += int(any(pool[k] is target for k in top))
    return {k: v / len(positives) for k, v in hits.items()}


def train(rows: list[dict], output: Path) -> dict:
    start = time.perf_counter()
    validate(rows)
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    x, y = dataset(rows, "train")
    weights = fit(x, y, 1.0)
    x, y = dataset(rows, "calibration")
    scale, shift = fit((x @ weights[:-1] + weights[-1])[:, None], y, 0.2, True)
    model = {
        "schema": FEATURE_VERSION,
        "features": list(FEATURES),
        "version": "rank-" + digest[:12],
        "data_hash": digest,
        "seed": SEED,
        "weights": weights[:-1].tolist(),
        "bias": float(weights[-1]),
        "scale": float(scale),
        "shift": float(shift),
    }
    x, y = dataset(rows, "validation")
    p = predict(model, x)

    def cost(t):
        return 100 * ((p >= t) & (y == 0)).sum() + ((p < t) & (y == 1)).sum()

    cut = float(min(np.linspace(0.5, 1, 501), key=lambda t: (cost(t), -t)))
    model["threshold"] = cut
    output.mkdir(parents=True, exist_ok=True)
    artifact = output / "ranker.json"
    artifact.write_text(json.dumps(model, sort_keys=True, allow_nan=False))
    sha = hashlib.sha256(artifact.read_bytes()).hexdigest()
    (output / "ranker.sha256").write_text(sha + "\n")
    x, y = dataset(rows, "test")
    before = time.perf_counter()
    scores = predict(model, x)
    duration = time.perf_counter() - before
    quality = metrics(y, scores, cut)
    suppliers = np.array([r["supplier"] for r in rows if r["split"] == "test"])
    by_supplier = {}
    for i, group in enumerate(sorted(set(suppliers))):
        mask = suppliers == group
        by_supplier[f"new-{i + 1}"] = metrics(y[mask], scores[mask], cut)
    report = {
        "origin": "synthetic" if all(r["origin"] == "synthetic-v1" for r in rows) else "restricted",
        "model": model["version"],
        "artifact": sha,
        "split": dict(Counter(r["split"] for r in rows)),
        "cut": cut,
        "test": quality,
        "new_suppliers": by_supplier,
        "baseline": metrics(y, x[:, 0], 1),
        "recall20": retrieval(rows, model),
        "auto_enabled": False,
        "hardware": platform.machine(),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "seconds": time.perf_counter() - start,
        "inference_ms": duration * 1000,
        "cloud_cost": None,
    }
    (output / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    rows = (
        [json.loads(line) for line in args.data.read_text().splitlines()] if args.data else synthetic()
    )
    print(json.dumps(train(rows, args.out), indent=2))
