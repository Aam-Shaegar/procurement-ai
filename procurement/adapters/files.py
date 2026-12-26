import json
import subprocess
import sys
import tempfile
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from procurement.domain.types import Failure

LIMIT = 16 * 1024 * 1024


class SheetReader:
    def read(self, data: bytes, name: str, sheet: str = "") -> dict[str, list[list[str]]]:
        if not 0 < len(data) <= LIMIT or Path(name).suffix.lower() not in {".csv", ".xlsx"}:
            raise Failure("Нужен CSV или XLSX размером до 16 МиБ")
        try:
            with tempfile.TemporaryDirectory() as work:
                parsed = subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        str(Path(__file__).with_name("sheet.py").resolve()),
                        Path(name).suffix.lower(),
                        sheet,
                    ],
                    input=data,
                    cwd=work,
                    capture_output=True,
                    env={"LANG": "C.UTF-8", "OPENBLAS_NUM_THREADS": "1"},
                    timeout=30,
                    check=True,
                )
            out = json.loads(parsed.stdout)
        except (subprocess.SubprocessError, json.JSONDecodeError) as error:
            raise Failure("Изолированный обработчик не прочитал файл") from error
        if "error" in out or not out["sheets"] or sheet and sheet not in out["sheets"]:
            raise Failure(out.get("error", "Проверьте наличие выбранного листа"))
        return out["sheets"]


class S3:
    def __init__(self, endpoint: str, bucket: str):
        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=12,
                retries={"mode": "standard", "total_max_attempts": 3},
            ),
        )

    def ready(self):
        self.client.head_bucket(Bucket=self.bucket)

    def put(self, org: str, key: str, data: bytes) -> None:
        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=f"{org}/{key}",
                Body=data,
                ContentType="application/octet-stream",
            )
        except (BotoCoreError, ClientError) as error:
            raise Failure("Не удалось сохранить файл", 503) from error

    def get(self, org: str, key: str) -> bytes:
        try:
            stream = self.client.get_object(Bucket=self.bucket, Key=f"{org}/{key}")["Body"]
            try:
                return stream.read(LIMIT + 1)
            finally:
                stream.close()
        except (BotoCoreError, ClientError) as error:
            raise Failure("Исходный файл недоступен", 503) from error

    def delete(self, org: str, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=f"{org}/{key}")
        except (BotoCoreError, ClientError) as error:
            raise Failure("Удаление файла не подтверждено", 503) from error
