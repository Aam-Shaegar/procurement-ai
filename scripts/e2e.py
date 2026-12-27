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
        company = "new" + uuid4().hex[:12]
        catalog = "catalog" + uuid4().hex[:10]
        file = str(Path(work) / "users.json")
        port = os.getenv("E2E_PORT", "18766")
        url = "http://127.0.0.1:" + port
        env = {
            **os.environ,
            "DATABASE_URL": os.environ["TEST_DSN"],
            "APP_ENV": "test",
            "WORKER_ORGS": ",".join((org, company, catalog)),
            "E2E_USERS": file,
            "E2E_AUDIT": str(Path(work, "checked")),
            "E2E_URL": url,
            "MFA_KEY": Fernet.generate_key().decode(),
        }
        for name, tenant in (("E2E_INVITE", company), ("E2E_CATALOG_INVITE", catalog)):
            code = subprocess.check_output(
                [sys.executable, "-m", "procurement.onboard", "--org", tenant, "--login", "director"],
                env=env,
                text=True,
            ).strip()
            welcome = Path(work, name)
            welcome.write_text(code)
            env[name] = str(welcome)
        subprocess.run(
            [sys.executable, "-m", "scripts.demo", "--org", org, "--out", file, "--previous"],
            check=True,
            env=env,
        )
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "tests.wire:create",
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
            receipts = Path(env["E2E_AUDIT"]).read_text().splitlines()
            failed = [line for line in receipts if not line.startswith("checked ")]
            if failed or not receipts:
                raise RuntimeError(f"Ответы кабинета нарушают контракт {failed}")
            if os.getenv("TEST_HTTP_AUDIT"):
                with Path(os.environ["TEST_HTTP_AUDIT"]).open("a") as out:
                    print(*receipts, sep="\n", file=out)
            print("Проверено ответов по OpenAPI", len(receipts), "вариантов", len(set(receipts)))
        finally:
            for child in (worker, process):
                child.terminate()
                child.wait(timeout=15)


if __name__ == "__main__":
    run()
