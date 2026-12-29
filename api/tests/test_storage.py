from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from botocore.stub import Stubber

from app.dao import account_dao, media_dao, profile_dao
from app.db.database import Session
from app.storage import build_store
from app.storage.base import MAX_BYTES, PictureExists, PictureMissing, StorageError
from app.storage.local import LocalPictureStore
from checks.storage import processed_sample


@pytest.fixture(scope="module")
def sample():
    return processed_sample()


KEY = "avatars/" + "a" * 32 + ".webp"


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.setenv("PICTURE_STORAGE", "local")
    monkeypatch.setenv("PICTURE_ROOT", str(tmp_path / "private"))
    return build_store()


def test_reserved_key_round_trip_and_cleanup(sample, local):
    with Session() as db:
        uid = account_dao.provision(db, uuid4().hex).id
        profile_dao.insert_profile(
            db, uid, {"username": uid.hex[:20], "display_name": "Demo"}
        )
        key = media_dao.reserve(db, uid)
        local.put(key, sample)
        row = profile_dao.change_picture(db, uid, 1, key)
        assert build_store().get(row.avatar_key) == sample
        profile_dao.change_picture(db, uid, 2, None)
        job = media_dao.claim_due(db)
        assert job.object_key == key
        local.delete(key)
        local.delete(key)
        assert media_dao.complete(db, key, job.lease_id)
        with pytest.raises(PictureMissing):
            local.get(key)


@pytest.mark.parametrize(
    "bad", ["../other", "avatars/../secret", "/tmp/file", "avatars/x.webp", KEY + "\n"]
)
def test_invalid_keys_never_reach_storage(sample, local, bad):
    with pytest.raises(ValueError):
        local.put(bad, sample)
    with pytest.raises(ValueError):
        local.get(bad)
    with pytest.raises(ValueError):
        local.delete(bad)


def test_bounded_webp(sample, local):
    for data in (b"", b"unprocessed file", sample + bytes(MAX_BYTES)):
        with pytest.raises(ValueError):
            local.put(KEY, data)
    local.put(KEY, sample)
    (local.directory / KEY.split("/")[1]).write_bytes(b"truncated")
    with pytest.raises(StorageError):
        local.get(KEY)


def test_local_private_directory_and_links(sample, tmp_path, local):
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        LocalPictureStore(tmp_path)
    outside = tmp_path / "other"
    outside.write_bytes(sample)
    (local.directory.parent / KEY).symlink_to(outside)
    with pytest.raises(StorageError):
        local.get(KEY)
    local.delete(KEY)
    assert outside.exists()


def test_local_atomic_create(sample, local):
    def put(_):
        try:
            local.put(KEY, sample)
            return True
        except PictureExists:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(put, range(2))) == 1
    assert local.get(KEY) == sample


def test_configuration_fails_closed(local, monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(ValueError):
        build_store()
    monkeypatch.setenv("PICTURE_STORAGE", "r2")
    monkeypatch.setenv("PICTURE_REGION", "auto")
    monkeypatch.setenv("PICTURE_ENDPOINT", "http://not-a-provider.invalid")
    with pytest.raises(ValueError):
        build_store()
    monkeypatch.setenv("PICTURE_STORAGE", "unknown")
    with pytest.raises(ValueError):
        build_store()


@pytest.mark.parametrize("provider", ["s3", "r2"])
def test_remote_error_mapping(monkeypatch, provider):
    endpoint = (
        "https://" + "a" * 32 + ".r2.cloudflarestorage.com" if provider == "r2" else ""
    )
    for k, v in dict(
        STORAGE=provider,
        ENDPOINT=endpoint,
        REGION="auto" if provider == "r2" else "us-east-1",
        BUCKET="test-bucket",
        ACCESS_KEY_ID="test",
        SECRET_ACCESS_KEY="test",
    ).items():
        monkeypatch.setenv("PICTURE_" + k, v)
    from app.core.config import TARGETS

    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.delenv("PICTURE_ROOT", raising=False)
    monkeypatch.setitem(
        TARGETS,
        "staging",
        {
            "bucket": "test-bucket",
            "storage": f"{provider}:{endpoint or 'us-east-1'}/test-bucket",
        },
    )
    store = build_store()
    assert store.client.meta.endpoint_url == (endpoint or "https://s3.amazonaws.com")
    with Stubber(store.client) as stub:
        stub.add_client_error("get_object", "NoSuchKey", http_status_code=404)
        stub.add_client_error("get_object", "AccessDenied", http_status_code=403)
        stub.add_client_error("delete_object", "NoSuchBucket", http_status_code=404)
        with pytest.raises(PictureMissing):
            store.get(KEY)
        with pytest.raises(StorageError) as failure:
            store.get(KEY)
        assert type(failure.value) is StorageError
        with pytest.raises(StorageError):
            store.delete(KEY)
        stub.assert_no_pending_responses()
