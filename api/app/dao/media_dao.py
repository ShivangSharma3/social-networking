"""Short transactions only. Commit the reservation or lease before storage I/O."""

from datetime import timedelta
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import media_jobs, profiles

j = media_jobs.c


def reserve(
    db: Session, account_id: UUID, ttl: timedelta = timedelta(minutes=15)
) -> str:
    if ttl <= timedelta():
        raise ValueError("Reservation duration must be positive")
    key = f"avatars/{uuid4().hex}.webp"
    db.execute(
        media_jobs.insert().values(
            object_key=key,
            account_id=account_id,
            state="reserved",
            available_at=sa.func.clock_timestamp() + ttl,
        )
    )
    return key


def claim_due(
    db: Session, lease: timedelta = timedelta(minutes=2)
) -> sa.RowMapping | None:
    """A due reservation was never attached. A due lease lost its worker."""
    if lease <= timedelta():
        raise ValueError("Lease duration must be positive")
    due = (
        sa.select(j.object_key)
        .where(
            j.state != "failed",
            j.available_at <= sa.func.statement_timestamp(),
            # SELECT * would require access to private profile fields.
            ~sa.select(1).where(profiles.c.avatar_key == j.object_key).exists(),
        )
        .order_by(j.available_at, j.object_key)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    key = db.scalar(due)
    if key is None:
        return None
    return (
        db.execute(
            media_jobs.update()
            .where(j.object_key == key)
            .values(
                state="leased",
                lease_id=uuid4(),
                attempts=j.attempts + 1,
                available_at=sa.func.clock_timestamp() + lease,
            )
            .returning(j.object_key, j.lease_id, j.attempts)
        )
        .mappings()
        .one()
    )


def _held(key: str, lease_id: UUID):
    return sa.and_(
        j.object_key == key,
        j.state == "leased",
        j.lease_id == lease_id,
        j.available_at > sa.func.clock_timestamp(),
    )


def complete(db: Session, key: str, lease_id: UUID) -> bool:
    """Call only after deletion or confirmation that the object is absent."""
    return db.execute(media_jobs.delete().where(_held(key, lease_id))).rowcount == 1


def fail(
    db: Session, key: str, lease_id: UUID, *, retry_after: timedelta | None
) -> bool:
    """None parks the job for manual review. Never store raw provider exceptions."""
    if retry_after is not None and retry_after < timedelta():
        raise ValueError("Retry delay cannot be negative")
    return (
        db.execute(
            media_jobs.update()
            .where(_held(key, lease_id))
            .values(
                state="failed" if retry_after is None else "queued",
                lease_id=None,
                available_at=sa.func.clock_timestamp() + (retry_after or timedelta()),
            )
        ).rowcount
        == 1
    )


def requeue_failed(db: Session, key: str) -> bool:
    return (
        db.execute(
            media_jobs.update()
            .where(j.object_key == key, j.state == "failed")
            .values(state="queued", attempts=0, available_at=sa.func.clock_timestamp())
        ).rowcount
        == 1
    )


def abandon(db: Session, key: str, account_id: UUID) -> None:
    """Only after a confirmed put and a known failed attachment.

    A very late upload can finish after a worker reclaimed the reservation.
    Restore cleanup work and invalidate any earlier lease on that unused key.
    """
    if db.scalar(sa.select(sa.exists().where(profiles.c.avatar_key == key))):
        return
    due = dict(state="queued", available_at=sa.func.clock_timestamp(), lease_id=None)
    db.execute(
        insert(media_jobs)
        .values(object_key=key, account_id=account_id, **due)
        .on_conflict_do_update(
            index_elements=[j.object_key],
            set_=due,
            where=sa.and_(
                j.account_id == account_id, j.state.in_(["reserved", "leased"])
            ),
        )
    )


def queue_health(db: Session) -> dict:
    """Use the DB clock and only columns already readable by the cleanup role."""
    now = sa.func.statement_timestamp()
    due = sa.and_(j.state != "failed", j.available_at <= now)
    oldest = sa.func.min(j.available_at).filter(due)
    ready, failed, age = db.execute(
        sa.select(
            sa.func.count().filter(due),
            sa.func.count().filter(j.state == "failed"),
            sa.extract("epoch", now - oldest),
        )
    ).one()
    return dict(due=ready, failed=failed, oldest_due_seconds=int(age or 0))
