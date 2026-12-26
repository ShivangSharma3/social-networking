"""profile pictures and durable media jobs

Revision ID: fa677f386c95
Revises: 0b4efbe65c8d
Create Date: 2026-12-26 17:20:58.918355

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "fa677f386c95"
down_revision: Union[str, Sequence[str], None] = "0b4efbe65c8d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "media_jobs",
        sa.Column("object_key", sa.String(length=64), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("lease_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(state = 'leased') = (lease_id IS NOT NULL)", name="ck_media_lease"
        ),
        sa.CheckConstraint(
            "state IN ('reserved','queued','leased','failed')", name="ck_media_state"
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_media_attempts"),
        sa.CheckConstraint(
            "object_key COLLATE \"C\" ~ '^avatars/[0-9a-f]{32}[.]webp$'",
            name="ck_media_key",
        ),
        sa.PrimaryKeyConstraint("object_key"),
    )
    op.create_index(
        "ix_media_jobs_due",
        "media_jobs",
        ["available_at", "object_key"],
        unique=False,
        postgresql_where=sa.text("state <> 'failed'"),
    )
    op.add_column(
        "admin_events", sa.Column("reason", sa.String(length=500), nullable=True)
    )
    op.add_column(
        "profiles", sa.Column("avatar_key", sa.String(length=64), nullable=True)
    )
    op.create_unique_constraint("uq_profiles_avatar_key", "profiles", ["avatar_key"])

    op.create_check_constraint(
        "ck_admin_reason", "admin_events", "reason IS NULL OR reason ~ '[^[:space:]]'"
    )
    op.create_check_constraint(
        "ck_admin_picture_removal",
        "admin_events",
        "event <> 'picture.remove.allowed' OR (reason IS NOT NULL AND target_id IS NOT NULL)",
    )
    # PostgreSQL triggers also cover ON DELETE CASCADE from accounts.
    op.execute("""
    CREATE FUNCTION transfer_profile_picture() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'UPDATE' AND NEW.avatar_key IS NOT DISTINCT FROM OLD.avatar_key THEN
        RETURN NULL;
      END IF;
      IF TG_OP <> 'DELETE' AND NEW.avatar_key IS NOT NULL THEN
        DELETE FROM media_jobs
          WHERE object_key = NEW.avatar_key AND account_id = NEW.account_id
            AND state = 'reserved' AND available_at > clock_timestamp();
        IF NOT FOUND THEN
          RAISE EXCEPTION 'Missing or expired picture reservation'
            USING ERRCODE = '23514', CONSTRAINT = 'ck_picture_reservation';
        END IF;
      END IF;
      IF TG_OP <> 'INSERT' AND OLD.avatar_key IS NOT NULL THEN
        INSERT INTO media_jobs(object_key, account_id, state, available_at)
          VALUES (OLD.avatar_key, OLD.account_id, 'queued', clock_timestamp());
      END IF;
      RETURN NULL;
    END
    $$
    """)
    op.execute("""
    CREATE TRIGGER profile_picture_change
      AFTER INSERT OR UPDATE OF avatar_key OR DELETE ON profiles
      FOR EACH ROW EXECUTE FUNCTION transfer_profile_picture()
    """)


def downgrade() -> None:
    """Refuse to silently lose storage references or moderation history."""
    op.execute("LOCK TABLE profiles, media_jobs, admin_events IN ACCESS EXCLUSIVE MODE")
    op.execute("""
    DO $$
    BEGIN
      IF EXISTS (SELECT FROM profiles WHERE avatar_key IS NOT NULL)
        OR EXISTS (SELECT FROM media_jobs)
        OR EXISTS (SELECT FROM admin_events WHERE reason IS NOT NULL) THEN
        RAISE EXCEPTION 'Preserve picture and audit data before downgrade';
      END IF;
    END
    $$
    """)
    op.execute("DROP TRIGGER profile_picture_change ON profiles")
    op.execute("DROP FUNCTION transfer_profile_picture()")
    op.drop_constraint("ck_admin_picture_removal", "admin_events", type_="check")
    op.drop_constraint("ck_admin_reason", "admin_events", type_="check")
    op.drop_constraint("uq_profiles_avatar_key", "profiles", type_="unique")
    op.drop_column("profiles", "avatar_key")
    op.drop_column("admin_events", "reason")
    op.drop_index(
        "ix_media_jobs_due",
        table_name="media_jobs",
        postgresql_where=sa.text("state <> 'failed'"),
    )
    op.drop_table("media_jobs")
