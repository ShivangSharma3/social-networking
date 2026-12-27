# Checkpoint 3.5 · Owner picture API and background cleanup

**Implemented locally.** The three owner operations share `/v1/me/profile/picture`. [Swagger](http://localhost:8000/docs) shows the live routes. The [contract](api/contracts/pictures.openapi.json) also includes future moderation routes for 3.7. The browser editor is planned for 3.6.

## 1 · Follow a request through the files

| File | What it does and why |
|---|---|
| [requirements.in](api/requirements.in) and [requirements.txt](api/requirements.txt) | Declare and pin python-multipart to parse file and text parts. |
| [main.py](api/app/main.py) | Registers the router, permits DELETE from the configured web origin and exposes Retry-After to browser clients. The existing middleware sets private, no-store. |
| [routes/v1/pictures.py](api/app/routes/v1/pictures.py) | Authenticates through CurrentUser before consuming the form. Checks the multipart envelope, version and exactly one file. Dispatches blocking work to a thread and closes temporary files. Returns WebP bytes with nosniff on GET. |
| [dependencies/pictures.py](api/app/dependencies/pictures.py) | Reuses a storage client per process. Limits PUT and DELETE together to ten attempts per verified subject per minute per API process. Shared throttling across replicas remains future work. |
| [core/exceptions.py](api/app/core/exceptions.py) | Adds missing picture, malformed multipart and write-limit failures. The route maps them to safe errors without changing existing profile API behavior. |
| [services/picture_service.py](api/app/services/picture_service.py) | Coordinates authorization, decoding, reservations, storage and optimistic updates. Only the verified Clerk subject selects the account. |
| [dao/account_dao.py](api/app/dao/account_dao.py) and [services/account_service.py](api/app/services/account_service.py) | Allow a short PostgreSQL FOR SHARE lock during a status check. Suspension cannot change that account row midway through the protected database transaction. |
| [services/profile_service.py](api/app/services/profile_service.py) | Shares owner_view between text and picture edits. Clients get has_picture and version. The object key stays internal. |
| [dao/media_dao.py](api/app/dao/media_dao.py) | Requeues abandoned keys after a confirmed upload and failed attachment, even when the reservation expired mid-upload. Resets attempts on explicit manual requeue. |
| [workers/media_cleanup.py](api/app/workers/media_cleanup.py) and [workers/__init__.py](api/app/workers/__init__.py) | Provide an independently runnable worker package. It polls PostgreSQL and retries failed storage deletes. No permanent work lives in API memory. |

## 2 · Use the API

Use a synthetic member with a saved profile. Keep the Clerk token in the shell environment only. The examples change this member's picture. Replace version numbers with the latest returned values.

```sh
API=http://localhost:8000/v1/me/profile
curl -H "Authorization: Bearer $SESSION_TOKEN" "$API"
# If the profile version is 7, submit exactly one file and version.
curl -X PUT -H "Authorization: Bearer $SESSION_TOKEN" \
  -F 'file=@portrait.jpg;type=image/jpeg' -F 'version=7' "$API/picture"
curl --fail -H "Authorization: Bearer $SESSION_TOKEN" "$API/picture" -o preview.webp
# Replace using the new version.
curl -X PUT -H "Authorization: Bearer $SESSION_TOKEN" \
  -F 'file=@replacement.png;type=image/png' -F 'version=8' "$API/picture"
curl -X DELETE -H "Authorization: Bearer $SESSION_TOKEN" "$API/picture?version=9"
```

PUT returns 200 and the owner profile with has_picture true. DELETE returns 200 with has_picture false. Each successful change increments the profile version. GET returns a single 512 × 512 WebP. A profile without a picture returns 404 PICTURE_NOT_FOUND. A live key whose object is missing returns 503, since stored data and PostgreSQL disagree.

The entire PUT body is capped at 5 MiB plus 64 KiB multipart overhead, including chunked requests. The parser has a 20-second deadline. The image itself is capped at 5 MiB. The [3.4 processor](CHECKPOINT_3_4.md) has its own ten-second decoder deadline. Production should also enforce request limits at the ingress.

## 3 · Trace a replacement from A to B

| Phase | Transaction boundary | Result |
|---|---|---|
| Check | Short reads before parsing and processing | Require active account, saved profile and expected version. |
| Process | Outside SQL | Validate the input and generate the WebP. A remains active. |
| Reserve | Begin, recheck account and version, insert B, commit | A 15-minute reservation makes unfinished work recoverable. |
| Store | Outside SQL | Create B using the private adapter. If the outcome is uncertain, leave the reservation for expiry. |
| Attach | Begin, recheck account and version, update with version predicate, commit | The 3.2 trigger consumes B's reservation and queues A in the same transaction. |
| Cleanup | Claim and commit, delete outside SQL, acknowledge in a separate transaction | A worker can fail and restart without losing the job. |

The version predicate is the final concurrency guard. Two requests can pass the initial check. Only one can commit the change from version 7 to 8. If B lost the race after its write succeeded, a new transaction schedules B for cleanup. A known late write after reservation reclamation also restores cleanup work. An ambiguous database commit must never trigger a blind object deletion. Very late remote writes with an unknown outcome still need periodic provider reconciliation before production.

GET checks ownership before reading and confirms the key is still current afterwards. DELETE clears the pointer and increments the version atomically. The trigger records the old key. Physical deletion happens asynchronously.

## 4 · Idempotency and retries

Idempotency means repeating the same request has no further effect on the saved state. It does not require the same status code on every response.

- If DELETE version 9 succeeds but its response gets lost, repeating version 9 returns 409 because the profile is now version 10. A newer replacement stays safe. A delete using the current version with no picture returns 404.
- Replaying a successful PUT with the same expected version also returns 409. There is no response replay cache. After a timeout or conflict, GET the profile and review the current picture before deciding whether to upload again.
- On 429, honor Retry-After. On 400, 413, 415 or 422 correct the request. On 401 sign in again. On 403 stop. On 503 check current state before retrying.
- The worker claims one due row using SKIP LOCKED and a fresh two-minute lease. A late acknowledgement cannot overwrite a newer lease. Deleting an absent object succeeds, so a crash after deletion and before acknowledgement is recoverable.
- A reported storage error schedules a retry after 5, 10, 20 or 40 seconds plus up to one second of jitter. The polling interval can add up to five seconds. At attempt five the row is parked as failed. After resolving the cause an operator can use media_dao.requeue_failed in a transaction. Crashes without acknowledgement recover by lease expiry. The SDK may also retry an individual storage request.

## 5 · Run and verify

Start the worker separately from the API. Use the same database, bucket or local directory, and virtual environment. A local filesystem adapter requires the processes to share the same files.

```sh
cd api
set -a
source .env
set +a
python -m app.workers.media_cleanup --once
python -m app.workers.media_cleanup
```

The single-run mode claims at most one job. The continuous worker sleeps five seconds when idle and accepts SIGINT or SIGTERM. The local process is not a managed service. Restart it after a machine restart. On Render, use a separate supervised worker and hosted storage.

- [test_picture_api.py](api/tests/test_picture_api.py) covers account isolation, malformed and oversized uploads, stale writes, suspension during storage, retries, crash recovery and a late upload. Use a disposable migrated database with an empty queue.
- [test_picture_contract.py](api/tests/test_picture_contract.py) compares documented and live owner response statuses. [test_media.py](api/tests/test_media.py) continues to check the shared owner projection and database invariants.
- [checks/picture_http.py](api/checks/picture_http.py) starts real Uvicorn processes and a separate worker with a temporary local signing fixture, PostgreSQL database and storage directory. From api with SOCK pointing to the project's local PostgreSQL socket, run `python -m checks.picture_http`. It confirms persistence across an API restart and cleanup of both files after replacement and removal.

All 133 backend tests passed with one existing Starlette test-client deprecation warning. The HTTP rehearsal used synthetic sessions and local storage. Live R2 access, the frontend editor and admin removal remain separate checkpoints.
