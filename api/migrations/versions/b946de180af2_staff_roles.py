"""Allow one versioned, audited staff role change by another active Owner."""

from alembic import op

revision = "b946de180af2"
down_revision = "ab4507de9c21"
branch_labels = None
depends_on = None

SIGNATURE = "public.change_staff_role(uuid,uuid,integer,text,boolean,text,uuid)"


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("""
    CREATE FUNCTION public.change_staff_role(
        actor uuid, target uuid, expected integer, selected_role text,
        granting boolean, justification text, trace uuid
    ) RETURNS integer
    LANGUAGE plpgsql STRICT SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    DECLARE
      actor_subject text;
      target_status text;
      operation text := CASE WHEN granting THEN 'role.grant' ELSE 'role.revoke' END;
    BEGIN
      IF actor = target OR selected_role NOT IN ('moderator','auditor','owner')
         OR public.lock_active_policy() IS NOT TRUE THEN
        RETURN NULL;
      END IF;
      PERFORM id FROM public.accounts WHERE id IN (actor,target) ORDER BY id FOR UPDATE;

      -- This distinct, locked, active Owner must survive every command.
      SELECT a.subject INTO actor_subject FROM public.accounts a
        JOIN public.account_roles r ON r.account_id=a.id
        WHERE a.id=actor AND a.status='active' AND r.role='owner';
      IF NOT FOUND THEN RETURN NULL; END IF;

      SELECT status INTO target_status FROM public.accounts
        WHERE id=target AND access_version=expected AND access_version<2147483647;
      IF NOT FOUND OR (granting AND target_status<>'active') THEN
        RETURN NULL;
      END IF;

      IF granting THEN
        INSERT INTO public.account_roles(account_id,role)
          VALUES (target,selected_role) ON CONFLICT DO NOTHING;
      ELSE
        DELETE FROM public.account_roles WHERE account_id=target AND role=selected_role;
      END IF;
      IF NOT FOUND THEN RETURN NULL; END IF;

      UPDATE public.accounts SET access_version=access_version+1
        WHERE id=target AND access_version=expected;
      IF NOT FOUND THEN RAISE EXCEPTION 'Account version changed under lock'; END IF;

      INSERT INTO public.admin_events
        (id,subject,actor_account_id,target_id,request_id,event,action,
         outcome,reason,affected_role)
      VALUES
        (gen_random_uuid(),actor_subject,actor,target,trace,operation || '.allowed',
         operation,'allowed',btrim(justification),selected_role);
      RETURN expected+1;
    END $$""")
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")


def downgrade():
    op.execute(f"DROP FUNCTION {SIGNATURE}")
