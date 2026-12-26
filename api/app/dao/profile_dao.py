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
    if "avatar_key" in fields:
        raise ValueError("Use change_picture after creating the profile")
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
    if "avatar_key" in changes:
        raise ValueError("Use change_picture to change the picture")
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


def change_picture(
    db: Session, account_id: UUID, expected_version: int, new_key: str | None
) -> sa.RowMapping | None:
    """Attach a reserved key or clear a current picture. The trigger queues old keys."""
    statement = profiles.update().where(
        profiles.c.account_id == account_id, profiles.c.version == expected_version
    )
    statement = statement.where(profiles.c.avatar_key.is_distinct_from(new_key))
    statement = statement.values(
        avatar_key=new_key, version=profiles.c.version + 1
    ).returning(profiles)
    return db.execute(statement).mappings().one_or_none()


def picture_status(db: Session, account_id: UUID):
    query = sa.select(
        profiles.c.avatar_key.is_not(None).label("has_picture"), profiles.c.version
    ).where(profiles.c.account_id == account_id)
    return db.execute(query).one_or_none()
