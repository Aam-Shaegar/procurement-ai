from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from procurement.domain.rules import exclusion, judge, move
from procurement.domain.types import (
    Actor,
    Failure,
    Line,
    Money,
    Offer,
    Phase,
    Revision,
    Role,
    Specification,
    Verdict,
)

TODAY = date.today() + timedelta(days=14)
SPEC = Specification("болт", 8, 40, "8.8")
LINE = Line("M8", "Болт М8×40", 1200, SPEC)
REQUEST = Revision("17", 4, "Центр", TODAY, "buyer", (LINE,), ("А", "Б", "В"))
A = Offer(
    "A1", "А", "A-88", "Болт М8×40", SPEC, "Центр", TODAY, TODAY, 100, Money(D(750)), Money(D(1800)), 20
)
B = replace(A, id="B1", supplier="Б", sku="B-88", pack=250, price=Money(D(2000)), freight=Money(D(0)))
C = replace(
    A,
    id="C1",
    supplier="В",
    sku="C-58",
    spec=replace(SPEC, strength="5.8"),
    pack=1,
    price=Money(D(6)),
    stock=5000,
)
BUYER = Actor("org", "buyer", frozenset({Role.BUYER}))


def test_units_and_rounding():
    assert A.required(1200) == 12
    assert A.cost(12) + A.freight == Money(D(10800))
    assert B.pieces(B.required(1200)) == 1250
    assert [B.required(i) for i in (1, 250, 251)] == [1, 1, 2]
    assert replace(A, minimum=5, step=3).required(1) == 6
    assert replace(A, price=Money(D("0.05")), included=False, vat=10).cost(3).amount == D("0.17")
    with pytest.raises(Failure):
        replace(A, pack=0)
    with pytest.raises(Failure):
        A.cost(1) + Money(D(1), "EUR")
    with pytest.raises(Failure):
        replace(LINE, unit="уп")
    with pytest.raises(Failure):
        A.pieces(D("1.5"))


def test_critical_fields():
    assert judge(LINE, C, Verdict.EXACT, "model", 0.999).verdict == Verdict.REJECT
    assert (
        judge(LINE, replace(A, spec=replace(SPEC, strength=None)), Verdict.EXACT).verdict
        == Verdict.REVIEW
    )
    plated = replace(LINE, spec=replace(SPEC, coating="цинк"))
    candidate = replace(A, spec=replace(SPEC, coating="никель"))
    assert judge(plated, candidate, Verdict.EXACT).verdict == Verdict.REVIEW
    assert judge(plated, candidate, Verdict.ANALOG).verdict == Verdict.ANALOG
    assert judge(plated, candidate, None).verdict == Verdict.REVIEW


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"valid": TODAY - timedelta(days=1)}, "просрочена"),
        ({"arrival": TODAY + timedelta(days=1)}, "срок"),
        ({"warehouse": "Запад"}, "склад"),
        ({"price": Money(D(1), "USD"), "freight": None}, "Валюта"),
        ({"price": None}, "Нет цены"),
    ],
)
def test_eligibility(change, reason):
    assert reason in exclusion(REQUEST, LINE, judge(LINE, replace(A, **change), Verdict.EXACT), TODAY)


def test_transition():
    state = Phase.REVIEW
    assert move(state, Phase.READY, BUYER) == Phase.READY
    with pytest.raises(Failure):
        move(state, Phase.SENT, BUYER)
    with pytest.raises(Failure):
        move(Phase.PENDING, Phase.APPROVED, BUYER)
    assert state == Phase.REVIEW


@pytest.mark.parametrize("minimum", ["1e100", "10000000000000", "0.001", "-0.01", "NaN", "Infinity"])
def test_supplier_minimum_has_money_precision_and_range(minimum):
    from procurement.domain.imports import Terms

    with pytest.raises(Failure):
        Terms("А", TODAY, TODAY, A.freight, True, 10, order_min=D(minimum))
    with pytest.raises(Failure):
        replace(A, order_min=D(minimum))


def test_decimal_bounds_and_integral_units():
    from procurement.domain.imports import Terms
    from procurement.domain.types import Policy

    highest = D("9999999999999.99")
    assert Terms("А", TODAY, TODAY, None, False, 0, order_min=highest).order_min == highest
    assert replace(A, order_min=highest).order_min == highest
    for changes in ({"stock": True}, {"vat": False}, {"included": 1}):
        with pytest.raises(Failure):
            replace(A, **changes)
    for quantity in (True, D("2.50")):
        with pytest.raises(Failure):
            A.required(quantity)
    for policy in ({"penalty": D("NaN")}, {"tolerance": True}, {"split": "false"}):
        with pytest.raises(Failure):
            Policy(**policy)
