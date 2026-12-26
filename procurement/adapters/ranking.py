import math
from dataclasses import dataclass
from uuid import uuid4

import httpx
from pydantic import TypeAdapter

from procurement.domain.types import Line, Offer, Specification
from procurement.ml.ranker import FEATURE_VERSION, features

SPEC = TypeAdapter(Specification)


def descriptor(item: Line | Offer) -> dict:
    return {
        "id": item.code if isinstance(item, Line) else item.id,
        "sku": item.code if isinstance(item, Line) else item.sku,
        "name": item.name,
        "spec": SPEC.dump_python(item.spec, mode="json"),
    }


def relevance(line: Line, offer: Offer) -> float:
    x = features(descriptor(line), descriptor(offer))
    return 0.1 * x[0] + 0.45 * x[1] + 0.45 * x[2]


@dataclass(frozen=True)
class RemoteRanker:
    url: str
    token: str

    def score(self, line: Line, offers: list[Offer]) -> tuple[str, dict[str, float]]:
        if not self.url or not offers:
            return "rules", {}
        key = uuid4().hex
        try:
            response = httpx.post(
                self.url.rstrip("/") + "/ml/v1/score-pairs",
                headers={"Authorization": "Bearer " + self.token},
                json={
                    "request_id": key,
                    "schema_version": FEATURE_VERSION,
                    "reference": descriptor(line),
                    "offers": [descriptor(o) for o in offers],
                },
                timeout=2.0,
                trust_env=False,
            )
            response.raise_for_status()
            output = response.json()
            scores = {row["offer"]: float(row["score"]) for row in output["pairs"]}
            if (
                output["request_id"] != key
                or set(scores) != {o.id for o in offers}
                or not all(math.isfinite(p) and 0 <= p <= 1 for p in scores.values())
                or not isinstance(output["model_version"], str)
            ):
                raise ValueError("Несовместимый ответ модели")
            return output["model_version"], scores
        except httpx.HTTPError, ValueError, TypeError, KeyError:
            return "unavailable", {}
