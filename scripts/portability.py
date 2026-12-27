import argparse
import hashlib
import json
import re
from pathlib import Path

ORDER = (
    "enrollments",
    "access_windows",
    "sessions",
    "connectors",
    "seen",
    "notices",
    "outbox",
    "events",
    "arrivals",
    "acceptances",
    "receipts",
    "drafts",
    "exports",
    "decisions",
    "scenarios",
    "reviews",
    "identities",
    "errors",
    "candidates",
    "offers",
    "usage_entries",
    "jobs",
    "revisions",
    "items",
    "catalogs",
    "requests",
    "templates",
    "files",
    "contracts",
    "members",
    "warehouses",
    "organizations",
)
SKIP = {"sessions", "access_windows", "connectors", "outbox", "enrollments"}
MEMBER_FIELDS = ("org", "login", "roles", "max_amount", "category", "enabled", "epoch")
FIELDS = frozenset(ORDER) - SKIP


def validate_ticket(ticket: str) -> str:
    if not re.fullmatch(r"[\w.-]{3,80}", ticket) or not any(c.isalnum() for c in ticket):
        raise ValueError("Укажите номер обращения от 3 до 80 символов")
    return ticket


def listing(path: Path, folder: str = "") -> set[str]:
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Нужен отдельный каталог без ссылок")
    names = set()
    for entry in path.iterdir():
        if entry.is_symlink() or (not entry.is_file() if entry.name != folder else not entry.is_dir()):
            raise ValueError("Неожиданный тип элемента в выгрузке")
        names.add(entry.name)
    return names


def check_tables(path: Path, org: str, expected: dict) -> dict[str, int]:
    if not isinstance(expected, dict) or set(expected) != FIELDS:
        raise ValueError("Проверьте состав таблиц")
    originals = {}
    for table in sorted(FIELDS):
        count = 0
        digest = hashlib.sha256()
        with (path / (table + ".jsonl")).open("rb") as stream:
            for data in stream:
                item = json.loads(data)
                if not isinstance(item, dict) or item.get("org") != org:
                    raise ValueError("Выгрузка не соответствует организации")
                if table == "members" and set(item) != set(MEMBER_FIELDS):
                    raise ValueError("В выгрузке есть неожиданные поля пользователя")
                if table == "files":
                    key = item.get("digest")
                    length = item.get("length")
                    if (
                        not isinstance(key, str)
                        or not re.fullmatch("[a-f0-9]{64}", key)
                        or type(length) is not int
                        or length <= 0
                        or key in originals
                    ):
                        raise ValueError("Проверьте реестр файлов")
                    originals[key] = length
                digest.update(data)
                count += 1
        if expected[table] != [count, digest.hexdigest()] or (table == "organizations" and count != 1):
            raise ValueError("Выгрузка повреждена, проверьте таблицу " + table)
    return originals


def inspect_export(path: Path, expected_digest: str | None = None) -> dict:
    if listing(path, "originals") != {"originals", "manifest.json"} | {
        name + ".jsonl" for name in FIELDS
    }:
        raise ValueError("В выгрузке есть лишние или отсутствующие файлы")
    content = (path / "manifest.json").read_bytes()
    receipt = hashlib.sha256(content).hexdigest()
    if expected_digest is not None and receipt != expected_digest:
        raise ValueError("Не совпадает переданная контрольная сумма manifest.json")
    record = json.loads(content)
    if (
        not isinstance(record, dict)
        or set(record) != {"version", "org", "tables", "files"}
        or record["version"] != 1
    ):
        raise ValueError("Нужен manifest.json версии 1")
    org = record["org"]
    if not isinstance(org, str) or not re.fullmatch(r"[\w-]{1,64}", org):
        raise ValueError("Проверьте код организации")
    items = check_tables(path, org, record["tables"])
    if listing(path / "originals") != set(items) or record["files"] != [
        {"org": org, "length": items[k], "digest": k} for k in sorted(items)
    ]:
        raise ValueError("Проверьте перечень оригиналов")
    for key, length in items.items():
        digest = hashlib.sha256()
        with (path / "originals" / key).open("rb") as stream:
            for piece in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(piece)
            if stream.tell() != length or digest.hexdigest() != key:
                raise ValueError("Содержимое оригинала изменилось")
    return {
        "org": org,
        "tables": len(FIELDS),
        "files": len(items),
        "rows": sum(n for n, _ in record["tables"].values()),
        "manifest_sha256": receipt,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Сверка полученных данных Procurement AI")
    parser.add_argument("folder", type=Path, help="Каталог с manifest.json")
    parser.add_argument("--sha256", required=True, help="Контрольная сумма из доверенного канала")
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_export(args.folder, args.sha256)))
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, "Проверка не пройдена. " + str(error) + "\n")
