"""Import every table here so Alembic sees the full schema."""

from app.models.account import accounts
from app.models.admin import audit, grants
from app.models.profile import profiles

__all__ = ["accounts", "audit", "grants", "profiles"]
