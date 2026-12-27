"""Local development only. Publish complete files without overwriting a key."""

import os
import tempfile
from pathlib import Path

from .base import (
    MAX_BYTES,
    PictureExists,
    PictureMissing,
    StorageError,
    check_data,
    check_key,
    checked_read,
)


class LocalPictureStore:
    def __init__(self, root: Path):
        if not root.is_absolute() or root.resolve().is_relative_to(
            Path(__file__).resolve().parents[3]
        ):
            raise ValueError("Use an absolute private directory outside the project")
        self.directory = root / "avatars"
        for directory in (root, self.directory):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = directory.lstat()
            if (
                directory.is_symlink()
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise ValueError("Picture directories must be owner-only, mode 0700")

    def _path(self, key: str) -> Path:
        check_key(key)
        return self.directory / key.removeprefix("avatars/")

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        check_data(data)
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory) as tmp:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
                os.link(tmp.name, path)
        except FileExistsError:
            raise PictureExists() from None
        except OSError:
            raise StorageError("Local write failed") from None

    def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as file:
                return checked_read(file.read(MAX_BYTES + 1))
        except FileNotFoundError:
            raise PictureMissing() from None
        except OSError:
            raise StorageError("Local read failed") from None

    def delete(self, key: str) -> None:
        path = self._path(key)
        try:
            path.unlink(missing_ok=True)
        except OSError:
            raise StorageError("Local deletion failed") from None
