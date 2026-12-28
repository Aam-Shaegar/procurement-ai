import hashlib
import json
import os
from pathlib import Path

from scripts.install_config import load_keys, location, private
from scripts.install_engine import Installation, docker
from scripts.portability import validate_ticket


def profile(keys: dict) -> str:
    return hashlib.sha256(json.dumps(keys, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def installed_profile(app: Installation) -> str:
    api = json.loads((app.path / "api").read_text())
    archive_key = json.loads((app.path / "recovery").read_text())["BACKUP_KEY"]
    keys = {
        "org": app.state["org"],
        "login": app.state["login"],
        "zone": api["APP_ZONE"],
        "mfa": api["MFA_KEY"],
        "archive": archive_key,
    }
    keyring = app.path / "keyring.json"
    if keys["zone"] != app.state["zone"] or keyring.exists() and load_keys(keyring) != keys:
        raise ValueError("Настройки установки и комплект восстановления не совпадают")
    return profile(keys)


def separate(home: Path, folder: Path) -> None:
    if folder == home or folder.is_relative_to(home) or home.is_relative_to(folder):
        raise ValueError("Разделите папки копии и ключей установки")


def preflight(image: str, home: Path, folder: Path, keys: dict):
    separate(home, folder)
    private(folder)
    if not (folder / "data").is_dir() or (folder / "data").is_symlink():
        raise ValueError("Укажите папку снимка с каталогом data")
    result = docker(
        "run",
        "--rm",
        "--interactive",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--log-driver=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "-v",
        f"{folder}:/snapshot:ro",
        image,
        "recovery",
        "verify",
        "/snapshot/data",
        "--profile-stdin",
        capture=True,
        data=json.dumps({"key": keys["archive"], "profile": profile(keys)}).encode(),
    )
    report = json.loads(result)
    if not report["profiled"]:
        print("Прежний формат копии. Отдельно сверьте код, часовой пояс и комплект ключей источника")
    print("Копия проверена до создания установки", report["snapshot"])


def archive(app: Installation, action: str, folder: Path):
    path = location(folder)
    separate(app.path, path)
    data = None
    arguments = []
    if app.state.get("profiled"):
        data = json.dumps({"profile": installed_profile(app)}).encode()
        arguments.append("--profile-stdin")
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
    if action == "restore":
        arguments.extend(["--target", target, "--org=" + app.state["org"]])
    report = app.task(
        "recovery",
        "recovery",
        action,
        "/snapshot/data",
        *arguments,
        options=options,
        capture=True,
        data=data,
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
        if app.state.get("profiled") and not total.get("profiled"):
            raise ValueError("Снимок без подтверждения комплекта ключей")
        print("Копия создана и расшифрована для проверки", path)
    elif action == "verify":
        if not total.get("profiled"):
            print(
                "Прежний формат копии. Отдельно сверьте код, часовой пояс и комплект ключей источника"
            )
        print("Копия проверена")
    else:
        app.record(phase="quarantine")
        print("Данные восстановлены в изоляции. Сверьте заказы и выполните resume")


def resume(app: Installation, records: Path, ticket: str):
    if app.state["phase"] != "quarantine":
        raise ValueError("Нужна новая восстановленная установка после успешного сравнения снимков")
    validate_ticket(ticket)
    if app.state.get("operation") and ticket != app.state["operation"]:
        raise ValueError("Повторите сверку с прежним номером обращения")
    with records.open("rb") as stream:
        app.start_services("db", "objects", "files")
        app.record(operation=ticket)
        app.task("resume", "resume", "--org=" + app.state["org"], "--ticket=" + ticket, stdin=stream)
    app.record(phase="ready", operation=None)
    app.start()
    app.check()
