import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from zoneinfo import ZoneInfo

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import Error
from psycopg_pool import PoolTimeout

from procurement.adapters.auth import Passwords
from procurement.adapters.files import S3, SheetReader
from procurement.adapters.pilot import PilotFiles
from procurement.adapters.ranking import RemoteRanker, relevance, trial_configuration
from procurement.adapters.results import period_workbook
from procurement.adapters.solver import IntegerCart
from procurement.adapters.spreadsheet import WorkbookExport
from procurement.domain.quality import Trial
from procurement.domain.types import Failure
from procurement.repository.base import Database
from procurement.repository.settlement import SettlementRepository
from procurement.runtime import database_url, endpoint
from procurement.runtime import secure as secure_mode
from procurement.service.access import Access
from procurement.service.approval import ApproveScenario
from procurement.service.cabinet import Cabinet
from procurement.service.calculations import Calculations
from procurement.service.carts import CalculateCart
from procurement.service.enrollment import Enrollment
from procurement.service.exchange import Exchange
from procurement.service.imports import Imports
from procurement.service.operations import Operations
from procurement.service.pilot import Pilot
from procurement.service.requests import RequestsService
from procurement.service.reviews import ReviewService
from procurement.service.settlement import Settlement
from procurement.transport.api import Services, router


def assemble(database, objects, ranker, secret: str, trial: Trial | None = None) -> Services:
    zone = ZoneInfo(os.getenv("APP_ZONE", "Europe/Moscow"))
    passwords = Passwords(secret)
    reader = SheetReader()
    return Services(
        Access(database, passwords),
        Enrollment(database, passwords),
        Cabinet(database),
        RequestsService(database),
        Imports(database, objects, reader),
        ReviewService(database, ranker, relevance, trial),
        Calculations(database, CalculateCart(database, IntegerCart())),
        ApproveScenario(database),
        Exchange(database, WorkbookExport()),
        Operations(database),
        Settlement(database),
        Pilot(database, PilotFiles(reader)),
        period_workbook,
        lambda: datetime.now(zone).date(),
    )


def dependencies():
    return Database(database_url(os.environ["DATABASE_URL"]), SettlementRepository), S3(
        endpoint(os.environ["S3_ENDPOINT"]), os.environ["S3_BUCKET"]
    )


def build(database, objects, services: Services, secure: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        database.open()
        try:
            yield
        finally:
            database.close()

    app = FastAPI(
        title="Procurement AI",
        version="1.0",
        lifespan=lifespan,
        docs_url=None if secure else "/docs",
        redoc_url=None,
    )

    @app.exception_handler(Failure)
    async def failure(request: Request, exc: Failure):
        return JSONResponse({"message": str(exc), **exc.details}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        return JSONResponse(
            {
                "message": "Проверьте поля ввода",
                "fields": [list(error["loc"]) for error in exc.errors()],
            },
            status_code=422,
        )

    async def unavailable(request: Request, exc: Exception):
        return JSONResponse(
            {"message": "Зависимость недоступна. Проверьте состояние операции перед повтором"},
            status_code=503,
        )

    for error in (Error, PoolTimeout, BotoCoreError, ClientError):
        app.add_exception_handler(error, unavailable)

    @app.middleware("http")
    async def protection(request: Request, call_next):
        start = monotonic()
        if request.method not in {"GET", "HEAD"} and request.headers.get("X-Procurement") != "1":
            return JSONResponse({"message": "Требуется заголовок X-Procurement"}, status_code=403)
        length = request.headers.get("content-length", "0")
        if (
            "transfer-encoding" in request.headers
            or not length.isascii()
            or not length.isdigit()
            or len(length) > 10
        ):
            return JSONResponse({"message": "Передайте тело с известной длиной"}, status_code=400)
        if int(length) > 17 * 1024 * 1024:
            return JSONResponse({"message": "Слишком большой запрос"}, status_code=413)
        result = await call_next(request)
        result.headers["X-Content-Type-Options"] = "nosniff"
        result.headers["X-Frame-Options"] = "DENY"
        result.headers["Referrer-Policy"] = "no-referrer"
        result.headers["Cache-Control"] = "no-store"
        result.headers["Server-Timing"] = f"app;dur={(monotonic() - start) * 1000:.1f}"
        if request.url.path != "/docs":
            result.headers["Content-Security-Policy"] = (
                "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'"
            )
        return result

    @app.get("/live", response_model=dict[str, str | datetime])
    def live():
        return {"status": "ok", "at": datetime.now(UTC)}

    @app.get("/ready", response_model=dict[str, str], responses={503: {"model": dict[str, str]}})
    def ready():
        with database.pool.connection() as conn:
            conn.execute("SELECT id FROM requests LIMIT 0")
        objects.ready()
        return {"status": "ok"}

    app.include_router(router(services, secure))
    root = Path(os.getenv("WEB_ROOT", "web/dist"))
    if (root / "index.html").is_file():
        app.mount("/", StaticFiles(directory=root, html=True), name="web")
    return app


def create() -> FastAPI:
    database, objects = dependencies()
    trial = trial_configuration(os.getenv("ML_TRIAL", ""), os.getenv("ML_TRIAL_SHA256", ""))
    ranker = RemoteRanker(
        os.getenv("ML_URL", ""), os.getenv("ML_TOKEN", ""), trial.artifact if trial else ""
    )
    secure = secure_mode()
    if ranker.url:
        endpoint(ranker.url)
        if len(ranker.token) < 24:
            raise ValueError("Задайте ключ авторизации ML")
    return build(
        database, objects, assemble(database, objects, ranker, os.environ["MFA_KEY"], trial), secure
    )
