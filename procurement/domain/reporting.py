from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from procurement.domain.errors import Failure


@dataclass(frozen=True)
class Results:
    completed: int
    comparable: int
    without_baseline: int
    different_volume: int
    late: int
    planned: Decimal
    actual: Decimal
    baseline: Decimal | None
    matched_actual: Decimal | None
    savings: Decimal | None


@dataclass(frozen=True)
class ReportingMonth:
    month: date
    totals: Results


@dataclass(frozen=True)
class PeriodReport:
    company: str
    as_of: date
    start: date
    end: date
    totals: Results
    months: tuple[ReportingMonth, ...]
    currency: Literal["RUB"] = "RUB"


def ordinal(day: date) -> int:
    return day.year * 12 + day.month - 1


def first(index: int) -> date:
    year, month = divmod(index, 12)
    return date(year, month + 1, 1)


def bounds(today: date, start: date | None, end: date | None) -> tuple[date, date]:
    if start is None and end is None:
        return first(ordinal(today) - 11), today
    if start is None or end is None:
        raise Failure("Укажите обе границы периода")
    if start < date(1900, 1, 1) or start > end or end > today:
        raise Failure("Выберите даты с 1900 года по сегодня в хронологическом порядке")
    if ordinal(end) - ordinal(start) >= 60:
        raise Failure("Отчёт охватывает до 60 календарных месяцев")
    return start, end


def comparable(row: dict) -> bool:
    return row["baseline"] is not None and not row["missing"] and not row["excess"]


def results(rows: list[dict]) -> Results:
    matched = [r for r in rows if comparable(r)]
    absent = sum(r["baseline"] is None for r in rows)
    baseline = sum((r["baseline"] for r in matched), Decimal(0))
    paid = sum((r["actual"] for r in matched), Decimal(0))
    return Results(
        completed=len(rows),
        comparable=len(matched),
        without_baseline=absent,
        different_volume=len(rows) - len(matched) - absent,
        late=sum(int(r["late"]) for r in rows),
        planned=sum((r["planned"] for r in rows), Decimal(0)),
        actual=sum((r["actual"] for r in rows), Decimal(0)),
        baseline=baseline if matched else None,
        matched_actual=paid if matched else None,
        savings=baseline - paid if matched else None,
    )


def summarize_period(
    company: str, today: date, start: date, end: date, rows: list[dict]
) -> PeriodReport:
    groups: dict[int, list[dict]] = {i: [] for i in range(ordinal(start), ordinal(end) + 1)}
    for row in rows:
        groups[ordinal(row["closed"])].append(row)
    months = tuple(ReportingMonth(first(key), results(items)) for key, items in groups.items())
    return PeriodReport(company, today, start, end, results(rows), months)
