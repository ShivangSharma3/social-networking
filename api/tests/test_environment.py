"""Synthetic targets only. No hosted connection or production credentials."""

import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.main import app
from app.storage import storage_settings

DB = "postgresql+psycopg://app:fixture@db.example.org/stage?sslmode=verify-full"
STAGE = {
    "database": "db.example.org:5432/stage",
    "CLERK_ISSUER": "https://stage.clerk.accounts.dev",
    "WEB_ORIGIN": "https://member.stage.example.org",
    "ADMIN_ORIGIN": "https://staff.stage.example.org",
    "bucket": "stage-pictures",
    "storage": "s3:us-east-1/stage-pictures",
}


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setitem(config.TARGETS, "staging", STAGE.copy())
    monkeypatch.setitem(config.TARGETS, "production", {})
    for key, value in {
        "APP_ENV": "staging",
        "RENDER": "true",
        "DATABASE_URL": DB,
        "AUDIT_CURSOR_KEY": "a" * 32,
        "PICTURE_STORAGE": "s3",
        "PICTURE_REGION": "us-east-1",
        "PICTURE_BUCKET": STAGE["bucket"],
        "PICTURE_ACCESS_KEY_ID": "example",
        "PICTURE_SECRET_ACCESS_KEY": "fixture",
        "PICTURE_ENDPOINT": "",
        "PICTURE_ROOT": "",
        **{k: v for k, v in STAGE.items() if k.isupper()},
    }.items():
        monkeypatch.setenv(key, value)


def test_matching_targets_and_least_privilege(hosted, monkeypatch):
    assert config.AuthSettings.from_env().admin_origin == STAGE["ADMIN_ORIGIN"]
    for key in ("CLERK_ISSUER", "ADMIN_ORIGIN", "AUDIT_CURSOR_KEY"):
        monkeypatch.delenv(key)
    assert storage_settings()[0] == STAGE["bucket"]
    monkeypatch.delenv("PICTURE_SECRET_ACCESS_KEY")
    assert config.database_url() == DB


@pytest.mark.parametrize(
    "key,value,check",
    [
        ("APP_ENV", "test", config.environment),
        ("APP_ENV", "prod", config.environment),
        ("APP_ENV", "production", config.database_url),
        ("DATABASE_URL", DB.replace("/stage", "/production"), config.database_url),
        ("DATABASE_URL", DB.replace("verify-full", "disable"), config.database_url),
        ("DATABASE_URL", DB + "&host=other", config.database_url),
        ("DATABASE_URL", "malformed-fixture", config.database_url),
        ("ADMIN_ORIGIN", "", config.AuthSettings.from_env),
        ("ADMIN_ORIGIN", STAGE["WEB_ORIGIN"], config.AuthSettings.from_env),
        ("WEB_ORIGIN", "https://*.example.org", config.AuthSettings.from_env),
        ("WEB_ORIGIN", STAGE["WEB_ORIGIN"] + "/page", config.AuthSettings.from_env),
        ("WEB_ORIGIN", "http://localhost:3000", config.AuthSettings.from_env),
        (
            "CLERK_ISSUER",
            "https://auth.production.example.org",
            config.AuthSettings.from_env,
        ),
        ("AUDIT_CURSOR_KEY", "short", config.AuthSettings.from_env),
        ("PICTURE_STORAGE", "local", storage_settings),
        ("PICTURE_BUCKET", "production", storage_settings),
        ("PICTURE_REGION", "us-west-1", storage_settings),
        ("PICTURE_SECRET_ACCESS_KEY", "", storage_settings),
    ],
)
def test_reject_unsafe_settings(hosted, monkeypatch, key, value, check):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError) as exc:
        check()
    assert "fixture" not in str(exc.value)


def test_shared_destinations_rejected(hosted, monkeypatch):
    monkeypatch.setitem(config.TARGETS, "production", STAGE.copy())
    for check in (config.AuthSettings.from_env, config.database_url, storage_settings):
        with pytest.raises(ValueError):
            check()


def test_development_cannot_use_remote_data(hosted, monkeypatch):
    monkeypatch.delenv("RENDER")
    monkeypatch.delenv("APP_ENV")
    for check in (config.AuthSettings.from_env, config.database_url, storage_settings):
        with pytest.raises(ValueError):
            check()


def test_production_distinct_issuer(hosted, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setitem(config.TARGETS, "staging", {})
    monkeypatch.setitem(config.TARGETS, "production", STAGE.copy())
    with pytest.raises(ValueError):
        config.AuthSettings.from_env()
    issuer = "https://auth.example.org"
    monkeypatch.setenv("CLERK_ISSUER", issuer)
    monkeypatch.setitem(config.TARGETS["production"], "CLERK_ISSUER", issuer)
    assert config.AuthSettings.from_env().issuer == issuer


def test_untrusted_browser_origin_and_anonymous_staff():
    client = TestClient(app)
    response = client.options(
        "/v1/admin/me",
        headers={
            "Origin": "https://unapproved.example.org",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers
    assert client.get("/v1/admin/me").status_code == 401


def test_local_cannot_reuse_staging_identity(hosted, monkeypatch):
    monkeypatch.delenv("RENDER")
    monkeypatch.delenv("APP_ENV")
    with pytest.raises(ValueError):
        config.origin("CLERK_ISSUER")


def test_r2_target_binding(hosted, monkeypatch):
    endpoint = "https://" + "a" * 32 + ".r2.cloudflarestorage.com"
    monkeypatch.setenv("PICTURE_ENDPOINT", endpoint)
    monkeypatch.setenv("PICTURE_STORAGE", "r2")
    monkeypatch.setenv("PICTURE_REGION", "auto")
    with pytest.raises(ValueError):
        storage_settings()
    monkeypatch.setitem(
        config.TARGETS["staging"], "storage", f"r2:{endpoint}/stage-pictures"
    )
    assert storage_settings() == ("stage-pictures", endpoint, "auto")


def test_independent_cleanup_credentials(hosted, monkeypatch):
    with pytest.raises(ValueError):
        storage_settings(cleanup=True)
    monkeypatch.setenv("PICTURE_CLEANUP_ACCESS_KEY_ID", "worker-id")
    monkeypatch.setenv("PICTURE_CLEANUP_SECRET_ACCESS_KEY", "fixture")
    for cleanup in (False, True):
        with pytest.raises(ValueError):
            storage_settings(cleanup=cleanup)
    monkeypatch.delenv("PICTURE_ACCESS_KEY_ID")
    monkeypatch.delenv("PICTURE_SECRET_ACCESS_KEY")
    with pytest.raises(ValueError):
        storage_settings()
    assert storage_settings(cleanup=True)[0] == STAGE["bucket"]
    monkeypatch.delenv("PICTURE_CLEANUP_SECRET_ACCESS_KEY")
    with pytest.raises(ValueError):
        storage_settings(cleanup=True)


def test_emulator_only_in_disposable_tests(hosted, monkeypatch):
    monkeypatch.setenv("PICTURE_STORAGE", "emulator")
    monkeypatch.setenv("PICTURE_ENDPOINT", "http://127.0.0.1:5010")
    with pytest.raises(ValueError):
        storage_settings()
    monkeypatch.delenv("RENDER")
    monkeypatch.setenv("APP_ENV", "development")
    with pytest.raises(ValueError):
        storage_settings()
    monkeypatch.setenv("APP_ENV", "test")
    assert storage_settings()[0] == "private-picture-test"
    monkeypatch.setenv("PICTURE_ENDPOINT", "https://remote.example.org")
    with pytest.raises(ValueError):
        storage_settings()


def test_r2_rejects_manual_region_and_invalid_bucket(hosted, monkeypatch):
    endpoint = "https://" + "f" * 32 + ".r2.cloudflarestorage.com"
    monkeypatch.setenv("PICTURE_ENDPOINT", endpoint)
    monkeypatch.setenv("PICTURE_STORAGE", "r2")
    monkeypatch.setitem(
        config.TARGETS["staging"], "storage", f"r2:{endpoint}/stage-pictures"
    )
    with pytest.raises(ValueError, match="region"):
        storage_settings()
    monkeypatch.delenv("PICTURE_REGION")
    monkeypatch.setenv("PICTURE_BUCKET", "not/a/bucket")
    monkeypatch.setitem(config.TARGETS["staging"], "bucket", "not/a/bucket")
    with pytest.raises(ValueError, match="Invalid R2 bucket"):
        storage_settings()
