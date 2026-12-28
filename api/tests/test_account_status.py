"""Exercise status changes through HTTP with real PostgreSQL transactions."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import sqlalchemy as sa

from app.dao import access_dao
from app.db.database import Session
from app.models import accounts, audit
from app.policies.admin import Role
from tests.api_helpers import client, headers, staff
from tests.test_enforcement import wait_for_waiter

USERS = "/v1/admin/users"


def create(role=None):
    subject = uuid4().hex
    token = headers(subject)
    uid = UUID(client.put("/v1/me", headers=token).raise_for_status().json()["id"])
    if role:
        staff(subject, True, role)
    return uid, token


def change(token, target, version, action="suspend", **extra):
    return client.post(
        f"{USERS}/{target}/{action}",
        headers=token,
        json={"version": version, "reason": "  Reviewed case 45  ", **extra},
    )


def event(response):
    trace = UUID(response.headers["X-Request-ID"])
    if response.status_code != 200:
        assert response.json()["request_id"] == str(trace)
    with Session() as db:
        return db.execute(
            sa.select(audit).where(audit.c.request_id == trace)
        ).one_or_none()


def state(uid):
    with Session() as db:
        return db.execute(
            sa.select(accounts.c.status, accounts.c.access_version).where(
                accounts.c.id == uid
            )
        ).one()


def test_lifecycle_and_stale_decisions():
    actor, admin = create("moderator")
    uid, member = create()
    detail = f"{USERS}/{uid}"
    assert client.get(detail, headers=admin).json()["allowed_actions"] == [
        "users.suspend"
    ]
    assert change(admin, uid, 1, "restore").status_code == 409
    result = change(admin, uid, 1)
    assert result.json() == {"status": "suspended", "access_version": 2}
    row = event(result)
    assert (row.actor_account_id, row.target_id, row.reason) == (
        actor,
        uid,
        "Reviewed case 45",
    )
    assert (row.action, row.previous_status, row.new_status) == (
        "account.suspend",
        "active",
        "suspended",
    )
    assert client.get(detail, headers=admin).json()["allowed_actions"] == [
        "users.restore"
    ]
    for method in (client.get, client.put):
        assert method("/v1/me", headers=member).status_code == 403
    for replay in (change(admin, uid, 1, "restore"), change(admin, uid, 2)):
        assert replay.status_code == 409
        assert replay.json()["error"]["code"] == "ACCESS_CONFLICT"
        row = event(replay)
        assert row.outcome == "conflict" and row.reason is None
    restored = change(admin, uid, 2, "restore")
    assert restored.json() == {"status": "active", "access_version": 3}
    assert event(restored).previous_status == "suspended"
    assert client.get("/v1/me", headers=member).json()["id"] == str(uid)


def test_authority_and_retained_assignments():
    owner, token = create("owner")
    other, mod = create("moderator")
    uid, member = create()
    _, auditor = create("auditor")
    for h, target in [(member, uid), (auditor, uid), (token, owner), (mod, owner)]:
        response = change(h, target, 2)
        assert response.status_code == 403
        assert event(response).outcome == "denied"
    assert change(token, other, 2).status_code == 200
    assert client.get(USERS, headers=mod).status_code == 403
    assert change(mod, uid, 1).status_code == 403
    assert client.get(f"{USERS}/{other}", headers=token).json()["roles"] == [
        "moderator"
    ]
    assert change(token, other, 3, "restore").status_code == 200
    assert client.get(USERS, headers=mod).status_code == 200
    assert state(uid) == ("active", 1)


def test_identity_input_and_target_privacy():
    uid, member = create()
    actor, admin = create("moderator")
    with Session() as db:
        subject = db.scalar(sa.select(accounts.c.subject).where(accounts.c.id == actor))
    assert change({}, uid, 1).status_code == 401
    assert (
        change(headers(subject, azp="https://wrong.invalid"), uid, 1).status_code == 401
    )
    assert change(headers(subject, fva=[1, 16]), uid, 1).status_code == 403
    assert change(member, uuid4(), 1).status_code == 403
    missing = change(admin, uuid4(), 1)
    assert missing.status_code == 404 and event(missing).outcome == "missing"
    for invalid in (
        {"reason": "  "},
        {"reason": "x" * 501},
        {"actor": "spoof"},
        {"status": "active"},
    ):
        result = change(admin, uid, 1, **invalid)
        assert result.status_code == 422 and event(result) is None
    assert change(admin, uid, True).status_code == 422
    assert state(uid) == ("active", 1)


def test_one_winner_for_same_version():
    _, first = create("moderator")
    _, second = create("moderator")
    uid, _ = create()
    start = Barrier(2)

    def race(token):
        start.wait(timeout=5)
        return change(token, uid, 1)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(race, [first, second]))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert {event(r).outcome for r in results} == {"allowed", "conflict"}
    assert state(uid) == ("suspended", 2)


def test_owners_cannot_suspend_each_other_simultaneously():
    a, first = create("owner")
    b, second = create("owner")
    start = Barrier(2)

    def race(args):
        start.wait(timeout=5)
        return change(*args, 2)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(race, [(first, b), (second, a)]))
    assert sorted(r.status_code for r in results) == [200, 403]
    assert {state(a), state(b)} == {("active", 2), ("suspended", 3)}


def test_waiting_command_rechecks_revoked_actor():
    actor, token = create("moderator")
    uid, _ = create()
    with ThreadPoolExecutor(1) as pool:
        with Session.begin() as db:
            access_dao.lock_guard(db)
            access_dao.lock_accounts(db, {actor})
            access_dao.revoke(db, actor, Role.MODERATOR)
            access_dao.advance(db, actor, 2)
            pending = pool.submit(change, token, uid, 1)
            wait_for_waiter(db)
        assert pending.result(timeout=5).status_code == 403
    assert state(uid) == ("active", 1)


def test_status_write_rolls_back_if_success_audit_fails(monkeypatch):
    _, token = create("moderator")
    uid, _ = create()
    original = access_dao.change_status

    def fail(*args, **kwargs):
        # A whitespace-only reason fails the database audit constraint after UPDATE.
        return original(*args, **{**kwargs, "reason": " "})

    monkeypatch.setattr(access_dao, "change_status", fail)
    result = change(token, uid, 1)
    assert result.status_code == 503 and event(result) is None
    assert state(uid) == ("active", 1)
