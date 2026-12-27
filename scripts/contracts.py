import argparse
import json
import os
import re
import secrets
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

from cryptography.fernet import Fernet
from jsonschema import Draft202012Validator

from procurement.adapters.ranking import RemoteRanker
from procurement.app import assemble, build
from procurement.ml.corpus import synthetic
from procurement.ml.server import create
from procurement.ml.train import train


def documents() -> dict[str, dict]:
    services = assemble(None, None, RemoteRanker("", ""), Fernet.generate_key().decode())
    public = build(None, None, services).openapi()
    with tempfile.TemporaryDirectory() as work:
        result = train(synthetic(60), Path(work))
        with patch.dict(
            os.environ,
            MODEL_PATH=str(Path(work, "ranker.json")),
            MODEL_SHA256=result["artifact"],
            ML_TOKEN=secrets.token_urlsafe(32),
        ):
            inference = create().openapi()
    return {"http": public, "ml": inference}


def checked(document: dict, schema: dict, value, name: str):
    validator = Draft202012Validator({"components": document["components"], **schema})
    error = next(validator.iter_errors(value), None)
    if error:
        raise ValueError(f"{name} · {error.json_path} · правило {error.validator}")


def examples(document: dict) -> int:
    required = {"/v1/imports", "/v1/matches", "/v1/scenarios", "/v1/exports", "/v1/connector/receipts"}
    count = 0
    for page in Path("docs/api").glob("*.md"):
        for block in re.findall(r"^```http\n(.*?)\n```", page.read_text(), re.M | re.S):
            header, data = block.split("\n\n", 1)
            method, url, _ = header.splitlines()[0].split()
            operation = document["paths"][url][method.lower()]
            schema = operation["requestBody"]["content"]["application/json"]["schema"]
            if "X-Procurement: 1" not in header or "Content-Type: application/json" not in header:
                raise ValueError(f"Недостаточно заголовков {page}")
            checked(document, schema, json.loads(data), url)
            required.discard(url)
            count += 1
    if required:
        raise ValueError(f"Нет примеров для {sorted(required)}")
    return count


def compatible(previous: dict, current: dict):
    if previous["info"]["version"].split(".")[0] != current["info"]["version"].split(".")[0]:
        return
    for path, methods in previous["paths"].items():
        for method, operation in methods.items():
            replacement = current["paths"].get(path, {}).get(method, {})
            if not replacement or any(
                operation.get(k) != replacement.get(k)
                for k in ("parameters", "requestBody", "security")
            ):
                raise ValueError(f"Изменены входные условия {method} {path}")
            for status, response in operation["responses"].items():
                later = replacement["responses"].get(status)
                if later is None or response.get("content") != later.get("content"):
                    raise ValueError(f"Изменён ответ {method} {path} {status}")
    for name, old in previous["components"]["schemas"].items():
        new = current["components"]["schemas"].get(name)
        if not new or any(
            old.get(k) != new.get(k) for k in ("type", "enum", "additionalProperties", "required")
        ):
            raise ValueError(f"Изменена схема {name}")
        for key, definition in old.get("properties", {}).items():
            if new.get("properties", {}).get(key) != definition:
                raise ValueError(f"Изменено поле {name}.{key}")


def previous_release() -> str | None:
    tags = subprocess.check_output(
        ["git", "tag", "--merged", "HEAD^", "--sort=-version:refname", "--list", "v*"], text=True
    ).splitlines()
    return tags[0] if tags else None


def links() -> int:
    tracked = {
        Path(p).resolve()
        for p in subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")
        if p
    }
    count = 0
    for page in tracked:
        if page.suffix != ".md":
            continue
        for address in re.findall(r"\]\(([^)]+)\)", page.read_text()):
            if address.startswith("https://"):
                continue
            path, _, heading = unquote(address).partition("#")
            target = (page.parent / path).resolve() if path else page
            if target not in tracked and not any(target in p.parents for p in tracked):
                raise ValueError(f"Нет цели {address} в {page.name}")
            if heading:
                titles = re.findall(r"^#+ (.*)$", target.read_text(), re.M)
                if heading not in {
                    re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in titles
                }:
                    raise ValueError(f"Нет раздела {heading} в {target.name}")
            count += 1
    return count


def coverage(receipts: Path) -> int:
    expected = set()
    for product in ("http", "ml"):
        document = json.loads(Path(f"docs/api/{product}.openapi.json").read_text())
        for path, methods in document["paths"].items():
            for method in methods:
                expected.add((product, method.upper(), path))
    observed = set()
    for receipt in receipts.read_text().splitlines():
        status, product, method, path, code = receipt.split()
        if status != "checked":
            raise ValueError(f"Ошибка контракта {method} {path}")
        if code.startswith("2"):
            observed.add((product, method, path))
    if expected != observed:
        raise ValueError(f"Не совпадают вызовы и контракты {sorted(expected ^ observed)}")
    return len(observed)


def validate(write: bool = False):
    specs = documents()
    tag = previous_release()
    for name, document in specs.items():
        path = Path(f"docs/api/{name}.openapi.json")
        if tag:
            old = subprocess.check_output(["git", "show", f"refs/tags/{tag}:{path}"])
            compatible(json.loads(old), document)
        data = json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        if write:
            path.write_text(data)
        elif path.read_text() != data:
            raise ValueError(f"Обновите схему и проверьте совместимость {path}")
    count = examples(specs["http"])
    print(f"Проверено схем {len(specs)}, примеров {count}, ссылок {links()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    validate(parser.parse_args().write)
