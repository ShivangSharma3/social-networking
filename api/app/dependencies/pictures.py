"""Per-process development quota and shared storage client."""

from collections import OrderedDict
from collections.abc import Callable
from functools import lru_cache
from math import ceil
from threading import Lock
from time import monotonic

from botocore.exceptions import BotoCoreError

from app.core.exceptions import PictureRateLimited, ProcessingUnavailable
from app.storage import build_store
from app.storage.base import PictureStore

MAX_WRITES = 10
_window = OrderedDict()
_lock = Lock()


def limit_write(subject: str):
    with _lock:
        now = monotonic()
        while _window and next(iter(_window.values()))[0] <= now:
            _window.popitem(last=False)
        until, count = _window.get(subject, (now + 60, 0))
        if count >= MAX_WRITES or (count == 0 and len(_window) >= 10000):
            raise PictureRateLimited(max(1, ceil(until - now)))
        _window[subject] = (until, count + 1)


@lru_cache(maxsize=1)
def picture_store() -> PictureStore:
    try:
        return build_store()
    except (ValueError, OSError, BotoCoreError):
        raise ProcessingUnavailable() from None


def store_factory() -> Callable[[], PictureStore]:
    """Resolve credentials and storage only after the account check succeeds."""
    return picture_store
