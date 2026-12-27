import os
import secrets
from pathlib import Path
from typing import Annotated

import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from procurement.ml.ranker import FEATURE_VERSION, FEATURES, features, load, predict


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_max_length=2048, allow_inf_nan=False)


class Properties(Input):
    kind: str = Field(max_length=96)
    diameter: int | None = Field(gt=0)
    length: int | None = Field(gt=0)
    strength: str | None = Field(max_length=96)
    standard: str = Field(default="", max_length=96)
    coating: str = Field(default="", max_length=96)
    pitch: str | None = Field(default=None, pattern=r"^\d+(?:\.\d+)?$", max_length=10)
    version: int = Field(default=1, gt=0)


class Item(Input):
    id: str = Field(min_length=1, max_length=128)
    sku: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=2048)
    spec: Properties


class Batch(Input):
    request_id: str = Field(min_length=1, max_length=128)
    schema_version: str
    reference: Item
    offers: list[Item] = Field(min_length=1, max_length=100)


class Score(Input):
    offer: str
    score: float = Field(ge=0, le=1)
    strength: str | None
    lexical: float = Field(ge=0, le=1)
    vector: float = Field(ge=0, le=1)
    mismatches: list[str]
    uncertain: list[str]


class Prediction(Input):
    request_id: str
    model_version: str
    required_strength: str | None
    artifact: str
    pairs: list[Score]


def create():
    artifact = os.environ["MODEL_SHA256"]
    model = load(Path(os.environ["MODEL_PATH"]), artifact)
    token = os.environ["ML_TOKEN"]
    if len(token) < 24 or not token.isascii():
        raise ValueError("Нужен ключ из 24 и более ASCII-символов")
    app = FastAPI(title="Procurement · оценка пар", version="1.0", docs_url=None, redoc_url=None)
    credential = HTTPBearer(auto_error=False)

    @app.middleware("http")
    async def limit(request: Request, call_next):
        if request.method == "POST":
            supplied = request.headers.get("authorization", "")
            if not secrets.compare_digest(supplied.encode(), ("Bearer " + token).encode()):
                return JSONResponse({"message": "Доступ запрещён"}, status_code=403)
            length = request.headers.get("content-length", "")
            if (
                "transfer-encoding" in request.headers
                or not length.isascii()
                or not length.isdigit()
                or len(length) > 8
                or int(length) > 1024 * 1024
            ):
                return JSONResponse(
                    {"message": "Нужно тело до 1 МиБ с указанной длиной"}, status_code=413
                )
        result = await call_next(request)
        result.headers["Cache-Control"] = "no-store"
        return result

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        return JSONResponse({"message": "Проверьте схему признаков"}, status_code=422)

    @app.get("/ready", response_model=dict[str, str])
    def ready():
        return {"version": model["version"], "schema": FEATURE_VERSION}

    @app.post(
        "/ml/v1/score-pairs",
        response_model=Prediction,
        responses={
            403: {"model": dict[str, str]},
            409: {"model": dict[str, str]},
            413: {"model": dict[str, str]},
            422: {"model": dict[str, str]},
        },
    )
    def score(
        batch: Batch, authorization: Annotated[HTTPAuthorizationCredentials | None, Depends(credential)]
    ):
        if not authorization:
            raise HTTPException(403, "Доступ запрещён")
        if batch.schema_version != FEATURE_VERSION:
            raise HTTPException(409, "Неверная схема")
        if len({item.id for item in batch.offers}) != len(batch.offers):
            raise HTTPException(422, "Повтор идентификатора")
        reference = batch.reference.model_dump()
        x = np.array([features(reference, item.model_dump()) for item in batch.offers])
        p = predict(model, x)
        pairs = []
        for i, item in enumerate(batch.offers):
            values = dict(zip(FEATURES[3:-1], x[i, 3:-1], strict=True))
            pairs.append(
                Score(
                    offer=item.id,
                    score=float(p[i]),
                    strength=item.spec.strength,
                    lexical=float(x[i, 1]),
                    vector=float(x[i, 2]),
                    mismatches=[k for k, v in values.items() if v < 0],
                    uncertain=[
                        k
                        for k, v in values.items()
                        if v == 0
                        and (
                            reference["spec"].get(k) or k in {"kind", "diameter", "length", "strength"}
                        )
                    ],
                )
            )
        return Prediction(
            request_id=batch.request_id,
            model_version=model["version"],
            artifact=artifact,
            pairs=pairs,
            required_strength=batch.reference.spec.strength,
        )

    return app
