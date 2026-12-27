import os
import time

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from procurement.adapters.files import S3
from procurement.runtime import endpoint
from scripts.probe import check


def storage(*, existing=False):
    url = endpoint(os.environ["S3_ENDPOINT"])
    bucket = os.environ["S3_BUCKET"]
    setup = boto3.client(
        "s3",
        endpoint_url=url,
        aws_access_key_id=os.environ["SETUP_ID"],
        aws_secret_access_key=os.environ["SETUP_SECRET"],
        config=Config(
            connect_timeout=2,
            read_timeout=5,
            retries={"total_max_attempts": 1},
            s3={"addressing_style": "path"},
        ),
    )
    for attempt in range(45):
        try:
            if bucket not in {b["Name"] for b in setup.list_buckets()["Buckets"]}:
                if existing:
                    raise ValueError("Нет ожидаемого бакета. Проверьте подключение и резервную копию")
                setup.create_bucket(Bucket=bucket)
            break
        except BotoCoreError, ClientError:
            if attempt == 44:
                raise
            time.sleep(2)
    check(S3(url, bucket))
