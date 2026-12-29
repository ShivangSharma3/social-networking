# 5.1 · Environment isolation

Imagine opening a preview of your website and clicking **Delete picture**. Which database and bucket would change? We want the answer to be predictable before anyone can click.

## 1. Choose the environment

`APP_ENV` selects a set of rules. It does not fetch credentials. The same code runs with different settings.

| Where | APP_ENV | Identity and data |
|---|---|---|
| Your laptop | development (local default) | Development Clerk, local PostgreSQL and private directory |
| Automated API tests | test | Test issuer, disposable local database and temporary files |
| Approved preview | staging | Separate Clerk test instance, staging database and bucket, synthetic users |
| Live service | production | Live Clerk instance, production database and bucket |

The three `.env.example` templates list variable names. Local values stay in ignored `api/.env`, operator-only `api/.env.operator` and each client's `.env.local`. Keep your existing local files. Load the API file into the process environment as described in the README. Each Next.js app loads its own local file. Do not use NODE_ENV to distinguish staging from production. Both use optimized builds.

## 2. Follow a request

```text
Next.js build                    API startup
APP_ENV + public settings        APP_ENV + injected server settings
           |                                |
     targets.json                    core/targets.json
           |                                |
 approved API + Clerk            approved origins, issuer, DB, bucket
           |                                |
           +----- signed Clerk token ------>|
                                  verify signature and azp
                                            |
                                    account, MFA, role
                                            |
                                      service and DAO
```

- Each **next.config.js** loads **environment.cjs** and **targets.json**. The validator runs before Next.js embeds the API URL and Clerk publishable key. A preview using production settings stops at build time. Rebuild for each environment. Only the API origin and Clerk publishable key are needed in browser code.
- **api/app/core/config.py** checks the environment, exact origins, Clerk issuer, hosted audit cursor secret length and database destination. **api/app/db/database.py** already uses database_url(), so the API, worker, Alembic and operator tools share the database check. Migrations need only the environment and database configuration.
- **api/app/main.py** validates hosted storage at startup. **api/app/storage/__init__.py** separates checking settings from creating a client. The worker goes through the same check when it builds its store. The API still delays client creation until needed. A valid configuration does not prove network access.
- The existing CORS middleware tells browsers which origins can read responses. **api/app/core/security.py** also checks the signed token's authorized party (azp) against the exact member or staff origin. An Origin header alone grants no access. Current account state and staff permissions are still checked on the server.

## 3. Approve hosted destinations

Both hosted entries are empty by design. An empty entry blocks a release. When provisioning, review these non-secret identifiers separately from the credentials injected by the host. Example of the staging entry in **api/app/core/targets.json** using fictional data:

```json
{
  "staging": {
    "database": "db.stage.example.org:5432/network_stage",
    "WEB_ORIGIN": "https://stage.example.org",
    "ADMIN_ORIGIN": "https://staff.stage.example.org",
    "CLERK_ISSUER": "https://example-stage.clerk.accounts.dev",
    "bucket": "network-stage-pictures",
    "storage": "r2:https://00000000000000000000000000000000.r2.cloudflarestorage.com/network-stage-pictures"
  },
  "production": {}
}
```

For S3 the storage identifier is `s3:REGION/BUCKET`. Use separate scoped access keys per environment. Set PICTURE_STORAGE, PICTURE_BUCKET and the matching endpoint or region from the template. Unset PICTURE_ROOT. Supply a random AUDIT_CURSOR_KEY of at least 32 bytes per environment. Use the same key across API replicas within one environment. Keep passwords, keys and full DSNs out of JSON and source control.

Use the postgresql+psycopg driver with a username, password and `?sslmode=verify-full` for hosted connections. Install the appropriate trusted CA on each host. Use restricted runtime credentials, separate migration credentials and independently scoped service secrets. Verify actual database permissions and TLS connectivity during deployment. A hostname check cannot detect two aliases for the same database.

For each frontend, the corresponding **targets.json** entry takes `api` (the HTTPS API origin without a trailing slash) and `clerkKeySha256` (lowercase SHA-256 hex of the exact publishable key). With the intended publishable key already exported, compute its fingerprint locally:

```sh
node -e 'console.log(require("node:crypto").createHash("sha256").update(process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY).digest("hex"))'
```

Use a different Clerk application for local development and staging. Check that each pair of clients uses the issuer approved by its API. Scope Vercel Preview variables to staging and Production variables to production. Expose the platform environment markers. Use fixed approved staging domains. Other preview URLs have no authorized API origin. Keep untrusted PRs away from protected variables. Never grant a preview production credentials.

For the separate staff project, enable [Vercel protection for all deployments](https://vercel.com/docs/deployment-protection), including production and preview aliases, before recording the review in its private repository. Keep hosting disabled if equivalent protection is unavailable. Verify from a signed-out browser that the hosting gate blocks the portal. A private GitHub repository alone does not restrict a website.

## 4. Verify the boundaries

- **api/tests/test_environment.py** uses synthetic settings for both positive and negative paths. **test_storage.py** tests the adapters with stubbed requests. **tests/conftest.py** and the legacy checks in **checks/run.py**, **admin_schema.py**, **picture_http.py**, **picture_browser.py** and **picture_e2e.py** explicitly select test mode for their shared-origin fixtures. Only test mode permits a shared origin. The five-account release check exercises two distinct origins.
- Run `npm test` and `npm run build` in each frontend. Each **tests/environment.test.js** exercises configuration mismatches. Try `VERCEL=1 VERCEL_ENV=preview APP_ENV=production npm run build`. Both builds should stop before compilation.
- With the disposable PostgreSQL harness described in checkpoint 4.9, run `python -m checks.admin_release` and `python -m checks.run` from api. The latter also regenerates query benchmarks. Keep integration tests isolated from live credentials.
- Local checks passed with 246 API tests, 32 member tests and 41 staff tests. Both normal builds passed. Both intentionally mismatched builds stopped. The five-account check rejected unauthorized calls across all 12 staff operations.

Real hosted resource provisioning, access checks and production rollout remain pending. Record evidence of isolation after provisioning before admitting real users.
