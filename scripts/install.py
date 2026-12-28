import argparse
import fcntl
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from scripts.install_config import (
    ROOT,
    binding,
    credentials,
    load_keys,
    location,
    networks,
    private,
    recovery_keys,
    save,
    tls_files,
)
from scripts.install_engine import Installation, certificates, prepare_images
from scripts.install_observe import probe, report
from scripts.install_recovery import archive, preflight, resume
from scripts.install_setup import instructions, wizard
from scripts.install_transfer import deliver, reopen, suspend
from scripts.install_upkeep import renew, upgrade
from scripts.portability import inspect_export


def create(path, args, keys, restore=False):
    if path.exists():
        raise ValueError("Каталог занят. Для действующей установки используйте start или status")
    address = binding(args.listen, args.port, args.domain, args.cert, args.key)
    override = networks(args.network)
    if args.ca and address["local"]:
        raise ValueError("Укажите сертификат и домен для собственной цепочки доверия")
    images = prepare_images(args.local_images)
    if restore:
        preflight(images["maintenance"], path, location(args.folder), keys)
    pairs = certificates(images)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        folder = Path(temp)
        state = {**credentials(folder, keys, restore), **address, "images": images}
        tls_files(folder, state, pairs, args.cert, args.key, args.ca)
        for file in ("company.yaml", "files.conf"):
            save(folder, file, (ROOT / "deploy" / file).read_text())
        if override:
            save(folder, "networks.json", override)
        save(folder, "instance.json", state, 0o600)
        if path.exists():
            raise ValueError("Установка уже создана")
        folder.rename(path)
    print("Сохраните отдельную защищённую копию файла восстановления", path / "keyring.json")
    print("Потеря этого файла не позволит восстановить архив и вторые факторы")


def server_options(parser, renewing=False):
    parser.add_argument("--listen", default=None if renewing else "127.0.0.1")
    parser.add_argument("--port", type=int, default=None if renewing else 18769)
    parser.add_argument("--domain")
    parser.add_argument("--cert", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--ca", type=Path)
    if not renewing:
        initial_options(parser)


def initial_options(parser):
    parser.add_argument(
        "--network",
        help="Свободный частный диапазон IPv4 /24 по согласованию с администратором сети",
    )
    image_option(parser)


def image_option(parser):
    parser.add_argument(
        "--local-images", action="store_true", help="Использовать проверенные локальные образы"
    )


def rate(value: str):
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("Нужна цена за ГиБ с точкой") from error


def timestamp(value: str):
    return datetime.fromisoformat(value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else ""))


def arguments():
    parser = argparse.ArgumentParser(description="Procurement AI для одной компании")
    parser.add_argument(
        "--home",
        type=Path,
        default=Path.home() / ".local/share/procurement-ai",
        help="Закрытая папка настроек и ключей этой установки",
    )
    commands = parser.add_subparsers(dest="action", required=True)
    initial_options(commands.add_parser("setup", help="Пошаговая настройка новой компании"))
    init = commands.add_parser("init", help="Подготовить новую компанию и запустить кабинет")
    server_options(init)
    init.add_argument("--org", required=True)
    init.add_argument("--login", default="director")
    init.add_argument("--zone", default="Europe/Moscow")
    commands.add_parser("start", help="Запустить или завершить прерванную настройку")
    commands.add_parser("stop", help="Остановить, сохранив данные и настройки")
    commands.add_parser("status", help="Состояние компонентов и адрес кабинета")
    commands.add_parser("check", help="Проверить сервисы, HTTPS, базу и хранилище")
    monitor = commands.add_parser("monitor", help="Снять показатели системы и проверить пороги")
    monitor.add_argument("--ledger", type=Path, help="Закрытый журнал JSONL")
    monitor.add_argument(
        "--durable-through", type=timestamp, help="Подтверждённая точка восстановления с часовым поясом"
    )
    monitor.add_argument("--rub-per-gib", type=rate, help="Стоимость хранения ГиБ за месяц в рублях")
    monthly = commands.add_parser("month", help="Оценить доступность по журналу проб")
    monthly.add_argument("period", help="Месяц UTC в формате ГГГГ-ММ")
    monthly.add_argument("ledger", type=Path)
    commands.add_parser("invite", help="Показать одноразовый код первого владельца на 30 минут")
    reset = commands.add_parser(
        "recover-owner",
        help="Отозвать доступ и выдать код действующему владельцу после проверки личности",
    )
    reset.add_argument("--login", required=True)
    reset.add_argument("--ticket", required=True)
    reset.add_argument("--identity-checked", action="store_true", required=True)
    commands.add_parser("backup", help="Создать зашифрованную копию").add_argument("folder", type=Path)
    commands.add_parser("verify", help="Проверить зашифрованную копию").add_argument(
        "folder", type=Path
    )
    restore = commands.add_parser("restore", help="Восстановить в отдельную новую установку")
    server_options(restore)
    restore.add_argument("folder", type=Path)
    restore.add_argument("--keyring", type=Path, required=True)
    reopen = commands.add_parser("resume", help="Сверить заказы и открыть восстановленную компанию")
    reopen.add_argument("--records", type=Path, required=True)
    reopen.add_argument("--ticket", required=True)
    pause = commands.add_parser("suspend", help="Приостановить доступ и отозвать сеансы")
    pause.add_argument("--ticket", required=True)
    export = commands.add_parser("export", help="Выгрузить данные приостановленной компании")
    export.add_argument("folder", type=Path)
    export.add_argument("--ticket", required=True)
    verify = commands.add_parser("verify-export", help="Сверить выгрузку клиента без доступа к серверу")
    verify.add_argument("folder", type=Path, help="Каталог с manifest.json")
    verify.add_argument(
        "--sha256", required=True, help="Полученная отдельно контрольная сумма manifest.json"
    )
    enable = commands.add_parser("reopen", help="Возобновить доступ после временной приостановки")
    enable.add_argument("--ticket", required=True)
    enable.add_argument("--records", type=Path)
    server_options(
        commands.add_parser("renew", help="Заменить сертификаты или адрес кабинета"), renewing=True
    )
    update = commands.add_parser("upgrade", help="Создать копию и обновить установку с проверкой")
    update.add_argument("--backup", required=True, type=Path)
    image_option(update)
    return parser.parse_args()


def run(args):
    os.umask(0o077)
    if args.action == "month":
        report(args.ledger, args.period)
        return
    if args.action == "verify-export":
        print(json.dumps(inspect_export(location(args.folder), args.sha256)))
        return
    path = location(args.home)
    if args.action == "setup":
        try:
            selected = wizard(path, args)
        except (EOFError, KeyboardInterrupt):
            print("Установка отменена. Данные не создавались.")
            return
        if not selected:
            return
        args, keys = selected
        create(path, args, keys)
    elif args.action == "init":
        create(path, args, recovery_keys(args.org, args.login, args.zone))
    elif args.action == "restore":
        private(location(args.folder))
        create(path, args, load_keys(args.keyring), restore=True)
    private(path)
    if args.action == "monitor":
        app = Installation(path, json.loads((path / "instance.json").read_text()))
        probe(app, args.ledger, args.rub_per_gib, args.durable_through)
        return
    with (path / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        app = Installation(path, json.loads((path / "instance.json").read_text()))
        if args.action in ("init", "start", "setup"):
            app.start()
            if args.action == "setup":
                app.check()
                instructions(path, app.state["local"])
        elif args.action == "stop":
            app.compose("stop")
        elif args.action == "check":
            app.check()
        elif args.action == "status":
            app.compose("ps", "--all")
            print("Этап", app.state["phase"], "· версия", app.state["release"])
            app.info()
        elif args.action == "invite":
            app.invite()
        elif args.action == "recover-owner":
            app.health()
            app.task(
                "onboard",
                "onboard",
                "--org=" + app.state["org"],
                "--login=" + args.login,
                "--recover-owner=" + args.ticket,
                "--identity-checked",
            )
        elif args.action in ("backup", "verify"):
            archive(app, args.action, args.folder)
        elif args.action == "restore":
            app.provision(empty=True)
            archive(app, "restore", args.folder)
        elif args.action == "resume":
            resume(app, args.records, args.ticket)
        elif args.action == "suspend":
            suspend(app, args.ticket)
        elif args.action == "export":
            print(json.dumps(deliver(app, args.ticket, args.folder)))
        elif args.action == "reopen":
            reopen(app, args.ticket, args.records)
        elif args.action == "renew":
            renew(app, args)
        elif args.action == "upgrade":
            upgrade(app, location(args.backup), args.local_images)


if __name__ == "__main__":
    try:
        run(arguments())
    except subprocess.CalledProcessError:
        sys.exit("Docker не завершил команду. Проверьте сообщения выше и состояние через status")
    except (OSError, ValueError, KeyError) as error:
        sys.exit("Установка остановлена. " + str(error))
