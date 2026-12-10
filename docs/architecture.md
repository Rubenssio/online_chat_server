# Architecture

Status: M00 (foundation). Sections marked *planned* describe what later milestones add.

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
- `app/security.py` security headers middleware.
- `alembic/` migrations.

## Data model (*planned*)

Filled in by M01 onwards: users, sessions, rooms, memberships, bans, invitations, friendships,
user bans, dialogs, messages, attachments, read markers.

## Realtime and presence (*planned*, ADR 0004)

One backend process keeps the WebSocket connection registry and per-tab activity in memory.

### Scaling out
More than one backend process would need: a shared pub/sub for fan-out (Redis or PostgreSQL
LISTEN/NOTIFY), a shared presence store with TTL heartbeats, and sticky routing is not required once
both exist. Not needed for 300 users.

## Security

- Auth: server-side sessions, opaque token in an HttpOnly cookie (ADR 0002). *planned M01*
- Headers: nosniff, frame denial, same-origin referrer on every response; CSP from nginx.
- The database is reachable only on the compose network.
- uvicorn trusts `X-Forwarded-For` from any peer because only nginx can reach it on the compose network,
  and nginx overwrites that header with the real client address (never appends).
  If the backend is ever exposed directly, restrict `--forwarded-allow-ips`. If another proxy is put in front
  of nginx, use nginx `real_ip_header`/`set_real_ip_from`; do not go back to appending.
