from app.core.exceptions import AccessDenied
from app.dao import account_dao, admin_dao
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


def authorized_admin(db, subject: str, factors: object):
    user = account_dao.find_by_subject(db, subject)
    if user is None or user.status != "active" or not _recent_mfa(factors):
        return None
    return user if admin_dao.is_admin(db, user.id) else None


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
        user = account_dao.find_by_subject(db, subject)
        if not user:
            raise ValueError("Sign in first")
        admin_dao.set_admin(db, user.id, grant)
        admin_dao.record(db, subject, "operator_grant" if grant else "operator_revoke")
