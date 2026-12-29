# 5.3 · Private pictures and an independent cleanup worker

**Current state** — The local S3 emulator rehearsed the hosted flow. It used temporary resources and was shut down after testing. The normal development site still uses its existing local pictures. Hosted R2 and Render deployments remain disabled.

## 1. What lives where?

Imagine you change your profile picture from a red photo to a blue one. The application has two jobs. It must show the new photo immediately after a successful save, and it must eventually remove the old file even if a server restarts.

- **Cloudflare R2** stores files, called objects. A bucket groups objects. A key such as `avatars/<random-id>.webp` identifies one object.
- **Private** means a visitor cannot download the picture just by guessing the key. Keep both the public development URL and custom domain access disabled. See [Cloudflare bucket privacy](https://developers.cloudflare.com/r2/buckets/public-buckets/).
- **Credentials** let a server sign a storage request. The access key ID tells the storage service which credential signed the request. The secret key creates the signature. Neither belongs in browser code. A Clerk JWT identifies a member to FastAPI.
- **PostgreSQL** stores the current key in profiles.avatar_key and outstanding work in media_jobs. The independent worker polls this table. A Redis restart does not erase the jobs.

~~~text
Member browser + Clerk JWT
           |
           v
        FastAPI ---- verify identity, access and version
           |
           +---- Pillow ---- private WebP ----> R2 / local S3 emulator
           |                                         ^
           v                                         |
       PostgreSQL                              delete old key
       profiles.avatar_key                           |
       media_jobs -------- lease job --------> cleanup worker
~~~

Reads go through FastAPI. It checks the owner, reads the object and checks the profile pointer again before returning the private WebP with no-store headers. The browser never receives a storage credential.

## 2. Follow one replacement

1. The API validates and converts the picture to WebP. It reserves a random new key in a short PostgreSQL transaction. The reservation expires after 15 minutes if the key never becomes active.
2. Outside that transaction, the API uploads with If-None-Match set to *. This protects an existing key from an accidental overwrite. See [R2 conditional writes](https://developers.cloudflare.com/r2/api/s3/api/).
3. The API rechecks ownership and the expected profile version. A database trigger attaches the reservation and queues the previous key in the same transaction as the profile change. A failed transaction leaves the previous picture in place.
4. The worker selects a due key that no current profile references. FOR UPDATE SKIP LOCKED lets other workers take other jobs. A two-minute lease is committed before storage I/O.
5. After successful deletion, the worker acknowledges its lease. If the process dies between deletion and acknowledgement, another worker can repeat the deletion safely. Missing objects count as success. Storage failures use increasing delays plus jitter. After five failed attempts, the job is parked for review.

A user can remove a picture while cleanup is offline. The API clears the reference first, so the old photo is immediately inaccessible through the member route. Physical deletion waits for the worker.

## 3. Read the implementation in order

| File | Responsibility |
|---|---|
| [Environment template](api/.env.example) | Lists separate API and worker credential names. Only provide the pair needed by each service. |
| [Storage factory](api/app/storage/__init__.py) | Validates provider, approved endpoint and bucket. Rejects mixed credential sets. The test emulator accepts only IPv4 loopback with dummy credentials. |
| [S3 adapter](api/app/storage/s3.py) | Signs requests, stores private WebP, bounds reads and hides provider failures. Reused for R2 and the emulator. |
| [Picture service](api/app/services/picture_service.py) | Coordinates profile checks, reservations, upload and attachment. |
| [Media DAO](api/app/dao/media_dao.py) | Checks for a matching key using SELECT 1. Returns only the object key, lease token and attempt count. |
| [Worker privileges](api/app/worker_privileges.py) | Grants and checks access for a pre-created, dedicated PostgreSQL login. It cannot read bios, read job account IDs, edit profile pointers or insert jobs. |
| [Worker](api/app/workers/media_cleanup.py) | Loads worker credentials, verifies hosted database rights, runs the poll loop and handles shutdown. |
| [Render template](render.worker.yaml) | Defines a separate Python worker with automatic deployment off. No service has been provisioned. |
| [Integration rehearsal](api/checks/private_storage.py) | Runs a disposable local database and login, mock issuer, private S3 server, API processes and a separate cleanup process. |
| [Configuration tests](api/tests/test_environment.py) and [adapter tests](api/tests/test_storage.py) | Check environment boundaries, R2 configuration, mixed keys and storage error handling. |

The first restricted-login rehearsal caught a broad SELECT inside EXISTS. Changing it to SELECT 1 let the worker test the pointer without granting access to the rest of the profile. No new database schema or Alembic revision was required.

## 4. Repeat the local rehearsal

Use a dedicated Python 3.13 test environment in api. The integration harness requires a loopback Redis server and SOCK pointing to the disposable PostgreSQL socket directory used by the earlier integration checks. The local test administrator must be able to create and drop temporary databases and roles. Use a test cluster only.

~~~sh
python -m pip install -r requirements.txt -r requirements-storage-test.txt
python -m checks.storage --emulator
python -m checks.private_storage
python -m checks.pictures
~~~

The first command after installation checks basic object behavior. The next starts real API and worker processes. The last verifies migration safety and competing job claims. No Cloudflare login or keys are needed.

For ordinary filesystem development, run the existing worker from api in a separate terminal with the development database and picture root configured. Use `python -m app.workers.media_cleanup` for continuous polling. The `--once` option attempts one due job and can delete an obsolete object.

## 5. Hosted setup for a later release

1. Create separate private buckets per environment. Check public URLs, custom domains and any delivery routes. Keep real personal data out of staging. Start with synthetic pictures.
2. Issue two independent bucket-scoped credentials using [Cloudflare’s R2 token settings](https://developers.cloudflare.com/r2/api/tokens/). Standard Object Read & Write permissions are broader than deletion alone. Separate keys let you revoke or rotate one service independently. They do not enforce delete-only permissions at the provider.
3. Both services use the same APP_ENV, PICTURE_STORAGE=r2, PICTURE_BUCKET and PICTURE_ENDPOINT. Leave PICTURE_ROOT unset and use region auto. Review the bucket, storage and database identifiers in [targets.json](api/app/core/targets.json) as explained in [5.1](CHECKPOINT_5_1.md).
4. Give only the API PICTURE_ACCESS_KEY_ID and PICTURE_SECRET_ACCESS_KEY. Give only the worker PICTURE_CLEANUP_ACCESS_KEY_ID and PICTURE_CLEANUP_SECRET_ACCESS_KEY. Provide separate DATABASE_URL values pointing to the same database with different logins. The worker needs no Clerk, Redis, migration or admin credentials.
5. After migrations, use the operator connection and run `python -m app.worker_privileges <dedicated_login>` for a newly provisioned worker login. This grants privileges, so review the target and login first. The hosted worker refuses unexpected grants at startup.
6. Review the [Render background worker](https://render.com/docs/background-workers) template and hosting cost before deployment. Validate the actual hosted configuration. Repeat anonymous-read checks against every exposed domain, verify signed reads, restart the API, simulate an outage and confirm deletion while preserving the current key.
7. Do not switch a populated database to a new bucket until all referenced objects have been copied and verified. The configuration change alone does not migrate files. Keep the old store intact until rollback has been rehearsed.

## 6. Local results

- 257 backend tests passed, with one existing FastAPI test-client deprecation warning.
- Anonymous storage access returned 403 and an unauthenticated API read returned 401.
- Owner reads survived API restart. Replacement preserved the new image during cleanup.
- The first worker faced an unavailable endpoint and recorded a retry. A fresh worker completed the job. With the API stopped, the worker deleted the final removed object and reported idle.
- Two database connections claimed distinct jobs. Duplicate writes were refused and repeated deletion was safe.
- Live R2 permissions, public access settings and Render operation remain unverified.
