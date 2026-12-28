# Checkpoint 4.2 · PostgreSQL roles and first-owner provisioning

**Implemented locally.** Alembic revision `ca15a004d067` expands the database from `fa677f386c95`. The migration creates no role assignments. Existing HTTP authorization still uses admin_grants. Assignments become authoritative only after a separately verified 4.3 cutover.

## Step 1 · Separate the two versions

[app/models/account.py](api/app/models/account.py) adds a positive integer access_version with a database default of 1. It limits status to active or suspended. [app/models/__init__.py](api/app/models/__init__.py) registers all the tables with the shared SQLAlchemy Core metadata that Alembic inspects.

Suppose a profile is at version 12 and its account at access version 1. Saving a bio advances the profile to 13. Assigning two staff roles in one reviewed operation advances access_version once to 2. The profile stays at 13. A later administrative request based on version 1 must reload. The access DAO compares the expected version and increments it in the same UPDATE.

## Step 2 · Model staff access and history

[app/models/admin.py](api/app/models/admin.py) defines the following tables.

| Table | Design and reason |
|---|---|
| admin_grants | The old grant remains intact throughout this checkpoint. Every grant still confers the old privileges until cutover, even when a narrower future role has been staged. |
| account_roles | Each row links one internal account UUID to owner, moderator or auditor. The composite key (account_id, role) prevents duplicates. The reverse index (role, account_id) supports owner lookups. A restrictive foreign key blocks deletion of an assigned account until staff access is reconciled. Regular members have zero rows. |
| admin_policy_guard | One seeded row with id 1, a bootstrap request UUID and a legacy count. The check and primary key allow at most one row. The runtime cannot delete it. A missing row aborts initialization. |
| admin_events | Preserves the old subject, event, target, reason and timestamp. New fields capture actor_account_id, request_id, action, outcome, previous_status, new_status and affected_role. Historical UUIDs survive later account deletion. |

Indexes support stable chronological pagination by (created_at, id), target-specific timelines and lookup by non-null request ID. A request ID can group several audit rows. Each row has its own event ID. Legacy events remain readable without inventing old identities or request IDs. Structured success events for role, status and picture changes require a target and reason. Status changes also require the correct old and new states. Role changes require the affected role.

## Step 3 · Expand with Alembic

[The migration](api/migrations/versions/ca15a004d067_stage_admin_access.py) freezes the SQLAlchemy definitions at this revision. It checks legacy statuses under a lock, creates the tables and indexes, seeds the guard, adds constraints, and installs a statement trigger rejecting UPDATE, DELETE and TRUNCATE on history. Unsupported statuses stop the upgrade so an operator can review them. PostgreSQL rolls back the transaction on failure.

The migration uses a five-second lock acquisition timeout. It builds indexes in the transaction. Rehearse the maintenance window on a staging copy before using it on large tables. An unused expansion can be downgraded to the previous revision. After initialization, structured history, role assignments or changed access versions, downgrade refuses to discard data. Preserve the database and use a reviewed forward migration instead.

## Step 4 · Follow the DAO transaction

[access_dao.py](api/app/dao/access_dao.py) locks the guard, reads legacy IDs under a table lock, locks accounts in UUID order, reads role sets, counts active owners, grants and revokes roles, advances access_version and marks initialization. These are persistence operations. Authorization and transaction ownership belong to the caller. If advance returns None, roll back related writes. The DAO alone does not enforce the last-owner rule.

[admin_dao.py](api/app/dao/admin_dao.py) records a structured event for every initial assignment. The subject identifies the PostgreSQL operator login. actor_account_id stays empty because the operation has no signed-in app actor. A shared database login identifies the login only. Use individually attributable operators and ticket references in production.

[admin_service.py](api/app/services/admin_service.py) serializes legacy grant changes with bootstrap using the guard. Its operator path also takes an exclusive account row lock. Protected moderation already holds a shared lock on that actor’s account. This coordinates the two paths while the runtime has read-only access to admin_grants. Use the service for all grant writes. See [PostgreSQL row locks](https://www.postgresql.org/docs/current/explicit-locking.html).

## Step 5 · Preview and provision the first owner

[role_cli.py](api/app/role_cli.py) is an offline operator command. [role_bootstrap.py](api/app/services/role_bootstrap.py) validates the whole plan inside one transaction. No public signup, first login, JWT claim or HTTP endpoint grants ownership.

1. Identify the intended owner using the internal UUID visible in account details. The legacy operator command takes a Clerk subject, while this command takes account UUIDs. Review each current grant with its operator.
2. For an existing installation, name exactly one owner from the current grants. Map every other granted account explicitly using repeatable --moderator and --auditor arguments. The same person can hold both. A suspended, unknown, extra or omitted account blocks the entire plan. An obsolete grant needs an explicit separate review before provisioning.
3. The default invocation validates without writes. Use --apply only after reviewing the complete mapping. The command locks the guard and legacy table, rechecks current accounts, writes assignments and audit records, increments each affected account’s access version once, verifies one active owner, then stores the request ID and legacy count. All changes commit together.
4. Repeating the same assignments returns Already staged without duplicate events or version increments. A different plan, pre-existing uninitialized roles or grant drift fails closed. The bootstrap command is not an ongoing role editor.
5. On a new installation with zero grants, an existing active account can be selected explicitly using --fresh with just --owner. This stages its role. It does not create a legacy login grant.

Example from api with the Python environment activated. Replace the example UUIDs with a reviewed mapping. Remove the moderator argument for a single existing administrator. The subshell keeps the operator connection out of the API process.

~~~sh
(
  set -a
  source .env.operator
  set +a
  python -m app.role_cli \
    --owner 00000000-0000-0000-0000-000000000001 \
    --moderator 00000000-0000-0000-0000-000000000002 \
    --reason "Reviewed assignments for ticket 42"
)
~~~

**Cutover boundary.** An old operator can still change a legacy grant after the transaction ends. In 4.3, freeze legacy changes, recheck the entire mapping and active owner count under the guard, switch all readers and writers together, then disable legacy writes. If staging differs from the reviewed plan, stop and reconcile explicitly. Never fall back to the union of legacy and new permissions.

## Step 6 · Use separate database identities

[app/runtime_privileges.py](api/app/runtime_privileges.py) is a deployment command for a dedicated, pre-created, non-privileged login on the public schema. It resets direct grants on this app’s tables for that login, then verifies sensitive privileges. The operator runs it after upgrading the schema. Never target a shared login. Table ownership gives powers beyond ordinary grants, so keep the migration login away from API and worker processes. See [PostgreSQL privileges](https://www.postgresql.org/docs/current/ddl-priv.html).

On this workstation the API and worker read the restricted database URL from ignored api/.env. Ignored api/.env.operator contains only the migration connection. Both files are owner-readable and owner-writable. Keep the operator URL out of deployment runtime variables. The API can append events but cannot read or rewrite history, edit legacy grants, assign roles or change account status. It has a narrow update privilege on access_version to support PostgreSQL row locking. Later endpoints will need reviewed privileges. This separation is a database safeguard. A database owner can disable triggers, and an authorized writer could still insert misleading events.

## Step 7 · Verify

[tests/test_access_schema.py](api/tests/test_access_schema.py) checks constraints, stale versions, first-owner setup, incomplete mappings, idempotency, suspension, failed audit inserts and history protection. [checks/admin_schema.py](api/checks/admin_schema.py) creates a temporary login and database, tests a populated migration, races two operator processes and runs the API and cleanup worker with restricted credentials. [checks/plans.py](api/checks/plans.py) resets role fixtures alongside accounts and leaves history intact.

From api with local PostgreSQL configured as described in [checkpoint 2.7](CHECKPOINT_2_7.md), run these commands against the local disposable test cluster only. The full directory rehearsal regenerates QUERY_PLANS.json.

~~~sh
export SOCK="$(cd ../../../work/sock && pwd)"
python -m checks.admin_schema
python -m checks.pictures
python -m checks.run
~~~

Local verification passed 186 tests, Ruff, one Alembic head and alembic check. The API and worker passed a restricted-login HTTP rehearsal. The populated migration preserved the original accounts, profiles, grants and event records. The failure rehearsal proved a rejected audit insert leaves neither role rows nor an initialized guard. One existing Starlette test-client deprecation warning remains.
