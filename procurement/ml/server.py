import os
import secrets
from pathlib import Path

import numpy as np
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from procurement.ml.ranker import FEATURE_VERSION, features, load, predict


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=128)
    sku: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=2048)
    spec: dict[str, str | int | None] = Field(max_length=10)


class Batch(BaseModel):
    request_id: str = Field(max_length=128)
    schema_version: str
    reference: Item
    offers: list[Item] = Field(min_length=1, max_length=100)


def create():
    model = load(Path(os.environ["MODEL_PATH"]), os.environ["MODEL_SHA256"])
    token = os.environ["ML_TOKEN"]
    if len(token) < 24:
        raise ValueError("Недостаточная длина ключа")
    app = FastAPI(title="Procurement · оценка пар", version="1.0")

    @app.get("/ready")
    def ready():
        return {"version": model["version"], "schema": FEATURE_VERSION}

    @app.post("/ml/v1/score-pairs")
    def score(batch: Batch, authorization: str = Header()):
        if not secrets.compare_digest(authorization, "Bearer " + token):
            raise HTTPException(403, "Доступ запрещён")
        if batch.schema_version != FEATURE_VERSION:
            raise HTTPException(409, "Неверная схема")
        reference = batch.reference.model_dump()
        x = np.array([features(reference, item.model_dump()) for item in batch.offers])
        p = predict(model, x)
        pairs = [
            {
                "offer": item.id,
                "score": float(p[i]),
                "strength": item.spec.get("strength"),
                "lexical": float(x[i, 1]),
                "vector": float(x[i, 2]),
            }
            for i, item in enumerate(batch.offers)
        ]
        return {"request_id": batch.request_id, "model_version": model["version"], "pairs": pairs}

    return app
