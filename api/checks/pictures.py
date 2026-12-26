"""Rehearse migrations and concurrent picture writes on an isolated local database."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from app.dao import media_dao, profile_dao
from app.models import media_jobs

from .run import database


def rehearse(url):
    def migrate(*args, blocked=False):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            env=dict(os.environ, DATABASE_URL=url),
            capture_output=True,
            text=True,
        )
        if blocked:
            assert (
                result.returncode and "Preserve picture and audit data" in result.stderr
            )
        else:
            result.check_returncode()

    old = "0b4efbe65c8d"
    migrate("upgrade", old)
    engine = sa.create_engine(url)
    sessions = sessionmaker(engine)
    uid = uuid4()
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO accounts(id,subject) VALUES (:id,'fixture')"),
            {"id": uid},
        )
        conn.execute(
            sa.text(
                "INSERT INTO profiles(account_id,username,display_name,version) VALUES (:id,'fixture','Before',7)"
            ),
            {"id": uid},
        )
    migrate("upgrade", "head")
    migrate("downgrade", old)
    migrate("upgrade", "head")
    migrate("check")
    with sessions.begin() as db:
        row = profile_dao.find_by_account(db, uid)
        assert (row.display_name, row.version, row.avatar_key) == ("Before", 7, None)
        keys = [media_dao.reserve(db, uid) for _ in range(2)]
        assert media_dao.claim_due(db) is None
    print("Existing profile preserved through upgrade, downgrade and re-upgrade")
    barrier = Barrier(2)

    def save(key):
        with sessions.begin() as db:
            db.connection()
            barrier.wait(timeout=5)
            return profile_dao.change_picture(db, uid, 7, key)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, keys))
    assert sum(row is not None for row in results) == 1
    with sessions.begin() as db:
        current = profile_dao.find_by_account(db, uid)
        assert current.version == 8
        loser = keys[1 - keys.index(current.avatar_key)]
        assert db.scalar(sa.select(media_jobs.c.object_key)) == loser
        db.execute(media_jobs.update().values(available_at=sa.func.clock_timestamp()))
        profile_dao.change_picture(db, uid, 8, None)
    migrate("downgrade", old, blocked=True)
    print("One write won. Downgrade protected outstanding work.")
    engine.dispose()
    with sessions.begin() as first, sessions.begin() as second:
        second.execute(sa.text("SET LOCAL lock_timeout = '2s'"))
        one = media_dao.claim_due(first)
        two = media_dao.claim_due(second)
        assert {one.object_key, two.object_key} == set(keys)
    engine.dispose()
    with sessions.begin() as db:
        assert media_dao.claim_due(db) is None
        for job in (one, two):
            assert media_dao.complete(db, job.object_key, job.lease_id)
    engine.dispose()
    print(
        "Two independent connections claimed distinct jobs and reopened them after reconnect"
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with database() as url:
        rehearse(url)
