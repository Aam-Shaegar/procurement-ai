import json
import os
from pathlib import Path

from scripts.install_config import location, private
from scripts.install_engine import Installation


def archive(app: Installation, action: str, folder: Path):
    path = location(folder)
    if path == app.path or path.is_relative_to(app.path) or app.path.is_relative_to(path):
        raise ValueError("Разделите папки копии и ключей установки")
    if action == "backup":
        if app.state["phase"] != "ready":
            raise ValueError("Для создания копии нужна запущенная установка")
        path.mkdir(mode=0o700, parents=True, exist_ok=False)
    if action == "restore" and app.state["phase"] != "restoring":
        raise ValueError("Восстановление возможно только в новой установке")
    private(path)
    mode = "rw" if action == "backup" else "ro"
    options = ["--user", f"{os.getuid()}:{os.getgid()}", "-v", f"{path}:/snapshot:{mode}"]
    target = f"{app.state['db']}/{app.state['bucket']}"
    arguments = ["--target", target] if action == "restore" else []
    report = app.task(
        "recovery", "recovery", action, "/snapshot/data", *arguments, options=options, capture=True
    )
    total = json.loads(report)
    print(
        "Снимок",
        total["snapshot"],
        "· таблиц",
        total["tables"],
        "· файлов",
        total["files"],
        "· заказов",
        total["drafts"],
        "· приёмок",
        total["acceptances"],
    )
    if action == "backup":
        print("Копия создана и расшифрована для проверки", path)
    elif action == "verify":
        print("Копия проверена")
    else:
        app.record(phase="quarantine")
        print("Данные восстановлены в изоляции. Сверьте заказы и выполните resume")


def resume(app: Installation, records: Path, ticket: str):
    if app.state["phase"] != "quarantine":
        raise ValueError("Нужна новая восстановленная установка после успешного сравнения снимков")
    with records.open("rb") as stream:
        app.start_services("db", "objects", "files")
        app.task("resume", "resume", "--org", app.state["org"], "--ticket", ticket, stdin=stream)
    app.record(phase="ready")
    app.start()
