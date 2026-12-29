import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
from threading import Barrier
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from PIL import Image

from app.core import limits
from app.dao import admin_dao, media_dao
from app.db.database import Session
from app.dependencies import pictures
from app.main import app
from app.models import accounts, audit, media_jobs
from app.storage.base import StorageError
from app.storage.local import LocalPictureStore
from app.workers.media_cleanup import run_one
from tests.api_helpers import client, headers, staff

PATH = "/v1/me/profile/picture"
PROFILE = "/v1/me/profile"


@pytest.fixture
def store(tmp_path):
    with Session() as db:
        assert not db.scalar(sa.select(sa.exists().select_from(media_jobs))), (
            "Use a dedicated clean test DB for worker tests"
        )
    local = LocalPictureStore(tmp_path / "private")
    app.dependency_overrides[pictures.store_factory] = lambda: lambda: local
    try:
        yield local
    finally:
        app.dependency_overrides.pop(pictures.store_factory)


def member():
    token = headers(uuid4().hex)
    uid = client.put("/v1/me", headers=token).json()["id"]
    assert (
        client.post(
            PROFILE,
            headers=token,
            json={"username": uuid4().hex[:15], "display_name": "Demo"},
        ).status_code
        == 201
    )
    return token, uid


def png(color="red"):
    data = BytesIO()
    Image.new("RGB", (800, 300), color).save(data, format="PNG")
    return ("picture.png", data.getvalue(), "image/png")


def upload(h, v=1, color="red"):
    return client.put(
        PATH, headers=h, files={"file": png(color)}, data={"version": str(v)}
    )


def delete(h, v):
    return client.delete(PATH, headers=h, params={"version": v})


def expire_jobs(uid):
    with Session.begin() as db:
        db.execute(
            media_jobs.update()
            .where(media_jobs.c.account_id == uid, media_jobs.c.state != "failed")
            .values(available_at=sa.func.clock_timestamp() - timedelta(seconds=1))
        )


def test_owner_lifecycle_and_replays(store, monkeypatch):
    # Six immediate mutations exercise replay semantics independent of throttling.
    monkeypatch.setitem(limits.RATES, "picture-write", 6)
    a, uid = member()
    b, _ = member()
    assert client.get(PATH).status_code == 401
    assert client.get(PATH, headers=a).json()["error"]["code"] == "PICTURE_NOT_FOUND"
    saved = upload(a)
    assert (
        saved.status_code == 200
        and saved.json()["version"] == 2
        and saved.json()["has_picture"]
    )
    assert "avatar_key" not in saved.json()
    r = client.get(PATH, headers=a)
    assert (
        r.headers["content-type"] == "image/webp"
        and "no-store" in r.headers["cache-control"]
    )
    assert Image.open(BytesIO(r.content)).size == (512, 512)
    assert client.get(PATH + "?account_id=" + uid, headers=b).status_code == 404
    assert delete(b, 1).status_code == 404
    assert upload(a, 1).status_code == 409
    assert upload(a, 2, "blue").json()["version"] == 3
    assert delete(a, 2).status_code == 409
    assert len(list(store.directory.iterdir())) == 2
    assert run_one(store) == "deleted"
    assert client.get(PATH, headers=a).content != r.content
    removed = delete(a, 3)
    assert not removed.json()["has_picture"] and removed.json()["version"] == 4
    assert delete(a, 3).status_code == 409
    assert client.get(PATH, headers=a).status_code == 404
    assert run_one(store) == "deleted"
    assert not list(store.directory.iterdir())


def test_validation_and_limits(store, monkeypatch):
    monkeypatch.setitem(limits.RATES, "picture-write", 9)
    h, _ = member()
    assert client.put(PATH, headers=h, json={}).status_code == 415
    assert (
        client.put(
            PATH, headers={**h, "Content-Type": "multipart/form-data"}, content=b"x"
        ).status_code
        == 400
    )
    for fields in [
        [("file", png())],
        [("file", png()), ("version", (None, "1")), ("file", png())],
        [("file", png()), ("version", (None, "1")), ("version", (None, "1"))],
        [("file", png()), ("version", (None, "-2"))],
    ]:
        assert client.put(PATH, headers=h, files=fields).status_code == 422
    assert client.delete(PATH + "?version=1&version=2", headers=h).status_code == 422
    assert (
        client.put(
            PATH,
            headers=h,
            files={"file": ("x", b"x" * (5 * 1024**2 + 1), "image/png")},
            data={"version": "1"},
        ).status_code
        == 413
    )
    assert (
        client.put(
            PATH,
            headers={**h, "Content-Type": "multipart/form-data; boundary=abc"},
            content=iter([b"x" * (6 * 1024**2)]),
        ).status_code
        == 413
    )
    res = delete(h, 1)
    assert res.status_code == 429 and int(res.headers["retry-after"]) > 0
    assert not list(store.directory.iterdir())


def test_delete_preflight():
    res = client.options(
        PATH,
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "DELETE",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert (
        res.status_code == 200
        and "DELETE" in res.headers["access-control-allow-methods"]
    )


def test_concurrent_replacement(store, monkeypatch):
    h, _ = member()
    barrier = Barrier(2)
    original = store.put

    def put(key, data):
        original(key, data)
        barrier.wait(timeout=10)

    monkeypatch.setattr(store, "put", put)
    with ThreadPoolExecutor(2) as pool:
        result = list(pool.map(lambda c: upload(h, 1, c), ["red", "blue"]))
    assert sorted(r.status_code for r in result) == [200, 409]
    assert run_one(store) == "deleted"
    assert client.get(PATH, headers=h).status_code == 200
    assert delete(h, 2).status_code == 200
    assert run_one(store) == "deleted"


def test_store_timeout_keeps_original_and_expires_unused_key(store, monkeypatch):
    h, uid = member()
    assert upload(h).status_code == 200
    before = client.get(PATH, headers=h).content
    original = store.put

    def timeout(key, data):
        original(key, data)
        raise StorageError("private provider details")

    monkeypatch.setattr(store, "put", timeout)
    res = upload(h, 2, "blue")
    assert res.status_code == 503 and "private provider" not in res.text
    assert run_one(store) == "idle"
    expire_jobs(uid)
    assert run_one(store) == "deleted"
    assert client.get(PATH, headers=h).content == before
    delete(h, 2)
    assert run_one(store) == "deleted"


def test_suspended_while_uploading(store, monkeypatch):
    h, uid = member()
    original = store.put

    def suspend(key, data):
        original(key, data)
        with Session.begin() as db:
            db.execute(
                accounts.update().where(accounts.c.id == uid).values(status="suspended")
            )

    monkeypatch.setattr(store, "put", suspend)
    assert upload(h).status_code == 403
    assert client.get(PATH, headers=h).status_code == 403
    assert run_one(store) == "deleted"
    assert not list(store.directory.iterdir())


def test_worker_retries_safely_after_crash(store, monkeypatch):
    h, uid = member()
    upload(h)
    delete(h, 2)
    with Session.begin() as db:
        job = media_dao.claim_due(db)
    store.delete(job.object_key)
    # Simulate exit without acknowledgement.
    assert run_one(store) == "idle"
    expire_jobs(uid)
    assert run_one(store) == "deleted"
    assert run_one(store) == "idle"


def test_permanent_storage_failure_is_parked(store, monkeypatch):
    h, uid = member()
    upload(h)
    delete(h, 2)

    def fail(key):
        raise StorageError()

    with monkeypatch.context() as patch:
        patch.setattr(store, "delete", fail)
        for _ in range(4):
            assert run_one(store) == "retry"
            assert run_one(store) == "idle"
            expire_jobs(uid)
        assert run_one(store) == "failed"
        assert run_one(store) == "idle"
    with Session.begin() as db:
        key = db.scalar(
            sa.select(media_jobs.c.object_key).where(
                media_jobs.c.account_id == uid, media_jobs.c.state == "failed"
            )
        )
        assert media_dao.requeue_failed(db, key)
    assert run_one(store) == "deleted"


def test_late_put_after_reservation_reclaimed(store, monkeypatch):
    h, uid = member()
    original = store.put

    def late_put(key, data):
        expire_jobs(uid)
        assert run_one(store) == "deleted"
        original(key, data)

    monkeypatch.setattr(store, "put", late_put)
    assert upload(h).status_code == 503
    assert client.get(PROFILE, headers=h).json()["has_picture"] is False
    assert run_one(store) == "deleted"
    assert not list(store.directory.iterdir())


@pytest.fixture
def moderator():
    subject = uuid4().hex
    client.put("/v1/me", headers=headers(subject)).raise_for_status()
    staff(subject, True)
    yield subject
    staff(subject, False)


def moderation_events(uid):
    with Session() as db:
        return db.execute(
            sa.select(audit.c.event, audit.c.subject, audit.c.reason).where(
                audit.c.target_id == uid
            )
        ).all()


def test_moderation_lifecycle(store, moderator, caplog):
    caplog.set_level("INFO", logger="uvicorn.error.requests")
    member_token, uid = member()
    token = headers(moderator, fva=[4, 15])
    url = f"/v1/admin/users/{uid}/picture/"
    status = url + "status"
    remove = url + "removal"
    assert client.get(status, headers=token).json() == {
        "has_picture": False,
        "version": 1,
    }
    assert upload(member_token).status_code == 200
    assert client.get(status, headers=token).json() == {
        "has_picture": True,
        "version": 2,
    }
    payload = {"version": 2, "reason": "  Member request #23  "}
    assert upload(member_token, 2, "blue").status_code == 200
    assert client.post(remove, headers=token, json=payload).status_code == 409
    assert client.get(PATH, headers=member_token).status_code == 200
    payload["version"] = 3

    def post():
        return client.post(remove, headers=token, json=payload)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: post(), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert len({r.headers["X-Request-ID"] for r in responses}) == 2
    with Session() as db:
        for r in responses:
            key = r.headers["X-Request-ID"]
            row = db.execute(
                sa.select(audit).where(audit.c.request_id == UUID(key))
            ).one()
            assert row.action == "picture.remove"
            assert row.outcome == ("allowed" if r.status_code == 200 else "conflict")
            assert row.reason == (
                "Member request #23" if r.status_code == 200 else None
            )
            assert row.target_id == UUID(str(uid))
            assert key in caplog.text
    assert "Member request #23" not in caplog.text
    assert next(r for r in responses if r.status_code == 200).json() == {
        "version": 4,
        "has_picture": False,
    }
    assert client.get(PATH, headers=member_token).status_code == 404
    payload["version"] = 4
    assert post().status_code == 404
    events = moderation_events(uid)
    assert (
        events.count(("picture.remove.allowed", moderator, "Member request #23")) == 1
    )
    assert events.count(("picture.status.allowed", moderator, None)) == 2
    assert events.count(("picture.remove.conflict", moderator, None)) == 2
    assert ("picture.remove.missing", moderator, None) in events
    assert run_one(store) == "deleted"
    assert run_one(store) == "deleted"


def test_failed_moderation_audit_restores_picture(store, moderator, monkeypatch):
    h, uid = member()
    assert upload(h).status_code == 200
    before = client.get(PATH, headers=h).content

    def fail(db, subject, event, target, **kwargs):
        assert event == "picture.remove.allowed"
        assert (
            db.scalar(
                sa.select(media_jobs.c.state).where(media_jobs.c.account_id == target)
            )
            == "queued"
        )
        # Force the real PostgreSQL audit constraint to reject this insert.
        db.execute(
            audit.insert().values(
                id=uuid4(), subject=subject, target_id=target, event=event, reason=None
            )
        )

    with monkeypatch.context() as patch:
        patch.setattr(admin_dao, "record", fail)
        r = client.post(
            f"/v1/admin/users/{uid}/picture/removal",
            headers=headers(moderator),
            json={"version": 2, "reason": "Report #65"},
        )
        assert r.status_code == 503
    assert client.get(PATH, headers=h).content == before
    assert client.get(PROFILE, headers=h).json()["version"] == 2
    assert not moderation_events(uid)
    with Session() as db:
        assert not db.scalar(
            sa.select(sa.exists().where(media_jobs.c.account_id == uid))
        )
    assert delete(h, 2).status_code == 200
    assert run_one(store) == "deleted"


def test_moderation_checks_access_on_every_request(moderator):
    h, uid = member()
    url = f"/v1/admin/users/{uid}/picture/"

    def check(token, code):
        assert client.get(url + "status", headers=token).status_code == code
        assert (
            client.post(
                url + "removal", headers=token, json={"version": 1, "reason": "Report"}
            ).status_code
            == code
        )

    check({}, 401)
    check(h, 403)
    for age in [None, [0, 16], [0, -1], [0, True], [0, "1"], [1]]:
        check(headers(moderator, fva=age), 403)
    check(headers(moderator, fva=[0, 15], iat=int(time.time()) - 65), 403)
    token = headers(moderator)
    assert client.get(url + "status", headers=token).status_code == 200
    staff(moderator, False)
    check(token, 403)
    events = moderation_events(uid)
    assert events.count(("picture.remove.denied", moderator, None)) == 8
    assert events.count(("picture.status.denied", moderator, None)) == 8


def test_moderation_request_validation(moderator):
    token = headers(moderator)
    url = f"/v1/admin/users/{uuid4()}/picture/"
    assert client.get(url + "status", headers=token).status_code == 404
    path = url + "removal"
    for body in [
        {"version": 1, "reason": "  "},
        {"version": True, "reason": "bad"},
        {"version": 2, "reason": "x" * 501},
        {"version": 1, "reason": "ok", "actor": "spoof"},
        {"version": 1},
        {"version": 1, "reason": "x\x00"},
    ]:
        response = client.post(path, headers=token, json=body)
        assert (
            response.status_code == 422
            and response.json()["error"]["code"] == "INVALID_PICTURE_REQUEST"
        )
    assert client.post(path, headers=token, content="text").status_code == 415
    assert (
        client.post(
            path,
            headers={**token, "Content-Type": "application/json"},
            content='{"reason":"x","reason":"y","version":1}',
        ).status_code
        == 422
    )
