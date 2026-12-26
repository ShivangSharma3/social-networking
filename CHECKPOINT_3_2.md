# Checkpoint 3.2 · Picture persistence and durable cleanup

PostgreSQL now tracks the current picture and any outstanding cleanup work. The owner API still reports `has_picture: false` for existing members. There are no file transfers or running cleanup workers yet.

## 1 · Separate the live reference from pending work

| File | Change and purpose |
|---|---|
| [models/profile.py](api/app/models/profile.py) | Adds a nullable unique avatar_key. Existing rows keep NULL. Only one profile can point at a given key. The shared version protects both text and picture updates. |
| [models/media.py](api/app/models/media.py) | Defines media_jobs, a durable work table. Every outstanding key gets one row. A partial index orders actionable jobs by available_at and object_key, excluding failed work. |
| [models/admin.py](api/app/models/admin.py) | Adds a nullable reason of up to 500 characters. Existing events remain valid. Successful picture.remove.allowed events require a target and a nonblank reason. |
| [models/__init__.py](api/app/models/__init__.py) | Registers the media table in the metadata Alembic compares with PostgreSQL. |

A current object lives in profiles. A reservation or pending deletion lives in media_jobs. The database stores a key like `avatars/0123456789abcdef0123456789abcdef.webp`. The bucket will hold the actual WebP bytes. A job retains the owner UUID without a foreign key so removing the account cannot destroy pending work.

| Job column | Meaning |
|---|---|
| object_key | Primary key, restricted to the generated avatar path format |
| account_id | Original owner, checked when attaching a reservation |
| state | reserved, queued, leased or failed |
| available_at | Upload expiry, retry time or worker lease deadline according to state |
| attempts | Number of worker claims, including recovery after a crash |
| lease_id | Random claim token present only while leased |
| created_at | Database timestamp for measuring the age of outstanding work |

## 2 · Migrate safely

[Revision fa677f386c95](api/migrations/versions/fa677f386c95_profile_pictures_and_durable_media_jobs.py) follows 0b4efbe65c8d. Alembic generated the basic schema. We added the audit constraints and PostgreSQL trigger explicitly. Run the migration before deploying code that selects the new columns. Creating tables directly from SQLAlchemy metadata alone would miss the trigger.

The trigger runs after an insert, a change to avatar_key or a profile deletion. It consumes a matching unexpired reservation when attaching a key. Missing, expired, leased or wrong-owner reservations raise a database constraint error named ck_picture_reservation. When detaching a key, the trigger inserts the old key into the cleanup queue. This also handles account deletion through the existing cascading foreign key. Ordinary text edits leave the queue alone.

The trigger runs inside the transaction. If any step fails, PostgreSQL rolls back all of it. Downgrade takes locks and refuses to discard live keys, pending jobs or stored reasons. Treat a blocked downgrade as a data preservation issue. Do not empty tables just to force it through.

## 3 · Trace a replacement through the DAOs

Suppose version 7 points at A. The member chooses B.

1. **Reserve.** [media_dao.reserve](api/app/dao/media_dao.py) generates a random key B and stores it with a default 15-minute expiry. The calling service must verify the active member and commit this transaction before uploading. A crash after this commit leaves a recoverable record.
2. **Upload.** The future storage adapter writes B outside a database transaction. A remains current. If the upload fails, the reservation for B eventually becomes eligible for cleanup.
3. **Finalize.** Recheck the active owner in a fresh transaction. [profile_dao.change_picture](api/app/dao/profile_dao.py) compares the account, expected version and current key in a single update. A successful change consumes B’s reservation, sets the profile to B at version 8 and queues A. A stale write or a no-op returns None. The service must distinguish a stale version from an absent profile or picture. Generic insert and patch methods reject avatar_key.
4. **Moderate.** For an authorized removal, pass None as the new key and call [admin_dao.record](api/app/dao/admin_dao.py) in the same transaction. It trims the supplied reason. A failed audit write rolls back both the profile change and the cleanup record. The future moderation service must enforce MFA and call both DAOs.
5. **Display.** [profile_service.py](api/app/services/profile_service.py) derives the owner's has_picture flag from the migrated column. The private key stays out of the response. A non-null key means the database has a reference. It cannot guarantee the storage provider is reachable.

| Point in time | Current picture | Outstanding work |
|---|---|---|
| Before upload | A, version 7 | None |
| B reserved or uploaded | A, version 7 | B reserved |
| Successful commit | B, version 8 | A queued |
| Worker claims A | B, version 8 | A leased |
| Storage confirms A deleted and worker acknowledges | B, version 8 | None |

If another tab saves a bio first, version 7 no longer matches. A stays attached and the unconsumed B reservation expires. If a commit response is lost, reread the profile before retrying. Blindly deleting B could remove the winning update.

## 4 · Recover from a worker crash

The [media DAO](api/app/dao/media_dao.py) exposes the database operations for a future worker. The caller owns each transaction.

1. Claim one due job with claim_due. PostgreSQL skips locked rows so another worker can take different work. Exclude keys still referenced by a profile. Set a fresh lease ID, increment attempts and commit. The default lease lasts two minutes.
2. Delete the object outside the transaction. Treat an already missing object as success. A crashed worker might have completed the storage call before acknowledging it.
3. In a new transaction, complete the job using the key and current lease ID. An expired or replaced lease cannot acknowledge or reschedule another worker's claim.
4. For a temporary error call fail with retry_after. For a permanent error pass None to keep a failed row for review. requeue_failed makes a reviewed job eligible again. The future worker chooses backoff and retry limits.

This provides durable intent and supports repeated attempts. PostgreSQL cannot make a remote object write atomic. In particular, an upload could finish after its reservation expires and cleanup has already run. Bound upload duration below the reservation lifetime and add storage reconciliation for late writes when integrating the provider. Never reuse keys. A database rollback alone cannot recover deleted bytes.

## 5 · Reproduce verification

[tests/test_media.py](api/tests/test_media.py) checks ownership, expired reservations, stale updates, cascade cleanup, lease recovery, retries, audit rollback and owner response privacy. Run pytest only against a dedicated migrated test database as described in the [README](README.md).

[checks/pictures.py](api/checks/pictures.py) uses the existing local PostgreSQL test harness. It creates and drops a disposable database, preserves a pre-migration fixture through upgrade and downgrade, races two writers, checks the downgrade guard, claims jobs from two connections and reconnects before acknowledgement. These checks simulate storage outcomes without accessing a bucket.

From the api directory with the virtual environment active and SOCK set to the local PostgreSQL socket directory, run the following.

```sh
python -m checks.pictures
alembic heads
alembic current
alembic check
ruff check .
```

Verified one head, no schema drift, 92 passing backend tests and a healthy local API. The existing Starlette test-client deprecation warning remains. The local migration preserved both existing profiles. Next comes the private storage adapter in checkpoint 3.3.
