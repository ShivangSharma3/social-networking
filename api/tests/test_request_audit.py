"""Trace one signed request through HTTP, safe logs and the committed database row."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from app.core.exceptions import AccessDenied
from app.core.request_context import REQUEST_HEADER, log, request_id
from app.dao import admin_dao, directory_dao
from app.db.database import Session
from app.dependencies.auth import settings
from app.models import accounts, audit
from tests.api_helpers import client, headers, staff

USERS = "/v1/admin/users"


def event_for(response):
    key = UUID(response.headers[REQUEST_HEADER])
    assert key.version == 4
    with Session() as db:
        return db.execute(
            sa.select(audit).where(audit.c.request_id == key)
        ).one_or_none()


@pytest.fixture
def moderator():
    sub = uuid4().hex
    key = UUID(
        client.put("/v1/me", headers=headers(sub)).raise_for_status().json()["id"]
    )
    staff(sub, True)
    yield key, headers(sub)
    staff(sub, False)


def test_server_owns_id_and_cors_exposes_it(moderator, caplog):
    actor, token = moderator
    supplied = str(uuid4())
    term = "SensitiveSearch"
    with caplog.at_level(logging.INFO, logger=log.name):
        response = client.get(
            USERS,
            params={"q": term},
            headers={
                **token,
                REQUEST_HEADER: supplied,
                "Origin": settings.admin_origin,
            },
        )
    response.raise_for_status()
    key = response.headers[REQUEST_HEADER]
    assert key != supplied
    assert REQUEST_HEADER in response.headers["access-control-expose-headers"]
    event = event_for(response)
    assert (event.actor_account_id, event.action, event.outcome) == (
        actor,
        "directory.search",
        "allowed",
    )
    messages = [r.getMessage() for r in caplog.records if r.name == log.name]
    (message,) = messages
    data = json.loads(message)
    assert (data["request_id"], data["route"], data["status"]) == (
        key,
        "/admin/users",
        200,
    )
    assert data["latency_ms"] >= 0 and not data["denied"]
    assert term not in message and token["Authorization"] not in message
    assert term not in str(event) and token["Authorization"] not in str(event)
    assert request_id.get(None) is None


def test_early_rejections_have_ids_without_claiming_an_actor(moderator):
    _, token = moderator
    responses = [
        client.options(
            USERS,
            headers={
                "Origin": settings.admin_origin,
                "Access-Control-Request-Method": "GET",
            },
        ),
        client.get("/healthz"),
        client.get(USERS),
        client.get(USERS + "?limit=0", headers=token),
        client.get("/missing"),
    ]
    assert [r.status_code for r in responses] == [200, 200, 401, 422, 404]
    assert len({r.headers[REQUEST_HEADER] for r in responses}) == len(responses)
    assert all(event_for(r) is None for r in responses)


def test_decision_matrix(moderator):
    actor, token = moderator
    missing = uuid4()
    for route, status, action, outcome, target in (
        ("/v1/admin/me", 200, "admin.me", "allowed", None),
        (USERS, 200, "directory.list", "allowed", None),
        (USERS + "/stats", 200, "directory.stats", "allowed", None),
        (USERS + "?cursor=bad!", 422, "directory.list", "invalid", None),
        (f"{USERS}/{missing}", 404, "directory.detail", "missing", missing),
        (f"{USERS}/{actor}/picture/status", 403, "picture.status", "denied", actor),
    ):
        response = client.get(route, headers=token)
        assert response.status_code == status
        row = event_for(response)
        assert (row.actor_account_id, row.action, row.outcome, row.target_id) == (
            actor,
            action,
            outcome,
            target,
        )
        assert row.reason is None
    unknown = client.get("/v1/admin/me", headers=headers(uuid4().hex))
    assert unknown.status_code == 403
    assert event_for(unknown).actor_account_id is None


def test_denial_after_write_commits_only_the_refusal(moderator, monkeypatch):
    actor, token = moderator
    marker = uuid4()

    def partial(db):
        db.execute(accounts.insert().values(id=marker, subject=marker.hex))
        raise AccessDenied()

    monkeypatch.setattr(directory_dao, "stats", partial)
    response = client.get(USERS + "/stats", headers=token)
    assert response.status_code == 403
    assert event_for(response).outcome == "denied"
    with Session() as db:
        assert (
            db.scalar(sa.select(accounts.c.id).where(accounts.c.id == marker)) is None
        )


def test_audit_database_error_does_not_disclose_results(moderator, monkeypatch, caplog):
    _, token = moderator

    def fail(*args, **kwargs):
        raise sa.exc.SQLAlchemyError("sensitive database message")

    with monkeypatch.context() as patch:
        patch.setattr(admin_dao, "record", fail)
        response = client.get(USERS, headers={**token, "Origin": settings.admin_origin})
    assert response.status_code == 503
    assert response.headers["access-control-allow-origin"] == settings.admin_origin
    assert REQUEST_HEADER in response.headers["access-control-expose-headers"]
    assert response.json() == {"detail": "Service temporarily unavailable"}
    assert event_for(response) is None
    assert response.headers[REQUEST_HEADER] in caplog.text
    assert "sensitive database message" not in caplog.text


def test_concurrent_ids_are_bound_to_the_correct_target(moderator):
    _, token = moderator
    targets = [uuid4() for _ in range(10)]

    def load(target):
        return client.get(f"{USERS}/{target}", headers=token)

    with ThreadPoolExecutor(5) as pool:
        responses = list(pool.map(load, targets))
    assert len({r.headers[REQUEST_HEADER] for r in responses}) == len(targets)
    assert [event_for(r).target_id for r in responses] == targets
