"""Measure the actual directory SELECT in the disposable database only."""

import json
import os
from pathlib import Path
from unittest.mock import Mock

from sqlalchemy.dialects.postgresql import dialect

from app.dao.directory_dao import page
from app.schemas.directory import Filters


def statement(after=None, q="", offset=None):
    # Capture the SQLAlchemy statement before binding synthetic constants.
    session = Mock()
    page(session, Filters(q=q), after)
    query = session.execute.call_args.args[0]
    if offset is not None:
        query = query.offset(offset)
    return str(
        query.compile(
            dialect=dialect(paramstyle="named"), compile_kwargs={"literal_binds": True}
        )
    )


def benchmark(db):
    if not db.info.dbname.startswith("cp27_"):
        raise ValueError("Use an isolated checkpoint database")
    report = {"postgres": db.execute("SHOW server_version").fetchone()[0], "cases": {}}

    def measure(name, query):
        runs = [
            db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query).fetchone()[
                0
            ][0]
            for _ in range(5)
        ]
        median = sorted(runs, key=lambda r: r["Execution Time"])[2]
        report["cases"][name] = {
            "sql": query,
            "times_ms": [r["Execution Time"] for r in runs],
            "median": median,
        }
        print(name, median["Execution Time"], "ms")

    def populate(start, end):
        db.execute(
            """INSERT INTO accounts(id,subject,created_at)
        SELECT md5(i::text)::uuid,'bench_'||i,timestamptz '2025-01-01 00:00Z'+(i/5)*interval '1 second'
        FROM generate_series(%s::integer,%s::integer) i""",
            (start, end),
        )
        db.execute(
            """INSERT INTO profiles(account_id,username,display_name)
        SELECT md5(i::text)::uuid,'member_'||i,'Member '||i
        FROM generate_series(%s::integer,%s::integer) i WHERE i%%5<>0""",
            (start, end),
        )
        db.execute("ANALYZE accounts, profiles")

    db.execute("TRUNCATE profiles,account_roles,admin_grants,accounts")
    populate(1, 10)
    exact = "SELECT account_id FROM profiles WHERE username='member_7'"
    measure("tiny_exact", exact)
    measure("tiny_page", statement())
    populate(11, 50000)
    measure("large_exact", exact)
    measure("first_page", statement())
    boundary = db.execute(
        "SELECT created_at,id FROM accounts ORDER BY created_at DESC,id DESC OFFSET 39999 LIMIT 1"
    ).fetchone()
    cursor = statement(after=boundary)
    offset = statement(offset=40000)
    assert db.execute(cursor).fetchall() == db.execute(offset).fetchall()
    measure("cursor", cursor)
    measure("offset", offset)
    measure("contains", statement(q="49999"))
    measure("broad", "SELECT id FROM accounts WHERE status='active'")
    Path(os.getenv("CI_PLAN_OUTPUT", "../QUERY_PLANS.json")).write_text(
        json.dumps(report, indent=2) + "\n"
    )
