import os
import secrets
from uuid import uuid4

import psycopg

from procurement.adapters.files import S3
from procurement.runtime import database_url, endpoint


def check(objects: S3) -> None:
    prefix = "readiness-" + uuid4().hex
    data = secrets.token_bytes(128)
    key = uuid4().hex
    objects.ready()
    objects.put(prefix, key, data)
    try:
        if objects.get(prefix, key) != data:
            raise RuntimeError("Объект не прошёл контрольную проверку")
    finally:
        objects.delete(prefix, key)


if __name__ == "__main__":
    url = endpoint(os.environ["S3_ENDPOINT"])
    with psycopg.connect(database_url(os.environ["DATABASE_URL"]), connect_timeout=5) as conn:
        conn.execute("SELECT id FROM requests LIMIT 0")
        conn.execute("SELECT job FROM usage_entries LIMIT 0")
    check(S3(url, os.environ["S3_BUCKET"]))
    print("PostgreSQL и S3 доступны. Запись, чтение и удаление проверены")
