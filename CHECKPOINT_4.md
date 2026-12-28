# Checkpoint 4 · Complete admin controls

**4.1–4.5 implemented.** [Policy, tests and contracts](CHECKPOINT_4_1.md) are available. The current application has a staff directory, MFA-protected staff roles, audited picture removal and versioned suspension and restoration. Checkpoint 4 adds suspension, restoration, delegated authority and searchable history. The API draft is separate from the live routes. [The storage schema](CHECKPOINT_4_2.md) is ready. [Central authorization](CHECKPOINT_4_3.md) is active locally. The live Owner directory and totals checks passed in the separate staff portal.

## 1 · Follow a decision through the system

Suppose a moderator receives report 731 about Alice. They open her account, verify the target, choose Suspend and enter a reason. The API checks the moderator’s identity and current authority, then changes Alice’s status and records why in one transaction. Alice’s next protected request fails even if her token still verifies. A later restore preserves her profile and picture. The two decisions remain separate history entries.

~~~text
Next.js /admin on Vercel
  │ Clerk session JWT, target UUID, expected access version, reason
  ▼
FastAPI on Render
  ├─ Request middleware assigns a request ID
  ├─ Identity dependency verifies the Clerk token
  └─ Service opens a PostgreSQL transaction
       ├─ Policy checks actor status, MFA, permissions and target scope
       ├─ Account and role DAOs apply the conditional change
       ├─ Audit DAO appends the outcome
       └─ Commit together → return a narrow response
~~~

Keep the current modular monolith. An authorization decision must see committed changes on the next request. Use the primary PostgreSQL database for status and role checks. A worker or pub/sub message could be delayed or missed. Future email, cross-tab notifications or Clerk session revocation can use a transactional outbox if needed. Those side effects do not decide access.

## 2 · Separate identity, permissions and target scope

The verified Clerk subject identifies the actor. The route’s account UUID selects the target. Reject actor, permission and status overrides in request bodies. Derive effective permissions from current database assignments and a reviewed permission map in code. Require an active actor, a valid second-factor age within the existing 15-minute policy and an explicit permission on every admin request. Check again when submitting a form. Deny unknown actions and roles. See [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) and [Clerk session claims](https://clerk.com/docs/guides/sessions/session-tokens).

Proposed first release uses three fixed staff roles. A member has no staff assignment. Multiple roles combine their permitted actions. Target restrictions always apply.

| Action | Member | Moderator | Auditor | Owner |
|---|---|---|---|---|
| Manage own profile while active | Yes | Yes | Yes | Yes |
| Read directory and limited account details | — | Yes | — | Yes |
| Check picture status or remove with reason | — | Member targets | — | Other accounts |
| Suspend or restore with reason | — | Member targets | — | Other accounts |
| Read restricted audit history | — | — | Yes | Yes |
| Inspect and change staff roles | — | — | — | Other accounts only |
| Read someone else’s private picture or chat | — | — | — | — |

A staff account remains a staff target even when suspended. A moderator cannot restore a suspended owner. Nobody can change their own roles or status through admin routes. An owner can manage another owner only while an active owner remains. Proposal for the first release is to retain assignments during suspension, block all protected operations, and show the roles that restoration will reactivate. Allow an owner to revoke roles before restoring. Block new assignments to suspended targets. Access to future reported conversations requires a separate design.

## 3 · Define the data model and migration

| Existing or proposed object | Responsibility |
|---|---|
| accounts | Keep the UUID, Clerk subject and status. Constrain status to active or suspended after reviewing existing values. Add access_version starting at 1, incremented on every status or assignment change. |
| profiles | Keep the existing profile version independent. Editing a bio does not invalidate a pending access decision. |
| account_roles | Composite primary key (account_id, role), account foreign key and constrained role names. Index (role, account_id) to find owners. Permissions for each role live in version-controlled policy code. |
| admin_events | Preserve historical subject, event, target, timestamp and reason. Add request_id, actor_account_id, action, outcome and small typed change fields for old/new status or affected role and grant/revoke. Keep legacy rows readable. |
| admin_policy_guard | One seeded row used to serialize rare status and role mutations across all API processes and the operator command. |

**Migration sequence.** Expand with Alembic, validate existing statuses, preserve existing events and map legacy grants explicitly. Review which existing grant holders should become owners. Never silently give every existing admin permission to grant roles. Use an operator-only command to select the first active owner and assign appropriate roles to remaining staff. Fail cutover if no active owner exists or any grant is unresolved. Freeze legacy grant changes during cutover, switch all readers and writers together, and disable the old grant command. Remove obsolete structures only after verification. A rollback must preserve suspensions and avoid resurrecting revoked privileges. Test empty and populated databases, the previous revision, one Alembic head and schema drift.

## 4 · Make suspension and role changes safe

~~~
active ── suspend with reason ──► suspended
active ◄── restore with reason ── suspended
~~~

1. Verify the JWT and validate a strict request. Require a positive expected version and a trimmed reason of 1–500 characters. Use a report reference and brief justification. Keep private report contents out.
2. Open one service transaction. Lock the guard row first, then lock actor and target accounts in stable UUID order. Read current assignments after acquiring the locks. Recheck active status, MFA, permission, self-action and target restrictions.
3. Check the expected access version. Reject a stale decision or invalid transition with 409. Check the proposed result still has an active owner. Every administrative path, including operator changes, must obey this invariant after bootstrap.
4. Apply a version-checked update with a DAO. Increment access_version once. Append the audit entry with the same database session. Return only after commit. A failed audit insert rolls back the change. Do not call Clerk or object storage while holding locks.
5. For an authenticated request that is denied by policy or refers to a missing or stale target, commit a safe outcome event before returning the error. Invalid tokens and malformed requests may fail earlier. Count those separately without copying input. If a response gets lost, reload state and review history before any new decision.

**Why serialize?** Two owners could each try to demote the other. Two independent counts could both report two active owners. A shared guard makes the second transaction recheck the first committed decision. This trades some throughput on rare admin writes for a simple invariant. Ordinary member reads never acquire the global guard. See [PostgreSQL row locks](https://www.postgresql.org/docs/current/explicit-locking.html).

**Member requests.** Reuse [account_service.py](api/app/services/account_service.py) for provisioning, username availability, profiles and pictures. Provisioning must never reset a suspended account. Use shared account locks for protected writes, including profile creation and editing in [profile_service.py](api/app/services/profile_service.py). The existing picture service already rechecks around external storage I/O. Apply consistent locking to privileged writes so revocation and action have a defined order. A write that wins the lock can finish before suspension commits. A subsequent write must see suspension.

**Session behavior.** Suspension is an application access decision. Clerk may still authenticate the user. Return 403 on the next protected request, clear private UI state, and offer sign-out. Already delivered content cannot be withdrawn. Restoration lets a still-valid session work again under this proposal. Requiring a fresh sign-in after restoration would be a separate session policy.

## 5 · Proposed API and user interface

All paths below are relative to /v1/admin. Keep existing directory and picture routes. Return only the fields required by each permission.

| Method and path | Behavior |
|---|---|
| GET /me | Extend the existing response with permitted actions for rendering controls. Server checks remain authoritative. |
| GET /users/{id} | Extend account detail with access_version and permitted target actions. Restrict role names to owners. Keep the directory list narrow. |
| POST /users/{id}/suspend and /restore | Accept version and reason. Return new status and access_version. |
| POST /users/{id}/roles/grant and /roles/revoke | Owner only. Accept role, version and reason. Return updated assignments and access_version. |
| GET /audit | Restricted filtered history with a bounded page size and opaque cursor. |
| GET /audit/{event_id} | Restricted event detail including reason and permitted change summary. Audit this read too. |

Example suspension request for a target at access version 7

~~~json
{"version":7,"reason":"Repeated spam confirmed in report 731"}
~~~

Example committed response

~~~json
{"status":"suspended","access_version":8}
~~~

Return 401 for invalid sessions, 403 for failed authority, 404 for an authorized missing target, 409 for conflicts, 422 for invalid input and a safe 503 for temporary database failure. Show the server-generated request ID for support. Never automatically retry a mutation after an uncertain response.

Extend the existing directory (separate staff repository) detail dialog with status, permitted actions, the target name and ID, a reason and explicit confirmation. Owner-only role controls show the resulting permissions. An auditor can open history without loading directory data. A 403 clears restricted state. Distinguish suspension on the member’s own session from an admin permission denial. A 409 reloads the target and requires fresh confirmation.

## 6 · Protect and query audit history

A useful event answers who acted, on whom, what changed, when, why, with what result and under which request ID. The server supplies actor, outcome, request ID and time. A request ID correlates events and logs. It does not prevent duplicate writes. The version check handles stale submissions.

Use the existing [audit DAO](api/app/dao/admin_dao.py) for writes. Require reasons for successful status and role changes, alongside existing picture removal. Keep reasons out of general application logs. Exclude tokens, request bodies, image keys, private messages and unnecessary profile fields. Do not expose raw Clerk subjects in the UI. Label unknown legacy data explicitly. Audit history reads once per request without recursively auditing the audit insert.

List newest events first using (created_at, id) as a stable cursor. Support actor, target, action, outcome, request ID and UTC date range filters. Keep filters fixed during pagination. Start with the ordering index, target plus ordering and request ID lookup. Add further indexes based on EXPLAIN ANALYZE with representative data. Insert the read event after selecting the page, then commit before returning results.

Use separate migration and runtime database roles. Allow only needed INSERT and restricted SELECT on events. The runtime must not own the table or inherit UPDATE, DELETE, TRUNCATE or schema-changing privileges. Verify with the actual runtime role. Append-only runtime access does not protect against a database owner or forged inserts from a compromised writer. Stronger integrity can use an independently controlled archive later. Define retention and access reviews before accepting real reports. See [OWASP logging guidance](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html).

## 7 · Implementation checkpoints

| Step | Build | Pass condition |
|---|---|---|
| 4.1 ✓ | Inventory existing routes, define permissions, target rules, error and response contracts, and write policy tests. | Every protected route has an explicit policy. Unknown actions, self-actions and moderator actions on staff fail. |
| 4.2 ✓ | Add Alembic revisions, models, DAOs, role mapping, first-owner bootstrap and database privileges. | Empty and populated upgrades preserve events and access. Invalid cutover fails safely. Runtime audit edits fail. |
| 4.3 ✓ | Centralize active-account, MFA and permission enforcement on existing routes. Switch to reviewed roles and disable legacy grants. Close the profile-write race. | Previously issued JWTs cannot bypass a suspension or role revocation. Provisioning preserves suspension. |
| 4.4 ✓ | Add request IDs and a shared transaction pattern for new and existing admin actions. | Simulated audit failure rolls back writes. Denials remain recorded. Secrets never enter event data. |
| 4.5 ✓ | Build suspend and restore APIs with reasons, guard locking and version checks. | Access changes on the next request. Restoration preserves profile and picture. Concurrent stale decisions fail. |
| 4.6 ✓ | Add owner-only grant and revoke APIs and verify legacy authorization paths stay disabled. | Simultaneous owner changes cannot leave zero active owners. Revocation takes effect on the next request. |
| 4.7 ✓ | Implement filtered audit list, event detail, cursor pagination and audited reads. | Authorized reviewers can follow a case across pages. Members and moderators cannot read history. |
| 4.8 ✓ | Extend the admin UI and member suspension state. | Browser tests cover confirmation, reason validation, stale versions, MFA expiry, role changes and clearing restricted data. |
| 4.9 ✓ | Run integration, concurrency, migration, recovery and query-plan tests. | Demonstrate the full lifecycle with two owners, a moderator, auditor and member. Record local evidence and hosted checks still required. |

See [request IDs and transactional audit logging](CHECKPOINT_4_4.md). See [suspension and restoration](CHECKPOINT_4_5.md). See [staff role management](CHECKPOINT_4_6.md). See [audit history and filtering](CHECKPOINT_4_7.md). See [staff and member session recovery](CHECKPOINT_4_8.md). See the [4.9 release rehearsal and verified live Owner access](CHECKPOINT_4_9.md). Keep shared rate limits and hosted release hardening in checkpoint 5.
