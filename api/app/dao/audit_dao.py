"""Read the operator-owned view. Keep detail columns out of the page query."""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.schemas.admin_controls import AuditDetail, AuditFilters, AuditSummary

history = sa.table(
    "audit_history",
    *(sa.column(name) for name in AuditDetail.model_fields),
    schema="public",
)
c = history.c


def page(
    db: Session,
    filters: AuditFilters,
    start: datetime,
    end: datetime,
    after: tuple[datetime, UUID] | None,
):
    stmt = sa.select(*(c[name] for name in AuditSummary.model_fields)).where(
        c.created_at >= start, c.created_at < end
    )
    for name in ("actor_account_id", "target_id", "request_id", "action", "outcome"):
        value = getattr(filters, name)
        if value is not None:
            stmt = stmt.where(c[name] == value)
    if after:
        stmt = stmt.where(sa.tuple_(c.created_at, c.id) < sa.tuple_(*after))
    return (
        db.execute(
            stmt.order_by(c.created_at.desc(), c.id.desc()).limit(filters.limit + 1)
        )
        .mappings()
        .all()
    )


def detail(db: Session, event_id: UUID):
    return (
        db.execute(sa.select(history).where(c.id == event_id)).mappings().one_or_none()
    )
