"""One transaction for the moderation decision, cleanup trigger and audit."""

from uuid import UUID

from app.core.exceptions import (
    AccountMissing,
    PictureNotFound,
    ProfileMissing,
    ProfileVersionConflict,
)
from app.dao import profile_dao
from app.schemas.moderation import PictureStatus, Removal
from app.services.audited import Action, audited


def moderate(user: dict, target: UUID, removal: Removal | None = None) -> PictureStatus:
    def operation(db, decision):
        if removal is None:
            row = profile_dao.picture_status(db, target)
            if row is None:
                raise ProfileMissing()
            return PictureStatus(has_picture=row.has_picture, version=row.version)

        updated = profile_dao.change_picture(db, target, removal.version, None)
        if updated is not None:
            return PictureStatus(has_picture=False, version=updated["version"])
        current = profile_dao.picture_status(db, target)
        if current and current.version != removal.version:
            raise ProfileVersionConflict()
        raise PictureNotFound()

    try:
        return audited(
            user,
            Action.REMOVE if removal else Action.STATUS,
            operation,
            target=target,
            reason=removal.reason if removal else None,
        )
    except AccountMissing:
        # Preserve the existing picture API's 404 codes.
        if removal:
            raise PictureNotFound() from None
        raise ProfileMissing() from None
