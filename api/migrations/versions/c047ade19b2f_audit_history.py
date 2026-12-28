"""Expose a limited projection and preserve which event was inspected."""

from alembic import op
import sqlalchemy as sa

revision = "c047ade19b2f"
down_revision = "b946de180af2"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.create_index(
        "ix_admin_events_action_time", "admin_events", ["action", "created_at", "id"]
    )
    op.add_column("admin_events", sa.Column("read_event_id", sa.Uuid))
    op.execute("""
        CREATE VIEW public.audit_history AS
        SELECT id, created_at, actor_account_id, target_id, request_id, action, outcome,
               read_event_id, previous_status, new_status, affected_role,
               CASE WHEN action IS NULL THEN
                 CASE WHEN event IN ('allowed','denied','picture.remove.allowed') THEN event
                      ELSE 'legacy' END
               END AS legacy_event,
               CASE WHEN outcome='allowed' AND action IN
                   ('role.grant','role.revoke','account.suspend','account.restore','picture.remove')
                   THEN reason END AS reason
        FROM public.admin_events
    """)
    op.execute("REVOKE ALL ON public.audit_history FROM PUBLIC")


def downgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("LOCK TABLE public.admin_events IN ACCESS EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT FROM public.admin_events WHERE read_event_id IS NOT NULL)
        THEN RAISE EXCEPTION 'Preserve audit read references';
        END IF;
    END $$""")
    op.execute("DROP VIEW public.audit_history")
    op.drop_index("ix_admin_events_action_time", table_name="admin_events")
    op.drop_column("admin_events", "read_event_id")
