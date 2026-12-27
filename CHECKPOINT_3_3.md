# Checkpoint 3.3 · Private picture storage

**Decision.** Use an owner-only local directory for development and a temporary Moto server for S3 compatibility checks. Recommend Cloudflare R2 Standard for the first hosted bucket. No cloud account, bucket or billing change was made. Upload routes, user authorization for files and the deletion worker are still planned for 3.5.

## 1 · Pick the service for the workload

A saved picture is a small processed WebP. The browser will ask FastAPI for its own picture. The server will verify the active member, resolve the database key and request that object privately. Since the planned API runs on Render, consider the cost of sending bytes from storage to Render as well as Render's own outbound bandwidth.

| Option | What we gain | What we take on |
|---|---|---|
| Amazon S3 | Managed storage, AWS IAM, Block Public Access and extensive AWS integrations. Good for learning AWS permission design. | Budget for regional storage, operations and applicable transfer out. Configure IAM and bucket policies. See [pricing](https://aws.amazon.com/s3/pricing/) and [public access controls](https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html). |
| Cloudflare R2 Standard | Managed storage with an S3-compatible API. Monthly free allowance includes 10 GB-month, 1 million Class A and 10 million Class B requests. No Internet egress fee from R2. | Storage and request costs beyond the allowances. Test the subset of S3 features used before release. See [pricing](https://developers.cloudflare.com/r2/pricing/) and [compatibility](https://developers.cloudflare.com/r2/api/s3/api/). |
| MinIO Community | A self-hosted way to study object storage and S3 compatibility. | You own disk capacity, TLS, access controls, patching, backups and availability. The [community repository](https://github.com/minio/minio) was archived in April 2026. Avoid introducing that maintenance risk into this app. |

For example, 10,000 pictures averaging 100 KB each occupy about 1 GB. One million reads at that size move about 100 GB. Those estimates exclude retries, unused uploads and overhead. A small storage footprint can still produce substantial traffic. R2's egress policy is useful here. A CDN is outside this checkpoint.

## 2 · Put the interface between application and provider

```text
Future picture service or worker
           |
     PictureStore
    /            \
LocalPictureStore   S3PictureStore
private directory   Boto3 → R2 or AWS S3
```

[base.py](api/app/storage/base.py) defines a Python Protocol. A class satisfies it by providing the three method signatures. No shared parent class is required. The caller can accept any PictureStore and test it with a local implementation.

| Method | Contract |
|---|---|
| put(key, data) | Create once. A collision raises PictureExists. Never replace bytes under an active key. |
| get(key) | Return the stored bytes. PictureMissing signals an absent object. Permission, transport and content failures raise StorageError. |
| delete(key) | Delete the key. Repeat safely if the key is already absent. A missing bucket or denied permission is a failure. |

The key format matches the database constraint, for example `avatars/0123456789abcdef0123456789abcdef.webp`. Passing an arbitrary filename or path fails validation. The adapter limits processed bytes to 5 MiB and checks WebP header markers. This is a sanity check for internal output. Full decoding, pixel limits, orientation, recropping and metadata removal come in 3.4. Never feed raw uploads to this adapter.

## 3 · Implement both backends

- [local.py](api/app/storage/local.py) requires an absolute directory outside the repository. It checks ownership and permissions on the root and avatars directory. It writes a temporary file, flushes it and publishes it with a hard link. Two writers cannot overwrite the same destination. The implementation targets a POSIX filesystem with hard-link support. A crash before unlinking a temporary file can leave an extra file, so use this adapter only for development.
- [s3.py](api/app/storage/s3.py) uses Boto3. PUT sends image/webp, private no-store cache metadata and If-None-Match with a wildcard. The provider decides atomically whether the key is unused. Both [R2](https://developers.cloudflare.com/r2/api/s3/conditional-operations/) and [S3](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html) document this operation. GET bounds the read, checks its length and type, and closes the stream. DELETE distinguishes a missing object from a configuration failure.
- [__init__.py](api/app/storage/__init__.py) selects the adapter in build_store(). It rejects unknown settings, restricts R2 to account endpoints over HTTPS, uses AWS region routing for S3 and prevents local mode on Render. The S3 client uses signed requests, bounded timeouts and retries. The test bypasses this factory only to inject the isolated loopback emulator into the same adapter.
- [.env.example](api/.env.example) lists server settings without secrets. [requirements.in](api/requirements.in) declares Boto3. [requirements.txt](api/requirements.txt) pins it and its dependencies. [requirements-storage-test.txt](api/requirements-storage-test.txt) isolates the emulator from runtime dependencies.

A private bucket policy controls access. Cache-Control only controls caching. The storage adapter has no Clerk identity, so the future service must only use a key from the verified owner's profile or a leased job. Do not mount the directory as static files or expose credentials to Next.js.

## 4 · Connect storage to the 3.2 transaction design

1. Commit a reservation with media_dao.reserve. Use the returned random key once.
2. Call store.put with the processed bytes outside the transaction. Keep the previous picture active.
3. Recheck authorization and version. Call profile_dao.change_picture in a fresh transaction. The trigger consumes the reservation and queues the displaced key.
4. On an ambiguous timeout, check durable state before retrying. A duplicate write cannot be assumed to have succeeded. Verify the expected bytes or abandon the reservation for cleanup. Never delete a potentially attached key on an uncertain commit.
5. A worker commits a lease, calls store.delete, then acknowledges the lease. On failure it schedules a retry. If a profile points to a missing object, display the placeholder and record the discrepancy for reconciliation.

The adapter does no SQL. The DAOs make no storage requests. Changing providers also requires moving existing objects and verifying the copied bytes before switching configuration.

## 5 · Repeat the local checks

The current machine's ignored api/.env already selects local storage. For a new checkout, set PICTURE_STORAGE=local and set PICTURE_ROOT to an absolute, private path outside the repository. Start with a new directory or one owned by you with mode 0700. From api with the project virtual environment active, run the following.

```sh
python -m pip install -r requirements.txt
set -a
source .env
set +a
python -m checks.storage
```

[checks/storage.py](api/checks/storage.py) generates a unique key for a synthetic 512 × 512 WebP. It verifies permissions, reads through a new adapter, rejects a duplicate write, deletes twice and checks for absence. It refuses to run the filesystem test on a hosted store.

Run the optional HTTP check from api in a separate environment.

```sh
python -m venv .venv-storage-test
.venv-storage-test/bin/python -m pip install -r requirements-storage-test.txt
.venv-storage-test/bin/python -m checks.storage --emulator
```

This starts an in-memory Moto server bound to loopback on a random port with dummy credentials. A signed read returned matching bytes and an unsigned GET returned 403. The smoke test checks metadata and repeated deletion, then stops the server. It does not validate cloud IAM, a real R2 token or production bucket privacy.

[tests/test_storage.py](api/tests/test_storage.py) covers configuration errors, invalid keys, local permissions, symlinks, duplicate writers, provider errors and the reservation-to-cleanup flow on a disposable database. The test uses a rollback-only SQL session and a temporary directory. Real workers will use separate committed transactions as described above.

## 6 · Hosted setup for a later checkpoint

1. Create a separate private R2 Standard development bucket. Keep [public access](https://developers.cloudflare.com/r2/buckets/public-buckets/) off for both r2.dev and custom domains.
2. Create a bucket-scoped [Object Read & Write token](https://developers.cloudflare.com/r2/api/tokens/). Keep production and development credentials separate.
3. Set PICTURE_STORAGE=r2, PICTURE_BUCKET, PICTURE_ENDPOINT, PICTURE_ACCESS_KEY_ID and PICTURE_SECRET_ACCESS_KEY on the backend. Use the full HTTPS account endpoint without the bucket name or a trailing slash. The adapter sets region auto. For AWS S3, use PICTURE_STORAGE=s3, provide PICTURE_REGION and leave PICTURE_ENDPOINT empty.
4. Verify an authenticated read, denial of anonymous reads, conditional writes and cleanup on that real bucket before enabling production traffic. Never share tokens in chat or commit .env.
