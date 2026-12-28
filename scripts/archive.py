import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from cryptography.fernet import Fernet
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from procurement.adapters.files import LIMIT, S3
from procurement.runtime import database_url

SIZE = 1024 * 1024
FIELDS = {
    "host": "PGHOST",
    "port": "PGPORT",
    "user": "PGUSER",
    "hostaddr": "PGHOSTADDR",
    "sslmode": "PGSSLMODE",
    "sslrootcert": "PGSSLROOTCERT",
    "sslcert": "PGSSLCERT",
    "sslkey": "PGSSLKEY",
    "passfile": "PGPASSFILE",
    "sslcrl": "PGSSLCRL",
    "channel_binding": "PGCHANNELBINDING",
    "target_session_attrs": "PGTARGETSESSIONATTRS",
    "connect_timeout": "PGCONNECT_TIMEOUT",
    "gssencmode": "PGGSSENCMODE",
}


def fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def new_folder(folder: Path) -> None:
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    folder.chmod(0o700)


@contextmanager
def pg_environment(dsn: str):
    params = conninfo_to_dict(database_url(dsn))
    db = str(params.pop("dbname", ""))
    password = str(params.pop("password", ""))
    if (
        not re.fullmatch(r"[a-zA-Z0-9_-]+", db)
        or not params.get("host")
        or not params.get("user")
        or set(params) - FIELDS.keys()
        or "\n" in password
        or "\r" in password
    ):
        raise ValueError("Нужен явный DSN обслуживания с именем сервера, логином и именем БД")
    env = {
        "PATH": os.environ["PATH"],
        "PGCONNECT_TIMEOUT": "5",
        "PGCLIENTENCODING": "UTF8",
        **{FIELDS[key]: str(val) for key, val in params.items()},
    }
    with tempfile.TemporaryDirectory() as work:
        if password:
            path = Path(work) / "credentials"
            with path.open("x") as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write("*:*:*:*:" + password.replace("\\", "\\\\").replace(":", "\\:") + "\n")
            env["PGPASSFILE"] = str(path)
        yield db, env


def tables(conn) -> list[str]:
    return [
        t[0]
        for t in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
        )
    ]


def snapshot(conn) -> dict:
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    conn.execute("SET LOCAL DateStyle TO 'ISO,YMD'")
    hashes = {}
    for table in tables(conn):
        key = sql.Identifier(table)
        query = sql.SQL(
            'COPY (SELECT row_to_json(t)::text COLLATE "C" AS doc FROM public.{} t ORDER BY doc) TO STDOUT'
        ).format(key)
        digest = hashlib.sha256()
        count = 0
        with conn.cursor().copy(query) as rows:
            for row in rows:
                digest.update(row)
                count += 1
        hashes[table] = [count, digest.hexdigest()]
    return hashes


def sources(conn):
    return [
        {"org": org, "digest": digest, "length": length}
        for org, digest, length in conn.execute(
            "SELECT org,digest,length FROM files ORDER BY org,digest"
        )
    ]


def validate_file(item: dict, data: bytes):
    if (
        not re.fullmatch(r"[\w-]{1,64}", item["org"])
        or not 0 < len(data) <= LIMIT
        or item["length"] != len(data)
        or fingerprint(data) != item["digest"]
    ):
        raise ValueError("Размер, организация или контрольная сумма исходного файла не совпали")


class Archive:
    def __init__(self, path: Path, key: bytes, profile: str = ""):
        if profile and not re.fullmatch(r"[a-f0-9]{64}", profile):
            raise ValueError("Проверьте идентификатор комплекта восстановления")
        self.path = path
        self.cipher = Fernet(key)
        self.profile = profile

    def put(self, name: str, data: bytes) -> str:
        with (self.path / name).open("xb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(self.cipher.encrypt(data))
            handle.flush()
            os.fsync(handle.fileno())
        return fingerprint(data)

    def read(self, name: str) -> bytes:
        file = self.path / name
        if not file.is_file() or file.is_symlink():
            raise ValueError("Недопустимый элемент копии")
        return self.cipher.decrypt(file.read_bytes())

    def stream(self, manifest: dict) -> Iterator[bytes]:
        if not manifest["parts"] or manifest["format"] != 1:
            raise ValueError("Неподдерживаемый формат")
        for index, digest in enumerate(manifest["parts"]):
            part = self.read(f"db-{index}")
            if fingerprint(part) != digest:
                raise ValueError("Части копии БД не совпадают с манифестом")
            yield part

    def files(self, manifest: dict):
        for index, item in enumerate(manifest["objects"]):
            data = self.read(f"file-{index}")
            validate_file(item, data)
            yield item, data

    def inspect(self):
        manifest = json.loads(self.read("manifest"))
        if "profile" in manifest and (not self.profile or manifest["profile"] != self.profile):
            raise ValueError("Комплект восстановления не соответствует снимку")
        for _ in self.stream(manifest):
            pass
        for _ in self.files(manifest):
            pass
        return manifest

    def create(self, dsn: str, objects: S3) -> dict:
        new_folder(self.path)
        with pg_environment(dsn) as (db, env), psycopg.connect(dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            conn.execute("SET LOCAL row_security=off")
            reference = conn.execute("SELECT pg_export_snapshot(),transaction_timestamp()").fetchone()
            if not reference:
                raise ValueError("Не удалось получить общую точку копирования")
            point, stamp = reference
            rows = snapshot(conn)
            if not rows.get("migrations") or not rows.get("receipts"):
                raise ValueError("Нужна база Procurement AI")
            items = sources(conn)
            parts: list[str] = []
            command = [
                "pg_dump",
                "--no-password",
                "--format=custom",
                "--snapshot",
                point,
                "--dbname",
                db,
            ]
            with subprocess.Popen(command, stdout=subprocess.PIPE, env=env) as proc:
                if proc.stdout is None:
                    raise RuntimeError("Нет потока копии")
                with proc.stdout:
                    while data := proc.stdout.read(SIZE):
                        parts.append(self.put(f"db-{len(parts)}", data))
                if proc.wait() != 0 or not parts:
                    raise RuntimeError("pg_dump не завершился успешно")
        for index, item in enumerate(items):
            data = objects.get(item["org"], item["digest"])
            validate_file(item, data)
            self.put(f"file-{index}", data)
        manifest = {
            "format": 1,
            "snapshot": stamp.astimezone(UTC).isoformat(),
            "finished": datetime.now(UTC).isoformat(),
            "source": db,
            "bucket": objects.bucket,
            "parts": parts,
            "objects": items,
            "tables": rows,
        }
        if self.profile:
            manifest["profile"] = self.profile
        self.put("manifest", json.dumps(manifest, sort_keys=True).encode())
        return self.inspect()
