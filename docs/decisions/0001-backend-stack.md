# 0001. Backend stack: Python, FastAPI, SQLAlchemy async, PostgreSQL

Status: accepted (2026-12-10, owner decision)

## Context
The owner knows Python. The app needs HTTP APIs, WebSockets, a relational model with many integrity
rules (membership, bans, roles) and migrations. Scale target: 300 concurrent users.

## Decision
Python 3.13 managed with uv; FastAPI for HTTP and WebSockets; SQLAlchemy 2 in async mode with asyncpg;
Alembic for migrations; PostgreSQL 17; pydantic-settings for configuration from env vars.
Quality tools: ruff (lint and format), pyright strict, pytest with pytest-asyncio.

## Consequences
- One async stack for HTTP and WebSockets; no thread pools for DB access.
- Tests run against real PostgreSQL (a `<db>_test` database), not SQLite, so constraints behave as in
  production. They therefore run in Docker or CI, not in the sandboxed shell.
- Migrations run on backend start (`alembic upgrade head`), so `docker compose up` needs no manual step.
