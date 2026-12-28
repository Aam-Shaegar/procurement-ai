import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

Source = Literal["synthetic", "closed"]
Method = Literal["manual", "cabinet"]


@dataclass(frozen=True)
class Observation:
    source: Source
    case: str
    method: Method
    scope: str
    day: date
    lines: int
    lists: int
    disputed: int
    active_seconds: int
    orders: int
    wrong: int
    missed: int
    differences: int

    def __post_init__(self):
        if self.source not in ("synthetic", "closed") or self.method not in ("manual", "cabinet"):
            raise ValueError("Укажите источник и способ обработки")
        if not re.fullmatch(r"C[0-9]{2,12}", self.case):
            raise ValueError("Проверьте код случая, например C01")
        if not re.fullmatch(r"[a-f0-9]{64}", self.scope):
            raise ValueError("Проверьте идентификатор набора из 64 символов")
        for field in (
            "lines",
            "lists",
            "disputed",
            "active_seconds",
            "orders",
            "wrong",
            "missed",
            "differences",
        ):
            value = getattr(self, field)
            minimum = int(field in {"lines", "lists", "active_seconds", "orders"})
            if type(value) is not int or not minimum <= value <= 999_999_999:
                raise ValueError(f"Проверьте {field}, требуется целое число от {minimum} до 999999999")


@dataclass(frozen=True)
class Workload:
    active_seconds: int
    orders: int
    wrong: int
    missed: int
    differences: int
    orders_wrong_percent: float


@dataclass(frozen=True)
class PilotReport:
    source: Source
    pairs: int
    manual: Workload
    cabinet: Workload
    saved_seconds: int
    reduction_percent: float
    numerical_target: bool
    pilot_target: bool | None


def summarize(rows: list[Observation]) -> Workload:
    orders = sum(row.orders for row in rows)
    wrong = sum(row.wrong for row in rows)
    return Workload(
        sum(row.active_seconds for row in rows),
        orders,
        wrong,
        sum(row.missed for row in rows),
        sum(row.differences for row in rows),
        round(100 * wrong / orders, 4),
    )


def compare(rows: Iterable[Observation], today: date) -> PilotReport:
    grouped: dict[str, dict[str, Observation]] = {}
    kinds: set[Source] = set()
    for entry in rows:
        if entry.source == "closed" and entry.day > today:
            raise ValueError(f"Дата закрытой закупки {entry.case} не может быть в будущем")
        if entry.disputed > entry.lines or entry.wrong > entry.orders:
            raise ValueError(f"Несогласованные счётчики для {entry.case}")
        pair = grouped.setdefault(entry.case, {})
        if entry.method in pair:
            raise ValueError(f"Повтор наблюдения для одного процесса в {entry.case}")
        pair[entry.method] = entry
        kinds.add(entry.source)
    if len(kinds) != 1:
        raise ValueError("Ожидается один непустой набор одного происхождения")
    scopes = set()
    for case, pair in grouped.items():
        if set(pair) != {"manual", "cabinet"}:
            raise ValueError(f"Отсутствует второй процесс в {case}")
        baseline = pair["manual"]
        for field in ("scope", "day", "lines", "lists", "disputed"):
            if getattr(baseline, field) != getattr(pair["cabinet"], field):
                raise ValueError(f"Несопоставимые наблюдения в поле {field} для {case}")
        if baseline.scope in scopes:
            raise ValueError(f"Закупка учтена больше одного раза, проверьте {case}")
        scopes.add(baseline.scope)
    before = summarize([pair["manual"] for pair in grouped.values()])
    after = summarize([pair["cabinet"] for pair in grouped.values()])
    original = before.active_seconds
    saved = original - after.active_seconds
    met = 100 * saved >= 30 * original and after.wrong <= before.wrong
    source = next(iter(kinds))
    return PilotReport(
        source,
        len(grouped),
        before,
        after,
        saved,
        round(100 * saved / original, 4),
        met,
        met if source == "closed" else None,
    )
