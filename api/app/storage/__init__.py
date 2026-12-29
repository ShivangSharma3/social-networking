"""Build the server-side store once at the application boundary."""

import os
import re
from pathlib import Path

import boto3
from botocore.config import Config

from app.core.config import HOSTED, check_target, environment

from .base import PictureStore
from .local import LocalPictureStore
from .s3 import S3PictureStore


def required(name: str) -> str:
    value = os.environ.get("PICTURE_" + name, "").strip()
    if not value:
        raise ValueError("Missing PICTURE_" + name)
    return value


def storage_settings(*, cleanup: bool = False) -> tuple[str, str | None, str | None]:
    """Validate without connecting to a bucket or creating a directory."""
    env = environment()
    provider = required("STORAGE")
    if provider == "local":
        if env in HOSTED:
            raise ValueError("Use hosted storage")
        return required("ROOT"), None, None
    endpoint = os.getenv("PICTURE_ENDPOINT", "").strip() or None
    if provider == "emulator" and env == "test":
        # Only the disposable integration harness can select this target.
        if not endpoint or not re.fullmatch(
            r"http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}", endpoint
        ):
            raise ValueError("Expected loopback emulator")
        return "private-picture-test", endpoint, "us-east-1"
    if provider == "r2":
        if os.getenv("PICTURE_REGION", "").strip() not in ("", "auto"):
            raise ValueError("R2 requires region auto")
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
    if env not in HOSTED:
        raise ValueError("Use local storage for development and tests")
    check_target("bucket", bucket)
    if os.getenv("PICTURE_ROOT"):
        raise ValueError("Remove local PICTURE_ROOT in hosted environments")
    if provider == "r2" and not re.fullmatch(
        r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket
    ):
        raise ValueError("Invalid R2 bucket")
    credentials(cleanup)
    check_target("storage", f"{provider}:{endpoint or region}/{bucket}")
    return bucket, endpoint, region


def credentials(cleanup: bool) -> tuple[str, str]:
    prefix, forbidden = ("CLEANUP_", "") if cleanup else ("", "CLEANUP_")
    for field in ("ACCESS_KEY_ID", "SECRET_ACCESS_KEY"):
        if os.getenv("PICTURE_" + forbidden + field):
            raise ValueError("Do not share API and worker credential environments")
    return required(prefix + "ACCESS_KEY_ID"), required(prefix + "SECRET_ACCESS_KEY")


def build_store(*, cleanup: bool = False) -> PictureStore:
    bucket, endpoint, region = storage_settings(cleanup=cleanup)
    if region is None:
        return LocalPictureStore(Path(bucket))
    emulator = environment() == "test"
    access, secret = ("testing", "testing") if emulator else credentials(cleanup)
    client = boto3.client(
        "s3",
        region_name=region,
        endpoint_url=endpoint,
        aws_access_key_id=access,
        aws_secret_access_key=secret,
        config=Config(
            proxies={} if emulator else None,
            s3={"addressing_style": "path"} if endpoint else {},
            signature_version="s3v4",
            connect_timeout=3,
            read_timeout=10,
            ignore_configured_endpoint_urls=True,
            request_checksum_calculation="when_required",
            retries={"mode": "standard", "total_max_attempts": 3},
        ),
    )
    return S3PictureStore(client, bucket)
