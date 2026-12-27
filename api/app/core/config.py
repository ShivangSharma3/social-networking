"""Read only the settings needed by each entry point."""

import os
from dataclasses import dataclass


def database_url() -> str:
    return os.environ["DATABASE_URL"]


@dataclass(frozen=True)
class AuthSettings:
    issuer: str
    origin: str
    audience: str | None
    admin_origin: str | None = None

    @classmethod
    def from_env(cls):
        return cls(
            issuer=os.environ["CLERK_ISSUER"].rstrip("/"),
            origin=os.environ["WEB_ORIGIN"].rstrip("/"),
            admin_origin=os.getenv("ADMIN_ORIGIN", "").rstrip("/") or None,
            audience=os.getenv("CLERK_AUDIENCE") or None,
        )
