# Decisions log

Newest at the bottom. Tags: `[owner]` decided by Ruben, `[routine]` cheap to reverse,
`[would-have-asked]` the builder would have asked Ruben but he was away.

## 2026-12-10 (setup, with Ruben)
- [owner] Python backend with uv, FastAPI, SQLAlchemy 2 + Alembic, PostgreSQL in Docker Compose.
- [owner] Frontend: React + TypeScript + Vite + Material UI, with ARIA/a11y.
- [owner] Password reset mail goes to a Mailpit container in dev; real SMTP must be a config change only,
  because the app will later be hosted publicly.
- [owner] Git flow: milestone branch -> PR -> review -> `dev`; `dev` -> `main` at working stages with
  0.x tags; `main` at v1.0.0 satisfies requirement sections 1-5 and 7. Push after every commit.
- [owner] Anything beyond the requirements, and section 6 (Jabber/XMPP), lives on `next`, not `main`.
- [owner] While Ruben is away the builder does not stop for questions; it decides and logs here.
- [would-have-asked] Server-side sessions with an HttpOnly cookie instead of JWT, because requirement
  2.2.4 needs a list of sessions that can be revoked one by one. (Chosen by the planning session.)
- [would-have-asked] One backend process with in-memory presence and connection registry. Enough for
  300 users; scaling out would need a shared broker. (Chosen by the planning session.)
- [routine] App on http://localhost:3080, Mailpit UI on 8025; ports 8080, 5672 and 15672 are in use here.

## 2026-12-10 P00 preflight
- [routine] Docker commands run as bare single commands with absolute paths; compound commands are
  sandboxed and cannot reach the Docker socket. Added as a CLAUDE.md gotcha.
- [routine] Sandboxed Bash cannot reach host `localhost` (check 9 FAIL, as expected). Running services are
  reached from containers on the compose network instead.
- [routine] `.git/config` is write-protected by the sandbox, so branches have no upstream; push with
  `git push origin <branch>`.
- [routine] `uv python install` needs `--no-bin`; Playwright uses the Node image (`npx playwright`), since the
  Python image lacked the package.
- [routine] Results of checks 17-18 and the Result line are recorded on `dev` after the merge, since they
  can only be known after it.

## 2026-12-10 M00 foundation
- [routine] Backend Docker image has two targets: `runtime` (compose) and `dev` (adds lint/test tools,
  used by the `backend-test` compose service under the `test` profile). The venv lives in `/opt/venv` so a
  bind mount of `backend/` does not hide it.
- [routine] Tests use a real PostgreSQL database `<db>_test`, created by `tests/conftest.py`; no SQLite.
- [routine] Backend applies migrations on start (`alembic upgrade head` before uvicorn).
- [routine] Pre-commit uses only local `language: system` hooks that call the tools pinned in `uv.lock`
  and `package-lock.json`. Hooks are not installed into `.git/hooks`, because pre-commit's cache dir
  (`~/.cache/pre-commit`) is outside the sandbox; CI runs the same command.
- [routine] Frontend lint is ESLint (typescript-eslint strict + react-hooks). CLAUDE.md names no JS linter.
- [routine] nginx hides the backend's copies of the security headers it sets itself, to avoid duplicates.
- [would-have-asked] uvicorn runs with `--proxy-headers --forwarded-allow-ips='*'` so client IPs (needed
  for the sessions list, 2.2.4) come from nginx's `X-Forwarded-For`. Safe only because the backend port is
  not published and nginx overwrites the header with `$remote_addr` instead of appending (review of PR #2
  caught the append, which let clients spoof their IP). Options were a fixed nginx IP (not stable in
  compose) or no proxy headers (wrong IPs).
- [routine] Mailpit UI is published on 127.0.0.1 only, since it shows password-reset mail.
- [routine] Image pins: postgres:17-alpine, nginx:1.27-alpine, node:22-alpine, python:3.13-slim,
  axllent/mailpit:v1.27, uv 0.11.
- [routine] Review of PR #2: round 1 FIX (X-Forwarded-For spoofing), fixed; round 2 MERGE. Non-blocking
  findings are in `docs/followups.md`.
- [routine] Released v0.1.0: PR #3 dev -> main, tag on the merge commit 3ea3f6d.

## 2026-12-10 M01 accounts and sessions
- [would-have-asked] Session details (ADR 0002): 256-bit token, only its SHA-256 stored; lifetime 30 days
  after last use (`SESSION_TTL_DAYS`), sliding. Options: fixed expiry from sign-in (forces re-login of active
  users, against 3.5) or no expiry (stale sessions forever). Sliding 30 days matches "expire naturally".
- [would-have-asked] "Keep me signed in" (wireframe) defaults to checked. Checked: persistent cookie (2.1.3,
  3.5). Unchecked: browser-session cookie. The requirement says login persists; the checkbox is the wireframe's
  opt-out, so the default follows the requirement.
- [would-have-asked] CSRF: required custom header `X-CSRF-Protection: 1` on unsafe `/api` methods, plus
  `SameSite=Lax`. Options: synchronizer token (needs a token endpoint and state), double-submit cookie,
  Origin check (nginx passes `$host` without port, fragile). The header is OWASP-listed and stateless.
- [would-have-asked] Password reset signs out all sessions; password change keeps them. 2.2.4 says sessions
  stay valid until logged out or expired, but a reset is account recovery after a possible compromise.
- [would-have-asked] Usernames: 3-32 chars `A-Z a-z 0-9 _ . -`, unique case-insensitively, shown as typed.
  Emails lowercased. Passwords 8-128 chars, no other complexity rules. The requirements give no rules; these
  keep mentions and URLs simple and avoid look-alike names that differ only in case.
- [would-have-asked] Registration signs the user in immediately (no email verification, 2.1.2).
- [would-have-asked] `forgot` answers 202 the same for unknown emails (no account enumeration) and returns
  `dev_mailbox_url` (env `DEV_MAILBOX_URL`, empty in production) so the UI can point to Mailpit in dev.
- [would-have-asked] Rate limits in memory per client IP (login/register 10/min, forgot 5/15 min). Fine for one
  process (ADR 0004); a shared store is listed under scaling out.
- [would-have-asked] New runtime dependencies: `argon2-cffi` (backend, CLAUDE.md names argon2) and
  `react-router` 7 (frontend routing for 6+ screens; hand-rolled history routing would be our own bug farm).
- [routine] Browser label ("Chrome on Windows") is parsed from the User-Agent with a few regexes instead of a
  UA library; good enough for a sessions list.
- [routine] Test fixtures: a fresh app per test (fresh rate limiter and in-memory outbox) and all tables
  truncated before each test. `MAIL_BACKEND=memory` in tests.
- [routine] Alembic template now emits modern typing so migrations pass ruff unchanged.
- [routine] E2E scenario as a plain Node script with the `playwright` library (`frontend/e2e/`), run in the
  Playwright image on the compose network against real Mailpit. A full `@playwright/test` suite is M09 work.
- [routine] Review of PR #4: round 1 MERGE with 5 non-blocking findings. Fixed two at once because they touch
  requirements (remembered cookie now slides with use, 3.5; reset mail sent after the response, no timing
  leak); the rest are in `docs/followups.md`. Round 2 MERGE.
- [routine] Released v0.2.0: PR #5 dev -> main, tag on the merge commit b64491f.

## 2026-12-11 M02 realtime and presence
- [would-have-asked] WebSocket contract (docs/api.md M02): one socket per tab; client sends only
  `activity` and `ping`; server sends `ready` (snapshot), `presence` (changes), `pong`, `error`. Close codes
  4401 (not authenticated / session ended) and 4403 (origin). Accept-then-close so the browser can read the
  code; a rejected handshake would only show a generic failure.
- [would-have-asked] AFK is decided on the server from activity timestamps, not reported by the client
  ("I am idle"). Options: client-side idle detection (background tabs throttle timers, so AFK could be late
  or never sent; and it trusts the client) vs server timers. Cost: an `activity` frame at most every 5 s
  while the user interacts, so AFK can come up to 5 s early. Within the spirit of "more than 1 minute".
- [would-have-asked] Presence is visible to every signed-in user and every change is broadcast to all
  sockets. Options: per-user subscriptions (client lists ids it shows), or server-computed interest sets
  (contacts + room co-members; needs DB queries and updates on every membership change). Presence is shown in
  public room member lists anyway, and 300 users make a broadcast cheap. Revisit if privacy rules appear.
- [would-have-asked] Security: WebSocket Origin check (no Origin allowed for non-browser clients; else same
  host:port as `Host`, or the `PUBLIC_URL` origin). nginx now passes `Host` with the port on `/ws`.
- [would-have-asked] Ending a session closes its sockets with 4401, and the client then signs out locally
  (closes the M02 follow-up from PR #4). A password change closes nothing (sessions stay valid, as in M01).
- [would-have-asked] New dev dependency `httpx-ws` (tests only): async WebSocket client over ASGI in the same
  event loop as the async DB engine. Starlette's TestClient runs the app on another loop/thread, which breaks
  the shared asyncpg pool.
- [routine] Own presence shown as a small status pill in the app bar, so M02 has a visible result; room and
  contact lists (M03, M05) reuse `PresenceIndicator` and `usePresence(userId)`.
- [routine] Dots drawn with CSS (filled / half / hollow) plus a text label; glyphs rendered tiny in the
  Playwright fonts and were low-contrast on the app bar.
- [routine] Per-socket bounded outbox (512 frames) with a writer task; overflow closes the socket (1008).
  Frames over 64 KiB close it with 1009 (uvicorn `--ws-max-size 65536` plus an app check).
- [routine] Setting `PRESENCE_AFK_SECONDS` (default 60); tests shorten `app.state.realtime.afk_seconds`.
- [routine] `resolve_session` extracted from the `Auth` dependency, so HTTP and WebSocket share session rules.
- [routine] Review of PR #6: round 1 MERGE with 7 non-blocking findings. Fixed three at once (a sign-out
  racing the handshake could leave a socket of an ended session open, which M04 would send messages to;
  no reconnect after 4403; reader errors logged). Round 2 MERGE with one more finding (cleanup skipped if
  the re-check query fails), fixed too. The rest are in `docs/followups.md`.
- [routine] CI caught a flaky UI test (socket looked up before the effect opened it); tests now wait for it.
- [routine] Released v0.3.0: PR #7 dev -> main, tag on the merge commit ea073f3.

## 2026-12-11 M03 rooms
- [would-have-asked] Rooms contract (docs/api.md M03): roles `owner`/`admin`/`member`, the owner always has
  an admin membership row; errors as stable codes; catalog paged with `limit`/`offset` and `total`.
- [would-have-asked] Reading of 2.4.7 (ambiguous "owner may remove any admin"): admins may make admins,
  remove admin status from anyone but the owner (also their own), and remove/ban plain members; only the
  owner may remove or ban an admin. Options: admins ban admins too (then "owner may remove any admin" adds
  nothing) or only the owner manages admins (contradicts "admins may remove admin status"). An admin can
  still demote another admin and then ban them: two visible steps, logged in the ban list.
- [would-have-asked] "Remove member" and "Ban" both record a ban (2.4.8 says removal is a ban); "Ban" also
  works for non-members (for example a pending invitee) and deletes their invitation.
- [would-have-asked] Private rooms answer 404 to non-members on every route, also to an invitee before
  joining (the invitation shows name and description). Hides that a private room exists.
- [would-have-asked] Any member of a private room may invite (2.4.9 says "users"); invitations only for
  private rooms; a banned user cannot be invited. Accepting is `join`; declining deletes the invitation.
- [would-have-asked] Only the owner edits name, description and visibility (Settings tab); 2.4.7 does not
  give admins that power. Changing visibility keeps members.
- [would-have-asked] Room names: 3-64 characters, unique case-insensitively, no control or invisible format
  characters (look-alike names); description up to 500 characters. The requirements give no limits.
- [would-have-asked] Consistency (3.6): every membership/role/ban/invitation change locks the room row
  (`SELECT ... FOR UPDATE`) first. Options: unique constraints plus retries, or SERIALIZABLE transactions
  (retry handling everywhere). The lock is simple and per room.
- [would-have-asked] Realtime for rooms: refetch hints (`room_changed`, `room_removed`, `invitations_changed`)
  sent after commit to the affected users, with no room data. Options: full room payloads in frames (would
  need per-recipient authorization of the payload) or polling (slow, wasteful).
- [routine] Layout: page in the centre, a right column with the rooms accordion (collapsed inside a room) and
  the room's members below it (4.1.1). The full layout pass is M09. Inside a room, "Create room" is in the
  collapsed accordion; the home page shows it open.
- [routine] Member list presence is not an `aria-live` region (1000 members would make screen readers chatty);
  the user's own status in the header is.
- [routine] Review of PR #8: round 1 MERGE with 9 non-blocking findings; fixed 5 (lock on decline, invite
  username limit, invisible characters in names, two screen reader fixes). Round 2 MERGE. The rest are in
  `docs/followups.md`.
- [routine] Released v0.4.0: PR #9 dev -> main, tag on the merge commit 55f1cf9.

## 2026-12-11 M04 room messaging
- [would-have-asked] Messages contract (docs/api.md M04): `Message` with `author`, `reply_to` quote, `edited_at`;
  history keyset-paged by id (`before`, `limit`, `has_more`); errors `reply_not_found`, `message_not_found`,
  `not_author`.
- [would-have-asked] Reading and writing need membership, also in public rooms (a non-member sees the
  room's name, description and member count, and a Join button). Members see history from before they joined.
- [would-have-asked] 3 KB = 3072 bytes of UTF-8 after turning CRLF into LF. Blank text and control
  characters other than newline and tab are rejected; format characters (zero-width joiner in emoji) are allowed.
- [would-have-asked] Message frames carry the message itself (unlike the M03 hints), so they reach members
  within the 3 s budget without a refetch. Safe because recipients are read from the membership table after
  the commit. Option rejected: hints plus a refetch (one extra request per member per message).
- [would-have-asked] Data model: deleting a message is a hard delete (2.5.5 says recovery is not needed);
  replies keep existing and lose the quote (`ON DELETE SET NULL`). A deleted account's messages stay as
  "deleted user" (`author_id` set null), ready for 2.1.5 in M08. Room messages only for now; M05 adds dialogs
  to the same table.
- [would-have-asked] Consistency (3.6): message writes take `FOR SHARE` on the room row, so a send cannot
  commit after a ban of its author has committed; sends do not block each other. Options: no lock (a message
  could land just after the ban) or `FOR UPDATE` (serialises every message in a room).
- [routine] Admins delete any message, also the owner's (2.4.7 has no exception); every delete goes through
  a confirmation modal (4.5).
- [routine] Emoji: a small built-in picker (24 common emoji) instead of a new dependency; any emoji can be
  typed or pasted.
- [routine] Enter sends, Shift+Enter adds a line; Escape cancels a reply or an edit.
- [routine] Infinite scroll: loading starts within 120 px of the top, plus a "Load older messages" button for
  keyboard users and for short histories that do not scroll. "Jump to newest" shows when scrolled up.
- [routine] Screen readers: incoming messages from others are announced in a separate polite live region; the
  list itself is not live, so loading history does not read 50 messages aloud.
- [routine] Room access helpers in `rooms.py` became public (`load_room`, `require_role`, `member_ids`) for reuse.
- [routine] Review of PR #10: round 1 MERGE with 6 non-blocking findings; fixed 5 (gap when an older page
  raced a reconnect reload, edits of unloaded messages inserted out of place, repeated text not re-announced,
  `edited_at` from the app clock, stale traceability rows). Round 2 MERGE with one more race note. The rest
  are in `docs/followups.md`.
- [routine] Released v0.5.0: PR #11 dev -> main, tag on the merge commit aa3b7e6.

## 2026-12-11 M05 contacts and personal dialogs
- [would-have-asked] Contacts contract (docs/api.md M05): friend requests by username with optional text
  (500 characters), accept / decline / cancel, unfriend, one-directional user bans; errors `blocked`,
  `already_friends`, `request_not_found`, `friend_not_found`, `not_friends`. Requests "from the user list in a
  chat room" use the same endpoint (the member list knows usernames).
- [would-have-asked] Crossing requests (B already asked A, then A asks B) make them friends at once: both
  sides confirmed. Option rejected: a `409 request_exists` that sends the user to accept instead.
- [would-have-asked] Ban semantics (2.3.5): either side's ban blocks the pair (requests, new messages, edits
  and deletes in the dialog); the ban ends the friendship and deletes pending requests; unbanning does not
  restore the friendship. "Cannot contact in any way" also blocks room invitations from the banned user to the
  banner. The banned user sees the dialog as frozen (state `blocked`) but not who banned whom.
- [would-have-asked] Frozen history: both sides keep reading the whole dialog after a ban or unfriending.
  Writes (send, edit, delete) need friends and no ban; edits and deletes of old messages are writes too, so
  a frozen history stays exactly as it was.
- [would-have-asked] Data model: dialogs share the `messages` table (`room_id` or `dialog_id`, check
  constraint), so M06 attachments and M07 unread work for both. Dialog row made by the first message; pairs
  stored smaller id first. Options rejected: dialogs as hidden rooms (would leak into room rules: names,
  catalog, admins), or a separate dialog-messages table (duplicates every message feature).
- [would-have-asked] API addresses a dialog by the peer's user id (`/api/dialogs/{user_id}/...`), and dialog
  frames carry `peer_id` per recipient, so clients never need dialog ids. Message objects keep their M04
  shape (`room_id: null` for dialogs).
- [would-have-asked] Consistency (3.6): a PostgreSQL advisory transaction lock per pair, exclusive for
  relation changes and shared for dialog writes. Options rejected: locking both user rows (serializes all of a
  user's contacts and blocks unrelated foreign-key inserts), or SERIALIZABLE with retries everywhere.
- [would-have-asked] Account deletion (2.1.5) is M08: for now a deleted account's dialogs cascade away with it
  (both sides lose that history). M08 decides whether the other side keeps it.
- [routine] Room code renamed to chat code in the frontend (`ChatView`, `useChatMessages`) with a
  `ChatTarget` of room or dialog; the M04 follow-up race (older page vs reload) fixed there.
- [routine] Sidebar: friends with presence, then "Other dialogs" (former friends, blocked), and a request
  count linking to the Contacts page. Header gets a Contacts link.
- [routine] Review of PR #12: round 1 MERGE with 6 non-blocking findings; fixed 3 (dialog row read before
  insert, username trimmed, fewer dialog-list refetches). Round 2 MERGE with one staleness note. The rest are in
  `docs/followups.md`.
- [routine] Released v0.6.0: PR #13 dev -> main, tag on the merge commit 97e61f3.

## 2026-12-11 M06 attachments
- [would-have-asked] One attachment per message, sent together with the message in one multipart request
  (`POST .../attachments`). Options rejected: upload first and reference ids when sending (needs cleanup of
  never-sent uploads and ownership checks on ids), or several files per message (not asked for; the wireframe
  shows one file per message).
- [would-have-asked] "Image" is decided by content (PNG, JPEG, GIF, WebP signatures), not by name or declared
  type. An image over 3 MB is refused (`413 image_too_large`), not silently stored as a 20 MB file: 3.4 sets an
  image limit, so honouring it literally. Limits are MiB (20971520 / 3145728 bytes).
- [would-have-asked] Security of downloads: only images are served `inline`; everything else (SVG and HTML
  included) is `attachment` with `application/octet-stream`, and every download gets
  `Content-Security-Policy: default-src 'none'; sandbox` and `nosniff`. No access and unknown id both give
  `404 attachment_not_found`. `Cache-Control: private, no-cache`, so lost access applies to cached copies too.
- [would-have-asked] Message text may be empty when an attachment is present; the attachment's comment is a
  separate field (wireframe shows both). Editing changes only the text and cannot empty it.
- [would-have-asked] Deleting a message deletes its file (it can no longer be reached); deleting a room
  deletes all its files (2.4.6). Files are removed after the commit; a startup sweep removes files without a
  row (left by a crash). Account deletion (M08) must collect the files of owned rooms the same way.
- [would-have-asked] Upload order: access check without locks, store the file, then the usual checks under
  the room/pair lock and insert. Non-members cannot fill the disk, and the file copy does not hold a lock that
  bans wait for. A file stored for a request that then fails is removed at once.
- [would-have-asked] New runtime dependency `python-multipart` (FastAPI needs it to parse forms).
- [routine] Files stored flat under 32-hex random names in `UPLOAD_DIR` (named volume `uploads`); the
  directory is created in the image so a fresh volume belongs to the app user.
- [routine] `ReplyRef` gains `attachment_name`, so a quote of a file-only message shows the file name.
- [routine] Test-writer edited M04/M05 tests to the new `Message` shape; two of its M06 tests befriended a
  pair twice (409) and were fixed. A UI test that allocated 3 MB slowed the parallel Vitest run enough to make
  an unrelated `findBy` time out; it now fakes the size.
- [routine] Review of PR #14: round 1 MERGE with 7 non-blocking findings; fixed 2 (no cleanup after the
  commit, sweep only our own file names). Round 2 MERGE. The rest are in `docs/followups.md`.
- [routine] Released v0.7.0: PR #15 dev -> main, tag on the merge commit 9333495.

## 2026-12-11 M07 unread indicators
- [would-have-asked] Data model: read markers as columns (`room_members.last_read_id`, two marker columns on
  `dialogs`), not a separate `read_markers` table. A room marker then disappears with the membership for free,
  and a dialog row already exists per pair. Option rejected: one generic table keyed by user and chat (needs its
  own cleanup on leave/ban and a check constraint like `messages`).
- [would-have-asked] Reading of 2.7.1: "unread" = messages by others above the marker. Joining a room starts
  the marker at the newest message (old history is not "unread"); dialog markers start at 0, so everything the
  peer sent is unread until opened. Existing data at upgrade is treated as read (migration data step).
- [would-have-asked] "Cleared when the user opens the chat" = the chat view is on screen in a *visible* tab;
  a hidden tab counts like a closed one and marks read when shown. Option rejected: mark read on mount only
  (a background tab would silently swallow new messages).
- [would-have-asked] API: `GET /api/unread` (only nonzero chats), `POST .../read {message_id}` per room or
  dialog, and an `unread` WebSocket frame to all of the user's sockets. Counts capped at 100 ("99+" in the UI) so
  a never-opened 10,000-message room stays cheap. Option rejected: an `unread` field on `Room` and `Dialog`
  (changes shared objects; the catalog would need a second query shape).
- [routine] Clients count `message_created` frames locally and refetch only on `ready` and on deletes in a chat
  with a count; no extra server frame per message.
- [routine] M05 follow-up done: the sidebar dialog list updates `last_message_id` and its order from frames.
- [routine] Test-writer wrote 67 backend tests from the contract while the backend was built; all passed on the
  first run. Its notes on contract gaps (frame on every 200, user-wide frame, empty-chat clamp) went into
  `docs/api.md`.
- [routine] Review of PR #16: round 1 MERGE with 5 non-blocking findings; fixed 1 (an older mark-read answer
  no longer overwrites a newer one). The rest are in `docs/followups.md`.
- [routine] Released v0.8.0: PR #17 dev -> main, tag on the merge commit c5b835c.

## 2026-12-11 M08 account deletion and consistency
- [would-have-asked] Reading of 2.1.5 for personal dialogs: a deleted account's dialogs go with it (messages and
  files, for both sides). A dialog has exactly two participants (2.5.1) and is addressed by the peer's user id;
  with one account gone it has no address and nobody left who could manage the deleted user's files. Option
  rejected: keep the history for the survivor under a "deleted user" peer (needs nullable dialog members, a new
  way to address dialogs, and a frozen state for a missing peer). Room messages in other rooms do stay
  (`author: null`), as before.
- [would-have-asked] API: `POST /api/auth/account/delete {password}` rather than `DELETE /api/auth/me`; the
  password is required again (a stolen session alone cannot destroy an account), rate-limited like the other
  password checks. Answer `204` and the cookie is cleared; every socket closes with `4401`.
- [would-have-asked] Email and username become free again after deletion (the row is gone, so are the unique
  keys). Nothing that outlives the account refers to it by name: messages, bans and invitations point at the
  id and become `null`. Option rejected: tombstone rows that keep names reserved forever.
- [would-have-asked] Concurrency (3.6): requests that insert rows referring to another user hold that user's
  row `FOR KEY SHARE` (`hold_users`) after their room/pair lock, so a racing deletion either waits for them or
  makes them answer `404 user_not_found`; never a foreign-key 500. The deletion locks the user's rooms (id
  order), then the user row. Option rejected: catching `IntegrityError` at every insert and guessing the cause.
- [routine] `lock_pair` and `ordered` moved from `contacts.py` to `app/api/users.py`, so `rooms.py` can take
  the pair lock in `invite` (follow-up from PR #12: an invitation racing a user ban) without an import cycle.
- [routine] Message insert errors are mapped by constraint name (follow-up from PR #12), via asyncpg's
  `constraint_name` on the original exception.
- [routine] The sign-in page shows a notice carried in the auth state (`anonymous` with `notice`) after a
  deletion; the route guard does the redirect, so no navigation races the state change.
- [routine] The client refetches unread counts on `contacts_changed` when it has dialog counts, so a deleted
  peer's badge goes away.
- [routine] All five `[M08]` follow-ups are done and removed from `docs/followups.md`: join-vs-ban race test,
  invitation under the pair lock, constraint-name mapping, upload-vs-ban/deletion test, migration data step test.
- [routine] Test-writer wrote 42 acceptance tests from the contract while the backend was built; all passed on
  the first run. Its notes (no `message_deleted` frames for a deleted dialog, files gone before the `204`, an
  orphaned invitation stays usable) went into `docs/api.md`.
- [routine] Review of PR #18: round 1 MERGE with 6 non-blocking findings; fixed 2 (account deletions are
  serialized by one advisory lock, so two at once cannot deadlock; the modal cannot be closed mid-request). The
  dialog reading was flagged for the owner to confirm (see the first M08 entry). The rest are in
  `docs/followups.md`.
- [routine] Released v0.9.0: PR #19 dev -> main, tag on the merge commit 4f2f9c7.

## 2026-12-11 M09 UI and accessibility pass
- [would-have-asked] Top menu per Appendix A: page links, a "Profile ▾" menu (Profile, Delete account) and a
  separate Sign out. Under 900 px everything folds into one "Menu" button. Option rejected: keep the flat row
  of links (it overflowed on phones and had no "Profile ▼").
- [would-have-asked] Accessible names of a few buttons changed so they contain the visible text (axe
  `label-content-name-mismatch`, WCAG 2.5.3): "Make admin (bob)", "Remove from room (bob)", "Add friend
  (bob)". Earlier e2e scripts were updated. The names e2e tests rely on are now listed in
  `docs/ui-contract.md`.
- [would-have-asked] "Invite user" and "Manage room" stay in the room header instead of under the member list
  as drawn in the wireframe: on narrow screens the sidebar stacks below the chat, and the actions would be
  far down the page.
- [routine] The right sidebar can be hidden on wide screens (wireframe: "collapsable"); the choice is kept in
  localStorage. Sessions and Profile now use the same layout, so rooms, contacts and unread badges are
  visible on every signed-in page.
- [routine] Focus rings come from the theme: a white-and-dark-blue double ring that shows on the blue top bar
  and on white paper, with no transition. Text fields get a soft ring on top of MUI's thicker border.
- [routine] Every page has a skip link, a `document.title` and one `h1`. Forms that autofocus their first
  field (sign in, register, password reset) keep doing so; their focus already starts inside `main`.
- [routine] Pages are lazy-loaded and `mui` and `vendor` are separate chunks: the largest file is 357 kB
  (was 682 kB), and the first screen loads only the sign-in code.
- [routine] Follow-ups done: nginx headers in one include file, bundle split, stale "removed" notice, a message
  deleted during a reload reappearing, multi-file paste note, `room_changed` for rooms that banned or invited a
  deleted user, CSP note for downloads. Deferred to M10: keep older loaded pages after a reconnect (needs a
  "changes since" API; reading position is lost only on reconnect).
- [routine] E2E suite runner `frontend/e2e/run-all.sh`. Scenarios start 30 s apart because registration is
  limited to 10 per minute per IP and all scenarios register from one container. Option rejected: a setting
  that relaxes the rate limit for tests (a security control that is easy to leave switched off).
- [routine] Test-writer wrote `m09-ui.mjs` (205 checks, axe-core on 16 screens) from the requirements and the
  new UI contract, without reading `src/`. Its contract gaps went into `docs/ui-contract.md`. Two of its
  checks were adjusted: autofocus pages, and waiting for React before reading the unfocused style.
- [routine] Review of PR #20: round 1 MERGE with 6 non-blocking findings, all fixed (error boundary for lazy
  pages, no wide-layout flash on phones, username in the phone menu, oldest id from the unfiltered page, two
  missing tests). Round 2 MERGE; fixed its layout-remount finding (the boundary resets on navigation instead
  of being keyed by path). A one-off Vitest failure went to `docs/followups.md`.
- [routine] Released v0.10.0: PR #21 dev -> main, tag on the merge commit 2eba250.

## 2026-12-11 M10 Hardening and release
- [would-have-asked] Security review: an independent read of backend, nginx and compose found no high or medium
  issues. Fixed: reset tokens in the nginx access log (log format without query string and `Referer`); older
  reset tokens usable after a newer reset or a password change (now voided); no limits on creating content.
  Kept as decided in M01: a password change keeps other sessions (2.2.4 says they stay valid until signed out
  on the sessions screen or expired); the user can end them there.
- [would-have-asked] Per-user and per-account rate limits (`docs/api.md` M10): sign in 20 per 15 min per email
  on top of the per-IP limit; sends and uploads 120 per minute per user (rooms and dialogs together); room
  creation 10, friend requests 30, invitations 30 per minute per user. Accepted risk: anyone who knows an email
  can block sign-in for that account for up to 15 minutes. Option rejected: counting only failed sign-ins
  (the same lockout, plus a second code path).
- [would-have-asked] At most 50 WebSockets per user (4429 beyond that); every socket re-checks its session every
  5 minutes (first check at a random 50-100 % of that) and closes with 4401 when it expired or is gone. Expiry
  still counts only HTTP use and the handshake, as in M01; an open tab makes HTTP requests when it is used.
- [would-have-asked] `/api/docs` and `/api/openapi.json` are off unless `API_DOCS=true`; `docs/api.md` is the
  contract.
- [routine] Load check `backend/loadtest/load_check.py` seeds the database directly (registration is rate
  limited per IP) and measures through nginx: PASS with large margins (`docs/load-check.md`). Option rejected:
  a rate-limit bypass setting for load tests.
- [routine] Follow-ups done: `StaleDataError` on a session deleted mid-request, register conflicts by constraint
  name, indexes on `banned_by_id`/`invited_by_id`, CI actions pinned by SHA on Node 24 releases, README note on
  the absolute paths in CLAUDE.md. The rest are small race windows and tidy-ups, marked `[post-1.0]`.
- [routine] Traceability audit: added rows for 1, 3.1, 5 and 6; a script checked that every cited test file and
  test name exists.
- [routine] Test-writer wrote 35 acceptance tests from the contract; all passed. One older test (51 rooms by one
  user) and the m04 e2e seeding (130 messages by one user) were changed to spread the work over several users.
- [routine] Review of PR #22: round 1 FIX FIRST (login email unbounded, so a rate-limit key could be megabytes);
  fixed with a 320-character bound, plus per-key pruning windows and a random first re-check. Round 2 MERGE.
- [routine] Clean clone check: `git clone` of `dev` into a temp directory, `docker compose up` under a separate
  project name with no `.env`: healthy, sign-in page shown, e2e m01 passes. Project removed afterwards.
- [routine] CI `backend-test` failed twice after PR #22. Job logs are not reachable from the build sandbox, so CI
  now also reports failed tests as annotations (PR #23). They showed a real race from M03: `load_room` read
  the room and the membership in two statements, so without a lock a room deletion committing in between gave
  `403 not_a_member` instead of `404 room_not_found`. The unlocked path now reads both in one statement.


## 2026-12-11 S01 Jabber (XMPP), part a: servers, accounts, federation
- [would-have-asked] Approach (ADR 0006): Prosody 13 from Debian trixie in our own image, our Lua modules for
  sign-in with chat accounts (`mod_auth_chat`) and admin status (`mod_chat_admin`). Options rejected: an XMPP
  server written on slixmpp; ejabberd; the Docker Hub `prosody/prosody` image (still 0.11).
- [would-have-asked] The Jabber account is the chat account (one password, argon2 only, per-username limit of
  20 sign-in checks per 15 minutes). Jabber chats are not bridged into web dialogs, and web friendships and
  bans do not apply over XMPP. A bridge would be a separate stretch item.
- [would-have-asked] Site admins for the Jabber admin screens: `SITE_ADMINS` usernames, dev default `admin`.
  Accepted risk in dev: whoever registers `admin` first is the site admin; hosting must set it.
- [would-have-asked] Federation peer `xmpp-peer` (chat-b.test, own accounts, in-band registration) runs in the
  default `docker compose up`, with no published ports. Only A's client port 5222 is published on the host.
- [would-have-asked] Internal sign-in endpoint outside `/api` (nginx answers 405 itself, checked) plus a shared
  secret with a dev default in compose. New runtime dependency: httpx (was a dev dependency); dev: slixmpp.
- [routine] No lua-unbound in the image: its DNSSEC validation answered NXDOMAIN for Docker's aliases under
  `.test`, so s2s never connected. Prosody's built-in resolver works.
- [routine] Prosody config: settings are not readable back inside the config file, so the module list is
  built in a local first (registration on B silently stayed off before).
- [routine] Test-writer wrote 35 acceptance tests from the contract before running the implementation; all
  passed with the full suite (986 tests).
- [routine] Federation load check: 50+50 clients, 500 messages, p95 about 0.55 s, PASS. One warm-up message each
  way first: opening the s2s link takes about 2 s once, which would make the 3 s check flaky on slow CI. CI runs
  it with 10+10.
- [would-have-asked] Review of PR #25, round 1, FIX FIRST: (1) a deleted account's Jabber data would go to whoever
  registers the freed username next; (2) Jabber sign-in had no per-IP limit. Fixes: account deletion asks Prosody
  to close sessions and purge the data (best effort). As a backstop, `/internal/xmpp/auth` returns the
  account id, and Prosody wipes a name's data when that id changes. A password reset closes Jabber sessions.
  A per-IP limit counts *failed* Jabber sign-ins (20 per 5 min). Successes do not count, so 50 load-check
  users from one container still sign in. Non-blocking fixes: constant-time secret check in Lua, 403 from the
  backend logged as a config error, `user_exists` assumes true when it cannot ask (offline storage, not a
  bounce), port 5222 bound to 127.0.0.1 by default (`XMPP_BIND`), ADR wording on the separate counter.
  Kept as follow-ups: web bans over XMPP, an offline-delivery test.

## 2026-12-11 S01 Jabber (XMPP), part b: web UI
- [routine] PR #25 merged into `next` after round 2 (MERGE). Two non-blocking points done here: after a purge,
  Prosody marks the name as owned by no account (`user_id = false`), so stanzas flushed by the closing sessions are
  wiped at the next sign-in; and the background call to Prosody now logs every exception. The rest are in
  `docs/followups.md`.
- [would-have-asked] UI: a *Jabber* link in the top menu only for site admins (`GET /api/xmpp` `is_admin`); page
  `/admin/jabber` with tabs Connections and Federation, refreshed every 5 s (pause button), messages per second
  computed from two snapshots on the client. Profile shows the JID and server. A non-admin who opens the URL gets
  "Only site admins can see this page." The requirement's "admin" is read as a site admin, not a room admin.
- [routine] `xmpp_check --hold N` keeps the clients connected, so the dashboard has live rows (used by the e2e run).
- [routine] e2e `s01-jabber.mjs` is named outside the `m*` pattern, so `run-all.sh` without arguments still runs
  only the v1 scenarios. It signs in as `admin` (registers it on a fresh database).

## 2026-12-11 S02a Web user bans over Jabber
- [routine] S02 is open-ended ("improvements chosen by the builder"); split into sub-items listed in the plan before
  starting each. First pick: the S01 follow-up that a banned user could still message over Jabber, because it
  breaks requirement 2.3.5 ("cannot contact ... in any way").
- [would-have-asked] Bans apply over XMPP; friendship (2.3.6) does not. Jabber's own subscription approval plays
  the friendship role; requiring web friendship on top would be a second approval step Jabber clients cannot
  show. ADR 0006 amended.
- [would-have-asked] Pull per stanza (`POST /internal/xmpp/may-contact`, new internal endpoint) rather than a ban
  list pushed into Prosody or a short cache: always current, no resync logic. Fails closed when the backend
  cannot be asked within 5 s. Cost (one call per local-to-local stanza) is logged as a follow-up, unmeasured.
- [would-have-asked] Refused stanzas: `service-unavailable` for messages and iqs (does not say "banned", though
  the web UI shows the frozen dialog anyway), other presence dropped; ending presence passes as a bare copy
  without text, errors and iq results dropped (review round 1 found text leaking through those).
- [routine] A web ban also removes the pair from each other's Jabber roster (`POST :5280/chat_admin/ban`, best
  effort, fire and forget like `end_user`). `XmppAdmin.ban` lowercases names, as `end_user` does (test-writer
  question; one test rewritten as a unit test of the class).
- [routine] Prosody's `net.http` has no request timeout; both modules now race the request against a timer
  (5 s ban check, 10 s sign-in).
- [routine] Live check `loadtest/xmpp_ban_check.py` (3 Jabber clients, ban through the web API); CI runs it.
  Its clients must fetch their roster first, or Prosody sends them no roster pushes.
- [routine] PR #27: review round 1 FIX (one blocking leak), round 2 MERGE. Non-blocking points in `docs/followups.md`.

## 2026-12-11 S02b Jabber admin page follow-ups
- [routine] Second S02 pick: the PR #26 review follow-ups on the Jabber admin page, small and contained.
- [routine] Out-of-order answers: requests are numbered and an answer older than the last applied one is dropped
  (no `AbortController`: the API client has no signal parameter, and dropping is enough).
- [routine] On 401 the admin page stops polling and disables the pause button; the socket's 4401 close signs the
  tab out as before.
- [routine] Pause button keeps its changing label ("Pause/Resume auto-refresh") and loses `aria-pressed`: a
  label that names the action is clearer than a toggle whose name stays the same.
- [routine] `/api/xmpp` info moved from a per-component hook into `XmppInfoProvider` (`src/xmpp/XmppInfoContext.tsx`),
  so header and profile share one request per signed-in user.
- [routine] The flaky `unread.test.tsx` case was a real (millisecond) app race: overlapping `/api/unread` loads
  applied in answer order. Same numbering fix in `UnreadProvider`; a deterministic test holds the older answer.
- [routine] e2e `s01-jabber.mjs` waited only for "username taken" when `admin` already exists; the email is checked
  first, so a rerun on a used database timed out. It now accepts either message.
- [routine] PR #28: review round 1 MERGE; one non-blocking point fixed (a successful refresh after a 401 resumes
  polling), the rest in `docs/followups.md`.

## 2026-12-11 S02c Reconnect keeps loaded history
- [routine] Third S02 pick: the PR #10 follow-up that a reconnect dropped older loaded pages, because it breaks the
  spirit of 4.2 (no forced jump while reading old history) and is a contained frontend change.
- [routine] Reload every loaded page again rather than keep old pages, since edits and deletions made while the
  socket was down were missed. Cap 20 pages (1000 messages); beyond that the older part is dropped, as before.
  No new API (the history endpoint has no "after" parameter; adding one was not worth a contract change).
- [routine] Pages are applied together and only by the latest reload (a sequence number); a failed page leaves
  the list as it was. Reloaded messages older than the reader's previous oldest are dropped (review round 1:
  messages added while offline shift page boundaries and pushed the view down).
- [routine] Two test-writer expectations assumed fixed page boundaries; corrected, noted in the test.
- [routine] Real-browser reconnect e2e with Playwright `page.routeWebSocket` (drop the socket, refuse
  reconnects while the history changes). Runs only when named, like `s01-jabber`.
- [routine] PR #29: review round 1 FIX (one blocking), round 2 MERGE. Non-blocking points in `docs/followups.md`.

## 2026-12-11 S02d Edits survive stale history pages
- [routine] Fourth S02 pick: the PR #29 follow-up that a page fetched before an edit put the old text back
  (2.5.4). User-visible, contained in one hook, no contract change.
- [routine] Newer copy chosen by the existing `edited_at` field rather than a new version counter: no API or data
  model change. Ties go to the page copy (the same edit).
- [routine] Remembered edits are cleared when a reload starts (review round 1: they could be older than edits
  whose frames were lost offline). Quotes on fetched pages are refreshed from the same pages or remembered edits.
- [routine] Backend `edited_at` ordering under concurrent edits left as a follow-up (rare; backend change).
- [routine] PR #30: review round 1 FIX (one blocking), round 2 MERGE. Non-blocking points in `docs/followups.md`.

## 2026-12-11 S02e Edit time taken after the row lock
- [routine] Fifth S02 pick: the PR #30 follow-up that concurrent edits could carry `edited_at` in the opposite
  order to their commits, so the S02d "newer copy" rule could show overwritten text (2.5.4). One-line backend fix.
- [routine] `clock_timestamp()` read after `get_message` locks the row, rather than a version counter: no schema
  or API change, and the lock already serializes edits of one message.
- [routine] Deterministic test: a session fixes its transaction start, a second edit commits through the API,
  then the first locks and commits. Written directly (an internal ordering test, not an acceptance test, so no
  test-writer).
- [routine] PR #31: review round 1 MERGE; the comment wording point fixed before merge, the rest in followups.

## 2026-12-11 S02f Reader's place kept while scrolled up
- [routine] Sixth S02 pick: the PR #29 follow-up that edits and deletions above the visible area moved the view of
  a reader scrolled up (4.2). Contained in `ChatView`, no contract change.
- [routine] Own anchoring (offsets of the first five visible messages, restored after every list change and on
  list resize) rather than browser `overflow-anchor`: the component already sets `scrollTop` itself, Safari's
  support is uneven, and one rule now also covers older pages being prepended (the old special case is gone).
  Five, not one, so a deleted anchor falls back to the next visible message.
- [routine] Binary search for the first visible message: about 15 layout reads per scroll with 1000 messages.
- [routine] e2e `s02f-anchor.mjs` by the test-writer (real layout is needed; jsdom has none), runs only when named;
  plus one unit test with a faked 100 px layout.
- [routine] PR #32: review round 1 MERGE; one comment added, the rest in `docs/followups.md`.

## 2026-12-11 S02g Offline delivery across federation checked
- [routine] Seventh S02 pick: the PR #25 follow-up "no test of offline delivery between A and B" (requirement 6
  with 2.5.6). Test only, no runtime change; the other open follow-ups were millisecond races or tidy-ups.
- [routine] A separate script `loadtest.xmpp_offline_check` reusing the federation and ban check helpers, not a
  new phase of `xmpp_check` (that one measures load; this needs sign-outs and sign-ins of one pair). Written
  directly, without the test-writer: the script is itself the acceptance check and reads no implementation.
- [routine] Offline storage is proven by the XEP-0203 delay stamp on the delivered copy, and the bounce must be
  `service-unavailable` (review suggestions, applied before merge).
- [routine] PR #33: review round 1 MERGE; two points fixed before merge, two in `docs/followups.md`.

## 2026-12-11 S02h Account deletion racing the same user's other tab
- [routine] Eighth S02 pick: the PR #18 follow-up (2.1.5, 3.6): a join or room creation committed between the
  deletion's room-list read and its locks was missed (no `room_changed`, a new room's files left), and one that
  lost the race answered a foreign-key 500. The M07 sidebar follow-up turned out to be done already (marked).
  The M04 `FOR NO KEY UPDATE` follow-up was dropped: message sends already take `FOR SHARE` on the room, which
  conflicts with both lock modes, so the change would not unblock anything.
- [routine] Reread the room list after the user-row lock and start over if it grew, rather than locking the new
  rooms in place: that would take room locks after a user lock (against the documented order) and could
  deadlock with a join holding its room. No retry cap; each retry needs another commit in a short window.
- [would-have-asked] Join and room creation that lose the race answer `401 not_authenticated` (the account is
  gone, like a message send in the same race), not `404`. Small API-visible change on error paths only.
- [routine] Internal interleaving tests written directly (wrapping the deletion's room-list read), not by the
  test-writer, as in S02e: the races are too narrow to reach through the API.
- [routine] PR #34: review round 1 MERGE; three small points applied before merge, the sign-in race in followups.

