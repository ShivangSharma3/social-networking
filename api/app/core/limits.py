"""Shared traffic budgets. Redis is the clock and sole owner of bucket state."""

import hashlib
import hmac
import os
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse
from redis import Redis, RedisError
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.core.config import environment, redis_settings

RATES = {
    "ip": 300,
    "member-read": 120,
    "profile-write": 20,
    "username": 30,
    "picture-write": 5,
    "staff-read": 60,
    "staff-write": 10,
}


def operation(method: str, path: str) -> str:
    # Only use the matched route template. IDs and query strings cannot split a budget.
    path = path.removeprefix("/v1")
    if path.startswith("/admin/"):
        return "staff-read" if method == "GET" else "staff-write"
    if path.startswith("/usernames/"):
        return "username"
    if method == "GET":
        return "member-read"
    if path == "/me/profile/picture":
        return "picture-write"
    return "profile-write"


def connect():
    return Redis(
        **redis_settings(),
        socket_connect_timeout=0.4,
        socket_timeout=0.4,
        max_connections=64,
        retry=Retry(NoBackoff(), 0),
    )


client = connect()
consume = client.register_script(Path(__file__).with_name("bucket.lua").read_text())
namespace = "network:limits:v1:" + environment()
if environment() == "test":
    # Independent disposable databases, shared namespace for their replicas.
    namespace += (
        ":" + hashlib.sha256(os.environ["DATABASE_URL"].encode()).hexdigest()[:16]
    )
_secret = os.getenv("AUDIT_CURSOR_KEY", "").encode()


class TrafficError(Exception):
    def __init__(self, status: int, delay: int):
        self.status = status
        self.delay = delay


async def traffic_error(request: Request, exc: TrafficError):
    code, message = (
        ("RATE_LIMITED", "Too many requests. Try again later.")
        if exc.status == 429
        else ("SERVICE_UNAVAILABLE", "Service temporarily unavailable.")
    )
    return JSONResponse(
        {"error": {"code": code, "message": message}},
        exc.status,
        headers={"Retry-After": str(exc.delay)},
    )


def check(group: str, identifier: str):
    digest = hmac.digest(
        _secret, b"rate-limit-v1:" + identifier.encode(), "sha256"
    ).hex()
    key = f"{namespace}:{group}:{digest}"
    try:
        delay = consume(keys=[key], args=[RATES[group]])
    except (RedisError, OSError):
        # Never switch to independent per-process allowances on an outage.
        raise TrafficError(503, 2) from None
    if delay:
        raise TrafficError(429, delay)


def account_limit(request: Request, claims: dict) -> dict:
    check(operation(request.method, request.scope["route"].path), claims["sub"])
    return claims
