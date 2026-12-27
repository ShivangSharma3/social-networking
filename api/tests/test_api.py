import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import jwt
import pytest

from app.dependencies import auth
from app.services import admin_service
from tests.api_helpers import client, headers


def test_isolation():
    a, b = [headers(uuid.uuid4().hex) for _ in range(2)]
    with ThreadPoolExecutor(4) as pool:
        ids = list(
            pool.map(
                lambda h: client.put("/v1/me", headers=h).json()["id"], [a, b, a, b]
            )
        )
    assert ids[0] == ids[2] != ids[1] == ids[3]
    for h, uid in zip([a, b], ids[:2], strict=True):
        res = client.get("/v1/me?user_id=" + ids[1], headers=h)
        assert res.json()["id"] == uid and "no-store" in res.headers["cache-control"]


def test_permissions():
    sub = uuid.uuid4().hex
    h = headers(sub)
    assert client.put("/v1/me", headers=h).status_code == 200

    def admin(auth):
        return client.get("/v1/admin/me", headers=auth).status_code

    assert admin(h) == 403
    admin_service.change_admin(sub, True)
    try:
        assert admin(h) == 200
        assert admin(headers(sub, fva=[1, -1])) == 403
        assert admin(headers(sub, fva=[1, 16])) == 403
    finally:
        admin_service.change_admin(sub, False)
    assert admin(h) == 403


@pytest.mark.parametrize(
    "changes",
    [
        {"exp": 1},
        {"iss": "https://other.invalid"},
        {"azp": "https://other.invalid"},
        {"sts": "pending"},
        {"nbf": int(time.time()) + 500},
    ],
)
def test_invalid(changes):
    assert client.get("/v1/me", headers=headers("test", **changes)).status_code == 401


def test_missing_and_tampered():
    assert client.get("/v1/me").status_code == 401
    h = headers("test")
    h["Authorization"] += "abc"
    assert client.get("/v1/me", headers=h).status_code == 401


def test_account_contract():
    h = headers(uuid.uuid4().hex)
    missing = client.get("/v1/me", headers=h)
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Access denied"}
    created = client.put("/v1/me", headers=h).json()
    assert set(created) == {"id", "status"}
    assert created["status"] == "active"
    assert client.get("/v1/me", headers=h).json() == created


def test_audit_survives_denial():
    import sqlalchemy as sa

    from app.db.database import Session
    from app.models import audit

    sub = uuid.uuid4().hex
    denied = client.get("/v1/admin/me", headers=headers(sub))
    assert denied.status_code == 403
    with Session.begin() as db:
        assert db.scalars(
            sa.select(audit.c.event).where(audit.c.subject == sub)
        ).all() == ["denied"]


def test_grant_rolls_back_on_audit_failure(monkeypatch):
    from app.dao import admin_dao

    sub = uuid.uuid4().hex
    h = headers(sub)
    assert client.put("/v1/me", headers=h).status_code == 200

    def fail(*args):
        raise RuntimeError("audit unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(admin_dao, "record", fail)
        with pytest.raises(RuntimeError, match="audit unavailable"):
            admin_service.change_admin(sub, True)
    assert client.get("/v1/admin/me", headers=h).status_code == 403


def test_key_service_unavailable(monkeypatch):
    def offline(token):
        raise jwt.PyJWKClientConnectionError("private diagnostics")

    monkeypatch.setattr(auth.verifier.keys, "get_signing_key_from_jwt", offline)
    response = client.get("/v1/me", headers=headers("test"))
    assert response.status_code == 503
    assert response.json() == {"detail": "Identity service unavailable"}
    assert "no-store" in response.headers["cache-control"]


def test_separate_staff_origin(monkeypatch):
    from dataclasses import replace

    origin = "http://localhost:3001"
    monkeypatch.setattr(
        auth.verifier, "settings", replace(auth.settings, admin_origin=origin)
    )
    sub = uuid.uuid4().hex
    member, portal = headers(sub), headers(sub, azp=origin)
    uid = client.put("/v1/me", headers=member).json()["id"]
    assert client.get("/v1/me", headers=portal).status_code == 401
    assert client.get("/v1/admin/users", headers=portal).status_code == 403
    admin_service.change_admin(sub, True)
    try:
        for route in (
            "me",
            "users",
            "users/stats",
            f"users/{uid}",
            f"users/{uid}/picture/status",
        ):
            assert client.get("/v1/admin/" + route, headers=member).status_code == 401
        assert (
            client.post(
                f"/v1/admin/users/{uid}/picture/removal", headers=member, json={}
            ).status_code
            == 401
        )
        assert client.get("/v1/admin/users", headers=portal).status_code == 200
        assert (
            client.get(
                "/v1/admin/users", headers=headers(sub, azp=origin, fva=[1, 16])
            ).status_code
            == 403
        )
        monkeypatch.setattr(
            auth.verifier, "settings", replace(auth.settings, admin_origin=None)
        )
        assert client.get("/v1/admin/users", headers=portal).status_code == 401
    finally:
        admin_service.change_admin(sub, False)
