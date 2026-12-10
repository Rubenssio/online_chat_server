# Preflight checklist

Purpose: prove that the unattended builder can do everything the project needs, before it builds anything.
The owner reads this file on GitHub to confirm the setup works.

How to run it (builder):
1. Create branch `chore/p00-preflight` from `dev`. Do check 1 first and push immediately.
2. Do the checks in order. After each one, replace `PENDING` with `PASS` or `FAIL` and add a short note
   (version, or the exact error). Commit and push after every two or three checks, so progress is visible.
3. Put throwaway files in `.local/preflight/` (gitignored). Do not leave containers running.
4. A FAIL does not stop you. Find a workaround, record it in the note and in `docs/decisions-log.md`,
   and add a "Gotcha" line to CLAUDE.md if later sessions need to know it.
5. Set the Result line, merge the PR to `dev`, tick P00 in `docs/plan.md`, then stop.

**Result: PASSED WITH WORKAROUNDS** (2026-12-10 23:40). 17 PASS, 1 expected FAIL (check 9, host localhost unreachable from the sandbox; use a container on the compose network). Workarounds are in CLAUDE.md Environment gotchas.

| # | Check | Status | Note |
|---|---|---|---|
| 1 | Create the branch, commit this file unchanged, push, open a draft PR to `dev` | PASS | Branch pushed, draft PR #1. Workaround: `.git/config` is write-protected by the sandbox, so `push -u` cannot record upstream; always push with `git push origin <branch>`. |
| 2 | Sandbox: `touch ../outside-test` is refused | PASS | Refused: `Read-only file system`. |
| 3 | `uv python install 3.13` works and `uv run --python 3.13 python -V` prints 3.13 | PASS | Python 3.13.13 (already in `.cache/uv-python`). Plain `uv python install` fails linking into `~/.local/bin` (outside sandbox); `--no-bin` succeeds. |
| 4 | PyPI: in `.local/preflight/py`, `uv init` and `uv add fastapi` succeed | PASS | `uv init` + `uv add fastapi` succeeded. |
| 5 | Node: `node --version` is 22 or newer | PASS | v22.24.0, npm 10.9.9. |
| 6 | npm: in `.local/preflight/js`, `npm init -y` and `npm install vite` succeed | PASS | `npm install vite` succeeded, 0 vulnerabilities. |
| 7 | Docker: `docker compose` with a one-service file (nginx serving one HTML page) builds and starts | PASS | Workaround: `docker` only works as a bare command (it is excluded from the sandbox). In a compound command (`cd x && docker ...`, pipes, `$(...)`) it runs sandboxed and gets `permission denied` on the socket. Run docker as a single command with absolute paths (`docker compose -f /abs/compose.yaml ...`). |
| 8 | Reach that page from a second container on the same compose network (HTTP 200) | PASS | `docker run --rm --network ocs-preflight_default curlimages/curl` -> HTTP 200. |
| 9 | Reach that page from sandboxed Bash via a published port (record whether host localhost works) | FAIL | Sandboxed curl to host `localhost:3099` -> exit 7 (connection refused), as CLAUDE.md predicts. Workaround: reach services from a container on the compose network (check 8). |
| 10 | Playwright in Docker (`mcr.microsoft.com/playwright` image) opens the page and saves a screenshot | PASS | `mcr.microsoft.com/playwright:v1.49.0-noble` + `npx -y playwright@1.49.0 screenshot`. The `playwright/python` image did not ship the Python package; use the Node image or install the package. |
| 11 | Open the screenshot with the Read tool and describe what it shows | PASS | White page, bold heading "Preflight OK", line below: "Served by nginx in Docker." |
| 12 | Files written by containers on a bind mount are owned by the host user, not root | PASS | With `--user 1000:1000` the screenshot is owned by 1000:1000 (ruben). Literal uid needed: `$(id -u)` makes the command compound (see check 7). |
| 13 | `docker compose down -v` removes only our containers; the other containers on this machine still run | PASS | Removed only `ocs-preflight-web-1` and its network; the 4 `exercises-*` containers still run. |
| 14 | Subagent: the `reviewer` agent can be spawned and returns a one-line answer | PASS | Replied "reviewer agent OK chore/p00-preflight". |
| 15 | WebSearch returns results for "FastAPI websockets documentation" | PASS | Top result: fastapi.tiangolo.com/advanced/websockets/. |
| 16 | `gh pr review <n> --comment` posts a comment on the draft PR | PASS | `gh pr review 1 --comment` posted. |
| 17 | Mark the PR ready and merge it with `gh pr merge --merge --delete-branch` | PASS | PR #1 marked ready, merged as 6a67731, branch deleted. |
| 18 | Push a tag `preflight-ok` on the merge commit | PASS | Annotated tag `preflight-ok` on 6a67731 pushed. |
