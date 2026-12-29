import os
from types import SimpleNamespace

import pytest

assert os.environ.get("TEST_DATABASE_URL"), "Use a dedicated migrated test database"
os.environ.update(
    DATABASE_URL=os.environ["TEST_DATABASE_URL"],
    CLERK_ISSUER="https://test.invalid",
    APP_ENV="test",
    ADMIN_ORIGIN="http://localhost:3000",
    WEB_ORIGIN="http://localhost:3000",
    CLERK_AUDIENCE="",
)
from app.dependencies import auth  # noqa: E402
from tests.api_helpers import key  # noqa: E402


@pytest.fixture(autouse=True)
def signer(monkeypatch):
    from uuid import uuid4

    from app.core import limits

    monkeypatch.setattr(limits, "namespace", "network:limits:test:" + uuid4().hex)
    monkeypatch.setattr(
        auth.verifier.keys,
        "get_signing_key_from_jwt",
        lambda token: SimpleNamespace(key=key.public_key()),
    )
