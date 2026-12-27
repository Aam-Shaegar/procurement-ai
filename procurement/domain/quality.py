import re
from dataclasses import dataclass
from datetime import datetime
from math import isfinite, sqrt

from procurement.domain.types import RULES

MIN_RECALL = 0.99
MIN_PRECISION = 0.995
MIN_COVERAGE = 0.40


def wilson(good: int, n: int) -> float:
    if n == 0:
        return 0
    if not 0 <= good <= n:
        raise ValueError("Невозможные итоги проверки")
    p = good / n
    z = 1.959963984540054
    return (p + z * z / (2 * n) - z * sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / (1 + z * z / n)


def blockers(report: dict) -> list[str]:
    reasons = []
    if report["origin"] != "restricted":
        reasons.append("synthetic")
    test = report["test"]
    n, accepted, false = test["n"], test["accepted"], test["false"]
    if (
        not all(type(v) is int for v in (n, accepted, false))
        or not 0 <= false <= accepted <= n
        or n == 0
    ):
        raise ValueError("Некорректный объём контрольной выборки")
    if wilson(accepted - false, accepted) < MIN_PRECISION:
        reasons.append("precision")
    if accepted / n < MIN_COVERAGE:
        reasons.append("coverage")
    for key in ("runtime", "candidate"):
        recall = report["recall20"][key]
        if type(recall) not in (int, float) or not isfinite(recall) or not MIN_RECALL <= recall <= 1:
            reasons.append("recall-" + key)
    prohibited, violations = report["rules"]["prohibited"], report["rules"]["violations"]
    if (
        type(prohibited) is not int
        or type(violations) is not int
        or not 0 <= violations <= prohibited <= n
    ):
        raise ValueError("Некорректное число проверок обязательных запретов")
    if violations or not prohibited:
        reasons.append("mandatory")
    return reasons


@dataclass(frozen=True)
class Trial:
    model: str
    artifact: str
    organizations: frozenset[str]
    until: datetime
    ticket: str

    def includes(self, org: str, model: str, now: datetime) -> bool:
        return model == self.model and org in self.organizations and now < self.until


def approve_trial(record: dict, features: str) -> Trial:
    report = record["report"]
    if blockers(report) or report["rules"]["version"] != RULES or report["schema"] != features:
        raise ValueError("Качество или версия кандидата не позволяют показ")
    checks = record["checks"]
    if not all(
        checks.get(name) is True
        for name in ("independent", "parity", "outage", "reviewed_shadow", "audit_sample")
    ):
        raise ValueError("Нет подтверждения эксперимента и проверки отказов")
    group = record["organizations"]
    if (
        not isinstance(group, list)
        or not group
        or not all(isinstance(org, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", org) for org in group)
        or not re.fullmatch(r"rank-[0-9a-f]{12}", report["model"])
        or not re.fullmatch(r"[0-9a-f]{64}", report["artifact"])
        or not re.fullmatch(r"[\w.-]{3,80}", record["ticket"])
    ):
        raise ValueError("Укажите основание, версию и конечный список организаций")
    until = datetime.fromisoformat(record["until"])
    if until.tzinfo is None:
        raise ValueError("Укажите часовой пояс срока эксперимента")
    return Trial(report["model"], report["artifact"], frozenset(group), until, record["ticket"])
