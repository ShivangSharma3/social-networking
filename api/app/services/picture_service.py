"""The caller supplies a verified subject. Never hold SQL locks across storage I/O."""

from collections.abc import Callable
from typing import BinaryIO

from sqlalchemy.exc import IntegrityError

from app.core.exceptions import (
    AccessDenied,
    AccountMissing,
    PictureNotFound,
    ProcessingUnavailable,
    ProfileMissing,
    ProfileVersionConflict,
)
from app.dao import media_dao, profile_dao
from app.db.database import Session
from app.schemas.profile import ProfileView
from app.services.account_service import require_active_account
from app.services.image_processor import process_picture
from app.services.profile_service import owner_view
from app.storage.base import PictureMissing, PictureStore


def _profile(db, subject, version=None):
    account = require_active_account(db, subject)
    row = profile_dao.find_by_account(db, account.id)
    if row is None:
        raise ProfileMissing()
    if version is not None and row.version != version:
        raise ProfileVersionConflict()
    return row


def check_owner(subject: str):
    with Session.begin() as db:
        return _profile(db, subject).account_id


def upload(
    subject: str, version: int, stream: BinaryIO, mime: str | None, store: PictureStore
) -> ProfileView:
    with Session.begin() as db:
        uid = _profile(db, subject, version).account_id

    data = process_picture(stream, mime)
    with Session.begin() as db:
        if _profile(db, subject, version).account_id != uid:
            raise AccessDenied()
        key = media_dao.reserve(db, uid)

    # A timeout can mean the write actually succeeded. Retain the durable reservation.
    store.put(key, data)
    try:
        with Session.begin() as db:
            if _profile(db, subject, version).account_id != uid:
                raise AccessDenied()
            row = profile_dao.change_picture(db, uid, version, key)
            if row is None:
                raise ProfileVersionConflict()
            return owner_view(row)
    except (AccessDenied, AccountMissing, ProfileMissing, ProfileVersionConflict):
        with Session.begin() as db:
            media_dao.abandon(db, key, uid)
        raise
    except IntegrityError as exc:
        if exc.orig.diag.constraint_name == "ck_picture_reservation":
            with Session.begin() as db:
                media_dao.abandon(db, key, uid)
            raise ProcessingUnavailable() from None
        raise


def read(subject: str, get_store: Callable[[], PictureStore]) -> bytes:
    with Session.begin() as db:
        key = _profile(db, subject).avatar_key
        if key is None:
            raise PictureNotFound()
    try:
        data = get_store().get(key)
    except PictureMissing:
        # A missing blob behind a live reference is a storage inconsistency.
        raise ProcessingUnavailable() from None
    with Session.begin() as db:
        if _profile(db, subject).avatar_key != key:
            raise PictureNotFound()
    return data


def remove(subject: str, version: int) -> ProfileView:
    with Session.begin() as db:
        current = _profile(db, subject, version)
        if current.avatar_key is None:
            raise PictureNotFound()
        row = profile_dao.change_picture(db, current.account_id, version, None)
        if row is None:
            raise ProfileVersionConflict()
        return owner_view(row)
