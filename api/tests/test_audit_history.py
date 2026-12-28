"""Real audit transactions and signed identities on disposable PostgreSQL."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app.dao import admin_dao
from app.db.database import Session
from app.models import accounts, audit
from tests.api_helpers import client, headers
from tests.test_account_status import change, create, event
from tests.test_staff_roles import command

URL = "/v1/admin/audit"


def read(token, **filters):
    return client.get(URL, headers=token, params=filters)


def test_projection_filtering_and_one_event_per_read():
    actor, owner = create("owner")
    reviewer, token = create("auditor")
    target, _ = create()
    original = event(change(owner, target, 1))
    response = read(
        token,
        actor_account_id=actor,
        target_id=target,
        action="account.suspend",
        outcome="allowed",
        request_id=original.request_id,
    )
    assert (
        response.status_code == 200 and "no-store" in response.headers["cache-control"]
    )
    items = response.json()["items"]
    assert len(items) == 1 and items[0]["id"] == str(original.id)
    assert {
        "subject",
        "reason",
        "previous_status",
        "new_status",
        "affected_role",
    }.isdisjoint(items[0])
    log = event(response)
    assert (log.actor_account_id, log.action, log.outcome) == (
        reviewer,
        "audit.list",
        "allowed",
    )
    for k, v in dict(
        actor_account_id=target,
        target_id=actor,
        action="account.restore",
        outcome="missing",
    ).items():
        assert (
            read(token, request_id=original.request_id, **{k: v}).json()["items"] == []
        )
    result = client.get(f"{URL}/{original.id}", headers=token)
    assert (
        result.json()["reason"] == "Reviewed case 45" and "subject" not in result.json()
    )
    assert result.json()["new_status"] == "suspended"
    record = event(result)
    assert (record.action, record.read_event_id, record.target_id) == (
        "audit.detail",
        original.id,
        None,
    )
    assert read(owner, request_id=record.request_id).json()["items"][0][
        "read_event_id"
    ] == str(original.id)
    assert all(
        x["request_id"] != r.headers["X-Request-ID"]
        for r in [read(token)]
        for x in r.json()["items"]
    )


def test_same_time_cursor_and_live_insert():
    _, token = create("auditor")
    _, other = create("owner")
    moment = datetime.now(UTC) - timedelta(hours=1)
    target = uuid4()
    ids = sorted([uuid4() for _ in range(5)], reverse=True)
    with Session.begin() as db:
        db.execute(
            audit.insert(),
            [
                dict(
                    id=i,
                    subject="hidden",
                    event="private label",
                    created_at=moment,
                    target_id=target,
                    reason="legacy secret",
                )
                for i in ids
            ],
        )
    filters = dict(target_id=target, limit=2)
    page = read(token, **filters).json()
    assert [i["id"] for i in page["items"]] == list(map(str, ids[:2]))
    assert page["items"][0]["legacy_event"] == "legacy"
    detail = client.get(f"{URL}/{ids[0]}", headers=token)
    assert (
        detail.json()["reason"] is None
        and "hidden" not in detail.text
        and "private label" not in detail.text
    )
    with Session.begin() as db:
        admin_dao.record(db, "hidden", "allowed", target)
    cursor = page["next_cursor"]
    for r in [
        read(token, **filters, cursor=cursor + "!"),
        read(token, limit=2, cursor=cursor),
        read(other, **filters, cursor=cursor),
    ]:
        assert r.status_code == 422 and event(r).outcome == "invalid"
    seen = []
    while True:
        seen.extend(i["id"] for i in page["items"])
        if not page["has_more"]:
            assert page["next_cursor"] is None
            break
        page = read(token, **filters, cursor=page["next_cursor"]).json()
    assert seen == list(map(str, ids))
    assert (
        len(
            read(
                token,
                target_id=target,
                start=moment.isoformat(),
                end=(moment + timedelta(seconds=1)).isoformat(),
            ).json()["items"]
        )
        == 5
    )
    assert read(token, target_id=target, end=moment.isoformat()).json()["items"] == []


def test_auth_revocation_and_missing():
    _, owner = create("owner")
    uid, token = create("auditor")
    with Session() as db:
        sub = db.scalar(sa.select(accounts.c.subject).where(accounts.c.id == uid))
    missing = uuid4()
    for h in [create()[1], create("moderator")[1], headers(sub, fva=[1, 16])]:
        for r in [read(h), client.get(f"{URL}/{missing}", headers=h)]:
            assert r.status_code == 403 and event(r).outcome == "denied"
    r = client.get(f"{URL}/{missing}", headers=token)
    assert r.status_code == 404 and event(r).read_event_id == missing
    assert command(owner, uid, 2, "auditor", "revoke").status_code == 200
    assert read(token).status_code == 403


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 101},
        {"subject": "sensitive"},
        {"start": "2025-01-01T00:00:00Z", "end": "2025-03-01T00:00:00Z"},
        {"action": "secret query"},
    ],
)
def test_invalid_query_is_sanitized(params):
    r = read(create("owner")[1], **params)
    assert r.status_code == 422 and r.json()["request_id"] == r.headers["X-Request-ID"]
    assert "secret query" not in r.text and "sensitive" not in r.text


def test_failure_to_audit_withholds_data(monkeypatch):
    _, owner = create("owner")
    target, _ = create()
    original = event(change(owner, target, 1))

    def fail(*args, **kwargs):
        raise sa.exc.SQLAlchemyError("sensitive failure")

    monkeypatch.setattr(admin_dao, "record", fail)
    for r in [read(owner), client.get(f"{URL}/{original.id}", headers=owner)]:
        assert r.status_code == 503 and event(r) is None
        assert (
            "sensitive" not in r.text
            and str(original.id) not in r.text
            and "Reviewed" not in r.text
        )
