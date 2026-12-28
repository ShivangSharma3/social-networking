# Checkpoint 4.1 · Authorization policy and API contracts

**Completed locally.** The policy is executable Python. The API document is a draft. Running routes still use the existing admin grant checks. No account was promoted, no database table was changed and no new endpoint was registered. Role persistence is 4.2. Server integration starts in 4.3.

## Step 1 · Inventory every published operation

[app/policies/__init__.py](api/app/policies/__init__.py) defines the package boundary. [routes.py](api/app/policies/routes.py) maps HTTP method and path together because GET and PUT can have different rules for the same path. LIVE records the intended policy for all 16 operations in the current FastAPI schema. PLANNED records six new operations.

| Current operation | Intended rule |
|---|---|
| GET /healthz | Public health check |
| PUT /v1/me | Provision the verified subject only. Existing suspension survives provisioning. |
| GET /v1/me, GET username availability | Active member |
| GET, POST and PATCH /v1/me/profile | Active member, own account |
| GET, PUT and DELETE /v1/me/profile/picture | Active member, own picture |
| GET /v1/admin/me | admin.read |
| GET /v1/admin/users, /stats and account detail | users.read, limited fields |
| GET picture status and POST removal under an admin target | pictures.status or pictures.remove, plus target checks |

The inventory is checked against the published API schema. It is a review aid. Adding an entry alone cannot enforce a route at runtime. Operator commands are outside HTTP and need their own cutover controls.

## Step 2 · Translate roles into permissions

[admin.py](api/app/policies/admin.py) defines Role and Permission as string enums. A role is a reusable set of actions. A permission names one action. A member has an empty set of staff roles.

| Assignment | Effective staff permissions when active with fresh MFA |
|---|---|
| Member | None |
| Moderator | admin.read, users.read, users.suspend, users.restore, pictures.status, pictures.remove |
| Auditor | admin.read, audit.read |
| Moderator and auditor | Union of both sets, with duplicate admin.read removed |
| Owner | All of the above plus roles.grant and roles.revoke |

The mapping and permission sets are immutable. There is no wildcard permission. The policy expects validated Role values loaded by the backend. An unknown assignment fails closed even when paired with a valid owner role. A UI cannot supply trusted actor facts. See [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html).

## Step 3 · Decide whether an action is allowed

Consider a moderator suspending a member. The service will obtain the actor from the verified JWT subject and load the target by UUID. Both snapshots must come from current database state.

1. **Identity.** Existing JWT verification handles the signature, issuer, expiry and origin. Actor is a policy input, never a substitute for verifying a token.
2. **Freshness.** fresh_mfa checks the second entry of Clerk’s fva claim and counts additional whole minutes since iat. Age 15 plus 59 seconds passes. Age 15 plus 60 seconds fails. Missing, negative second age, malformed or future-issued claims fail. The clock is an explicit input so tests are deterministic. See [Clerk session claims](https://clerk.com/docs/guides/sessions/session-tokens).
3. **Permission.** permissions returns an empty set for inactive accounts or stale MFA. require raises AccessDenied if the action is absent, unknown or incorrectly scoped.
4. **Target.** A moderator may manage regular members only. A suspended staff account still counts as staff. Owners may manage other staff. Self-directed moderation and role changes fail. Directory reads use a limited projection. No staff role includes private picture bytes or chat access.
5. **Transition.** require_change rejects repeat suspension, restoration of an active account, duplicate grants, missing revocations and new grants to suspended accounts. Existing roles can be revoked while a target is suspended. Restoration reactivates remaining assignments. Removing the last active owner fails.

Try this policy-only example in Python from api with the backend environment activated.

~~~python
from uuid import uuid4
from app.policies.admin import Account, Actor, Permission, Role, require_change

now = 1_700_000_000
staff = Account(uuid4(), "active", frozenset({Role.MODERATOR}))
actor = Actor(staff, [3, 1], now)
member = Account(uuid4(), "active", frozenset())

require_change(actor, Permission.SUSPEND, member, now=now, active_owners=1)
~~~

Success returns None and changes no data. Try replacing member with staff to observe AccessDenied. Change the member status to suspended to observe AccessConflict. The future service must lock rows, reload assignments, check access_version and count active owners in one transaction. This pure check cannot serialize concurrent writes.

## Step 4 · Validate the API boundary

[admin_controls.py](api/app/schemas/admin_controls.py) defines the Pydantic contracts. StatusChange accepts a strict positive integer version and a trimmed reason of 1–500 characters. RoleChange adds a known staff role. Extra fields are rejected. The role in a grant body describes the requested assignment to the target. It has no effect on the actor’s permission to grant it.

~~~http
POST /v1/admin/users/{account_id}/roles/grant
Content-Type: application/json

{"version":7,"role":"auditor","reason":"Approved access request 731"}
~~~

Example committed result for a member receiving their first role

~~~json
{"status":"active","access_version":8,"roles":["auditor"]}
~~~

AdminMe returns effective permissions. AccountDetail has a narrow field list. Only OwnerAccountDetail contains role names. AuditSummary excludes the reason and raw identity-provider subject. AuditDetail adds reason and typed change fields. AuditFilters allows bounded pagination and timezone-aware dates with an inclusive start and exclusive end. Legacy event fields can be absent where historical data does not exist.

[admin_contract.py](api/checks/admin_contract.py) generates [admin.openapi.json](api/contracts/admin.openapi.json) without starting the server. It documents only the proposed changes. The current directory list, statistics and picture routes retain their existing contracts.

| Operation under /v1/admin | Body | Success type |
|---|---|---|
| GET /me | — | AdminMe |
| GET /users/{account_id} | — | AccountDetail or OwnerAccountDetail |
| POST /users/{account_id}/suspend or /restore | StatusChange | AccessResult |
| POST /users/{account_id}/roles/grant or /roles/revoke | RoleChange | RolesResult |
| GET /audit | AuditFilters in query | AuditPage |
| GET /audit/{event_id} | — | AuditDetail |

The draft uses 401 INVALID_SESSION, 403 ACCESS_DENIED, 404 NOT_FOUND, 409 ACCESS_CONFLICT, 422 INVALID_REQUEST and 503 SERVICE_UNAVAILABLE. AdminError includes a server-generated request ID. Future handlers must map exceptions and produce those responses. Existing endpoints still use their current error shapes.

## Step 5 · Test independent expectations

[Policy tests](api/tests/test_admin_policy.py) enumerate all eight combinations of three staff roles, nine permissions and five target contexts. They compare 360 decisions with an independently written expectation matrix. Additional tests cover MFA age boundaries, unknown values, denied self-actions, suspended staff, restoration and last-owner protection.

[Contract tests](api/tests/test_admin_contract.py) compare the current FastAPI operation inventory with LIVE, check bearer declarations and verify a separate reviewed permission matrix. They validate the draft using FastAPI’s OpenAPI model, resolve references, compare regenerated content and reject invalid bodies and filters. These tests cannot prove enforcement on routes that are still planned.

From api, with the project dependencies installed, regenerate the draft and run the focused tests. The existing pytest setup requires TEST_DATABASE_URL pointing to a dedicated migrated test database. Never use the development or production database for the full suite.

~~~sh
python -m checks.admin_contract
python -m pytest -q tests/test_admin_policy.py tests/test_admin_contract.py
ruff check app checks tests
~~~

**Verified locally.** 41 new test cases and 137 existing tests passed against a disposable PostgreSQL setup. Ruff passed. One existing Starlette test-client deprecation warning remains. No migration or live Clerk change was needed.
