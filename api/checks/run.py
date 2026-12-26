"""Run from api with python -m checks.run on a local PostgreSQL socket."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

import jwt
import psycopg
from cryptography.hazmat.primitives.asymmetric import rsa
from psycopg import sql
from sqlalchemy.engine import URL

from .plans import benchmark


@contextmanager
def database():
    path = Path(os.environ["SOCK"]).resolve(strict=True)
    if not (path / ".s.PGSQL.5432").is_socket():
        raise ValueError("Expected local PostgreSQL socket")
    name = "cp27_" + uuid.uuid4().hex
    with psycopg.connect(
        host=str(path), port=5432, user="postgres", dbname="postgres", autocommit=True
    ) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} OWNER network_local").format(
                sql.Identifier(name)
            )
        )
        try:
            url = URL.create(
                "postgresql+psycopg",
                username="network_local",
                database=name,
                query={"host": str(path), "port": "5432"},
            )
            yield str(url)
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )
            print("Removed disposable database")


@contextmanager
def issuer():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/.well-known/jwks.json":
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps({"keys": [dict(public, kid="local", alg="RS256")]}).encode()
            )

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", key
        finally:
            server.shutdown()


@contextmanager
def api(env):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        fd = listener.fileno()
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--fd",
                str(fd),
                "--no-access-log",
                "--log-level",
                "warning",
            ],
            pass_fds=(fd,),
            env=env,
        )
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("API stopped")
                try:
                    with urlopen(base + "/healthz", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("API unavailable")
            yield base
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with (
        database() as url,
        issuer() as (iss, key),
        tempfile.TemporaryDirectory() as clients,
    ):
        origin = "http://localhost:3000"
        env = dict(
            os.environ,
            DATABASE_URL=url,
            TEST_DATABASE_URL=url,
            CLERK_ISSUER=iss,
            WEB_ORIGIN=origin,
            CLERK_AUDIENCE="",
        )

        def run(*args):
            subprocess.run([sys.executable, "-m", *args], env=env, check=True)

        run("alembic", "upgrade", "head")
        run("alembic", "check")
        subprocess.run(
            [
                "node_modules/.bin/tsc",
                "--ignoreConfig",
                "--types",
                "node",
                "--target",
                "ES2022",
                "--module",
                "commonjs",
                "--skipLibCheck",
                "--outDir",
                clients,
                "app/profile/api.ts",
                "app/admin/client.ts",
            ],
            cwd="../web",
            check=True,
        )

        def token(subject="user_a", age=1, expired=False):
            now = int(time.time())
            claims = dict(
                iss=iss,
                azp=origin,
                sub=subject,
                iat=now - 60,
                nbf=now - 60,
                exp=now + (-10 if expired else 180),
                sid="sess_" + subject,
                fva=[1, age],
            )
            return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "local"})

        def check(base, phase):
            js = dict(
                env,
                CLIENTS=clients,
                NEXT_PUBLIC_API_URL=base,
                A_TOKEN=token(),
                B_TOKEN=token("user_b"),
                STALE_TOKEN=token(age=30),
                EXPIRED_TOKEN=token(expired=True),
            )
            subprocess.run(["node", "checks/clients.cjs", phase], env=js, check=True)

        with api(env) as base:
            check(base, "create")
        run("app.operator_cli", "grant", "user_a")
        with api(env) as base:
            check(base, "restart")
            run("app.operator_cli", "revoke", "user_a")
            check(base, "revoked")
        with psycopg.connect(url.replace("+psycopg", "")) as db:
            events = dict(
                db.execute(
                    "SELECT event,count(*) FROM admin_events WHERE event LIKE 'directory.%' GROUP BY event"
                ).fetchall()
            )
            assert events == {
                "directory.list.denied": 4,
                "directory.list.allowed": 2,
                "directory.search.allowed": 1,
                "directory.stats.allowed": 1,
                "directory.detail.allowed": 1,
            }, events
            print("Verified audit events", events)
            benchmark(db)
            db.rollback()
        run("pytest", "-q")


if __name__ == "__main__":
    main()
