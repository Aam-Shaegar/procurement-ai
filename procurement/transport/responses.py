from datetime import date, datetime
from decimal import Decimal
from typing import Literal, NotRequired, TypedDict

from procurement.domain.catalog import Assortment, Category
from procurement.domain.company import Preferences
from procurement.domain.imports import Layout
from procurement.domain.types import (
    Actor,
    Allocation,
    Draft,
    Line,
    Pair,
    Phase,
    Policy,
    Scenario,
    Warehouse,
)


class Problem(TypedDict):
    message: str
    fields: NotRequired[list[list[str | int]]]
    changes: NotRequired[list[dict]]
    current: NotRequired[int | str]


class Ticket(TypedDict):
    job: str
    report: str


class Preview(TypedDict):
    sheet: str
    header: int
    mapping: dict[str, int]
    headers: list[str]
    sample: list[list[str]]


class FileInfo(TypedDict):
    original: str
    digest: str
    length: int
    preview: list[Preview]


class Upload(FileInfo):
    id: str
    creator: str
    created: datetime


class Template(TypedDict):
    version: int
    headers: list[str]
    mapping: dict[str, int]


class Source(TypedDict):
    id: str
    original: list[str]
    headers: list[str]
    layout: Layout
    file: str
    ordinal: int


class Evidence(TypedDict):
    rows: list[Source]
    history: list[dict]
    prices: dict[str, dict]
    rules: str


class Suggestions(TypedDict):
    line: Line
    pairs: list[Pair]
    count: int
    evidence: Evidence
    mode: str
    model: str


class Creation(TypedDict):
    id: str
    revision: int


class Job(TypedDict):
    id: str
    kind: Literal["import", "calculate"]
    state: Literal["queued", "running", "done", "failed", "cancelled"]
    processed: int
    errors: int
    attempt: int
    updated: datetime
    created: NotRequired[datetime]
    result: NotRequired[dict]
    issues: NotRequired[list[dict]]


class Summary(TypedDict):
    total: int
    covered: int
    remaining: int
    disputed: int
    missing_price: int
    expired: int


class Header(TypedDict):
    id: str
    pilot_date: NotRequired[date | None]
    warehouse_name: NotRequired[str | None]
    warehouse_division: NotRequired[str | None]
    category: NotRequired[str]
    definition: NotRequired[Category | None]
    title: str
    author: str
    warehouse: str
    phase: Phase
    number: int
    updated: datetime
    due: date
    batches: dict[str, str]
    catalog: str


class QueueEntry(Header, Summary):
    unread: bool


class RevisionInfo(Header):
    company_name: NotRequired[str | None]
    suppliers: list[str]
    budget: Decimal | None
    selected: str | None


class Row(TypedDict):
    ordinal: int
    code: str
    body: Line
    pairs: list[Pair]
    covered: bool
    disputed: bool
    missing_price: bool
    expired: int


class Matrix(TypedDict):
    count: int
    rows: list[Row]


class CalculationInfo(TypedDict):
    active: bool
    baseline: Decimal | None
    reference_scenario: str | None
    id: str
    revision: int
    policy: Policy
    body: Scenario
    creator: str
    created: datetime


class Workspace(TypedDict):
    request: RevisionInfo
    summary: Summary
    attachments: list[FileInfo]
    jobs: list[Job]
    scenarios: list[CalculationInfo]
    decisions: list[dict]
    history: list[dict]


class DraftStatus(TypedDict):
    id: str
    supplier: str
    state: Literal["pending", "received", "posted", "failed"]
    number: str | None
    issue: str | None
    updated: datetime
    export_id: str
    scenario: str
    revision: int
    channel: Literal["file", "onec"]


class Outbound(TypedDict):
    key: str
    scenario: str
    revision: int
    supplier: str
    warehouse: str
    rows: list[Allocation]
    request_id: str
    organization: str
    schema_version: Literal[1]
    currency: Literal["RUB"]
    reconcile_only: bool


class Order(TypedDict):
    organization: str
    schema_version: Literal[1]
    draft: Draft
    number: NotRequired[str]
    version: int


class ReceiptStatus(TypedDict):
    state: Literal["received", "posted", "failed"]
    number: str | None


class Recorded(TypedDict):
    key: str
    version: int


class Totals(TypedDict):
    complete: bool
    comparable: bool
    planned: Decimal
    baseline: Decimal | None
    actual: Decimal
    missing: int
    excess: int
    late: int
    deviation: Decimal | None
    savings: Decimal | None


class SettlementView(TypedDict):
    id: str
    request_id: str
    scenario: str
    planned: Decimal
    baseline: Decimal | None
    reference_scenario: str | None
    suppliers: list[dict]
    history: list[dict]
    totals: Totals
    today: NotRequired[date]


class Locations(TypedDict):
    warehouses: list[Warehouse]
    default_warehouse: NotRequired[str | None]
    archived_warehouses: NotRequired[list[Warehouse]]


class Profile(Locations):
    assortment: NotRequired[Assortment]
    actor: Actor
    name: str
    config_version: NotRequired[int]
    preferences: NotRequired[Preferences]
    rules: str


class Settings(Locations):
    assortment: NotRequired[Assortment]
    organization: dict
    preferences: NotRequired[Preferences]
    invitations: NotRequired[list[dict]]
    members: list[dict]


class Invitation(TypedDict):
    code: str
    expires: datetime


class Factor(TypedDict):
    proof: str
    uri: str
    seed: str


class Connection(Factor):
    org: str
    login: str
    company: bool
    recovery: NotRequired[bool]
    roles: list[str]
    expires: datetime


class Inbox(TypedDict):
    items: list[dict]
    unread: int


class Health(TypedDict):
    queued: int
    running: int
    abandoned: int
    failed: int
    age: int
    solver_p95: float
    processed: int
    errors: int
    backlog: int
    reconciliation: int
    last_receipt: datetime | None
    last_contact: datetime | None
    last_prediction: datetime | None
    model_failures: int
    predictions: int
    object_bytes: int


class Analytics(TypedDict):
    by_unit: NotRequired[dict[str, dict[str, int]]]
    completed: int
    comparable: int
    realized: Decimal | None
    actual: Decimal
    missing: int
    excess: int
    late: int
    currency: Literal["RUB"]
    manual_ratio: float | None
    correction_ratio: float | None


class Billing(TypedDict):
    name: str
    period: date
    currency: Literal["RUB"]
    amount: Decimal
    monthly: Decimal
    setup: Decimal
    allowance: int | None
    quota: int
    capacity: int
    used: int
    entries: list[dict]
    months: list[dict]
