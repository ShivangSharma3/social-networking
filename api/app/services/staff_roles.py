"""Owner-only commands. Read the resulting assignments before releasing locks."""

from uuid import UUID

from app.core.request_context import request_id
from app.dao import access_dao
from app.policies.admin import AccessConflict, Permission, require_change
from app.schemas.admin_controls import RoleChange, RolesResult
from app.services.audited import Action, audited


def change(user: dict, target: UUID, data: RoleChange, *, grant: bool) -> RolesResult:
    def apply(db, decision):
        if decision.target_version != data.version:
            raise AccessConflict()
        require_change(
            decision.actor,
            Permission.GRANT if grant else Permission.REVOKE,
            decision.target,
            now=decision.now,
            role=data.role,
            active_owners=access_dao.active_owners(db),
        )
        version = access_dao.change_role(
            db,
            decision.actor.account.id,
            target,
            data.version,
            data.role,
            grant=grant,
            reason=data.reason,
            request_id=request_id.get(),
        )
        if version is None:
            raise AccessConflict()
        return RolesResult(
            status=decision.target.status,
            access_version=version,
            roles=access_dao.roles_for(db, target),
        )

    return audited(
        user,
        Action.GRANT if grant else Action.REVOKE,
        apply,
        target=target,
        affected_role=data.role,
    )
