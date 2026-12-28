import argparse
import shlex
import sys
from pathlib import Path

from scripts.install_config import ROOT, binding, networks, recovery_keys, verify_tls


def answer(prompt: str, default: str = "") -> str:
    label = f"{prompt} [{default}] " if default else prompt + " "
    value = input(label).strip() or default
    if not value:
        raise ValueError(f"Заполните поле «{prompt}»")
    return value


def command(home: Path, action: str) -> str:
    return shlex.join([sys.executable, "-m", "scripts.install", "--home", str(home), action])


def wizard(home: Path, options: argparse.Namespace) -> tuple[argparse.Namespace, dict] | None:
    if home.exists():
        raise ValueError("Каталог занят. Для просмотра установки выполните " + command(home, "status"))
    networks(options.network)
    print("Новая компания · Procurement AI")
    print("Шаг 1 из 3 · Владелец и рабочий день")
    print("Для кода используйте латинские буквы, цифры, дефис или подчёркивание.")
    print("Название, первый склад и пароль владелец задаст в кабинете.")
    org = answer("Код компании")
    login = answer("Логин владельца", "director")
    zone = answer("Часовой пояс", "Europe/Moscow")
    keys = recovery_keys(org, login, zone)
    print("Шаг 2 из 3 · Доступ")
    print("1  Только на этом компьютере для проверки")
    print("2  По домену компании с вашим сертификатом HTTPS")
    mode = answer("Выберите 1 или 2", "1")
    if mode not in ("1", "2"):
        raise ValueError("Допустимы только 1 и 2")
    listen = "127.0.0.1"
    domain = cert = secret = ca = None
    if mode == "2":
        listen = answer("IPv4-адрес интерфейса сервера")
        domain = answer("Домен без https:// и порта").lower()
        cert = Path(answer("Путь к файлу цепочки PEM")).expanduser()
        secret = Path(answer("Путь к файлу закрытого ключа PEM")).expanduser()
        custom = input(
            "Путь к корневому сертификату компании или Enter для системного доверия "
        ).strip()
        ca = Path(custom).expanduser() if custom else None
    raw = answer("Порт HTTPS", "18769" if mode == "1" else "8443")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 5:
        raise ValueError("Укажите порт от 1 до 65535")
    port = int(raw)
    address = binding(listen, port, domain, cert, secret)
    if domain and cert and secret:
        verify_tls(cert, secret, ca, domain)
    print("Шаг 3 из 3 · Проверьте параметры")
    print("Код компании", org, "· владелец", login, "· часовой пояс", zone)
    print("Закрытая папка настроек", home)
    print("Адрес", f"https://{address['host']}:{port}/", "· интерфейс", listen)
    if listen == "0.0.0.0":
        print("Вы выбрали все сетевые интерфейсы. Ограничьте входящие подключения до запуска.")
    if (ROOT / "images.json").exists():
        print("Образы из автономного комплекта")
    elif options.local_images:
        print("Образы из локального хранилища Docker")
    else:
        print("Сборка из исходников с загрузкой зависимостей через интернет")
    if options.network:
        print("Диапазон внутренних сетей", options.network)
    print("Первое приглашение выпускается отдельно. Учебные данные не добавляются.")
    if input("Введите «да» для установки или нажмите Enter для отмены ").strip().casefold() != "да":
        print("Установка отменена. Данные не создавались.")
        return None
    return argparse.Namespace(
        **vars(options),
        listen=listen,
        port=port,
        domain=domain,
        cert=cert,
        key=secret,
        ca=ca,
    ), keys


def instructions(home: Path, local: bool):
    print("Кабинет проверен. Сохраните ключи восстановления отдельно от резервных копий.")
    if local:
        print("Настройте доверие в отдельном профиле браузера к файлу", home / "site-ca")
    print("Для подключения владельца в закрытом терминале выполните")
    print(command(home, "invite"))
    print("В кабинете выберите «Ввести приглашение». Код действует 30 минут.")
    print("Проверить состояние можно командой")
    print(command(home, "status"))
