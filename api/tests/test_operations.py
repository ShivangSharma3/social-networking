import json
import logging
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
import sqlalchemy as sa

from app.core.operations import RequestWindow, TimedPool, report_request
from app.dao import media_dao
from app.db.database import Session, engine
from app.models import media_jobs
from checks import readiness


def test_window_slides():
    w = RequestWindow()
    assert w.record(503) == (1, 1)
    for _ in range(99):
        w.record(403)
    assert w.record(200) == (100, 0)


def test_denials(caplog):
    with caplog.at_level(logging.INFO):
        for status in (401, 403, 429):
            report_request(logging.getLogger("test"), uuid4(), "unmatched", status, 73)
    rows = [json.loads(record.message) for record in caplog.records]
    assert [r["denied"] for r in rows] == [True, True, False]
    assert rows[-1]["throttled"]


def test_pool_timeout(caplog):
    pool = TimedPool(
        lambda: engine.raw_connection(), pool_size=1, max_overflow=0, timeout=0.02
    )
    held = pool.connect()
    try:
        with pytest.raises(sa.exc.TimeoutError):
            pool.connect()
        result = json.loads(caplog.records[-1].message)
        assert not result["acquired"] and result["acquire_ms"] >= 15
    finally:
        held.close()
        pool.dispose()


def test_overdue_and_failed():
    with Session() as db:
        before = media_dao.queue_health(db)
        owner = uuid4()
        key = media_dao.reserve(db, owner)
        media_dao.reserve(db, owner)
        assert media_dao.queue_health(db) == before
        db.execute(
            media_jobs.update()
            .where(media_jobs.c.object_key == key)
            .values(state="queued", available_at=sa.func.now() - timedelta(minutes=6))
        )
        row = media_dao.queue_health(db)
        assert row["due"] == before["due"] + 1 and row["oldest_due_seconds"] >= 360
        db.execute(
            media_jobs.update()
            .where(media_jobs.c.object_key == key)
            .values(state="failed", attempts=5)
        )
        assert media_dao.queue_health(db) == dict(before, failed=before["failed"] + 1)


@pytest.mark.parametrize(
    "status,body", [(200, b"bad"), (200, b'{"ready":1}'), (302, b""), (503, b"")]
)
def test_probe_failures(monkeypatch, status, body):
    monkeypatch.setattr(
        httpx, "get", lambda *a, **k: httpx.Response(status, content=body)
    )
    assert readiness.check("https://example.invalid") == 1


@pytest.mark.parametrize(
    "age,failed,expected", [(299, 0, "ok"), (300, 0, "alert"), (0, 1, "alert")]
)
def test_worker_alerts(age, failed, expected, monkeypatch, caplog):
    from app.workers import media_cleanup

    monkeypatch.setattr(
        media_dao,
        "queue_health",
        lambda db: dict(due=int(age > 0), failed=failed, oldest_due_seconds=age),
    )
    with caplog.at_level(logging.INFO):
        media_cleanup.report_queue()
    assert json.loads(caplog.records[-1].message)["state"] == expected


def test_probe_timeout(monkeypatch):
    def timeout(*args, **kwargs):
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(httpx, "get", timeout)
    assert readiness.check("https://example.invalid") == 1
