# Checkpoint 3.1 · Picture contract and placeholder

**Complete locally.** Open [My profile](http://localhost:3000/me). A saved profile shows up to two initials. Edit the name to see the preview change, clear the name to see the silhouette and choose Cancel to restore the saved card. The placeholder needs no file, network request or storage account.

[FastAPI docs](http://localhost:8000/docs) describe the running API. The [picture contract](api/contracts/pictures.openapi.json) is a separate OpenAPI 3.1 design for checkpoints 3.5 and 3.7. There is no upload button or picture endpoint in 3.1.

## 1 · Give the browser one fact about the picture

An API contract tells the browser what it can send, what it will receive and how to recover from errors. The profile card needs to know if a picture exists. It never needs bucket credentials, the storage key or a permanent link.

The existing operations all use the same owner response. They require the signed-in member's Clerk bearer token. Provision the account with `PUT /v1/me` before creating the profile.

| Live operation | Example request body | Success |
|---|---|---|
| POST /v1/me/profile | `{"username":"ada_example","display_name":"Ada Lovelace"}` | 201 with the created profile |
| GET /v1/me/profile | None | 200 with the current profile |
| PATCH /v1/me/profile | `{"bio":"Learning system design","version":1}` | 200 with the updated profile |

For example, the PATCH above could return this owner response with `Cache-Control: private, no-store`.

```json
{
  "username": "ada_example",
  "display_name": "Ada Lovelace",
  "bio": "Learning system design",
  "date_of_birth": null,
  "gender": null,
  "location": null,
  "website": null,
  "has_picture": false,
  "version": 2,
  "created_at": "2026-12-26T10:00:00Z",
  "updated_at": "2026-12-26T10:05:00Z"
}
```

- [api/app/schemas/profile.py](api/app/schemas/profile.py) adds a required read-only boolean to ProfileView. The separate creation and update schemas forbid extra fields. That separation enforces the write boundary even when a caller bypasses the form.
- [api/app/services/profile_service.py](api/app/services/profile_service.py) builds this response through one helper for create, read and edit. The current DAO returns rows without an avatar_key column. The helper treats that absence like NULL, so existing profiles work without a migration. In 3.2 the column will let the same helper report a saved key. The response model excludes the key.
- [web/app/profile/api.ts](web/app/profile/api.ts) declares the flag read-only. The editable field list stays unchanged, so neither drafts nor partial saves include picture metadata. Until upload support arrives the card always renders the placeholder.

## 2 · Reject attempts to set picture state through text edits

For example, this request would try to change the picture flag without uploading a picture.

```http
PATCH /v1/me/profile HTTP/1.1
Authorization: Bearer <session-token>
Content-Type: application/json

{"version":2,"bio":"This edit must also fail","has_picture":true}
```

The server returns **422** and leaves both the bio and version unchanged.

```json
{
  "detail": [
    {
      "loc": ["body", "has_picture"],
      "type": "extra_forbidden",
      "msg": "Extra inputs are not permitted"
    }
  ]
}
```

[api/app/core/handlers.py](api/app/core/handlers.py) keeps the location, error type and message. [api/app/main.py](api/app/main.py) registers the handler for FastAPI request validation across the API. This removes raw input and validator context from these responses. Existing authentication errors and version conflicts keep their previous formats. A validation error tells the user to correct a request. A stale edit instead requires fetching the latest version and reviewing the changes.

## 3 · Draw the placeholder from the current name

The saved view in [Member.tsx](web/app/profile/Member.tsx) and the editing view in [ProfileForm.tsx](web/app/profile/ProfileForm.tsx) already render the same card. Neither needs a separate initials state.

1. [Preview.tsx](web/app/profile/Preview.tsx) passes the current display name to [PicturePlaceholder.tsx](web/app/profile/PicturePlaceholder.tsx). On the saved screen the name comes from the API. While editing, it comes from the unsaved draft.
2. The placeholder takes the first visible character of each of the first two whitespace-separated words. It uses Unicode grapheme segmentation when available so a multi-part emoji stays intact. It falls back to a Unicode code point on older browsers. An empty name renders a local SVG silhouette. This is a preview state. Saving a blank display name remains invalid.
3. [profile.css](web/app/profile/profile.css) keeps the existing 96-pixel circle, centers either representation and gives it a subtle inner border. A screen reader gets a single image label. There is no clickable control until an action exists.
4. Cancel discards the draft. React renders the original name again without a picture request. No temporary name is saved.

## 4 · Design the future file requests

All operations below are **planned**. Resolve the owner using the verified session. Use an active account, a saved profile and private, no-store responses. Accept no client-supplied owner or storage key. Limit a picture to one static JPEG or PNG with at most 5,242,880 bytes and 12,000,000 decoded pixels. Orient it, center-crop it to a square and produce a single 512 × 512 WebP without original metadata.

| Planned route | Request | Success |
|---|---|---|
| PUT /v1/me/profile/picture | multipart/form-data with one file and one current version | 200 with full ProfileView, has_picture true and version incremented |
| GET /v1/me/profile/picture | No body | 200 with binary image/webp |
| DELETE /v1/me/profile/picture?version=3 | Current version in the query | 200 with full ProfileView, has_picture false and version incremented |
| GET /v1/admin/users/{account_id}/picture/status | Target account UUID | 200 with only has_picture and version |
| POST /v1/admin/users/{account_id}/picture/removal | JSON with version and a trimmed reason of 1–500 characters | 200 with only has_picture false and the new version |

The last two operations require an active administrator, a second factor verified within 15 minutes and audit logging. The status lookup lets an admin check the version before removal without seeing private profile details or bytes. The existing directory stays unchanged. The removal and its audit write must commit together.

### Example upload after 3.5

```sh
curl -X PUT "$API_URL/v1/me/profile/picture" \
  -H "Authorization: Bearer $SESSION_TOKEN" \
  -F "file=@portrait.jpg;type=image/jpeg" \
  -F "version=2"
```

The multipart encoder sets the boundary. In the browser, use FormData and let fetch set Content-Type. A successful save moves the example profile to version 3. Use that new version for the next text or picture edit. If another tab updates the bio first, the upload must fail with 409 and preserve the existing picture. Keep unsaved text while reviewing the latest profile.

An example admin removal body is `{"version":3,"reason":"Member requested removal"}`. On success the limited moderation response would be `{"has_picture":false,"version":4}`. A member subsequently checking the picture receives 404. If the storage provider is unavailable, the API must distinguish a temporary outage from an absent picture.

### Planned picture errors

The picture routes will use the same error envelope as existing version conflicts. The code drives client behavior. The message is for the person using the app.

```json
{
  "error": {
    "code": "PROFILE_VERSION_CONFLICT",
    "message": "Profile changed. Reload and review your edits before saving again."
  }
}
```

| HTTP | Code | Recovery |
|---|---|---|
| 400 | BAD_MULTIPART | Rebuild the form with a valid boundary. |
| 401 | INVALID_SESSION | Sign in again. |
| 403 | ACCESS_DENIED | Stop. For moderation check the grant and MFA. |
| 404 | PROFILE_NOT_FOUND | Check provisioning and profile creation. |
| 404 | PICTURE_NOT_FOUND | Refresh the profile and use initials if the picture is gone. |
| 409 | PROFILE_VERSION_CONFLICT | Refresh the profile and ask the user to review before retrying. |
| 413 | PICTURE_TOO_LARGE | Reduce the file size or pixel count. |
| 415 | UNSUPPORTED_MEDIA_TYPE | Use the required request format and JPEG or PNG. |
| 422 | INVALID_PICTURE_REQUEST | Correct missing or duplicate fields, a bad version, an empty reason or malformed image data. |
| 429 | RATE_LIMITED | Wait for the number of seconds in Retry-After. |
| 500 | INTERNAL_ERROR | Preserve the draft and check the current state before retrying. |
| 503 | SERVICE_UNAVAILABLE | Keep the last known state. Recheck after recovery. |

Before enabling these routes, add DELETE to the existing CORS allowlist, expose Retry-After to the browser and test preflight from the trusted web origin. Keep picture errors consistent across authentication, validation and service failures. A repeated delete must never remove a newer replacement.

## 5 · Check the work

- [test_profile_api.py](api/tests/test_profile_api.py) verifies the flag on creation, retrieval and edit, checks rejection of has_picture and avatar_key and re-reads the profile to confirm an invalid patch writes nothing.
- [test_picture_contract.py](api/tests/test_picture_contract.py) parses the draft with FastAPI's OpenAPI model, resolves local references and compares ProfileView against live schema generation. It also checks that client input and the admin directory exclude picture fields. This validates a design document. It cannot prove future routes work.
- [profile.test.jsx](web/tests/profile.test.jsx) verifies the saved card, onboarding, initials, accented text, emoji, blank state, cancel behavior and absence of additional fetches.

Verification used a fresh disposable PostgreSQL database. Alembic upgrade and drift checks, 87 backend tests, 13 web tests, Ruff, TypeScript and the Next.js production build passed. The backend test client emitted its existing httpx deprecation warning. The signed-in browser check confirmed the saved card, empty and two-initial previews and cancellation without saving.

**Next step.** Checkpoint 3.2 introduces a nullable avatar_key through Alembic, durable cleanup records, moderation reason support and the associated DAOs.
