"""Independent readiness probe. No tokens, redirects, client cookies or body logging."""

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def probe(origin):
    try:
        response = httpx.get(
            origin + "/readyz", timeout=5, follow_redirects=False, trust_env=False
        )
        if response.status_code == 200:
            data = response.json()
            return isinstance(data, dict) and data.get("ready") is True
    except (httpx.HTTPError, ValueError):
        pass
    return False


def check(origin):
    healthy = probe(origin)
    print(
        json.dumps({"event": "readiness", "state": "ok" if healthy else "alert"}),
        flush=True,
    )
    return 0 if healthy else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["staging", "production"])
    stage = parser.parse_args().stage
    targets = Path(__file__).resolve().parents[2] / "web/targets.json"
    origin = json.loads(targets.read_text())[stage].get("api", "")
    url = urlsplit(origin)
    if not url.hostname or origin != "https://" + url.hostname:
        sys.exit("Missing approved HTTPS API origin")
    sys.exit(check(origin))
