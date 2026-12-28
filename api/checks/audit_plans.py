"""Measure the history view on synthetic events in a disposable database."""

import os
import subprocess
import sys

import psycopg

from checks.run import database


def main():
    with database() as url:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            env=dict(os.environ, DATABASE_URL=url),
            check=True,
        )
        with psycopg.connect(url.replace("+psycopg", "")) as db:
            db.execute("""INSERT INTO admin_events
             (id,subject,event,created_at,actor_account_id,target_id,request_id,action,outcome)
             SELECT gen_random_uuid(),'fixture','directory.detail.allowed',
             now()-i*interval '10 seconds',md5((i%20)::text)::uuid,
             md5((i%1000)::text)::uuid,gen_random_uuid(),CASE WHEN i%10000=0 THEN 'admin.me' ELSE 'directory.detail' END,'allowed'
             FROM generate_series(1,100000) i""")
            db.execute("ANALYZE admin_events")
            stamp, uid, target, trace = db.execute(
                "SELECT created_at,id,target_id,request_id FROM audit_history ORDER BY created_at DESC,id DESC OFFSET 50000 LIMIT 1"
            ).fetchone()
            for label, clause, params in [
                ("first", "true", ()),
                ("cursor", "(created_at,id)<(%s,%s)", (stamp, uid)),
                ("target", "target_id=%s", (target,)),
                ("trace", "request_id=%s", (trace,)),
                ("rare action", "action=%s", ("admin.me",)),
            ]:
                plan = db.execute(
                    """EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON)
                SELECT id,created_at,actor_account_id,target_id,request_id,action,outcome,legacy_event,read_event_id FROM audit_history
                WHERE created_at>=now()-interval '31 days' AND created_at<now() AND """
                    + clause
                    + " ORDER BY created_at DESC,id DESC LIMIT 21",
                    params,
                ).fetchone()[0][0]

                def nodes(p):
                    yield p.get("Index Name", p["Node Type"])
                    for child in p.get("Plans", []):
                        yield from nodes(child)

                print(label, plan["Execution Time"], "ms", *nodes(plan["Plan"]))


if __name__ == "__main__":
    main()
