from datetime import UTC, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa

from app.dao import admin_dao
from app.db.database import Session
from app.models import accounts, audit, profiles
from tests.api_helpers import client, headers, staff

URL = "/v1/admin/users"


def add(name=None, stamp=None, status="active"):
    uid = uuid4()
    with Session.begin() as db:
        db.execute(
            accounts.insert().values(
                id=uid,
                subject=uid.hex,
                status=status,
                created_at=stamp or datetime.now(UTC),
            )
        )
        if name:
            db.execute(
                profiles.insert().values(
                    account_id=uid,
                    username="t_" + uid.hex[:20],
                    display_name=name,
                    bio="private",
                    gender="private",
                    date_of_birth="2000-01-01",
                )
            )
    return uid


@pytest.fixture
def admin():
    uid = add()
    staff(uid.hex, True)
    yield uid
    staff(uid.hex, False)


def events(uid):
    with Session.begin() as db:
        return db.execute(
            sa.select(audit.c.event, audit.c.target_id).where(
                audit.c.subject == uid.hex
            )
        ).all()


def get(uid, **params):
    r = client.get(URL, headers=headers(uid.hex), params=params)
    assert r.status_code == 200 and "no-store" in r.headers["cache-control"], r.text
    return r.json()


def test_cursor_ties_and_insert(admin):
    marker = uuid4().hex
    stamp = datetime.now(UTC)
    ids = sorted([add(marker, stamp) for _ in range(5)], reverse=True)
    first = get(admin, q=marker, limit=2)
    add(marker)
    second = get(admin, q=marker, limit=2, cursor=first["next_cursor"])
    third = get(admin, q=marker, limit=2, cursor=second["next_cursor"])
    assert [
        row["id"] for page in [first, second, third] for row in page["items"]
    ] == list(map(str, ids))
    assert not third["has_more"] and third["next_cursor"] is None
    assert ("directory.search.allowed", None) in events(admin)


def test_pending_profile_and_stats(admin):
    h = headers(admin.hex)
    before = client.get(URL + "/stats", headers=h).json()
    pending = add()
    add("Profile", status="suspended")
    after = client.get(URL + "/stats", headers=h).json()
    assert after == {
        k: before[k] + n
        for k, n in dict(total=2, active=1, pending=1, completed=1).items()
    }
    row = get(admin, profile="pending", status="active", limit=1)["items"][0]
    assert (
        row["id"] == str(pending)
        and not row["profile_completed"]
        and row["username"] is None
    )


def test_search_projection_and_detail(admin):
    term = uuid4().hex[:10]
    uid = add(term + "_%", status="suspended")
    add(term + "ab")
    (row,) = get(admin, q=term.upper() + "_%")["items"]
    assert row["id"] == str(uid)
    assert set(row) == {
        "id",
        "status",
        "created_at",
        "username",
        "display_name",
        "profile_completed",
    }
    assert get(
        admin, q=row["username"].upper(), status="suspended", profile="complete"
    )["items"] == [row]
    assert not get(admin, q=term + "_%", status="active")["items"]
    detail = client.get(URL + "/" + str(uid), headers=headers(admin.hex)).json()
    assert set(detail.pop("allowed_actions")) == {
        "pictures.status",
        "pictures.remove",
        "users.restore",
    }
    assert detail == {**row, "access_version": 1}
    unknown = uuid4()
    assert (
        client.get(URL + "/" + str(unknown), headers=headers(admin.hex)).status_code
        == 404
    )
    assert ("directory.detail.allowed", uid) in events(admin)
    assert ("directory.detail.missing", unknown) in events(admin)


@pytest.mark.parametrize("suffix", ["", "/stats", "/" + str(uuid4())])
def test_protected(admin, suffix):
    member = add()
    assert client.get(URL + suffix).status_code == 401
    for h in (
        headers(member.hex),
        headers(admin.hex, fva=[0, 16]),
        headers(admin.hex, fva=[1, -1]),
    ):
        assert client.get(URL + suffix, headers=h).status_code == 403
    assert any(e.endswith(".denied") for e, _ in events(member))
    staff(admin.hex, False)
    assert client.get(URL + suffix, headers=headers(admin.hex)).status_code == 403


@pytest.mark.parametrize(
    "params",
    [
        {"cursor": "bad!"},
        {"cursor": "a"},
        {"limit": 0},
        {"limit": 101},
        {"q": "\x00"},
        {"status": "wrong"},
        {"profile": "wrong"},
    ],
)
def test_invalid(admin, params):
    assert client.get(URL, headers=headers(admin.hex), params=params).status_code == 422


def test_fail_closed(monkeypatch, admin):
    def fail(*args, **kwargs):
        raise RuntimeError("logging unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(admin_dao, "record", fail)
        response = client.get(URL, headers=headers(admin.hex))
        assert response.status_code == 500
        assert response.json() == {"detail": "Internal server error"}
        assert response.headers["X-Request-ID"]


def test_suspended_admin(admin):
    with Session.begin() as db:
        db.execute(
            accounts.update().where(accounts.c.id == admin).values(status="suspended")
        )
    assert client.get(URL, headers=headers(admin.hex)).status_code == 403
