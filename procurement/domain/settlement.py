from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from procurement.domain.types import Allocation, Failure, Money


@dataclass(frozen=True)
class Arrival:
    code: str
    offer: str
    units: int
    goods: Decimal
    delivery: Decimal
    arrived: date

    def __post_init__(self):
        if (
            not self.code.strip()
            or not self.offer
            or type(self.units) is not int
            or not 0 <= self.units <= 100_000_000
        ):
            raise Failure("Укажите строку заказа и принятое количество")
        Money(self.goods)
        Money(self.delivery)
        if not self.units and self.goods:
            raise Failure("Для нулевой приёмки сумма товаров должна быть нулевой")


@dataclass(frozen=True)
class Acceptance:
    key: str
    draft: str
    reference: str
    previous: int
    rows: tuple[Arrival, ...]
    note: str = ""


@dataclass(frozen=True)
class Difference:
    code: str
    offer: str
    missing: int
    excess: int
    late: int
    goods_delta: Decimal
    delivery_delta: Decimal
    unit_price_delta: Decimal | None


@dataclass(frozen=True)
class Reconciliation:
    actual: Decimal
    missing: int
    excess: int
    late: int
    differences: tuple[Difference, ...]


def reconcile(
    plan: tuple[Allocation, ...], fact: Acceptance, created: date, today: date
) -> Reconciliation:
    if (
        not fact.key
        or not fact.reference.strip()
        or fact.previous < 0
        or (fact.previous and not fact.note.strip())
    ):
        raise Failure("Нужно основание приёмки и причина исправления")
    rows = {(r.code, r.offer): r for r in fact.rows}
    if not plan or len(rows) != len(fact.rows) or set(rows) != {(p.code, p.offer) for p in plan}:
        raise Failure("Заполните все строки черновика ровно один раз", 409)
    differences = []
    total = Decimal(0)
    for expected in plan:
        item = rows[expected.code, expected.offer]
        if not created <= item.arrived <= today:
            raise Failure("Дата приёмки вне периода от создания заказа до сегодня")
        total += item.goods + item.delivery
        differences.append(
            Difference(
                item.code,
                item.offer,
                max(0, expected.units - item.units),
                max(0, item.units - expected.units),
                max(0, (item.arrived - expected.arrival).days),
                item.goods - expected.goods,
                item.delivery - expected.delivery,
                item.goods / item.units - expected.goods / expected.units if item.units else None,
            )
        )
    Money(total)
    return Reconciliation(
        total,
        sum(d.missing for d in differences),
        sum(d.excess for d in differences),
        sum(1 for d in differences if d.late),
        tuple(differences),
    )


def summarize(rows: list[dict], plan: Decimal, baseline: Decimal | None) -> dict:
    recorded = [r for r in rows if r["version"] is not None]
    complete = bool(rows) and len(rows) == len(recorded)
    actual = sum((r["actual"] for r in recorded), Decimal(0))
    missing = sum(r["missing"] for r in recorded)
    excess = sum(r["excess"] for r in recorded)
    comparable = complete and baseline is not None and missing == 0 and excess == 0
    return {
        "complete": complete,
        "comparable": comparable,
        "planned": plan,
        "baseline": baseline,
        "actual": actual,
        "missing": missing,
        "excess": excess,
        "late": sum(r["late"] for r in recorded),
        "deviation": actual - plan if complete else None,
        "savings": baseline - actual if comparable and baseline is not None else None,
    }
