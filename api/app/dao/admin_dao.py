"""Append-only audit writes."""

import uuid

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models import audit
from app.policies.admin import Role


def record(
    db: Session,
    subject: str,
    event: str,
    target_id: uuid.UUID | None = None,
    *,
    reason: str | None = None,
    actor_account_id: uuid.UUID | None = None,
    request_id: uuid.UUID | None = None,
    action: str | None = None,
    outcome: str | None = None,
    read_event_id: uuid.UUID | None = None,
    affected_role: Role | None = None,
) -> None:
    db.execute(
        audit.insert().values(
            id=uuid.uuid4(),
            subject=subject,
            event=event,
            actor_account_id=actor_account_id,
            request_id=request_id,
            action=action,
            outcome=outcome,
            affected_role=affected_role.value if affected_role else None,
            target_id=target_id,
            read_event_id=read_event_id,
            reason=reason.strip() if reason is not None else None,
        )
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


def record_activation(
    db: Session, request_id: uuid.UUID, owner: uuid.UUID, reason: str
):
    db.execute(
        audit.insert().values(
            id=uuid.uuid4(),
            subject=sa.func.concat("operator:", sa.text("session_user")),
            event="rbac.activate.allowed",
            action="rbac.activate",
            outcome="allowed",
            request_id=request_id,
            target_id=owner,
            reason=reason,
        )
    )
