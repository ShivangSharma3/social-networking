"""Build the server-side store once at the application boundary."""

import os
import re
from pathlib import Path

import boto3
from botocore.config import Config

from .base import PictureStore
from .local import LocalPictureStore
from .s3 import S3PictureStore


def required(name: str) -> str:
    value = os.environ.get("PICTURE_" + name, "").strip()
    if not value:
        raise ValueError("Missing PICTURE_" + name)
    return value


def build_store() -> PictureStore:
    provider = required("STORAGE")
    if provider == "local":
        if os.getenv("RENDER"):
            raise ValueError("Use hosted storage on Render")
        return LocalPictureStore(Path(required("ROOT")))
    endpoint = os.getenv("PICTURE_ENDPOINT", "").strip() or None
    if provider == "r2":
        if not endpoint or not re.fullmatch(
            r"https://[0-9a-f]{32}(?:\.(?:eu|us|fedramp))?\.r2\.cloudflarestorage\.com",
            endpoint,
        ):
            raise ValueError("Expected the HTTPS R2 account endpoint")
        region = "auto"
    elif provider == "s3" and not endpoint:
        region = required("REGION")
    else:
        raise ValueError("Invalid picture provider or endpoint")
    bucket = required("BUCKET")
    client = boto3.client(
        "s3",
        region_name=region,
        endpoint_url=endpoint,
        aws_access_key_id=required("ACCESS_KEY_ID"),
        aws_secret_access_key=required("SECRET_ACCESS_KEY"),
        config=Config(
            signature_version="s3v4",
            connect_timeout=3,
            read_timeout=10,
            ignore_configured_endpoint_urls=True,
            request_checksum_calculation="when_required",
            retries={"mode": "standard", "total_max_attempts": 3},
        ),
    )
    return S3PictureStore(client, bucket)
