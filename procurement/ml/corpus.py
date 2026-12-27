import argparse
import json
import os
import random
import re
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from procurement.domain.normalize import normalized
from procurement.domain.rules import compare_specs
from procurement.domain.types import Specification

SEED = 1729
SPLITS = ("train", "calibration", "validation", "test")
OUTCOMES = ("exact", "analog", "incompatible", "unknown")


def synthetic(families: int = 240) -> list[dict]:
    randomizer = random.Random(SEED)
    result = []
    for index in range(families):
        split = SPLITS[max(0, index * 5 // families - 1)]
        diameter = 6 + 2 * (index % 12)
        length = 20 + 5 * (index // 12)
        sku = f"M{diameter}-{length}"
        spec = {
            "kind": "болт",
            "diameter": diameter,
            "length": length,
            "strength": "8.8",
            "coating": "цинк",
            "standard": "din933",
        }
        ref = {"sku": sku, "name": f"Болт М{diameter}×{length} 8.8 оцинкованный DIN 933", "spec": spec}
        for label in OUTCOMES:
            changed = spec.copy()
            if label == "unknown":
                changed["strength"] = None
            elif label == "incompatible":
                changed["strength"] = "5.8"
            elif label == "analog":
                changed["coating"] = "никель"
            word = randomizer.choice(["Болт", "bolt", "Болты"])
            coating = "Zn" if changed["coating"] == "цинк" else "никель"
            offer = {
                "sku": sku if randomizer.random() < 0.25 else "S-" + sku,
                "name": f"{word} M{diameter}x{length} {changed['strength'] or ''} DIN933 {coating}",
                "spec": changed,
            }
            result.append(
                {
                    "split": split,
                    "family": sku,
                    "supplier": f"{split}-{index % 3}",
                    "date": str(date(2024, 1, 1) + timedelta(days=index)),
                    "label": label,
                    "reference": ref,
                    "offer": offer,
                    "origin": "synthetic-v1",
                    "permission": "synthetic",
                    "purpose": "matching",
                }
            )
    return result


def specification(item: dict) -> Specification:
    if (
        not isinstance(item, dict)
        or set(item) != {"sku", "name", "spec"}
        or not isinstance(item["sku"], str)
        or not item["sku"].strip()
        or len(item["sku"]) > 256
        or not isinstance(item["name"], str)
        or not item["name"].strip()
        or len(item["name"]) > 2048
        or not isinstance(item["spec"], dict)
    ):
        raise ValueError("Нужны артикул, название и структурированные признаки")
    values = item["spec"].copy()
    if (
        not {"kind", "diameter", "length", "strength"} <= values.keys()
        or set(values) - Specification.__dataclass_fields__.keys()
    ):
        raise ValueError("Состав спецификации не соответствует схеме")
    if (
        any(v is not None and type(v) is not int for v in (values["diameter"], values["length"]))
        or type(values.get("version", 1)) is not int
    ):
        raise ValueError("Размеры указываются целыми миллиметрами")
    for field in ("kind", "strength", "standard", "coating"):
        v = values.get(field, "")
        if (v is not None or field != "strength") and (not isinstance(v, str) or len(v) > 96):
            raise ValueError("Проверьте текстовое поле спецификации")
    pitch = values.get("pitch")
    if pitch is not None:
        if (
            not isinstance(pitch, str)
            or len(pitch) > 10
            or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", pitch)
        ):
            raise ValueError("Шаг резьбы передаётся строкой в мм")
        values["pitch"] = Decimal(pitch)
    return Specification(**values)


def validate(rows: list[dict]) -> None:
    if not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError("Ожидался набор размеченных пар")
    external = {row.get("origin") != "synthetic-v1" for row in rows}
    if len(external) > 1:
        raise ValueError("Экспериментальные и разрешённые данные нельзя смешивать")
    seen: dict[tuple, str] = {}
    pairs: set[tuple] = set()
    required = {
        "split",
        "date",
        "supplier",
        "family",
        "label",
        "reference",
        "offer",
        "origin",
        "permission",
        "purpose",
    }
    for row in rows:
        if (
            not required <= row.keys()
            or row.get("split") not in SPLITS
            or row.get("label") not in OUTCOMES
        ):
            raise ValueError("Не все обязательные поля, разбиения или исходы корректны")
        if (
            any(
                not isinstance(row[k], str) or not row[k].strip()
                for k in ("supplier", "family", "origin", "permission")
            )
            or row["purpose"] != "matching"
            or set(row) - required - {"experts", "adjudicated", "features_as_of", "license"}
        ):
            raise ValueError(
                "Не установлено происхождение или разрешение либо присутствуют лишние данные"
            )
        recorded = date.fromisoformat(row["date"])
        if recorded > date.today():
            raise ValueError("Сведения из будущего")
        if row["origin"] != "synthetic-v1":
            people = row.get("experts")
            if (
                not isinstance(people, list)
                or not all(isinstance(p, str) and p.strip() for p in people)
                or len({normalized(p) for p in people}) < 2
                or row.get("adjudicated") is not True
            ):
                raise ValueError("Нужна независимая экспертная проверка")
            if (
                not isinstance(row.get("license"), str)
                or not row["license"].strip()
                or normalized(row["permission"]) == "synthetic"
            ):
                raise ValueError("Нужно основание использования данных")
            if not row.get("features_as_of") or date.fromisoformat(row["features_as_of"]) > recorded:
                raise ValueError("Признаки должны быть известны на дату закупки")
        reference = specification(row["reference"])
        candidate = specification(row["offer"])
        if row["label"] == "exact" and any(compare_specs(reference, candidate)):
            raise ValueError("Метка идентичности противоречит обязательным признакам")
        signature = (
            normalized(row["supplier"]),
            reference,
            candidate,
            normalized(row["reference"]["sku"]),
            normalized(row["offer"]["sku"]),
        )
        if signature in pairs:
            raise ValueError("Дублирование пары в наборе")
        pairs.add(signature)
        keys: list[tuple] = [
            ("family", normalized(row["family"])),
            ("supplier", normalized(row["supplier"])),
        ]
        for key, spec in [("reference", reference), ("offer", candidate)]:
            if spec.diameter and spec.length:
                keys.append(("size", spec.diameter, spec.length))
            keys.append(("title", normalized(row[key]["name"]).replace(" ", "")))
        for marker in keys:
            if seen.setdefault(marker, row["split"]) != row["split"]:
                raise ValueError("Утечка между частями набора")
    last = date.min
    for part in SPLITS:
        subset = [r for r in rows if r["split"] == part]
        if {r["label"] for r in subset} != set(OUTCOMES):
            raise ValueError("Нужны все четыре исхода в каждой части")
        dates = [date.fromisoformat(r["date"]) for r in subset]
        if min(dates) <= last:
            raise ValueError("Части пересекаются по времени")
        last = max(dates)


def read(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if any(not isinstance(r, dict) or r.get("origin") == "synthetic-v1" for r in rows):
        raise ValueError("Внешний источник должен иметь собственное происхождение")
    return rows


def prepare(path: Path, output: Path, dates: list[date]) -> dict:
    if len(dates) != 3 or sorted(set(dates)) != dates:
        raise ValueError("Укажите три возрастающие даты границ")
    rows = read(path)
    for row in rows:
        observed = date.fromisoformat(row["date"])
        row["split"] = SPLITS[sum(observed > limit for limit in dates)]
    rows.sort(key=lambda r: (r["date"], r["supplier"], r["family"], r["label"], r["offer"]["sku"]))
    validate(rows)
    with output.open("x") as handle:
        os.fchmod(handle.fileno(), 0o600)
        for row in rows:
            print(json.dumps(row, ensure_ascii=False, sort_keys=True), file=handle)
    return dict(Counter(r["split"] for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--until", required=True, type=date.fromisoformat, nargs=3)
    args = parser.parse_args()
    print(prepare(args.input, args.out, args.until))
