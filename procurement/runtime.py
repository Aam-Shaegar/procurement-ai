import os
from collections.abc import Mapping
from urllib.parse import urlsplit


def secure() -> bool:
    environment = os.getenv("APP_ENV", "production")
    if environment not in {"lab", "test", "staging", "production"}:
        raise ValueError("Неизвестный контур")
    return environment in {"staging", "production"}


def database_url(value: str) -> str:
    from psycopg.conninfo import conninfo_to_dict

    params = conninfo_to_dict(value)
    hosts = str(params.get("host") or "").split(",")
    socket = len(hosts) == 1 and hosts[0].startswith("/") and not params.get("hostaddr")
    if secure() and (
        not all(hosts)
        or params.get("service")
        or not socket
        and (params.get("sslmode") != "verify-full" or any(h.startswith("/") for h in hosts))
    ):
        raise ValueError("Для PostgreSQL укажите host и sslmode=verify-full либо закрытый Unix-сокет")
    return value


def endpoint(value: str) -> str:
    uri = urlsplit(value)
    if (
        uri.scheme not in ({"https"} if secure() else {"http", "https"})
        or not uri.hostname
        or uri.username is not None
        or uri.password is not None
        or uri.fragment
        or uri.query
        or "\\" in value
        or any(c.isspace() for c in value)
    ):
        raise ValueError(
            "Нужен адрес сервиса без реквизитов и параметров, на стенде и в работе требуется HTTPS"
        )
    if uri.port == 0:
        raise ValueError("Недопустимый порт")
    return value


def verify(settings: Mapping[str, str]) -> None:
    for key in (
        "DATABASE_URL",
        "MIGRATION_URL",
        "CONTRACT_DSN",
        "MONITOR_DSN",
        "LIFECYCLE_DSN",
        "EXPORT_DSN",
        "BACKUP_DSN",
        "RESTORE_DSN",
    ):
        if key in settings:
            database_url(settings[key])
    for key in ("S3_ENDPOINT", "ML_URL"):
        if settings.get(key):
            endpoint(settings[key])
    if settings.get("ML_URL") and len(settings.get("ML_TOKEN", "")) < 24:
        raise ValueError("Для инференса нужен отдельный ключ")
