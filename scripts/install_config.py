import base64
import ipaddress
import json
import os
import re
import secrets
import ssl
import stat
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "0.2.0-rc.1"
BASE_IMAGES = {
    "database": "postgres:18.7-alpine@sha256:8b91ad9fee480dd9c050dd82285299bd6922db2a7cf19afb00fdb936ec561ce5",
    "objects": "chrislusf/seaweedfs:4.59@sha256:99e4fa17c0e5e449e75faa67957a6216b4c342f9c5ab868474c25d5f028c3aef",
}
COMPONENTS = ("backend", "maintenance", "web")


def location(path: Path) -> Path:
    path = path.expanduser()
    if path.is_symlink() or any(ch in str(path.resolve()) for ch in "\n\r:$"):
        raise ValueError("Укажите отдельную папку без ссылок и служебных символов")
    resolved = path.resolve()
    if resolved.is_relative_to(ROOT) and not resolved.is_relative_to(ROOT / ".local"):
        raise ValueError("Храните данные вне исходного кода")
    return resolved


def private(path: Path):
    info = path.stat()
    if path.is_symlink() or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError(f"Доступ к {path.name} должен быть только у владельца установки")


def save(folder: Path, name: str, data, mode=0o444):
    raw = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, sort_keys=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as handle:
        handle.write(raw.encode())
        handle.flush()
        os.fchmod(handle.fileno(), mode)
        os.fsync(handle.fileno())
    os.replace(handle.name, folder / name)


def key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def recovery_keys(org: str, login: str, zone: str) -> dict:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", org):
        raise ValueError(
            "Код компании должен содержать 1–64 латинские буквы, цифры, дефис или подчёркивание"
        )
    if not re.fullmatch(r"[\w.:-]{1,96}", login) or login in {".", ".."}:
        raise ValueError("Укажите корректный логин владельца")
    try:
        ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValueError("Проверьте часовой пояс, например Europe/Moscow") from error
    return {"org": org, "login": login, "zone": zone, "mfa": key(), "archive": key()}


def load_keys(path: Path) -> dict:
    private(path)
    keys = json.loads(path.read_text())
    if (
        not isinstance(keys, dict)
        or set(keys) != {"org", "login", "zone", "mfa", "archive"}
        or not all(isinstance(value, str) for value in keys.values())
    ):
        raise ValueError("Проверьте файл ключей восстановления")
    recovery_keys(keys["org"], keys["login"], keys["zone"])
    if keys["mfa"] == keys["archive"] or any(
        not re.fullmatch(r"[A-Za-z0-9_-]{43}=", keys[name]) for name in ("mfa", "archive")
    ):
        raise ValueError("Неправильные ключи восстановления")
    return keys


def binding(listen: str, port: int, domain: str | None, certificate: Path | None, secret: Path | None):
    address = ipaddress.IPv4Address(listen)
    if not 1 <= port <= 65535 or address.is_multicast or address.is_reserved:
        raise ValueError("Проверьте адрес и порт")
    if bool(domain) or certificate or secret:
        if not (domain and certificate and secret):
            raise ValueError("Укажите вместе имя сервера, цепочку сертификата и закрытый ключ")
        if len(domain) > 253 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in domain.lower().split(".")
        ):
            raise ValueError("Укажите только DNS-имя сервера в ASCII")
    elif not address.is_loopback:
        raise ValueError("Для сетевого доступа необходим собственный сертификат HTTPS")
    return {
        "listen": listen,
        "port": port,
        "host": domain.lower() if domain else "localhost",
        "local": not domain,
    }


def networks(block: str | None) -> dict:
    if not block:
        return {}
    subnet = ipaddress.IPv4Network(block)
    if subnet.prefixlen != 24 or not any(
        subnet.subnet_of(ipaddress.IPv4Network(pool))
        for pool in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        raise ValueError("Для трёх сетей нужен свободный частный диапазон IPv4 /24")
    parts = iter(subnet.subnets(new_prefix=26))
    return {
        "networks": {
            name: {"ipam": {"config": [{"subnet": str(next(parts))}]}}
            for name in ("backend", "vault", "ingress")
        }
    }


def operation_keys(folder: Path, db: str):
    profile = json.loads((folder / "provision").read_text())
    for name in ("monitor", "lifecycle", "export"):
        key = name.upper() + "_PASSWORD"
        if key not in profile:
            profile[key] = secrets.token_urlsafe(32)
    save(folder, "provision", profile)
    socket = f"host=/var/run/postgresql dbname={db}"
    for name in ("monitor", "lifecycle"):
        dsn = f"{socket} user=procurement_{name} password={profile[name.upper() + '_PASSWORD']}"
        save(folder, name, {name.upper() + "_DSN": dsn})
    bucket = profile["S3_BUCKET"]
    identities = json.loads((folder / "objects").read_text())
    existing = [entry for entry in identities["identities"] if entry["name"] == "export"]
    if not existing:
        access = {"accessKey": secrets.token_hex(10), "secretKey": secrets.token_urlsafe(32)}
        identities["identities"].append(
            {"name": "export", "credentials": [access], "actions": ["Read:" + bucket]}
        )
        save(folder, "objects", identities)
    else:
        if (
            len(existing) != 1
            or existing[0]["actions"] != ["Read:" + bucket]
            or len(existing[0]["credentials"]) != 1
        ):
            raise ValueError("Проверьте права чтения оригиналов")
        access = existing[0]["credentials"][0]
    save(
        folder,
        "export",
        {
            "EXPORT_DSN": f"{socket} user=procurement_export password={profile['EXPORT_PASSWORD']}",
            "AWS_ACCESS_KEY_ID": access["accessKey"],
            "AWS_SECRET_ACCESS_KEY": access["secretKey"],
            **{
                key: profile[key]
                for key in (
                    "S3_BUCKET",
                    "S3_ENDPOINT",
                    "AWS_DEFAULT_REGION",
                    "AWS_EC2_METADATA_DISABLED",
                    "AWS_CA_BUNDLE",
                )
            },
        },
    )


def credentials(folder: Path, keys: dict, restore: bool) -> dict:
    uid = secrets.token_hex(8)
    db = "pa_" + uid + ("_restore" if restore else "")
    bucket = "pa-" + uid + ("-restore" if restore else "")
    master = {"accessKey": secrets.token_hex(10), "secretKey": secrets.token_urlsafe(32)}
    app = {"accessKey": secrets.token_hex(10), "secretKey": secrets.token_urlsafe(32)}
    superuser = secrets.token_urlsafe(32)
    password = secrets.token_urlsafe(32)
    socket = f"host=/var/run/postgresql dbname={db}"
    admin = f"{socket} user=postgres password={superuser}"
    core = {
        "DATABASE_URL": f"{socket} user=procurement_app password={password}",
        "APP_ZONE": keys["zone"],
    }
    storage = {
        "S3_BUCKET": bucket,
        "S3_ENDPOINT": "https://files:8443",
        "AWS_ACCESS_KEY_ID": app["accessKey"],
        "AWS_SECRET_ACCESS_KEY": app["secretKey"],
        "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_EC2_METADATA_DISABLED": "true",
        "AWS_CA_BUNDLE": "/run/secrets/files-ca",
    }
    common = {**core, **storage}
    save(folder, "keyring.json", keys, 0o400)
    save(folder, "db", superuser)
    save(
        folder,
        "objects",
        {
            "identities": [
                {
                    "name": "init",
                    "credentials": [master],
                    "actions": ["Admin", "Read", "Write", "List", "Tagging"],
                },
                {
                    "name": "app",
                    "credentials": [app],
                    "actions": [f"{op}:{bucket}" for op in ("Read", "Write", "List")],
                },
            ]
        },
    )
    save(
        folder,
        "provision",
        {
            **common,
            "MIGRATION_URL": admin,
            "APP_PASSWORD": password,
            "SETUP_ID": master["accessKey"],
            "SETUP_SECRET": master["secretKey"],
        },
    )
    operation_keys(folder, db)
    save(folder, "onboard", core)
    save(folder, "api", {**common, "MFA_KEY": keys["mfa"]})
    save(folder, "worker", {**common, "WORKER_ORGS": keys["org"]})
    save(folder, "probe", common)
    save(
        folder,
        "recovery",
        {
            **storage,
            "BACKUP_DSN": admin,
            "BACKUP_KEY": keys["archive"],
            **({"RESTORE_DSN": admin} if restore else {}),
        },
    )
    save(folder, "resume", {"RESTORE_DSN": admin} if restore else {})
    return {
        "project": "procurement-company-" + uid,
        "db": db,
        "bucket": bucket,
        "org": keys["org"],
        "login": keys["login"],
        "zone": keys["zone"],
        "release": RELEASE,
        "storage_images": BASE_IMAGES,
        "phase": "restoring" if restore else "new",
        "profiled": True,
    }


def verify_tls(cert: Path, secret: Path, ca: Path | None, hostname: str):
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, secret, password=b"")
    client = ssl.create_default_context(cafile=ca)
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    source = client.wrap_bio(incoming, outgoing, server_hostname=hostname)
    target = server.wrap_bio(outgoing, incoming, server_side=True)
    for _ in range(10):
        for peer in (source, target):
            try:
                peer.do_handshake()
            except ssl.SSLWantReadError:
                continue
        if source.version() and target.version():
            return
    raise ValueError("Не удалось проверить цепочку сертификата")


def tls_files(
    folder: Path, state: dict, pairs: dict, cert: Path | None, secret: Path | None, ca: Path | None
):
    site = pairs["localhost"]
    if not state["local"]:
        if not (cert and secret):
            raise ValueError("Требуется ключ и сертификат компании")
        site = {"cert": cert.read_text(), "key": secret.read_text(), "ca": ca.read_text() if ca else ""}
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path = Path(temp)
        for prefix, values in (("site", site), ("files", pairs["files"])):
            for kind in ("key", "ca", "cert"):
                save(path, prefix + "-" + kind, values[kind])
            verify_tls(
                path / (prefix + "-cert"),
                path / (prefix + "-key"),
                path / (prefix + "-ca") if values["ca"] else None,
                state["host"] if prefix == "site" else "files",
            )
        tls = [
            "listen 8443 ssl;",
            "ssl_certificate /run/secrets/site-cert;",
            "ssl_certificate_key /run/secrets/site-key;",
            "ssl_protocols TLSv1.2 TLSv1.3;",
            "ssl_session_tickets off;",
            "ssl_session_cache shared:TLS:5m;",
        ]
        if not state["local"]:
            tls.extend(
                [
                    f'if ($host != "{state["host"]}") {{ return 421; }}',
                    'add_header Strict-Transport-Security "max-age=31536000" always;',
                ]
            )
        save(path, "site.conf", "\n".join(tls) + "\n")
        for item in path.iterdir():
            os.replace(item, folder / item.name)
