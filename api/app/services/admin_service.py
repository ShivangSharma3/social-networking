from app.schemas.admin_controls import AdminMe
from app.services.audited import Action, audited


def verify_admin(user: dict) -> AdminMe:
    def read(db, decision):
        return AdminMe(
            id=decision.actor.account.id, status="active", permissions=decision.effective
        )

    return audited(user, Action.ME, read)
