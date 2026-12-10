# 0004. Realtime: one backend process with an in-memory connection and presence registry

Status: accepted (2026-12-10, planning session, logged as would-have-asked)

## Context
Messages must reach recipients within 3 s and presence changes within 2 s (3.2) for up to 300 users.
Presence is per user across many tabs (2.2.3).

## Decision
FastAPI WebSockets at `/ws`. One uvicorn process holds a registry of open connections and per-tab
activity in memory; presence is derived from it. No message broker.

## Consequences
- Simple and fast for the target scale; nothing extra to run.
- The backend must run as exactly one process (no `--workers`, one replica).
- Scaling out would need a shared pub/sub (e.g. Redis or PostgreSQL LISTEN/NOTIFY) for fan-out and a
  shared presence store with TTLs. See `docs/architecture.md`.
