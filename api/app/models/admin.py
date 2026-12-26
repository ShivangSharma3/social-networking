import sqlalchemy as sa

from app.db.base import metadata

grants = sa.Table(
    "admin_grants",
    metadata,
    sa.Column("account_id", sa.ForeignKey("accounts.id"), primary_key=True),
)
audit = sa.Table(
    "admin_events",
    metadata,
    sa.Column("id", sa.Uuid, primary_key=True),
    sa.Column("subject", sa.String(255), nullable=False),
    sa.Column("event", sa.String(32), nullable=False),
    sa.Column("target_id", sa.Uuid),
    sa.Column("reason", sa.String(500)),
    sa.CheckConstraint(
        "reason IS NULL OR reason ~ '[^[:space:]]'", name="ck_admin_reason"
    ),
    sa.CheckConstraint(
        "event <> 'picture.remove.allowed' OR (reason IS NOT NULL AND target_id IS NOT NULL)",
        name="ck_admin_picture_removal",
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)
