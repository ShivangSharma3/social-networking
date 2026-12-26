"""create profiles and account directory index

Revision ID: 074dd4ea9772
Revises: a4dc63bcd6fc
Create Date: 2026-12-26 13:32:12.042783

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "074dd4ea9772"
down_revision: Union[str, Sequence[str], None] = "a4dc63bcd6fc"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "profiles",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("username", sa.String(length=30), nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("bio", sa.String(length=500), nullable=True),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column("gender", sa.String(length=40), nullable=True),
        sa.Column("location", sa.String(length=100), nullable=True),
        sa.Column("website", sa.String(length=2048), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "display_name ~ '[^[:space:]]'", name="ck_profiles_display_name"
        ),
        sa.CheckConstraint(
            "isfinite(date_of_birth) AND date_of_birth <= (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date",
            name="ck_profiles_birth_date",
        ),
        sa.CheckConstraint(
            "username NOT IN ('admin', 'support', 'settings', 'api')",
            name="ck_profiles_username_reserved",
        ),
        sa.CheckConstraint(
            "username COLLATE \"C\" ~ '^[a-z0-9_]{3,30}$'",
            name="ck_profiles_username_format",
        ),
        sa.CheckConstraint("version > 0", name="ck_profiles_version"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_profiles_account",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id"),
        sa.UniqueConstraint("username", name="uq_profiles_username"),
    )
    op.create_index(
        "ix_accounts_created_at_id", "accounts", ["created_at", "id"], unique=False
    )


def downgrade() -> None:
    """Drops all profile data. Back up profiles before reverting."""
    op.drop_index("ix_accounts_created_at_id", table_name="accounts")
    op.drop_table("profiles")
