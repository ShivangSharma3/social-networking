"""Project only the columns needed for administration."""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models import accounts, profiles
from app.schemas.directory import Filters

a, p = accounts.c, profiles.c
joined = accounts.outerjoin(profiles, a.id == p.account_id)
complete = p.account_id.is_not(None)
directory = sa.select(
    a.id,
    a.created_at,
    a.status,
    p.username,
    p.display_name,
    complete.label("profile_completed"),
).select_from(joined)


def page(db: Session, filters: Filters, after: tuple[datetime, UUID] | None):
    query = directory
    if filters.status:
        query = query.where(a.status == filters.status)
    if filters.profile:
        query = query.where(complete if filters.profile == "complete" else ~complete)
    if filters.q:
        query = query.where(
            sa.or_(
                p.username.icontains(filters.q, autoescape=True),
                p.display_name.icontains(filters.q, autoescape=True),
            )
        )
    if after:
        query = query.where(sa.tuple_(a.created_at, a.id) < after)
    return (
        db.execute(
            query.order_by(a.created_at.desc(), a.id.desc()).limit(filters.limit + 1)
        )
        .mappings()
        .all()
    )


def detail(db: Session, account_id: UUID):
    return (
        db.execute(directory.add_columns(a.access_version).where(a.id == account_id))
        .mappings()
        .one_or_none()
    )


def stats(db: Session):
    query = sa.select(
        sa.func.count().label("total"),
        sa.func.count().filter(a.status == "active").label("active"),
        sa.func.count(p.account_id).label("completed"),
        sa.func.count().filter(~complete).label("pending"),
    ).select_from(joined)
    return db.execute(query).mappings().one()
