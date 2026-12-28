"""Access accounts by verified Clerk subject."""

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import accounts


def find_by_subject(db: Session, subject: str, *, lock=False):
    stmt = sa.select(accounts).where(accounts.c.subject == subject)
    if lock:
        stmt = stmt.with_for_update(read=True)
    return db.execute(stmt).one_or_none()


def provision(db: Session, subject: str):
    # Concurrent first requests must never reset an existing account's status.
    db.execute(
        insert(accounts)
        .values(id=uuid.uuid4(), subject=subject)
        .on_conflict_do_nothing(index_elements=["subject"])
    )
    return find_by_subject(db, subject, lock=True)
