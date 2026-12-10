# Architecture

Status: M04 (room messaging). Sections marked *planned* describe what later milestones add.

## Overview

```text
browser ── http://localhost:3080 ──> web (nginx)
                                      ├─ /        static SPA (React build)
                                      ├─ /api/*   ──> backend:8000 (FastAPI, uvicorn, one process)
                                      └─ /ws      ──> backend:8000 (WebSocket upgrade)
backend ──> db:5432 (PostgreSQL, not published to the host)
backend ──> mailpit:1025 (SMTP, dev only; UI on 127.0.0.1:8025)
backend ──> /data/uploads (named volume, planned in M06)
```

One origin for UI, API and WebSocket (ADR 0003), so cookies are first-party and there is no CORS.

## Services (compose.yaml)

| Service | Image | Published | Notes |
|---|---|---|---|
| web | built from `frontend/` (node build, nginx serve) | 3080 | Security headers, proxy, SPA fallback |
| backend | built from `backend/` (target `runtime`) | no | Runs `alembic upgrade head`, then uvicorn |
| db | postgres:17-alpine | no | Named volume `db-data` |
| mailpit | axllent/mailpit | 127.0.0.1:8025 (UI) | Catches all mail in dev |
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
- `app/ratelimit.py` in-memory per-IP rate limits for auth endpoints; `app/mail.py` SMTP / in-memory mailer.
- `app/realtime.py` the realtime hub: open sockets and presence (`app.state.realtime`).
- `app/api/rooms.py` rooms, membership, moderation and invitations; authorization next to each route.
- `app/api/messages.py` room messages: history, send, reply, edit, delete; reuses the room access checks.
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

- `messages`: `room_id` (cascade with the room), `author_id` (set null when the account goes, 2.1.5), `text`
  (3 KB UTF-8 limit checked by the API), `reply_to_id` (self reference, set null when the original is
  deleted), `created_at`, `edited_at`. Index `(room_id, id)` serves keyset paging; id order is
  chronological order.

*Planned* (M05 onwards): friendships, user bans, dialogs, attachments, read markers.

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
places messages by id, and reloads the newest page after every reconnect (frames sent while the socket was
down are lost). Offline users read what they missed from history when they next open the room (2.5.6).

## Authentication (ADR 0002)

- Cookie `chat_session`: 256-bit random token, `HttpOnly`, `SameSite=Lax`, `Secure` when `COOKIE_SECURE`.
  "Keep me signed in" sets `Max-Age` (30 days), re-sent whenever `last_seen_at` is refreshed so active users
  stay signed in; unchecked gives a browser-session cookie. The server-side lifetime is the same either way.
- Reset mail is sent as a background task after the response, so response time does not reveal accounts.
- Sign out deletes only the current session row. The sessions screen deletes any one of the user's rows.
- Password reset: a single-use token mailed as `PUBLIC_URL/reset-password?token=...`; using it signs out all
  sessions. `forgot` answers the same for known and unknown emails.
- CSRF: unsafe methods under `/api` require `X-CSRF-Protection: 1` (custom-header defence; no CORS is ever
  granted, so other sites cannot send it). The frontend's `apiRequest` adds it.
- Rate limits: per client IP, fixed window, in memory (see `docs/api.md`). Like presence, they would need a
  shared store with more than one process.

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
  and the client then treats itself as signed out.
- Dead connections: uvicorn pings every 20 s and drops a socket after 20 s without a pong. nginx keeps idle
  WebSockets for 1 h (`proxy_read_timeout`), well above the ping interval. Frames over 64 KiB close the
  socket (1009; uvicorn `--ws-max-size` and an app check).

### Scaling out
More than one backend process would need: shared rate-limit counters, a shared pub/sub for fan-out (Redis or
PostgreSQL LISTEN/NOTIFY), and a shared presence store (per-tab last-activity keys with TTLs, and one
process, or a keyspace-expiry listener, that publishes AFK and offline transitions). Ending a session would
publish a "close session N" event that every process applies to its own sockets. Sticky routing is not
required once these exist. Not needed for 300 users.

## Security

- Auth: server-side sessions, opaque token in an HttpOnly cookie (ADR 0002); see Authentication above.
- Headers: nosniff, frame denial, same-origin referrer on every response; CSP from nginx.
- The database is reachable only on the compose network.
- uvicorn trusts `X-Forwarded-For` from any peer because only nginx can reach it on the compose network,
  and nginx overwrites that header with the real client address (never appends).
  If the backend is ever exposed directly, restrict `--forwarded-allow-ips`. If another proxy is put in front
  of nginx, use nginx `real_ip_header`/`set_real_ip_from`; do not go back to appending.
