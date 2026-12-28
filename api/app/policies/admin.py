"""Pure decisions over verified claims and current database snapshots. No I/O."""

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from uuid import UUID

from app.core.exceptions import AccessDenied


class Role(StrEnum):
    MODERATOR = "moderator"
    AUDITOR = "auditor"
    OWNER = "owner"


class Permission(StrEnum):
    ADMIN_READ = "admin.read"
    USERS_READ = "users.read"
    SUSPEND = "users.suspend"
    RESTORE = "users.restore"
    PICTURE_STATUS = "pictures.status"
    PICTURE_REMOVE = "pictures.remove"
    GRANT = "roles.grant"
    REVOKE = "roles.revoke"
    AUDIT_READ = "audit.read"


MODERATOR = frozenset(
    {
        Permission.ADMIN_READ,
        Permission.USERS_READ,
        Permission.SUSPEND,
        Permission.RESTORE,
        Permission.PICTURE_STATUS,
        Permission.PICTURE_REMOVE,
    }
)
AUDITOR = frozenset({Permission.ADMIN_READ, Permission.AUDIT_READ})
# New permissions require deliberate assignment, even for owners.
ROLE_PERMISSIONS = MappingProxyType(
    {
        Role.MODERATOR: MODERATOR,
        Role.AUDITOR: AUDITOR,
        Role.OWNER: MODERATOR | AUDITOR | {Permission.GRANT, Permission.REVOKE},
    }
)
GLOBAL = frozenset(
    {Permission.ADMIN_READ, Permission.USERS_READ, Permission.AUDIT_READ}
)
TARGETED = frozenset(
    {
        Permission.SUSPEND,
        Permission.RESTORE,
        Permission.GRANT,
        Permission.REVOKE,
        Permission.PICTURE_STATUS,
        Permission.PICTURE_REMOVE,
    }
)
MFA_MAX_MINUTES = 15


@dataclass(frozen=True)
class Account:
    """Trusted server-side snapshot. Empty roles means a member. Missing data is invalid."""

    id: UUID
    status: str
    roles: frozenset[Role]

    def valid(self) -> bool:
        return (
            isinstance(self.id, UUID)
            and self.status in ("active", "suspended")
            and isinstance(self.roles, frozenset)
            and all(isinstance(r, Role) for r in self.roles)
        )


def mfa_remaining(factors: object, issued_at: object, now: int) -> int:
    """Clerk reports ages in minutes. Count whole additional minutes since issuance."""
    if not (
        isinstance(factors, list)
        and len(factors) == 2
        and all(type(age) is int and age >= -1 for age in factors)
        and type(issued_at) is int
        and type(now) is int
        and 0 < issued_at <= now
        and factors[1] >= 0
    ):
        return 0
    return max(0, (MFA_MAX_MINUTES + 1 - factors[1]) * 60 - (now - issued_at))


def fresh_mfa(factors: object, issued_at: object, now: int) -> bool:
    return mfa_remaining(factors, issued_at, now) > 0


@dataclass(frozen=True)
class Actor:
    account: Account
    factors: object
    issued_at: int


def permissions(actor: Actor, *, now: int) -> frozenset[Permission]:
    account = actor.account
    if (
        not account.valid()
        or account.status != "active"
        or not fresh_mfa(actor.factors, actor.issued_at, now)
    ):
        return frozenset()
    return frozenset(p for role in account.roles for p in ROLE_PERMISSIONS[role])


def require(
    actor: Actor, permission: Permission, *, now: int, target: Account | None = None
) -> None:
    """Check authority and scope. Check the requested transition separately under lock."""
    if not isinstance(permission, Permission) or permission not in permissions(
        actor, now=now
    ):
        raise AccessDenied()
    if permission in GLOBAL and target is None:
        return
    if permission not in TARGETED or target is None or not target.valid():
        raise AccessDenied()
    if target.id == actor.account.id or (
        target.roles and Role.OWNER not in actor.account.roles
    ):
        raise AccessDenied()


class AccessConflict(Exception):
    """The caller has authority, but this change cannot be applied to current state."""


def require_change(
    actor: Actor,
    permission: Permission,
    target: Account,
    *,
    now: int,
    active_owners: int,
    role: Role | None = None,
) -> None:
    """Call after locking and checking access_version. The count includes the target."""
    require(actor, permission, now=now, target=target)
    if type(active_owners) is not int or active_owners < 1:
        raise AccessConflict()
    if permission in (Permission.GRANT, Permission.REVOKE):
        if not isinstance(role, Role):
            raise AccessDenied()
        if permission == Permission.GRANT:
            if target.status != "active" or role in target.roles:
                raise AccessConflict()
        elif role not in target.roles:
            raise AccessConflict()
    elif permission in (Permission.SUSPEND, Permission.RESTORE) and role is None:
        if (permission == Permission.SUSPEND) != (target.status == "active"):
            raise AccessConflict()
    else:
        raise AccessDenied()
    removes_owner = permission == Permission.SUSPEND or (
        permission == Permission.REVOKE and role == Role.OWNER
    )
    if (
        removes_owner
        and target.status == "active"
        and Role.OWNER in target.roles
        and active_owners == 1
    ):
        raise AccessConflict()
