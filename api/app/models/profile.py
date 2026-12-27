"""Private profile fields. A missing row means onboarding is pending."""

import sqlalchemy as sa

from app.db.base import metadata

profiles = sa.Table(
    "profiles",
    metadata,
    sa.Column(
        "account_id",
        sa.Uuid,
        sa.ForeignKey("accounts.id", ondelete="CASCADE", name="fk_profiles_account"),
        primary_key=True,
    ),
    sa.Column("username", sa.String(30), nullable=False),
    sa.Column("display_name", sa.String(80), nullable=False),
    sa.Column("avatar_key", sa.String(64)),
    sa.UniqueConstraint("avatar_key", name="uq_profiles_avatar_key"),
    sa.Column("bio", sa.String(500)),
    sa.Column("date_of_birth", sa.Date),
    sa.Column("gender", sa.String(40)),
    sa.Column("location", sa.String(100)),
    sa.Column("website", sa.String(2048)),
    sa.Column("version", sa.Integer, nullable=False, server_default=sa.text("1")),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
    ),
    sa.UniqueConstraint("username", name="uq_profiles_username"),
    sa.CheckConstraint(
        """username COLLATE "C" ~ '^[a-z0-9_]{3,30}$'""",
        name="ck_profiles_username_format",
    ),
    sa.CheckConstraint(
        "username NOT IN ('admin', 'support', 'settings', 'api')",
        name="ck_profiles_username_reserved",
    ),
    sa.CheckConstraint(
        "display_name ~ '[^[:space:]]'", name="ck_profiles_display_name"
    ),
    sa.CheckConstraint(
        "isfinite(date_of_birth) AND date_of_birth <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date",
        name="ck_profiles_birth_date",
    ),
    sa.CheckConstraint("version > 0", name="ck_profiles_version"),
)
