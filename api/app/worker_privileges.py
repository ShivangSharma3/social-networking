"""Operator-only installer and hosted worker startup check. Never create a login here."""

import argparse

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from app.core.config import database_url

# The worker may test references but cannot read biographies, edit a pointer
# or fabricate a job for an arbitrary object.
GRANTS = (
    "USAGE ON SCHEMA public",
    "SELECT (avatar_key) ON public.profiles",
    "SELECT (object_key, state, lease_id, attempts, available_at), "
    "UPDATE (state, lease_id, attempts, available_at), DELETE ON public.media_jobs",
)


def verify(conn, role):
    safe = conn.execute(
        """
        SELECT rolcanlogin AND NOT (rolsuper OR rolcreaterole OR rolcreatedb
            OR rolreplication OR rolbypassrls)
        AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid)
        AND NOT EXISTS (
          SELECT FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid
          WHERE n.nspname='public' AND p.prosecdef
          AND has_function_privilege(r.oid,p.oid,'EXECUTE'))
        AND NOT has_schema_privilege(r.oid, 'public', 'CREATE')
        FROM pg_roles r WHERE rolname=%s""",
        (role,),
    ).fetchone()
    if not safe or not safe[0]:
        raise ValueError("Use an unprivileged, dedicated cleanup login")
    # Inspect effective privileges, including permissions inherited from PUBLIC.
    columns = conn.execute(
        """
        SELECT c.relname, a.attname, p
        FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
        JOIN pg_attribute a ON c.oid=a.attrelid
        CROSS JOIN unnest(ARRAY['SELECT','UPDATE','INSERT']) p
        WHERE n.nspname='public' AND c.relkind IN ('r','v','p')
        AND a.attnum > 0 AND NOT a.attisdropped
        AND has_column_privilege(%s,c.oid,a.attnum,p)
        """,
        (role,),
    ).fetchall()
    allowed = {("profiles", "avatar_key", "SELECT")}
    allowed.update(
        ("media_jobs", c, "UPDATE")
        for c in ("state", "lease_id", "attempts", "available_at")
    )
    allowed.update(
        ("media_jobs", c, "SELECT")
        for c in (
            "state",
            "lease_id",
            "attempts",
            "available_at",
            "object_key",
        )
    )
    tables = conn.execute(
        """
        SELECT c.relname, p FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
        CROSS JOIN unnest(ARRAY['DELETE','TRUNCATE','TRIGGER']) p
        WHERE n.nspname='public' AND c.relkind IN ('r','v','p')
        AND has_table_privilege(%s,c.oid,p)
        """,
        (role,),
    ).fetchall()
    if set(columns) != allowed or set(tables) != {("media_jobs", "DELETE")}:
        raise ValueError("Unexpected worker database grants")


def configure(conn, role):
    with conn.transaction():
        for grant in GRANTS:
            conn.execute(
                sql.SQL("GRANT " + grant + " TO {}").format(sql.Identifier(role))
            )
        verify(conn, role)


def connect():
    url = make_url(database_url()).set(drivername="postgresql")
    return psycopg.connect(url.render_as_string(hide_password=False), connect_timeout=5)


def verify_connection():
    with connect() as conn:
        verify(conn, conn.info.user)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role")
    args = parser.parse_args()
    with connect() as conn:
        configure(conn, args.role)
    print("Cleanup grants installed and verified")
