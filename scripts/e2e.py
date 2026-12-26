import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

from procurement.repository.migrate import migrate


def run() -> None:
    if (
        "_test" not in os.environ["TEST_DSN"]
        or "_test" not in os.environ["TEST_ADMIN_DSN"]
        or not os.environ["S3_BUCKET"].endswith("-test")
    ):
        raise ValueError("Нужны отдельная тестовая БД и бакет")
    migrate(os.environ["TEST_ADMIN_DSN"])
    with tempfile.TemporaryDirectory() as work:
        org = "test" + uuid4().hex[:12]
        file = str(Path(work) / "users.json")
        port = os.getenv("E2E_PORT", "18766")
        url = "http://127.0.0.1:" + port
        env = {
            **os.environ,
            "DATABASE_URL": os.environ["TEST_DSN"],
            "APP_ENV": "test",
            "WORKER_ORGS": org,
            "E2E_USERS": file,
            "E2E_URL": url,
            "MFA_KEY": Fernet.generate_key().decode(),
        }
        subprocess.run(
            [sys.executable, "-m", "scripts.demo", "--org", org, "--out", file], check=True, env=env
        )
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "procurement.app:create",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                port,
                "--no-access-log",
            ],
            env=env,
        )
        worker = subprocess.Popen([sys.executable, "-m", "procurement.worker"], env=env)
        try:
            for _ in range(80):
                if process.poll() is not None or worker.poll() is not None:
                    raise RuntimeError("Сервис не запустился")
                try:
                    if httpx.get(url + "/ready", timeout=2).status_code == 200:
                        break
                except httpx.TransportError:
                    time.sleep(0.25)
            else:
                raise RuntimeError("Нет готовности API")
            subprocess.run(["npm", "run", "e2e"], cwd="web", env=env, check=True)
        finally:
            for child in (worker, process):
                child.terminate()
                child.wait(timeout=15)


if __name__ == "__main__":
    run()
