# 5.6 · Operating the social network

A member reports that pictures stopped updating. First check whether the API can serve requests. Then check whether the worker is keeping up. A web page can load while either of those services is in trouble.

```text
Vercel member site ──┐
                     ├──► Render API ──► Redis and PostgreSQL
Protected staff site ┘         │              │
                               ▼              ▼
                         Private bucket ◄── cleanup worker

External probe ──► /readyz          API and worker ──► operational logs
```

## 1. Follow a request

[request_context.py](api/app/core/request_context.py) measures the time until the response headers are ready. It links the response to a server-generated request ID. The HTTP event uses a route template and excludes query strings, user identities, tokens and bodies. Keep log access restricted and set retention before hosting.

[operations.py](api/app/core/operations.py) emits JSON in log messages. Search by event and request ID. The measurements below are initial thresholds to tune after collecting staging data.

| Signal | Meaning | First check |
|---|---|---|
| http latency_ms | Slow at 1,000 ms or more. Excludes streaming the remaining body | Compare routes and pool acquisition time |
| http error_rate | Fraction of 5xx responses in the last 100 application requests per process. Warning from 5% with at least 20 samples | Check readiness, dependency failures and recent releases |
| denied / throttled | 401 and 403 count as denied. 429 has its own flag | Check sign-in, origin, permission changes and traffic limits |
| db_pool acquire_ms | Warning at 250 ms. Includes waiting, opening a connection and testing it | Check active transactions, network and pool saturation |
| cleanup_queue | Alert at 300 seconds overdue or any failed job | Check the worker, database and bucket permissions |

[database.py](api/app/db/database.py) applies the timer to SQLAlchemy pool acquisition. A process restart clears the rolling HTTP window. For a fleet-wide rate, divide total 5xx events by total application events over the same interval. Exclude health probes. Avoid averaging per-process percentages.

## 2. Check picture cleanup

[media_dao.py](api/app/dao/media_dao.py) reads counts and oldest due time in one query using the database clock. A reservation or retry scheduled for later does not inflate the overdue time. [media_cleanup.py](api/app/workers/media_cleanup.py) reports at startup and roughly once per minute while its loop runs. The query needs no new grants. Failed jobs stay available for review.

A stopped worker cannot log its own failure. Configure a missing-heartbeat alert in the log service for three missed reports. Review failed jobs with an operator account, fix the underlying problem and use the existing controlled requeue procedure. Verify the current picture still loads and the backlog clears. No hosted log destination or notification channel is active yet.

## 3. Understand the outage drill

[readiness.py](api/checks/readiness.py) requires HTTP 200 and a JSON boolean ready set to true. Redirects, timeouts, invalid bodies and unavailable services fail the check. [traffic.py](api/checks/traffic.py) performs this drill on disposable resources during `bash ci/backend.sh` using the [5.5 prerequisites](CHECKPOINT_5_5.md).

| Action | Observed locally |
|---|---|
| Start two API replicas with Redis | Probe returned ok |
| Stop disposable Redis | Probe reported alert. Protected requests returned 503 and liveness stayed at 200 |
| Restart Redis | Probe returned ok and both APIs resumed processing without a restart |

For a live incident, check /healthz for process liveness and /readyz for Redis and schema access. Inspect Redis availability, TLS, PostgreSQL grants and the deployed revision. Restore the failing dependency. Keep authentication and rate limits enabled. Confirm readiness and a signed-in operation before closing the incident. Never stop a shared service for this exercise.

[test_operations.py](api/tests/test_operations.py) covers pool exhaustion, error windows, denials, job age, worker alarms and broken probe responses. [test_request_audit.py](api/tests/test_request_audit.py) checks that a request ID still matches its audit row and sensitive input stays out of the HTTP message.

## 4. Prepare staging

1. Resolve the dependency gate in [5.5](CHECKPOINT_5_5.md). Keep live R2 disabled until a private staging bucket is approved. Complete the reviewed settings from [5.1](CHECKPOINT_5_1.md) in all three target files. Never commit secrets.
2. Review [render.api.yaml](render.api.yaml) and [render.worker.yaml](render.worker.yaml) as separate Render Blueprints. Use unique service names per stage, distinct runtime database logins and separate bucket credentials. The API needs verified trusted proxy addresses in FORWARDED_ALLOW_IPS. Never use a wildcard. Test HTTPS scheme and client address handling at the actual ingress. Supply CLERK_AUDIENCE separately if the issuer uses it. Render checks /healthz for process health. The release controller checks /readyz and the commit.
3. Create separate Vercel projects rooted at web for members and the private repository root for staff. Each vercel.json uses Next.js, locked dependencies and disables automatic Git deployments. Check deployment protection on every staff domain. Configure APP_ENV, NEXT_PUBLIC_API_URL and NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY for each environment.
4. Follow the private RELEASE.md to verify and deploy the reviewed pair. Keep registration closed. Check the staging worker heartbeat and both site protections.
5. [readiness.yml](.github/workflows/readiness.yml) runs on main when the repository variable MONITOR_STAGING or MONITOR_PRODUCTION equals true. Enable only configured stages. Run manually first. The scheduled interval is ten minutes and GitHub can delay runs. Subscribe to failed runs and confirm actual notification delivery. A successful local probe only demonstrates detection and recovery.
6. With two staging accounts, check private profiles and pictures, then verify staff MFA, moderation, restoration and audit history. Confirm cleanup retries after a worker restart. Restore a staging backup into isolation. Record the commit pair, timestamps, alert receipt, recovery and test results before production.

Provider references include the [Render Blueprint specification](https://render.com/docs/blueprint-spec), [Render health checks](https://render.com/docs/health-checks) and [Vercel Git configuration](https://vercel.com/docs/projects/project-configuration/git-configuration).
