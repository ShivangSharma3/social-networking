# Checkpoint 4.4 · Request IDs and transactional audit logging

Suppose you click **Remove picture** and the response takes several seconds. You need to know whether the picture changed, who authorized the change and whether the system recorded a reason. A request ID connects the browser response to the operational log and, when a staff decision was made, its database event.

## 1. Follow one request

~~~text
Staff portal sends POST /v1/admin/users/{id}/picture/removal
  → FastAPI creates a UUID and binds it to this request
  → Clerk token verification and input checks
  → Open a PostgreSQL transaction
      → Set a savepoint
      → Check active account, roles, MFA and target
      → Remove the reference only if the profile version matches
      → The database trigger queues deletion of the old object
      → Release the savepoint
      → Insert the audit row with the same request ID
  → Commit the transaction
  → Return the new profile version and X-Request-ID
  → The cleanup worker can now claim the queued job
~~~

The UUID belongs to one HTTP attempt. Two clicks get different IDs. The profile version protects against stale changes. If a connection breaks after commit, the client should reload the current status before deciding whether to try again. The server cannot guarantee that a client received a response.

## 2. Three records, three purposes

| Place | Example | Purpose |
|---|---|---|
| Response header | X-Request-ID followed by a UUID | Give support a safe lookup value |
| Operational log | request_id=… route=/admin/users/{account_id}/picture/removal status=200 | Locate the HTTP attempt, including early failures |
| PostgreSQL admin_events | action=picture.remove, outcome=allowed, actor_account_id, target_id, request_id, reason | Preserve the authorized business decision |

The log uses the registered route template. FastAPI may report it without the /v1 prefix. The API does not trust a caller-supplied request ID. Keep Uvicorn's raw access log disabled with `--no-access-log`. Separate ingress and hosting logs need their own query-string redaction.

## 3. Read these files in order

| File | What changed and why |
|---|---|
| [core/request_context.py](api/app/core/request_context.py) | Creates a UUIDv4, sets a ContextVar, adds the ID and private cache policy to the response and logs only the ID, route template and status. The finally block restores the previous context so overlapping calls stay independent. |
| [main.py](api/app/main.py) | Registers tracing outside CORS, including preflight requests. Exposes X-Request-ID to the allowed browser origins. |
| [core/handlers.py](api/app/core/handlers.py) | Handles unexpected failures inside CORS. Database failures return a safe 503 and unexpected application errors return 500. Existing route-specific errors keep their contracts. |
| [services/audited.py](api/app/services/audited.py) | Maps seven server-selected actions to permissions and uses [central authorization](api/app/services/authorization.py). Owns the savepoint, audit decision and commit. Rejects attempts to use the HTTP helper without a request context. |
| [dao/admin_dao.py](api/app/dao/admin_dao.py) | Inserts the generated ID, internal actor ID when known, action, outcome and optional target and reason using the caller's database session. The DAO does not commit. Existing event labels and operator bootstrap history remain compatible. |
| [services/admin_service.py](api/app/services/admin_service.py) | Staff identity now goes through the same transaction. Historical allowed and denied labels remain available alongside action admin.me. |
| [services/directory_service.py](api/app/services/directory_service.py) | List, search, detail and totals share the helper. The operation supplies only the data query. Search text, cursor values and result rows stay out of the audit event. |
| [services/moderation.py](api/app/services/moderation.py) | Picture status and removal use the same authorization and audit path. Only a successful removal persists its trimmed reason. Keeps existing picture-specific 404 responses. |
| Staff repository · app/admin/client.ts | Checks that the response header looks like a UUIDv4 before appending it to a safe error message. No automatic mutation retry. |
| Staff repository · app/admin/Directory.tsx | Preserves the support reference when the statistics request fails. Existing detail and moderation components already display client errors. |

Checkpoint 4.2 already supplied the fields, constraints and request ID index in [the audit table](api/app/models/admin.py). There is no schema migration for this checkpoint. The restricted runtime login retains insert-only audit access. The helper uses the verified Clerk subject for legacy compatibility, with a nullable internal actor ID when the account does not exist. The actor is never taken from a submitted payload.

## 4. Why use a savepoint?

Think of a savepoint as a place inside a transaction that PostgreSQL can return to without cancelling everything. Releasing one still leaves the surrounding transaction open.

| Scenario | Business change | Audit row | HTTP |
|---|---|---|---|
| Picture removed successfully | Reference cleared, version advanced, deletion queued | allowed with reason | 200 |
| Staff role revoked or MFA stale | No change | denied | 403 |
| Target missing after authorization | No change | missing | 404 |
| Another tab already changed the picture | No change | conflict | 409 |
| Bad cursor discovered during the operation | No change | invalid | 422 |
| Token or input rejected before a staff operation | No change | No staff decision row. Trace only | 401 or 422 |
| Audit insert rejected by PostgreSQL | Entire transaction rolls back, including trigger work | No event committed | 503 |

**Expected refusal.** An operation may have started changing data before discovering that it cannot finish. Roll back to the savepoint first. Record the refusal in the outer transaction. Commit it, then raise the HTTP-facing error. Raising the refusal inside the outer transaction would erase the denial record.

**Unexpected failure.** Let the transaction roll back. The client receives a safe error and request ID. A failed database write cannot reliably record its own failure in that database. An operational log entry is therefore still useful. If connectivity fails during commit, verify the outcome before retrying.

**Privacy.** Staff reasons are deliberately kept in restricted history on successful removal. Write a short case reference. Never paste a JWT, secret, message body or private profile details into a reason. The ID alone grants no access.

## 5. Reproduce the checks

1. Start the API and staff app using the [local setup](README.md). In the staff browser, open Developer Tools → Network. Select a directory request and read X-Request-ID in **Response Headers**. Do not copy the Authorization header.
2. Find the same UUID in the server log. An anonymous request also has a trace ID, but produces no staff decision row.
3. With a separately authorized, read-capable operator connection, bind the UUID as the parameter in this SQLAlchemy query. The application runtime cannot read this table.

~~~sql
SELECT created_at, request_id, actor_account_id, target_id, action, outcome
FROM admin_events
WHERE request_id = :request_id
ORDER BY created_at, id;
~~~

4. Inspect [request tests](api/tests/test_request_audit.py) for ID spoofing, concurrent target isolation, early failures, redaction, savepoint rollback and browser-visible database errors. [Directory tests](api/tests/test_directory.py) ensure failed logging blocks data delivery. [Picture tests](api/tests/test_picture_api.py) race removals and force PostgreSQL to reject an audit entry after the cleanup trigger fires.
5. [Restricted-login rehearsal](api/checks/admin_schema.py) matches real HTTP IDs to the committed removal and subsequent denial after revocation. The staff repository's tests/directory.test.jsx verifies error references and no automatic resubmission.

**Local verification.** 200 backend tests, 16 member tests and 9 staff tests passed. Ruff, the staff production build, the restricted-login rehearsal and the synthetic Chrome picture flow passed. The running API returned separate IDs on health and anonymous staff requests and logged matching IDs. A live member's picture was never used for a failure test.

**Next step · 4.5.** Apply the pattern to suspension and restoration, acquiring the policy guard and exclusive account locks in the correct order before a mutable access decision. Add typed before and after status fields. The existing read-lock path alone is insufficient for those actions.
