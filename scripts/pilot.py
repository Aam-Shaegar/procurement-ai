import argparse
import csv
import json
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["synthetic", "closed"]
    case: str = Field(pattern=r"^C[0-9]{2,12}$")
    method: Literal["manual", "cabinet"]
    scope: str = Field(pattern=r"^[a-f0-9]{64}$")
    day: date
    lines: int = Field(gt=0)
    lists: int = Field(gt=0)
    disputed: int = Field(ge=0)
    active_seconds: int = Field(gt=0)
    orders: int = Field(gt=0)
    wrong: int = Field(ge=0)
    missed: int = Field(ge=0)
    differences: int = Field(ge=0)


def observations(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source, strict=True)
        if rows.fieldnames != list(Observation.model_fields):
            raise ValueError("Проверьте заголовок и порядок полей")
        for record in rows:
            try:
                entry = Observation.model_validate(record)
            except ValidationError:
                raise ValueError(f"Недопустимые поля в строке {rows.line_num}") from None
            if entry.disputed > entry.lines or entry.wrong > entry.orders:
                raise ValueError(f"Несогласованные счётчики в строке {rows.line_num}")
            yield entry


def summarize(rows: list[Observation]):
    total = {
        field: sum(getattr(row, field) for row in rows)
        for field in ("active_seconds", "orders", "wrong", "missed", "differences")
    }
    return {**total, "orders_wrong_percent": round(100 * total["wrong"] / total["orders"], 4)}


def compare(path: Path):
    grouped: dict[str, dict[str, Observation]] = {}
    kinds = set()
    for entry in observations(path):
        pair = grouped.setdefault(entry.case, {})
        if entry.method in pair:
            raise ValueError("Повтор наблюдения для одного процесса")
        pair[entry.method] = entry
        kinds.add(entry.source)
    if len(kinds) != 1:
        raise ValueError("Ожидается один непустой набор одного происхождения")
    scopes = set()
    for pair in grouped.values():
        if set(pair) != {"manual", "cabinet"}:
            raise ValueError("Отсутствует второй процесс")
        baseline = pair["manual"]
        for field in ("scope", "day", "lines", "lists", "disputed"):
            if getattr(baseline, field) != getattr(pair["cabinet"], field):
                raise ValueError(f"Несопоставимые наблюдения в поле {field}")
        if baseline.scope in scopes:
            raise ValueError("Закупка учтена больше одного раза")
        scopes.add(baseline.scope)
    before = summarize([pair["manual"] for pair in grouped.values()])
    after = summarize([pair["cabinet"] for pair in grouped.values()])
    original = before["active_seconds"]
    saved = original - after["active_seconds"]
    met = 100 * saved >= 30 * original and after["wrong"] <= before["wrong"]
    return {
        "source": next(iter(kinds)),
        "pairs": len(grouped),
        "manual": before,
        "cabinet": after,
        "saved_seconds": saved,
        "reduction_percent": round(100 * saved / original, 4),
        "numerical_target": met,
        "pilot_target": met if kinds == {"closed"} else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    try:
        result = compare(parser.parse_args().source)
    except (ValueError, csv.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["pilot_target"] is False:
        raise SystemExit(2)
