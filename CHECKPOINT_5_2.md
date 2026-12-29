# 5.2 · Shared rate limits and API security

## 1. What problem are we solving?

Suppose Shivang clicks Upload six times in a second. One API process receives three requests and another receives three. When each process keeps a private counter, both see fewer than five. With one shared budget, only five requests reach picture validation. A different member has their own account budget. Both members may also share an IP budget on the same Wi-Fi.

**Rate limiting** decides how often a caller can use an operation. **Redis** is a fast shared data store. PostgreSQL continues to hold profiles, permissions and audit records. Redis holds temporary request counters.

| Algorithm | Example with five requests | Trade-off |
|---|---|---|
| Fixed window | At 10:01 the counter resets. Five requests at 10:00:59 and five more at 10:01:00 can pass. | Simple, but allows boundary bursts. |
| Sliding window log | Count requests in the previous 60 seconds. A sixth waits for the earliest request to age out. | Strict rolling cap, with a timestamp per admitted request. |
| Token bucket | Start with five tokens. Spend one per request. Earn one every 12 seconds, up to five. | Smooth refill, short bursts, constant storage per bucket. |

We use token buckets. Five immediate requests followed by another 12 seconds later are valid. A strict rolling minute limit would still reject the sixth.

## 2. Follow a request

~~~text
Browser
  |
  v
Request ID and CORS
  |
  +-- Trusted IP budget in Redis ---- empty -> 429 + Retry-After
  |
  +-- Size and read deadline -------- excess -> 413 or 408
  |
  +-- Clerk JWT verification -------- invalid -> 401
  |
  +-- Subject + operation in Redis -- empty -> 429 + Retry-After
  |
  v
Existing account, role, MFA and ownership checks
  |
  v
Service -> DAO -> PostgreSQL / private pictures
~~~

A browser preflight is handled by CORS. GET /healthz stays available during a Redis outage. The picture PUT checks its account budget before streaming multipart data. A rejected request may still spend an IP token. A verified request that later fails validation or authorization may also spend an account token. A token grants permission to attempt an operation, never permission to see data.

## 3. Read the files in execution order

1. [requirements.in](api/requirements.in) and [requirements.txt](api/requirements.txt) add the Python Redis client. The Redis server is a separate process. [The settings template](api/.env.example) shows the local URL.
2. [config.py](api/app/core/config.py) accepts loopback Redis for local and test use. Staging and production require a rediss URL with credentials and a separately approved redis entry in [targets.json](api/app/core/targets.json), formatted as host:port. Use different servers and credentials for each environment.
3. [main.py](api/app/main.py) installs the traffic guard inside CORS, registers the error handler and disables public API docs on hosted deployments. [request_context.py](api/app/core/request_context.py) adds no-store, nosniff, frame denial, referrer policy and HSTS on HTTPS responses.
4. [traffic.py](api/app/core/traffic.py) uses the ASGI peer address. It checks the IP budget before parsing JSON or verifying a JWT. It counts actual chunks, even without Content-Length. Ordinary requests allow 32 KiB and 10 seconds to receive the body. [pictures.py](api/app/routes/v1/pictures.py) retains the existing multipart limit of 5 MiB plus 64 KiB of form overhead and a 20-second read deadline.
5. [auth.py](api/app/dependencies/auth.py) verifies the signed token and passes its sub to the account limiter. The member and staff origin checks still run separately. The old username limiter was removed. [Profile routes](api/app/routes/v1/profiles.py) and [picture dependencies](api/app/dependencies/pictures.py) no longer charge twice.
6. [limits.py](api/app/core/limits.py) picks a group using the HTTP method and matched route template. Changing a username, target account, session or query string does not create another allowance for the same subject. Redis keys contain a digest instead of raw identifiers. Hosted replicas must share the same audit cursor secret, used here with a separate rate-limit prefix. Local digests without a secret are predictable.
7. [bucket.lua](api/app/core/bucket.lua) runs in Redis. Each bucket stores credit and a timestamp. Redis reads the time, refills credit, spends one token if available and sets expiry as one atomic operation. Two replicas cannot spend the same final token. Each token costs 60,000 units. At five tokens per minute the bucket earns five units per millisecond. An idle bucket expires after 60 seconds, when it would be full anyway.

## 4. Initial budgets

Capacity and sustained refill per minute have the same numeric value for each group. Tune these starting points with real usage measurements.

| Budget | Capacity | Refill per minute |
|---|---:|---:|
| All guarded requests per IP | 300 | 300 |
| Member reads including pictures | 120 | 120 |
| Account provisioning and profile writes | 20 | 20 |
| Username availability checks | 30 | 30 |
| Picture upload, replacement and deletion combined | 5 | 5 |
| Staff reads | 60 | 60 |
| Staff changes including moderation | 10 | 10 |

A 429 carries a Retry-After delay in whole seconds and an X-Request-ID. A Redis failure returns a redacted 503 with a two-second retry hint. Redis connections and commands have 400 ms socket timeouts and no automatic client retries. Inspect current state after an ambiguous write failure. A 503 alone cannot confirm whether a change committed. Never automatically replay a staff action after a transport failure.

## 5. Run and verify locally

Install a Redis server with Lua support. On macOS with Homebrew, use brew install redis if needed. Follow [the README](README.md#api) to start loopback Redis and the API. The local Redis process is temporary. Restarting an empty Redis resets budgets. Keep the chosen port exclusive to this application. Use separate test infrastructure for parallel CI jobs.

From api, activate the Python environment. With the existing disposable PostgreSQL socket configured in SOCK and redis-server on PATH, run:

~~~sh
python -m checks.traffic
python -m checks.admin_release
python -m checks.run
~~~

- [checks/traffic.py](api/checks/traffic.py) starts two API processes, a disposable database, a local token issuer and a private test Redis process. Twenty concurrent requests use an intentionally unsupported upload format. Five reached validation (415) and 15 were throttled (429). Bob retained a separate budget. After 12 seconds one additional request reached validation. Stopping only the test Redis yielded 503 on both replicas. Restarting it restored both without restarting FastAPI.
- [tests/test_traffic.py](api/tests/test_traffic.py) covers concurrency, expiry settings, IP identity, staff action grouping, sanitized failures, transport and body limits. The test fixture in [conftest.py](api/tests/conftest.py) isolates each test's counters. Profile and picture tests exercise the shared policies. The [admin rehearsal](api/checks/admin_release.py) waits once after an explicit 429 and confirms unchanged business data first.
- The backend suite passed 254 tests. The admin rehearsal, cross-client checks, upload lifecycle and cleanup recovery passed. The local smoke test returned 200 for health and 401 without a token.

## 6. Before hosting

Run direct local Uvicorn with --no-proxy-headers. Behind a TLS-terminating proxy, restrict ingress and configure Uvicorn to trust only verified proxy addresses. The proxy must sanitize forwarded client and scheme headers. Verify the actual peer addresses and HTTPS scheme in staging before rollout. Apply header, body, connection and timeout limits at ingress too. Application-level limits cannot stop network saturation. GET /healthz checks liveness only.

Use a private, authenticated, TLS-verified Redis service with enough memory and noeviction. Restrict access to the limiter key prefix and scripting commands it needs. Monitor memory, timeouts and 429/503 rates. A Redis outage deliberately blocks protected traffic. A cold restart can refill all buckets. Rehearse failover before accepting production traffic.

For offline secret review, run detect-secrets 1.5.0 in an isolated tooling environment from each repository. Include tracked and new non-ignored files. Review flagged examples and fixtures before pushing. Do not upload scan reports or environment files.

~~~sh
git ls-files -co --exclude-standard -z | xargs -0 detect-secrets scan --no-verify --all-files
~~~

References include [Redis script atomicity](https://redis.io/docs/latest/develop/programmability/eval-intro/), [Uvicorn proxy settings](https://www.uvicorn.org/settings/) and [OWASP REST API guidance](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html).
