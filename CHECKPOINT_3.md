# Checkpoint 3 · Private profile pictures

**3.1–3.8 complete locally.** Hosted Clerk and bucket verification remain deployment tasks. Members with a saved profile can add, replace and remove one picture. The existing initials stay visible until a picture loads. Only the owner can fetch the image. An administrator with recent MFA can remove it with an audited reason. Admin directory responses remain unchanged.

Local tests use private files and an S3 emulator. The hosted design uses a private S3-compatible bucket and the existing FastAPI service. R2 Standard is recommended for hosting. A CDN is a later experiment because a private picture has just one authorized viewer.

## 1 · Follow the data

```text
Browser running Next.js from Vercel
      │ Clerk session token + image or read request
      ▼
FastAPI on Render ── verify identity and active account
      │
      ├── Picture service ── image decoder and encoder
      │       │
      │       ├── Profile and media DAOs ── PostgreSQL
      │       │                            profile version, key, cleanup jobs
      │       └── Storage adapter ────────── Private object storage
      │                                     processed image bytes
      ▼
Authenticated image response to the owner
```

Vercel serves the UI. The browser sends the upload directly to the Render API, which already knows how to verify Clerk tokens. Clerk handles identity. The application owns the profile picture. Storage credentials stay on the server.

### What object storage does

A bucket holds objects. Each object contains bytes and metadata such as a content type. A key such as `avatars/9f81…/picture.webp` identifies the object inside that bucket. The slashes organize names by prefix. The application uses operations like PUT, GET and DELETE. See [S3 concepts](https://docs.aws.amazon.com/AmazonS3/latest/userguide/Welcome.html).

The service generates a new random key on every replacement. PostgreSQL stores the current key in a nullable `profiles.avatar_key` column. NULL means show initials. The owner ID already lives on the profile. The original filename, raw upload, permanent URL and credentials stay out of that row. A random key reduces predictability. Authorization still comes from the API and private bucket policy.

### What a CDN does

A content delivery network has servers near viewers. The source of the image is called the origin. When an authorized request reaches an edge server, an available cached copy is a **hit**. A **miss** makes the edge fetch the object from the origin before returning it. An expired copy may need revalidation. A new key on replacement gives the new picture a distinct cache entry.

For example, with 100 authorized requests for one image at one edge, an initially empty cache and no expiry or eviction, one origin fetch could serve 100 requests. With 100 different images requested once each, all 100 could miss. Measure actual reuse before adding a CDN.

For this release, fetch the bytes through FastAPI with the Clerk Authorization header and return `Cache-Control: private, no-store`. The browser can display a temporary blob URL. Never cache the shared path `/v1/me/profile/picture` across users. A normal image tag cannot add this bearer header by itself.

A later architecture could issue short-lived signed CDN URLs after authentication. The edge must validate access **before every cache hit or miss**, and direct public access to the origin must remain blocked. A copied signed URL can be used by another person during its validity. That conflicts with strict owner-only access. Keep the API path unless the edge can enforce identity and revocation or the product explicitly changes the privacy requirement. Removing an origin object alone does not evict cached copies. See [CloudFront private delivery](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-signed-urls.html) and [presigned URL permissions](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html).

## 2 · Proposed API and data model

[Checkpoint 3.1](CHECKPOINT_3_1.md) separates the live profile changes from the planned picture operations.

| Request | Input and result |
|---|---|
| GET /v1/me/profile | Add has_picture and reuse the existing version. Keep avatar_key internal. |
| PUT /v1/me/profile/picture | Multipart file and expected profile version. Return updated profile and version. |
| GET /v1/me/profile/picture | Resolve the current user's key and stream image/webp. Return 404 when absent. |
| DELETE /v1/me/profile/picture | Expected version in a query parameter. Clear the pointer and return the updated profile. |
| GET /v1/admin/users/{account_id}/picture/status | Audit this admin read and return only picture presence and version. |
| POST /v1/admin/users/{account_id}/picture/removal | Require active admin grant, recent MFA, expected version and reason. Commit removal and audit together. |

An admin-only moderation response can provide the current version and picture presence without returning bytes or a storage key. A future admin preview would require its own permission and audit policy.

- **profiles** gains a nullable, unique avatar_key. The existing profile version guards edits to both text and pictures. A stale save returns 409. On refresh, preserve any unsaved bio draft.
- **Media job records** track the generated key, state, next attempt time and retry count. Reserve a key before the upload with a recovery deadline. A scheduled cleanup process can reclaim abandoned uploads even after a crash. Keep failed jobs visible for retry. Use Alembic and DAOs for these changes.
- **Admin events** record actor, target, outcome, time and a required removal reason. Extend the current schema for the reason if needed. Keep image contents, tokens and signed URLs out of logs.

## 3 · Replace a picture without losing the old one

Suppose the profile points to image A at version 7.

1. Check the active account and enforce bounded upload size. Accept one static JPEG or PNG up to 5 MiB, 12 million pixels and 16,384 pixels per side. Bound request overhead, processing time and simultaneous decodes as well.
2. Verify the decoded format, reject malformed or animated input, apply orientation, center-crop, resize to 512 × 512 and re-encode to static WebP without EXIF or GPS metadata. Show the crop in the UI. Discard the original. See [OWASP file upload guidance](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html).
3. Reserve a fresh key B in a short transaction. Upload the processed picture to B outside the database transaction. A stays visible throughout.
4. In a second short transaction, confirm the reservation is valid and the account is still active. Update the owner's profile only if its version is still 7. Set the key to B and the version to 8, consume the reservation and enqueue cleanup of A. Commit together.
5. A cleanup job claims expired reservations or pending deletions, confirms the key is unreferenced and deletes it safely. Never reuse keys. Coordinate claims with the finalization transaction so an expired upload cannot become active during cleanup. A repeated deletion of an already absent object counts as success.

| Failure | Required behavior |
|---|---|
| Upload fails | A stays visible. The reservation eventually expires. |
| Another tab saves first | Return 409, preserve the winning changes and clean up B. |
| Commit outcome is unknown | Re-read durable state before cleanup. A timeout alone cannot prove B is unused. |
| Cleanup service is unavailable | Serve the current picture and retry the durable job later. |
| Admin audit write fails | Roll back the removal and cleanup job together. |
| Member signs out while a download runs | Cancel the fetch, discard late responses, revoke the blob URL and restore initials. |

PostgreSQL cannot roll back a bucket write. Durable cleanup closes this gap. A scheduled command can process jobs initially. Later, a queue and workers can handle more volume. Pub/sub can notify other sessions, while durable state remains available for missed events.

## 4 · Implementation checklist

- [x] **3.1 · [Picture contract and placeholder](CHECKPOINT_3_1.md).** Defined owner and moderation requests, errors and limits. Verified read-only picture presence, live initials, empty state and cancellation.
- [x] **3.2 · [Picture persistence and durable cleanup](CHECKPOINT_3_2.md).** Migrated avatar keys, cleanup jobs and audit reasons. Verified rollback, competing updates and worker leases.
- [x] **3.3 · [Private storage adapters](CHECKPOINT_3_3.md).** Verified private local storage and S3 emulation including unsigned read denial. Real R2 bucket verification remains a hosted deployment task.
- [x] **3.4 · [Image validation and processing](CHECKPOINT_3_4.md).** Verified bounded JPEG and PNG decoding, orientation, center crop, metadata removal and WebP storage round trips.
- [x] **3.5 · [Owner picture APIs and cleanup worker](CHECKPOINT_3_5.md).** Verified upload, read, replacement, deletion, conflicting edits, API restart and cleanup recovery.
- [x] **3.6 · [Private profile picture editor](CHECKPOINT_3_6.md).** Added local preview, upload, replacement and removal. Tested session changes and unsaved drafts.
- [x] **3.7 · [Audited admin picture removal](CHECKPOINT_3_7.md).** Verified fresh MFA, reason validation, stale versions, concurrent removals and audit rollback.
- [x] **3.8 · [Local end-to-end verification](CHECKPOINT_3_8.md).** Checked account isolation, storage faults, crash recovery, emulated private S3 and read latency. Defer CDN caching. Hosted checks remain.

**Pass condition.** B cannot read, replace or delete A’s picture. Failed replacement preserves the current picture. Removal stops new authorized reads of the removed image, cleanup survives restart and every admin removal is audited.
