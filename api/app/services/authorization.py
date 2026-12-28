"""Authorization belongs inside the transaction that reads or changes protected data."""

import time
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.exceptions import AccessDenied, AccountMissing, MfaRequired
from app.dao import access_dao, account_dao
from app.policies.admin import (
    TARGETED,
    Account,
    Actor,
    Permission,
    fresh_mfa,
    permissions,
    require,
)


@dataclass(frozen=True)
class Decision:
    actor: Actor
    effective: frozenset[Permission]
    target: Account | None
    now: int
    target_version: int | None


def snapshot(db, row):
    try:
        return Account(row.id, row.status, access_dao.roles_for(db, row.id))
    except ValueError:
        raise AccessDenied() from None


def authorize(
    db: Session, user: dict, permission: Permission, *, account_id: UUID | None = None
) -> Decision:
    mutation = permission in (
        Permission.SUSPEND,
        Permission.RESTORE,
        Permission.GRANT,
        Permission.REVOKE,
    )
    active = access_dao.lock_active_policy if mutation else access_dao.active
    if not active(db):
        raise AccessDenied()
    identity = account_dao.find_by_subject(db, user["sub"])
    if identity is None:
        raise AccessDenied()
    ids = {identity.id}
    if account_id is not None:
        ids.add(account_id)
    lock = access_dao.lock_accounts if mutation else access_dao.read_accounts
    rows = lock(db, ids)
    current = rows.get(identity.id)
    if current is None or current.subject != user["sub"]:
        raise AccessDenied()
    actor = Actor(snapshot(db, current), user.get("fva"), user["iat"])
    now = int(time.time())
    # Only the actor's own session check can signal a second-factor challenge.
    if (
        permission == Permission.ADMIN_READ
        and current.status == "active"
        and actor.account.roles
        and not fresh_mfa(actor.factors, actor.issued_at, now)
    ):
        raise MfaRequired()
    effective = permissions(actor, now=now)
    # An unauthorized caller must not learn whether the requested account exists.
    if permission not in effective:
        raise AccessDenied()
    target = None
    if account_id is not None:
        if account_id not in rows:
            raise AccountMissing()
        target = snapshot(db, rows[account_id])
    require(
        actor, permission, now=now, target=target if permission in TARGETED else None
    )
    return Decision(
        actor,
        effective,
        target,
        now,
        rows[account_id].access_version if target else None,
    )
