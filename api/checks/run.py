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
                "--no-proxy-headers",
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


def fixture_owner(env, subject):
    """Bootstrap a disposable HTTP rehearsal through the same operator command."""
    with psycopg.connect(env["DATABASE_URL"].replace("+psycopg", "")) as db:
        assert db.info.dbname.startswith("cp27_")
        uid = db.execute(
            "SELECT id FROM accounts WHERE subject=%s", (subject,)
        ).fetchone()[0]
    args = [
        sys.executable,
        "-m",
        "app.role_cli",
        "--fresh",
        "--owner",
        str(uid),
        "--reason",
        "Isolated HTTP rehearsal",
        "--apply",
    ]
    subprocess.run(args, env=env, check=True)
    subprocess.run([*args, "--activate"], env=env, check=True)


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
            APP_ENV="test",
            ADMIN_ORIGIN=origin,
            CLERK_AUDIENCE="",
        )

        def run(*args):
            subprocess.run([sys.executable, "-m", *args], env=env, check=True)

        run("alembic", "upgrade", "head")
        run("alembic", "check")
        for folder, source in (
            ("profile", "app/profile/api.ts"),
            ("admin", "../../network-admin/app/admin/client.ts"),
        ):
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
                    str(Path(clients) / folder),
                    str(source),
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
        fixture_owner(env, "user_a")
        with api(env) as base:
            check(base, "restart")
            # Move ownership to B in the disposable database, then replay A's JWT.
            with psycopg.connect(url.replace("+psycopg", "")) as db:
                db.execute(
                    "INSERT INTO account_roles SELECT id,'owner' FROM accounts WHERE subject='user_b'"
                )
                db.execute(
                    "DELETE FROM account_roles WHERE account_id=(SELECT id FROM accounts WHERE subject='user_a')"
                )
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
        with database() as clean:
            env.update(DATABASE_URL=clean, TEST_DATABASE_URL=clean)
            run("alembic", "upgrade", "head")
            with psycopg.connect(clean.replace("+psycopg", "")) as db:
                benchmark(db)
                db.rollback()
            run("pytest", "-q")


if __name__ == "__main__":
    main()
