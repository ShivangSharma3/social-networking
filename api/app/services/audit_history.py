"""Bounded audit reads with signed, reviewer-specific keyset cursors."""

import base64
import binascii
import hmac
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.core.exceptions import AuditEventMissing, InvalidCursor
from app.dao import audit_dao
from app.schemas.admin_controls import (
    AuditDetail,
    AuditFilters,
    AuditPage,
    AuditSummary,
)
from app.services.audited import Action, audited

# Single-process development can discard cursors on restart.
_key = os.getenv("AUDIT_CURSOR_KEY")
if _key and len(_key.encode()) < 32:
    raise RuntimeError("AUDIT_CURSOR_KEY requires at least 32 bytes")
KEY = _key.encode() if _key else secrets.token_bytes(32)
WINDOW = timedelta(days=31)


def sign(payload: bytes, actor: UUID, filters: AuditFilters):
    scope = filters.model_dump_json(exclude={"cursor"}).encode()
    return hmac.digest(
        KEY, b"audit-v1" + actor.bytes + scope + b"\0" + payload, "sha256"
    )


def encode(actor, filters, start, end, last):
    data = json.dumps(
        [start.isoformat(), end.isoformat(), last.created_at.isoformat(), str(last.id)]
    ).encode()
    return base64.urlsafe_b64encode(sign(data, actor, filters) + data).decode()


def bounds(actor: UUID, filters: AuditFilters):
    if filters.cursor:
        try:
            raw = base64.b64decode(filters.cursor, altchars=b"-_", validate=True)
            signature, data = raw[:32], raw[32:]
            if (
                not hmac.compare_digest(signature, sign(data, actor, filters))
                or base64.urlsafe_b64encode(raw).decode() != filters.cursor
            ):
                raise InvalidCursor()
            start, end, stamp, uid = json.loads(data)
            return (
                datetime.fromisoformat(start),
                datetime.fromisoformat(end),
                (datetime.fromisoformat(stamp), UUID(uid)),
            )
        except (ValueError, binascii.Error):
            raise InvalidCursor() from None
    try:
        end = filters.end or (
            filters.start + WINDOW if filters.start else datetime.now(UTC)
        )
        return filters.start or end - WINDOW, end, None
    except OverflowError:
        raise InvalidCursor() from None


def list_events(user: dict, filters: AuditFilters) -> AuditPage:
    def read(db, decision):
        actor = decision.actor.account.id
        start, end, after = bounds(actor, filters)
        rows = audit_dao.page(db, filters, start, end, after)
        items = [AuditSummary.model_validate(row) for row in rows[: filters.limit]]
        more = len(rows) > filters.limit
        return AuditPage(
            items=items,
            has_more=more,
            next_cursor=encode(actor, filters, start, end, items[-1]) if more else None,
        )

    return audited(user, Action.AUDIT_LIST, read)


def get_event(user: dict, event_id: UUID) -> AuditDetail:
    def read(db, _):
        row = audit_dao.detail(db, event_id)
        if row is None:
            raise AuditEventMissing()
        return AuditDetail.model_validate(row)

    return audited(user, Action.AUDIT_DETAIL, read, read_event_id=event_id)
