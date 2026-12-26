import base64
from datetime import UTC, datetime
from uuid import UUID

from app.core.exceptions import AccessDenied, AccountMissing, InvalidCursor
from app.dao import admin_dao, directory_dao
from app.db.database import Session
from app.schemas.directory import DirectoryPage, DirectoryStats, DirectoryUser, Filters
from app.services.admin_service import authorized_admin


def encode_cursor(created_at: datetime, uid: UUID) -> str:
    position = f"{created_at.astimezone(UTC).isoformat()}|{uid}"
    return base64.urlsafe_b64encode(position.encode()).decode()


def decode_cursor(value: str):
    # The cursor is just a position. It never conveys authorization.
    try:
        raw = base64.b64decode(value, altchars=b"-_", validate=True).decode("ascii")
        timestamp, uid = raw.split("|")
        when = datetime.fromisoformat(timestamp)
        key = UUID(uid)
        if when.tzinfo is None or encode_cursor(when, key) != value:
            raise InvalidCursor()
        return when, key
    except (ValueError, OverflowError):
        raise InvalidCursor() from None


def _read(user, action, operation, target=None):
    """Audit before returning data. Denied or missing reads also commit an event."""
    subject = user["sub"]
    failure = None
    with Session.begin() as db:
        if authorized_admin(db, subject, user.get("fva")) is None:
            failure = AccessDenied()
            outcome = "denied"
        else:
            try:
                result = operation(db)
                outcome = "allowed"
            except (AccountMissing, InvalidCursor) as exc:
                failure = exc
                outcome = "missing" if isinstance(exc, AccountMissing) else "invalid"
        admin_dao.record(db, subject, f"directory.{action}.{outcome}", target)
    if failure:
        raise failure
    return result


def list_users(user: dict, filters: Filters) -> DirectoryPage:
    def read(db):
        after = decode_cursor(filters.cursor) if filters.cursor else None
        rows = directory_dao.page(db, filters, after)
        items = [DirectoryUser.model_validate(row) for row in rows[: filters.limit]]
        more = len(rows) > filters.limit
        return DirectoryPage(
            items=items,
            has_more=more,
            next_cursor=encode_cursor(items[-1].created_at, items[-1].id)
            if more
            else None,
        )

    return _read(user, "search" if filters.q else "list", read)


def get_user(user: dict, account_id: UUID) -> DirectoryUser:
    def read(db):
        row = directory_dao.detail(db, account_id)
        if row is None:
            raise AccountMissing()
        return DirectoryUser.model_validate(row)

    return _read(user, "detail", read, account_id)


def stats(user: dict) -> DirectoryStats:
    return _read(
        user, "stats", lambda db: DirectoryStats.model_validate(directory_dao.stats(db))
    )
