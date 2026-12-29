import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import TimeoutError as RedisTimeout

from app.core import config, limits, traffic
from app.main import app
from tests.api_helpers import client, headers


def test_atomic_burst_and_expiry():
    with ThreadPoolExecutor(12) as pool:

        def attempt(_):
            try:
                limits.check("picture-write", "private-subject")
                return 0
            except limits.TrafficError as exc:
                assert exc.status == 429
                return exc.delay

        results = list(pool.map(attempt, range(20)))
    assert results.count(0) == 5 and results.count(12) == 15
    (key,) = limits.client.scan_iter(match=limits.namespace + ":*")
    assert b"private-subject" not in key
    assert 0 < limits.client.ttl(key) <= 60


def test_ip_before_auth_and_forged_forwarding_header(monkeypatch):
    monkeypatch.setitem(limits.RATES, "ip", 1)
    h = {"Origin": "http://localhost:3000", "X-Forwarded-For": "192.0.2.30"}
    assert client.get("/v1/me", headers=h).status_code == 401
    h["X-Forwarded-For"] = "192.0.2.31"
    response = client.get("/v1/me", headers=h)
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "RATE_LIMITED"
    assert int(response.headers["retry-after"]) > 0
    assert response.headers["access-control-allow-origin"] == h["Origin"]
    assert "retry-after" in response.headers["access-control-expose-headers"].lower()
    assert response.headers["x-request-id"]
    assert client.get("/healthz").status_code == 200
    other = TestClient(app, client=("192.0.2.32", 1000))
    assert other.get("/v1/me").status_code == 401


def test_staff_budget_spans_targets_and_actions(monkeypatch):
    monkeypatch.setitem(limits.RATES, "staff-write", 1)
    h = headers(uuid4().hex)
    for op, result in (
        ("suspend", 422),
        ("roles/grant", 429),
        ("picture/removal", 429),
    ):
        r = client.post(f"/v1/admin/users/{uuid4()}/{op}", headers=h, json={})
        assert r.status_code == result
    assert client.get("/v1/admin/me", headers=h).status_code != 429
    assert client.put("/v1/me", headers=h).status_code == 200


def test_timeout_does_not_leak_details_or_allow_writes(monkeypatch):
    def offline(**kwargs):
        raise RedisTimeout("private host and credentials")

    h = headers(uuid4().hex)
    with monkeypatch.context() as m:
        m.setattr(limits, "consume", offline)
        r = client.put("/v1/me", headers=h)
        assert r.status_code == 503 and r.headers["retry-after"] == "2"
        assert "private host" not in r.text and "no-store" in r.headers["cache-control"]
        assert client.get("/healthz").status_code == 200
    assert client.get("/v1/me", headers=h).status_code == 404


def test_request_size_and_security_headers():
    for body in (b"x" * 32769, iter([b"x" * 16384, b"x" * 16385])):
        r = client.patch("/v1/me/profile", content=body)
        assert r.status_code == 413
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["referrer-policy"] == "no-referrer"
        assert r.headers["x-frame-options"] == "DENY"


def test_slow_body(monkeypatch):
    monkeypatch.setattr(traffic, "BODY_TIMEOUT", 0.01)
    sent = []

    async def send(message):
        sent.append(message)

    async def slow():
        await asyncio.sleep(1)

    scope = dict(
        type="http", method="PATCH", path="/v1/me/profile", headers=[], scheme="http"
    )
    asyncio.run(traffic.TrafficGuard(app)(scope, slow, send))
    assert sent[0]["status"] == 408


def test_hosted_transport():
    guard = traffic.TrafficGuard(app, require_https=True)
    assert TestClient(guard).get("/v1/me").status_code == 400
    secure = TestClient(guard, base_url="https://testserver").get("/v1/me")
    assert secure.status_code == 401
    assert "max-age=" in secure.headers["strict-transport-security"]


def test_redis_targets(monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setitem(config.TARGETS, "staging", {"redis": "cache.example.org:6380"})
    for raw in (
        "",
        "redis://localhost:6379",
        "rediss://cache.example.org:6380",
        "rediss://:example@cache.example.org:6380?ssl_cert_reqs=none",
        "rediss://:example@other.example.org:6380",
    ):
        monkeypatch.setenv("REDIS_URL", raw)
        with pytest.raises(ValueError):
            config.redis_settings()
    monkeypatch.setenv("REDIS_URL", "rediss://:example@cache.example.org:6380")
    assert config.redis_settings()["ssl"] is True
    monkeypatch.setenv("APP_ENV", "development")
    with pytest.raises(ValueError):
        config.redis_settings()
