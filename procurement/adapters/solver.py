from collections import defaultdict
from decimal import Decimal
from math import ceil, inf
from time import monotonic

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_array

from procurement.domain.types import MAX_AMOUNT, Failure, Pair, Policy, Revision, Scenario
from procurement.domain.verification import verify


def cents(value: Decimal) -> int:
    return int(value * 100)


class Model:
    def __init__(self):
        self.limits: list[int] = []
        self.cols: list[int] = []
        self.rows: list[int] = []
        self.values: list[int] = []
        self.lower: list[float] = []
        self.upper: list[float] = []

    def integer(self, limit: int = 1) -> int:
        self.limits.append(limit)
        return len(self.limits) - 1

    def restrict(self, terms: dict[int, int], low: float = -inf, high: float = inf) -> None:
        for index, value in terms.items():
            if value:
                self.cols.append(index)
                self.rows.append(len(self.lower))
                self.values.append(value)
        self.lower.append(low)
        self.upper.append(high)

    def minimize(self, weights: dict[int, int], deadline: float):
        columns = len(self.limits)
        matrix = coo_array(
            (self.values, (self.rows, self.cols)), shape=(len(self.lower), columns), dtype=float
        ).tocsc()
        return milp(
            np.array([weights.get(i, 0) for i in range(columns)], dtype=float),
            integrality=np.ones(columns),
            bounds=Bounds(0, self.limits),
            constraints=LinearConstraint(matrix, self.lower, self.upper),
            options={"time_limit": max(0.000001, deadline - monotonic()), "mip_rel_gap": 0.0},
        )


class IntegerCart:
    def solve(
        self, revision: Revision, pairs: tuple[Pair, ...], policy: Policy, reasons: dict[str, str]
    ) -> Scenario:
        deadline = monotonic() + policy.seconds
        reasons = dict(reasons)
        line_map = {line.code: line for line in revision.lines}
        model = Model()
        limit = cents(revision.budget.amount if revision.budget else MAX_AMOUNT)
        pack_vars = []
        available: dict[str, dict[int, int]] = defaultdict(dict)
        used: dict[str, dict[int, int]] = defaultdict(dict)
        goods: dict[str, dict[int, int]] = defaultdict(dict)
        supplied: dict[str, dict[int, int]] = defaultdict(dict)
        sources: dict[str, dict[int, int]] = defaultdict(dict)
        vendors: dict[str, int] = {}
        spending: dict[int, int] = {}
        priorities: dict[int, int] = {}
        terms = {}
        for pair in pairs:
            offer = pair.offer
            if not offer.price:
                raise Failure("Цена отсутствует у допущенной пары")
            code = pair.code
            need = line_map[code].quantity
            supplier = offer.supplier
            maximum = need * (100 + policy.tolerance) // 100
            key = f"{code} / {offer.id}"
            least = (offer.minimum + offer.step - 1) // offer.step
            most = min(offer.stock, maximum // offer.pack) // offer.step
            required = offer.required(need)
            freight = cents(offer.freight.amount) if offer.freight else 0
            unit = cents(offer.price.amount) * offer.step
            raw = unit * (100 if offer.included else 100 + offer.vat)
            affordable = ((limit - freight) * 100 + 49) // raw
            if not policy.split and offer.pieces(required) > maximum:
                measure = revision.definition.unit if revision.definition else "шт."
                reasons[key] = (
                    f"Излишек {offer.pieces(required) - need} {measure} превышает допуск {maximum - need} {measure}"
                )
                most = 0
            elif most < least or not policy.split and offer.stock < required:
                reasons[key] = "Не хватает упаковок с учётом минимума и кратности"
                most = 0
            elif affordable < (least if policy.split else required // offer.step):
                reasons[key] = (
                    "Стоимость с доставкой превышает бюджет"
                    if revision.budget
                    else "Стоимость с доставкой превышает денежный диапазон"
                )
                most = 0
            elif offer.freight is None:
                reasons[key] = "Стоимость доставки неизвестна"
            most = max(0, min(most, affordable))
            lots = model.integer(most)
            pack_vars.append(lots)
            if not most:
                continue
            if supplier not in vendors:
                vendors[supplier] = model.integer()
                spending[vendors[supplier]] = freight
                terms[supplier] = (offer.freight, offer.order_min)
            elif terms[supplier] != (offer.freight, offer.order_min):
                raise Failure("Разные условия у одного поставщика")
            active = model.integer()
            model.restrict({lots: 1, active: -most}, high=0)
            model.restrict({lots: 1, active: -least}, low=0)
            model.restrict({active: 1, vendors[supplier]: -1}, high=0)
            whole, fraction = divmod(raw, 100)
            spending[lots] = goods[supplier][lots] = whole
            if fraction:
                rounding = model.integer((fraction * most + 50) // 100)
                model.restrict({rounding: 100, lots: -fraction}, -49, 50)
                spending[rounding] = goods[supplier][rounding] = 1
            available[offer.id][lots] = offer.step
            used[supplier][active] = 1
            sources[code][active] = 1
            supplied[code][lots] = offer.pack * offer.step
            priorities[active] = revision.suppliers.index(supplier) + 1
        stock = {pair.offer.id: pair.offer.stock for pair in pairs}
        for offer_id, capacity in available.items():
            model.restrict(capacity, high=stock[offer_id])
        for supplier, flag in vendors.items():
            model.restrict({**used[supplier], flag: -1}, low=0)
            model.restrict({**goods[supplier], flag: -cents(terms[supplier][1])}, low=0)
        model.restrict(spending, high=limit)
        objective = spending.copy()
        coverage = {}
        for line in revision.lines:
            code = line.code
            covered = model.integer()
            coverage[covered] = -1
            maximum = line.quantity * (100 + policy.tolerance) // 100
            model.restrict({**supplied[code], covered: -line.quantity}, low=0)
            model.restrict({**supplied[code], covered: -maximum}, high=0)
            if not policy.split:
                model.restrict(sources[code], high=1)
            if not supplied[code]:
                reasons[code] = "Нет допущенных предложений"
            if policy.penalty:
                for lots, units in supplied[code].items():
                    objective[lots] += units * cents(policy.penalty)
                objective[covered] = -line.quantity * cents(policy.penalty)
        phases = [coverage]
        if policy.objective == "suppliers":
            phases.append(dict.fromkeys(vendors.values(), 1))
        if policy.objective == "current":
            phases.append(priorities)
        phases.append(objective)
        best = None
        lower = None
        status = "optimal" if policy.objective != "current" else "current"
        for phase in phases:
            if monotonic() >= deadline:
                status = "feasible" if best is not None else "timeout"
                reasons["solver"] = "Оптимальность не доказана"
                break
            solved = model.minimize(phase, deadline)
            if solved.status not in (0, 1):
                raise Failure("Решатель не подтвердил допустимость", 503)
            if solved.x is not None:
                if max(abs(solved.x - np.rint(solved.x))) > 1e-5:
                    raise Failure("Получено нецелое решение", 503)
                best = [int(round(x)) for x in solved.x]
            if solved.status == 1:
                status = "feasible" if best is not None else "timeout"
                reasons["solver"] = (
                    "Оптимальность не доказана"
                    if best is not None
                    else "Лимит времени до нахождения решения"
                )
                dual = getattr(solved, "mip_dual_bound", None)
                if phase is objective and dual is not None and np.isfinite(dual):
                    lower = Decimal(max(0, ceil(dual - 1e-5))) / 100
                break
            if best is None:
                raise Failure("Пустое решение", 503)
            value = sum(best[i] * v for i, v in phase.items())
            if phase is coverage and -value < len(revision.lines):
                reasons["coverage"] = "Проверьте допуск, доступность, бюджет и минимумы заказа"
            if phase is objective:
                lower = Decimal(value) / 100
            else:
                model.restrict(phase, value, value)
        plan = [
            best[i] * pair.offer.step if best else 0 for i, pair in zip(pack_vars, pairs, strict=True)
        ]
        if status == "feasible" and not any(plan):
            status = "timeout"
        if status == "timeout" and not policy.split and len(revision.lines) == 1:
            line = revision.lines[0]
            alternatives: list[Decimal] = []
            ordered = sorted(
                enumerate(pairs),
                key=lambda p: (
                    revision.suppliers.index(p[1].offer.supplier),
                    p[1].offer.sku,
                    p[1].offer.id,
                ),
            )
            for i, pair in ordered:
                offer = pair.offer
                first = offer.required(line.quantity) // offer.step
                last = model.limits[pack_vars[i]]
                if first > last:
                    continue
                while first < last:
                    middle = (first + last) // 2
                    if offer.cost(middle * offer.step).amount < offer.order_min:
                        first = middle + 1
                    else:
                        last = middle
                n = first * offer.step
                goods_cost = offer.cost(n).amount
                price_with_delivery = goods_cost + (
                    offer.freight.amount if offer.freight else Decimal(0)
                )
                if (
                    goods_cost < offer.order_min
                    or revision.budget
                    and price_with_delivery > revision.budget.amount
                ):
                    continue
                if not alternatives:
                    plan[i] = n
                excess = offer.pieces(n) - line.quantity
                alternatives.append(price_with_delivery + excess * policy.penalty)
            if alternatives:
                status = "feasible"
                reasons["solver"] = "Оптимальность не доказана"
                lower = min(alternatives)
        if status == "feasible" and lower is None:
            lower = Decimal(0)
        return verify(revision, pairs, plan, policy, reasons, status, lower)
