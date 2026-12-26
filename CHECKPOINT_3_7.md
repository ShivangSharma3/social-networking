# Checkpoint 3.7 · Audited admin picture removal

## 1. Try the flow

Open the [local admin directory](http://localhost:3000/admin). Use a disposable test member with a saved profile and a picture. Choose **View → Check picture status**. The server audits that read and returns only picture presence and the profile version. No admin image preview is available. Use a verified report or member request to identify the target.

When a picture exists, enter a reason such as “Member requested removal in support case 731”. Select **Remove picture**. Check the member and the reason before selecting **Confirm removal**. Cancel returns to the reason field. Confirmation changes the saved profile and schedules deletion of the old object. A later upload is still allowed.

## 2. Follow the frontend request

| File | What it does and why |
|---|---|
| [Directory.tsx](web/app/admin/Directory.tsx) | Shows moderation in the existing details dialog for completed profiles. Opening a directory page alone never checks every member’s picture. |
| [PictureModeration.tsx](web/app/admin/PictureModeration.tsx) | Requests status on demand, disables blank reasons, locks the reason during confirmation and prevents duplicate submissions. Closing the dialog aborts the local request. A server commit can still succeed, so check again if uncertain. |
| [client.ts](web/app/admin/client.ts) | Requests a Clerk token with skipCache, sends it as a bearer header, disables response caching and sends only version and reason in the JSON body. On access denial the directory hides the member details. A conflict or ambiguous error requires another status check. |
| [directory.css](web/app/admin/directory.css) | Separates the moderation area from account data and marks the final destructive action in red. |

## 3. Validate the contract

[The picture routes](api/app/routes/v1/pictures.py) share owner-route error formatting and authentication. They call the service without involving an object storage client.

| Request under /v1/admin/users/{account_id}/picture | Example |
|---|---|
| GET /status | Returns `{"has_picture":true,"version":7}` |
| POST /removal | Send `{"version":7,"reason":"Member request in case 731"}` |
| Successful removal | Returns `{"has_picture":false,"version":8}` |

[moderation.py in schemas](api/app/schemas/moderation.py) rejects unknown fields, non-integer or out-of-range versions and empty reasons after trimming. The reason limit is 500 characters. The route accepts JSON up to 16 KiB and rejects duplicate keys. The existing per-process write limiter applies. A shared rate limiter remains future work for multiple replicas.

A reason gives the next reviewer context for an appeal or incident. A short policy or case reference makes the action traceable. Keep tokens, signed URLs, personal details and report contents out of the reason. Validation can require text but cannot verify its truth.

## 4. Verify fresh MFA for each decision

[auth.py](api/app/dependencies/auth.py) and [security.py](api/app/core/security.py) verify the signed JWT and check issuer, time claims and authorized origin. The verified subject identifies the actor. The account ID in the route identifies the target.

[Clerk’s session token reference](https://clerk.com/docs/guides/sessions/session-tokens) describes fva as two factor ages in minutes. For example, [42, 3] means a first factor verified 42 minutes ago and a second factor verified three minutes ago. A second value of -1 means no verified second factor.

[admin_service.py](api/app/services/admin_service.py) requires an active account, an admin grant and a valid second age from 0 through 15 inclusive. Moderation adds whole minutes elapsed since token issuance. Age 15 plus one elapsed minute fails. This is a minute-granularity policy. Fetching a new JWT does not perform MFA. If verification expires, sign out and sign back in with MFA, then reopen the member and check the status again.

The service checks permission again on POST. An open dialog grants no lasting authority. The existing account DAO and [admin_dao.py](api/app/dao/admin_dao.py) take shared row locks on the actor and grant until transaction end. Revocation or suspension that commits first prevents authorization. A concurrent change waits if moderation already holds those locks.

## 5. Commit removal and audit together

[moderation.py in services](api/app/services/moderation.py) opens one SQLAlchemy Session.begin transaction. Every DAO receives that same session.

1. Authorize the actor before reading the target.
2. [profile_dao.py](api/app/dao/profile_dao.py) reads only presence and version for status. For removal, its existing conditional update clears the key and increments the version only when the account, expected version and existing picture match.
3. The [existing PostgreSQL trigger](api/migrations/versions/fa677f386c95_profile_pictures_and_durable_media_jobs.py) queues the old key in media_jobs. The worker cannot see this uncommitted row.
4. The admin DAO inserts picture.remove.allowed with the verified actor, target and trimmed reason. PostgreSQL supplies the timestamp. The existing database constraint requires a target and reason for this event.
5. Commit all three changes. If the audit insert fails, rollback restores the old key and version and discards the queued job. No new migration was necessary.

After commit, new owner reads for the removed picture return 404. The [cleanup worker](api/app/workers/media_cleanup.py) deletes the private object separately and can retry storage errors. Previously downloaded copies cannot be recalled.

Expected denials, missing targets and version conflicts write outcome events before the corresponding error is raised. Status reads are also audited. Only successful removals store the reason. Invalid tokens, malformed payloads and rate-limited requests can fail before the moderation transaction begins.

## 6. Verify failure cases

| Case | Expected behavior |
|---|---|
| Invalid session or insufficient privileges | 401 or 403. No picture change. |
| Member changed the profile while the dialog was open | 409. Check again and reconsider the action. |
| Two removals with the same version | One success and one conflict. One successful audit event. |
| Audit insert violates a database constraint | 503. Original bytes, version and queued-job count unchanged. |
| Response lost after submission | Recheck status before deciding what to do. No automatic replay. |

[API tests](api/tests/test_picture_api.py) exercise signed test sessions, races, invalid requests, database rollback and cleanup. [Contract tests](api/tests/test_picture_contract.py) compare the documented response codes with live route definitions. [Directory tests](web/tests/directory.test.jsx) cover the confirmation flow, request contents and error recovery.

The local run passed 137 backend tests and 24 frontend tests, Ruff, TypeScript and the production build. The backend emitted one existing Starlette test-client deprecation warning. A separate HTTP check used compiled clients, synthetic signed sessions, disposable PostgreSQL and temporary local storage. It verified denial for a member and expired MFA, success for a fresh admin, owner 404 and worker deletion. No live Clerk account was modified.
