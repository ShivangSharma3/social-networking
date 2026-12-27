"""Local-only end-to-end rehearsal. Run with SOCK set to the test PostgreSQL socket."""

import json
import os
import random
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from math import ceil
from pathlib import Path
from statistics import median

import httpx
import jwt
import sqlalchemy as sa
from PIL import Image, ImageDraw

from .run import api, database, issuer

PROFILE = "/v1/me/profile"
PHOTO = PROFILE + "/picture"


def sample(detail):
    rng = random.Random(38)
    if detail:
        image = Image.frombytes("RGB", (1200, 900), rng.randbytes(1200 * 900 * 3))
    else:
        image = Image.new("RGB", (1200, 900), "#284c61")
        canvas = ImageDraw.Draw(image)
        for _ in range(160):
            x, y = rng.randrange(1200), rng.randrange(900)
            canvas.ellipse((x, y, x + 140, y + 140), fill=tuple(rng.randbytes(3)))
    buf = BytesIO()
    image.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def sessions(iss, key, origin):
    now = int(time.time())

    def sign(name, age):
        claims = dict(
            iss=iss,
            iat=now,
            nbf=now,
            exp=now + 300,
            azp=origin,
            sub=name,
            sid="session_" + name,
            fva=[1, age],
        )
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "local"})

    return {name: sign(name, 1) for name in ("alice", "bob", "moderator")} | {
        "stale": sign("moderator", 16)
    }


def upload(client, headers, version, data, path=PHOTO):
    return client.put(
        path,
        headers=headers,
        data={"version": str(version)},
        files={"file": ("input.jpg", data, "image/jpeg")},
    )


def read(client, headers, path=PHOTO):
    response = client.get(path, headers=headers).raise_for_status()
    assert response.headers["content-type"] == "image/webp"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    return response.content


def benchmark(client, pairs, parallel):
    def one(i):
        headers, expected = pairs[i % len(pairs)]
        start = time.perf_counter()
        actual = read(client, headers)
        elapsed = (time.perf_counter() - start) * 1000
        assert actual == expected
        return elapsed

    with ThreadPoolExecutor(parallel) as pool:
        list(pool.map(one, range(10)))
        start = time.perf_counter()
        timings = sorted(pool.map(one, range(100)))
        total = time.perf_counter() - start
    return dict(
        concurrency=parallel,
        reads=len(timings),
        p50_ms=round(median(timings), 2),
        p95_ms=round(timings[ceil(0.95 * len(timings)) - 1], 2),
        reads_per_second=round(len(timings) / total, 1),
    )


def worker(env, expected):
    result = subprocess.check_output(
        [sys.executable, "-m", "app.workers.media_cleanup", "--once"],
        env=env,
        text=True,
        timeout=20,
    )
    assert result.strip() == expected, result


def advance(engine, state):
    # Only the disposable DB. Make a single job due instead of waiting minutes.
    with engine.begin() as conn:
        changed = conn.execute(
            sa.text(
                "UPDATE media_jobs SET available_at=clock_timestamp()-interval '1 second' WHERE state=:state"
            ),
            {"state": state},
        )
        assert changed.rowcount == 1


def recover(env, engine, root):
    # Exit a real worker at the boundary between unlink and its acknowledgement.
    crash = """
import os
from app.storage import build_store
from app.workers.media_cleanup import run_one
store=build_store()
delete=store.delete
def interrupt(key):
    delete(key)
    os._exit(38)
store.delete=interrupt
run_one(store)
"""
    result = subprocess.run([sys.executable, "-c", crash], env=env, timeout=20)
    assert result.returncode == 38
    assert len(list(root.glob("*.webp"))) == 1
    worker(env, "idle")
    advance(engine, "leased")
    worker(env, "deleted")
    worker(env, "idle")


def run(client, env, engine, root, tokens):
    headers = {k: {"Authorization": "Bearer " + v} for k, v in tokens.items()}
    a, b, admin = headers["alice"], headers["bob"], headers["moderator"]
    ids = {}
    for name in ("alice", "bob", "moderator"):
        h = headers[name]
        ids[name] = client.put("/v1/me", headers=h).raise_for_status().json()["id"]
        client.post(
            PROFILE, headers=h, json={"username": name, "display_name": name.title()}
        ).raise_for_status()
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from app.services.admin_service import change_admin;change_admin('moderator', True)",
        ],
        env=env,
        check=True,
    )
    first, second = sample(False), sample(True)
    assert upload(client, a, 1, first).status_code == 200
    alice = read(client, a)
    assert client.get(PHOTO).status_code == 401
    assert client.get(PHOTO, headers=b).status_code == 404
    assert client.get(PHOTO, headers=admin).status_code == 404
    alternate = PHOTO + "?account_id=" + ids["alice"]
    assert upload(client, b, 1, second, alternate).status_code == 422
    assert client.delete(alternate + "&version=2", headers=b).status_code == 422
    assert upload(client, b, 1, second).status_code == 200
    bob = read(client, b, alternate)
    assert bob != alice and read(client, a) == alice
    assert read(client, b) == bob
    for data in (alice, bob):
        with Image.open(BytesIO(data)) as im:
            assert im.format == "WEBP" and im.size == (512, 512)
    report = {
        "samples": [
            {"fixture": label, "jpeg_bytes": len(source), "webp_bytes": len(data)}
            for label, source, data in [
                ("circles", first, alice),
                ("noise", second, bob),
            ]
        ],
        "loopback": [benchmark(client, [(a, alice), (b, bob)], n) for n in (1, 4)],
    }

    # Fail both a write and a read using only this test's private files.
    root.chmod(0o500)
    try:
        assert upload(client, a, 2, second).status_code == 503
    finally:
        root.chmod(0o700)
    assert (
        read(client, a) == alice
        and client.get(PROFILE, headers=a).json()["version"] == 2
    )
    advance(engine, "reserved")
    worker(env, "deleted")
    original = next(p for p in root.glob("*.webp") if p.read_bytes() == alice)
    hidden = original.with_suffix(".offline")
    original.rename(hidden)
    try:
        failure = client.get(PHOTO, headers=a)
        assert failure.status_code == 503 and original.name not in failure.text
        assert read(client, b) == bob
    finally:
        hidden.rename(original)
    assert read(client, a) == alice
    path = f"/v1/admin/users/{ids['alice']}/picture/"
    assert client.get(path + "status", headers=admin).json() == {
        "has_picture": True,
        "version": 2,
    }
    body = {"version": 2, "reason": "Test report 38"}
    for denied in (b, headers["stale"]):
        assert (
            client.post(path + "removal", headers=denied, json=body).status_code == 403
        )
    assert read(client, a) == alice
    assert client.post(path + "removal", headers=admin, json=body).json() == {
        "has_picture": False,
        "version": 3,
    }
    assert client.get(PHOTO, headers=a).status_code == 404 and original.exists()
    recover(env, engine, root)
    assert read(client, b) == bob
    assert client.delete(PHOTO + "?version=2", headers=b).status_code == 200
    worker(env, "deleted")
    assert not list(root.iterdir())
    with engine.connect() as conn:
        assert conn.scalar(sa.text("SELECT count(*) FROM media_jobs")) == 0
        assert (
            conn.scalar(
                sa.text(
                    "SELECT count(*) FROM admin_events WHERE subject='moderator' AND event='picture.remove.allowed' AND target_id=:id AND reason='Test report 38'"
                ),
                {"id": ids["alice"]},
            )
            == 1
        )
    return report


def main():
    if not __debug__ or os.geteuid() == 0:
        raise RuntimeError("Run as an unprivileged user with assertions enabled")
    with (
        database() as url,
        issuer() as (iss, key),
        tempfile.TemporaryDirectory() as tmp,
    ):
        origin = "http://localhost:3000"
        env = dict(
            os.environ,
            DATABASE_URL=url,
            CLERK_ISSUER=iss,
            WEB_ORIGIN=origin,
            ADMIN_ORIGIN=origin,
            CLERK_AUDIENCE="",
            PICTURE_STORAGE="local",
            PICTURE_ROOT=tmp,
        )
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )
        engine = sa.create_engine(url)
        try:
            with (
                api(env) as base,
                httpx.Client(base_url=base, timeout=20, trust_env=False) as client,
            ):
                result = run(
                    client,
                    env,
                    engine,
                    Path(tmp) / "avatars",
                    sessions(iss, key, origin),
                )
        finally:
            engine.dispose()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
