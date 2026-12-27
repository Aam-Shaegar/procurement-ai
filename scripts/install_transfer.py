import json
import os
from contextlib import nullcontext
from pathlib import Path

from scripts.install_config import location, save
from scripts.install_engine import Installation
from scripts.portability import inspect_export, validate_ticket

BLOCKED = {
    "busy": "Дождитесь завершения заданий или отмените их в кабинете",
    "unconfirmed": "Сверьте заказы, проведённые документы и квитанции до приостановки",
    "inactive": "Компания не активирована либо уже приостановлена",
}


def operation(app: Installation, action: str, ticket: str, records: Path | None = None) -> str:
    params = ["lifecycle", action, "--org=" + app.state["org"], "--ticket=" + ticket]
    if records:
        params.append("--records")
    with records.open("rb") if records else nullcontext() as stream:
        result = json.loads(app.task("lifecycle", *params, stdin=stream, capture=True))
    if result["ticket"] != ticket:
        raise ValueError("Номер обращения не совпал")
    return result["state"]


def check_state(app: Installation, ticket: str, initial: str, pending: str):
    validate_ticket(ticket)
    if app.state["phase"] not in (initial, pending):
        raise ValueError("Проверьте этап установки командой status")
    if app.state["phase"] == pending and app.state.get("operation") != ticket:
        raise ValueError("Для повтора укажите прежний номер обращения")
    if not (app.path / "lifecycle").is_file():
        raise ValueError("Сначала выполните upgrade из нового комплекта")
    app.assert_volumes()


def suspend(app: Installation, ticket: str):
    check_state(app, ticket, "ready", "suspending")
    app.start_services("db")
    if app.state["phase"] == "ready":
        stage = operation(app, "prepare", ticket)
        if stage != "available":
            raise ValueError(BLOCKED.get(stage, "Не удалось проверить готовность к остановке"))
        app.record(phase="suspending", operation=ticket)
    app.stop_app()
    state = operation(app, "suspend", ticket)
    if state in ("busy", "unconfirmed"):
        app.record(phase="ready", operation=None)
        app.start()
        raise ValueError(BLOCKED[state])
    if state != "suspended":
        raise ValueError("Приостановка не подтверждена. Сверьте состояние и повторите suspend")
    app.record(phase="suspended", operation=None)
    print("Доступ приостановлен. Сеансы, приглашения и ключи коннектора отозваны.")


def reopen(app: Installation, ticket: str, records: Path | None):
    check_state(app, ticket, "suspended", "reopening")
    if app.state["db"].endswith("_restore") != bool(records):
        raise ValueError(
            "Для восстановленной базы нужен --records. В исходной базе опустите этот параметр"
        )
    if records and not records.is_file():
        raise ValueError("Укажите файл сверки заказов")
    app.start_services("db")
    app.record(phase="reopening", operation=ticket)
    state = operation(app, "reopen", ticket, records)
    if state != "resumed":
        raise ValueError("Открытие не подтверждено. Повторите reopen")
    app.record(phase="ready", operation=None)
    app.start()
    app.check()
    print("Компания снова доступна. При необходимости перевыпустите ключ обмена и приглашения.")


def deliver(app: Installation, ticket: str, folder: Path) -> dict:
    validate_ticket(ticket)
    if app.state["phase"] != "suspended":
        raise ValueError("Сначала приостановите компанию командой suspend")
    path = location(folder)
    if path.exists() or path.is_relative_to(app.path):
        raise ValueError("Нужна новая папка вне каталога настроек")
    app.start_services("db", "objects", "files")
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    options = ["--user", f"{os.getuid()}:{os.getgid()}", "-v", f"{path}:/transfer:rw"]
    result = json.loads(
        app.task(
            "export",
            "export",
            "--org=" + app.state["org"],
            "--ticket=" + ticket,
            options=options,
            capture=True,
        )
    )
    report = inspect_export(path / "data", result["manifest_sha256"])
    receipt = {**report, "ticket": ticket}
    if result != receipt or result["org"] != app.state["org"]:
        raise ValueError("Не совпадают итоги выгрузки")
    save(path, "receipt.json", receipt, 0o600)
    return receipt
