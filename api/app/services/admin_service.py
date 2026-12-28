from app.core.exceptions import AccessDenied
from app.dao import admin_dao
from app.db.database import Session
from app.policies.admin import Permission
from app.schemas.admin_controls import AdminMe
from app.services.authorization import authorize


def verify_admin(user: dict) -> AdminMe:
    with Session.begin() as db:
        try:
            decision = authorize(db, user, Permission.ADMIN_READ)
        except AccessDenied:
            decision = None
        admin_dao.record(db, user["sub"], "allowed" if decision else "denied")
    if decision is None:
        raise AccessDenied()
    return AdminMe(
        id=decision.actor.account.id, status="active", permissions=decision.effective
    )
