# syntax=docker/dockerfile:1
# Backend image. Targets: `runtime` (default, used by compose) and `dev` (adds test and lint tools).
FROM python:3.13-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1
# uid 1000 so files written on bind mounts belong to the host user.
RUN useradd --create-home --uid 1000 app
WORKDIR /app

FROM base AS runtime
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
# A fresh named volume copies this directory, owner included, so the app user can write uploads.
RUN mkdir -p /data/uploads && chown app:app /data/uploads
USER app
EXPOSE 8000
# Migrate, then serve. One process: presence and WebSocket registry live in memory (see ADR 0004).
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*' --ws-max-size 65536"]

FROM runtime AS dev
USER root
RUN uv sync --frozen --no-install-project && chown -R app /opt/venv
COPY tests ./tests
USER app
CMD ["pytest"]
