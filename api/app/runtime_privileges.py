"""Install the API privileges on a dedicated, pre-created PostgreSQL login."""

import argparse

from psycopg import sql

TABLES = (
    "accounts",
    "profiles",
    "admin_grants",
    "admin_events",
    "audit_history",
    "media_jobs",
    "account_roles",
    "admin_policy_guard",
)


def configure(conn, role: str):
    """Run in an operator transaction against the application's public schema."""
    row = conn.execute(
        """SELECT rolname<>current_user AND NOT rolsuper AND NOT rolcreaterole
        AND NOT rolcreatedb AND NOT rolreplication AND NOT rolbypassrls
        AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid)
        FROM pg_roles r WHERE rolname=%s""",
        (role,),
    ).fetchone()
    if not row or not row[0]:
        raise ValueError(
            "Use a dedicated non-privileged runtime role without memberships"
        )
    name = sql.Identifier(role)
    if conn.execute(
        "SELECT has_schema_privilege(%s,'public','CREATE')", (role,)
    ).fetchone()[0]:
        raise ValueError("Runtime must not be able to create objects in public")
    for table in TABLES:
        conn.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), name
            )
        )
    for privileges in (
        "USAGE ON SCHEMA public",
        "SELECT (version_num) ON public.alembic_version",
        "EXECUTE ON FUNCTION public.lock_active_policy()",
        "EXECUTE ON FUNCTION public.change_staff_role(uuid,uuid,integer,text,boolean,text,uuid)",
        "EXECUTE ON FUNCTION public.change_account_status(uuid,uuid,integer,boolean,text,uuid)",
        "SELECT, INSERT (id,subject), UPDATE (access_version) ON public.accounts",
        "SELECT, INSERT, UPDATE ON public.profiles",
        "SELECT, INSERT, UPDATE, DELETE ON public.media_jobs",
        "SELECT ON public.account_roles",
        "SELECT (id,activation_id) ON public.admin_policy_guard",
        "INSERT ON public.admin_events",
        "SELECT ON public.audit_history",
    ):
        conn.execute(sql.SQL("GRANT " + privileges + " TO {}").format(name))
    for table, ops in {
        "audit_history": ("INSERT", "UPDATE", "DELETE"),
        "admin_events": ("SELECT", "UPDATE", "DELETE", "TRUNCATE", "TRIGGER"),
        "admin_grants": ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"),
        "account_roles": ("INSERT", "UPDATE", "DELETE", "TRUNCATE"),
        "admin_policy_guard": ("INSERT", "UPDATE", "DELETE", "TRUNCATE"),
    }.items():
        for op in ops:
            check = (
                "has_any_column_privilege"
                if op in ("SELECT", "INSERT", "UPDATE")
                else "has_table_privilege"
            )
            if conn.execute(
                f"SELECT {check}(%s,%s,%s)", (role, "public." + table, op)
            ).fetchone()[0]:
                raise ValueError(f"Unexpected runtime privilege on {table}: {op}")
    if conn.execute(
        "SELECT has_column_privilege(%s,'public.accounts','status','UPDATE')", (role,)
    ).fetchone()[0]:
        raise ValueError("Runtime can change account status")


def main():
    import psycopg
    from sqlalchemy.engine import make_url

    from app.core.config import database_url

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role")
    args = parser.parse_args()
    url = make_url(database_url()).set(drivername="postgresql")
    with psycopg.connect(url.render_as_string(hide_password=False)) as conn:
        configure(conn, args.role)
    print("Runtime privileges installed and checked")


if __name__ == "__main__":
    main()
