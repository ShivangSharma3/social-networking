"""Single-process development limit. Replace with shared limits before scaling."""

from collections import OrderedDict
from math import ceil
from threading import Lock
from time import monotonic

from fastapi import HTTPException

from app.dependencies.auth import CurrentUser

WINDOW_SECONDS = 60
MAX_CHECKS = 30
MAX_BUCKETS = 10000
_buckets: OrderedDict[str, tuple[float, int]] = OrderedDict()
_lock = Lock()


def limit_username_checks(user: CurrentUser) -> None:
    subject = user["sub"]
    with _lock:
        now = monotonic()
        while _buckets and next(iter(_buckets.values()))[0] <= now:
            _buckets.popitem(last=False)
        expires, count = _buckets.get(subject, (now + WINDOW_SECONDS, 0))
        if count >= MAX_CHECKS or (not count and len(_buckets) >= MAX_BUCKETS):
            raise HTTPException(
                429,
                "Too many username checks",
                headers={"Retry-After": str(ceil(expires - now))},
            )
        _buckets[subject] = (expires, count + 1)
