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
