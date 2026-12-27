from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
from threading import Barrier
from uuid import uuid4

import pytest
import sqlalchemy as sa
from PIL import Image

from app.dao import media_dao
from app.db.database import Session
from app.dependencies import pictures
from app.main import app
from app.models import accounts, media_jobs
from app.storage.base import StorageError
from app.storage.local import LocalPictureStore
from app.workers.media_cleanup import run_one
from tests.api_helpers import client, headers

PATH = "/v1/me/profile/picture"
PROFILE = "/v1/me/profile"


@pytest.fixture
def store(tmp_path):
    with Session() as db:
        assert not db.scalar(sa.select(sa.exists().select_from(media_jobs))), (
            "Use a dedicated clean test DB for worker tests"
        )
    local = LocalPictureStore(tmp_path / "private")
    app.dependency_overrides[pictures.picture_store] = lambda: local
    try:
        yield local
    finally:
        app.dependency_overrides.pop(pictures.picture_store)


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


def test_owner_lifecycle_and_replays(store):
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
    monkeypatch.setattr(pictures, "MAX_WRITES", 1)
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
