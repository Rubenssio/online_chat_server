# Online Chat Server

Classic web chat: accounts, sessions, presence, friends, public/private rooms, personal dialogs,
attachments, moderation. Built unattended by Claude sessions, one milestone per session.

- Requirements (source of truth, IDs = section numbers): @docs/requirements.md
- Plan and progress: `docs/plan.md`
- Architecture: `docs/architecture.md`, ADRs in `docs/decisions/`
- Decisions made without the owner: `docs/decisions-log.md`

## Hard rules
- `docker compose up` in the repo root, on a clean clone with no `.env`, must build and run everything.
  The README promises exactly: clone, `docker compose up`, open the URL.
- The requirements doc wins. Do not add features beyond it on `dev` or `main`.
- Write our own code. Consult official docs when needed; never copy from existing chat projects.
- Never rewrite history: no force push, no rebase, no amend, no deleting `main` or `dev`.
- Work only inside this repository directory.
- Docker: manage only this compose project. Other containers run on this machine (ports 5432, 6379, 8080, 5672,
  15672 are taken; do not publish our database port to the host). Never prune, stop or remove anything that is not ours. No `--privileged`, no host mounts
  outside this repo.
- Never commit secrets or `.env`. Commit `.env.example`; compose must work from built-in dev defaults.

## Stack (decided; do not change without an ADR)
- Backend: Python 3.13, uv, FastAPI, SQLAlchemy 2 (async) + Alembic, PostgreSQL, pydantic-settings.
- Auth: server-side sessions in the DB, opaque token in an HttpOnly SameSite cookie (needed for
  requirement 2.2.4), argon2 password hashes. No JWT.
- Realtime: FastAPI WebSockets, one backend process, in-memory connection and presence registry.
  Document in architecture.md what scaling out would need.
- Frontend: React + TypeScript + Vite + Material UI. Served by nginx, which also proxies `/api` and `/ws`,
  so the app is one origin on one URL: http://localhost:3080.
- Email: SMTP settings from env. Dev uses a Mailpit container (UI on http://localhost:8025); the reset
  screen tells the user where to find the mail in dev. Real SMTP must be an env change only.
- Files: local volume. All config through env vars so a hosted deployment is a config change.
- Quality tools: ruff (lint + format), pyright, pytest, Vitest, Playwright (in Docker), pre-commit, GitHub Actions.

## Commands
`C=/home/ruben/code/da-ai-jam-2026-12-10/online_chat_server` below means that literal absolute path.
- Backend lint/types (sandbox ok): `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright`
- All hooks: `PRE_COMMIT_HOME=$PWD/.cache/pre-commit uv run --project backend pre-commit run --all-files`
  (hooks are not installed into `.git/hooks`; CI runs the same command).
- Backend tests (need the db, so Docker): `docker compose -f $C/compose.yaml --profile test run --rm --build backend-test pytest -q`
- Frontend (sandbox ok): `cd frontend && npm run lint && npm run typecheck && npm test && npm run build`
- Build / run: `docker compose -f $C/compose.yaml build`, `... up -d --wait`, `... down` (add `-v` to wipe data).
- Probe the running app: `docker run --rm --network online-chat-server_default curlimages/curl -s http://web/api/health`
- Screenshot: `docker run --rm --network online-chat-server_default --user 1000:1000 -e HOME=/tmp -e npm_config_cache=/tmp/npm -v $C/.local/shots:/out -w /tmp mcr.microsoft.com/playwright:v1.49.0-noble npx -y playwright@1.49.0 screenshot --wait-for-timeout 2000 http://web/ /out/x.png`
- E2E suite (stack must be up; ~8 min, scenarios start 30 s apart because of the register rate limit):
  `docker run --rm --network online-chat-server_default --user 1000:1000 -e HOME=/tmp -e npm_config_cache=/tmp/npm -v $C/frontend/e2e:/e2e:ro -v $C/.local/shots:/out mcr.microsoft.com/playwright:v1.49.0-noble sh /e2e/run-all.sh`
  Append scenario names (`m09-ui.mjs`) to run only those. `m09-ui.mjs` runs axe-core on every screen.
  `s02c-reconnect.mjs` (branch `next`) drops the socket on demand and runs only when named.
- Load check (stack must be up; seeds and deletes its own data): `docker compose -f $C/compose.yaml --profile test run --rm backend-test python -m loadtest.load_check`
- Jabber federation check (branch `next`, stack up; 50+50 clients, `--hold 60` keeps them for the dashboard):
  `docker compose -f $C/compose.yaml --profile test run --rm backend-test python -m loadtest.xmpp_check`.
  Its UI e2e `s01-jabber.mjs` runs only when named. Ban check (S02a, stack up): same command with
  `python -m loadtest.xmpp_ban_check`, offline delivery check (S02g) with `python -m loadtest.xmpp_offline_check`.
- New migration: `docker compose -f $C/compose.yaml --profile test run --rm backend-test alembic revision --autogenerate -m "msg"`

## Environment gotchas
- Nobody is watching. A command that is not permitted is denied, not queued. Do not retry it;
  find another way and note it in `docs/decisions-log.md`.
- Bash runs in a sandbox: writes only inside this repo, network only to GitHub, PyPI and npm.
  Assume the sandbox cannot reach host `localhost`. Anything that needs the database or the running app
  runs through Docker: `docker compose run --rm ...` or `docker compose exec ...`.
- Docker works only as a bare, single command (it is excluded from the sandbox). Inside a compound command
  (`cd x && docker ...`, pipes, `$(...)`) it runs sandboxed and the socket is denied. Use absolute paths:
  `docker compose -f /abs/path/compose.yaml ...`. To reach a running service, use a container on the
  compose network, not host `localhost`.
- In a `docker run ... curlimages/curl` probe, use `--header`, not `-H`: a `-H` anywhere in the command
  is denied (it looks like Docker's own host flag).
- Files created by containers on bind mounts must not end up root-owned: pass `--user 1000:1000`
  (literal; `$(id -u)` would make the command compound).
- `.git/config` is read-only in the sandbox: `git push -u` cannot set upstream. Push with `git push origin <branch>`.
- `uv python install` needs `--no-bin` (it otherwise links into `~/.local/bin`). Python 3.13 is already in `.cache/uv-python`.
- Playwright: use the `mcr.microsoft.com/playwright:<ver>-noble` Node image; the `playwright/python` image lacks the package.
- Node 22, uv caches and npm cache are preconfigured through environment variables (`.cache/` is gitignored).
- GitHub access is a token scoped to this one repo (`GH_TOKEN`). `gh pr review --approve` is impossible
  on your own PR; use `--comment`.

## Workflow per session (one milestone, then stop)
1. Read `docs/plan.md`. Take the first unchecked milestone. Update local `dev` from origin. If a branch
   or open PR for that milestone exists, continue it instead of starting over.
2. Branch from `dev`: `feat/mNN-short-name`.
3. Acceptance tests first: give the `test-writer` subagent the requirement sections and the API contract.
   It must not read the implementation.
4. Implement in small commits. Push after every commit.
5. Verify: lint, types, all tests, `docker compose build`. For UI work, run Playwright, take screenshots
   and look at them.
6. Open a PR to `dev` with `gh pr create`. Have the `reviewer` subagent review it. Fix blocking findings
   once; re-review only the fixes. At most two review rounds, then merge with a merge commit
   (`gh pr merge --merge --delete-branch`). Non-blocking findings go to `docs/followups.md`.
7. On `dev`: tick the milestone in `docs/plan.md` with a one-line note, update docs. When `dev` is green
   and the app runs, open a PR `dev` -> `main`, merge it, and tag the version given in the plan.
8. Append to `docs/decisions-log.md` and `.local/learning.md`. Stop. A launcher starts the next session.

Use parallel subagents only for work that is 100% independent (separate files, no shared contract),
each in its own git worktree. Default is sequential.

## Stretch work (only after v1.0.0 is tagged on main)
Branch `next` from `main`. Stretch PRs target `next`, never `dev` or `main`. First stretch item is
requirement section 6 (Jabber/XMPP). Add your own items to the Stretch list in `docs/plan.md` on `next`.

## Decision policy
Decide by reversibility and log every non-trivial choice in `docs/decisions-log.md`:
- `[routine]` cheap to reverse: naming, internal structure, dev tooling.
- `[would-have-asked]` data model, public API or WebSocket contracts, security, new runtime dependencies,
  any reading of an ambiguous requirement. Give the options considered and why you chose.
Architecture-level choices also get an ADR: `docs/decisions/NNNN-title.md` (context, decision, consequences).

## Commits and PRs
- Conventional Commits: `feat(rooms): add ban list endpoint`. Imperative, 72 characters or fewer.
  Body only when the why is not obvious.
- One logical change per commit, tests with the code they test, tests passing at each commit.
  Not one-line commits, not thousand-line commits.
- PR description: what, why, requirement IDs covered, how it was verified.

## Quality bar
- Every requirement ID has at least one test; keep a traceability table in `docs/traceability.md`.
- Authorization is checked on the server for every endpoint and every WebSocket event.
- Security: CSRF protection for cookie auth, rate limits on auth endpoints, upload size and type checks,
  files served only through authorized endpoints, security headers, no secrets in logs.
- Accessibility: labelled controls, full keyboard use, visible focus, `aria-live` for incoming messages.
- Typed Python and strict TypeScript.

## Docs upkeep
- If you change architecture or a convention, update the relevant doc in the same commit.
- Each major area (`backend/`, `frontend/`) has its own CLAUDE.md: the why and the gotchas, not the what.
- This file holds durable rules only and stays under 150 lines. Edit it only when a rule was missing or wrong.
