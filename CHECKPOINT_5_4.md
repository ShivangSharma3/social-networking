# 5.4 · PostgreSQL backup and disaster recovery

## 1. What are we protecting?

Suppose you take a backup at noon. The database fails at 12:40 and you reopen the application at 12:55. Restoring the noon copy could lose 40 minutes of changes. Recovery took 15 minutes.

| Term | Meaning | Example |
|---|---|---|
| Backup | A saved copy that survives a mistake in the working database | The noon snapshot |
| Disaster recovery | The steps to restore data, verify permissions and reopen the service | Restore to a new database, test it and switch over |
| Recovery point objective (RPO) | Maximum recent changes you can afford to lose, expressed in time | A one-hour target would allow this 40-minute loss |
| Recovery time objective (RTO) | Maximum time you can afford to be offline | A 30-minute target would allow this 15-minute outage |
| Retention | How long to keep a copy before it becomes eligible for removal | Review copies older than seven days |

Objectives are decisions. A successful test measures one recovery. It cannot guarantee future results. A daily backup can leave almost a day of changes at risk even if every run succeeds. A shorter production objective may require continuous PostgreSQL WAL archives and point-in-time recovery, plus separately recoverable object versions.

## 2. Follow the data

~~~text
Local PostgreSQL                 Local picture storage
     |                                   |
     +-- repeatable-read snapshot        |
     |    +-- pg_dump custom archive     |
     |    +-- row counts and digests     |
     |    +-- active picture keys -------+--> read and hash WebPs
     |                                              |
     +----------------- encrypted .snbackup <-------+
                                |
                      authenticate and decrypt
                                |
                  +-------------+---------------+
                  |                             |
           new recovery database         new private folder
                  |                             |
                  +----- compare every row and picture
                                |
                   verify removes the test copy
                   restore keeps an isolated copy
~~~

A database backup alone stores a picture key and cannot recreate a missing WebP. The API uses immutable object names, so reading the exact keys from the database snapshot protects the association. If a cleanup worker removes one before it can be copied, the backup fails and publishes no partial archive. Retry during a quiet period. For a large export, pause cleanup until copying finishes.

## 3. Read the code

- [postgres.py](api/app/recovery/postgres.py) exports a consistent read-only PostgreSQL snapshot and passes its ID to pg_dump. It fingerprints ordered rows from all eight public tables, including the Alembic revision. It refuses unexpected tables or an active picture also queued for cleanup. Restores always generate a fresh database name. The local maintenance login creates that database and revokes ordinary connections. The non-superuser owner runs pg_restore in one transaction.
- [archive.py](api/app/recovery/archive.py) packages the custom dump, referenced WebPs and inventory in memory. Fernet authenticates and encrypts the archive. Publication uses a private temporary file and a hard link to avoid overwriting an existing backup. The unencrypted bundle is capped at 64 MiB for this small project. Larger deployments need a streaming backup design.
- [The CLI](api/app/recovery/__main__.py) provides init-key, backup, verify, restore and retention. It exposes no HTTP route and prints counts rather than member details.
- [Recovery drill](api/checks/recovery.py) uses disposable data to simulate picture deletion, restore the earlier copy, start FastAPI against it, and check original bytes, access boundaries, Owner status and audit reads.
- [Tests](api/tests/test_recovery.py) cover wrong keys, damaged data, private file permissions, missing pictures, size limits, retention boundaries and unsafe targets.

## 4. Local operator commands

This implementation supports the local development and test clusters through their PostgreSQL Unix sockets. Use matching PostgreSQL 19 tools, the API's Python environment and a trusted shell. Run from api. Keep the operator shell separate from FastAPI and the cleanup worker.

~~~sh
set -a
source .env
source .env.operator
set +a
# If needed, set PG_BIN to the directory containing pg_dump and pg_restore.
# KEY and BACKUPS must be absolute paths outside the repository.
# Their parent directories should be private to you.
python -m app.recovery --key "$KEY" init-key
python -m app.recovery --key "$KEY" backup "$BACKUPS"
python -m app.recovery --key "$KEY" verify "$ARCHIVE"
python -m app.recovery --key "$KEY" retention "$BACKUPS" --days 7
~~~

Run init-key only once on a new setup. It refuses to replace an existing key. ARCHIVE is the full path returned by backup. Keep the original archive filename. Store a secure copy of the key separately from the encrypted backups. Someone with both can read the data. Losing the key makes the archive unrecoverable.

For this laptop a separate local wrapper is already configured in the outputs folder. From that folder:

~~~sh
./network-recovery.sh backup
./network-recovery.sh verify FILENAME
./network-recovery.sh retention
./network-recovery.sh restore FILENAME
~~~

Replace FILENAME with a single network-….snbackup filename. Backup automatically verifies the new copy. Verify drops only the temporary database it created and removes the temporary picture directory. Restore keeps a new isolated database and folder and prints their locations. It does not redirect the running services. The restored folder contains plaintext pictures, so keep it private.

## 5. Recovery checklist

1. Stop writes and pause the cleanup worker before a real cutover. Preserve the damaged database and logs. Identify the last trusted snapshot before the incident.
2. Verify the archive before restoring it. Only restore trusted archives. PostgreSQL dumps may contain executable SQL. The operator and application roles must already exist. Database dumps do not recreate cluster logins, Clerk sessions, Redis state, deployment settings or secrets.
3. Run the restore command with a fresh destination. Compare the Alembic revision with the application build. Do not automatically run migrations against the original database.
4. Use a compatible isolated API. Review database grants before allowing runtime connections. Check account isolation, suspended users, the final active Owner, audit records, profile retrieval and private picture access. Never point a recovery worker at the live bucket.
5. Review changes made after the backup. Reapply account deletions, consent changes, suspensions and role revocations from an independent record before reopening. Check for gaps in audit history. Reconcile pending media jobs against the isolated picture copy. Orphaned and retired pictures are deliberately excluded from the active-picture export.
6. Switch both database and storage settings together after approval. Reopen traffic gradually. Start the worker only after confirming the correct destination. Keep the prior environment available for rollback and remove temporary recovery data after review.

## 6. Retention and access

The seven-day local preview is a suggested starting point. No recurring task or automatic deletion is enabled. Run backups after meaningful changes and before migrations. A manual backup has no guaranteed RPO. Test a restore regularly and record snapshot age and elapsed time.

The retention command considers authenticated archives for this database only. It always keeps the latest copy and retains snapshots exactly on the boundary. Only an explicit --apply on the Python retention command deletes candidates, after verifying a newer restore. A damaged or unreadable archive stops pruning. The local wrapper only previews retention.

Backup retention is separate from live account retention. A suspension keeps data. For future account deletion, remove the active profile reference, enqueue object cleanup and keep a separate deletion record to reconcile any restore. Decide the audit retention period and applicable holds before collecting real personal data. This checkpoint does not delete accounts, prune live audit history or create a legal retention policy.

## 7. Rehearsal results

The first local encrypted archive contained eight tables and 81 rows at revision c047ade19b2f. No active picture was present. Backup took 0.072 seconds. The first full verification took 3.235 seconds, including cleanup. These are local measurements on a small dataset.

The synthetic drill restored an exact WebP after deletion and worker cleanup. The restored API denied anonymous and cross-account reads and allowed the Owner to read the audit API. The source test database still had the picture deleted. A truncated archive was rejected. The backend suite passed 263 tests with one existing test-client deprecation warning.

To repeat the drill, start local Redis, configure SOCK for the disposable test cluster and PG_BIN for the client tools, then run python -m checks.recovery from api. The local backup and key are on the same device. Off-device encrypted storage, a tested independent key copy, scheduling, managed database recovery and R2 version recovery remain future deployment work.

See PostgreSQL's [pg_dump](https://www.postgresql.org/docs/current/app-pgdump.html), [pg_restore](https://www.postgresql.org/docs/current/app-pgrestore.html) and [continuous archiving](https://www.postgresql.org/docs/current/continuous-archiving.html) documentation.
