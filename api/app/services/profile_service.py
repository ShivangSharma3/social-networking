"""Profile policy and transaction boundaries."""

from sqlalchemy.exc import IntegrityError

from app.core.exceptions import (
    ProfileExists,
    ProfileMissing,
    ProfileVersionConflict,
    UsernameTaken,
)
from app.dao import profile_dao
from app.db.database import Session
from app.schemas.profile import (
    ProfileCreate,
    ProfileUpdate,
    ProfileView,
    UsernameAvailability,
)
from app.services.account_service import require_active_account


def _owner_view(row) -> ProfileView:
    # Pre-migration rows have no avatar_key. Never return the storage key itself.
    return ProfileView.model_validate(
        {**row, "has_picture": row.get("avatar_key") is not None}
    )


def check_username(subject: str, username: str) -> UsernameAvailability:
    with Session.begin() as db:
        require_active_account(db, subject)
        return UsernameAvailability(
            username=username, available=not profile_dao.username_exists(db, username)
        )


def create_profile(subject: str, data: ProfileCreate) -> ProfileView:
    fields = data.writable_fields()
    try:
        with Session.begin() as db:
            account = require_active_account(db, subject)
            # A separate availability query cannot guarantee a successful insert.
            row = profile_dao.insert_profile(db, account.id, fields)
            return _owner_view(row)
    except IntegrityError as exc:
        # The failed transaction has already rolled back. Only map known conflicts.
        constraint = exc.orig.diag.constraint_name
        if constraint == "uq_profiles_username":
            raise UsernameTaken() from None
        if constraint == "profiles_pkey":
            raise ProfileExists() from None
        raise


def get_profile(subject: str) -> ProfileView:
    with Session.begin() as db:
        account = require_active_account(db, subject)
        row = profile_dao.find_by_account(db, account.id)
        if row is None:
            raise ProfileMissing()
        return _owner_view(row)


def update_profile(subject: str, data: ProfileUpdate) -> ProfileView:
    with Session.begin() as db:
        account = require_active_account(db, subject)
        row = profile_dao.update_if_current(
            db, account.id, data.version, data.writable_fields()
        )
        if row is None:
            # Only a failed write needs another query to distinguish missing from stale.
            if profile_dao.find_by_account(db, account.id) is None:
                raise ProfileMissing()
            raise ProfileVersionConflict()
        return _owner_view(row)
