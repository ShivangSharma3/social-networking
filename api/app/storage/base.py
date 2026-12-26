"""Only processed pictures cross this boundary. Authorization belongs to the service."""

import re
from typing import Protocol

MAX_BYTES = 5 * 1024 * 1024


class StorageError(Exception):
    """Storage failed. Do not include provider details in user-facing errors."""


class PictureMissing(StorageError):
    pass


class PictureExists(StorageError):
    pass


class PictureStore(Protocol):
    def put(self, key: str, data: bytes) -> None:
        """Create once. Never overwrite another upload."""

    def get(self, key: str) -> bytes:
        """Return private bytes or raise PictureMissing."""

    def delete(self, key: str) -> None:
        """Deleting an already absent key succeeds."""


def check_key(key: str) -> None:
    if not re.fullmatch(r"avatars/[0-9a-f]{32}\.webp", key):
        raise ValueError("Invalid picture key")


def check_data(data: bytes) -> None:
    if (
        not isinstance(data, bytes)
        or not 12 <= len(data) <= MAX_BYTES
        or data[:4] != b"RIFF"
        or data[8:12] != b"WEBP"
    ):
        raise ValueError("Expected bounded WebP bytes")


def checked_read(data: bytes) -> bytes:
    try:
        check_data(data)
    except ValueError:
        raise StorageError("Unexpected stored picture") from None
    return data
