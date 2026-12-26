# 2.5 · Frontend profile management

Open [the local member page](http://localhost:3000/me) with the web and API servers running. Clerk manages account security. The application stores profile content in PostgreSQL.

## Follow the components in order

1. [me/page.tsx](web/app/me/page.tsx) renders [account.tsx](web/app/account.tsx). The session component waits for Clerk before showing member data. Its key combines the user and session IDs so a switch discards the previous component tree and its draft. The admin path keeps its separate check.
2. [api.ts](web/app/profile/api.ts) requests a current token and sends it to the configured API. Private fetches use no-store. The module converts nullable profile fields into form strings. On save, it trims values, sends only changes, and converts an intentionally cleared optional field into null. Updates include the version that the editor loaded.
3. [Member.tsx](web/app/profile/Member.tsx) provisions the account with PUT /v1/me, then reads GET /v1/me/profile. Only a 404 on the profile read starts onboarding. Other failures show a retry option. A successful read or save supplies the dashboard. The component also opens Clerk security settings. Closing the session cancels outstanding requests.
4. [ProfileForm.tsx](web/app/profile/ProfileForm.tsx) keeps a snapshot of the saved profile and a separate draft. Controlled inputs update the draft on every change. Create uses POST, edit uses PATCH, and Cancel discards the draft. Username is fixed after creation. A failed save leaves edits in memory. Reloading or signing out clears unsaved changes.
5. [useUsername.ts](web/app/profile/useUsername.ts) waits 400 ms after typing stops. Clearing its timer prevents unnecessary requests. Aborting an older request keeps a late answer from replacing a newer result. Create requires an available username, but the server can still reject a simultaneous claim. Retry check handles temporary errors.
6. [Preview.tsx](web/app/profile/Preview.tsx) draws an original landscape and initials. It reads the draft directly without a network call. It excludes birth date and gender. [profile.css](web/app/profile/profile.css) positions the preview alongside the desktop form and below it on small screens. Photo uploads belong to checkpoint 3.
7. [Review.tsx](web/app/profile/Review.tsx) handles conflicts by comparing the original, latest and draft values. If a phone changes location while a laptop edits the bio, the review shows the new location and preserves the draft bio. If both devices edit the bio differently, the user chooses the latest or the draft. Continue editing updates the baseline and version. Only an explicit save sends another write.

## Practice and tests

In web run npm test and npm run build. [Profile tests](web/tests/profile.test.jsx) simulate the API to check debouncing, availability retry, onboarding, cancellation, explicit clearing, recovery and conflict resolution. [Session tests](web/tests/account.test.jsx) check account changes, late responses and sign-out.

For a manual conflict exercise use a disposable member in two tabs. Edit the same bio differently in each. Save one first, then the second. Review the differences in the second tab and select the desired value. Confirm that no extra write happens until you save. Cancel returns to the latest reviewed profile.
