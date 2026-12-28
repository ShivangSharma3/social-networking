"""Offline only. Stage then activate a reviewed assignment set."""

from uuid import UUID, uuid4

from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from app.dao import access_dao, admin_dao
from app.policies.admin import Role
from app.schemas.admin_controls import Reason


class ReviewRequired(ValueError):
    pass


def prepare(
    db: Session,
    owner: UUID,
    *,
    moderators=(),
    auditors=(),
    fresh=False,
    reason: str,
    apply=False,
    activate=False,
):
    """The caller owns one transaction. Default to a locked dry run."""
    reason = TypeAdapter(Reason).validate_python(reason)
    desired = {(owner, Role.OWNER)}
    desired.update((uid, Role.MODERATOR) for uid in moderators)
    desired.update((uid, Role.AUDITOR) for uid in auditors)
    ids = {uid for uid, _ in desired}
    guard = access_dao.lock_guard(db)
    if guard.activation_id is not None:
        raise ReviewRequired("RBAC already active. Bootstrap is closed")
    if activate and (not apply or guard.bootstrap_request_id is None):
        raise ReviewRequired("Stage and review assignments before activation")
    legacy = access_dao.legacy_ids(db)
    if fresh:
        if legacy or ids != {owner} or len(desired) != 1:
            raise ReviewRequired(
                "Fresh setup requires no grants and only the first owner"
            )
    elif not legacy or legacy != ids:
        raise ReviewRequired(
            "Review every existing grant exactly by account ID. No additional accounts permitted"
        )
    rows = access_dao.lock_accounts(db, ids)
    if set(rows) != ids or any(row.status != "active" for row in rows.values()):
        raise ReviewRequired("Every selected account must exist and be active")
    current = access_dao.assignments(db)
    if guard.bootstrap_request_id is not None:
        if (
            guard.legacy_count != len(legacy)
            or current != desired
            or access_dao.active_owners(db) != 1
        ):
            raise ReviewRequired(
                "Staged assignments or legacy grants changed. Stop before cutover"
            )
        if activate:
            activation_id = uuid4()
            access_dao.activate(db, activation_id)
            admin_dao.record_activation(db, activation_id, owner, reason)
            return f"RBAC activated. Request {activation_id}"
        return "Already staged. No changes"
    if current:
        raise ReviewRequired("Unexpected existing roles. Reconcile before provisioning")
    if not apply:
        return f"Preview only. {len(ids)} active account(s), {len(desired)} assignment(s), one owner"
    request_id = uuid4()
    for uid, role in sorted(desired):
        access_dao.grant(db, uid, role)
        admin_dao.record_bootstrap(db, request_id, uid, role, reason)
    for uid, row in rows.items():
        if access_dao.advance(db, uid, row.access_version) is None:
            raise ReviewRequired("Concurrent account change")
    if access_dao.active_owners(db) != 1:
        raise ReviewRequired("Expected one active first owner")
    access_dao.mark_initialized(db, request_id, len(legacy))
    return f"Staged {len(desired)} assignment(s). Request {request_id}. Legacy access unchanged"
