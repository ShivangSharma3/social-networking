import base64
from datetime import UTC, datetime
from uuid import UUID

from app.core.exceptions import AccessDenied, AccountMissing, InvalidCursor
from app.dao import directory_dao
from app.policies.admin import Permission, Role, require
from app.schemas.admin_controls import AccountDetail, OwnerAccountDetail
from app.schemas.directory import DirectoryPage, DirectoryStats, DirectoryUser, Filters
from app.services.audited import Action, audited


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


def list_users(user: dict, filters: Filters) -> DirectoryPage:
    def read(db, decision):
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

    return audited(user, Action.SEARCH if filters.q else Action.LIST, read)


def get_user(user: dict, account_id: UUID) -> OwnerAccountDetail | AccountDetail:
    def read(db, decision):
        row = directory_dao.detail(db, account_id)
        if row is None:
            raise AccountMissing()
        actions = set()
        candidates = [
            Permission.SUSPEND if row.status == "active" else Permission.RESTORE
        ]
        if row.status == "active" and decision.target.roles != frozenset(Role):
            candidates.append(Permission.GRANT)
        if decision.target.roles:
            candidates.append(Permission.REVOKE)
        if row.profile_completed:
            candidates.extend((Permission.PICTURE_STATUS, Permission.PICTURE_REMOVE))
        for action in candidates:
            try:
                require(
                    decision.actor, action, now=decision.now, target=decision.target
                )
            except AccessDenied:
                continue
            actions.add(action)
        fields = DirectoryUser.model_validate(row).model_dump()
        fields.update(access_version=row.access_version, allowed_actions=actions)
        if Role.OWNER in decision.actor.account.roles:
            return OwnerAccountDetail(**fields, roles=decision.target.roles)
        return AccountDetail(**fields)

    return audited(user, Action.DETAIL, read, target=account_id)


def stats(user: dict) -> DirectoryStats:
    return audited(
        user,
        Action.STATS,
        lambda db, _: DirectoryStats.model_validate(directory_dao.stats(db)),
    )
