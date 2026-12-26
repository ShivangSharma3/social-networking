"""Process a binary file stream from a synchronous service or a worker thread."""

import subprocess
import sys
from pathlib import Path
from threading import BoundedSemaphore
from typing import BinaryIO

from app.core.exceptions import (
    InvalidPicture,
    PictureTooLarge,
    ProcessingUnavailable,
    UnsupportedPicture,
)
from app.services import image_worker
from app.storage.base import check_data

_slots = BoundedSemaphore(2)
_MAGIC = {
    "image/jpeg": ("JPEG", b"\xff\xd8\xff"),
    "image/png": ("PNG", b"\x89PNG\r\n\x1a\n"),
}
_TIMEOUT_SECONDS = 10


def _read(stream: BinaryIO) -> bytes:
    data = bytearray()
    while part := stream.read(min(64 * 1024, image_worker.MAX_INPUT + 1 - len(data))):
        data.extend(part)
        if len(data) > image_worker.MAX_INPUT:
            raise PictureTooLarge()
    if not data:
        raise InvalidPicture()
    return bytes(data)


def process_picture(stream: BinaryIO, content_type: str | None) -> bytes:
    """Consume from the current position. The caller owns the input stream."""
    declared = (content_type or "").partition(";")[0].strip().lower()
    if declared not in _MAGIC:
        raise UnsupportedPicture()
    if not _slots.acquire(blocking=False):
        raise ProcessingUnavailable()
    try:
        data = _read(stream)
        fmt, signature = _MAGIC[declared]
        if not data.startswith(signature):
            raise UnsupportedPicture()
        result = subprocess.run(
            [sys.executable, "-I", str(Path(image_worker.__file__).resolve()), fmt],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=_TIMEOUT_SECONDS,
            env={},
            check=False,
        )
        if result.returncode == image_worker.TOO_LARGE:
            raise PictureTooLarge()
        if result.returncode == image_worker.INVALID:
            raise InvalidPicture()
        if result.returncode != 0:
            raise ProcessingUnavailable()
        check_data(result.stdout)
        return result.stdout
    except (subprocess.SubprocessError, OSError, ValueError):
        raise ProcessingUnavailable() from None
    finally:
        _slots.release()
