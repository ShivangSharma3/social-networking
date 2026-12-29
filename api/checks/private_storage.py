"""Local integration only. Disposable PostgreSQL, two Moto servers, a real worker."""

import logging
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import boto3
import httpx
import psycopg
from botocore.config import Config
from moto.server import ThreadedMotoServer
from psycopg import sql
from sqlalchemy.engine import make_url

from app.worker_privileges import verify

from .admin_release import STAFF, WEB, session
from .picture_e2e import PHOTO, PROFILE, read, sample, upload, worker
from .run import api, database, issuer

BUCKET = "private-picture-test"


@contextmanager
def emulator():
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    try:
        yield f"http://127.0.0.1:{server.get_host_and_port()[1]}"
    finally:
        server.stop()


@contextmanager
def login():
    role = "worker_" + uuid4().hex
    name = sql.Identifier(role)
    with psycopg.connect(
        host=str(Path(os.environ["SOCK"]).resolve(strict=True)),
        port=5432,
        user="postgres",
        dbname="postgres",
        autocommit=True,
    ) as root:
        root.execute(sql.SQL("CREATE ROLE {} LOGIN").format(name))
        try:
            yield role
        finally:
            root.execute(sql.SQL("DROP ROLE {}").format(name))


def setup_worker(env, role):
    for cmd in (["alembic", "upgrade", "head"], ["app.worker_privileges", role]):
        subprocess.run([sys.executable, "-m", *cmd], env=env, check=True)
    url = make_url(env["DATABASE_URL"]).set(username=role)
    with psycopg.connect(str(url.set(drivername="postgresql")), autocommit=True) as db:
        verify(db, role)
        for query in (
            "SELECT bio FROM profiles",
            "SELECT account_id FROM media_jobs",
            "UPDATE profiles SET avatar_key=NULL WHERE false",
            "SELECT * FROM admin_events",
            "INSERT INTO media_jobs DEFAULT VALUES",
        ):
            try:
                db.execute(query)
            except psycopg.errors.InsufficientPrivilege:
                continue
            raise AssertionError("Worker has excessive privileges")
    print(
        "Restricted login denied profile edits, bio and audit reads, and job insertion."
    )
    return dict(
        APP_ENV="test",
        DATABASE_URL=str(url),
        PICTURE_STORAGE="emulator",
        PICTURE_ENDPOINT=env["PICTURE_ENDPOINT"],
    )


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with (
        login() as role,
        database() as url,
        issuer() as (iss, key),
        emulator() as endpoint,
    ):
        env = dict(
            os.environ,
            APP_ENV="test",
            DATABASE_URL=url,
            CLERK_ISSUER=iss,
            CLERK_AUDIENCE="",
            WEB_ORIGIN=WEB,
            ADMIN_ORIGIN=STAFF,
            PICTURE_STORAGE="emulator",
            PICTURE_ENDPOINT=endpoint,
        )
        cleanup = setup_worker(env, role)
        s3 = boto3.client(
            "s3",
            region_name="us-east-1",
            endpoint_url=endpoint,
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
            config=Config(proxies={}, signature_version="s3v4"),
        )
        s3.create_bucket(Bucket=BUCKET)

        def keys():
            return {
                o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", [])
            }

        h = session(iss, key, "owner", WEB)
        with api(env) as base, httpx.Client(base_url=base, trust_env=False) as c:
            c.put("/v1/me", headers=h).raise_for_status()
            c.post(
                PROFILE,
                headers=h,
                json={"username": "owner53", "display_name": "Fixture"},
            ).raise_for_status()
            upload(c, h, 1, sample(False)).raise_for_status()
            before = read(c, h)
            (old,) = keys()
            assert c.get(PHOTO).status_code == 401
            assert c.get(f"{endpoint}/{BUCKET}/{old}").status_code == 403
        with (
            api(env) as base,
            httpx.Client(base_url=base, trust_env=False, timeout=20) as c,
        ):
            assert read(c, h) == before
            upload(c, h, 2, sample(True)).raise_for_status()
            (current,) = keys() - {old}
            after = read(c, h)
            assert after != before
            print(
                "Anonymous GET denied. Owner read survived API restart and replacement."
            )
            # Attempt deletion against an unavailable local endpoint. The job must survive.
            with emulator() as offline:
                pass
            failure = subprocess.run(
                [sys.executable, "-m", "app.workers.media_cleanup", "--once"],
                env=dict(cleanup, PICTURE_ENDPOINT=offline),
                capture_output=True,
                text=True,
                timeout=20,
            )
            assert failure.returncode == 1 and failure.stdout.strip() == "retry", (
                failure.stderr
            )
            assert keys() == {current, old}
            proc = subprocess.Popen(
                [sys.executable, "-m", "app.workers.media_cleanup"], env=cleanup
            )
            try:
                for _ in range(160):
                    if keys() == {current} or proc.poll() is not None:
                        break
                    time.sleep(0.1)
                assert proc.poll() is None and keys() == {current}
                assert read(c, h) == after
            finally:
                proc.terminate()
                proc.wait(timeout=10)
            print(
                "Restarted worker retried the old key. Active WebP remained readable."
            )
            c.delete(PHOTO + "?version=3", headers=h).raise_for_status()
            assert c.get(PHOTO, headers=h).status_code == 404
        worker(cleanup, "deleted")
        worker(cleanup, "idle")
        assert not keys()
        s3.delete_bucket(Bucket=BUCKET)
        print(
            "API stopped. Worker completed final deletion and found no outstanding work."
        )


if __name__ == "__main__":
    main()
