from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from procurement.domain.types import (
    Actor,
    Approval,
    Draft,
    Line,
    Offer,
    Pair,
    Phase,
    Policy,
    Receipt,
    Revision,
    Scenario,
)


@dataclass(frozen=True)
class Snapshot:
    revision: Revision
    phase: Phase
    selected: str | None
    batches: dict[str, str]
    catalog: str
    separate: bool = True
    submitter: str | None = None


@dataclass(frozen=True)
class Calculation:
    request_id: str
    revision: int
    policy: Policy
    key: str


@dataclass(frozen=True)
class ApprovalCommand:
    request_id: str
    revision: int
    scenario: str
    comment: str
    approve: bool


class RequestRepository(Protocol):
    def load_revision(self, request_id: str, revision: int, lock: bool = False) -> Snapshot: ...
    def check_actor(self, actor: Actor) -> None: ...


class OfferRepository(Protocol):
    def for_snapshot(self, snapshot: Snapshot) -> tuple[Pair, ...]: ...


class DecisionRepository(Protocol):
    def save_scenario(
        self, actor: Actor, command: Calculation, result: Scenario, *, attempt: int | None = None
    ) -> None: ...
    def scenario(self, request_id: str, revision: int, key: str) -> tuple[Policy, Scenario]: ...
    def save(self, actor: Actor, request_id: str, decision: Approval, phase: Phase) -> None: ...


class Procurement(RequestRepository, OfferRepository, DecisionRepository, Protocol):
    pass


class Transactions(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[Procurement]: ...


class CartSolver(Protocol):
    def solve(
        self, revision: Revision, pairs: tuple[Pair, ...], policy: Policy, reasons: dict[str, str]
    ) -> Scenario: ...


class PairRanker(Protocol):
    def score(self, line: Line, offers: list[Offer]) -> tuple[str, dict[str, float]]: ...


class OrderGateway(Protocol):
    def lookup(self, key: str) -> Receipt | None: ...
    def submit(self, draft: Draft) -> Receipt: ...


class ObjectStore(Protocol):
    def put(self, org: str, key: str, data: bytes) -> None: ...
    def get(self, org: str, key: str) -> bytes: ...
    def delete(self, org: str, key: str) -> None: ...


class Calculate(Protocol):
    def execute(
        self, actor: Actor, command: Calculation, today: date, *, attempt: int | None = None
    ) -> Scenario: ...


class Approve(Protocol):
    def execute(self, actor: Actor, command: ApprovalCommand, today: date) -> Phase: ...
