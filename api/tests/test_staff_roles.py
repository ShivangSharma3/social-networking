"""Role commands against disposable PostgreSQL and signed test identities."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import sqlalchemy as sa

from app.dao import access_dao
from app.db.database import Session
from app.models import accounts
from tests.api_helpers import client, headers, staff
from tests.test_account_status import USERS, change, create, event, state


def command(token, uid, version, role="moderator", action="grant", **extra):
    return change(
        token, uid, version, f"roles/{action}", role=role, reason="  Case 46  ", **extra
    )


def test_same_session_gains_and_loses_only_selected_permissions():
    actor, owner = create("owner")
    uid, member = create()
    detail = f"{USERS}/{uid}"
    assert client.get(USERS, headers=member).status_code == 403
    assert "roles.grant" in client.get(detail, headers=owner).json()["allowed_actions"]
    result = command(owner, uid, 1)
    assert result.json() == dict(roles=["moderator"], status="active", access_version=2)
    row = event(result)
    assert (
        row.action,
        row.actor_account_id,
        row.target_id,
        row.reason,
        row.affected_role,
        row.outcome,
    ) == ("role.grant", actor, uid, "Case 46", "moderator", "allowed")
    assert client.get(USERS, headers=member).status_code == 200
    assert set(command(owner, uid, 2, "auditor").json()["roles"]) == {
        "moderator",
        "auditor",
    }
    result = command(owner, uid, 3, action="revoke")
    assert result.json()["roles"] == ["auditor"]
    assert event(result).action == "role.revoke"
    assert client.get(USERS, headers=member).status_code == 403
    assert client.get("/v1/me", headers=member).status_code == 200


def test_authority_is_loaded_from_db():
    actor, owner = create("owner")
    uid, member = create()
    mod, _ = create("moderator")
    with Session() as db:

        def subject(account):
            return db.scalar(
                sa.select(accounts.c.subject).where(accounts.c.id == account)
            )

        name = subject(mod)
        stale = headers(subject(actor), fva=[1, 16])
    staff(name, True, "auditor")
    for token, target in [
        (headers(name, roles=["owner"]), uid),
        (member, uid),
        (stale, uid),
        (owner, actor),
    ]:
        result = command(token, target, 2 if target == actor else 1, "owner")
        assert result.status_code == 403
        row = event(result)
        assert row.outcome == "denied" and row.reason is None
    assert command(owner, actor, 2, "owner", "revoke").status_code == 403
    assert command(owner, uuid4(), 1).status_code == 404
    assert command(owner, uid, 1, "superuser").status_code == 422
    assert command(owner, uid, 1, actor=str(actor)).status_code == 422
    assert state(uid) == ("active", 1)


def test_suspension_and_conflicts():
    _, owner = create("owner")
    uid, second = create()
    assert command(owner, uid, 1, "owner").status_code == 200
    assert change(owner, uid, 2).status_code == 200
    other, _ = create()
    assert command(second, other, 1).status_code == 403
    for result in [
        command(owner, uid, 3),
        command(owner, uid, 2, "owner", "revoke"),
        command(owner, uid, 3, "auditor", "revoke"),
    ]:
        assert result.status_code == 409
        assert event(result).outcome == "conflict"
    assert command(owner, uid, 3, "owner", "revoke").json()["roles"] == []
    assert change(owner, uid, 4, "restore").status_code == 200
    assert command(second, other, 1).status_code == 403
    assert command(owner, uid, 5).status_code == 200
    assert command(owner, uid, 6).status_code == 409


def test_status_and_roles_share_version():
    _, owner = create("owner")
    uid, _ = create()
    barrier = Barrier(2)

    def execute(fn):
        barrier.wait(timeout=5)
        return fn(owner, uid, 1)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(execute, [command, change]))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert sorted(event(r).outcome for r in results) == ["allowed", "conflict"]
    assert state(uid)[1] == 2


def test_audit_failure_rolls_back_assignment(monkeypatch):
    _, owner = create("owner")
    uid, member = create()
    original = access_dao.change_role

    def fail(*args, **kwargs):
        return original(*args, **{**kwargs, "reason": " "})

    monkeypatch.setattr(access_dao, "change_role", fail)
    result = command(owner, uid, 1)
    assert result.status_code == 503 and event(result) is None
    assert state(uid) == ("active", 1)
    assert client.get(USERS, headers=member).status_code == 403
