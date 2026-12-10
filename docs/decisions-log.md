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
