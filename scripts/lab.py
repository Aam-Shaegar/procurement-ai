import base64
import json
import os
import secrets
from pathlib import Path


def generate(folder: Path, bucket: str = "procurement-demo") -> None:
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    os.chmod(folder, 0o700)

    def write(name, data):
        path = folder / name
        with path.open("x") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        path.chmod(0o444)

    root = secrets.token_urlsafe(32)
    password = secrets.token_urlsafe(32)
    master = {"accessKey": secrets.token_hex(10), "secretKey": secrets.token_urlsafe(32)}
    app = {"accessKey": secrets.token_hex(10), "secretKey": secrets.token_urlsafe(32)}
    ml = secrets.token_urlsafe(32)
    mfa = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    public = {
        "APP_ENV": "lab",
        "DATABASE_URL": f"host=db dbname=orders user=procurement_app password={password}",
        "APP_ZONE": "Europe/Moscow",
        "S3_BUCKET": bucket,
        "S3_ENDPOINT": "http://objects:8333",
        "AWS_ACCESS_KEY_ID": app["accessKey"],
        "AWS_SECRET_ACCESS_KEY": app["secretKey"],
        "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_EC2_METADATA_DISABLED": "true",
    }
    write("db", root)
    write(
        "objects",
        {
            "identities": [
                {
                    "name": "init",
                    "credentials": [master],
                    "actions": ["Admin", "Read", "Write", "List", "Tagging"],
                },
                {
                    "name": "cabinet",
                    "credentials": [app],
                    "actions": [
                        f"Read:{bucket}",
                        f"Write:{bucket}",
                        f"List:{bucket}",
                    ],
                },
            ]
        },
    )
    write(
        "bootstrap",
        {
            **public,
            "MIGRATION_URL": f"host=db dbname=orders user=postgres password={root}",
            "APP_PASSWORD": password,
            "SETUP_ID": master["accessKey"],
            "SETUP_SECRET": master["secretKey"],
            "MFA_KEY": mfa,
        },
    )
    write("api", {**public, "MFA_KEY": mfa, "ML_URL": "http://inference:8021", "ML_TOKEN": ml})
    write("worker", {**public, "WORKER_ORGS": "demo"})
    write("inference", {"APP_ENV": "lab", "MODEL_PATH": "/models/ranker.json", "ML_TOKEN": ml})


if __name__ == "__main__":
    generate(Path(".local/stack"))
    print("Учебные секреты созданы. Сохраните каталог в закрытом месте")
