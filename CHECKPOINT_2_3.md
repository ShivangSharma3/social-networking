# 2.3 · Create a private profile

Start with an active Clerk session and an account provisioned by PUT /v1/me. The new endpoints require Authorization with a Bearer session JWT. Use the browser SDK to get the token in the future onboarding form. Never ship the Clerk secret key to the browser.

## Trace a request

1. [main.py](api/app/main.py) includes the profile router under /v1 and allows POST from the configured frontend. [routes/v1/profiles.py](api/app/routes/v1/profiles.py) defines the two HTTP contracts. [dependencies/auth.py](api/app/dependencies/auth.py) supplies the verified subject.
2. [schemas/profile.py](api/app/schemas/profile.py) trims names, normalizes ASCII usernames to lowercase, rejects reserved names, restricts links to HTTP(S) without embedded credentials and validates dates against the UTC day. Extra fields are rejected. Only username and display_name are mandatory. ProfileView is for the owner and can include a birth date. Never reuse it for public search.
3. [services/account_service.py](api/app/services/account_service.py) resolves an active account in the caller's transaction. [services/profile_service.py](api/app/services/profile_service.py) gets the owner ID from that account, converts the HTTP URL into text and returns the inserted row through ProfileView. A successful transaction commits on exit.
4. [dao/profile_dao.py](api/app/dao/profile_dao.py) runs a parameterized existence query or an INSERT RETURNING statement. PostgreSQL supplies version 1 and timestamps. The DAO never commits.
5. A conflicting insert rolls back. The service maps only the known primary-key and unique-username violations to [exceptions.py](api/app/core/exceptions.py). [handlers.py](api/app/core/handlers.py) returns a 409 with error.code and error.message. Earlier authentication errors retain their detail field.
6. [dependencies/username_limit.py](api/app/dependencies/username_limit.py) counts availability requests by signed-in subject in a fixed 60-second window. The development limit is 30. A 429 includes Retry-After. Restarting clears counters and replicas count separately. Shared limits belong in checkpoint 5.

## Example

GET /v1/usernames/Alice_7/availability might return

~~~json
{"username":"alice_7","available":true}
~~~

POST /v1/me/profile accepts

~~~json
{"username":"Alice_7","display_name":"Alice","bio":"Learning databases","website":"https://example.com"}
~~~

Expect 201 with the private profile. A check never reserves a name. On USERNAME_TAKEN let the member choose again. On PROFILE_EXISTS stop onboarding. GET and PATCH are scheduled for 2.4. Invalid inputs return 422. Missing credentials return 401, suspended accounts 403 and missing local accounts 404.

## Verification

Run the [README](README.md) test commands against a disposable migrated database. [test_profile_api.py](api/tests/test_profile_api.py) covers 22 cases including concurrent requests for a single username or account, owner isolation, retry after rollback, CORS, input validation and rate limiting. [conftest.py](api/tests/conftest.py) selects the test database before importing the application. [api_helpers.py](api/tests/api_helpers.py) shares an HTTP client and locally signed test identities across the API tests.

The development smoke test created cp23_test_member for the existing synthetic member and revoked the test session. The admin account has no profile yet.
