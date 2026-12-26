from collections import Counter, defaultdict
from dataclasses import replace
from decimal import ROUND_FLOOR, Decimal

from procurement.domain.rules import judge
from procurement.domain.types import (
    CENT,
    Allocation,
    Failure,
    Money,
    Offer,
    Pair,
    Policy,
    Revision,
    Scenario,
    Verdict,
)


def allocate_delivery(rows: list[Allocation], delivery: Decimal) -> list[Allocation]:
    total = sum((row.goods for row in rows), Decimal(0))
    shares = [delivery * row.goods / total for row in rows]
    amounts = [share.quantize(CENT, ROUND_FLOOR) for share in shares]
    remaining = int((delivery - sum(amounts)) * 100)
    for i in sorted(
        range(len(rows)), key=lambda i: (amounts[i] - shares[i], rows[i].code, rows[i].offer)
    )[:remaining]:
        amounts[i] += CENT
    return [replace(row, delivery=amount) for row, amount in zip(rows, amounts, strict=True)]


def verify(
    request: Revision,
    pairs: tuple[Pair, ...],
    counts: list[int],
    policy: Policy,
    reasons: dict[str, str],
    status: str,
    bound: Decimal | None = None,
) -> Scenario:
    lines = {line.code: line for line in request.lines}
    demand: Counter[str] = Counter()
    stock: Counter[str] = Counter()
    occurrences: Counter[str] = Counter()
    suppliers: dict[str, Offer] = {}
    groups: dict[str, list[Allocation]] = defaultdict(list)
    for pair, packs in zip(pairs, counts, strict=True):
        offer = pair.offer
        if type(packs) is not int or packs < 0:
            raise Failure("Решатель вернул недопустимое количество")
        if not packs:
            continue
        if judge(lines[pair.code], offer, pair.verdict).verdict not in {Verdict.EXACT, Verdict.ANALOG}:
            raise Failure("Запрещённая пара в ответе решателя")
        if (
            offer.supplier not in request.suppliers
            or offer.warehouse != request.warehouse
            or offer.arrival > request.due
            or not offer.price
            or offer.price.currency != request.currency
        ):
            raise Failure("Проверка условий поставки не пройдена")
        stock[offer.id] += packs
        if stock[offer.id] > offer.stock or packs < offer.minimum or packs % offer.step:
            raise Failure("Нарушена кратность, минимум или наличие")
        supplier = suppliers.setdefault(offer.supplier, offer)
        if (supplier.freight, supplier.order_min) != (offer.freight, offer.order_min):
            raise Failure("Противоречивые условия доставки")
        units = offer.pieces(packs)
        demand[pair.code] += units
        occurrences[pair.code] += 1
        groups[offer.supplier].append(
            Allocation(
                pair.code,
                offer.id,
                offer.supplier,
                offer.sku,
                packs,
                units,
                offer.cost(packs).amount,
                Decimal(0),
                offer.arrival,
            )
        )
    uncovered = {}
    extra = 0
    for code, line in lines.items():
        received = demand[code]
        if not received:
            uncovered[code] = line.quantity
            continue
        if (
            received < line.quantity
            or (received - line.quantity) * 100 > line.quantity * policy.tolerance
            or not policy.split
            and occurrences[code] != 1
        ):
            raise Failure("Нарушено покрытие, дробление или допуск")
        extra += received - line.quantity
    rows = []
    for supplier_id, parts in groups.items():
        terms = suppliers[supplier_id]
        if sum(row.goods for row in parts) < terms.order_min:
            raise Failure("Не выполнен минимум заказа")
        rows.extend(allocate_delivery(parts, terms.freight.amount if terms.freight else Decimal(0)))
    total = Money(sum((row.goods + row.delivery for row in rows), Decimal(0)))
    if request.budget and total.amount > request.budget.amount:
        raise Failure("Превышен бюджет")
    penalty = policy.penalty * extra
    if uncovered:
        status = "partial" if rows else "timeout" if status == "timeout" else "infeasible"
        bound = None
    elif any(p.offer.freight is None for p in pairs):
        status = "incomplete"
        bound = None
    if bound is not None and (bound > total.amount + penalty or bound < 0):
        raise Failure("Некорректная нижняя граница")
    gap = total.amount + penalty - bound if bound is not None else None
    return Scenario(status, tuple(rows), total, extra, penalty, uncovered, reasons, bound, gap)
