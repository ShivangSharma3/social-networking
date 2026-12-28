"""Real requests, signed test tokens, and deterministic PostgreSQL lock ordering."""

import time
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from app.dao import access_dao, profile_dao
from app.db.database import Session
from app.models import accounts, profiles
from app.policies.admin import Role
from tests.api_helpers import client, headers, staff

ADMIN = "/v1/admin"
PROFILE = "/v1/me/profile"


def member():
    sub = uuid4().hex
    token = headers(sub)
    uid = UUID(client.put("/v1/me", headers=token).raise_for_status().json()["id"])
    client.post(
        PROFILE, headers=token, json={"username": sub[:15], "display_name": "Demo"}
    ).raise_for_status()
    return sub, uid, token


def test_real_roles_and_target_scope():
    sub, uid, token = member()
    other, target, _ = member()
    staff(other, True, "auditor")
    path = f"{ADMIN}/users/{target}"
    own = f"{ADMIN}/users/{uid}"
    assert (
        client.get(ADMIN + "/me", headers=headers(sub, roles=["owner"])).status_code
        == 403
    )
    staff(sub, True, "auditor")
    assert set(client.get(ADMIN + "/me", headers=token).json()["permissions"]) == {
        "admin.read",
        "audit.read",
    }
    assert client.get(ADMIN + "/users", headers=token).status_code == 403
    staff(sub, True)
    detail = client.get(path, headers=token).raise_for_status().json()
    assert "roles" not in detail and detail["allowed_actions"] == []
    assert client.get(path + "/picture/status", headers=token).status_code == 403
    assert (
        client.post(
            path + "/picture/removal",
            headers=token,
            json={"version": 1, "reason": "case"},
        ).status_code
        == 403
    )
    staff(sub, True, "owner")
    assert client.get(path, headers=token).json()["roles"] == ["auditor"]
    assert client.get(path + "/picture/status", headers=token).status_code == 200
    assert client.get(own + "/picture/status", headers=token).status_code == 403
    assert (
        client.post(
            own + "/picture/removal",
            headers=token,
            json={"version": 1, "reason": "case"},
        ).status_code
        == 403
    )
    staff(sub, False, "owner")
    assert client.get(path + "/picture/status", headers=token).status_code == 403
    stale = headers(sub, fva=[1, 15], iat=int(time.time()) - 65)
    for endpoint in ["/me", "/users", "/users/stats", "/users/" + str(target)]:
        assert client.get(ADMIN + endpoint, headers=stale).status_code == 403


def test_suspended_jwt_cannot_reprovision_or_access_any_member_resource(monkeypatch):
    from app.dependencies import pictures

    def unavailable():
        pytest.fail("Storage opened before suspension check")

    monkeypatch.setattr(pictures, "picture_store", unavailable)
    sub, uid, token = member()
    staff(sub, True)
    with Session.begin() as db:
        db.execute(
            accounts.update().where(accounts.c.id == uid).values(status="suspended")
        )
    for path in (
        "/v1/me",
        PROFILE,
        PROFILE + "/picture",
        "/v1/usernames/sample/availability",
        ADMIN + "/me",
        ADMIN + "/users",
    ):
        assert client.get(path, headers=token).status_code == 403
    assert client.put("/v1/me", headers=token).status_code == 403
    assert client.put(PROFILE + "/picture", headers=token).status_code == 403
    assert (
        client.delete(PROFILE + "/picture?version=1", headers=token).status_code == 403
    )
    assert (
        client.patch(
            PROFILE, headers=token, json={"version": 1, "bio": "denied"}
        ).status_code
        == 403
    )
    with Session.begin() as db:
        assert (
            db.scalar(sa.select(accounts.c.status).where(accounts.c.id == uid))
            == "suspended"
        )


def wait_for_waiter(db):
    # Observe the dependency in PostgreSQL, without treating a fixed sleep as proof.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        # A new worker connection may start after the first activity snapshot.
        db.execute(sa.text("SELECT pg_stat_clear_snapshot()"))
        if db.scalar(
            sa.text("""SELECT EXISTS (SELECT FROM pg_stat_activity WHERE datname=current_database()
             AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))""")
        ):
            return
        time.sleep(0.01)
    pytest.fail("The competing request never blocked on the access lock")


@pytest.mark.parametrize("revoke", [False, True])
def test_committed_change_wins_against_waiting_request(revoke):
    sub, uid, token = member()
    staff(sub, True)
    with ThreadPoolExecutor(1) as pool:
        with Session.begin() as db:
            if revoke:
                access_dao.revoke(db, uid, Role.MODERATOR)
                waiting = pool.submit(client.get, ADMIN + "/users", headers=token)
            else:
                db.execute(
                    accounts.update()
                    .where(accounts.c.id == uid)
                    .values(status="suspended")
                )
                waiting = pool.submit(
                    client.patch,
                    PROFILE,
                    headers=token,
                    json={"version": 1, "bio": "too late"},
                )
            wait_for_waiter(db)
        assert waiting.result(timeout=5).status_code == 403
    with Session() as db:
        assert (
            db.scalar(sa.select(profiles.c.version).where(profiles.c.account_id == uid))
            == 1
        )


@pytest.mark.parametrize("create", [True, False])
def test_profile_writer_keeps_guard_through_sql(monkeypatch, create):
    sub = uuid4().hex
    token = headers(sub)
    uid = UUID(client.put("/v1/me", headers=token).raise_for_status().json()["id"])
    payload = {"username": sub[:15], "display_name": "Example"}
    if not create:
        client.post(PROFILE, headers=token, json=payload).raise_for_status()
    name = "insert_profile" if create else "update_if_current"
    original = getattr(profile_dao, name)

    def probe(*args):
        with Session() as competing, pytest.raises(sa.exc.OperationalError) as caught:
            competing.execute(
                sa.select(accounts.c.id)
                .where(accounts.c.id == uid)
                .with_for_update(nowait=True)
            )
        assert caught.value.orig.sqlstate == "55P03"
        return original(*args)

    monkeypatch.setattr(profile_dao, name, probe)
    if create:
        assert client.post(PROFILE, headers=token, json=payload).status_code == 201
    else:
        assert (
            client.patch(
                PROFILE, headers=token, json={"version": 1, "bio": "first"}
            ).status_code
            == 200
        )


def test_session_recovery_signals_are_scoped_to_the_current_actor():
    sub, uid, token = member()
    stale = headers(sub, fva=[1, 16])
    me = ADMIN + "/me"
    assert "MFA_REQUIRED" not in client.get(me, headers=stale).text
    staff(sub, True, "auditor")
    result = client.get(me, headers=stale)
    assert (
        result.status_code == 403 and result.json()["error"]["code"] == "MFA_REQUIRED"
    )
    near_expiry = headers(sub, fva=[1, 15], iat=int(time.time()) - 30)
    assert 0 < client.get(me, headers=near_expiry).json()["mfa_remaining_seconds"] <= 30
    from tests.test_account_status import change, create, event

    assert event(result).outcome == "denied"
    _, owner = create("owner")
    assert change(owner, uid, 2).status_code == 200
    assert "MFA_REQUIRED" not in client.get(me, headers=stale).text
    assert (
        client.get("/v1/me", headers=token).json()["error"]["code"]
        == "ACCOUNT_SUSPENDED"
    )
    assert change(owner, uid, 3, "restore").status_code == 200
    assert client.get(me, headers=token).status_code == 200
