# Checkpoint 3.8 · End-to-end verification

**Local result — passed.** Two members and a moderator exercised separate sessions against FastAPI, disposable PostgreSQL databases and temporary private files. A separate S3 emulator verified anonymous access denial. The test issuer signed short-lived JWTs and served its own public keys. No live member, Clerk configuration, R2 bucket or production service was changed.

## 1. Trace identity from the browser to storage

[Browser setup](api/checks/picture_browser.py) creates the accounts, grants one administrator and starts the API. [Chrome test](api/checks/picture_browser.cjs) bundles the member account and picture editor with a test provider for Clerk's UI hooks. The browser opens a loopback page. The test calls the separate moderation API over HTTP with a synthetic staff token. This fixture uses one test origin. The distinct-origin checks in [test_api.py](api/tests/test_api.py) verify that member tokens fail on staff routes and staff tokens fail on member routes.

1. Alice chose a picture, then signed out before saving. The preview disappeared.
2. Alice uploaded a picture. Bob opened an empty profile and uploaded a different picture. Returning to Alice restored Alice’s image. The test compared decoded dimensions and the contents of the returned files.
3. Alice replaced her picture. The test checked picture status and submitted a reason and version through the moderation API. Alice saw Add picture. Bob retained his own image and could remove it.
4. Three obsolete objects were cleaned up. A final worker invocation found no outstanding job.

[HTTP verification](api/checks/picture_e2e.py) independently checked authorization. The API looks up the account using the signed subject. GET with an extra account ID still returned the caller’s bytes. PUT and DELETE rejected the extra target with 422. An unauthenticated read returned 401. A moderator without a personal picture received 404 from the owner endpoint. A regular member and an admin with stale MFA both received 403 on removal. One authorized removal produced one matching success event.

The [S3 check](api/checks/storage.py) received 403 for unsigned access to an existing object in Moto. It also checked WebP metadata, private cache headers, duplicate writes, missing keys and repeat deletion. Real provider policies still need testing.

## 2. Distinguish missing pictures from outages

| Fault injected | Observed result | Why it matters |
|---|---|---|
| Remove write permission from the disposable storage directory | Replacement returned 503. Original bytes and version remained unchanged. | The backend attaches the new key only after storage accepts the write. |
| Temporarily move a referenced file offline | Alice received 503 without a filename. Bob could read his picture. Restoring the file restored Alice’s read. | A live database reference with unavailable bytes is a service failure. |
| Simulate a timeout after a successful write | The original picture survived. The worker reclaimed the unlinked upload after reservation expiry. | A timeout leaves the write outcome uncertain. A reservation gives cleanup a durable record. |
| Commit a removal while the file still exists | New owner reads returned 404 immediately. | Access follows the committed profile reference. Previously downloaded copies cannot be recalled. |
| Reject the audit insert | The profile version, picture and job count were restored. | The trigger and audit insert share the removal transaction. |

The [picture API tests](api/tests/test_picture_api.py) cover the ambiguous timeout, audit rollback, competing replacements, suspension during upload and repeated provider failures. The [restart check](api/checks/picture_http.py) verified that a saved image survived an API process restart.

## 3. Recover a stopped worker

The worker claims a job in PostgreSQL and commits a temporary lease. Other workers skip that job until the lease expires. We exited a worker process immediately after unlinking the file and before acknowledging the job. A second worker returned idle while the lease was valid. We advanced the deadline only in the disposable database, then started a new worker. Repeating deletion of the missing object was safe. The worker acknowledged completion and a further run was idle. Bob’s active file survived.

This is at-least-once execution. Deletion can run twice with the same final state. The lease token prevents an old worker from acknowledging a newer claim. The normal lease is two minutes and an unattached reservation lasts fifteen minutes. The check accelerated the deadlines, so it verifies state transitions rather than real elapsed recovery time.

For persistent storage errors, the [worker](api/app/workers/media_cleanup.py) schedules retries after roughly 5, 10, 20 and 40 seconds plus jitter. A fifth failed attempt parks the job. Monitor failed counts and oldest due job age. Investigate storage availability and permissions before requeuing. The test requeued a parked job after restoring the provider and verified deletion.

## 4. Measure the read path

[Raw results](PICTURE_BENCHMARK.json) cover three fresh runs. Each concurrency level used 10 warm-up requests and 100 measured authenticated GETs per run. The client alternated the two members and compared every response with its expected bytes. All 600 measured reads passed. The table gives ranges across runs.

| Concurrent requests | Median latency | p95 latency | Completed reads/s |
|---:|---:|---:|---:|
| 1 | 1.29–1.31 ms | 1.42–1.52 ms | 735.6–750.7 |
| 4 | 4.00–4.15 ms | 4.60–4.69 ms | 963.3–974.8 |

For each set of 100 measurements, p95 is the 95th value after sorting from fastest to slowest. More concurrency raised throughput while each request typically waited longer. The timer covers HTTP through response download, including JWT verification, database lookups and local file reads. It excludes token acquisition, browser rendering, TLS, geographic distance, cloud storage and cold starts. This small warm test cannot predict hosted capacity.

| Synthetic fixture | 1200 × 900 JPEG | 512 × 512 WebP |
|---|---:|---:|
| Overlapping circles | 132,096 bytes | 21,666 bytes |
| Seeded color noise | 973,724 bytes | 134,254 bytes |

The size change includes cropping, resizing and encoding. Noise stresses compression and does not represent a typical portrait.

## 5. Decide on a CDN

**Keep authenticated API delivery for private pictures.** Only one member may read each object. The API returns private, no-store. A compliant shared cache should not retain those responses. See [MDN Cache-Control](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Cache-Control#no-store). A CDN can still serve public application assets independently.

Measure deployed p95 from target regions, origin processing time, bytes transferred, repeated reads per picture and egress cost. If transfer size dominates, benchmark a smaller avatar variant first. Revisit a CDN when many viewers are allowed to reuse the same image or measured origin distance and cost justify an experiment. For private access, require authorization on every edge request, a private origin, object versioning and tests for removal, revocation and stale responses. Never enable public bucket reads for this experiment.

## 6. Reproduce locally

Use the [disposable database setup](CHECKPOINT_2_7.md) with a local Unix socket on port 5432, a postgres role allowed to create databases and the network_local owner. Use an unprivileged OS account, an activated API environment and installed web dependencies. From the api directory in this workspace run the following commands. Adjust SOCK for a different installation.

```sh
export SOCK="$(cd ../../../work/sock && pwd)"
python -m checks.picture_http
python -m checks.picture_e2e
```

For Chrome, install the optional tooling outside the app and use a local Google Chrome installation.

```sh
tools_dir="$(mktemp -d)"
npm install --prefix "$tools_dir" --no-save playwright-core@1.66.1 esbuild@0.28.2
NODE_PATH="$tools_dir/node_modules" python -m checks.picture_browser
```

Run `python -m checks.storage --emulator` in the optional storage-test environment from [3.3](CHECKPOINT_3_3.md). The full regression run passed 138 backend tests on a migrated disposable database and 16 member frontend tests. Ruff, TypeScript and the Next.js production build passed. One existing Starlette test-client deprecation warning remains.

## 7. Hosted verification still required

Use disposable staging members and a staging moderator with real Clerk MFA. Repeat the scenario through the deployed Next.js page, verify exact CORS origins and test denied unsigned bucket reads against the actual private provider. Check the worker after a deployment restart and measure regional latency. This checkpoint makes no claim about live Clerk sign-in, hosted bucket configuration or production performance.
