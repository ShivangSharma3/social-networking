from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet, InvalidToken

from app.recovery import archive, postgres
from app.storage.base import PictureMissing

NOW = datetime(2026, 10, 24, tzinfo=UTC)
KEY = "avatars/" + "b" * 32 + ".webp"


def test_key_safety(tmp_path):
    key = tmp_path / "secret" / "backup.key"
    archive.keyring(key, init=True)
    assert key.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        archive.keyring(key, init=True)
    key.chmod(0o644)
    with pytest.raises(ValueError):
        archive.keyring(key)


@pytest.fixture
def copies(tmp_path, monkeypatch):
    cipher = Fernet(Fernet.generate_key())
    folder = tmp_path / "archives"

    def create(age, source="example", store=None):
        state = {"pictures": [] if store is None else [KEY]}
        when = (NOW - timedelta(days=age)).isoformat()
        monkeypatch.setattr(
            postgres, "snapshot", lambda db: (state, when, b"PGDMP-fixture")
        )
        return archive.capture({"dbname": source}, store, folder, cipher)[0]

    return cipher, folder, create


def test_failed_picture_read_does_not_publish(copies):
    _, folder, create = copies
    store = Mock()
    store.get.side_effect = PictureMissing()
    with pytest.raises(PictureMissing):
        create(0, store=store)
    assert not list(folder.iterdir())


def test_encryption_and_corruption(copies):
    cipher, folder, create = copies
    path = create(0)
    assert b"PGDMP-fixture" not in path.read_bytes()
    with pytest.raises(InvalidToken):
        archive.unpack(path, Fernet(Fernet.generate_key()))
    path.write_bytes(path.read_bytes()[:-20])
    with pytest.raises(InvalidToken):
        archive.expired(folder, cipher, "example", 7, NOW)


def test_retention_protects_latest_and_other_databases(copies):
    cipher, folder, create = copies
    first = create(20)
    create(30, "other")
    assert not archive.expired(folder, cipher, "example", 7, NOW)
    second = create(12)
    assert archive.expired(folder, cipher, "example", 7, NOW) == [first]
    boundary = create(7)
    create(1)
    assert archive.expired(folder, cipher, "example", 7, NOW) == [first, second]
    assert first.exists() and boundary.exists()
    with pytest.raises(ValueError):
        archive.expired(folder, cipher, "example", 0, NOW)


def test_non_recovery_target_and_hosted_connection_rejected(monkeypatch):
    with pytest.raises(ValueError):
        postgres.import_dump({"dbname": "live"}, b"")
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ValueError):
        postgres.connection()


def test_size_limit(copies, monkeypatch):
    _, folder, create = copies
    monkeypatch.setattr(postgres, "MAX_SIZE", 10)
    with pytest.raises(ValueError):
        create(0)
    assert not list(folder.iterdir())
