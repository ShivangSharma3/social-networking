"""Run separately from Uvicorn with the same database and picture store."""

import argparse
import logging
import signal
from datetime import timedelta
from random import uniform
from threading import Event

from sqlalchemy.exc import SQLAlchemyError

from app.dao import media_dao
from app.db.database import Session
from app.storage import build_store
from app.storage.base import PictureStore, StorageError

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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once", action="store_true", help="Process at most one due job"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    store = build_store()
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    while not stop.is_set():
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
