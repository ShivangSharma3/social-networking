# Social network · build checklist

**First release** — A member can sign in, maintain a private profile and return to it from another device. An administrator can review account status and suspend or restore access. Keep discovery, relationships and messaging out of this release. A future developer marketplace can add skills and projects. A friendship app can add interests and mutual connections. Neither needs a different login system.

Work in order. Each checkpoint includes the member experience, admin work and a test. Tick a box only after running its test. Record the result and one system design lesson in the repository.

## Proposed structure

- `network/web` and `network-admin` are separate Next.js applications in independent Git repositories.
- `network/api` — FastAPI on Render. Start with one deployable API split into identity, profiles, administration and audit modules.
- `apps/api/migrations/versions` — reviewed Alembic revisions for PostgreSQL. Keep migrations in version control.
- `tests/e2e` and `docs/decisions` — browser journeys and short records of design choices.

Browser → Clerk for login. Browser → Render API with a Clerk session JWT as a bearer token. API → authorization policy → service transaction → SQLAlchemy DAO → PostgreSQL. Routes never open database connections. The service owns commit and rollback. DAOs use bound parameters and explicit owner filters. Separate admin queries return narrow result types. Database constraints and a least-privilege runtime role provide additional protection.

## 1 · Prove identity and isolation locally

The member site serves / and /me. The separate staff portal serves / on port 3001.

- [x] Set up web, API, local PostgreSQL, environment examples, linting and automated tests. Provide GET /healthz without internal details.
- [x] Create the first migration. Accounts have a UUID primary key, unique required Clerk subject, status and creation time. Admin grants reference account IDs. Provision the first grant through an operator-only command using the service and DAO. No public grant endpoint.
- [x] Verify Clerk session tokens server-side with PyJWT and trusted Clerk signing keys. Check expected issuer, signature, expiry, not-before, authorized parties and audience when configured. Reject pending sessions and missing identity. Allow only exact configured frontend origins. Keep secrets server-side.
- [x] PUT /v1/me provisions an account idempotently from the verified subject. Handle concurrent first logins with the unique constraint and conflict handling. Never reset status or grants on login. GET /v1/me returns only the caller's account. Use private no-store responses and clear client caches on sign-out.
- [x] GET /v1/admin/me checks role permissions and MFA on the server. Deny by default. Record admin access decisions without tokens. Hide navigation for members.
- [x] **Pass** — Two concurrent Clerk sessions get distinct IDs (admin in browser, synthetic member via API). Reloading or signing back in preserves each ID. A simulated session switch clears the prior account before the next response. Concurrent provisioning creates one row. Missing, expired, tampered and wrong-issuer tokens return 401. A member calling the admin API directly gets 403. A granted admin with MFA succeeds. Revocation takes effect on the next request.

**Lesson** — Clerk authenticates the person. The API resolves ownership from the verified subject and checks both the current role assignment and recent MFA on each admin request. A client-supplied ID cannot select another account.

## 2 · Save private profiles

- [x] 2.1 · Backend refactor. Separated configuration, database tables, DAOs, services, authentication, errors and versioned routes. All 12 API tests passed without a schema change. See CHECKPOINT_2_1.md in the project.
- [x] 2.2 · Profile schema and migration. Revision 074dd4ea9772 passed clean installation, populated upgrade, disposable rollback and 25 backend tests. A shared primary key enforces one profile per account.

- [x] 2.3 · Authenticated profile creation and username availability. PostgreSQL resolves conflicting inserts. See CHECKPOINT_2_3.md.
- [x] 2.4 · Owner-scoped GET and PATCH /v1/me/profile with version conflicts, validation and optional field clearing. See CHECKPOINT_2_4.md.
- [x] 2.5 · Responsive onboarding, preview, profile dashboard, editing, validation and conflict review. See CHECKPOINT_2_5.md.
- [x] 2.6 · Read-only admin directory, filters, cursor pagination, global counts, private-field exclusions and audit events. See CHECKPOINT_2_6.md.
- [x] 2.7 · Automated integration, account isolation, role and owner protection, restart, private fields, audit events and PostgreSQL plan comparison.
- [x] 2.7 · Verified live Clerk MFA, directory totals, search, member details, forward and backward pagination and PostgreSQL audit records. See CHECKPOINT_2_7.md.

## 3 · Add profile pictures

[Architecture and implementation guide](CHECKPOINT_3.md)

- [x] **3.1 · [Picture contract and placeholder](CHECKPOINT_3_1.md).** Defined owner and moderation requests, errors and limits. Verified read-only picture presence, live initials, empty state and cancellation.
- [x] **3.2 · [Picture persistence and durable cleanup](CHECKPOINT_3_2.md).** Migrated avatar keys, cleanup jobs and audit reasons. Verified rollback, competing updates and worker leases.
- [x] **3.3 · [Private storage adapters](CHECKPOINT_3_3.md).** Verified private local storage and S3 emulation including unsigned read denial. Real R2 bucket verification remains a hosted deployment task.
- [x] **3.4 · [Image validation and processing](CHECKPOINT_3_4.md).** Verified bounded JPEG and PNG decoding, orientation, center crop, metadata removal and WebP storage round trips.
- [x] **3.5 · [Owner picture APIs and cleanup worker](CHECKPOINT_3_5.md).** Verified upload, read, replacement, deletion, conflicting edits, API restart and cleanup recovery.
- [x] **3.6 · [Private profile picture editor](CHECKPOINT_3_6.md).** Added local preview, upload, replacement and removal. Tested session changes and unsaved drafts.
- [x] **3.7 · [Audited admin picture removal](CHECKPOINT_3_7.md).** Verified fresh MFA, reason validation, stale versions, concurrent removals and audit rollback.
- [x] **3.8 · [Local end-to-end verification](CHECKPOINT_3_8.md).** Checked account isolation, storage faults, crash recovery, emulated private S3 and read latency. Defer CDN caching. Hosted checks remain.

- [x] **Pass** — Reject malformed and oversized files. B cannot read, replace or delete A's picture. Failed replacement preserves the existing picture.

## 4 · Complete admin controls

[Architecture, proposed role matrix and acceptance tests](CHECKPOINT_4.md)

- [x] 4.1 · [Authorization policy and API contracts](CHECKPOINT_4_1.md). Verified the role matrix, route inventory and OpenAPI draft.
- [x] 4.2 · [Roles, access versions and protected audit storage](CHECKPOINT_4_2.md). Verified migration, first-owner staging, concurrent retries and restricted runtime access.
- [x] 4.3 · [Central authorization and cutover tests](CHECKPOINT_4_3.md). Verified MFA, role revocation, target scope and competing account writes in isolation.
- [x] 4.3 local deployment · Promoted the existing administrator to Owner, activated RBAC, retired legacy grants and restarted the restricted API.
- [x] 4.3 live verification · Verified Owner directory and totals with matching allowed events on the separate staff portal.
- [x] 4.4 · Verified server-generated request IDs, staff audit outcomes, failure rollback and support references.
- [x] 4.5 · Verified versioned suspension and restoration, staff controls, valid JWT denial, rollback and concurrency.
- [x] 4.6 · Verified Owner-only role changes, transactional auditing and the last active Owner race.
- [x] 4.7 · Verified restricted history, filtered cursor pagination and audited reads.
- [x] 4.8 · Implemented staff permission refresh, MFA recovery and member session states. Tested with synthetic sessions.
- [x] 4.9 · Local rehearsal passed for five accounts, concurrent access, rollback, migrations, restricted recovery and query plans.
- [x] Live Clerk · Verified second-factor recovery, active Owner access, directory totals and audit reads with matching PostgreSQL events. Checkpoint 4 complete.

- [x] **Pass** — A suspended member loses access on the next request. Restoring access preserves their data. A failed audit write rolls back the change. A member cannot access any admin API.

## 5 · Harden and deploy

- [ ] Add shared rate limits by account and trusted client IP, tighter limits for uploads and admin actions, request size limits, timeouts and 429 responses with Retry-After. Verify limits across instances. Configure HTTPS, security headers, safe error responses and dependency and secret checks.
- [ ] Separate development, preview and production credentials, databases, trusted origins and Clerk instances as appropriate. Keep previews away from production data. Define retention, account deletion and backup procedures before accepting real personal data.
- [ ] CI checks exactly one Alembic head after the initial migration, upgrades both empty and previous-version databases and runs alembic check. Review generated revisions. Use backward-compatible changes and rehearse restoration.
- [ ] Run alembic upgrade head once per release with a migration role using Render's paid pre-deploy step or a serialized CI release job. Stop deployment on failure. Deploy API on Render and web on Vercel. Add readiness checks, request IDs, latency and error dashboards, and alerts.
- [ ] **Pass** — Repeat the two-account and admin tests on staging. Verify throttling, restore a backup into isolation, rehearse rollback and smoke-test production with synthetic accounts.

## After the first release

1. **Load balancing** — Measure one instance first. Run two stateless API instances behind managed routing. Trace request distribution, drain one instance and compare p95 latency, errors and database connection use. Build a local round-robin proxy as a learning exercise.
2. **Workers and pub/sub** — Move thumbnail generation to a durable queue. Save an outbox event with the profile update. Test retries, duplicate delivery, failed jobs and replay. Use pub/sub for transient notifications where missed events can be recovered from stored state.
3. **Social features** — Select one audience, then design public profile fields, discovery, blocking and relationship permissions. Keep private data out of public responses.
4. **Chat and moderation** — Persist messages with membership checks, then add WebSockets and cross-instance fan-out. Plan a separate moderator permission for reported conversations with case ID, reason, limited scope, MFA and audited reads. Disclose access and retention before launch. If end-to-end encryption is selected, plan around participant-submitted reports. Routine server access to plaintext conflicts with that model.

## Implementation references

- [Clerk session verification](https://clerk.com/docs/guides/sessions/manual-jwt-verification)
- [OWASP authorization guidance](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)
- [Alembic branches and merge revisions](https://alembic.sqlalchemy.org/en/latest/branches.html)
- [Render deployment steps](https://render.com/docs/deploys)
- [Vercel environment variables](https://vercel.com/docs/environment-variables)

# Architecture and study guide

## Technology choices

| Layer | Proposed tools | Purpose |
|---|---|---|
| Web | Next.js, TypeScript, Tailwind CSS, shadcn/ui | Member and admin experiences on Vercel |
| API | Python, FastAPI, Pydantic | Validated HTTP operations on Render |
| Authentication | Clerk and signed JWTs | Identity, sessions and MFA |
| Persistence | PostgreSQL, SQLAlchemy, Alembic | Transactions, queries and schema history |
| Media | S3-compatible private storage, later a CDN | Photos and delivery |
| Caching | Redis | Shared limits and hot reads |
| Background tasks | Celery and RabbitMQ | Queued work, retries and event delivery |
| Delivery | GitHub Actions | Continuous integration and deployment |
| Observability | Sentry and OpenTelemetry | Errors, traces and performance |

Introduce each dependency when its first use case arrives. The first screens use plain CSS.

## Target architecture

~~~text
Members and administrators
          |
    Next.js on Vercel <---> Clerk
          |
   HTTPS + session JWT
          |
     Load balancer
          |
   FastAPI on Render
          |
   Authentication and authorization
          |
       Services -------- Redis
          |    |-------- Object storage
          |    |-------- Outbox relay -> Broker -> Workers
          |                                          |
         DAOs <--------------------------------------+
          |
      PostgreSQL
~~~

Start with a modular monolith. A single deployment makes transactions, debugging and testing simpler. Split services only when independent scaling or releases justify the operational cost.

## Backend layout as modules grow

~~~text
api/
  app/
    api/v1/{auth,users,admin}/
    core/{config,security,exceptions}.py
    db/{session,base}.py
    models/
    schemas/
    dao/
    services/
    middleware/
    dependencies/
    workers/
    events/
    main.py
  migrations/versions/
  tests/
  alembic.ini
  Dockerfile
  pyproject.toml
~~~

The starter keeps small modules in individual files. Routes translate HTTP requests and responses. Middleware handles common request processing. Dependencies verify identity. Schemas validate permitted inputs and outputs. Services apply business rules and own transactions. DAOs perform database operations. Models and tables describe stored data. Alembic records changes over time.

## Data model for the first release

| Relation | Fields and constraints |
|---|---|
| Users (accounts) | UUID primary key, unique Clerk subject, status, created and updated timestamps |
| Profiles | User ID as primary and foreign key, display name, bio, date of birth, avatar key, updated timestamp |
| Roles | UUID primary key, unique name |
| User roles | User and role foreign keys forming a composite key |
| Audit logs | UUID primary key, actor ID, action, target ID, created timestamp |

Each account owns at most one profile and can perform many audited actions. The join table supports multiple roles per account. Checkpoint 1 uses a single admin grant table and a small admin event log until more permissions are needed. A stable internal UUID keeps application relationships independent of the login provider.

## Security review

| Risk | Control and test |
|---|---|
| Forged session | Verify JWT signature and claims. Reject altered tokens. |
| Cross-account access | Resolve owner on the server. Test two separate sessions. |
| SQL injection | Bind parameters and allowlist dynamic sort keys. |
| Privilege escalation | Manage grants server-side. Reject role fields in profile updates. |
| Login abuse | Enable Clerk protections and throttle API requests. |
| Unsafe uploads | Limit size and decoded dimensions. Validate and re-encode. |
| Admin compromise | Require MFA and narrow permissions. Test revocation. |
| Data leakage | Limit response fields, redact logs and disable private response caching. |
| Schema drift | Review migrations and check CI against a real database. |
| Admin misuse | Record privileged operations and review audit history. |

For example, the planned profile request is

~~~http
PATCH /v1/me/profile
Authorization: Bearer <clerk_session_jwt>
Content-Type: application/json

{"display_name":"Shivang","bio":"Learning system design"}
~~~

The API looks up the verified subject and updates only that account. No client-supplied owner ID is needed. Security requires ongoing testing and monitoring.

## Migration workflow

~~~sh
alembic revision --autogenerate -m "create users table"
# Inspect upgrade and downgrade operations before applying.
alembic heads
alembic upgrade head
alembic current
alembic check
~~~

Generate a revision only for a new change. To install an existing project use the committed revisions. Resolve divergent heads with a reviewed merge and test the resulting schema.

## Learning sequence after the MVP

| Checkpoint | Practical exercise |
|---|---|
| 6. Performance | Measure slow queries, compare query plans, add indexes and test cache invalidation. |
| 7. Load balancing | Compare latency and health checks across replicas. |
| 8. Jobs | Retry a failed task and prove duplicate delivery is harmless. |
| 9. Notifications | Compare durable events with live pub/sub. |
| 10. Discovery | Search with filters and cursor pagination. |
| 11. Connections | Model a social graph and enforce relationship rules. |
| 12. Chat | Explore WebSockets, ordering, acknowledgements and reconnects. |
| 13. Moderation | Add case permissions, reporting and audit trails. |
| 14. Feed | Compare fan-out on read and write, ranking and distributed caching. |
| 15. Scale | Study replication lag, partitioning and sharding. |
| 16. Reliability | Exercise circuit breakers, fault tolerance and recovery. |
| 17. Microservices | Evaluate boundaries and distributed transaction trade-offs. |

For each checkpoint identify the problem, draw the request flow and schema, discuss trade-offs, implement both sides, test ordinary and failure paths, review bottlenecks and record the lesson before checking it off.
