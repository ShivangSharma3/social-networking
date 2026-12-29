"""Validate each entry point's resources before use. Never log setting values."""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

LOCAL = {"localhost", "127.0.0.1", "::1"}
HOSTED = {"staging", "production"}
TARGETS = json.loads(Path(__file__).with_name("targets.json").read_text())


def environment() -> str:
    env = os.getenv("APP_ENV", "development")
    if env not in HOSTED | {"development", "test"} or (
        os.getenv("RENDER") and env not in HOSTED
    ):
        raise ValueError("Invalid or missing APP_ENV")
    return env


def check_target(name: str, value: str) -> None:
    """Compare to reviewed identifiers independent of injected credentials."""
    env = environment()
    if env in HOSTED:
        other = "production" if env == "staging" else "staging"
        if (
            not value
            or TARGETS[env].get(name) != value
            or value in TARGETS[other].values()
        ):
            raise ValueError(f"Unapproved or shared {name} for {env}")


def database_url() -> str:
    raw = os.getenv("DATABASE_URL", "")
    try:
        url = make_url(raw)
    except (ArgumentError, ValueError):
        raise ValueError("Invalid DATABASE_URL") from None
    if url.drivername != "postgresql+psycopg" or not url.database:
        raise ValueError("Expected a named PostgreSQL database")
    if environment() in HOSTED:
        if (
            not url.host
            or url.host in LOCAL
            or not url.username
            or not url.password
            or set(url.query) != {"sslmode"}
            or url.query["sslmode"] != "verify-full"
        ):
            raise ValueError(
                "Hosted DATABASE_URL requires credentials and verified TLS"
            )
        check_target("database", f"{url.host}:{url.port or 5432}/{url.database}")
    else:
        host = url.query.get("host", url.host)
        if (
            not isinstance(host, str)
            or (host not in LOCAL and not host.startswith("/"))
            or set(url.query) - {"host", "port"}
            or (url.host and "host" in url.query)
        ):
            raise ValueError("Expected local PostgreSQL")
    return raw


def origin(name: str) -> str:
    value = os.getenv(name, "").removesuffix("/")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise ValueError(f"Invalid {name}") from None
    if not host or not re.fullmatch(r"[a-z0-9.-]+|::1", host):
        raise ValueError(f"Invalid {name}")
    authority = "[::1]" if host == "::1" else host
    if port is not None:
        authority += f":{port}"
    env = environment()
    scheme = "https" if env in HOSTED or host not in LOCAL else "http"
    if (
        port in (0, 443 if scheme == "https" else 80)
        or value != f"{scheme}://{authority}"
    ):
        raise ValueError(f"Expected an exact origin for {name}")
    if env in HOSTED:
        if host in LOCAL or (
            env == "production" and host.endswith(".clerk.accounts.dev")
        ):
            raise ValueError(f"Invalid hosted {name}")
        check_target(name, value)
    elif name == "CLERK_ISSUER" and value in (t.get(name) for t in TARGETS.values()):
        raise ValueError("Hosted Clerk issuer cannot be used locally")
    elif host not in LOCAL and not (
        name == "CLERK_ISSUER"
        and (
            host.endswith(".clerk.accounts.dev")
            or (env == "test" and host == "test.invalid")
        )
    ):
        raise ValueError(f"Unexpected local {name}")
    return value


@dataclass(frozen=True)
class AuthSettings:
    issuer: str
    origin: str
    audience: str | None
    admin_origin: str | None = None

    @classmethod
    def from_env(cls):
        web = origin("WEB_ORIGIN")
        admin = origin("ADMIN_ORIGIN") if os.getenv("ADMIN_ORIGIN") else None
        env = environment()
        if env != "test" and web == admin:
            raise ValueError("Member and staff origins must differ")
        if env in HOSTED:
            if not admin:
                raise ValueError("Missing ADMIN_ORIGIN")
            if len(os.getenv("AUDIT_CURSOR_KEY", "").strip().encode()) < 32:
                raise ValueError("Missing or short AUDIT_CURSOR_KEY")
        return cls(
            issuer=origin("CLERK_ISSUER"),
            origin=web,
            admin_origin=admin,
            audience=os.getenv("CLERK_AUDIENCE") or None,
        )


def redis_settings() -> dict:
    """Parse only connection fields. Never accept client options from a URL."""
    from urllib.parse import unquote

    hosted = environment() in HOSTED
    raw = os.getenv("REDIS_URL", "" if hosted else "redis://127.0.0.1:6379")
    try:
        url = urlsplit(raw)
        port = url.port if url.port is not None else 6379
        host = url.hostname
    except ValueError:
        raise ValueError("Invalid REDIS_URL") from None
    if (
        not host
        or not port
        or url.query
        or url.fragment
        or url.path not in ("", "/", "/0")
    ):
        raise ValueError("Expected a Redis server without options")
    if hosted:
        if url.scheme != "rediss" or host in LOCAL or not url.password:
            raise ValueError("Hosted Redis requires credentials and TLS")
        check_target("redis", f"{host}:{port}")
    elif host not in LOCAL or url.scheme != "redis":
        raise ValueError("Expected loopback Redis")
    return dict(
        host=host,
        port=port,
        ssl=hosted,
        username=unquote(url.username) if url.username else None,
        password=unquote(url.password) if url.password else None,
    )
