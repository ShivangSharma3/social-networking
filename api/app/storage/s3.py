"""S3-compatible requests with no public URLs or ACLs."""

from contextlib import closing, contextmanager

from botocore.exceptions import BotoCoreError, ClientError

from .base import (
    MAX_BYTES,
    PictureExists,
    PictureMissing,
    StorageError,
    check_data,
    check_key,
    checked_read,
)


@contextmanager
def _translate(action: str):
    try:
        yield
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code == "NoSuchKey":
            if action == "delete":
                return
            if action == "get":
                raise PictureMissing() from None
        if action == "put" and code == "PreconditionFailed":
            raise PictureExists() from None
        raise StorageError("Object storage request failed") from None
    except (BotoCoreError, OSError):
        raise StorageError("Object storage unavailable") from None


class S3PictureStore:
    def __init__(self, client, bucket: str):
        self.client = client
        self.bucket = bucket

    def put(self, key: str, data: bytes) -> None:
        check_key(key)
        check_data(data)
        with _translate("put"):
            self.client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=data,
                ContentType="image/webp",
                CacheControl="private, no-store",
                IfNoneMatch="*",
            )

    def get(self, key: str) -> bytes:
        check_key(key)
        with _translate("get"):
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            with closing(response["Body"]) as stream:
                data = stream.read(MAX_BYTES + 1)
                if (
                    len(data) != response["ContentLength"]
                    or response["ContentType"] != "image/webp"
                ):
                    raise StorageError("Unexpected stored picture")
                return checked_read(data)

    def delete(self, key: str) -> None:
        check_key(key)
        with _translate("delete"):
            self.client.delete_object(Bucket=self.bucket, Key=key)
