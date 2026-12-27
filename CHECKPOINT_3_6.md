# Checkpoint 3.6 · Private picture editor

Open [My profile](http://localhost:3000/me) after signing in. Save a profile first so the API has a profile version to check. Choose **Add picture**, select a JPEG or PNG, check the circular preview and press **Save picture**. Use **Change picture** to replace it or **Remove** followed by **Yes, remove** to delete it. Picture changes take effect independently of text edits.

## 1. Give the profile card a place for the editor

[Preview.tsx](web/app/profile/Preview.tsx) draws the landscape and name. It accepts a React child in the avatar position. With no child, onboarding renders the existing [PicturePlaceholder](web/app/profile/PicturePlaceholder.tsx) with initials or a silhouette. [Member.tsx](web/app/profile/Member.tsx) supplies the editor once a saved profile exists. It keeps the returned profile in state and disables entering edit mode during a pending picture choice.

## 2. Preview the local file

[PictureEditor.tsx](web/app/profile/PictureEditor.tsx) opens a file input from a button. The selected File stays in component state. A temporary blob URL gives the image element a way to read those local bytes. The editor waits for the browser to load the picture before enabling Save. Cancel discards the choice. React effect cleanup releases the URL after cancellation, replacement or unmount. See [MDN on object URLs](https://developer.mozilla.org/en-US/docs/Web/API/URL/createObjectURL_static).

The client checks the JPEG or PNG type, a nonzero size up to 5 MiB, 12 million pixels and 16,384 pixels per side. Dimensions are checked after browser loading. These checks provide quick feedback. A client can bypass them, so the backend still validates the original upload and processes it with Pillow.

[profile.css](web/app/profile/profile.css) uses a square frame, centered object-fit cover and rounded edges. Think of the preview as a window over the original image. It approximates the crop. The saved image comes from the processed WebP, which may look slightly different.

## 3. Send the file and the version together

[api.ts](web/app/profile/api.ts) builds FormData for PUT `/v1/me/profile/picture`. It appends the original bytes under `file` using a neutral filename and the current profile version under `version` as text. The browser sets the multipart Content-Type and adds a boundary separating the two parts. Setting a JSON header would break parsing. See [MDN on multipart submissions](https://developer.mozilla.org/en-US/docs/Web/API/XMLHttpRequest_API/Using_FormData_Objects).

The original bytes can contain metadata. They travel to the API for processing, so use HTTPS in deployment. The button shows Uploading while the request is pending. Replacement uses the same PUT. Confirmed removal sends DELETE to the same path with the version in the query string. Both return an updated profile. The backend owns cleanup of old storage objects.

## 4. Display private bytes

SavedPicture in PictureEditor.tsx only runs for a profile with has_picture set. The API client requests GET `/v1/me/profile/picture` with a Clerk bearer token in the Authorization header and cache mode no-store. The API determines the owner from the verified session. There is no user ID supplied by the picker. The browser receives image bytes without a storage URL or bucket credentials.

The client checks for image/webp and creates a temporary URL from the response Blob. The image element sees only that URL. Initials and a retry button handle failed reads. A blob URL is a display mechanism. Authorization happens at the API. An authorized viewer can still copy displayed content.

[account.tsx](web/app/account.tsx) keys the member tree by user and session. Sign-out or a session switch unmounts the old tree. Cleanup aborts pending reads and releases URLs. Late results are ignored. Aborting a request cannot undo a server transaction that already committed.

## 5. Keep drafts and writes consistent

[ProfileForm.tsx](web/app/profile/ProfileForm.tsx) keeps the last saved profile separate from the text draft. For example, start at version 4, type a bio and save a picture. The server returns version 5. The bio remains unsaved. Saving text now sends the changed fields with version 5. Cancelling text keeps the saved picture. A version change remounts the editor and fetches fresh bytes even if has_picture stayed true.

If another tab wins, a 409 triggers a fresh read. In edit mode [Review.tsx](web/app/profile/Review.tsx) helps reconcile text. The user can inspect the current picture and reselect a file. A missing picture during a write also triggers a refresh. A lost response or server error offers **Refresh profile** because the save may already have succeeded. The editor never automatically repeats the mutation.

## 6. Verify

Run `npm test`, `npx tsc --noEmit` and `npm run build` from web. [Profile tests](web/tests/profile.test.jsx) simulate file selection, image loading, failed reads, retries, pending writes, conflicts, draft preservation and late responses. [Account tests](web/tests/account.test.jsx) simulate Clerk session changes and sign-out.

The local run passed 20 frontend tests, type checking and the production build. A separate one-off check ran the compiled client against FastAPI with a disposable PostgreSQL database, test issuer and temporary storage. PNG upload, WebP retrieval, stale deletion rejection, JPEG replacement, deletion and the final 404 passed.

A live two-account browser check remains for 3.8. Use test accounts and disposable pictures. Confirm that a selected preview disappears on sign-out, the second account sees only its own card, and a stale tab cannot delete the newer picture.
