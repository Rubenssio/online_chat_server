# Architecture

Status: M07 (unread indicators). Sections marked *planned* describe what later milestones add.

## Overview

```text
browser ── http://localhost:3080 ──> web (nginx)
                                      ├─ /        static SPA (React build)
                                      ├─ /api/*   ──> backend:8000 (FastAPI, uvicorn, one process)
                                      └─ /ws      ──> backend:8000 (WebSocket upgrade)
backend ──> db:5432 (PostgreSQL, not published to the host)
backend ──> mailpit:1025 (SMTP, dev only; UI on 127.0.0.1:8025)
backend ──> /data/uploads (named volume `uploads`, attachments)
Jabber client ── localhost:5222 ──> xmpp (Prosody, chat-a.test) ──> backend:8000/internal/xmpp (sign-in, ban check)
xmpp <── s2s 5269, compose network ──> xmpp-peer (Prosody, chat-b.test, own accounts)
backend ──> xmpp:5280/chat_admin/* (admin screens; end sessions; drop contacts after a ban)
```

One origin for UI, API and WebSocket (ADR 0003), so cookies are first-party and there is no CORS.

## Services (compose.yaml)

| Service | Image | Published | Notes |
|---|---|---|---|
| web | built from `frontend/` (node build, nginx serve) | 3080 | Security headers, proxy, SPA fallback |
| backend | built from `backend/` (target `runtime`) | no | Runs `alembic upgrade head`, then uvicorn |
| db | postgres:17-alpine | no | Named volume `db-data` |
| mailpit | axllent/mailpit | 127.0.0.1:8025 (UI) | Catches all mail in dev |
| xmpp | built from `xmpp/` (Prosody 13 + our modules) | 5222 (clients) | Jabber server A, chat accounts (ADR 0006) |
| xmpp-peer | same image | no | Jabber server B, own accounts; federation peer |
| backend-test | `backend/` target `dev`, profile `test` | no | pytest against `<db>_test` |

Start order is enforced with health checks: db, then backend (`/api/health`), then web.

## Backend layout

- `app/main.py` creates the FastAPI app; every HTTP route is under `/api`.
- `app/config.py` settings from env vars with dev defaults (pydantic-settings).
- `app/db.py` async engine, session factory, declarative `Base`.
- `app/models/` ORM models (imported by Alembic's `env.py`).
- `app/api/` routers, one module per area.
- `app/security.py` security headers and the CSRF header check (one middleware).
- `app/auth.py` password hashing, session tokens, the `Auth` dependency (current user + session).
- `app/ratelimit.py` in-memory rate limits: per IP for auth endpoints, per account for sign-in, per user for
  sending and creating things; `app/mail.py` SMTP / in-memory mailer.
- `app/realtime.py` the realtime hub: open sockets and presence (`app.state.realtime`).
- `app/api/rooms.py` rooms, membership, moderation and invitations; authorization next to each route.
- `app/api/messages.py` room messages: history, send, reply, edit, delete; reuses the room access checks.
  Its chat-independent helpers (paging, reply check, lookup, edit) also serve dialogs.
- `app/api/contacts.py` friends, friend requests, user bans.
- `app/api/users.py` the per-pair lock and `hold_users` (user rows held against a concurrent account deletion).
- `app/api/account.py` account deletion (2.1.5).
- `app/api/dialogs.py` personal dialogs on the same message model.
- `app/api/attachments.py` upload form fields and the authorized download; `app/files.py` the file store.
- `app/api/unread.py` read markers and unread counts (the dialog read route lives in `dialogs.py`).
- `app/api/ws.py` the `/ws` endpoint: Origin and cookie check, then one reader and one writer task per socket.
- HTTP contract: `docs/api.md`.
- `alembic/` migrations.

## Data model

- `users`: email (stored lowercased, unique), username (stored as typed, unique on `lower(username)`,
  never updated), argon2 `password_hash`.
- `user_sessions`: one row per signed-in browser: SHA-256 of the cookie token, user agent, client IP,
  `created_at`, `last_seen_at` (written at most once a minute). Expires `SESSION_TTL_DAYS` after last use.
- `password_reset_tokens`: SHA-256 of the mailed token, `expires_at` (1 hour), `used_at` (single use).

- `rooms`: name (unique on `lower(name)`), description, `is_public`, `owner_id` (cascade: deleting the owner's
  account deletes the room, 2.1.5).
- `room_members` (room, user) with `is_admin`. The owner always has a row with `is_admin = true`; "owner" is
  derived from `rooms.owner_id`, never stored twice.
- `room_bans` (room, user) with `banned_by_id` (set null if that account goes) and `created_at`.
- `room_invitations` (room, user) with `invited_by_id`; used up by joining, deleted by a ban.
- Everything hanging off a room cascades on delete in the database (`ON DELETE CASCADE`), so deleting a room
  is one statement.

- `messages`: `room_id` (cascade with the room) or `dialog_id` (cascade with the dialog), exactly one of the
  two (check constraint `ck_messages_one_chat`); `author_id` (set null when the account goes, 2.1.5), `text`
  (3 KB UTF-8 limit checked by the API), `reply_to_id` (self reference, set null when the original is
  deleted), `created_at`, `edited_at`. Indexes `(room_id, id)` and `(dialog_id, id)` serve keyset paging; id
  order is chronological order.

- `friend_requests` (from, to) with optional `text`; at most one pending per pair (a mutual request becomes a
  friendship at once).
- `friendships` and `dialogs`: one row per pair, smaller user id first (`user_a_id < user_b_id`, check
  constraint), so a pair has exactly one row whichever side asks. A dialog row is created by the first message.
- `user_bans` (banner, banned): one-directional; the pair is blocked if either row exists.
- Rows of a user cascade when the account goes, dialogs included (with their messages and files; M08).

- `attachments`: one per message (`message_id` unique, cascade with the message, and so with its room or
  dialog), random `storage_key` (the file name on disk), original `filename`, `content_type`, `size`,
  `is_image`, `comment`.

- Read markers: `room_members.last_read_id` (set to the room's newest message on join) and
  `dialogs.user_a_last_read_id` / `user_b_last_read_id`; 0 means nothing read.

## Rooms (M03)

Contract: `docs/api.md`, section M03. Private rooms answer 404 to non-members, so their existence does not
leak. Every request that changes membership, roles, bans or invitations first takes `SELECT ... FOR UPDATE`
on the room row: changes to one room are serialized, so a join cannot slip in between a ban's checks and
its write (3.6). After the commit the server sends refetch hints over the WebSocket (`room_changed` to
members, `room_removed` to whoever lost access, `invitations_changed` to invitees). Hints carry no room
data, so nothing leaks to a user who just lost access; clients refetch through the authorized HTTP API.
The frontend keeps the user's rooms and invitations in `RoomsProvider` and refetches after every
(re)connect, since hints sent while a socket was down are lost.

## Messages (M04)

Contract: `docs/api.md`, section M04. History is keyset-paged by message id (`id < before`, newest first,
`limit + 1` rows to know `has_more`), so a page deep in a 10,000-message room costs the same as the newest.
Sends, edits and deletes take `FOR SHARE` on the room row: they run in parallel with each other, but a ban
or removal (`FOR UPDATE`) waits for them and they wait for it, so nobody posts after their ban committed.
After the commit the server pushes the message (`message_created`, `message_updated`, `message_deleted`)
to the sockets of the room's members as of that moment. Unlike room hints these frames carry data, which
is safe because the recipient list is computed after the commit from the membership table. The frontend
places messages by id, and after every reconnect reloads every page the reader had loaded, newest first, up to
20 pages, and drops reloaded messages older than the reader had loaded (frames sent while the socket was down
are lost; S02c keeps a reader scrolled far up in place). After a backend restart every client reloads at once;
most have one or two pages loaded, so this is a short burst of keyset queries. Offline users read what they missed from history when they next open the room (2.5.6).

## Contacts and dialogs (M05)

Contract: `docs/api.md`, section M05. A dialog is the same chat as a room with two fixed participants
(2.5.1): same `messages` table, same validation, paging, replies and edits; only access differs. Reading needs
only to be one of the two; writing needs the pair to be friends and not blocked (2.3.5, 2.3.6), so a
frozen history stays readable.

Consistency (3.6) uses a PostgreSQL transaction-level advisory lock per pair (key: a hash of
`pair:<low>:<high>`). Requests, accept, decline, unfriend, ban and unban take it exclusively; dialog writes
take it shared and check friendship and bans only after getting it. So writes run in parallel, but once a
ban has committed no message between the two can commit. A hash collision only serializes more. Room-style
row locks were not an option: a pair has no row until it becomes friends or talks.

Realtime: `contacts_changed` is a refetch hint to both users (no data). Dialog message frames reuse the M04
frames, sent to both participants with `peer_id` set per recipient, so a client routes them without knowing
dialog ids.

## Attachments (M06)

Contract: `docs/api.md`, section M06. A message carries at most one file, uploaded with the message in one
multipart request, so there are no unattached uploads. Bytes live in `UPLOAD_DIR` (a named volume) under a
random 32-hex key; the original name is only in the database, so no user input ever reaches a path.

Upload: the chat access is checked without locks first (non-members cannot fill the disk), the file is copied
from the request's spool file in a worker thread while counting bytes (20 MiB, or 3 MiB once the first bytes
say it is an image), then the access checks run again under the usual room/pair lock and message plus
attachment are inserted in one transaction. A failure after the copy removes the file.

Download: `GET /api/attachments/{id}` checks that the caller can read the chat *now* (room member, or one of
the dialog's two users), else the same 404 as a missing id. Images are served inline, everything else as a
download; every response gets a sandboxing CSP and `nosniff`, so an uploaded HTML or SVG file cannot run
script on our origin. `Cache-Control: private, no-cache` makes the browser ask again, so lost access applies.

Deletion: rows cascade in the database; the files are removed after the commit (message delete, room delete).
A crash in between leaves orphans, which a sweep at startup removes (it compares the directory with the
table; safe because no upload is in flight before the server accepts requests). nginx allows request bodies
up to 25 MB.

## Unread indicators (M07)

Contract: `docs/api.md`, section M07. A read marker per user and chat stores the newest message id read; the
unread count is the number of messages above it written by others, counted in SQL (capped at 100 through a
`LIMIT` subquery on the `(chat, id)` index, so a never-opened 10,000-message room stays cheap). Because counts
come from the database, messages sent while a user was offline appear on the next load (2.5.6). The marker
lives on the membership row, so leaving or a ban drops it, and joining starts it at the newest message.

Marking read is one `UPDATE ... SET marker = greatest(marker, least(:id, newest of this chat))`: forward
only, never past the chat's own newest message (ids are one sequence for all chats), and no lock needed.
The answer and an `unread` frame to all of the user's sockets carry the new count, so other tabs clear too.

Frontend: `UnreadProvider` loads counts after every `ready`, adds one per `message_created` from others for
chats not on screen, replaces a count on `unread`, and refetches after a delete in a chat with unread
messages (only the server knows whether it was unread). `ChatView` marks its chat read up to the newest
loaded message whenever that changes, but only while the tab is visible; a hidden tab counts like a closed one
and marks read when it becomes visible again.

## Account deletion and consistency (M08)

Contract: `docs/api.md`, section M08. The database does the deleting: one `DELETE FROM users` cascades to
sessions, memberships, owned rooms (and their messages and attachments), contacts and dialogs, and sets
`author_id`, `banned_by_id` and `invited_by_id` to null where rows outlive the account (messages in other
rooms, bans and invitations the user made). `app/api/account.py` adds what the database cannot: it locks the
user's rooms (`FOR UPDATE`, id order) and then the user row, collects the stored files and the people to
notify, commits, and only then deletes the files, closes the user's sockets (`4401`) and sends the usual hints
(`room_removed`, `room_changed`, `invitations_changed`, `contacts_changed`).

Races with a deletion (3.6): every request that inserts a row pointing at *another* user first takes that
user's row `FOR KEY SHARE` (`hold_users`, after the room or pair lock). A deletion that came first makes it
wait and then answer `404 user_not_found`; one that comes later waits for it and cascades its row away. So no
request fails on a foreign key. Lock order everywhere is room rows, then pair locks, then user rows.
Message inserts map foreign-key errors by constraint name (`messages_reply_to_id_fkey` means the reply target
went; `messages_author_id_fkey` means the author's own account went in another tab).

## Frontend shell and accessibility (M09)

`App` renders the top menu, a skip link and one `main`; pages are lazy-loaded inside a `Suspense` and a
`PageErrorBoundary` (a page file missing after a release offers a reload). Signed-in pages use `ChatLayout`:
page in the centre, rooms/contacts/members on the right (collapsible on wide screens, stacked below on narrow
ones, breakpoint 900 px). Each page sets `document.title` (`usePageTitle`) and has one `h1`. Focus rings come
from the MUI theme in `main.tsx`. The accessible names that tests rely on are listed in `docs/ui-contract.md`;
`frontend/e2e/m09-ui.mjs` checks them and runs axe-core on every screen.

## Authentication (ADR 0002)

- Cookie `chat_session`: 256-bit random token, `HttpOnly`, `SameSite=Lax`, `Secure` when `COOKIE_SECURE`.
  "Keep me signed in" sets `Max-Age` (30 days), re-sent whenever `last_seen_at` is refreshed so active users
  stay signed in; unchecked gives a browser-session cookie. The server-side lifetime is the same either way.
- Reset mail is sent as a background task after the response, so response time does not reveal accounts.
- Sign out deletes only the current session row. The sessions screen deletes any one of the user's rows.
- Password reset: a single-use token mailed as `PUBLIC_URL/reset-password?token=...`; using it signs out all
  sessions. `forgot` answers the same for known and unknown emails. A reset or a password change voids every
  other unused token of the user. nginx logs requests without the query string or `Referer`, so the token
  never reaches the access log.
- CSRF: unsafe methods under `/api` require `X-CSRF-Protection: 1` (custom-header defence; no CORS is ever
  granted, so other sites cannot send it). The frontend's `apiRequest` adds it.
- Rate limits: fixed window, in memory (see `docs/api.md`): per client IP on auth endpoints, per email on sign
  in (slows guessing spread over many IPs), per user on sending messages and files, creating rooms, friend
  requests and invitations (M10). They are checked inside the endpoint after auth and validation, so a refused
  or malformed request does not use up the budget. Like presence, they would need a shared store with more
  than one process.

## Realtime and presence (ADR 0004)

Contract: `docs/api.md`, section M02. One backend process keeps the WebSocket registry and per-tab
activity in memory (`app/realtime.py`).

- One socket per browser tab at `/ws`. The handshake checks `Origin` (cross-site WebSocket hijacking; nginx
  passes `Host` with the port for this) and then the session cookie with the same rules as HTTP
  (`resolve_session`). It uses a short-lived DB session; an open socket holds no DB connection.
- Each socket has a bounded outbox drained by its own writer task. Senders never `await` a client, so a
  slow client cannot delay others; one whose outbox overflows is closed (1008).
- Presence is computed on the server from activity, not reported by clients: a tab is active if it opened
  or sent `activity` within `PRESENCE_AFK_SECONDS` (60). The client sends `activity` on pointer, key, wheel,
  touch and focus events, at most every 5 s. A user is online with any active tab, AFK when all are idle,
  offline with none. One `loop.call_later` timer per online user fires when they would turn AFK, so there is
  no polling loop. All state changes and the frames they cause run without an `await` in between, so every
  socket sees changes in the same order.
- Changes are broadcast to every open socket (presence is public to signed-in users; at 300 users a change
  costs 300 queue puts). New sockets get a `ready` snapshot instead.
- Ending a session (sign out, revoke, password reset) closes its sockets with 4401 before the HTTP response,
  and the client then treats itself as signed out. Each socket also re-checks its session every 5 minutes and
  closes with 4401 once it has expired or is gone (M10).
- At most 50 sockets per user (M10); more are closed with 4429 at the handshake.
- Dead connections: uvicorn pings every 20 s and drops a socket after 20 s without a pong. nginx keeps idle
  WebSockets for 1 h (`proxy_read_timeout`), well above the ping interval. Frames over 64 KiB close the
  socket (1009; uvicorn `--ws-max-size` and an app check).

### Scaling out
More than one backend process would need: shared rate-limit counters, a shared pub/sub for fan-out (Redis or
PostgreSQL LISTEN/NOTIFY), and a shared presence store (per-tab last-activity keys with TTLs, and one
process, or a keyspace-expiry listener, that publishes AFK and offline transitions). Ending a session would
publish a "close session N" event that every process applies to its own sockets. Sticky routing is not
required once these exist. Not needed for 300 users: the load check (`docs/load-check.md`) measured 300
sockets on one process with every message delivered in under 0.1 s.

## Security

- Auth: server-side sessions, opaque token in an HttpOnly cookie (ADR 0002); see Authentication above.
- Headers: nosniff, frame denial, same-origin referrer on every response; CSP from nginx. Over TLS, add HSTS
  in `frontend/security-headers.conf` and set `COOKIE_SECURE=true`.
- `/api/docs` and `/api/openapi.json` are off unless `API_DOCS=true`.
- Release security review (M10): see `docs/decisions-log.md` (M10) for what was checked and what changed.
- The database is reachable only on the compose network.
- uvicorn trusts `X-Forwarded-For` from any peer because only nginx can reach it on the compose network,
  and nginx overwrites that header with the real client address (never appends).
  If the backend is ever exposed directly, restrict `--forwarded-allow-ips`. If another proxy is put in front
  of nginx, use nginx `real_ip_header`/`set_real_ip_from`; do not go back to appending.

## Jabber / XMPP (S01, branch `next`)

ADR 0006 and `docs/xmpp.md`. Prosody does the protocol; we add three Lua modules in `xmpp/modules/`:
- `mod_auth_chat`: Prosody's auth provider. SASL PLAIN (over required TLS), password checked by
  `POST /internal/xmpp/auth` on the backend (`app/api/xmpp.py`, router `internal`, outside `/api`, shared
  secret). It waits for the answer with `util.async`, so it only works inside Prosody's session threads,
  which is where Prosody asks.
- `mod_chat_admin`: `GET :5280/chat_admin/status`. It lists client sessions (`prosody.full_sessions`) and
  s2s sessions, and counts stanzas, messages and bytes per peer domain with session filters added when
  an s2s connection is established.
  It also serves `POST /chat_admin/end-user` and, since S02a, `POST /chat_admin/ban`: after a web user ban
  it removes the two users from each other's Jabber contacts.
- `mod_chat_policy` (S02a, server A only): a `pre-stanza` hook. Before a stanza from a local client reaches
  another local user, it asks `POST /internal/xmpp/may-contact` (5 s timeout), and refuses it (error
  `service-unavailable`, presence dropped) when either user has banned the other, or when the backend
  cannot be asked (fail closed). Ending presence (unavailable, unsubscribe, unsubscribed) is then sent as a
  bare copy without text; errors and iq results are dropped. Cost: one backend call per local-to-local
  stanza, including each presence broadcast to and probe of a local contact (sequential per session);
  stanzas to and from other servers are not checked. PEP notifications bypass `pre-stanza`.
The backend's `app/xmpp.py` fetches that status for `GET /api/admin/xmpp/status` (site admins only).
