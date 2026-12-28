"""All fixture changes roll back on session close in the dedicated test database."""

from uuid import uuid4

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from app.dao import access_dao as access
from app.dao import account_dao, admin_dao
from app.db.database import Session
from app.models import accounts, audit, grants, guard, roles
from app.policies.admin import Role
from app.services.role_bootstrap import ReviewRequired, prepare


@pytest.fixture
def db():
    with Session() as db:
        assert access.lock_guard(db).bootstrap_request_id is None
        assert not access.assignments(db)
        db.execute(grants.delete())
        yield db


def member(db, legacy=False):
    uid = account_dao.provision(db, uuid4().hex).id
    if legacy:
        admin_dao.set_admin(db, uid, True)
    return uid


def test_fresh_requires_explicit_choice(db):
    uid = member(db)
    with pytest.raises(ReviewRequired):
        prepare(db, uid, reason="test")
    with pytest.raises(ReviewRequired):
        prepare(db, uuid4(), fresh=True, reason="test", apply=True)
    with pytest.raises(ValidationError):
        prepare(db, uid, fresh=True, reason=" ", apply=True)
    prepare(db, uid, fresh=True, reason="test", apply=True)
    assert access.active_owners(db) == 1 and not access.legacy_ids(db)
    assert not admin_dao.is_admin(db, uid)
    with pytest.raises(ReviewRequired):
        prepare(db, member(db), fresh=True, reason="test", apply=True)


def test_review_is_exact_and_repeatable(db):
    a, b, c = member(db, True), member(db, True), member(db)
    for kwargs in [{}, {"fresh": True}, {"moderators": [c]}, {"moderators": [b, c]}]:
        with pytest.raises(ReviewRequired):
            prepare(db, a, reason="test", apply=True, **kwargs)
    args = dict(moderators=[b], auditors=[b], reason="  ticket 42  ")
    prepare(db, a, **args)
    assert not access.assignments(db)
    assert access.lock_guard(db).bootstrap_request_id is None
    for _ in range(2):
        prepare(db, a, apply=True, **args)
    assert access.legacy_ids(db) == {a, b}
    assert access.roles_for(db, a) == {Role.OWNER}
    assert access.roles_for(db, b) == {Role.MODERATOR, Role.AUDITOR}
    assert access.lock_accounts(db, {b})[b].access_version == 2
    rid = access.lock_guard(db).bootstrap_request_id
    events = db.execute(sa.select(audit).where(audit.c.request_id == rid)).all()
    assert len(events) == 3
    assert all(
        e.reason == "ticket 42" and e.subject.startswith("operator:") for e in events
    )
    with pytest.raises(ReviewRequired):
        prepare(db, b, moderators=[a], reason="different plan", apply=True)
    admin_dao.set_admin(db, b, False)
    with pytest.raises(ReviewRequired):
        prepare(db, a, reason="drift", apply=True)


def test_suspended_legacy_grant_blocks_whole_plan(db):
    a, b = member(db, True), member(db, True)
    assert access.advance(db, b, 1, status="suspended") == 2
    for owner, other in [(a, b), (b, a)]:
        with pytest.raises(ReviewRequired):
            prepare(db, owner, moderators=[other], reason="test", apply=True)
    assert not access.assignments(db)


def test_audit_failure_rolls_back_bootstrap(db, monkeypatch):
    uid = member(db, True)

    def reject(db, request_id, target, role, reason):
        assert access.roles_for(db, target) == {Role.OWNER}
        db.execute(
            audit.insert().values(
                id=uuid4(),
                subject="test",
                event="role.grant.allowed",
                action="role.grant",
                outcome="allowed",
                request_id=request_id,
                target_id=target,
                affected_role=role.value,
            )
        )

    monkeypatch.setattr(admin_dao, "record_bootstrap", reject)
    with pytest.raises(sa.exc.IntegrityError), db.begin_nested():
        prepare(db, uid, reason="test", apply=True)
    assert not access.assignments(db)
    assert access.lock_guard(db).bootstrap_request_id is None
    assert access.lock_accounts(db, {uid})[uid].access_version == 1


def test_role_keys_and_access_versions(db):
    uid = member(db)
    access.grant(db, uid, Role.OWNER)
    for stmt in [
        roles.insert().values(account_id=uid, role="owner"),
        roles.insert().values(account_id=uid, role="root"),
        roles.insert().values(account_id=uuid4(), role="owner"),
        guard.insert().values(id=2),
        accounts.update().where(accounts.c.id == uid).values(status="other"),
        accounts.update().where(accounts.c.id == uid).values(access_version=0),
    ]:
        with pytest.raises(sa.exc.IntegrityError), db.begin_nested():
            db.execute(stmt)
    assert access.advance(db, uid, 1, status="suspended") == 2
    assert access.advance(db, uid, 1, status="active") is None
    assert access.active_owners(db) == 0
    access.revoke(db, uid, Role.OWNER)
    assert not access.roles_for(db, uid)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE admin_events SET reason=NULL WHERE false",
        "DELETE FROM admin_events WHERE false",
        "TRUNCATE admin_events",
    ],
)
def test_history_trigger(db, sql):
    with pytest.raises(sa.exc.ProgrammingError, match="append-only"), db.begin_nested():
        db.execute(sa.text(sql))
