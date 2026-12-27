import hashlib
import json
import math
import re
import ssl
from dataclasses import dataclass, field
from uuid import uuid4

import httpx
from pydantic import TypeAdapter

from procurement.domain.quality import Trial, approve_trial
from procurement.domain.types import Line, Offer, Specification
from procurement.ml.ranker import FEATURE_VERSION, features, retrieval_score

SPEC = TypeAdapter(Specification)


def trial_configuration(encoded: str, expected: str) -> Trial | None:
    if not encoded and not expected:
        return None
    if hashlib.sha256(encoded.encode()).hexdigest() != expected:
        raise ValueError("Не совпадает утверждённый манифест эксперимента")
    return approve_trial(json.loads(encoded), FEATURE_VERSION)


def descriptor(item: Line | Offer) -> dict:
    if not isinstance(item.spec, Specification):
        raise ValueError("Для пользовательской категории модель крепежа отключена")
    return {
        "id": item.code if isinstance(item, Line) else item.id,
        "sku": item.code if isinstance(item, Line) else item.sku,
        "name": item.name,
        "spec": SPEC.dump_python(item.spec, mode="json"),
    }


def relevance(line: Line, offer: Offer) -> float:
    x = features(descriptor(line), descriptor(offer))
    return retrieval_score(x)


@dataclass(frozen=True)
class RemoteRanker:
    url: str
    token: str
    pinned: str = ""
    tls: ssl.SSLContext = field(
        default_factory=ssl.create_default_context, init=False, repr=False, compare=False
    )

    def score(self, line: Line, offers: list[Offer]) -> tuple[str, dict[str, float]]:
        if (
            not self.url
            or not offers
            or not isinstance(line.spec, Specification)
            or any(not isinstance(offer.spec, Specification) for offer in offers)
        ):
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
                verify=self.tls,
            )
            response.raise_for_status()
            output = response.json()
            scores = {row["offer"]: float(row["score"]) for row in output["pairs"]}
            strengths = {row["offer"]: row["strength"] for row in output["pairs"]}
            if (
                output["request_id"] != key
                or not re.fullmatch(r"[0-9a-f]{64}", output["artifact"])
                or (self.pinned and output["artifact"] != self.pinned)
                or output["required_strength"] != line.spec.strength
                or strengths
                != {
                    offer.id: offer.spec.strength
                    for offer in offers
                    if isinstance(offer.spec, Specification)
                }
                or len(output["pairs"]) != len(offers)
                or any(type(row["score"]) not in (int, float) for row in output["pairs"])
                or set(scores) != {o.id for o in offers}
                or not all(math.isfinite(p) and 0 <= p <= 1 for p in scores.values())
                or not isinstance(output["model_version"], str)
                or not re.fullmatch(r"rank-[0-9a-f]{12}", output["model_version"])
            ):
                raise ValueError("Несовместимый ответ модели")
            return output["model_version"], scores
        except httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError:
            return "unavailable", {}
