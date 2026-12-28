# Checkpoint 4.9 · Admin release rehearsal

**Checkpoint 4 complete.** All nine sub-checkpoints passed locally, including a real Clerk second-factor challenge on the separate staff portal. Hosted staging and deployment belong to checkpoint 5.

## What was tested

The new [five-account rehearsal](api/checks/admin_release.py) starts an isolated FastAPI process with a restricted PostgreSQL login. It uses two Owners, a Moderator, an Auditor and a member. The fixture issuer signs separate member and staff tokens for localhost ports 3000 and 3001. The [browser check](api/checks/picture_browser.cjs) separately exercises both React applications with a simulated Clerk prompt. No real accounts were suspended or assigned new roles.

| Suite | Observed result |
| --- | --- |
| Backend | 221 tests passed. One Starlette test-client deprecation warning. |
| Member and staff apps | 21 member and 29 staff tests passed. Both production builds passed. |
| All 12 staff operations | 12 anonymous requests and 12 member-origin Owner requests returned 401. All 12 staff-origin ordinary member requests returned 403 and produced matching denial events. All 36 preserved business state and returned no-store. |
| Five-account lifecycle | Verified role assignment, removal and regrant, account suspension and restoration, private picture removal, worker cleanup and audit detail access. |
| Concurrent access | Competing Owner revocations left one active Owner. Access changes during profile writes and picture uploads prevented unauthorized changes. |
| Browser | Verified stale MFA, simulated recovery, keyboard focus, 375-pixel layout and removal of an open event after Auditor revocation. |
| Storage | Private local files and emulated S3 passed. Unsigned emulator read returned 403. A restart preserved the picture. Storage failures and interrupted cleanup recovered. |
| Migration | Empty upgrade and populated migration round trip passed. Incompatible account state and unsafe downgrade were refused. One Alembic head c047ade19b2f, matching the development database. No schema drift detected. |

## What the 27 administrative commands proved

These commands are separate from the 36 route checks. The rehearsal compares the database rows for accounts, role assignments, profiles, media jobs and the policy guard before and after each command. Audit history is checked separately because recording a denial is expected.

| HTTP result | Count | Database result |
| --- | ---: | --- |
| 200 | 10 | Each changed business state, advanced the relevant version and produced exactly one event with matching request, actor, target, action, outcome, reason and affected role where applicable. |
| 403 | 9 | No business changes. One denial each. Includes stale or missing MFA, insufficient roles and self-revocation. |
| 409 | 4 | No business changes. One conflict each. Includes stale versions and assigning a role to a suspended account. |
| 401 | 3 | No business changes. Rejected before the authenticated audit service. |
| 503 | 1 | An injected database constraint rejected the success audit insert. The suspension and version change rolled back. No success event survived. |

The member's original signed session could not access the profile picture while suspended. The same session retrieved identical picture bytes after restoration. An Auditor found the suspension by request ID. The list omitted the reason and raw subject. Opening the detail recorded the ID of the inspected event.

## Recovery exercise

1. Stop the fixture API and close its database connections after the live role and account changes.
2. Clone the stopped disposable PostgreSQL database. Compare all business rows and all audit events with the original snapshot.
3. Remove permission to read the audit view in the clone. A restricted API read returns 503 without returning history.
4. Stop that API. Run the operator privilege installer on the clone and restart the current RBAC-aware API under the restricted login.
5. Verify the Auditor can read history, the Moderator cannot, the second Owner can access the portal API and the member can read their saved profile. Remove the temporary databases and login.

The two 503 responses in this rehearsal are deliberate checks. This tests database copy and access recovery on the same server. Off-site backup restoration, point-in-time recovery and restoring an external picture bucket remain deployment work. Never start a legacy authorization build against an activated RBAC database.

## PostgreSQL query plans

The [directory plans](QUERY_PLANS.json) contain only generated fixture data. Directory timings are medians of five local EXPLAIN ANALYZE runs on PostgreSQL 19.0 with 50,000 accounts and 40,000 profiles. The [audit benchmark](api/checks/audit_plans.py) used 100,000 synthetic events. Times describe local queries and exclude browser and network latency.

| Query | Selected plan | Time (ms) |
| --- | --- | ---: |
| Exact username | Index scan on uq_profiles_username | 0.003 |
| Directory first page | Ordered account index and profile primary-key lookup | 0.015 |
| Directory cursor after 40,000 rows | Same indexed join, starting at the cursor | 0.016 |
| Directory OFFSET 40000 | Sequential scans, hash join and sort | 16.420 |
| Substring search | Sequential scan and nested loop | 10.518 |
| Audit first page | ix_admin_events_time | 0.012 |
| Audit cursor | ix_admin_events_time | 0.468 |
| Target account | ix_admin_events_target_time | 0.015 |
| Request ID | ix_admin_events_request and sort | 0.010 |
| Rare action | ix_admin_events_action_time | 0.012 |

Cursor and offset queries returned identical rows. Keep cursor pagination. Revisit substring search with production data before adding an index.

## Reproduction

Run from api using the local development test environment. SOCK must identify a disposable-capable local PostgreSQL socket with the project's test roles. The operator creates and removes temporary databases and logins. No application database URL is required. Keep both repositories side by side. The browser check needs Chrome, esbuild and playwright-core on the Node module path.

```sh
python -m checks.run
python -m checks.admin_schema
python -m checks.admin_release
python -m checks.picture_browser
python -m checks.picture_http
python -m checks.picture_e2e
python -m checks.audit_plans
ruff check app tests checks
```

Run npm test and npm run build -- --webpack in each frontend. Run python -m checks.storage with PICTURE_STORAGE=local and PICTURE_ROOT pointing to a fresh private temporary directory. Use the isolated requirements-storage-test.txt environment for python -m checks.storage --emulator.

## Live Clerk verification · Passed

The portal requested an authenticator code when staff verification expired. After the Owner completed MFA, the directory loaded. The reviewer opened Audit history, inspected the successful identity check, then returned to the directory.

| Recorded time on 28 December 2026 (UTC) | PostgreSQL audit result |
| --- | --- |
| 16:23:07 | admin.me denied before verification |
| 16:23:24 | admin.me, directory.list and directory.stats allowed |
| 16:23:41 | audit.list allowed |
| 16:23:49 | audit.detail allowed and linked to the successful admin.me event through read_event_id |
| 16:23:54 | directory.list and directory.stats allowed again |

A read-only PostgreSQL check matched all eight events to one active Owner and the same Clerk subject. Eight distinct request IDs each had exactly one audit entry. No codes, identifiers or tokens are included here. The check changed no account, role, profile or picture.

## Remaining deployment checks

- Hosted staging. Verify the separate trusted origins with the actual deployment URLs, restricted staff hosting, shared rate limits, private object storage, backups and recovery. These belong to checkpoint 5.
