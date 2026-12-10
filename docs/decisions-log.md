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
