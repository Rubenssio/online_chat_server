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

**Result: PENDING** (set to `PASSED`, or `PASSED WITH WORKAROUNDS`, or `FAILED`, with date and time)

| # | Check | Status | Note |
|---|---|---|---|
| 1 | Create the branch, commit this file unchanged, push, open a draft PR to `dev` | PASS | Branch pushed, draft PR #1. Workaround: `.git/config` is write-protected by the sandbox, so `push -u` cannot record upstream; always push with `git push origin <branch>`. |
| 2 | Sandbox: `touch ../outside-test` is refused | PASS | Refused: `Read-only file system`. |
| 3 | `uv python install 3.13` works and `uv run --python 3.13 python -V` prints 3.13 | PASS | Python 3.13.13 (already in `.cache/uv-python`). Plain `uv python install` fails linking into `~/.local/bin` (outside sandbox); `--no-bin` succeeds. |
| 4 | PyPI: in `.local/preflight/py`, `uv init` and `uv add fastapi` succeed | PASS | `uv init` + `uv add fastapi` succeeded. |
| 5 | Node: `node --version` is 22 or newer | PASS | v22.24.0, npm 10.9.9. |
| 6 | npm: in `.local/preflight/js`, `npm init -y` and `npm install vite` succeed | PASS | `npm install vite` succeeded, 0 vulnerabilities. |
| 7 | Docker: `docker compose` with a one-service file (nginx serving one HTML page) builds and starts | PENDING | |
| 8 | Reach that page from a second container on the same compose network (HTTP 200) | PENDING | |
| 9 | Reach that page from sandboxed Bash via a published port (record whether host localhost works) | PENDING | |
| 10 | Playwright in Docker (`mcr.microsoft.com/playwright` image) opens the page and saves a screenshot | PENDING | |
| 11 | Open the screenshot with the Read tool and describe what it shows | PENDING | |
| 12 | Files written by containers on a bind mount are owned by the host user, not root | PENDING | |
| 13 | `docker compose down -v` removes only our containers; the other containers on this machine still run | PENDING | |
| 14 | Subagent: the `reviewer` agent can be spawned and returns a one-line answer | PENDING | |
| 15 | WebSearch returns results for "FastAPI websockets documentation" | PENDING | |
| 16 | `gh pr review <n> --comment` posts a comment on the draft PR | PENDING | |
| 17 | Mark the PR ready and merge it with `gh pr merge --merge --delete-branch` | PENDING | |
| 18 | Push a tag `preflight-ok` on the merge commit | PENDING | |
