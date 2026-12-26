"""Outstanding storage work must survive account deletion and process restarts."""

import sqlalchemy as sa

from app.db.base import metadata

media_jobs = sa.Table(
    "media_jobs",
    metadata,
    sa.Column("object_key", sa.String(64), primary_key=True),
    # Intentionally no cascading FK. A deleted account may still have storage work.
    sa.Column("account_id", sa.Uuid, nullable=False),
    sa.Column("state", sa.String(12), nullable=False),
    sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
    sa.Column("lease_id", sa.Uuid),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    ),
    sa.CheckConstraint(
        "object_key COLLATE \"C\" ~ '^avatars/[0-9a-f]{32}[.]webp$'",
        name="ck_media_key",
    ),
    sa.CheckConstraint(
        "state IN ('reserved','queued','leased','failed')", name="ck_media_state"
    ),
    sa.CheckConstraint(
        "(state = 'leased') = (lease_id IS NOT NULL)", name="ck_media_lease"
    ),
    sa.CheckConstraint("attempts >= 0", name="ck_media_attempts"),
)
sa.Index(
    "ix_media_jobs_due",
    media_jobs.c.available_at,
    media_jobs.c.object_key,
    postgresql_where=sa.text("state <> 'failed'"),
)
