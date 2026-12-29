#!/usr/bin/env bash
# Each run owns a temporary cluster, Unix socket and loopback Redis instance.
set -euo pipefail
cd "$(dirname "$0")/../api"
bin="${PG_SERVER_BIN:-$(pg_config --bindir)}"
tmp="$(mktemp -d /tmp/network-ci.XXXXXXXX)"
export SOCK="$tmp/socket" APP_ENV=test
export REDIS_URL=redis://127.0.0.1:16379
cleanup() {
  if [[ -n "${redis_pid:-}" ]]; then
    kill "$redis_pid" 2>/dev/null || true
    wait "$redis_pid" || true
  fi
  if [[ -f "$tmp/data/postmaster.pid" ]]; then
    "$bin/pg_ctl" -D "$tmp/data" -m fast -w stop
  fi
  rm -rf "$tmp"
}
trap cleanup EXIT
mkdir "$SOCK"
"$bin/initdb" -D "$tmp/data" -U postgres -A trust --no-locale -E UTF8 > /dev/null
"$bin/pg_ctl" -D "$tmp/data" -l "$tmp/server.log" -o "-h '' -k $SOCK -p 5432" -w start
redis-server --bind 127.0.0.1 --port 16379 --appendonly no --save '' --dir "$tmp" >"$tmp/redis.log" &
redis_pid=$!
python - <<'PY'
import os
import psycopg
from redis import Redis
with psycopg.connect(host=os.environ["SOCK"],user="postgres",dbname="postgres",port=5432) as db:
    db.execute("CREATE ROLE network_local LOGIN")
with Redis.from_url(os.environ["REDIS_URL"]) as cache:
    if not cache.ping():
        raise RuntimeError("Redis unavailable")
PY
kill -0 "$redis_pid"
ruff check app tests checks
python -m pip check
python -m checks.ci
python -m checks.admin_release
python -m checks.traffic
python -m checks.private_storage
python -m checks.recovery
if [[ "${1:-}" == "--integration" ]]; then
  CI_PLAN_OUTPUT="$tmp/plans.json" python -m checks.run
fi
