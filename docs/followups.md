# Follow-ups

Non-blocking review findings and ideas, to pick up in a later milestone. Newest at the bottom.
Format: `- [Mxx] finding (source: PR #n)`.
- [M10] Disable `/api/docs` and `/api/openapi.json` through a setting before public hosting (source: PR #2).
- [M10] Consider pinning GitHub Actions by commit SHA (source: PR #2).
- [M10] Root CLAUDE.md Commands use this machine's absolute path; fine for the builder, but say so for
  other contributors or use a placeholder (source: PR #2).
- [M09] Move nginx security headers into one `include` file; they are repeated in 3 locations (source: PR #2).
- [M10] Bump GitHub Actions (checkout, setup-node, setup-uv) to releases that run on Node 24; CI warns that Node 20 is deprecated (source: CI on dev).
- [M10] Rate-limit login per account as well as per IP, to slow distributed guessing (source: PR #4).
- [M10] Register race: tell `username_taken` from `email_taken` by constraint name (`exc.orig` diag), not by
  searching the error text (source: PR #4).
- [M09] Frontend bundle is over 500 kB; split routes with `React.lazy` (source: vite build warning, M01).
- [M10] Sign out / revoke-current can send two `Set-Cookie` headers (refresh, then delete) when the session's
  last-used time was due for refresh; harmless, untidy (source: PR #4 round 2).
- [M10] Alembic post-write hook `ruff check --fix` errors on unfixable findings although the revision is
  written; consider `--exit-zero` (source: PR #4 round 2).
- [M10] WebSocket: a socket can outlive its session's natural 30-day expiry (checked only at the handshake);
  re-check periodically or close at expiry (source: PR #6).
- [M10] WebSocket: cap sockets per user/session; every presence change goes to every socket (source: PR #6).
- [M10] `resolve_session` can raise `StaleDataError` if the session row is deleted between the read and the
  last-used update (HTTP and WS); treat as unauthenticated (source: PR #6).
- [M03/M05] Presence is broadcast to every signed-in user (logged decision); revisit if rooms or contacts
  need presence to be private (source: PR #6).
- [M04] Room row lock (`FOR UPDATE`) will briefly block message inserts that reference the room (FK
  `KEY SHARE`); switch membership changes to `FOR NO KEY UPDATE` if it shows (source: PR #8).
- [M09] Room view keeps the "you were removed" notice after an unban + rejoin from another tab, until the
  user navigates away (source: PR #8).
- [M10] Test the 64-character limit on the invite username; consider allowing the emoji zero-width joiner
  between two emoji in room names (Cf is rejected as a whole) (source: PR #8 round 2).
- [M09] Room chat: a reconnect reloads the newest page and drops older loaded pages, so a reader scrolled far
  up loses their place; consider fetching only what changed (source: PR #10).
- [M09] Room chat: a message deleted while the post-reconnect reload is in flight can reappear until the next
  reload (source: PR #10).
- [M05] `useRoomMessages`: an older-page load that starts while a newest-page reload is in flight can still be
  accepted; bump the generation again when the reload applies its result (source: PR #10 round 2).
- [M10] `_error` helper is repeated in contacts, dialogs, messages and rooms modules (source: PR #12).
- [M07] Sidebar dialog list is not refetched for messages from already listed peers, so `last_message_id` and
  the "Other dialogs" order go stale until a reconnect or contact change; update from the frame when unread
  indicators land (source: PR #12 round 2).
- [M10] Upload cancelled mid-copy leaves the stored file until the next startup sweep (the thread copy
  finishes after the request is gone) (source: PR #14).
- [M10] No rate limit or per-user quota on uploads; the multipart body (up to 25 MB) is spooled before the
  auth check runs (source: PR #14).
- [M09] Downloads through nginx carry two CSP headers (nginx's and the backend's stricter one); browsers
  enforce both. Note it in frontend/CLAUDE.md or hide the backend's in the `/api/` location (source: PR #14).
- [M09] Pasting several files attaches only the first, silently; say so in the UI (source: PR #14).
- [M10] An upload cancelled during the commit itself can leave a committed message whose file was just
  removed by the cleanup (tiny window) (source: PR #14 round 2).
- [M10] Unread: `GET /api/unread` replaces the whole map, so a message arriving between the server's snapshot and
  the response is undercounted until the next reconnect (millisecond window) (source: PR #16).
- [M10] Unread: another tab can briefly show 0 when a read's count is computed just before a new message commits
  but its `unread` frame arrives after that message's frame; only when no visible tab shows that chat
  (source: PR #16).
- [M10] `unread.py` raises `HTTPException` directly instead of an `_error` helper; fold into the shared helper
  (source: PR #16).
- [M10] Account deletion reads the user's room list before locking: a room joined or created in another tab
  during the deletion gets no `room_changed`, and a join/create losing that race answers 500 to the deleting
  user's own tab (source: PR #18).
- [M10] Account deletion racing `DELETE /api/rooms/{id}` on a room the user wrote in can deadlock (both
  cascade through the same message rows); Postgres aborts one with a 500. Rare (source: PR #18).
- [M09] Account deletion sends `room_changed` only to rooms the user was a member of; rooms where the user was
  banned or invited keep a stale Banned/Invitations tab until a refetch (source: PR #18).
- [M10] `room_bans.banned_by_id` and `room_invitations.invited_by_id` have no index; each account deletion
  scans both tables for the `SET NULL` (source: PR #18).
