# 5.5 · How a change reaches members

Imagine you change the size limit for profile pictures. The API could accept the new size while a browser still rejects it. That is why we check each repository separately and then exercise both clients with the same API.

- **Continuous integration (CI)** runs checks when someone proposes a change or updates main.
- **Automated tests** give the code known inputs and check the result. For example, a member trying to use an Owner operation must be denied.
- **GitHub Actions** reads workflow files and gives each job a temporary computer called a runner.
- **Continuous delivery (CD)** prepares a tested version for release. Here a person chooses when to deploy.
- **A deployment pipeline** puts the steps in order. A failed check blocks later dependent steps.
- **Rollback** redeploys a known working version when the database is still compatible.

```text
Member/API PR ──► public checks  ──► reviewed main ──┐
                                                     ├─► test the two commits together
Staff PR      ──► private checks ──► reviewed main ──┘                 │
                                                          verify ends here
                                                                     │
                                                          staging and smoke tests
                                                                     │
                                                          production if selected
```

## Follow the files in order

1. [Member and API CI](.github/workflows/ci.yml) runs on pull requests, pushes to main and manual runs. It has read access. A public contributor needs no access to staff code or deployment secrets.
2. [Secret scan](ci/scan.sh) verifies the Linux Gitleaks download and checks the history reachable from the checked-out commit. If it finds a real secret, revoke it and investigate where it was exposed.
3. The web job installs locked packages, audits dependencies, tests the client and builds Next.js. It checks for an accidental admin route. [Next config](web/next.config.js) keeps the build rooted in the member project.
4. [Backend runner](ci/backend.sh) starts a disposable PostgreSQL cluster and loopback Redis. It checks lint, installed dependencies, migrations, API permissions, traffic limits, private storage and recovery. The Python dependency audit is a separate job.
5. [Migration rehearsal](api/checks/ci.py) covers a fresh database and upgrading an older schema with saved data. [Release tests](api/tests/test_release.py) exercise lock contention and readiness. [Staff checks](api/checks/admin_release.py) also use a restricted database login.
6. The private release workflow records the two commit IDs and runs both clients with the API. [Query measurements](api/checks/plans.py) go to temporary storage during that run. A commit ID identifies the source version. Render and Vercel build that source again with their own settings.

## Rehearse locally

Use a clean checkout without hosted credentials. In web run `npm ci`, `npm test` and `npm run build` in order. CI uses Node 22 and Python 3.13. From the repository root, activate a fresh virtual environment and install PostgreSQL 16 server and client tools and Redis. Run as a regular user with port 16379 free.

```sh
python -m pip install -r api/requirements.txt -r api/requirements-storage-test.txt
bash ci/backend.sh
python -m pip install pip-audit==2.10.1
python -m pip_audit --disable-pip --no-deps -r api/requirements.txt -r api/requirements-storage-test.txt
```

For the combined run, authorized maintainers can place network-admin beside network, install both client lockfiles and run `bash ci/backend.sh --integration`. Use the private release guide for hosted settings.

## What protects the database?

[Release schema](api/app/release_schema.py) checks for one Alembic head and takes a transaction-scoped PostgreSQL lock. A second migration job stops. [Alembic](api/migrations/env.py) uses the same connection so a failed transactional upgrade or schema check can roll back before commit. Keep migrations compatible with the running version. Add fields first, switch readers and writers, then remove old fields in a later release.

[Readiness](api/app/main.py) checks that the API can use Redis and read the expected schema revision. [Runtime privileges](api/app/runtime_privileges.py) allow the API to read the revision column. A hosted release also checks the API commit ID. The separate liveness route only tells you the process is up.

If a later service fails, earlier deployments and committed migrations remain in place. Check the live versions before retrying. Rollback mode refuses a different database revision. Use a forward fix for schema incompatibility. For actual data loss follow the [recovery drill](CHECKPOINT_5_4.md).

## First run

Publish both workflows through review, enable Actions, then require the actual passing job names in the main branch rules. Protect changes to workflows and release scripts. The local Python audit flagged [Pillow CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9). The gate stays enabled. Review a fixed release, update the pin and rerun the image tests and audit before release.
