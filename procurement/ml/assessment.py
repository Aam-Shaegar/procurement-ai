from collections import Counter
from datetime import date

import numpy as np

from procurement.domain.rules import differences, judge
from procurement.domain.types import Line, Offer, Verdict
from procurement.ml.corpus import specification
from procurement.ml.ranker import features, predict, retrieval_score
from procurement.service.matching import SizeIndex


def line(item: dict) -> Line:
    return Line(item["sku"], item["name"], 1, specification(item))


def offer(row: dict, position: int) -> Offer:
    item = row["offer"]
    moment = date.fromisoformat(row["date"])
    return Offer(
        f"{position:012}",
        row["supplier"],
        item["sku"],
        item["name"],
        specification(item),
        "test",
        moment,
        moment,
        1,
        None,
        None,
        1,
    )


def restrictions(rows: list[dict], scores: np.ndarray, cut: float) -> tuple[dict, np.ndarray]:
    allowed = []
    prohibited = violations = blocked = 0
    for i, record in enumerate(rows):
        ref = line(record["reference"])
        candidate = offer(record, i)
        decision = judge(ref, candidate, Verdict.EXACT, "test", float(scores[i]))
        eligible = decision.verdict == Verdict.EXACT
        if any(differences(ref, candidate)):
            prohibited += 1
            violations += int(eligible)
        allowed.append(eligible)
        blocked += int(not eligible and scores[i] >= cut)
    return {"prohibited": prohibited, "violations": violations, "filtered": blocked}, np.asarray(
        allowed
    )


def retrieval(pool: list[dict], model: dict) -> tuple[dict, dict]:
    references: dict[str, Line] = {}
    for record in pool:
        ref = line(record["reference"])
        if ref.code in references and references[ref.code].spec != ref.spec:
            raise ValueError("Артикул эталона относится к разным спецификациям")
        references[ref.code] = ref
    index = SizeIndex(tuple(references.values()), [])
    sources: dict[str, list[int]] = {}
    for i, entry in enumerate(pool):
        for pair in index.candidates(offer(entry, i)):
            sources.setdefault(pair.code, []).append(i)
    hits: Counter[str] = Counter()
    vendors: dict[str, Counter] = {}
    total = 0
    for wanted, target in enumerate(pool):
        if target["label"] != "exact":
            continue
        total += 1
        segment = vendors.setdefault(target["supplier"], Counter())
        segment["n"] += 1
        x = np.array([features(target["reference"], candidate["offer"]) for candidate in pool])
        for method, scores in {"sku": x[:, 0], "lexical": x[:, 1], "vector": x[:, 2]}.items():
            top = np.argsort(-scores, kind="stable")[:20]
            hits[method] += int(wanted in top and scores[wanted] > 0)
        ids = sources.get(target["reference"]["sku"], [])
        ranked = sorted(ids, key=lambda i: -retrieval_score(x[i].tolist()))[:100]
        reranked = []
        if ranked:
            order = np.argsort(-predict(model, x[ranked]), kind="stable")
            reranked = [ranked[i] for i in order]
        for method, ranking in [("runtime", ranked), ("candidate", reranked)]:
            hit = int(wanted in ranking[:20])
            hits[method] += hit
            segment[method] += hit
    return {k: v / total for k, v in hits.items()}, {
        name: dict(values) for name, values in vendors.items()
    }
