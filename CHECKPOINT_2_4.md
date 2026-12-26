# 2.4 · Retrieve and edit a private profile

## Follow the request

1. [main.py](api/app/main.py) allows PATCH from the configured frontend. [profiles.py](api/app/routes/v1/profiles.py) exposes GET and PATCH /v1/me/profile. Both use the verified Clerk subject. The response contains private data and has Cache-Control set to private, no-store.
2. [schemas/profile.py](api/app/schemas/profile.py) shares validation between creation and editing. GET returns ProfileView. PATCH requires an integer version and at least one editable field. writable_fields uses exclude_unset to distinguish missing keys from explicit nulls. It removes version from the update values.
3. [profile_service.py](api/app/services/profile_service.py) resolves an active account and owns the transaction. [profile_dao.py](api/app/dao/profile_dao.py) filters reads and writes by that account's UUID.
4. [exceptions.py](api/app/core/exceptions.py) and [handlers.py](api/app/core/handlers.py) distinguish a missing profile (404) from a concurrent edit (409 with error.code PROFILE_VERSION_CONFLICT). Missing or invalid authentication returns 401, suspended accounts get 403 and invalid bodies get 422.

## Example

Fetch GET /v1/me/profile with a Clerk session bearer token. Suppose the response contains version 7. Send PATCH /v1/me/profile with the same authentication and a JSON body like this one.

~~~json
{"version":7,"bio":"Learning PostgreSQL","location":null}
~~~

A 200 returns the complete profile with version 8. The bio changes, location clears and omitted fields stay intact. Optional fields are bio, date_of_birth, gender, location and website. You can change display_name but cannot clear it. Username, owner and timestamps cannot be supplied on PATCH.

## Why compare versions?

A member might leave a laptop form open while saving from a phone. Keeping a database transaction open during that editing time would tie up a connection and could block other requests. Optimistic concurrency uses a short transaction at save time. PostgreSQL still locks the row during the update.

~~~sql
UPDATE profiles
SET bio = :bio, location = NULL, version = version + 1, updated_at = now()
WHERE account_id = :verified_account_id AND version = :expected_version
RETURNING *;
~~~

Both devices might send version 7. The first committed update increments it to 8. The second update no longer matches, even if both requests began together. Only after a zero-row update does the service query that owner's profile to distinguish missing from stale. Every accepted PATCH increments the version, including repeated values. All future writers must follow the same rule.

The version covers the entire row. Even a change to another field can cause a conflict. Keep the unsaved draft, fetch the latest profile, show the differences and let the user review before retrying with the new version. Never silently replay an old edit with a fresh version.

## Reproduce the test

From api with the dedicated migrated TEST_DATABASE_URL in the README, run python -m pytest -q tests/test_profile_api.py -k same_version_race. [The test](api/tests/test_profile_api.py) starts two requests together, checks for one 200 and one 409, reads back the winning data, then verifies a reviewed retry preserves it. The full backend suite passed 68 tests. No new migration was needed.
