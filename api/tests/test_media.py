"""PostgreSQL picture invariants. Keep fixtures in a rollback-only transaction."""

from datetime import timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app.dao import account_dao, admin_dao, media_dao, profile_dao
from app.db.database import Session
from app.models import accounts, audit, media_jobs
from app.services.profile_service import _owner_view


@pytest.fixture
def db():
    with Session() as session:
        yield session


def member(db):
    uid = account_dao.provision(db, uuid4().hex).id
    profile_dao.insert_profile(
        db, uid, {"username": uid.hex[:20], "display_name": "Test"}
    )
    return uid


def job(db, key):
    return db.execute(
        sa.select(media_jobs).where(media_jobs.c.object_key == key)
    ).one_or_none()


def expire(db, key):
    db.execute(
        media_jobs.update()
        .where(media_jobs.c.object_key == key)
        .values(available_at=sa.func.clock_timestamp() - timedelta(days=30))
    )


def test_replace_remove_and_stale_version(db):
    uid = member(db)
    a = media_dao.reserve(db, uid)
    assert job(db, a).state == "reserved"
    row = profile_dao.change_picture(db, uid, 1, a)
    assert row.version == 2 and job(db, a) is None
    assert profile_dao.change_picture(db, uid, 2, a) is None
    view = _owner_view(row)
    assert view.has_picture and a not in view.model_dump_json()
    b = media_dao.reserve(db, uid)
    assert profile_dao.change_picture(db, uid, 1, b) is None
    assert job(db, b).state == "reserved" and job(db, a) is None
    assert profile_dao.change_picture(db, uid, 2, b).version == 3
    assert job(db, a).state == "queued" and job(db, b) is None
    assert profile_dao.update_if_current(db, uid, 2, {"bio": "stale"}) is None
    assert profile_dao.update_if_current(db, uid, 3, {"bio": "text"}).avatar_key == b
    removed = profile_dao.change_picture(db, uid, 4, None)
    assert removed.version == 5 and not _owner_view(removed).has_picture
    assert job(db, b).state == "queued"
    assert profile_dao.change_picture(db, uid, 5, None) is None
    with pytest.raises(ValueError):
        profile_dao.update_if_current(db, uid, 5, {"avatar_key": a})


def test_only_live_owner_reservation_can_attach(db):
    uid, other = member(db), member(db)
    key = media_dao.reserve(db, uid)
    for target in (other, uid):
        if target == uid:
            expire(db, key)
        with pytest.raises(sa.exc.IntegrityError) as exc, db.begin_nested():
            profile_dao.change_picture(db, target, 1, key)
        assert exc.value.orig.diag.constraint_name == "ck_picture_reservation"
        assert profile_dao.find_by_account(db, target).version == 1
    assert job(db, key).state == "reserved"


def test_cleanup_survives_account_cascade(db):
    uid = member(db)
    key = media_dao.reserve(db, uid)
    profile_dao.change_picture(db, uid, 1, key)
    db.execute(accounts.delete().where(accounts.c.id == uid))
    assert job(db, key).state == "queued" and job(db, key).account_id == uid


def test_audit_failure_rolls_back_pointer_and_cleanup(db):
    uid = member(db)
    key = media_dao.reserve(db, uid)
    profile_dao.change_picture(db, uid, 1, key)
    for reason in [None, "  \t", "x" * 501]:
        with (
            pytest.raises(
                sa.exc.DataError
                if reason and len(reason) > 500
                else sa.exc.IntegrityError
            ),
            db.begin_nested(),
        ):
            profile_dao.change_picture(db, uid, 2, None)
            admin_dao.record(db, "admin", "picture.remove.allowed", uid, reason=reason)
        assert (
            profile_dao.find_by_account(db, uid).avatar_key == key
            and job(db, key) is None
        )
    profile_dao.change_picture(db, uid, 2, None)
    admin_dao.record(
        db, "admin", "picture.remove.allowed", uid, reason="  Removed on request "
    )
    assert (
        db.scalar(sa.select(audit.c.reason).where(audit.c.target_id == uid))
        == "Removed on request"
    )
    assert job(db, key).state == "queued"


def test_expired_lease_retry_and_recovery(db):
    uid = member(db)
    key = media_dao.reserve(db, uid)
    expire(db, key)
    first = media_dao.claim_due(db)
    assert first.object_key == key and first.attempts == 1
    with pytest.raises(sa.exc.IntegrityError), db.begin_nested():
        profile_dao.change_picture(db, uid, 1, key)
    expire(db, key)
    second = media_dao.claim_due(db)
    assert second.attempts == 2 and second.lease_id != first.lease_id
    assert not media_dao.complete(db, key, first.lease_id)
    assert not media_dao.fail(db, key, first.lease_id, retry_after=None)
    assert media_dao.fail(db, key, second.lease_id, retry_after=timedelta(hours=1))
    assert job(db, key).state == "queued"
    assert job(db, key).available_at > db.scalar(sa.select(sa.func.clock_timestamp()))
    expire(db, key)
    third = media_dao.claim_due(db)
    assert media_dao.fail(db, key, third.lease_id, retry_after=None)
    assert job(db, key).state == "failed"
    assert media_dao.requeue_failed(db, key)
    expire(db, key)
    last = media_dao.claim_due(db)
    assert media_dao.complete(db, key, last.lease_id)
    assert job(db, key) is None
