import argparse
import json
import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from procurement.adapters.files import SheetReader
from procurement.adapters.pilot import observations as parse
from procurement.domain.errors import Failure
from procurement.domain.pilot import compare as evaluate
from procurement.service.pilot import MAX_FILE


def observations(path: Path):
    with path.open("rb") as source:
        data = source.read(MAX_FILE + 1)
    if not 0 < len(data) <= MAX_FILE:
        raise ValueError("Для замеров нужен файл размером до 1 МиБ")
    try:
        yield from parse(SheetReader(), data, path.name)
    except Failure as error:
        raise ValueError(str(error)) from error


def compare(path: Path):
    today = datetime.now(ZoneInfo(os.getenv("APP_ZONE", "Europe/Moscow"))).date()
    return asdict(evaluate(observations(path), today))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    try:
        result = compare(parser.parse_args().source)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["pilot_target"] is False:
        raise SystemExit(2)
