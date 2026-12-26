"""Admin grants and append-only audit writes."""

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import audit, grants


def is_admin(db: Session, uid: uuid.UUID, *, lock=False) -> bool:
    query = sa.select(grants.c.account_id).where(grants.c.account_id == uid)
    if lock:
        query = query.with_for_update(read=True)
    return db.scalar(query) is not None


def record(
    db: Session,
    subject: str,
    event: str,
    target_id: uuid.UUID | None = None,
    *,
    reason: str | None = None,
) -> None:
    db.execute(
        audit.insert().values(
            id=uuid.uuid4(),
            subject=subject,
            event=event,
            target_id=target_id,
            reason=reason.strip() if reason is not None else None,
        )
    )


def set_admin(db: Session, uid: uuid.UUID, grant: bool) -> None:
    db.execute(
        insert(grants).values(account_id=uid).on_conflict_do_nothing()
        if grant
        else grants.delete().where(grants.c.account_id == uid)
    )
