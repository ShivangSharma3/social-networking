# 2.1 · Read the backend by following a request

Open the network folder in VS Code. Start with [main.py](api/app/main.py), then follow a single request through the files below. The schema and API paths stayed the same. Profile fields begin in 2.2.

## 1. Start the app

- [core/config.py](api/app/core/config.py) reads the database URL separately from Clerk settings. Migrations and the operator command can run without Clerk credentials.
- [db/database.py](api/app/db/database.py) creates the shared SQLAlchemy engine and session factory. Each service operation opens a short-lived transaction with Session.begin(). A normal exit commits, and an exception rolls back.
- [db/base.py](api/app/db/base.py) owns one MetaData registry so SQLAlchemy can resolve foreign keys across files.
- [models/account.py](api/app/models/account.py) defines the accounts table and unique Clerk subject. [models/admin.py](api/app/models/admin.py) defines the grant and audit tables. These are SQLAlchemy Core tables.
- [models/__init__.py](api/app/models/__init__.py) imports the definitions to register all tables. Other empty __init__.py files mark Python packages. [migrations/env.py](api/migrations/env.py) loads that registry and connects through the engine. When adding a profile table in 2.2, register it before generating a revision.
- [main.py](api/app/main.py) creates FastAPI, sets CORS and private cache headers, registers error handling and mounts both routers under /v1. GET /healthz checks the process only.

## 2. Trace PUT /v1/me

1. [routes/v1/accounts.py](api/app/routes/v1/accounts.py) declares the HTTP operation. FastAPI resolves CurrentUser before it calls the route.
2. [dependencies/auth.py](api/app/dependencies/auth.py) extracts the bearer token. [core/security.py](api/app/core/security.py) verifies the JWT against Clerk signing keys, checks claims and returns the verified identity. The client cannot choose the account by submitting an ID.
3. [services/account_service.py](api/app/services/account_service.py) opens the transaction, requests provisioning and checks account status. GET follows the read-only path and returns 404 for an unprovisioned identity.
4. [dao/account_dao.py](api/app/dao/account_dao.py) inserts once per Clerk subject and reads the resulting row. The unique constraint and ON CONFLICT DO NOTHING prevent competing requests from overwriting account status.
5. [schemas/account.py](api/app/schemas/account.py) defines AccountView. Only the internal ID and status go back to the browser. The Clerk subject stays on the server.

## 3. Trace GET /v1/admin/me

- [routes/v1/admin.py](api/app/routes/v1/admin.py) passes the verified subject and factor ages to [services/admin_service.py](api/app/services/admin_service.py). The service checks account status, the age of the second factor and the database grant.
- [dao/admin_dao.py](api/app/dao/admin_dao.py) reads and changes grants and writes audit events. The service commits a denied event before raising AccessDenied. Raising it inside the transaction would erase the event.
- [operator_cli.py](api/app/operator_cli.py) calls the grant service from the command line. There is no public grant route. A grant change and its audit event share a transaction, so a failed audit write cancels the change.
- [core/exceptions.py](api/app/core/exceptions.py) names expected failures. [core/handlers.py](api/app/core/handlers.py) maps them to 401, 403, 404 or 503 and preserves the existing detail field. This keeps HTTP handling out of the services.

## 4. Verify

[tests/test_api.py](api/tests/test_api.py) exercises FastAPI against a dedicated PostgreSQL database using signed test tokens. Four new checks cover response fields and missing accounts, denied audit persistence, grant rollback, and signing-key service outages. Follow the [README](README.md) to configure TEST_DATABASE_URL. From api run

~~~sh
DATABASE_URL="$TEST_DATABASE_URL" alembic upgrade head
DATABASE_URL="$TEST_DATABASE_URL" alembic check
python -m pytest -q
ruff check app tests migrations/env.py
~~~

Use the test database only. The tests insert synthetic records. A deprecation warning from Starlette's HTTP test client remains. The local smoke test also used a real Clerk development member and revoked that test session afterward.
