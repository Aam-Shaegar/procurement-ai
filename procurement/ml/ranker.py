import hashlib
import json
import math
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import numpy as np

from procurement.domain.normalize import normalized
from procurement.domain.types import RULES

FEATURE_VERSION = "pairs-2"
FEATURES = (
    "sku",
    "lexical",
    "vector",
    "kind",
    "diameter",
    "length",
    "strength",
    "standard",
    "coating",
    "pitch",
    "known",
)
SYNONYMS = {
    "bolt": "болт",
    "болты": "болт",
    "оцинкованный": "цинк",
    "zn": "цинк",
    "оц": "цинк",
    "hex": "шестигранный",
    "стальной": "сталь",
    "steel": "сталь",
}


def tokens(name: str) -> list[str]:
    return re.findall(r"[a-zа-я]+|\d+(?:[.,]\d+)?", normalized(name))


def vector(name: str) -> Counter:
    result: Counter[str] = Counter()
    for word in tokens(name):
        term = SYNONYMS.get(word, word).replace(",", ".")
        result[term] += 2 if term[0].isdigit() else 1
    return result


def cosine(left: Counter, right: Counter) -> float:
    norm = math.sqrt(sum(n * n for n in left.values()) * sum(n * n for n in right.values()))
    return sum(v * right[k] for k, v in left.items()) / norm if norm else 0


def grams(text: str) -> set[str]:
    compact = normalized(text).replace(" ", "")
    return {compact[i : i + 3] for i in range(len(compact) - 2)}


def features(a: dict, b: dict) -> list[float]:
    first, second = grams(a["name"]), grams(b["name"])
    values = [
        float(normalized(a["sku"]) == normalized(b["sku"])),
        len(first & second) / max(1, len(first | second)),
        cosine(vector(a["name"]), vector(b["name"])),
    ]
    known = 0
    for key in FEATURES[3:-1]:
        left, right = a["spec"].get(key), b["spec"].get(key)
        if not left or not right:
            values.append(0.0)
        else:
            known += 1
            if key == "pitch":
                left, right = Decimal(left), Decimal(right)
            values.append(1.0 if left == right else -1.0)
    return [*values, known / (len(FEATURES) - 4)]


def retrieval_score(values: list[float]) -> float:
    return 0.1 * values[0] + 0.45 * values[1] + 0.45 * values[2]


def probability(logit: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(logit, -40, 40)))


def predict(model: dict, matrix: np.ndarray) -> np.ndarray:
    logit = matrix @ np.array(model["weights"]) + model["bias"]
    return probability(logit * model["scale"] + model["shift"])


def version(model: dict) -> str:
    payload = {key: value for key, value in model.items() if key != "version"}
    encoded = json.dumps(payload, sort_keys=True, allow_nan=False).encode()
    return "rank-" + hashlib.sha256(encoded).hexdigest()[:12]


def load(path: Path, expected: str) -> dict:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Нарушена целостность модели")
    model = json.loads(raw)
    if (
        model["schema"] != FEATURE_VERSION
        or model.get("rules") != RULES
        or model["features"] != list(FEATURES)
        or len(model["weights"]) != len(FEATURES)
    ):
        raise ValueError("Несовместимые признаки или правила")
    if (
        not all(
            type(x) in (float, int) and math.isfinite(x)
            for x in [
                *model["weights"],
                model["scale"],
                model["shift"],
                model["bias"],
                model["threshold"],
            ]
        )
        or model["scale"] <= 0
        or not 0 <= model["threshold"] <= 1
        or model.get("version") != version(model)
    ):
        raise ValueError("Некорректные веса")
    return model
