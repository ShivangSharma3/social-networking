# Checkpoint 2.7 · Integration, access control and PostgreSQL plans

**Complete.** Both the isolated tests and the live local directory walkthrough with Clerk MFA passed.

## 1. Build a clean environment

[The runner](api/checks/run.py) creates a randomly named local PostgreSQL database, applies Alembic to head and checks model drift. The single revision head was `0b4efbe65c8d`. It starts a local public-key endpoint and Uvicorn on private loopback ports. A temporary signing key issues short-lived test sessions. The API performs real key discovery and signature verification. No live Clerk keys are required for this run.

The runner compiles the same TypeScript clients used by the profile and admin screens. [The scenarios](api/checks/clients.cjs) call those clients over HTTP. This covers request shape, authentication, routing, services, DAOs and database constraints. Node does not enforce browser CORS or exercise Clerk's sign-in UI.

## 2. Verify ownership and persistence

1. Provision A and B. Check their IDs differ and save distinct biographies.
2. Update A, then submit the old version. The API returned 409. Optimistic concurrency prevented a stale editor from overwriting a newer save.
3. Submit account_id, owner_id and role separately with a changed bio. All returned 422. Read both profiles and compare all returned fields to their prior values. An error response alone would leave unintended changes undetected.
4. Stop Uvicorn, grant A admin access via the operator CLI, and start a new process on the same disposable database. Both users still saw their own bios.

## 3. Verify authorization and privacy

- The directory denied A before the grant, B as an ordinary member, A with a 30-minute-old second factor, and A after revocation. Revocation took effect while the same server was running. An expired token returned 401 on profile retrieval.
- With a fresh second factor and grant, A paged through both users, searched with uppercase text, opened a detail record and fetched totals. The list, search and detail rows contained only ID, username, display name, creation time, status and profile completion.
- The database recorded exactly nine directory events, five allowed and four denied. Existing regression tests also cover suspended admins, audit failure, cursor ties, invalid tokens and schema constraints.
- 83 backend tests and 11 frontend tests passed. TypeScript, the production build and Ruff passed. npm audit reported zero known production dependency vulnerabilities. The frontend has no lint script. The backend suite reported one Starlette test-client deprecation warning about httpx. These checks do not establish production security.

### Live browser verification

The previous directory request was denied. After a fresh Clerk MFA sign-in, the browser showed two registered accounts, both active, both complete and none pending. A read-only PostgreSQL query confirmed the counts.

An uppercase partial username search returned only the synthetic member. Details showed the display name, account ID, username, status, profile completion and join date. Clearing the search restored both members. With one row per page, Next showed the other account and Previous returned to the first. The original 20-row setting was restored.

PostgreSQL recorded nine allowed events under an active admin grant during this walkthrough. Six list reads covered initial loading, clearing the search, switching to one row, Next, Previous and restoring the page size. The other three covered totals, search and detail. The detail target matched the synthetic account. These events are separate from the nine events in the disposable database.

To repeat the live check, sign in at [Admin](http://localhost:3000/admin) with fresh Clerk MFA. Verify the list and counts, search for a known member, open the result and clear the search. Do not copy tokens or MFA codes into logs.

## 4. Read a real plan

[Benchmark code](api/checks/plans.py) captures the directory DAO's SQL and uses synthetic constants. [Saved PostgreSQL 19 plans](QUERY_PLANS.json) include every query, five timings and the plan from the median run. The data grew from 10 accounts and 8 profiles to 50,000 accounts and 40,000 profiles. Every fifth account lacks a profile. Timestamps repeat, so the account ID resolves ties.

Run this example against the fixture while it exists, or inspect `tiny_exact` and `large_exact` in the saved file.

```sql
ANALYZE profiles;
EXPLAIN (ANALYZE, BUFFERS)
SELECT account_id FROM profiles WHERE username = 'member_7';
```

[ANALYZE](https://www.postgresql.org/docs/current/sql-analyze.html) refreshes statistics after bulk loading. Plain EXPLAIN shows the proposed plan without running the statement. [EXPLAIN ANALYZE](https://www.postgresql.org/docs/current/using-explain.html) executes it and measures each operation. Writes will run too. Use a disposable database for changes.

| Query | Observed plan | Median execution |
|---|---|---:|
| Exact username, 8 profiles | Sequential scan, 1 shared buffer hit | 0.005 ms |
| Exact username, 40,000 profiles | Unique index scan, 3 hits | 0.003 ms |
| First directory page, 10 accounts | Sequential scans, hash join, sort | 0.016 ms |
| First directory page, 50,000 accounts | Ordered index scan and nested loop | 0.016 ms |
| Deep page with cursor | 21 account rows, 46 hits | 0.015 ms |
| Same page with OFFSET 40000 | Hash join and sort, 962 hits | 15.727 ms |
| Contains 49999 in username or display name | 39,999 profiles filtered out, 1 match | 10.457 ms |
| All active accounts | Sequential scan, 50,000 matches | 2.467 ms |

These are local, mostly cached database execution times. Planning, network, authentication, audit writes and rendering are outside the measurement. Small timing differences can be noise. Compare work done first.

### Follow the cursor plan from the leaves up

1. Open `cases.cursor.median.Plan`. The accounts scan reads the composite index backwards from the last (created_at, id) pair. A [B-tree can supply the requested order](https://www.postgresql.org/docs/current/indexes-ordering.html), saving a separate sort.
2. The nested loop probes profiles_pkey once per account. Actual Rows of 0.81 across 21 loops means about 17 matches. The left join retains the four accounts without profiles. Rows and times for repeated nodes are averages per loop.
3. LIMIT stops at 21 rows. The API exposes 20 and uses the extra row to determine whether to offer another page. The estimate of 10,092 rows below LIMIT describes a full scan of the qualifying range. Early termination explains why only 21 were consumed.
4. The offset version joined 50,000 accounts, then the sort delivered 40,021 rows to LIMIT, which discarded 40,000. The runner asserts both queries return identical rows. It obtains the cursor before timing, as if the previous page had supplied it. A cursor supports next-page navigation. Jumping straight to an arbitrary page would require a known boundary.

### Why the planner changes its mind

PostgreSQL compares estimated startup and total costs in planner units. Table size, value distribution, expected fraction of matches, physical ordering, estimated I/O and CPU costs, and LIMIT all matter. A sequential scan reads table pages in order. A tiny table may fit on one page. When most rows match, many individual index lookups could cost more than one pass. For some intermediate cases a bitmap scan groups matching row locations by heap page.

Inspect estimated and actual rows at fully consumed nodes. The substring search estimated eight matches and found one. A normal username B-tree cannot seek to an arbitrary middle substring. If production search becomes slow, benchmark [pg_trgm](https://www.postgresql.org/docs/current/pgtrgm.html) on both searched columns and measure write overhead before adding a migration. No index was added in this checkpoint.

Shared hits count accesses served by PostgreSQL's buffer cache. Reads load blocks into that cache and may come from the operating system cache. Parent counts include descendants. Avoid adding all nodes together.

## 5. Repeat locally

Use the project's Python environment with API dependencies, pytest and Ruff, and the installed web dependencies. The fixture assumes a local PostgreSQL Unix socket on port 5432, a postgres role able to create databases, and the existing network_local owner. From the network folder, adjust SOCK for your local installation.

```sh
cd api
export SOCK="$(cd ../../../work/sock && pwd)"
python -m checks.run
ruff check .
cd ../web
npm test
npm run build
npm audit --omit=dev
```

The runner replaces QUERY_PLANS.json, rolls back benchmark data, runs pytest and drops its temporary database on exit. Do not point test fixtures at deployed infrastructure.
