"""Bounded process-local measurements. Only emit server-controlled fields."""

import json
import logging
from collections import deque
from threading import Lock
from time import monotonic

from sqlalchemy.pool import QueuePool

pool_log = logging.getLogger("uvicorn.error.pool")


def elapsed_ms(start):
    return round((monotonic() - start) * 1000, 2)


class RequestWindow:
    """Last 100 application requests per process, excluding platform probes."""

    def __init__(self):
        self.lock = Lock()
        self.errors = deque(maxlen=100)

    def record(self, status):
        with self.lock:
            self.errors.append(status >= 500)
            return len(self.errors), round(sum(self.errors) / len(self.errors), 4)


window = RequestWindow()


def report_request(log, uid, route, status, duration):
    fields = dict(
        event="http",
        request_id=str(uid),
        route=route,
        status=status,
        latency_ms=duration,
        denied=status in (401, 403),
        throttled=status == 429,
    )
    if route not in ("/healthz", "/readyz"):
        size, rate = window.record(status)
        fields.update(
            samples=size, error_rate=rate, high_errors=size >= 20 and rate >= 0.05
        )
    level = logging.ERROR if status >= 500 else logging.INFO
    if duration >= 1000 or fields.get("high_errors"):
        level = max(level, logging.WARNING)
    log.log(level, json.dumps(fields))


class TimedPool(QueuePool):
    """Measure acquisition including queueing, opening and pre-ping. Never log SQL."""

    def connect(self):
        start = monotonic()
        acquired = False
        try:
            connection = super().connect()
            acquired = True
            return connection
        finally:
            duration = elapsed_ms(start)
            level = logging.WARNING if duration >= 250 else logging.INFO
            pool_log.log(
                level if acquired else logging.ERROR,
                json.dumps(
                    dict(event="db_pool", acquire_ms=duration, acquired=acquired)
                ),
            )
