# Checkpoint 4.7 · Audit history and filtering

Suppose a member asks why their account was suspended. You know their account ID. You need to find who changed it, when it happened and what reason they gave. Anyone reviewing that reason also leaves a record of their own access.

## 1. Try it without changing any account

1. Open the [staff portal](http://localhost:3001) with recent MFA. An Owner can select **Audit history**. An Auditor goes straight to history. A Moderator can use the directory but cannot read history.
2. Leave all fields blank and select **Apply filters**. You will see up to 20 events from the last 31 days, newest first. Each page request writes an event after it reads the page.
3. Select **Inspect** on any event. Note the event ID and close the detail dialog. If history was empty, select **Reset** to see the preceding list read.
4. Enter `audit.detail` in **Action** and select **Apply filters**. Look for the event ID next to **Viewed**. That row records who opened the earlier event. Opening this new row is itself another deliberate read.
5. To investigate a suspension, reset the form, enter a **Target ID**, use action `account.suspend` and outcome `allowed`. Use **Inspect** to see the reason and status change. A case with no matching events returns an empty list.

No test role changes or suspensions are needed for steps 1–4. The portal displays audit data from the local database. The automated checks use separate disposable databases.

## 2. Understand the identifiers

| Field | Meaning |
| --- | --- |
| id | Unique identifier of this audit entry |
| actor_account_id | Local account that performed or attempted the action |
| target_id | Account affected by the action, when applicable |
| request_id | Server-generated ID for the HTTP request. Use it to connect an event to a support report. |
| read_event_id | Event opened or requested during an audit detail lookup |
| created_at | Database timestamp used for sorting |
| action and outcome | For example, role.revoke and allowed |

The **Actor ID** filter answers “What did this person do?” The **Target ID** filter answers “What happened to this person?” A read points to an event using read_event_id. This keeps event IDs separate from account IDs.

## 3. Follow the request through the files

### Staff portal · separate network-admin repository

| File | Responsibility |
| --- | --- |
| app/account.tsx | Mounts the staff console for the current Clerk user and session. Switching sessions discards the previous view. |
| app/admin/StaffConsole.tsx | Reads GET /v1/admin/me and chooses a screen using current permissions. Auditor-only accounts never load the user directory. |
| app/admin/Directory.tsx | Gives authorized Owners a button to open history. |
| app/admin/AuditHistory.tsx | Holds applied filters, cursor and selected detail in memory. It fetches a reason only on Inspect, cancels obsolete requests and clears restricted content after an access denial. |
| app/admin/client.ts | Sends the Clerk bearer token with uncached requests and displays sanitized errors with request IDs. |
| app/admin/history.css | Arranges the filters and rows for desktop and narrow screens. |

### FastAPI and PostgreSQL · network repository

1. [main.py](api/app/main.py) registers [routes/v1/audit_history.py](api/app/routes/v1/audit_history.py). Both GET endpoints require a staff identity. [routes.py](api/app/policies/routes.py) records the required permission for contract tests.
2. [admin_controls.py](api/app/schemas/admin_controls.py) validates typed filters and separates list and detail responses. [exceptions.py](api/app/core/exceptions.py) distinguishes a missing event. [account_status.py](api/app/routes/v1/account_status.py) supplies the shared route wrapper that translates failures into sanitized HTTP errors.
3. [audited.py](api/app/services/audited.py) opens the transaction, maps the operation to audit.read and calls the existing [authorization service](api/app/services/authorization.py). It checks current database roles, active status and MFA before the lookup. A user who loses Auditor access cannot keep browsing with an old cursor unless another role still grants audit.read.
4. [services/audit_history.py](api/app/services/audit_history.py) verifies the cursor, fixes the time bounds and builds a response. [audit_dao.py](api/app/dao/audit_dao.py) builds parameterized queries over the approved view. Only fields declared in AuditSummary are selected for a list.
5. [admin_dao.py](api/app/dao/admin_dao.py) appends one read event. The transaction must commit before FastAPI can return the data.
6. [models/admin.py](api/app/models/admin.py) describes the event reference and action index. [Migration c047ade19b2f](api/migrations/versions/c047ade19b2f_audit_history.py) adds both and creates the restricted SQL view. [runtime_privileges.py](api/app/runtime_privileges.py) grants the dedicated login SELECT on that view. Downgrade refuses to discard recorded detail references.
7. [admin_contract.py](api/checks/admin_contract.py) generates the [OpenAPI contract](api/contracts/admin.openapi.json). [test_admin_contract.py](api/tests/test_admin_contract.py) checks route coverage and permissions.

## 4. Filter the history

```http
GET /v1/admin/audit?action=role.grant&outcome=allowed&limit=2
GET /v1/admin/audit/{event_id}
```

Combine filters to narrow the result. All supplied filters must match. The three UUID filters are actor_account_id, target_id and request_id. Action uses an exact name such as directory.list, account.restore, role.grant, picture.remove, audit.list or audit.detail. Outcomes are allowed, denied, missing, invalid and conflict.

Use timezone-aware start and end values. The portal treats both as UTC. Start is inclusive and end is exclusive. To cover May 1, enter May 1 at midnight through May 2 at midnight. The maximum window is 31 days. A single start supplies the following 31 days. A single end supplies the preceding 31 days. With neither field the window ends at the first request. Move the window back to search older history.

## 5. Walk through cursor pagination

Imagine five entries ordered by creation time and then UUID, both descending. The letters stand for UUIDs.

| Time | ID | Page with limit 2 |
| --- | --- | --- |
| 10:05 | E | 1 |
| 10:04 | D | 1 |
| 10:04 | C | 2 |
| 10:02 | B | 2 |
| 10:01 | A | 3 |

The API fetches three rows for the first page. E and D go to the browser. Seeing C tells the API there is another page. The cursor points to **D**, the last row returned. A timestamp-only comparison would skip C because C and D share the same time.

The next query keeps the original filters and uses this comparison.

```sql
WHERE (created_at, id) < (:last_time, :last_id)
ORDER BY created_at DESC, id DESC
LIMIT :page_size_plus_one
```

Now suppose F arrives at 10:06, including a possible audit event for the list read. F sorts before the cursor. Page two still starts at C. Select **Newest events** or reapply the filters to start a fresh search. Each page uses a new transaction. A late commit with an older timestamp can appear later in the traversal. This is a live history with stable ordering, without a database snapshot spanning multiple requests.

The response contains items, has_more and next_cursor. The default page size is 20 and the maximum is 100. The cursor carries the time window and last timestamp and UUID. An HMAC binds these fields to the reviewer, filters and page size. Base64 encoding is readable. The cursor contains no reason or token. A changed cursor, different reviewer or changed filters causes HTTP 422. Start over with Apply filters.

## 6. How we audit the audit reads

```text
GET /audit/{event_id}
  → verify staff identity
  → begin transaction and authorize audit.read
  → select approved event detail
  → insert audit.detail with actor, request ID, read_event_id and outcome
  → commit
  → return detail
```

The log write is a direct DAO insert inside the transaction. It never calls the history endpoint. That ends the chain after one event per request. The list query runs before its own audit insert. A later refresh can show that insert.

- A valid, authorized page read records audit.list. Filters and result bodies are omitted. The log proves the page was requested, without retaining every row shown.
- A detail read records audit.detail with the requested event ID. The reviewer’s log entry does not copy the original reason.
- Policy refusals, missing events and rejected signed cursors produce denied, missing and invalid outcomes. A malformed request rejected by FastAPI or an invalid session can fail before the audited service runs. No history is returned in those cases.
- If recording a read fails, the transaction rolls back and the response withholds the history. The database failure test verifies HTTP 503. A successful record shows that the server authorized and prepared a response. It cannot prove someone read the screen.

## 7. Protection and limits

The API checks the staff origin, current role and second factor within the project's 15-minute policy. Members and Moderators cannot use these endpoints. Anonymous calls receive 401. Unauthorized staff get 403 before learning whether an event exists. Responses are private and no-store. Request logging uses route templates. Hosted reverse proxies should also omit query strings and Authorization headers from access logs.

The runtime database login can append events and read the limited view. It cannot read the base table or edit and delete its history. The view omits raw Clerk subjects and restricts reasons to supported successful changes. Unknown legacy labels are displayed generically. Historical fields may be missing. Never enter secrets in moderation reasons.

The audit trail covers API reads. A database operator or someone with direct credentials for the view could read outside this flow. A compromised writer could also append misleading events. Production hardening should include tightly controlled database access, independent monitoring and protected exports if stronger tamper evidence is needed.

For a multi-process deployment, set the same high-entropy AUDIT_CURSOR_KEY of at least 32 bytes in each backend secret store. See [.env.example](api/.env.example). Local development uses a random process key by default. Restarting the API then invalidates old cursors. Keep the key off both frontends.

## 8. Check the evidence

[checks/audit_plans.py](api/checks/audit_plans.py) uses EXPLAIN ANALYZE with 100,000 synthetic events in a disposable database. PostgreSQL executes each query and reports its actual plan. The numbers below are one local run, excluding browser and network time.

| Query | Selected index | Execution time |
| --- | --- | ---: |
| First page | ix_admin_events_time | 0.012 ms |
| Cursor midway through history | ix_admin_events_time | 0.451 ms |
| Target account | ix_admin_events_target_time | 0.017 ms |
| Request ID | ix_admin_events_request | 0.011 ms |
| Rare action | ix_admin_events_action_time | 0.012 ms |

The rare-action query took 4.457 ms with a sequential scan before the new index. Its additional write and storage costs apply to every event. The view restricts columns across all rows. A preliminary security-barrier view prevented use of the time index in this benchmark. The final projection keeps the approved columns and lets PostgreSQL use the ordering index. Recheck the plans as real workloads grow.

- [test_audit_history.py](api/tests/test_audit_history.py) tests filtering, equal timestamps, new inserts, cursor misuse, permission loss, redaction and failure to record a read. [test_api.py](api/tests/test_api.py) covers the separate member origin.
- [admin_schema.py](api/checks/admin_schema.py) verifies restricted database access, migration behavior and the event reference on a live test API.
- The staff repository's tests/history.test.jsx covers Auditor routing, denial and paging. [picture_browser.cjs](api/checks/picture_browser.cjs) verifies a filtered read and its audit entry in Chrome using test identities.
- Local verification passed with 220 backend tests, 23 staff tests, 17 member tests and a production build of the portal. Local data and assignments were preserved. Hosted deployment and a real Clerk-authenticated review remain separate checks.
