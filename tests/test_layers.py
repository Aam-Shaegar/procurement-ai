import ast
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from procurement.domain.rules import judge
from procurement.domain.types import (
    Actor,
    Allocation,
    Failure,
    Money,
    Phase,
    Policy,
    Role,
    Scenario,
    Verdict,
)
from procurement.service.approval import ApproveScenario
from procurement.service.carts import CalculateCart
from procurement.service.ports import ApprovalCommand, Calculation, Snapshot
from procurement.transport.commands import CalculateInput
from tests.test_domain import BUYER, LINE, REQUEST, TODAY, A, C

DENY = {
    "domain": {
        "fastapi",
        "httpx",
        "numpy",
        "psycopg",
        "boto3",
        "pydantic",
        "service",
        "transport",
        "repository",
        "adapters",
        "ml",
    },
    "service": {"fastapi", "httpx", "psycopg", "boto3", "transport", "repository", "adapters", "ml"},
    "transport": {"psycopg", "boto3", "repository", "adapters", "ml", "scipy"},
    "repository": {"fastapi", "transport", "adapters", "ml"},
    "adapters": {"fastapi", "transport", "repository"},
}


def violations(layer, code):
    names = set()
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.update(alias.name.split("."))
        if isinstance(node, ast.ImportFrom):
            names.update((node.module or "").split("."))
            if node.module == "procurement" or node.level:
                names.update(a.name for a in node.names)
    return DENY[layer] & names


def test_architecture():
    assert violations("domain", "from fastapi import Request") == {"fastapi"}
    assert violations("service", "from procurement import repository") == {"repository"}
    for layer in DENY:
        for path in (Path("procurement") / layer).rglob("*.py"):
            assert not violations(layer, path.read_text()), path


class Memory:
    snapshot = Snapshot(REQUEST, Phase.REVIEW, None, {}, "C4")
    active = False
    saves = 0

    @contextmanager
    def transaction(self, org):
        assert org == "org"
        assert not self.active
        self.active = True
        try:
            yield self
        finally:
            self.active = False

    def check_actor(self, actor):
        assert self.active and actor.org == "org"

    def load_revision(self, request_id, revision, lock=False):
        assert (request_id, revision) == ("17", 4)
        return self.snapshot

    def for_snapshot(self, snapshot):
        return tuple(judge(LINE, o, Verdict.EXACT) for o in (A, C))

    def solve(self, revision, pairs, policy, reasons):
        assert not self.active and len(pairs) == 1
        offer = pairs[0].offer
        packs = offer.required(LINE.quantity)
        amount = offer.cost(packs)
        row = Allocation(
            LINE.code,
            offer.id,
            offer.supplier,
            offer.sku,
            packs,
            offer.pieces(packs),
            amount.amount,
            offer.freight.amount,
            offer.arrival,
        )
        return Scenario("optimal", (row,), amount + offer.freight, 0, Decimal(0), {}, reasons)

    def save_scenario(self, actor, command, result, *, attempt=None):
        assert self.active
        self.result = result
        self.policy = command.policy

    def scenario(self, request_id, revision, key):
        return self.policy, self.result

    def save(self, actor, request_id, decision, phase):
        self.saves += 1
        self.snapshot = replace(self.snapshot, phase=phase)


def test_service_and_transport():
    db = Memory()
    service = CalculateCart(db, db)
    direct = service.execute(BUYER, Calculation("17", 4, Policy(), "S8"), TODAY)
    wire = {"request_id": "17", "revision": 4, "policy": {"tolerance": 5}, "key": "S8"}
    via = service.execute(BUYER, CalculateInput.model_validate(wire).command(), TODAY)
    assert direct == via
    assert via.total == Money(Decimal(10800))
    assert "5.8" in via.reasons["M8 / C1"]
    with pytest.raises(ValidationError):
        CalculateInput.model_validate({**wire, "revision": 0})


def test_separated_and_repeated():
    db = Memory()
    CalculateCart(db, db).execute(BUYER, Calculation("17", 4, Policy(), "S8"), TODAY)
    db.snapshot = replace(db.snapshot, phase=Phase.PENDING, selected="S8")
    service = ApproveScenario(db)
    manager = Actor("org", "lead", frozenset({Role.MANAGER}), Decimal(10800), mfa=True)
    command = ApprovalCommand("17", 4, "S8", "Проверено", True)
    for denied in [
        replace(manager, user="buyer"),
        replace(manager, limit=Decimal(10799)),
        replace(manager, mfa=False),
        replace(manager, category="other"),
    ]:
        for approve in (True, False):
            with pytest.raises(Failure) as denied_result:
                service.execute(denied, replace(command, approve=approve), TODAY)
            assert denied_result.value.status == 403
        assert db.saves == 0
    for _ in range(2):
        assert service.execute(manager, command, TODAY) == Phase.APPROVED
    with pytest.raises(Failure, match="лимит"):
        service.execute(replace(manager, limit=Decimal(5)), command, TODAY)
    assert db.saves == 1
