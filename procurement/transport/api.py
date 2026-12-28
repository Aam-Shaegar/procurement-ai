from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyCookie, HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BeforeValidator, Field, SecretStr, field_validator
from pydantic_core import to_jsonable_python

from procurement.domain.catalog import Assortment, Category
from procurement.domain.company import Preferences, Supplier
from procurement.domain.imports import ImportCommand, Layout, Terms
from procurement.domain.pilot import PilotReport
from procurement.domain.reporting import PeriodReport
from procurement.domain.settlement import Acceptance, Arrival
from procurement.domain.types import Actor, Failure, Money, Policy, Receipt, Revision, Role, Warehouse
from procurement.service.access import Access, ChangeCredentials, digest
from procurement.service.cabinet import Cabinet
from procurement.service.calculations import Calculations
from procurement.service.enrollment import CompanyInput, Enrollment
from procurement.service.exchange import Exchange
from procurement.service.imports import Imports
from procurement.service.operations import Operations
from procurement.service.pilot import MAX_FILE, Pilot
from procurement.service.ports import Approve
from procurement.service.requests import RequestsService
from procurement.service.reviews import Review, ReviewService
from procurement.service.settlement import Settlement
from procurement.transport import responses as view
from procurement.transport.commands import ApprovalInput, CalculateInput, Input, Key, Note, Version

COOKIE = "procurement_session"
CHANGE = {
    "parameters": [
        {
            "in": "header",
            "name": "X-Procurement",
            "required": True,
            "schema": {"type": "string", "const": "1"},
        }
    ]
}
WORKBOOK: dict[int | str, dict[str, Any]] = {
    200: {
        "content": {
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
                "schema": {"type": "string", "format": "binary"}
            }
        }
    }
}
ERRORS: dict[int | str, dict[str, Any]] = {
    code: {"model": view.Problem, "description": description}
    for code, description in {
        400: "Проверьте размер и формат тела",
        401: "Требуется новый вход",
        403: "Нет прав или защитного заголовка",
        404: "Объект не найден",
        409: "Проверьте изменения и актуальность версии",
        413: "Слишком большой запрос",
        422: "Проверьте условия и поля ввода",
        429: "Достигнут лимит запросов",
        503: "Проверьте состояние операции перед повтором",
    }.items()
}
Short = Annotated[str, Field(min_length=1, max_length=96)]
CategoryId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


def layout_types(value):
    if isinstance(value, dict):
        mapping = value.get("mapping")
        if (
            type(value.get("header")) is not int
            or not isinstance(mapping, dict)
            or any(type(index) is not int for index in mapping.values())
        ):
            raise ValueError("Для шапки и столбцов нужны целые номера")
    return value


FileLayout = Annotated[Layout, BeforeValidator(layout_types)]


class Login(Input):
    org: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    login: Key
    password: SecretStr = Field(max_length=256)
    otp: str = Field(pattern=r"^[0-9]{6}$")


class Member(Input):
    login: Key
    roles: frozenset[Role] = Field(min_length=1)
    limit: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    category: CategoryId = "fasteners"
    enabled: bool = Field(True, strict=True)

    @field_validator("login")
    @classmethod
    def accessible_login(cls, login: str) -> str:
        if login in {".", ".."}:
            raise ValueError("Логин не может быть точкой или двумя точками")
        return login

    def member(self, org: str) -> Actor:
        return Actor(org, self.login, self.roles, self.limit, self.category)


class NewPassword(Input):
    password: SecretStr = Field(min_length=14, max_length=256)


class EnrollmentCode(Input):
    code: SecretStr = Field(min_length=1, max_length=108)


class RecoveryInput(Input):
    ticket: str = Field(pattern=r"^[\w.-]{3,80}$")
    identity_checked: Literal[True]

    @field_validator("identity_checked", mode="before")
    @classmethod
    def confirmed(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Подтвердите проверку личности")
        return True


class SecurityInput(Input):
    current: SecretStr = Field(min_length=1, max_length=256)
    otp: str = Field(pattern=r"^[0-9]{6}$")
    password: SecretStr | None = Field(default=None, min_length=14, max_length=256)
    proof: SecretStr | None = Field(default=None, min_length=1, max_length=1024)
    new_otp: str | None = Field(default=None, pattern=r"^[0-9]{6}$")


class InitialCompany(Input):
    name: Short
    warehouse: Short
    division: Short
    purchase: bool = Field(False, strict=True)


class Complete(EnrollmentCode, NewPassword):
    proof: SecretStr = Field(min_length=1, max_length=1024)
    otp: str = Field(pattern=r"^[0-9]{6}$")
    company: InitialCompany | None = None


class Invite(Member, NewPassword):
    pass


class Rules(Input):
    config_version: int | None = Field(None, gt=0, strict=True)
    quota: int = Field(ge=0, le=100_000_000, strict=True)
    separate: bool = Field(strict=True)
    warehouse: Warehouse | None = None


class LocationInput(Input):
    config_version: int = Field(gt=0, strict=True)
    warehouse: Warehouse
    active: bool = Field(strict=True)
    preferred: bool = Field(strict=True)
    create: bool = Field(False, strict=True)


class SupplierInput(Input):
    name: Short
    freight: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    included: bool = Field(True, strict=True)
    vat: int = Field(0, ge=0, le=100, strict=True)
    currency: Literal["RUB", "USD", "EUR", "CNY"] = "RUB"
    order_min: Decimal = Field(Decimal(0), ge=0, max_digits=15, decimal_places=2)


class CalculationDefaults(Input):
    tolerance: int = Field(ge=0, le=100, strict=True)
    split: bool = Field(strict=True)
    penalty: Decimal = Field(ge=0, le=1000000, decimal_places=2)
    objective: Literal["cost", "suppliers", "current"]
    seconds: float = Field(ge=0.001, le=120, strict=True)


class CompanySettings(Input):
    config_version: int = Field(gt=0, strict=True)
    name: Short
    restricted: bool = Field(strict=True)
    onec: bool = Field(strict=True)
    suppliers: list[SupplierInput] = Field(max_length=500)
    policy: CalculationDefaults

    def preferences(self) -> Preferences:
        return Preferences(
            suppliers=tuple(Supplier(**supplier.model_dump()) for supplier in self.suppliers),
            restricted=self.restricted,
            onec=self.onec,
            policy=Policy(**self.policy.model_dump()),
        )


class CategoryInput(Input):
    code: CategoryId
    name: Short
    unit: str = Field(min_length=1, max_length=24)
    fields: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(min_length=1, max_length=8)


class AssortmentInput(Input):
    config_version: int = Field(strict=True, gt=0)
    active: list[CategoryId] = Field(min_length=1, max_length=101)
    default: CategoryId
    categories: list[CategoryInput] = Field(max_length=100)

    def assortment(self) -> Assortment:
        return Assortment(
            tuple(
                Category(item.code, item.name, item.unit, tuple(item.fields))
                for item in self.categories
            ),
            tuple(self.active),
            self.default,
        )


class NewRequest(Input):
    category: CategoryId = "fasteners"
    pilot_date: date | None = None
    id: Key
    title: Short
    warehouse: Short
    due: date
    suppliers: list[Short] = Field(min_length=1, max_length=50)
    budget: Decimal | None = Field(None, ge=0, max_digits=15, decimal_places=2)
    file_id: Key
    layout: FileLayout


class Quantity(Version):
    code: Short
    quantity: int = Field(gt=0, le=10_000_000, strict=True)


class NewImport(Version):
    file_id: Key
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    layout: FileLayout
    terms: Terms
    accept_changes: bool = Field(False, strict=True)

    @field_validator("terms", mode="before")
    @classmethod
    def tax_types(cls, value):
        if isinstance(value, dict) and (
            type(value.get("vat")) is not int or type(value.get("included")) is not bool
        ):
            raise ValueError("Проверьте ставку НДС и признак включения налога")
        return value


class Match(Version):
    code: Short
    offer: Key | None = None


class Choices(Version):
    choices: list[Review] = Field(min_length=1, max_length=100)


class ArrivalInput(Input):
    code: Short
    offer: Key
    units: int = Field(strict=True, ge=0, le=100_000_000)
    goods: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    delivery: Decimal = Field(ge=0, max_digits=15, decimal_places=2)
    arrived: date


class AcceptanceInput(Input):
    key: Key
    draft: Key
    reference: Short
    previous: int = Field(strict=True, ge=0)
    rows: list[ArrivalInput] = Field(min_length=1, max_length=50000)
    note: str = Field("", max_length=1000)

    def command(self) -> Acceptance:
        return Acceptance(
            self.key,
            self.draft,
            self.reference,
            self.previous,
            tuple(Arrival(**r.model_dump()) for r in self.rows),
            self.note,
        )


class FileReceipt(Input):
    key: Key
    number: str = Field(min_length=1, max_length=80)


class Export(Version):
    channel: Literal["onec", "file"] = "onec"
    scenario: Key
    key: Key


class Acknowledgement(Input):
    key: Key
    number: str = Field("", max_length=80)
    posted: bool = Field(False, strict=True)
    error: str = Field("", max_length=500)


class Submit(Version):
    scenario: Key
    comment: Note


@dataclass(frozen=True)
class Services:
    access: Access
    enrollment: Enrollment
    cabinet: Cabinet
    requests: RequestsService
    imports: Imports
    reviews: ReviewService
    calculations: Calculations
    approval: Approve
    exchange: Exchange
    operations: Operations
    settlement: Settlement
    pilot: Pilot
    workbook: Callable[[PeriodReport], bytes]
    today: Callable[[], date]


def response(data, code: int = 200) -> JSONResponse:
    return JSONResponse(to_jsonable_python(data), status_code=code)


def workbook(data: bytes, name: str) -> Response:
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={name}.xlsx"},
    )


def cabinet_id(token: str) -> str:
    return digest("cabinet/" + token)


def check_tab(request: Request, token: str) -> None:
    expected = request.headers.get("X-Cabinet")
    if expected is not None and expected != cabinet_id(token):
        raise Failure("В другой вкладке изменился сеанс. Обновите страницу", 401)


def session_check(access: Access):
    cookie = APIKeyCookie(name=COOKIE, auto_error=False)

    def actor(request: Request, token: Annotated[str | None, Depends(cookie)]) -> Actor:
        check_tab(request, token or "")
        return access.session(token or "")

    return actor


def router(services: Services, secure: bool) -> APIRouter:
    api = APIRouter(prefix="/v1", responses=ERRORS)
    principal = session_check(services.access)
    Signed = Annotated[Actor, Depends(principal)]

    def authenticated(token: str):
        out = response({"authenticated": True}, 201)
        out.headers["X-Cabinet"] = cabinet_id(token)
        out.set_cookie(
            COOKIE, token, max_age=28800, secure=secure, httponly=True, samesite="strict", path="/"
        )
        return out

    @api.post("/enrollments/prepare", response_model=view.Connection, openapi_extra=CHANGE)
    def prepare(data: EnrollmentCode):
        return response(services.enrollment.prepare(data.code.get_secret_value()))

    @api.post(
        "/enrollments/complete", status_code=201, response_model=dict[str, bool], openapi_extra=CHANGE
    )
    def complete(data: Complete):
        token = services.enrollment.complete(
            data.code.get_secret_value(),
            data.proof.get_secret_value(),
            data.password.get_secret_value(),
            data.otp,
            CompanyInput(**data.company.model_dump()) if data.company else None,
        )
        return authenticated(token)

    @api.post(
        "/settings/invitations", status_code=201, response_model=view.Invitation, openapi_extra=CHANGE
    )
    def offer_access(data: Member, actor: Signed):
        if not data.enabled:
            raise Failure("Для приглашения разрешите вход")
        return response(services.enrollment.invite(actor, data.member(actor.org)), 201)

    @api.post(
        "/settings/members/{login}/recovery",
        status_code=201,
        response_model=view.Invitation,
        openapi_extra=CHANGE,
    )
    def recover(actor: Signed, login: Key, data: RecoveryInput):
        return response(services.enrollment.recover(actor, login, data.ticket), 201)

    @api.delete("/settings/invitations/{login}", status_code=204, openapi_extra=CHANGE)
    def withdraw(login: Key, actor: Signed):
        services.enrollment.withdraw(actor, login)
        return Response(status_code=204)

    @api.post("/sessions", status_code=201, response_model=dict[str, bool], openapi_extra=CHANGE)
    def login(data: Login, request: Request):
        token = services.access.login(
            data.org,
            data.login,
            data.password.get_secret_value(),
            data.otp,
            request.client.host if request.client else "local",
        )
        return authenticated(token)

    @api.delete("/sessions", status_code=204, openapi_extra=CHANGE)
    def logout(request: Request):
        check_tab(request, request.cookies.get(COOKIE, ""))
        services.access.logout(request.cookies.get(COOKIE, ""))
        out = Response(status_code=204)
        out.delete_cookie(COOKIE, path="/", secure=secure, httponly=True, samesite="strict")
        return out

    @api.post("/me/factor", response_model=view.Factor, openapi_extra=CHANGE)
    def new_factor(actor: Signed, request: Request):
        return response(services.access.prepare_factor(actor, request.cookies[COOKIE]))

    @api.post("/me/security", status_code=201, response_model=dict[str, bool], openapi_extra=CHANGE)
    def change_security(actor: Signed, request: Request, data: SecurityInput):
        token = services.access.change_credentials(
            actor,
            request.cookies[COOKIE],
            ChangeCredentials(
                data.current.get_secret_value(),
                data.otp,
                data.password.get_secret_value() if data.password else None,
                data.proof.get_secret_value() if data.proof else None,
                data.new_otp,
            ),
        )
        return authenticated(token)

    @api.get("/me", response_model=view.Profile)
    def profile(actor: Signed, request: Request):
        out = response(services.cabinet.profile(actor))
        out.headers["X-Cabinet"] = cabinet_id(request.cookies[COOKIE])
        return out

    @api.get("/analytics", response_model=view.Analytics)
    def analytics(actor: Signed):
        return response(services.settlement.analytics(actor))

    @api.get("/analytics/period", response_model=PeriodReport)
    def period(actor: Signed, start: date | None = None, end: date | None = None):
        return response(services.settlement.period(actor, services.today(), start, end))

    @api.get("/analytics/period.xlsx", response_class=Response, responses=WORKBOOK)
    def period_xlsx(actor: Signed, start: date | None = None, end: date | None = None):
        report = services.settlement.period(actor, services.today(), start, end)
        return workbook(services.workbook(report), f"procurement-{report.start}-{report.end}")

    @api.get("/analytics/pilot.xlsx", response_class=Response, responses=WORKBOOK)
    def pilot_template(actor: Signed):
        return workbook(services.pilot.template(actor), "measurements")

    @api.post("/analytics/pilot", response_model=PilotReport, openapi_extra=CHANGE)
    def pilot(actor: Signed, file: UploadFile):
        return response(
            services.pilot.evaluate(
                actor, file.filename or "", file.file.read(MAX_FILE + 1), services.today()
            )
        )

    @api.post(
        "/analytics/pilot.xlsx", response_class=Response, responses=WORKBOOK, openapi_extra=CHANGE
    )
    def pilot_export(actor: Signed, file: UploadFile):
        data = services.pilot.export(
            actor, file.filename or "", file.file.read(MAX_FILE + 1), services.today()
        )
        return workbook(data, "pilot")

    @api.get("/acceptances", response_model=view.SettlementView)
    def report_arrivals(actor: Signed, request_id: Key):
        return response({**services.settlement.view(actor, request_id), "today": services.today()})

    @api.post("/acceptances", response_model=view.SettlementView, openapi_extra=CHANGE)
    def record_arrival(data: AcceptanceInput, actor: Signed):
        return response(services.settlement.record(actor, data.command(), services.today()))

    @api.get("/billing", response_model=view.Billing)
    def billing(actor: Signed):
        return response(services.operations.billing(actor))

    @api.get("/notices", response_model=view.Inbox)
    def inbox(actor: Signed):
        return response(services.operations.inbox(actor))

    @api.post("/notices/{through}", response_model=view.Inbox, openapi_extra=CHANGE)
    def mark(actor: Signed, through: int):
        return response(services.operations.inbox(actor, through))

    @api.get("/health", response_model=view.Health)
    def health(actor: Signed):
        return response(services.operations.health(actor))

    @api.get("/settings", response_model=view.Settings)
    def settings(actor: Signed):
        return response(services.access.settings(actor))

    @api.post("/settings/members", status_code=201, response_model=dict[str, str], openapi_extra=CHANGE)
    def invite(data: Invite, actor: Signed):
        seed = services.access.invite(
            actor, data.member(actor.org), data.password.get_secret_value(), data.enabled
        )
        return response({"totp_seed": seed}, 201)

    @api.post(
        "/settings/members/{login}/credentials",
        status_code=201,
        response_model=dict[str, str],
        openapi_extra=CHANGE,
    )
    def rotate(login: Key, data: NewPassword, actor: Signed):
        seed = services.access.rotate(actor, login, data.password.get_secret_value())
        return response({"totp_seed": seed}, 201)

    @api.put("/settings/members", status_code=204, openapi_extra=CHANGE)
    def update(data: Member, actor: Signed):
        services.access.update(actor, data.member(actor.org), data.enabled)
        return Response(status_code=204)

    @api.put("/settings", status_code=204, openapi_extra=CHANGE)
    def configure(data: Rules, actor: Signed):
        services.access.configure(actor, data.separate, data.quota, data.warehouse, data.config_version)
        return Response(status_code=204)

    @api.put("/settings/warehouse", status_code=204, openapi_extra=CHANGE)
    def location(data: LocationInput, actor: Signed):
        services.access.warehouse(
            actor, data.config_version, data.warehouse, data.active, data.preferred, data.create
        )
        return Response(status_code=204)

    @api.put("/settings/company", status_code=204, openapi_extra=CHANGE)
    def preferences(data: CompanySettings, actor: Signed):
        services.access.company(actor, data.config_version, data.name, data.preferences())
        return Response(status_code=204)

    @api.put("/settings/assortment", status_code=204, openapi_extra=CHANGE)
    def assortment(data: AssortmentInput, actor: Signed):
        services.access.assortment(actor, data.config_version, data.assortment())
        return Response(status_code=204)

    @api.get("/requests", response_model=list[view.QueueEntry])
    def requests(
        actor: Signed, warehouse: str = "", phase: str = "", search: str = "", offset: Offset = 0
    ):
        return response(services.cabinet.queue(actor, warehouse, phase, search, offset))

    @api.post("/requests", status_code=201, response_model=view.Creation, openapi_extra=CHANGE)
    def create(data: NewRequest, actor: Signed):
        definition = services.imports.definition(actor, data.category)
        lines = services.imports.demand(actor, data.file_id, data.layout, definition)
        request = Revision(
            data.id,
            1,
            data.warehouse,
            data.due,
            actor.user,
            lines,
            tuple(data.suppliers),
            Money(data.budget) if data.budget is not None else None,
            category=data.category,
            definition=definition,
            pilot_date=data.pilot_date,
        )
        services.requests.create(actor, request, data.title)
        return response({"id": data.id, "revision": 1}, 201)

    @api.get("/requests/{request_id}", response_model=view.Workspace)
    def workspace(request_id: Key, actor: Signed):
        return response(services.cabinet.workspace(actor, request_id))

    @api.get("/requests/{request_id}/comparison.xlsx", response_class=Response, responses=WORKBOOK)
    def comparison(
        request_id: Key, revision: Annotated[int, Query(gt=0)], scenario: Key, actor: Signed
    ):
        data = services.exchange.comparison(actor, request_id, revision, scenario)
        return workbook(data, "comparison")

    @api.get("/requests/{request_id}/measurements.xlsx", response_class=Response, responses=WORKBOOK)
    def measurements(
        request_id: Key, revision: Annotated[int, Query(gt=0)], scenario: Key, actor: Signed
    ):
        data = services.exchange.comparison(actor, request_id, revision, scenario, measurements=True)
        return workbook(data, "measurements")

    @api.patch("/requests", response_model=dict[str, int], openapi_extra=CHANGE)
    def quantity(data: Quantity, actor: Signed):
        revision = services.requests.quantity(
            actor, data.request_id, data.revision, data.code, data.quantity
        )
        return response({"revision": revision})

    @api.get("/requests/{request_id}/matrix", response_model=view.Matrix)
    def matrix(
        request_id: Key,
        actor: Signed,
        revision: int,
        search: str = "",
        scope: Literal["all", "review", "uncovered", "missing", "covered", "expired"] = "all",
        order: Literal["line", "name", "quantity", "offers"] = "line",
        offset: Offset = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ):
        return response(
            services.cabinet.matrix(actor, request_id, revision, search, scope, order, offset, limit)
        )

    @api.post("/files", status_code=201, response_model=view.Upload, openapi_extra=CHANGE)
    def upload(
        file: UploadFile, actor: Signed, category: CategoryId = "fasteners", demand: bool = False
    ):
        return response(
            services.imports.upload(
                actor, file.filename or "", file.file.read(16 * 1024 * 1024 + 1), category, demand
            ),
            201,
        )

    @api.get("/files/{file_id}", response_model=view.Upload)
    def metadata(file_id: Key, actor: Signed, category: CategoryId = "fasteners", demand: bool = False):
        return response(services.imports.metadata(actor, file_id, category, demand))

    @api.get("/templates", response_model=view.Template | None)
    def template(supplier: Short, actor: Signed, category: CategoryId = "fasteners"):
        return response(services.cabinet.template(actor, supplier, category))

    @api.get("/templates.xlsx", response_class=Response, responses=WORKBOOK)
    def template_xlsx(
        actor: Signed,
        category: CategoryId = "fasteners",
        demand: bool = False,
        request_id: Key | None = None,
        revision: Annotated[int | None, Query(gt=0)] = None,
    ):
        payload = services.exchange.template(actor, category, demand, request_id, revision)
        return workbook(payload, "demand" if demand else "price")

    @api.post("/imports", status_code=202, response_model=view.Ticket, openapi_extra=CHANGE)
    def submit_import(data: NewImport, actor: Signed):
        key = services.imports.enqueue(
            actor,
            ImportCommand(
                data.request_id,
                data.revision,
                data.file_id,
                data.digest,
                data.layout,
                data.terms,
                data.accept_changes,
            ),
        )
        return response({"job": key, "report": f"/v1/jobs/{key}"}, 202)

    @api.get("/jobs", response_model=list[view.Job])
    def jobs(actor: Signed):
        return response(services.cabinet.jobs(actor))

    @api.get("/jobs/{key}", response_model=view.Job)
    def report(key: Key, actor: Signed, offset: Offset = 0):
        return response(services.calculations.report(actor, key, offset))

    @api.post("/jobs/{key}/{action}", status_code=204, openapi_extra=CHANGE)
    def change_job(key: Key, action: Literal["retry", "cancel"], actor: Signed):
        services.calculations.manage(actor, key, action)
        return Response(status_code=204)

    @api.post("/matches", response_model=view.Suggestions, openapi_extra=CHANGE)
    def matches(data: Match, actor: Signed):
        return response(
            services.reviews.match(actor, data.request_id, data.revision, data.code, data.offer)
        )

    @api.post("/reviews", response_model=dict[str, int], openapi_extra=CHANGE)
    def reviews(data: Choices, actor: Signed):
        return response(
            {"revision": services.reviews.review(actor, data.request_id, data.revision, data.choices)}
        )

    @api.post("/scenarios", status_code=202, response_model=view.Ticket, openapi_extra=CHANGE)
    def calculate(data: CalculateInput, actor: Signed):
        key = services.calculations.enqueue(actor, data.command())
        return response({"job": key, "report": f"/v1/jobs/{key}"}, 202)

    @api.post("/submissions", response_model=dict[str, str], openapi_extra=CHANGE)
    def submit(data: Submit, actor: Signed):
        return response(
            {
                "phase": services.requests.submit(
                    actor, data.request_id, data.revision, data.scenario, data.comment, services.today()
                )
            }
        )

    @api.post("/approvals", response_model=dict[str, str], openapi_extra=CHANGE)
    def approve(data: ApprovalInput, actor: Signed):
        return response({"phase": services.approval.execute(actor, data.command(), services.today())})

    @api.post("/exports", response_model=list[view.DraftStatus], openapi_extra=CHANGE)
    def export(data: Export, actor: Signed):
        return response(
            services.exchange.export(
                actor,
                data.request_id,
                data.revision,
                data.scenario,
                data.key,
                services.today(),
                data.channel,
            )
        )

    @api.get("/exports", response_model=list[view.DraftStatus])
    def status(request_id: Key, actor: Signed):
        return response(services.exchange.status(actor, request_id))

    @api.post("/file-receipts", response_model=view.ReceiptStatus, openapi_extra=CHANGE)
    def record(data: FileReceipt, actor: Signed):
        return response(services.exchange.confirm_file(actor, Receipt(data.key, data.number)))

    @api.get("/orders.xlsx", response_class=Response, responses=WORKBOOK)
    def download(
        request_id: Key, revision: int, scenario: Key, actor: Signed, supplier: Short | None = None
    ):
        payload = services.exchange.download(
            actor, request_id, revision, scenario, services.today(), supplier or ""
        )
        return workbook(payload, "order")

    @api.post(
        "/settings/connectors/{login}",
        status_code=201,
        response_model=dict[str, str],
        openapi_extra=CHANGE,
    )
    def issue(login: Key, actor: Signed):
        return response({"token": services.exchange.token(actor, login)}, 201)

    bearer = HTTPBearer(auto_error=False)

    def connector(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Actor:
        if not credentials:
            raise Failure("Требуется ключ коннектора", 401)
        return services.exchange.authenticate(credentials.credentials)

    Bridge = Annotated[Actor, Depends(connector)]

    @api.get("/connector/drafts", response_model=list[view.Outbound])
    def pending(actor: Bridge):
        return response(services.exchange.pending(actor))

    @api.get("/connector/orders/{key}", response_model=view.Order)
    def external_order(key: Key, actor: Bridge):
        return response(services.settlement.order(actor, key))

    @api.post("/connector/acceptances", response_model=view.Recorded, openapi_extra=CHANGE)
    def external_arrival(data: AcceptanceInput, actor: Bridge):
        services.settlement.record(actor, data.command(), services.today(), True)
        return response({"key": data.key, "version": data.previous + 1})

    @api.post("/connector/receipts", response_model=view.ReceiptStatus, openapi_extra=CHANGE)
    def confirm(data: Acknowledgement, actor: Bridge):
        return response(
            services.exchange.confirm(actor, Receipt(data.key, data.number, data.posted), data.error)
        )

    return api
