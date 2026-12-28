"""Admin grants and append-only audit writes."""

import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import audit, grants
from app.policies.admin import Role


def is_admin(db: Session, uid: uuid.UUID) -> bool:
    query = sa.select(grants.c.account_id).where(grants.c.account_id == uid)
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


def record_bootstrap(
    db: Session, request_id: uuid.UUID, target_id: uuid.UUID, role: Role, reason: str
) -> None:
    # An operator action has no signed-in application actor.
    db.execute(
        audit.insert().values(
            id=uuid.uuid4(),
            subject=sa.func.concat("operator:", sa.text("session_user")),
            event="role.grant.allowed",
            action="role.grant",
            outcome="allowed",
            request_id=request_id,
            target_id=target_id,
            affected_role=role.value,
            reason=reason,
        )
    )
