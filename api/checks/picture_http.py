"""Exercise the owner routes, an API restart and a real cleanup process locally."""

import os
import subprocess
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path

import httpx
import jwt
from PIL import Image

from .run import api, database, issuer


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with (
        database() as url,
        issuer() as (iss, key),
        tempfile.TemporaryDirectory() as root,
    ):
        origin = "http://localhost:3000"
        env = dict(
            os.environ,
            DATABASE_URL=url,
            CLERK_ISSUER=iss,
            WEB_ORIGIN=origin,
            APP_ENV="test",
            ADMIN_ORIGIN=origin,
            CLERK_AUDIENCE="",
            PICTURE_STORAGE="local",
            PICTURE_ROOT=root,
        )
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )
        now = int(time.time())
        token = jwt.encode(
            dict(
                iss=iss,
                sub="picture_fixture",
                azp=origin,
                sid="sess_fixture",
                iat=now,
                nbf=now,
                exp=now + 180,
            ),
            key,
            algorithm="RS256",
            headers={"kid": "local"},
        )
        headers = {"Authorization": "Bearer " + token}
        path = "/v1/me/profile/picture"

        def put(client, version, color):
            buf = BytesIO()
            Image.new("RGB", (750, 512), color).save(buf, format="JPEG")
            res = client.put(
                path,
                data={"version": str(version)},
                files={"file": ("avatar.jpg", buf.getvalue(), "image/jpeg")},
            )
            assert res.status_code == 200 and res.json()["version"] == version + 1

        with (
            api(env) as base,
            httpx.Client(base_url=base, headers=headers, timeout=20) as client,
        ):
            client.put("/v1/me").raise_for_status()
            client.post(
                "/v1/me/profile",
                json={"username": "picture_test", "display_name": "Fixture"},
            ).raise_for_status()
            put(client, 1, "red")
            old = client.get(path).raise_for_status().content
        with (
            api(env) as base,
            httpx.Client(base_url=base, headers=headers, timeout=20) as client,
        ):
            assert client.get(path).raise_for_status().content == old
            put(client, 2, "blue")
            assert client.get(path).raise_for_status().content != old
            assert (
                not client.delete(path + "?version=3")
                .raise_for_status()
                .json()["has_picture"]
            )
            assert client.get(path).status_code == 404

        def remaining():
            return len(list(Path(root).glob("avatars/*.webp")))

        assert remaining() == 2
        proc = subprocess.Popen(
            [sys.executable, "-m", "app.workers.media_cleanup"], env=env
        )
        try:
            for _ in range(100):
                if not remaining():
                    break
                time.sleep(0.1)
            assert remaining() == 0 and proc.poll() is None
        finally:
            proc.terminate()
            proc.wait(timeout=10)
        result = subprocess.check_output(
            [sys.executable, "-m", "app.workers.media_cleanup", "--once"],
            env=env,
            text=True,
        )
        assert result.strip() == "idle"
        print(
            "Passed HTTP upload, restart, read, replacement, deletion and worker drain"
        )


if __name__ == "__main__":
    main()
