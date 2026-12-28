import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app import main
from app.dependencies import auth

key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
client = TestClient(main.app)


def headers(sub, **changes):
    now = int(time.time())
    claims = dict(
        iss=auth.settings.issuer,
        azp=auth.settings.origin,
        sub=sub,
        iat=now,
        nbf=now,
        exp=now + 120,
        sid="sess_test",
        fva=[1, 1],
    )
    claims.update(changes)
    return {"Authorization": "Bearer " + jwt.encode(claims, key, algorithm="RS256")}


def staff(subject, grant, role="moderator"):
    """Test fixtures use the disposable DB owner. Never expose test grants to HTTP."""
    import os
    from uuid import uuid4

    from app.dao import access_dao, account_dao, admin_dao
    from app.db.database import Session
    from app.policies.admin import Role
    from app.services.role_bootstrap import prepare

    assert os.environ["TEST_DATABASE_URL"] == os.environ["DATABASE_URL"]
    with Session.begin() as db:
        access_dao.lock_guard(db)
        if not access_dao.active(db):
            owner = account_dao.provision(db, uuid4().hex)
            options = dict(reason="Test bootstrap", fresh=True, apply=True)
            prepare(db, owner.id, **options)
            prepare(db, owner.id, activate=True, **options)
        uid = account_dao.find_by_subject(db, subject).id
        row = access_dao.lock_accounts(db, {uid})[uid]
        selected = Role(role)
        if grant == (selected in access_dao.roles_for(db, uid)):
            return
        (access_dao.grant if grant else access_dao.revoke)(db, uid, selected)
        assert access_dao.advance(db, uid, row.access_version)
        admin_dao.record(db, subject, "fixture_role_change")
