# Checkpoint 4.6 · Staff permissions

Imagine you want Alice to review profile pictures for one week. As an Owner, grant her Moderator. When the week ends, revoke Moderator. Both actions are manual. Alice keeps her member profile and can keep using the same signed Clerk session. The next protected request applies her current permissions.

## 1. Understand the three roles

| Role | What it gives someone |
| --- | --- |
| Moderator | Directory access, member suspension and restoration, and picture moderation. Staff accounts are protected from Moderator changes. |
| Auditor | Staff identity and permission to read audit history. The history API and viewer are still planned. |
| Owner | Both sets of permissions plus management of other accounts' roles, including Owner. |

A member starts with no staff roles. PostgreSQL holds one row per account and role. [admin.py](api/app/policies/admin.py) combines the permissions of all assigned roles. Removing Moderator from someone who still holds Owner leaves them able to moderate. Removing their final role ends staff access. Suspension blocks protected access even if assignments remain.

## 2. Make one change in the staff portal

1. Sign into the [local staff portal](http://localhost:3001) as an active Owner with a second factor verified within 15 minutes.
2. Open **View** for a different account. Check its account ID. Your own account has no role-change controls.
3. Choose **Grant moderator**. Check the proposed assignments and enter a short reason, such as “Cover picture reviews for case 46”. Leave credentials and unnecessary personal information out of the log.
4. Choose **Confirm grant**. Reopen the account for the current assignments. Use **Revoke moderator** and a new reason to remove that assignment.
5. Treat **Grant owner** as a transfer of full administrative power. The recipient can remove your own Owner assignment. For a handover, add the second Owner, have them verify access, then have them revoke the first Owner if needed.

The staff UI lives in the separate network-admin repository. The file paths below are relative to that repository.

- `app/admin/Directory.tsx` opens account details and refreshes the directory after a change.
- `app/admin/RoleControl.tsx` uses allowed actions, shows the proposed roles and Owner warning, requires a reason, and blocks double submission. A suspended account can lose retained roles before restoration. It cannot gain new ones.
- `app/admin/client.ts` asks Clerk for a fresh token, sends a single command, and surfaces a request ID on errors. A refreshed token still needs recent MFA. A denial clears restricted details.

## 3. Follow the HTTP request

[Directory service](api/app/services/directory_service.py) returns assignments to Owners and filters actions for this target. Suppose Alice has no roles and access version 7. The portal sends this example request with a Clerk bearer token in the Authorization header.

```http
POST /v1/admin/users/{alice_uuid}/roles/grant
Content-Type: application/json

{"role":"moderator","version":7,"reason":"Cover picture reviews for case 46"}
```

```json
{"status":"active","access_version":8,"roles":["moderator"]}
```

To undo that grant, post to `/v1/admin/users/{alice_uuid}/roles/revoke` with the latest version, role and a new reason. A successful revoke advances version 8 to 9 if no other access change intervened.

- [account_status.py](api/app/routes/v1/account_status.py) handles both POST routes and shares the status endpoints' error handling. [admin_controls.py](api/app/schemas/admin_controls.py) accepts one known role, a positive version and trimmed reason. Extra fields such as a caller-supplied actor ID fail validation.
- [routes.py](api/app/policies/routes.py) maps these endpoints to the grant and revoke permissions. [admin_contract.py](api/checks/admin_contract.py) and [admin.openapi.json](api/contracts/admin.openapi.json) describe which operations are live.
- [authorization.py](api/app/services/authorization.py) finds the actor using the verified Clerk subject. It locks the access policy and account rows, reads current status and roles, then checks authority and MFA. A role string in a JWT or an edited browser button grants no authority.
- [staff_roles.py](api/app/services/staff_roles.py) compares the displayed version with the locked version, calls the shared policy, and returns updated assignments. Both grant and revoke require another active Owner acting on a distinct target.

## 4. Save the role and evidence together

[access_dao.py](api/app/dao/access_dao.py) calls the PostgreSQL function installed by [migration b946de180af2](api/migrations/versions/b946de180af2_staff_roles.py). [runtime_privileges.py](api/app/runtime_privileges.py) grants the API login execution of the function while denying direct role inserts, updates and deletes. The function has a fixed search path and no public execution privilege. The API remains responsible for binding the actor ID to a verified Clerk session and checking MFA.

The function rechecks the distinct active Owner and target, inserts or deletes one assignment, increments the target's access version and inserts one audit event. The event records the actor, target, role, action, outcome, reason and request ID. A failed audit insert rolls back the entire change.

[audited.py](api/app/services/audited.py) owns the surrounding transaction. On an expected policy denial or conflict it rolls back the attempted operation to a savepoint. [admin_dao.py](api/app/dao/admin_dao.py) records the refusal with the attempted role and no submitted reason. Successful changes already have an event from the function.

## 5. Why the last active Owner survives

Imagine A and B are the only active Owners and both press **Revoke owner** against each other.

1. A gets the shared policy guard first. B waits. Account rows are locked in UUID order. Suspension and restoration follow the same locking order.
2. A is still an active Owner. Two active Owners exist. A removes B's assignment and commits the audit event with it.
3. B acquires the guard and the server reads B's roles again. B has lost permission. B receives HTTP 403. A remains active.

The policy also rejects any change that would remove the sole active Owner. Self-management is forbidden. The database function requires a different, active Owner to survive the change. Suspended Owners do not count. These protections cover the application paths. A privileged database operator must still protect direct database access. Losing the sole Owner's MFA device requires account recovery.

The guard serializes staff access changes across accounts. This is a reasonable cost for infrequent administration. The version check solves a different problem. An Owner can leave an old page open while someone else changes that account. A stale submission gets HTTP 409 even if the caller still holds permission.

## 6. Handle failures

| HTTP result | What to do |
| --- | --- |
| 401 | Sign in again. |
| 403 | Check current authority, account status, target and recent MFA. |
| 404 | Reopen the directory to find the account. |
| 409 | Reload before reviewing again. Duplicate grants, missing assignments, suspended grants and stale decisions can conflict. |
| 422 | Correct the role, version or reason. |
| 503 or lost response | Check the current assignment before deciding whether another request is needed. Keep the request ID. |

## 7. Verification

- [test_staff_roles.py](api/tests/test_staff_roles.py) exercises the same JWT before and after changes, role combinations, forged claims, stale MFA, self-actions, suspended accounts, stale decisions, concurrent suspension and failed audit writes.
- [checks/admin_schema.py](api/checks/admin_schema.py) exercises upgrade and downgrade on disposable data, restricted database privileges, frozen legacy grants and the two-Owner race. One request succeeded and one received 403. Exactly one active Owner remained.
- [test_admin_contract.py](api/tests/test_admin_contract.py) and [clients.cjs](api/checks/clients.cjs) verify route coverage and client expectations. The staff repository's `tests/directory.test.jsx` covers the confirmations, errors and permission visibility.
- [picture_browser.cjs](api/checks/picture_browser.cjs) drives Chrome through both React clients with a local test identity provider. An Owner granted and revoked Auditor before the suspension and picture checks.

Local checks passed with 212 backend tests, 20 staff portal tests, 17 member tests and a staff production build. The local migration and permission setup preserved all existing assignments, statuses and versions. The next step is checkpoint 4.7, filtered audit history for Owners and Auditors.
