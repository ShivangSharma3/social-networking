# Social Networking

A social networking project for learning system design. Members sign in with Clerk and manage a private profile. Administrators use an MFA-protected directory with audited access.

The member frontend lives in `web/`. The staff portal lives in the separate sibling repository `network-admin`. Set ADMIN_ORIGIN=http://localhost:3001 on the API. Run npm ci and npm run dev in the staff repository to start it. Cross-repository checks.run and checks.picture_browser expect both sibling checkouts. The FastAPI backend, PostgreSQL models and Alembic migrations live in `api/`.

## Checkpoint 5 · Harden and deploy

[5.6 · Hosting, monitoring and outage recovery](CHECKPOINT_5_6.md)

[5.5 · CI, delivery and rollback](CHECKPOINT_5_5.md)

[5.4 · PostgreSQL backup, recovery and retention](CHECKPOINT_5_4.md)

[5.3 · Private object storage and independent picture cleanup](CHECKPOINT_5_3.md)

[5.2 · Shared rate limits and API security](CHECKPOINT_5_2.md)

[5.1 · Environment isolation and configuration](CHECKPOINT_5_1.md)

## Checkpoint 4 · Complete admin controls

[Design proposal and nine implementation checkpoints](CHECKPOINT_4.md)

[4.9 · Admin release rehearsal and evidence](CHECKPOINT_4_9.md)

[4.8 · Staff and member session recovery](CHECKPOINT_4_8.md)

[4.7 · Audit history and filtering](CHECKPOINT_4_7.md)

[4.6 · Staff permission management](CHECKPOINT_4_6.md)

[4.5 · Account suspension and restoration](CHECKPOINT_4_5.md)

[4.4 · Request IDs and transactional audit logging](CHECKPOINT_4_4.md)

[4.3 · Central authorization and safe RBAC activation](CHECKPOINT_4_3.md)

[4.2 · Schema, operator provisioning and database privileges](CHECKPOINT_4_2.md)

[4.1 · Authorization policy, role matrix and API contracts](CHECKPOINT_4_1.md)

## Checkpoint 3 · Profile pictures

[3.8 · End-to-end verification, recovery and CDN decision](CHECKPOINT_3_8.md)

[3.7 · Audited admin picture removal](CHECKPOINT_3_7.md)

[3.6 · Private profile picture editor](CHECKPOINT_3_6.md)

[3.5 · Owner picture APIs and background cleanup](CHECKPOINT_3_5.md)

[3.4 · Image validation, cropping and WebP conversion](CHECKPOINT_3_4.md)

[3.3 · Private storage and local S3 verification](CHECKPOINT_3_3.md)

[3.2 · Picture persistence and durable cleanup](CHECKPOINT_3_2.md)

[3.1 · Picture contract and live placeholder](CHECKPOINT_3_1.md)

[Private profile pictures, object storage and CDN delivery](CHECKPOINT_3.md)

## Checkpoint 2.7

[System design and roadmap](SYSTEM_DESIGN.md)

[Integration tests and PostgreSQL plans](CHECKPOINT_2_7.md)

[Admin directory walkthrough](CHECKPOINT_2_6.md)

[Frontend profile management](CHECKPOINT_2_5.md)

[Profile editing and optimistic concurrency](CHECKPOINT_2_4.md)

[Profile creation walkthrough](CHECKPOINT_2_3.md)

[Backend walkthrough](CHECKPOINT_2_1.md)

The UI is a local preview until Clerk is configured. This is a development starter. Do not deploy with real personal data yet.

- [x] Production frontend build and local HTTP checks for /, /me and the separate staff portal. The retired member /admin route returns 404
- [x] PostgreSQL upgrade from empty database, one migration head and no schema drift
- [x] 70 API tests with locally signed RSA tokens and a substituted signing key lookup
- [x] Earlier Clerk login, signing key retrieval, MFA and admin access check
- [x] Isolated HTTP integration, restart, revocation and query plan checks
- [x] Live directory with fresh Clerk MFA, member search, details, cursor navigation and nine verified audit events
- [x] Separate development member verified via Clerk and FastAPI across two sessions. The synthetic member remains for repeat testing. Both sessions were revoked.
- [x] Simulated account switching, late response and sign-out in the React component test
- [ ] Optional follow-up with two interactive browser profiles
- [ ] Browser automation, deployment and production hardening

## Profile migration

- [x] 13 PostgreSQL schema tests in addition to the API tests
- [x] Tested upgrade from an empty database, rollback in a disposable database and upgrade with an existing admin account

1. Read [the profile table](api/app/models/profile.py) for the current schema. The account ID is both a primary key and a foreign key. No row means onboarding is pending. Suspension retains the profile. Permanent deletion of the parent cascades to its profile.
2. [The model registry](api/app/models/__init__.py) imports the table for Alembic. [The account table](api/app/models/account.py) has the new pagination index because the directory includes members who have no profile.
3. [The migration](api/migrations/versions/074dd4ea9772_create_profiles_and_account_directory_index.py) freezes the change from a4dc63bcd6fc to 074dd4ea9772. Use the existing upgrade commands below. Do not generate another revision for this change. Downgrading drops all profile records.
4. [Schema tests](api/tests/test_profile_schema.py) exercise PostgreSQL constraints directly. The future service should normalize usernames, trim names and validate HTTP or HTTPS links. Dates are checked against the UTC day. Version starts at 1. PATCH compares and increments the version atomically. SQLAlchemy supplies updated_at on updates through the table definition. Raw SQL updates must set it explicitly.

## Web

Use Node 20.19 or newer compatible Node release. In web run npm ci and npm run dev. Visit http://localhost:3000. For login copy web/.env.example to web/.env.local and fill in the publishable key for the Clerk development application used by the API. Restart Next after changes. Enable a second factor for the administrator.

## API

The API and its integration tests need a dedicated loopback Redis server. See [local startup, hosted settings and recovery](CHECKPOINT_5_2.md). Start Redis in a separate terminal before the API.

~~~sh
redis-server --bind 127.0.0.1 --port 6379 --save '' --appendonly no --maxmemory 64mb --maxmemory-policy noeviction
~~~

Use Python 3.13 and an empty PostgreSQL database owned by a development role. In api copy .env.example to .env and set the restricted runtime database URL and exact Clerk token issuer, including HTTPS. Set the audience only if configured in your tokens. Use localhost consistently for the browser origin. Quote shell values where needed. Never commit secrets. Keep the owner DATABASE_URL alone in ignored .env.operator. Use separate PostgreSQL logins and provision the runtime privileges using [checkpoint 4.3](CHECKPOINT_4_3.md).

~~~sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
set -a
source .env
set +a
(
  set -e
  set -a
  source .env.operator
  set +a
  alembic upgrade head
  alembic heads
  alembic check
  # For a new installation, supply the dedicated runtime login created by your DBA.
  # python -m app.runtime_privileges network_api_local
)
uvicorn app.main:app --no-access-log --no-proxy-headers --reload --host 127.0.0.1 --port 8000
~~~

Open http://localhost:8000/healthz. Visit /me to provision the first account on a new installation. Staff access is denied until the [reviewed activation procedure](CHECKPOINT_4_3.md) completes. Use an internal account UUID. The legacy grant command is retired. During upgrades drain all old processes before activation and configure the restricted login before restarting.

Visit http://localhost:3001/ with the required directory permission and a second factor verified within 15 minutes. Sign out and back in with MFA if needed. See [Clerk session claims](https://clerk.com/docs/guides/sessions/session-tokens).

## Tests

Use a separate empty disposable PostgreSQL database. These tests insert synthetic users and audit records.

~~~sh
export TEST_DATABASE_URL='postgresql+psycopg://app:change_me@localhost:5432/network_test'
DATABASE_URL="$TEST_DATABASE_URL" alembic upgrade head
python -m pytest -q
~~~

Then use two browser profiles and two Clerk accounts. Confirm distinct IDs, stable IDs after reload, clean sign-out and no stale account card after switching. Confirm the regular member cannot retrieve admin data. Use the isolated RBAC rehearsal to verify MFA and revocation. Reload to confirm denial. For regression testing run npm test in web and ruff check app tests in api after installing Ruff.

## License

Social Networking is licensed under the [MIT License](LICENSE).
