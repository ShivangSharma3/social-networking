"""Snapshot and isolated database operations for the local Unix-socket cluster."""

import hashlib
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from app.core.config import database_url, environment

MAX_SIZE = 64 * 1024 * 1024
ORDER = {
    "alembic_version": "version_num",
    "accounts": "id",
    "profiles": "account_id",
    "admin_grants": "account_id",
    "account_roles": "account_id,role",
    "admin_policy_guard": "id",
    "admin_events": "id",
    "media_jobs": "object_key",
}


def connection():
    url = make_url(database_url())
    host = url.query.get("host", "")
    if (
        environment() not in ("development", "test")
        or not host.startswith("/")
        or not url.username
    ):
        raise ValueError(
            "Use the local operator URL with an absolute PostgreSQL socket"
        )
    return dict(
        host=host,
        port=int(url.query.get("port", 5432)),
        user=url.username,
        password=url.password,
        dbname=url.database,
        connect_timeout=5,
    )


def tool(name, db, *args, data=None):
    # Do not inherit unrelated credentials, libpq overrides or the source PGDATABASE.
    env = dict(
        PATH=os.environ["PATH"],
        PGHOST=db["host"],
        PGPORT=str(db["port"]),
        PGUSER=db["user"],
        PGDATABASE=db["dbname"],
        PGCONNECT_TIMEOUT="5",
    )
    if db["password"]:
        env["PGPASSWORD"] = db["password"]
    binary = str(Path(os.environ.get("PG_BIN", "")) / name)
    if data is None:
        with subprocess.Popen(
            [binary, *args],
            env=env,
            stdout=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as proc:
            payload = proc.stdout.read(MAX_SIZE + 1)
            if len(payload) > MAX_SIZE:
                proc.kill()
                raise ValueError("Dump exceeds local backup limit")
            if proc.wait() or not payload.startswith(b"PGDMP"):
                raise RuntimeError(
                    "pg_dump failed. Check client version and operator permissions"
                )
            return payload
    subprocess.run(
        [binary, *args],
        env=env,
        input=data,
        check=True,
        timeout=180,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def inventory(conn):
    """Deterministic ordered copies include values as well as row counts."""
    conn.execute("SET LOCAL TIME ZONE 'UTC'")
    conn.execute("SET LOCAL DateStyle TO ISO, YMD")
    names = {
        row[0]
        for row in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'"
        )
    }
    if names != ORDER.keys():
        raise ValueError("Review the table inventory before backing up a new schema")
    tables = {}
    for name, order in ORDER.items():
        digest = hashlib.sha256()
        count = 0
        with (
            conn.cursor() as cur,
            cur.copy(
                sql.SQL("COPY (SELECT * FROM public.{} ORDER BY {}) TO STDOUT").format(
                    sql.Identifier(name), sql.SQL(order)
                )
            ) as rows,
        ):
            for row in rows:
                digest.update(row)
                count += 1
        tables[name] = [count, digest.hexdigest()]
    versions = conn.execute("SELECT version_num FROM public.alembic_version").fetchall()
    if len(versions) != 1:
        raise ValueError("Expected a single Alembic head")
    keys = [
        r[0]
        for r in conn.execute(
            "SELECT avatar_key FROM public.profiles WHERE avatar_key IS NOT NULL ORDER BY avatar_key"
        )
    ]
    if conn.execute(
        "SELECT 1 FROM public.media_jobs j JOIN public.profiles p ON j.object_key=p.avatar_key LIMIT 1"
    ).fetchone():
        raise ValueError("An active picture is queued for cleanup")
    return dict(tables=tables, revision=versions[0][0], pictures=keys)


def snapshot(db):
    with psycopg.connect(**db) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        token, timestamp, owner = conn.execute("""
            SELECT pg_export_snapshot(), transaction_timestamp(),
                   current_user=pg_get_userbyid(datdba) AND NOT rolsuper
            FROM pg_database, pg_roles
            WHERE datname=current_database() AND rolname=current_user
        """).fetchone()
        if not owner:
            raise ValueError("Use the non-superuser database owner")
        state = inventory(conn)
        dump = tool(
            "pg_dump",
            db,
            "--format=custom",
            "--no-tablespaces",
            "--lock-wait-timeout=5s",
            "--snapshot=" + token,
        )
    return state, timestamp.isoformat(), dump


@contextmanager
def fresh_database(db, maintenance_user, keep=False):
    """Always generate the destination. Never clean or overwrite an existing DB."""
    target = "recovery_" + uuid4().hex
    name = sql.Identifier(target)
    admin = dict(db, dbname="postgres", user=maintenance_user, password=None)
    with psycopg.connect(**admin, autocommit=True) as root:
        if root.execute(
            "SELECT rolsuper FROM pg_roles WHERE rolname=%s", (db["user"],)
        ).fetchone() != (False,):
            raise ValueError("Restore owner must be an existing non-superuser")
        root.execute(
            sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0").format(
                name, sql.Identifier(db["user"])
            )
        )
        success = False
        try:
            root.execute(
                sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(name)
            )
            yield dict(db, dbname=target)
            success = True
        finally:
            if not (success and keep):
                root.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(name))


def import_dump(db, dump):
    if not db["dbname"].startswith("recovery_"):
        raise ValueError("Refusing a non-recovery database")
    tool(
        "pg_restore",
        db,
        "--dbname=" + db["dbname"],
        "--no-owner",
        "--no-tablespaces",
        "--exit-on-error",
        "--single-transaction",
        data=dump,
    )
    with psycopg.connect(**db) as conn:
        return inventory(conn)
