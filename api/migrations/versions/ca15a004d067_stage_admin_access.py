"""stage access roles and protected admin history

Revision ID: ca15a004d067
Revises: fa677f386c95
Create Date: 2026-12-26 21:54:28.301167

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "ca15a004d067"
down_revision: Union[str, Sequence[str], None] = "fa677f386c95"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE accounts IN SHARE ROW EXCLUSIVE MODE")
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (SELECT FROM accounts WHERE status NOT IN ('active','suspended')) THEN
        RAISE EXCEPTION 'Review unsupported account statuses before migrating';
      END IF;
    END $$""")
    op.create_table(
        "admin_policy_guard",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("bootstrap_request_id", sa.Uuid(), nullable=True),
        sa.Column("legacy_count", sa.Integer),
        sa.CheckConstraint(
            "(bootstrap_request_id IS NULL AND legacy_count IS NULL) OR (bootstrap_request_id IS NOT NULL AND legacy_count IS NOT NULL AND legacy_count >= 0)",
            name="ck_guard_bootstrap",
        ),
        sa.CheckConstraint("id = 1", name="ck_admin_policy_singleton"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "account_roles",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.CheckConstraint(
            "role IN ('owner','moderator','auditor')", name="ck_account_roles_role"
        ),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("account_id", "role"),
    )
    op.create_index(
        "ix_account_roles_role_account",
        "account_roles",
        ["role", "account_id"],
        unique=False,
    )
    op.add_column(
        "accounts",
        sa.Column(
            "access_version", sa.Integer(), server_default=sa.text("1"), nullable=False
        ),
    )
    op.add_column(
        "admin_events", sa.Column("actor_account_id", sa.Uuid(), nullable=True)
    )
    op.add_column("admin_events", sa.Column("request_id", sa.Uuid(), nullable=True))
    op.add_column(
        "admin_events", sa.Column("action", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "admin_events", sa.Column("outcome", sa.String(length=16), nullable=True)
    )
    op.add_column(
        "admin_events",
        sa.Column("previous_status", sa.String(length=20), nullable=True),
    )
    op.add_column(
        "admin_events", sa.Column("new_status", sa.String(length=20), nullable=True)
    )
    op.add_column(
        "admin_events", sa.Column("affected_role", sa.String(length=16), nullable=True)
    )
    op.create_index(
        "ix_admin_events_request",
        "admin_events",
        ["request_id"],
        unique=False,
        postgresql_where=sa.text("request_id IS NOT NULL"),
    )
    op.create_index(
        "ix_admin_events_target_time",
        "admin_events",
        ["target_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_admin_events_time", "admin_events", ["created_at", "id"], unique=False
    )

    op.create_check_constraint(
        "ck_accounts_access_version", "accounts", """access_version >= 1"""
    )
    op.create_check_constraint(
        "ck_accounts_status", "accounts", """status IN ('active','suspended')"""
    )
    op.create_check_constraint(
        "ck_admin_change_detail",
        "admin_events",
        """outcome IS DISTINCT FROM 'allowed' OR
        action NOT IN ('account.suspend','account.restore','role.grant','role.revoke','picture.remove')
        OR (target_id IS NOT NULL AND reason IS NOT NULL
        AND CASE WHEN action IN ('role.grant','role.revoke') THEN affected_role IS NOT NULL
        WHEN action='account.suspend' THEN previous_status IS NOT DISTINCT FROM 'active' AND new_status IS NOT DISTINCT FROM 'suspended'
        WHEN action='account.restore' THEN previous_status IS NOT DISTINCT FROM 'suspended' AND new_status IS NOT DISTINCT FROM 'active'
        ELSE true END)""",
    )
    op.create_check_constraint(
        "ck_admin_event_shape",
        "admin_events",
        """(action IS NULL AND outcome IS NULL AND request_id IS NULL AND actor_account_id IS NULL
        AND previous_status IS NULL AND new_status IS NULL AND affected_role IS NULL)
        OR (action IS NOT NULL AND action ~ '^[a-z][a-z0-9_.]*$' AND request_id IS NOT NULL
        AND outcome IS NOT NULL AND outcome IN ('allowed','denied','missing','invalid','conflict'))""",
    )
    op.create_check_constraint(
        "ck_admin_event_values",
        "admin_events",
        """affected_role IN ('owner','moderator','auditor') AND
        previous_status IN ('active','suspended') AND new_status IN ('active','suspended')""",
    )

    op.execute("INSERT INTO admin_policy_guard(id) VALUES (1)")
    op.execute("""
    CREATE FUNCTION protect_admin_history() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      RAISE EXCEPTION 'Admin history is append-only' USING ERRCODE='42501';
    END $$""")
    op.execute("""
    CREATE TRIGGER admin_history_append_only
      BEFORE UPDATE OR DELETE OR TRUNCATE ON admin_events
      FOR EACH STATEMENT EXECUTE FUNCTION protect_admin_history()
    """)


def downgrade() -> None:
    """Only uninitialized expansions can be removed."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "LOCK TABLE admin_policy_guard, accounts, account_roles, admin_events IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (SELECT FROM account_roles)
         OR EXISTS (SELECT FROM admin_policy_guard WHERE bootstrap_request_id IS NOT NULL)
         OR EXISTS (SELECT FROM accounts WHERE access_version <> 1)
         OR EXISTS (SELECT FROM admin_events WHERE request_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Preserve access decisions and structured audit history before downgrade';
      END IF;
    END $$""")
    op.execute("DROP TRIGGER admin_history_append_only ON admin_events")
    op.execute("DROP FUNCTION protect_admin_history()")
    op.drop_constraint("ck_accounts_access_version", "accounts", type_="check")
    op.drop_constraint("ck_accounts_status", "accounts", type_="check")
    op.drop_constraint("ck_admin_change_detail", "admin_events", type_="check")
    op.drop_constraint("ck_admin_event_shape", "admin_events", type_="check")
    op.drop_constraint("ck_admin_event_values", "admin_events", type_="check")

    op.drop_index("ix_admin_events_time", table_name="admin_events")
    op.drop_index("ix_admin_events_target_time", table_name="admin_events")
    op.drop_index(
        "ix_admin_events_request",
        table_name="admin_events",
        postgresql_where=sa.text("request_id IS NOT NULL"),
    )
    op.drop_column("admin_events", "affected_role")
    op.drop_column("admin_events", "new_status")
    op.drop_column("admin_events", "previous_status")
    op.drop_column("admin_events", "outcome")
    op.drop_column("admin_events", "action")
    op.drop_column("admin_events", "request_id")
    op.drop_column("admin_events", "actor_account_id")
    op.drop_column("accounts", "access_version")
    op.drop_index("ix_account_roles_role_account", table_name="account_roles")
    op.drop_table("account_roles")
    op.drop_table("admin_policy_guard")
