"""Exercise a real pg_dump and pg_restore with a synthetic member and picture."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from .admin_release import STAFF, WEB, session
from .picture_e2e import PHOTO, PROFILE, read, sample, upload
from .run import api, database, fixture_owner, issuer


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with (
        database() as url,
        issuer() as (iss, key),
        tempfile.TemporaryDirectory() as tmp,
    ):
        tmp = Path(tmp)
        env = dict(
            os.environ,
            APP_ENV="test",
            DATABASE_URL=url,
            CLERK_ISSUER=iss,
            CLERK_AUDIENCE="",
            WEB_ORIGIN=WEB,
            ADMIN_ORIGIN=STAFF,
            PICTURE_STORAGE="local",
            PICTURE_ROOT=str(tmp / "source"),
        )
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )

        def command(*args, fail=False):
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "app.recovery",
                    "--key",
                    tmp / "keys" / "local.key",
                    *args,
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=90,
            )
            if fail:
                assert result.returncode != 0
                return
            assert not result.returncode, result.stderr
            return json.loads(result.stdout)

        command("init-key")
        owner = session(iss, key, "owner", WEB)
        other = session(iss, key, "other", WEB)
        staff = session(iss, key, "owner", STAFF)
        with (
            api(env) as base,
            httpx.Client(base_url=base, trust_env=False, timeout=20) as c,
        ):
            for name, h in (("owner", owner), ("other", other)):
                c.put("/v1/me", headers=h).raise_for_status()
                c.post(
                    PROFILE,
                    headers=h,
                    json={"username": name, "display_name": name.title()},
                ).raise_for_status()
            fixture_owner(env, "owner")
            c.get("/v1/admin/users", headers=staff).raise_for_status()
            upload(c, owner, 1, sample(False)).raise_for_status()
            original = read(c, owner)
            backup = command("backup", tmp / "archives")
            assert backup["pictures"] == 1
            path = Path(backup["file"])
            # The only source edits in this exercise are on the disposable test account.
            c.delete(PHOTO + "?version=2", headers=owner).raise_for_status()
            assert c.get(PHOTO, headers=owner).status_code == 404
        subprocess.run(
            [sys.executable, "-m", "app.workers.media_cleanup", "--once"],
            env=env,
            check=True,
        )
        assert not list((tmp / "source" / "avatars").glob("*.webp"))
        damaged = tmp / path.name
        damaged.write_bytes(path.read_bytes()[:-16])
        command("verify", damaged, fail=True)
        print("Rejected a truncated archive. Source picture removed in test database.")
        started = time.monotonic()
        restored = command("restore", path, "--under", tmp / "restored")
        target = restored["database"]
        assert target.startswith("recovery_") and target != make_url(url).database
        try:
            isolated = dict(
                env,
                DATABASE_URL=str(make_url(url).set(database=target)),
                PICTURE_ROOT=restored["picture_root"],
            )
            with (
                api(isolated) as base,
                httpx.Client(base_url=base, trust_env=False) as c,
            ):
                assert read(c, owner) == original
                assert c.get(PHOTO, headers=other).status_code == 404
                assert c.get(PHOTO).status_code == 401
                assert c.get("/v1/admin/me", headers=staff).status_code == 200
                assert c.get("/v1/admin/audit", headers=staff).status_code == 200
                print(
                    "Restored exact WebP, isolation, Owner and audit API in",
                    round(time.monotonic() - started, 3),
                    "seconds.",
                )
            with api(env) as base, httpx.Client(base_url=base, trust_env=False) as c:
                assert c.get(PHOTO, headers=owner).status_code == 404
            print("Original test database stayed unchanged by restore.")
        finally:
            with psycopg.connect(
                host=os.environ["SOCK"],
                port=5432,
                user="postgres",
                dbname="postgres",
                autocommit=True,
            ) as root:
                root.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(target)
                    )
                )


if __name__ == "__main__":
    main()
