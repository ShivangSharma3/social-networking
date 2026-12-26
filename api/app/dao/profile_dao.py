"""Profile queries share the caller's transaction."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models import profiles


def username_exists(db: Session, username: str) -> bool:
    return bool(
        db.scalar(sa.select(sa.exists().where(profiles.c.username == username)))
    )


def insert_profile(db: Session, account_id: UUID, fields: dict) -> sa.RowMapping:
    statement = (
        profiles.insert().values(**fields, account_id=account_id).returning(profiles)
    )
    return db.execute(statement).mappings().one()


def find_by_account(db: Session, account_id: UUID) -> sa.RowMapping | None:
    query = sa.select(profiles).where(profiles.c.account_id == account_id)
    return db.execute(query).mappings().one_or_none()


def update_if_current(
    db: Session, account_id: UUID, expected_version: int, changes: dict
) -> sa.RowMapping | None:
    # Compare and increment in the same statement. The table's onupdate sets updated_at.
    statement = (
        profiles.update()
        .where(
            profiles.c.account_id == account_id,
            profiles.c.version == expected_version,
        )
        .values(**changes, version=profiles.c.version + 1)
        .returning(profiles)
    )
    return db.execute(statement).mappings().one_or_none()
