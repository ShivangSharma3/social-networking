"""Run the actual React account components with a local session provider in Chrome."""

import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

from .picture_e2e import sample, sessions, worker
from .run import api, database, issuer


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b'<div id="root"></div>')


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    with (
        database() as url,
        issuer() as (iss, key),
        tempfile.TemporaryDirectory() as tmp,
    ):
        server = HTTPServer(("127.0.0.1", 0), Fixture)
        origin = f"http://127.0.0.1:{server.server_port}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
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
        tokens = sessions(iss, key, origin)
        for name in ("alice", "bob"):
            (Path(tmp) / (name + ".jpg")).write_bytes(sample(name == "bob"))
        with api(env) as base, httpx.Client(base_url=base, trust_env=False) as client:
            for name in ("alice", "bob", "moderator"):
                headers = {"Authorization": "Bearer " + tokens[name]}
                client.put("/v1/me", headers=headers).raise_for_status()
                client.post(
                    "/v1/me/profile",
                    headers=headers,
                    json={"username": name, "display_name": name.title()},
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
            subprocess.run(
                ["node", "checks/picture_browser.cjs"],
                input=json.dumps(
                    dict(tokens=tokens, base=base, origin=origin, tmp=tmp)
                ),
                text=True,
                check=True,
                timeout=100,
            )
        server.shutdown()
        server.server_close()
        for _ in range(3):
            worker(env, "deleted")
        worker(env, "idle")
        assert not list((Path(tmp) / "avatars").iterdir())


if __name__ == "__main__":
    main()
