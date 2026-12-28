from app.core.exceptions import AccessDenied, AccountMissing, AccountSuspended
from app.dao import account_dao
from app.db.database import Session
from app.schemas.account import AccountView


def _active_account(row) -> AccountView:
    if row is None:
        raise AccountMissing()
    if row.status == "suspended":
        raise AccountSuspended()
    if row.status != "active":
        raise AccessDenied()
    return AccountView(id=row.id, status=row.status)


def provision_account(subject: str) -> AccountView:
    with Session.begin() as db:
        return _active_account(account_dao.provision(db, subject))


def require_active_account(db, subject: str) -> AccountView:
    """Keep the account stable through the caller's protected transaction."""
    return _active_account(account_dao.find_by_subject(db, subject, lock=True))


def get_account(subject: str) -> AccountView:
    with Session.begin() as db:
        return require_active_account(db, subject)
