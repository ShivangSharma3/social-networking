"""Run separately from Uvicorn with the same database and picture store."""

import argparse
import json
import logging
import signal
from datetime import timedelta
from random import uniform
from threading import Event
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError

from app.core.config import HOSTED, environment
from app.dao import media_dao
from app.db.database import Session
from app.storage import build_store
from app.storage.base import PictureStore, StorageError
from app.worker_privileges import verify_connection

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 5


def run_one(store: PictureStore) -> str:
    with Session.begin() as db:
        job = media_dao.claim_due(db)
    if job is None:
        return "idle"
    key, token = job.object_key, job.lease_id
    try:
        store.delete(key)
    except StorageError:
        delay = None
        if job.attempts < MAX_ATTEMPTS:
            delay = timedelta(seconds=5 * 2 ** (job.attempts - 1) + uniform(0, 1))
        with Session.begin() as db:
            if not media_dao.fail(db, key, token, retry_after=delay):
                return "lost-lease"
        return "failed" if delay is None else "retry"
    with Session.begin() as db:
        return "deleted" if media_dao.complete(db, key, token) else "lost-lease"


def report_queue():
    try:
        with Session.begin() as db:
            snapshot = media_dao.queue_health(db)
    except SQLAlchemyError:
        log.error('{"event":"cleanup_queue","state":"unavailable"}')
        return
    alert = snapshot["failed"] > 0 or snapshot["oldest_due_seconds"] >= 300
    level = logging.ERROR if alert else logging.INFO
    log.log(
        level,
        json.dumps(
            dict(event="cleanup_queue", state="alert" if alert else "ok", **snapshot)
        ),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once", action="store_true", help="Process at most one due job"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    store = build_store(cleanup=True)
    if environment() in HOSTED:
        verify_connection()
    log.info("Picture cleanup worker ready")
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    next_report = 0
    while not stop.is_set():
        if monotonic() >= next_report:
            report_queue()
            next_report = monotonic() + 60
        try:
            result = run_one(store)
        except SQLAlchemyError:
            result = "database-unavailable"
        if result == "deleted":
            log.info("Cleanup completed")
        elif result != "idle":
            log.warning("Cleanup result %s", result)
        if args.once:
            print(result)
            return 0 if result in ("idle", "deleted") else 1
        if result in ("idle", "database-unavailable"):
            stop.wait(5)


if __name__ == "__main__":
    raise SystemExit(main())
