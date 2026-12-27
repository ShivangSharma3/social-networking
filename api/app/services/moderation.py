"""One transaction for the moderation decision, cleanup trigger and audit."""

from uuid import UUID

from app.core.exceptions import (
    AccessDenied,
    PictureNotFound,
    ProfileMissing,
    ProfileVersionConflict,
)
from app.dao import admin_dao, profile_dao
from app.db.database import Session
from app.schemas.moderation import PictureStatus, Removal
from app.services.admin_service import authorized_admin


def moderate(user: dict, target: UUID, removal: Removal | None = None) -> PictureStatus:
    actor = user["sub"]
    action = "remove" if removal else "status"
    failure = None
    reason = None
    with Session.begin() as db:
        if (
            authorized_admin(
                db, actor, user.get("fva"), lock=True, issued_at=user["iat"]
            )
            is None
        ):
            outcome, failure = "denied", AccessDenied()
        elif removal is None:
            row = profile_dao.picture_status(db, target)
            if row is None:
                outcome, failure = "missing", ProfileMissing()
            else:
                outcome = "allowed"
                result = PictureStatus(has_picture=row.has_picture, version=row.version)
        else:
            updated = profile_dao.change_picture(db, target, removal.version, None)
            if updated is not None:
                outcome, reason = "allowed", removal.reason
                result = PictureStatus(has_picture=False, version=updated["version"])
            else:
                current = profile_dao.picture_status(db, target)
                if current and current.version != removal.version:
                    outcome, failure = "conflict", ProfileVersionConflict()
                else:
                    outcome, failure = "missing", PictureNotFound()
        admin_dao.record(
            db, actor, f"picture.{action}.{outcome}", target, reason=reason
        )

    # Expected refusals commit their audit event before returning an HTTP error.
    if failure:
        raise failure
    return result
