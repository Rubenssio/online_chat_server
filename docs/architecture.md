# Architecture

Status: M01 (accounts and sessions). Sections marked *planned* describe what later milestones add.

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
- HTTP contract: `docs/api.md`.
- `alembic/` migrations.

## Data model

- `users`: email (stored lowercased, unique), username (stored as typed, unique on `lower(username)`,
  never updated), argon2 `password_hash`.
- `user_sessions`: one row per signed-in browser: SHA-256 of the cookie token, user agent, client IP,
  `created_at`, `last_seen_at` (written at most once a minute). Expires `SESSION_TTL_DAYS` after last use.
- `password_reset_tokens`: SHA-256 of the mailed token, `expires_at` (1 hour), `used_at` (single use).

*Planned* (M03 onwards): rooms, memberships, bans, invitations, friendships, user bans, dialogs, messages,
attachments, read markers.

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

## Realtime and presence (*planned*, ADR 0004)

One backend process keeps the WebSocket connection registry and per-tab activity in memory.

### Scaling out
More than one backend process would need: shared rate-limit counters, a shared pub/sub for fan-out (Redis or PostgreSQL
LISTEN/NOTIFY), a shared presence store with TTL heartbeats, and sticky routing is not required once
both exist. Not needed for 300 users.

## Security

- Auth: server-side sessions, opaque token in an HttpOnly cookie (ADR 0002); see Authentication above.
- Headers: nosniff, frame denial, same-origin referrer on every response; CSP from nginx.
- The database is reachable only on the compose network.
- uvicorn trusts `X-Forwarded-For` from any peer because only nginx can reach it on the compose network,
  and nginx overwrites that header with the real client address (never appends).
  If the backend is ever exposed directly, restrict `--forwarded-allow-ips`. If another proxy is put in front
  of nginx, use nginx `real_ip_header`/`set_real_ip_from`; do not go back to appending.
