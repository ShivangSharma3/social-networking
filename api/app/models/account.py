import sqlalchemy as sa

from app.db.base import metadata

accounts = sa.Table(
    "accounts",
    metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("subject", sa.String(255), unique=True, nullable=False),
    sa.Column("status", sa.String(20), server_default="active", nullable=False),
    sa.Column(
        "access_version", sa.Integer, nullable=False, server_default=sa.text("1")
    ),
    sa.CheckConstraint("access_version >= 1", name="ck_accounts_access_version"),
    sa.CheckConstraint("status IN ('active','suspended')", name="ck_accounts_status"),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)

# Supports stable directory ordering, including accounts with no profile.
sa.Index("ix_accounts_created_at_id", accounts.c.created_at, accounts.c.id)
