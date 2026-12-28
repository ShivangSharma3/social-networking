from app.policies.admin import mfa_remaining
from app.schemas.admin_controls import AdminMe
from app.services.audited import Action, audited


def verify_admin(user: dict) -> AdminMe:
    def read(db, decision):
        return AdminMe(
            id=decision.actor.account.id,
            status="active",
            permissions=decision.effective,
            mfa_remaining_seconds=mfa_remaining(
                decision.actor.factors, decision.actor.issued_at, decision.now
            ),
        )

    return audited(user, Action.ME, read)
