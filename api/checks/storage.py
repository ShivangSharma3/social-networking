"""Smoke-test local storage or an isolated Moto server. Never use a cloud bucket."""

import argparse
import logging
from io import BytesIO
from uuid import uuid4

from PIL import Image

from app.services.image_processor import process_picture
from app.storage import build_store
from app.storage.base import PictureExists, PictureMissing, PictureStore
from app.storage.local import LocalPictureStore
from app.storage.s3 import S3PictureStore


def processed_sample():
    with Image.new("RGB", (900, 600), "#456") as image, BytesIO() as source:
        image.save(source, format="PNG")
        source.seek(0)
        return process_picture(source, "image/png")


def exercise(store: PictureStore, verify):
    sample = processed_sample()
    key = f"avatars/{uuid4().hex}.webp"
    store.put(key, sample)
    try:
        assert store.get(key) == sample
        verify(key, sample)
        try:
            store.put(key, sample)
        except PictureExists:
            pass
        else:
            raise AssertionError("An existing key could be overwritten")
    finally:
        store.delete(key)
    store.delete(key)
    try:
        store.get(key)
    except PictureMissing:
        print(
            "Passed read, privacy, duplicate write, repeated delete and missing key checks"
        )
    else:
        raise AssertionError("Object still readable")


def local():
    store = build_store()
    if not isinstance(store, LocalPictureStore):
        raise ValueError("This check requires local storage")

    def verify(key, sample):
        path = store.directory.parent / key
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
        assert build_store().get(key) == sample

    exercise(store, verify)


def emulator():
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    from botocore.exceptions import ClientError
    from moto.server import ThreadedMotoServer

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    try:
        _, port = server.get_host_and_port()
        endpoint = f"http://127.0.0.1:{port}"

        def client(signature):
            return boto3.client(
                "s3",
                region_name="us-east-1",
                endpoint_url=endpoint,
                aws_access_key_id="testing",
                aws_secret_access_key="testing",
                config=Config(
                    signature_version=signature,
                    proxies={},
                    request_checksum_calculation="when_required",
                ),
            )

        signed = client("s3v4")
        anonymous = client(UNSIGNED)
        bucket = "private-picture-test"
        signed.create_bucket(Bucket=bucket)

        def verify(key, sample):
            metadata = signed.head_object(Bucket=bucket, Key=key)
            assert metadata["ContentType"] == "image/webp"
            assert metadata["CacheControl"] == "private, no-store"
            try:
                anonymous.get_object(Bucket=bucket, Key=key)
            except ClientError as exc:
                assert exc.response["ResponseMetadata"]["HTTPStatusCode"] == 403
                print("Unsigned read denied with 403")
            else:
                raise AssertionError("Anonymous access succeeded")

        exercise(S3PictureStore(signed, bucket), verify)
        signed.delete_bucket(Bucket=bucket)
    finally:
        server.stop()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("--emulator", action="store_true")
    if parser.parse_args().emulator:
        emulator()
    else:
        local()
