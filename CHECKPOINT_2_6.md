# 2.6 · Admin user directory

Open [the directory](http://localhost:3000/admin) after an admin sign-in with MFA. The page is read-only. Users without a grant or recent second factor receive no directory data. Set Rows to 1 to practice pagination on a small database.

## 1. Define the read contract

[Routes](api/app/routes/v1/admin.py) use the verified Clerk identity. [Schemas](api/app/schemas/directory.py) bound the page size to 1–100, default 20. Only ID, join time, username, display name, account status and profile completion are returned. The DTO excludes the Clerk subject, birth date, gender, location, website and bio.

| GET path | Result |
|---|---|
| /v1/admin/users?limit=20 | items, next_cursor and has_more |
| /v1/admin/users?q=alex&status=active&profile=complete | Case-insensitive substring match with combined filters |
| /v1/admin/users/stats | Global registered, active, complete and pending counts |
| /v1/admin/users/{account_id} | A fresh, separately audited lookup of permitted fields |

## 2. Join before paginating

The [directory DAO](api/app/dao/directory_dao.py) starts with accounts and uses a left join. A registration that has no profile keeps its row. Its name and username are null and profile_completed is false. An inner join would hide these accounts. The profile primary key prevents duplicate matches. One list query retrieves the whole page without a separate profile lookup for every row.

~~~sql
SELECT a.id, a.created_at, a.status, p.username, p.display_name,
       p.account_id IS NOT NULL AS profile_completed
FROM accounts AS a
LEFT JOIN profiles AS p ON p.account_id = a.id
WHERE (a.created_at, a.id) < (:last_time, :last_id)
ORDER BY a.created_at DESC, a.id DESC
LIMIT :page_size_plus_one;
~~~

## 3. Move the cursor

The first page omits the WHERE position. Suppose the order is 10:05 C, 10:05 B, 10:04 A and the limit is two. Read three rows, show C and B, and encode B's timestamp and UUID. The extra row proves there is another page. The next query starts strictly after B and returns A. The UUID resolves equal timestamps. A newer signup does not shift that boundary. The existing composite index supports this ordering. Each page reflects a fresh database read, so edits to a filter field can move accounts into or out of results.

The [service](api/app/services/directory_service.py) encodes a position in URL-safe Base64 and checks the timestamp and UUID on decode. The cursor is readable and has no authorization power. Clients must keep the same filters. Previous uses a browser stack of earlier page boundaries. Changing filters or page size resets it.

## 4. Search and count

The [dashboard](web/app/admin/Directory.tsx) waits 350 ms after typing and cancels stale requests. The [API client](web/app/admin/client.ts) sends a session token and disables caching. SQLAlchemy binds parameters and escapes wildcard characters so searching for an underscore matches an actual underscore. Pending users have no names to search, so clear the search to see them. The [responsive styles](web/app/admin/directory.css) switch from a table to stacked records on narrow screens.

Statistics are global, fetched separately and refreshed on demand, on returning to the tab and every five minutes. A substring search or exact total can still scan many rows. Before scaling, measure query plans on representative data and evaluate trigram indexes and precomputed counts. The setup is not load-tested for millions of users.

## 5. Authorize and audit

The [admin service](api/app/services/admin_service.py) verifies active status, a current grant and the second-factor age on each request. The [audit DAO](api/app/dao/admin_dao.py) writes the actor subject, event, time and optional target UUID. [Revision 0b4efbe65c8d](api/migrations/versions/0b4efbe65c8d_audit_directory_target.py) adds the nullable target without modifying old rows. Detail events identify the account requested, including missing lookups. List and search events describe the operation without storing the search string or returned records.

An allowed read returns after the transaction commits. If audit insertion fails, no result is returned. Denials commit the event before a 403 is raised. Authentication failures and malformed requests rejected before the service do not create directory events. Audit records do not contain JWTs. Search terms travel in query strings, so keep query strings out of server and proxy access logs. Tamper-resistant production logging is future work.

## 6. Verification

Run alembic upgrade head on both development and separate test databases using the README instructions. Run python -m pytest -q tests/test_directory.py from api and npm test from web. The [database tests](api/tests/test_directory.py) cover ties, insertions between pages, projection, literal searches, filters, denial, audit failures and permission revocation. The [component tests](web/tests/directory.test.jsx) simulate API responses to check navigation, search, empty results, details and clearing data after denial.
