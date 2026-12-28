"""Offline only. Stage a reviewed assignment set without changing legacy authorization."""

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
):
    """The caller owns one transaction. Default to a locked dry run."""
    reason = TypeAdapter(Reason).validate_python(reason)
    desired = {(owner, Role.OWNER)}
    desired.update((uid, Role.MODERATOR) for uid in moderators)
    desired.update((uid, Role.AUDITOR) for uid in auditors)
    ids = {uid for uid, _ in desired}
    guard = access_dao.lock_guard(db)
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
