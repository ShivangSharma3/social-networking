"""Explicit RBAC activation, retired grant writes and role mutation locks."""

import sqlalchemy as sa
from alembic import op

revision = "ed430b9ac631"
down_revision = "ca15a004d067"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.add_column("admin_policy_guard", sa.Column("activation_id", sa.Uuid))
    op.create_check_constraint(
        "ck_rbac_activation",
        "admin_policy_guard",
        "activation_id IS NULL OR bootstrap_request_id IS NOT NULL",
    )
    op.execute("""
    CREATE FUNCTION freeze_legacy_grants() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM public.admin_policy_guard WHERE id=1 AND activation_id IS NULL) THEN
        RAISE EXCEPTION 'Legacy admin grants retired' USING ERRCODE='42501';
      END IF;
      RETURN NULL;
    END $$""")
    op.execute("""CREATE TRIGGER freeze_legacy_grants BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE
        ON admin_grants FOR EACH STATEMENT EXECUTE FUNCTION freeze_legacy_grants()""")
    # Also serialize maintenance DML with the shared locks taken by the API.
    op.execute("""
    CREATE FUNCTION lock_role_account() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP='UPDATE' AND NEW.account_id IS DISTINCT FROM OLD.account_id THEN
        RAISE EXCEPTION 'Revoke and grant separately';
      END IF;
      IF TG_OP='DELETE' THEN
        PERFORM 1 FROM public.accounts WHERE id=OLD.account_id FOR UPDATE;
        RETURN OLD;
      END IF;
      PERFORM 1 FROM public.accounts WHERE id=NEW.account_id FOR UPDATE;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE TRIGGER lock_role_account BEFORE INSERT OR UPDATE OR DELETE
        ON account_roles FOR EACH ROW EXECUTE FUNCTION lock_role_account()""")


def downgrade():
    op.execute("LOCK TABLE admin_policy_guard IN ACCESS EXCLUSIVE MODE")
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM admin_policy_guard WHERE activation_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Cannot return to legacy grants after RBAC activation';
      END IF;
    END $$""")
    for name, table in [
        ("freeze_legacy_grants", "admin_grants"),
        ("lock_role_account", "account_roles"),
    ]:
        op.execute(f"DROP TRIGGER {name} ON {table}")
        op.execute(f"DROP FUNCTION {name}()")
    op.drop_constraint("ck_rbac_activation", "admin_policy_guard", type_="check")
    op.drop_column("admin_policy_guard", "activation_id")
