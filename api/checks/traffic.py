"""Two API replicas, one disposable Redis. No external account or production traffic."""

import os
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
from redis import Redis, RedisError

from .admin_release import STAFF, WEB, session
from .readiness import check
from .run import api, database, issuer


@contextmanager
def temporary_redis(port):
    with tempfile.TemporaryDirectory() as folder:
        proc = subprocess.Popen(
            [
                "redis-server",
                "--bind",
                "127.0.0.1",
                "--port",
                str(port),
                "--save",
                "",
                "--appendonly",
                "no",
                "--dir",
                folder,
            ],
            stdout=subprocess.DEVNULL,
        )
        try:
            with Redis(host="127.0.0.1", port=port, socket_timeout=0.5) as client:
                for _ in range(100):
                    if proc.poll() is not None:
                        raise RuntimeError("Disposable Redis stopped")
                    try:
                        if client.info("server")["process_id"] == proc.pid:
                            break
                    except RedisError:
                        pass
                    time.sleep(0.05)
                else:
                    raise RuntimeError("Redis startup timeout")
                yield client
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with database() as url, issuer() as (iss, key):
        env = dict(
            os.environ,
            APP_ENV="test",
            DATABASE_URL=url,
            REDIS_URL=f"redis://127.0.0.1:{port}",
            WEB_ORIGIN=WEB,
            ADMIN_ORIGIN=STAFF,
            CLERK_ISSUER=iss,
            CLERK_AUDIENCE="",
        )
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )
        a = session(iss, key, "alice", WEB)
        b = session(iss, key, "bob", WEB)
        with (
            api(env) as first,
            api(env) as second,
            httpx.Client(trust_env=False) as client,
        ):
            bases = (first, second)

            # Valid identity, intentionally unsupported content type, no storage or DB writes.
            def attempt(index, headers=a):
                return client.put(
                    bases[index % 2] + "/v1/me/profile/picture",
                    json={},
                    headers=headers,
                )

            with temporary_redis(port) as store:
                assert check(first) == 0
                for name, headers in (("alice", a), ("bob", b)):
                    client.put(first + "/v1/me", headers=headers).raise_for_status()
                    client.post(
                        first + "/v1/me/profile",
                        headers=headers,
                        json={"username": name, "display_name": name.title()},
                    ).raise_for_status()
                with ThreadPoolExecutor(12) as pool:
                    burst = list(pool.map(attempt, range(20)))
                codes = [r.status_code for r in burst]
                assert codes.count(415) == 5 and codes.count(429) == 15, codes
                assert attempt(0, b).status_code == 415
                for i in range(2):
                    response = attempt(i)
                    assert response.status_code == 429
                    delay = int(response.headers["retry-after"])
                    assert 1 <= delay <= 12
                assert all(0 < store.ttl(k) <= 60 for k in store.scan_iter())
                print(
                    "Two replicas admitted 5 of 20 to validation, throttled 15, isolated Bob."
                )
                time.sleep(delay + 0.1)
                assert attempt(1).status_code == 415
                assert attempt(0).status_code == 429
                print("One token refilled after Retry-After, shared by both replicas.")
            assert check(first) == 1
            for base in bases:
                result = client.get(base + "/v1/me", headers=a)
                assert (
                    result.status_code == 503 and result.headers["retry-after"] == "2"
                )
                assert client.get(base + "/healthz").status_code == 200
            with temporary_redis(port):
                assert check(first) == 0
                assert all(attempt(i).status_code == 415 for i in range(2))
            print("Both replicas failed closed and recovered without an API restart.")


if __name__ == "__main__":
    main()
