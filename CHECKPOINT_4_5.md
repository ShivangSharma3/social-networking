# Checkpoint 4.5 · Suspend and restore an account

**Local result** · Both commands are available in the separate staff portal. The tests used disposable accounts. No existing member was suspended during verification.

## 1. Why a valid JWT can still receive 403

Imagine Alice signed in at 10:00. A moderator suspends her at 10:01. Alice still has the same signed token. When she requests her profile, FastAPI can verify her identity successfully. It then reads the **current** account row in PostgreSQL. The suspended status ends the request before the profile is returned.

~~~text
Alice's request with a bearer token
    ↓
Clerk signature, origin and time checks
    ├─ Invalid → 401
    ↓ Valid subject
Resolve and lock the account in PostgreSQL
    ├─ Suspended → 403
    ↓ Active
Check ownership or staff permissions and execute the operation
~~~

The same restriction applies across sessions and devices. A new token for the same Clerk subject still resolves to the suspended account. PUT /v1/me uses insert-on-conflict-do-nothing, so signing in again cannot reset the status. The application keeps the profile, picture and role assignments intact. Once restored, a still-valid token can work again. Staff permissions additionally require recent MFA.

**What changes on screen?** The member app clears private data, the draft and the picture editor on a protected 403. Sign-out and retry remain available. An idle browser can still display previously delivered data until it makes a request. The API cannot recall a downloaded image or force a Clerk logout. A write that already acquired its shared account lock can finish before suspension commits.

## 2. Follow a staff action

Open the [staff portal](http://localhost:3001/) with recent MFA. For a disposable member, select **View → Suspend account**, add a case reference and justification, then choose **Review change → Confirm suspend**. The dialog displays the account ID so the operator can check the target. A successful change reloads the directory and totals. Reopen the suspended account to restore it using a new reason.

| Actor | Eligible target |
|---|---|
| Ordinary member or Auditor only | None |
| Moderator | An ordinary member, including a suspended member |
| Owner | Other accounts, including staff, while an active Owner remains |

Nobody can change their own status. A suspended staff account retains its assignments, so a Moderator cannot restore an Owner. Restoring a staff account reactivates retained roles. Review the role list before confirming. Role editing comes in 4.6.

### Request and response

Read GET /v1/admin/users/{account_id} for the current **access_version** and allowed_actions. The profile's version tracks profile edits independently.

~~~http
POST /v1/admin/users/{account_id}/suspend
Authorization: Bearer <staff-session-token>
Content-Type: application/json

{"version":7,"reason":"Confirmed spam in reviewed case 42"}
~~~

~~~json
{"status":"suspended","access_version":8}
~~~

Restoration calls POST /v1/admin/users/{account_id}/restore with version 8 and a fresh explanation. Success returns active at version 9. Supply a positive integer and a trimmed 1–500 character reason. Keep secrets and report contents out of reasons. The server rejects extra fields.

| Response | Meaning |
|---|---|
| 200 | Status and audit event committed together |
| 401 | Missing or invalid session, including a token from the member origin |
| 403 | Inactive actor, stale MFA, inadequate permissions or prohibited target |
| 404 | Authorized lookup of an absent account |
| 409 | Stale access version, invalid transition or an unsafe change |
| 422 | Malformed ID, version, reason or payload |
| 503 | Temporary database or identity-service failure |

Errors on these routes contain a safe error code, message and request_id matching X-Request-ID. After a timeout or conflict, reload current state before making another decision. A request ID helps trace an attempt. It cannot guarantee idempotency.

## 3. How the system prevents race conditions

**Race A · Two moderators both see active at version 7.**

| Order | Moderator A | Moderator B |
|---|---|---|
| 1 | Locks the policy guard | Waits for that guard |
| 2 | Locks actor and target in UUID order, rechecks authority and version | Waiting |
| 3 | Updates to suspended at version 8 and inserts the success event in the same transaction | Waiting |
| 4 | Commits and releases locks | Acquires locks, reads version 8, records conflict and returns 409 |

Even after those checks, the SQL update matches the expected old status and version. Only one request increments the version. An old restore decision also fails if somebody has changed roles in the meantime.

**Race B · Two Owners try to suspend each other.** A lock on just the target cannot protect a decision spanning several accounts. Status writers lock the same database guard first. After the first operation commits, the second actor is suspended and gets 403. The policy and database also check that an active Owner will remain. Ordinary profile reads skip the global guard.

**Race C · Alice edits her profile during suspension.** Member operations hold a shared row lock during their protected database transaction. The status change needs an exclusive lock. If the edit wins, it finishes first. If suspension wins, the waiting request sees the suspended status. Picture uploads recheck account state after external storage work, so a late upload cannot publish a replacement after suspension.

**Race D · Audit insertion fails.** The database function updates status and inserts the success event within one transaction. A constraint failure undoes the update and version increment. The existing savepoint pattern separately records expected refusals without keeping partial changes. Failed or denied commands do not save the submitted reason.

The guard serializes relatively rare access changes across API processes. This costs throughput on those operations. Stable UUID lock ordering also reduces deadlock risk when other requests touch the same accounts. See [PostgreSQL row locks](https://www.postgresql.org/docs/current/explicit-locking.html).

## 4. File-by-file reading order

### Backend

| File | What happens and why |
|---|---|
| [main.py](api/app/main.py) | Registers the new router under /v1. |
| [routes/v1/account_status.py](api/app/routes/v1/account_status.py) | Exposes separate suspend and restore commands. Uses StaffIdentity and maps known errors to the staff response contract without echoing inputs. |
| [schemas/admin_controls.py](api/app/schemas/admin_controls.py) | Reuses StatusChange, AccessResult and AdminError from 4.1. A caller cannot submit the actor, arbitrary new status or permissions. |
| [policies/routes.py](api/app/policies/routes.py) | Moves the two routes from planned to live. [The generator](api/checks/admin_contract.py) updates the [OpenAPI snapshot](api/contracts/admin.openapi.json). |
| [services/directory_service.py](api/app/services/directory_service.py) | Offers users.suspend or users.restore according to status and target policy. The command checks eligibility again. |
| [services/account_status.py](api/app/services/account_status.py) | Checks the displayed version, uses the existing [require_change policy](api/app/policies/admin.py) and calls the DAO. A rejected conditional update becomes 409. |
| [services/audited.py](api/app/services/audited.py) | Maps commands to permissions, owns the transaction and records expected refusals. Skips a duplicate success entry for status changes because the database function writes it. |
| [services/authorization.py](api/app/services/authorization.py) | Selects the locked guard and exclusive ordered account reads for access changes. Reads roles and checks MFA after waiting. Supplies the locked target version. |
| [dao/access_dao.py](api/app/dao/access_dao.py) | Invokes the two parameterized database functions through the caller's SQLAlchemy session. |
| [Alembic revision ab4507de9c21](api/migrations/versions/ab4507de9c21_account_status.py) | Adds lock_active_policy and change_account_status. The latter rechecks actor, target, active Owner, old status and version. It writes the new status, access version and event with actor, target, reason, before/after values and request ID. No existing row needs a backfill. |
| [runtime_privileges.py](api/app/runtime_privileges.py) | Grants execution of the two functions to the API login. Direct status and guard updates remain blocked. |
| [account_service.py](api/app/services/account_service.py) and [account_dao.py](api/app/dao/account_dao.py) | Existing enforcement for member operations. Read these to understand why a signed token still receives 403. |

The functions run with their owner's privileges. They use schema-qualified tables, a fixed search path and revoked PUBLIC execution. The database trusts the backend to supply the verified actor and check JWT and MFA. Protect the runtime credentials. A function is not a replacement for identity verification. See [PostgreSQL function security](https://www.postgresql.org/docs/current/sql-createfunction.html).

### Frontends

| File | Responsibility |
|---|---|
| Staff repository · app/admin/Directory.tsx | Displays the eligible action in the account dialog and refreshes results and totals after a successful change. |
| Staff repository · app/admin/StatusControl.tsx | Collects a reason, shows retained roles and the target ID, asks for confirmation and blocks double submission. A conflict or uncertain outcome requires reloading. |
| Staff repository · app/admin/client.ts | Requests an uncached staff token and sends only version and reason. Keeps support IDs on errors. Requesting a token does not refresh MFA. |
| [Member API client](web/app/profile/api.ts) | Signals a protected 403 to the current member component. |
| [Member.tsx](web/app/profile/Member.tsx) | Aborts pending work, unmounts private views and offers recovery. The message stays generic because a 403 can have multiple causes. |

## 5. Verification and operations

- [Status tests](api/tests/test_account_status.py) cover permissions, role retention, expired MFA, forged input, matching audit events, equal-version races, competing Owners, revocation while waiting, and forced audit failure.
- [Contract tests](api/tests/test_admin_contract.py), [directory tests](api/tests/test_directory.py) and [compiled client checks](api/checks/clients.cjs) verify live routes and permitted actions.
- [Restricted login rehearsal](api/checks/admin_schema.py) uses the same signed JWT throughout, compares restored profile fields and picture bytes, and checks the corresponding audit rows through a separate operator connection.
- [Chrome flow](api/checks/picture_browser.cjs) exercises both React clients with disposable identities, including denial and restoration. [Member tests](web/tests/profile.test.jsx) verify private draft removal. Staff tests/directory.test.jsx covers confirmation, failed requests and conflicts.

**Results** · 207 backend, 17 member and 14 staff tests passed. Both frontend production builds, Ruff, Chrome, restricted-login checks and Alembic drift checks passed. A pre-existing Starlette test-client deprecation warning remains.

**Release order for an existing 4.4 database** · Back up the target database, run alembic upgrade head as the migration owner, apply python -m app.runtime_privileges with the dedicated login name, verify alembic check and restart the API with the restricted runtime credentials. The local database has already been upgraded. A downgrade to 4.4 removes the functions and preserves suspended accounts and audit history. Never revert to a build that ignores suspended status.
