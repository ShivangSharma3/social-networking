"""Permit only guarded, audited status transitions through the API login."""

from alembic import op

revision = "ab4507de9c21"
down_revision = "ed430b9ac631"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    # FOR UPDATE requires UPDATE privileges. Never grant writes to the policy guard.
    op.execute("""
    CREATE FUNCTION public.lock_active_policy() RETURNS boolean
    LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
      SELECT activation_id IS NOT NULL FROM public.admin_policy_guard
      WHERE id=1 FOR UPDATE
    $$""")
    op.execute("REVOKE ALL ON FUNCTION public.lock_active_policy() FROM PUBLIC")
    op.execute("""
    CREATE FUNCTION public.change_account_status(
        actor uuid, target uuid, expected integer, suspend boolean,
        justification text, trace uuid
    ) RETURNS integer
    LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      prior text := CASE WHEN suspend THEN 'active' ELSE 'suspended' END;
      desired text := CASE WHEN suspend THEN 'suspended' ELSE 'active' END;
      operation text := CASE WHEN suspend THEN 'account.suspend' ELSE 'account.restore' END;
      next_version integer;
      actor_subject text;
    BEGIN
      IF actor = target OR public.lock_active_policy() IS NOT TRUE THEN
        RETURN NULL;
      END IF;
      -- Also enforce ordering and scope if invoked outside the Python service.
      PERFORM id FROM public.accounts WHERE id IN (actor,target) ORDER BY id FOR UPDATE;
      SELECT subject INTO actor_subject FROM public.accounts
        WHERE id=actor AND status='active';
      IF actor_subject IS NULL OR NOT EXISTS (
        SELECT FROM public.account_roles WHERE account_id=actor AND
          (role='owner' OR (role='moderator' AND NOT EXISTS (
            SELECT FROM public.account_roles WHERE account_id=target)))
      ) OR NOT EXISTS (
        SELECT FROM public.account_roles r JOIN public.accounts a ON a.id=r.account_id
        WHERE r.role='owner' AND a.status='active' AND a.id<>target
      ) THEN
        RETURN NULL;
      END IF;
      UPDATE public.accounts SET status=desired, access_version=access_version+1
        WHERE id=target AND status=prior AND access_version=expected
          AND access_version<2147483647
        RETURNING access_version INTO next_version;
      IF NOT FOUND THEN RETURN NULL; END IF;
      INSERT INTO public.admin_events
        (id, subject, actor_account_id, target_id, request_id, event, action,
         outcome, reason, previous_status, new_status)
      VALUES
        (gen_random_uuid(), actor_subject, actor, target, trace, operation || '.allowed',
         operation, 'allowed', btrim(justification), prior, desired);
      RETURN next_version;
    END $$""")
    op.execute(
        "REVOKE ALL ON FUNCTION public.change_account_status(uuid,uuid,integer,boolean,text,uuid) FROM PUBLIC"
    )


def downgrade():
    op.execute(
        "DROP FUNCTION public.change_account_status(uuid,uuid,integer,boolean,text,uuid)"
    )
    op.execute("DROP FUNCTION public.lock_active_policy()")
