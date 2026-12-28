"""Authorize, execute and record one staff operation before releasing its result."""

from collections.abc import Callable
from enum import StrEnum
from uuid import UUID

from sqlalchemy.orm import Session as DbSession

from app.core.exceptions import (
    AccessDenied,
    AccountMissing,
    AuditEventMissing,
    InvalidCursor,
    MfaRequired,
    PictureNotFound,
    ProfileMissing,
    ProfileVersionConflict,
)
from app.core.request_context import request_id
from app.dao import account_dao, admin_dao
from app.db.database import Session
from app.policies.admin import AccessConflict, Permission, Role
from app.services.authorization import Decision, authorize


class Action(StrEnum):
    AUDIT_LIST = "audit.list"
    AUDIT_DETAIL = "audit.detail"
    ME = "admin.me"
    LIST = "directory.list"
    SEARCH = "directory.search"
    DETAIL = "directory.detail"
    STATS = "directory.stats"
    STATUS = "picture.status"
    REMOVE = "picture.remove"
    SUSPEND = "account.suspend"
    RESTORE = "account.restore"
    GRANT = "role.grant"
    REVOKE = "role.revoke"


REQUIRED = {
    Action.AUDIT_LIST: Permission.AUDIT_READ,
    Action.AUDIT_DETAIL: Permission.AUDIT_READ,
    Action.GRANT: Permission.GRANT,
    Action.REVOKE: Permission.REVOKE,
    Action.SUSPEND: Permission.SUSPEND,
    Action.RESTORE: Permission.RESTORE,
    Action.ME: Permission.ADMIN_READ,
    Action.LIST: Permission.USERS_READ,
    Action.SEARCH: Permission.USERS_READ,
    Action.DETAIL: Permission.USERS_READ,
    Action.STATS: Permission.USERS_READ,
    Action.STATUS: Permission.PICTURE_STATUS,
    Action.REMOVE: Permission.PICTURE_REMOVE,
}
REFUSALS = {
    AuditEventMissing: "missing",
    AccessConflict: "conflict",
    AccessDenied: "denied",
    MfaRequired: "denied",
    AccountMissing: "missing",
    ProfileMissing: "missing",
    PictureNotFound: "missing",
    InvalidCursor: "invalid",
    ProfileVersionConflict: "conflict",
}


def audited[T](
    user: dict,
    action: Action,
    operation: Callable[[DbSession, Decision], T],
    *,
    target: UUID | None = None,
    reason: str | None = None,
    read_event_id: UUID | None = None,
    affected_role: Role | None = None,
) -> T:
    uid = request_id.get()
    subject = user["sub"]
    failure = None
    with Session.begin() as db:
        try:
            # A refusal after a partial write must leave only the audit event.
            with db.begin_nested():
                decision = authorize(db, user, REQUIRED[action], account_id=target)
                result = operation(db, decision)
            actor_id = decision.actor.account.id
            outcome = "allowed"
        except tuple(REFUSALS) as exc:
            failure = exc
            outcome = REFUSALS[type(exc)]
            actor = account_dao.find_by_subject(db, subject)
            actor_id = actor.id if actor else None

        # Successful access commands insert their event in the restricted SQL
        # function. All refusals and other operations use the ordinary audit DAO.
        if failure is not None or action not in (
            Action.SUSPEND,
            Action.RESTORE,
            Action.GRANT,
            Action.REVOKE,
        ):
            # Preserve event strings consumed by earlier reports and DB constraints.
            event = outcome if action == Action.ME else f"{action}.{outcome}"
            admin_dao.record(
                db,
                subject,
                event,
                target,
                request_id=uid,
                actor_account_id=actor_id,
                action=action.value,
                outcome=outcome,
                read_event_id=read_event_id,
                affected_role=affected_role,
                reason=reason if action == Action.REMOVE and failure is None else None,
            )
    if failure is not None:
        raise failure
    return result
