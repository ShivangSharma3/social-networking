import time

from app.core.exceptions import AccessDenied
from app.dao import access_dao, account_dao, admin_dao
from app.db.database import Session
from app.schemas.account import AccountView

MFA_MAX_MINUTES = 15


def _recent_mfa(factors: object) -> bool:
    """Clerk's second factor age is in minutes. A negative age means unverified."""
    return (
        isinstance(factors, list)
        and len(factors) == 2
        and type(factors[1]) is int
        and 0 <= factors[1] <= MFA_MAX_MINUTES
    )


def authorized_admin(db, subject: str, factors: object, *, lock=False, issued_at=None):
    user = account_dao.find_by_subject(db, subject, lock=lock)
    if user is None or user.status != "active" or not _recent_mfa(factors):
        return None
    if not admin_dao.is_admin(db, user.id):
        return None
    if issued_at is not None:
        # Include whole minutes elapsed since Clerk sampled the factor age.
        if (
            type(issued_at) is not int
            or factors[1] + (time.time() - issued_at) // 60 > MFA_MAX_MINUTES
        ):
            return None
    return user


def verify_admin(subject: str, factors: object) -> AccountView:
    with Session.begin() as db:
        user = authorized_admin(db, subject, factors)
        allowed = user is not None
        admin_dao.record(db, subject, "allowed" if allowed else "denied")
    # Commit the audit event even when access was denied.
    if not allowed:
        raise AccessDenied()
    return AccountView(id=user.id, status=user.status)


def change_admin(subject, grant):
    with Session.begin() as db:
        # Serialize with bootstrap, then with protected operations holding FOR SHARE
        # on the actor. This lets the API read admin_grants without UPDATE rights.
        access_dao.lock_guard(db)
        user = account_dao.find_by_subject(db, subject)
        if not user:
            raise ValueError("Sign in first")
        access_dao.lock_accounts(db, {user.id})
        admin_dao.set_admin(db, user.id, grant)
        admin_dao.record(db, subject, "operator_grant" if grant else "operator_revoke")
