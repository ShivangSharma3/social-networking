"""Change access without deleting profiles, pictures or staff assignments."""

from uuid import UUID

from app.core.request_context import request_id
from app.dao import access_dao
from app.policies.admin import AccessConflict, Permission, require_change
from app.schemas.admin_controls import AccessResult, StatusChange
from app.services.audited import Action, audited


def change(
    user: dict, target: UUID, data: StatusChange, *, suspend: bool
) -> AccessResult:
    def apply(db, decision):
        if decision.target_version != data.version:
            raise AccessConflict()
        require_change(
            decision.actor,
            Permission.SUSPEND if suspend else Permission.RESTORE,
            decision.target,
            now=decision.now,
            active_owners=access_dao.active_owners(db),
        )
        version = access_dao.change_status(
            db,
            decision.actor.account.id,
            target,
            data.version,
            suspend=suspend,
            reason=data.reason,
            request_id=request_id.get(),
        )
        if version is None:
            raise AccessConflict()
        return AccessResult(
            status="suspended" if suspend else "active", access_version=version
        )

    return audited(
        user, Action.SUSPEND if suspend else Action.RESTORE, apply, target=target
    )
