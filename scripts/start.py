import json
import os
import sys
from pathlib import Path

from procurement.runtime import secure, verify

STORAGE = {
    "S3_ENDPOINT",
    "S3_BUCKET",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_DEFAULT_REGION",
    "AWS_EC2_METADATA_DISABLED",
    "AWS_CA_BUNDLE",
}
CORE = {"DATABASE_URL", "APP_ZONE"}
ALLOWED = {
    "api": CORE | STORAGE | {"MFA_KEY", "ML_URL", "ML_TOKEN", "ML_TRIAL", "ML_TRIAL_SHA256"},
    "worker": CORE | STORAGE | {"WORKER_ORGS"},
    "migrate": {"MIGRATION_URL"},
    "admin": CORE | {"MFA_KEY"},
    "onboard": CORE,
    "contract": {"CONTRACT_DSN", "APP_ZONE"},
    "inference": {"MODEL_PATH", "MODEL_SHA256", "ML_TOKEN"},
    "probe": CORE | STORAGE,
    "provision": CORE
    | STORAGE
    | {
        "APP_PASSWORD",
        "MONITOR_PASSWORD",
        "LIFECYCLE_PASSWORD",
        "EXPORT_PASSWORD",
        "MIGRATION_URL",
        "SETUP_ID",
        "SETUP_SECRET",
    },
    "lifecycle": {"LIFECYCLE_DSN"},
    "export": STORAGE | {"EXPORT_DSN"},
    "recovery": STORAGE | {"BACKUP_KEY", "BACKUP_DSN", "RESTORE_DSN"},
    "resume": {"RESTORE_DSN"},
    "monitor": {"MONITOR_DSN"},
    "bootstrap": CORE
    | STORAGE
    | {"APP_PASSWORD", "MIGRATION_URL", "SETUP_ID", "SETUP_SECRET", "MFA_KEY"},
    "training": set(),
    "code": set(),
}


def configure(job: str, settings: dict):
    if not isinstance(settings, dict) or not all(isinstance(v, str) for v in settings.values()):
        raise ValueError("Настройки контейнера должны быть строками")
    if set(settings) - ALLOWED[job] - {"APP_ENV"}:
        raise ValueError("Лишние настройки для компонента")
    if "APP_ENV" in settings and settings["APP_ENV"] != os.getenv("APP_ENV", "production"):
        raise ValueError("Файл доступа не может изменить контур")
    if secure() and job in {"code", "bootstrap"}:
        raise ValueError("Учебные команды отключены")
    verify(settings)
    os.environ.update(settings)


def main():
    job, *extra = sys.argv[1:]
    config = Path("/run/secrets/runtime")
    configure(job, json.loads(config.read_text()) if config.exists() else {})
    server = ["--factory", "--host", "0.0.0.0", "--no-access-log", "--no-proxy-headers"]
    if job == "inference" and os.getenv("APP_ENV") == "lab":
        os.environ["MODEL_SHA256"] = Path("/models/ranker.sha256").read_text().strip()
    commands = {
        "training": ["procurement.ml.train", "--out", "/models"],
        "inference": ["uvicorn", "procurement.ml.server:create", *server, "--port", "8021"],
        "api": ["uvicorn", "procurement.app:create", *server, "--port", "8000"],
        "worker": ["procurement.worker"],
        "bootstrap": ["scripts.bootstrap"],
        "migrate": ["procurement.repository.migrate"],
        "admin": ["procurement.admin"],
        "onboard": ["procurement.onboard"],
        "contract": ["scripts.contract"],
        "probe": ["scripts.probe"],
        "provision": ["scripts.provision"],
        "recovery": ["scripts.recovery"],
        "resume": ["scripts.resume"],
        "lifecycle": ["scripts.lifecycle"],
        "export": ["scripts.lifecycle", "export"],
        "monitor": ["scripts.monitor"],
        "code": ["scripts.code", "--file", "/accounts/demo.json"],
    }
    os.execv(sys.executable, [sys.executable, "-m", *commands[job], *extra])


if __name__ == "__main__":
    main()
