# Checkpoint 4.8 · Staff and member session recovery

Imagine Shivang opens a suspension dialog, walks away, and comes back after his MFA window expires. The staff portal clears the dialog. **Check access again** asks the API what Shivang can do now. If Clerk asks for a second factor, completing the prompt lets the portal repeat that access check. Shivang has to reopen the account and make a new decision. The original suspension is never sent automatically.

## 1. Follow the two entry points

| App | First request after Clerk signs in | What opens |
| --- | --- | --- |
| [Staff portal](http://localhost:3001) | GET /v1/admin/me | Directory, audit history or the access recovery screen |
| [Member account](http://localhost:3000/me) | PUT /v1/me, then GET /v1/me/profile | Saved profile, setup form or a recovery screen |

Both apps key the signed-in React tree by Clerk user ID and session ID. Switching accounts or signing out unmounts that tree. Cleanup cancels pending requests and discards private component state. A late response for Alice cannot populate Bob's profile.

## 2. How the staff workspace changes

The files in this section live in the separate **network-admin** repository.

| Component | What it does |
| --- | --- |
| app/account.tsx | Watches Clerk sign-in state. Wraps only the access check with Clerk's useReverification hook. The helper comes from the explicit @clerk/shared dependency in package.json and package-lock.json. |
| app/admin/client.ts | Gets a fresh Clerk token for staff identity checks and commands. Recognizes MFA_REQUIRED on the staff identity endpoint and includes a validated support request ID in access errors. |
| app/admin/useStaffSession.ts | Owns the current permission set, MFA timer, background access checks, cancellation and recovery. Allows only one identity check in flight. |
| app/admin/StaffConsole.tsx | Shows loading, locked or admitted states. Keys the workspace by account ID and sorted permissions. Changes discard previous results, dialogs, filters and reasons. |
| app/admin/Directory.tsx | Renders the member list and detail dialog. Shows target ID, status, display name and access version. Receives allowed actions from the server. Restores keyboard focus to the opening button. |
| app/admin/StatusControl.tsx | Reviews suspension or restoration with a reason. A conflict or an uncertain result offers a fresh account read. |
| app/admin/RoleControl.tsx | Shows the proposed assignments and Owner warning. A new read discards the previous confirmation. |
| app/admin/PictureModeration.tsx | Uses a separate profile version. Checks whether a picture exists, requires a reason and confirmation for removal, and supports checking status again after an uncertain outcome. |
| app/admin/AuditHistory.tsx | Fetches permitted history and individual details. Forwards access failures to the shared session handler. Closing a detail restores focus to Inspect. |
| app/admin/directory.css | Makes keyboard focus visible, allows navigation to wrap, and styles the recovery screen. |

The portal routes by permission. A reviewer with audit.read alone opens history without requesting member data. A Moderator with users.read opens the directory. Someone with both can switch views. Only an eligible Owner sees role-management controls on another account.

**Example.** If an Owner becomes an Auditor while a directory dialog is open, the next identity check returns a different permission set. React unmounts the old workspace and opens history. If the account loses its final role, the next denied request clears the workspace. If the permissions stay unchanged, a routine check leaves the review in progress.

The API checks current authority for every protected request. Both visible apps also recheck access every 60 seconds, when a tab becomes visible and when connectivity returns. The interval is a local design choice. It limits how long an idle connected screen normally waits to notice a change. Browser throttling, outages and pending requests can delay it. There is no server push. Each staff identity probe is itself audited, so one continuously visible staff tab can generate about 60 scheduled checks per hour.

## 3. Follow MFA expiry and recovery

1. Clerk supplies a signed token. The API verifies the token and staff origin. The authorization service loads the current account and assignments from PostgreSQL.
2. The existing policy uses the signed second-factor age in whole minutes and elapsed time since token issuance. A reported age of 15 is still allowed until the next whole minute. A reported age of 16 is denied. Missing or invalid evidence never authorizes a request.
3. GET /v1/admin/me returns mfa_remaining_seconds when access is allowed. For example, a second-factor age of 15 and a token issued 30 seconds ago give about 30 seconds remaining. The browser subtracts request time and starts a local timer. A new JWT alone does not reset second-factor age.
4. At expiry the portal clears both directory and audit data. An actual API denial can clear them sooner.
5. Choose **Check access again**. The portal requests a fresh token. If the API returns MFA_REQUIRED, the [Clerk reverification flow](https://clerk.com/docs/guides/secure/reverification) requests a second factor. Its retry calls only GET /v1/admin/me. The backend checks the signed evidence again before admitting anyone.
6. Cancelling the prompt, losing staff access or returning without acceptable second-factor evidence keeps the portal locked. Sign out and sign back in with MFA if the current session cannot recover. A suspended account needs restoration.

The timer improves the interface. The API still checks authorization even if a browser timer is paused or changed.

### Backend file map

- [policies/admin.py](api/app/policies/admin.py) computes remaining seconds and uses the same calculation for the allow or deny decision. This preserves the whole-minute boundary.
- [services/authorization.py](api/app/services/authorization.py) distinguishes a stale second factor on the current active staff account's identity check. A member without a staff assignment and a suspended staff account both receive a general denial.
- [services/admin_service.py](api/app/services/admin_service.py) and [schemas/admin_controls.py](api/app/schemas/admin_controls.py) return permissions and the remaining seconds. [checks/admin_contract.py](api/checks/admin_contract.py) generates the [OpenAPI contract](api/contracts/admin.openapi.json).
- [core/exceptions.py](api/app/core/exceptions.py) and [core/handlers.py](api/app/core/handlers.py) define and translate the two specific recovery signals. Both use HTTP 403 with a request ID. The member response omits the internal suspension reason.
- [services/audited.py](api/app/services/audited.py) records a refused staff verification as a denied event. [services/account_service.py](api/app/services/account_service.py) checks the member account and reports suspension without reactivating the account.

## 4. Understand the member states

| Situation | Member experience |
| --- | --- |
| Signed out | Clerk sign-in prompt |
| Active account with a profile | Private profile and picture controls |
| Successful provisioning followed by profile 404 | Profile setup |
| ACCOUNT_SUSPENDED | Profile, account ID, drafts and picture controls disappear. Check access again after restoration. |
| Other 403 | Access restricted. No claim about the reason. |
| Missing token or 401 | Session expired. Refresh session requests a fresh token and reloads saved data. |
| Initial network or service failure | Profile temporarily unavailable with Retry. No setup form appears. |
| Connectivity failure during an idle check | A warning marks existing data as potentially stale. The local draft stays in memory. A later denial clears it. |

[account.tsx](web/app/account.tsx) separates sessions. [Member.tsx](web/app/profile/Member.tsx) provisions the account and loads its profile, then uses a lightweight GET /v1/me for rechecks. [api.ts](web/app/profile/api.ts) sends uncached authenticated requests, links individual cancellation to session cancellation and forwards denials from profile, username and picture actions. [MemberRecovery.tsx](web/app/profile/MemberRecovery.tsx) selects the message and action. [profile.css](web/app/profile/profile.css) styles the recovery screen and keyboard focus.

[ProfileForm.tsx](web/app/profile/ProfileForm.tsx) keeps edits in memory while the session remains authorized. [PictureEditor.tsx](web/app/profile/PictureEditor.tsx) releases temporary image URLs when it unmounts. The stored profile and picture survive suspension. Unsaved changes discarded on denial are not recovered.

## 5. Recover safely from uncertain writes

Suppose a suspension commits but the connection drops before the response arrives. The portal cannot infer the outcome. Use **Check current account** to read the latest account state and version. If the account is already suspended, the available action becomes Restore. If the original change did not happen, review the current details and confirm again. Check audit history to establish who made a change.

HTTP 409 means the earlier decision cannot be applied to the current state. A failed response or connection loss leaves the result uncertain. Neither path automatically repeats a write. The same rule applies to role changes. For picture removal, check picture status again. Cancelling a browser request cannot undo a transaction that already committed.

## 6. Verification and remaining checks

- [Backend enforcement tests](api/tests/test_enforcement.py) cover MFA age, denial auditing, suspension, restoration and access changes while requests wait. The lock test refreshes PostgreSQL's activity snapshot to observe newly connected workers.
- [Member profile tests](web/tests/profile.test.jsx) cover expiry, background suspension, restoration and draft behavior during connection loss. [Account tests](web/tests/account.test.jsx) check session switching and late responses.
- Staff tests in tests/history.test.jsx and tests/directory.test.jsx cover expiry without interaction, permission changes, cancellation, pending responses, conflict recovery and a single write after a lost response.
- [Chrome integration check](api/checks/picture_browser.cjs) exercises both React apps with disposable PostgreSQL and signed test identities. It verifies the 375-pixel layout, Enter and Escape, focus restoration in both dialogs, simulated second-factor recovery and revocation while a real audit detail is open.
- 221 backend, 29 staff and 21 member tests passed. Both production builds passed. Both local apps and API health responded successfully. Anonymous identity checks returned 401.

No migration was needed. The database remains at c047ade19b2f. A real Clerk challenge with the configured tenant and hosted-origin testing remain unverified. Checkpoint 4.9 is the full release rehearsal.
