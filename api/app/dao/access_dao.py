"""Transaction-scoped role data. The service holds the guard before changing access."""

from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.models import accounts, grants, guard, roles
from app.policies.admin import Role


def lock_guard(db: Session):
    return db.execute(sa.select(guard).where(guard.c.id == 1).with_for_update()).one()


def lock_accounts(db: Session, ids: set[UUID]):
    stmt = (
        sa.select(accounts)
        .where(accounts.c.id.in_(ids))
        .order_by(accounts.c.id)
        .with_for_update()
    )
    return {row.id: row for row in db.execute(stmt)}


def legacy_ids(db: Session) -> set[UUID]:
    # Stabilize both sides, including inserts for IDs outside the proposed plan.
    # Only offline provisioning takes table locks. Normal API requests never need them.
    db.execute(
        sa.text("LOCK TABLE admin_grants, account_roles IN SHARE ROW EXCLUSIVE MODE")
    )
    return set(db.scalars(sa.select(grants.c.account_id)))


def assignments(db: Session) -> set[tuple[UUID, Role]]:
    return {
        (uid, Role(role))
        for uid, role in db.execute(sa.select(roles.c.account_id, roles.c.role))
    }


def roles_for(db: Session, uid: UUID) -> frozenset[Role]:
    return frozenset(
        Role(r)
        for r in db.scalars(sa.select(roles.c.role).where(roles.c.account_id == uid))
    )


def active_owners(db: Session) -> int:
    return db.scalar(
        sa.select(sa.func.count())
        .select_from(roles.join(accounts))
        .where(roles.c.role == Role.OWNER.value, accounts.c.status == "active")
    )


def grant(db: Session, uid: UUID, role: Role) -> None:
    db.execute(roles.insert().values(account_id=uid, role=role.value))


def revoke(db: Session, uid: UUID, role: Role) -> None:
    db.execute(
        roles.delete()
        .where(roles.c.account_id == uid, roles.c.role == role.value)
        .returning(roles.c.role)
    ).scalar_one()


def advance(
    db: Session, uid: UUID, version: int, *, status: str | None = None
) -> int | None:
    """A missing return means conflict. Caller must roll back related writes."""
    stmt = (
        accounts.update()
        .where(accounts.c.id == uid, accounts.c.access_version == version)
        .values(access_version=accounts.c.access_version + 1)
    )
    if status is not None:
        stmt = stmt.values(status=status)
    return db.scalar(stmt.returning(accounts.c.access_version))


def mark_initialized(db: Session, request_id: UUID, count: int):
    db.execute(
        guard.update()
        .where(guard.c.id == 1, guard.c.bootstrap_request_id.is_(None))
        .values(bootstrap_request_id=request_id, legacy_count=count)
        .returning(guard.c.id)
    ).scalar_one()


def active(db: Session) -> bool:
    return (
        db.scalar(sa.select(guard.c.activation_id).where(guard.c.id == 1)) is not None
    )


def activate(db: Session, request_id: UUID):
    db.execute(
        guard.update()
        .where(
            guard.c.id == 1,
            guard.c.activation_id.is_(None),
            guard.c.bootstrap_request_id.is_not(None),
        )
        .values(activation_id=request_id)
        .returning(guard.c.id)
    ).scalar_one()


def read_accounts(db: Session, ids: set[UUID]):
    # Same order as exclusive writers. Read roles in a later statement after waiting.
    stmt = (
        sa.select(accounts)
        .where(accounts.c.id.in_(ids))
        .order_by(accounts.c.id)
        .with_for_update(read=True)
    )
    return {row.id: row for row in db.execute(stmt)}


def lock_active_policy(db: Session) -> bool:
    return db.scalar(sa.select(sa.func.public.lock_active_policy())) is True


def change_status(
    db: Session,
    actor: UUID,
    target: UUID,
    version: int,
    *,
    suspend: bool,
    reason: str,
    request_id: UUID,
) -> int | None:
    """The restricted database operation writes the matching success audit row."""
    return db.scalar(
        sa.select(
            sa.func.public.change_account_status(
                actor, target, version, suspend, reason, request_id
            )
        )
    )


def change_role(
    db: Session,
    actor: UUID,
    target: UUID,
    version: int,
    role: Role,
    *,
    grant: bool,
    reason: str,
    request_id: UUID,
) -> int | None:
    """Apply one role delta and its success event under the database guard."""
    return db.scalar(
        sa.select(
            sa.func.public.change_staff_role(
                actor, target, version, role.value, grant, reason, request_id
            )
        )
    )
