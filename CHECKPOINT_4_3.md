# Checkpoint 4.3 · Centralized authorization and safe activation

## Local activation record

1. The sole active legacy administrator became the sole Owner. The account access version advanced from 1 to 2. The second account has no staff roles.
2. The old API stopped before activation. Both role.grant.allowed and rbac.activate.allowed matched the selected account and their respective policy guard request IDs.
3. PostgreSQL rejected a legacy read by the API login and a zero-row legacy update by the operator with SQLSTATE 42501. The historical grant remains frozen. Alembic reported ed430b9ac631 at head and no schema drift.
4. The restarted API returned 200 for health and 401 for anonymous admin identity and directory requests. The restricted-login rehearsal, 193 backend tests and 24 frontend tests passed.
5. **Verified.** After an earlier denial, the live Owner session loaded the standalone portal on port 3001. Both directory.list.allowed and directory.stats.allowed matched the Owner.

## Activation model

**Implementation verified on disposable PostgreSQL databases.** Deployment has two distinct milestones. Installing the migration adds the activation marker. Activating a reviewed assignment plan switches staff authority. A newly started 4.3 API denies staff access until activation. Member operations continue to use the active-account policy.

## 1 · Trace a request

Suppose a moderator asks to remove Alice’s picture. FastAPI verifies the Clerk session through the existing [identity dependency](api/app/dependencies/auth.py). A valid token establishes identity. The caller cannot select the acting administrator by supplying a role or account ID.

1. [authorization.py](api/app/services/authorization.py) checks the activation marker, looks up the actor by verified subject and acquires shared account locks in UUID order. It rechecks identity on the locked row, then loads current roles. The transaction stays open through the protected action and audit insert.
2. [The 4.1 policy](api/app/policies/admin.py) combines current staff roles, checks active status, and adds elapsed whole minutes since token issuance to the second-factor age. The maximum accepted age is 15 minutes. Roles in a JWT or browser state confer no authority.
3. The permission check precedes a missing-target error. An unauthorized caller receives 403 even for an unknown UUID. Only a permitted caller can receive a 404. Self-moderation is denied. A moderator can act on ordinary members. An owner can act on other staff. A suspended staff target still counts as staff.
4. [moderation.py](api/app/services/moderation.py) requires pictures.status for inspection and pictures.remove for removal. It compares the profile version and commits the audit event and cleanup trigger in the same transaction. Denied attempts are recorded before returning the error.
5. A subsequent request resolves permissions again, including when the caller reuses an unexpired JWT. This protects future requests. It cannot withdraw bytes already delivered.

## 2 · Understand the other files

| Files | Responsibility |
|---|---|
| [admin_service.py](api/app/services/admin_service.py) and [admin routes](api/app/routes/v1/admin.py) | GET /v1/admin/me returns the actor ID, active status and effective permission names. An auditor can read this endpoint but cannot browse the directory. |
| [directory_service.py](api/app/services/directory_service.py) and [directory_dao.py](api/app/dao/directory_dao.py) | List, search, stats and detail require users.read. Lists stay narrow. Detail adds access_version and scope-checked picture actions. Only the owner response model includes target role names. A separate audited status request still determines picture presence. |
| [account_service.py](api/app/services/account_service.py) and [account_dao.py](api/app/dao/account_dao.py) | Account lookups for the member path hold shared locks until transaction end, including repeated provisioning. Both profile creation and modification inherit this behavior through their existing calls. |
| [Picture dependency](api/app/dependencies/pictures.py), [routes](api/app/routes/v1/pictures.py) and [picture service](api/app/services/picture_service.py) | Defer opening storage until after authorization. Recheck identity and state around external operations. A suspended account should receive 403 even when the storage client cannot open. |
| Directory.tsx (separate staff repository) and client.ts (separate staff repository) | Use allowed_actions to hide moderation for restricted targets. The portal waits for an explicit picture permission. The API rechecks every action. |
| [Guard model](api/app/models/admin.py) and [Alembic revision](api/migrations/versions/ed430b9ac631_activate_rbac.py) | Add activation_id, require a prior bootstrap, freeze legacy grant writes when active and couple role edits to account locks. Refuse downgrade after activation. |
| [access_dao.py](api/app/dao/access_dao.py) and [admin_dao.py](api/app/dao/admin_dao.py) | Read the marker and current roles, lock rows, record activation and remove the previous grant lookup and writer. |
| [role_bootstrap.py](api/app/services/role_bootstrap.py), [role_cli.py](api/app/role_cli.py) and [operator_cli.py](api/app/operator_cli.py) | Keep preview, staging and explicit activation separate. Close bootstrap after activation. The old grant command exits without changing the database. |
| [runtime_privileges.py](api/app/runtime_privileges.py) | Give the runtime read access to the activation marker and assignments. Remove legacy grant reads. The API still cannot assign roles or change status directly. |

## 3 · Perform a reviewed cutover

Use a maintenance window. The old API binary knows only legacy grants. Drain and stop **all** old API processes before activating. Do not run both versions concurrently. Use the operator connection in an isolated shell. Never start the API or worker from that shell.

From api in the backend Python environment, use the actual approved internal account UUID, the exact same assignment arguments for every command, and a dedicated API login. The example assumes one legacy administrator. Additional legacy accounts require explicit --moderator or --auditor entries. Use --fresh only when there are zero legacy grants and the sole first owner already has an active member account.

~~~sh
(
  set -e
  set -a
  source .env.operator
  set +a
  alembic upgrade head
  alembic check
  python -m app.role_cli --owner "$OWNER_UUID" --reason "Reviewed owner assignment"
)
~~~

After confirming the preview, stage the plan with the same command plus --apply. Verify the staged owner and remaining assignments. In the drained maintenance window run the following with the same operator environment.

~~~sh
python -m app.role_cli --owner "$OWNER_UUID" --reason "Approved RBAC switch" --apply --activate
python -m app.runtime_privileges "$API_LOGIN"
~~~

The activation transaction locks the single guard row, stabilizes both legacy and role tables, and locks the selected accounts in UUID order. It compares grant IDs, staged assignments and recorded count and requires exactly one active initial owner. It writes activation_id and the rbac.activate.allowed audit event together. The trigger then rejects INSERT, UPDATE, DELETE and TRUNCATE on legacy grants. The old rows remain for historical comparison. The 4.3 API never unions them with roles.

If validation or audit insertion fails, activation rolls back. Review drift before retrying. If activation commits but privilege setup or startup fails, keep the old API offline, fix the runtime grants and roll forward. A downgrade to legacy authorization could revive revoked access.

Restart with the restricted runtime environment. Check a fresh MFA session on /v1/admin/me, an authorized directory request and a denied member request. The later role-management and suspension APIs remain separate checkpoints. In production, withhold public onboarding until appropriate administrative recovery procedures are available.

## 4 · Why the race tests matter

**Suspension wins first.** The status update holds a conflicting row lock. A waiting member edit reads the committed suspended state and returns 403 without modifying the profile. Re-provisioning cannot reset the account.

**Profile edit wins first.** Its shared account lock prevents a suspension from committing halfway through the write. The edit can finish first. Once suspension commits, the next protected request fails. Two normal profile edits can still proceed to the existing optimistic profile version check.

**Role revocation wins first.** A role mutation takes an exclusive lock on the corresponding account. The waiting admin request reads roles in a separate SQL statement after acquiring its shared lock. Under the project's PostgreSQL READ COMMITTED transactions it sees the committed revocation. The same ordering protects moderator target classification against concurrent staff assignments. Using one UUID order reduces deadlock risk. The offline guard and table locks do not serialize ordinary member traffic.

**External storage.** Avoid holding database locks across object transfers. The picture service uses short transactions with fresh checks before attachment or returning an image. The worker reclaims abandoned files.

## 5 · Reproduce the evidence

Use the local disposable cluster and installed test dependencies described in [4.2](CHECKPOINT_4_2.md) and [3.8](CHECKPOINT_3_8.md). Never point tests at member data.

- [test_enforcement.py](api/tests/test_enforcement.py) uses pg_blocking_pids to observe a real waiting transaction and FOR UPDATE NOWAIT from an independent connection to prove locks are still held at the profile write. It checks scope, combined roles, stale MFA, spoofed role claims and suspended sessions.
- [test_access_schema.py](api/tests/test_access_schema.py) verifies staging alone grants nothing, simulates an audit failure, then checks activation and revocation. [api_helpers.py](api/tests/api_helpers.py) creates staff fixtures only in the dedicated test environment. The account, directory and picture regression tests now use those fixtures.
- [admin_schema.py](api/checks/admin_schema.py) verifies legacy drift rejection, blocked old writes and downgrades, a real restricted API login and denial after revocation while the old grant still exists.
- [run.py](api/checks/run.py) and [clients.cjs](api/checks/clients.cjs) run the compiled application clients through restart and revocation. The benchmark and unit tests use a separate database. [picture_e2e.py](api/checks/picture_e2e.py) and [picture_browser.py](api/checks/picture_browser.py) bootstrap a test owner through the operator CLI.
- directory.test.jsx (separate staff repository) checks that restricted account details hide the picture controls.

The final runs passed 193 backend tests, 24 frontend tests, Ruff, TypeScript, the production build, restricted-login HTTP checks, storage recovery and the Chrome rehearsal. The Chrome check used signed local identities and a test Clerk UI provider. One existing Starlette test-client deprecation warning remains.
