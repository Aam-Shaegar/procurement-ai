import itertools
import random
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from procurement.adapters.solver import IntegerCart
from procurement.domain.rules import judge
from procurement.domain.types import Failure, Money, Policy, Verdict
from procurement.domain.verification import verify
from procurement.service.carts import CalculateCart
from procurement.service.ports import Calculation
from tests.test_domain import BUYER, LINE, REQUEST, TODAY, A, B, C
from tests.test_layers import Memory


def pairs(*offers):
    return tuple(judge(LINE, offer, Verdict.EXACT) for offer in offers)


def solve(values, policy=None, request=REQUEST):
    return IntegerCart().solve(request, values, policy or Policy(), {})


def test_pr01_pr02():
    allowed = pairs(A, B)
    result = solve(allowed)
    (row,) = result.rows
    assert (row.supplier, row.packs, result.total.amount, result.extra) == ("Б", 5, 10000, 50)
    assert result.bound == 10000 and result.gap == 0 and result.status == "optimal"
    exact = solve(allowed, Policy(tolerance=0))
    assert exact.rows[0].packs == 12 and exact.total.amount == 10800
    assert "50 шт." in exact.reasons["M8 / B1"]
    assert exact.total.amount - result.total.amount == 800
    assert solve(allowed, Policy(penalty=D(20))).total.amount == 10800
    assert solve(allowed, Policy(objective="current")).total.amount == 10800


def test_pr06():
    class Market(Memory):
        def for_snapshot(self, snapshot):
            return pairs(replace(A, valid=TODAY - timedelta(days=1)), replace(B, freight=None), C)

    result = CalculateCart(Market(), IntegerCart()).execute(
        BUYER, Calculation("17", 4, Policy(), "S8"), TODAY
    )
    assert result.status == "incomplete" and result.bound is None
    assert "просрочена" in result.reasons["M8 / A1"]
    assert "неизвестна" in result.reasons["M8 / B1"]
    assert "5.8" in result.reasons["M8 / C1"]


def test_pr09(monkeypatch):
    from procurement.adapters.solver import Model

    minimize = Model.minimize

    def interrupt(self, weights, deadline):
        result = minimize(self, weights, deadline)
        if len(self.lower) > 0 and result.fun > 0:
            result.status = 1
            result.mip_dual_bound = 1000000
        return result

    monkeypatch.setattr(Model, "minimize", interrupt)
    result = solve(pairs(A))
    assert (result.status, result.total.amount, result.bound, result.gap) == (
        "feasible",
        10800,
        10000,
        800,
    )
    assert result.reasons["solver"] == "Оптимальность не доказана"
    with pytest.raises(Failure):
        verify(REQUEST, pairs(A), [11], Policy(), {}, "feasible", D(10000))


def test_split_and_shared_delivery():
    low = replace(A, stock=7)
    other = replace(B, stock=2)
    assert solve(pairs(low, other)).uncovered == {"M8": 1200}
    assert solve(pairs(low, other), Policy(split=True)).total.amount == 11050
    second = replace(LINE, code="L2")
    request = replace(REQUEST, lines=(LINE, second))
    same = judge(second, A, Verdict.EXACT)
    assert solve((*pairs(A), same), request=request).status == "partial"
    both = (*pairs(A), judge(second, replace(A, id="other"), Verdict.EXACT))
    basket = solve(both, request=request)
    assert basket.total.amount == 19800 and sum(r.delivery for r in basket.rows) == 1800
    assert solve(pairs(A), request=replace(REQUEST, budget=Money(D(10799)))).status == "infeasible"
    assert solve(pairs(replace(A, order_min=D(10000)))).status == "infeasible"
    assert solve(()).uncovered == {"M8": 1200}


def test_small_instances_against_enumeration():
    rand = random.Random(23)
    for _ in range(40):
        line = replace(LINE, quantity=rand.randint(3, 19))
        request = replace(REQUEST, lines=(line,))
        offers = [
            replace(
                item,
                pack=rand.randint(1, 6),
                price=Money(D(rand.randint(1, 800)) / 100),
                freight=Money(D(rand.randint(0, 3))),
                minimum=rand.randint(1, 3),
                stock=rand.randint(3, 9),
                step=rand.choice([1, 2]),
                included=False,
                vat=rand.choice([0, 10, 20]),
            )
            for item in (A, B)
        ]
        options = tuple(judge(line, item, Verdict.EXACT) for item in offers)
        policy = Policy(rand.choice([0, 10, 30]), rand.choice([True, False]), D("0.12"))
        costs = []
        for counts in itertools.product(*(range(item.stock + 1) for item in offers)):
            if not policy.split and all(counts):
                continue
            if any(n and (n < o.minimum or n % o.step) for n, o in zip(counts, offers, strict=True)):
                continue
            extra = sum(n * o.pack for n, o in zip(counts, offers, strict=True)) - line.quantity
            if 0 <= extra <= line.quantity * policy.tolerance // 100:
                costs.append(
                    sum(
                        o.cost(n).amount + o.freight.amount
                        for n, o in zip(counts, offers, strict=True)
                        if n
                    )
                    + extra * policy.penalty
                )
        result = solve(options, policy, request)
        if costs:
            assert result.total.amount + result.penalty == min(costs)
        else:
            assert result.status == "infeasible"


def test_deadline_before_milp():
    result = solve(pairs(A, B), Policy(seconds=1e-10))
    assert (result.status, result.total.amount, result.bound, result.gap) == (
        "feasible",
        10800,
        10000,
        800,
    )


def test_supplier_count_then_cost():
    other = replace(LINE, code="L2")
    first = replace(A, price=Money(D(500)), freight=Money(D(0)))
    second = replace(A, id="A2", price=Money(D(1000)), freight=Money(D(0)))
    request = replace(REQUEST, lines=(LINE, other))
    choices = (*pairs(first), judge(other, second, Verdict.EXACT), judge(other, B, Verdict.EXACT))
    assert solve(choices, request=request).total.amount == 16000
    fewer = solve(choices, Policy(objective="suppliers"), request)
    assert fewer.total.amount == 18000 and len({row.supplier for row in fewer.rows}) == 1


def test_timeout_bound_respects_supplier_minimum_and_priority():
    policy = Policy(seconds=1e-10)
    result = solve(pairs(B, A), policy)
    assert (result.rows[0].supplier, result.bound, result.gap) == ("А", 10000, 800)
    smaller = replace(B, pack=100, price=Money(D("650")), order_min=D(8450))
    flexible = replace(policy, tolerance=10)
    result = solve(pairs(A, smaller), flexible)
    assert result.bound == 8450 and result.gap == 2350
    best = solve(pairs(A, smaller), replace(flexible, seconds=10))
    assert best.rows[0].packs == 13 and result.bound <= best.total.amount
    capped = replace(REQUEST, budget=Money(D(8500)))
    result = solve(pairs(A, smaller), flexible, capped)
    assert result.rows[0].packs == 13 and result.total == Money(D(8450))


@pytest.mark.parametrize(
    "change",
    [
        {"pack": 10**8, "step": 10**8, "stock": 10**8},
        {"pack": 5000, "price": Money(D("9999999999999.99"))},
        {"price": Money(D("9999999999999.99"))},
        {"price": Money(D("9999999999999.99")), "included": False, "vat": 20},
    ],
)
def test_ineligible_rate_cannot_block_a_valid_basket(change):
    expensive = replace(B, **change)
    for policy in (Policy(), Policy(seconds=1e-10)):
        result = solve(pairs(expensive, A), policy)
        assert result.total == Money(D(10800))
        assert result.rows[0].supplier == "А" and result.bound == 10800
        assert "M8 / B1" in result.reasons


@pytest.mark.parametrize("price", ["0.05", "0.49", "1000000000000.49"])
def test_tax_rounds_on_line_and_respects_budget(price):
    request = replace(REQUEST, lines=(replace(LINE, quantity=3),))
    candidate = replace(A, price=Money(D(price)), pack=1, vat=10, included=False, freight=Money(D(0)))
    total = candidate.cost(3)
    policy = Policy(tolerance=0)
    funded = replace(request, budget=total)
    assert solve(pairs(candidate), policy, funded).total == total
    short = replace(request, budget=Money(total.amount - D("0.01")))
    assert solve(pairs(candidate), policy, short).status == "infeasible"


def test_offer_over_budget_is_explained():
    high = replace(B, price=Money(D("10000000000")), included=False, vat=20)
    request = replace(REQUEST, budget=Money(D(10800)))
    result = solve(pairs(A, high), request=request)
    assert result.total == request.budget and "бюджет" in result.reasons["M8 / B1"]


def test_rounded_goods_determine_supplier_minimum_before_freight():
    line = replace(LINE, quantity=3)
    request = replace(REQUEST, lines=(line, replace(line, code="second")))
    offer = replace(A, pack=1, price=Money(D("0.05")), included=False, vat=10, order_min=D("0.34"))
    policy = Policy(tolerance=0)
    choices = tuple(judge(item, offer, Verdict.EXACT) for item in request.lines)
    result = solve(choices, policy, request)
    assert result.total == Money(D("1800.34"))
    assert [row.goods for row in result.rows] == [D("0.17"), D("0.17")]
    higher = replace(offer, order_min=D("0.35"))
    choices = tuple(judge(item, higher, Verdict.EXACT) for item in request.lines)
    assert solve(choices, policy, request).status == "infeasible"
