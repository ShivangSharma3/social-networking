import pytest
from sqlalchemy import text

from app.db.database import engine
from app.release_schema import release
from tests.api_helpers import client


def test_readiness(monkeypatch):
    from app import main

    assert client.get("/readyz").json()["ready"]
    monkeypatch.setattr(main, "expected_revision", "pending")
    assert client.get("/readyz").status_code == 503
    assert client.get("/healthz").status_code == 200


def test_concurrent_migration_refused():
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(550019,1)"))
        with pytest.raises(RuntimeError, match="migration lock"):
            release(engine)
