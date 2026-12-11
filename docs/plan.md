# Plan

One milestone per session. Tick a box only after its PR is merged to `dev`. Add a one-line note under it.
Requirement IDs refer to `docs/requirements.md`.

## Core (v1.0.0 = everything in sections 1-5 and 7)

- [x] P00 Preflight (no tag). Work through `docs/preflight.md` exactly as it says. Keep it short:
  this milestone proves the unattended setup works, it builds nothing. Skip the test-writer and
  reviewer steps for this milestone only.
  Done 2026-12-10: passed with workarounds (PR #1, tag `preflight-ok`); see `docs/preflight.md`.
- [x] M00 Foundation (tag v0.1.0). Backend and frontend skeletons, Docker Compose (db, backend, web/nginx,
  mailpit), health endpoint shown in the UI, ruff/pyright/pytest/Vitest/pre-commit, GitHub Actions CI,
  README, `docs/architecture.md`, ADRs for the stack decisions in CLAUDE.md, area CLAUDE.md files,
  fill in a "Commands" section in the root CLAUDE.md. Create `.gitignore` entries as needed.
  Done 2026-12-10: PR #2; stack runs with `docker compose up`, health shown in UI, CI green, ADRs 0001-0005.
- [x] M01 Accounts and sessions (v0.2.0). 2.1.1-2.1.4, 2.2.4, 3.5. Register, sign in/out, persistent login,
  password change, password reset through Mailpit, active sessions screen with browser/IP and revoke.
  Done 2026-12-11: PR #4; 124 backend + 22 UI tests, e2e scenario through real Mailpit; API in `docs/api.md`.
- [x] M02 Realtime and presence (v0.3.0). 2.2.1-2.2.3, 2.7.2, 3.2. WebSocket gateway, multi-tab
  online/AFK/offline, propagation under 2 seconds.
  Done 2026-12-11: PR #6; 177 backend + 35 UI tests, e2e through nginx (real 60 s AFK, < 10 ms propagation).
- [x] M03 Rooms (v0.4.0). 2.4.1-2.4.9, 4.5. Create, public catalog with search, join/leave, private rooms
  and invitations, owner/admin roles, bans, Manage Room modal.
  Done 2026-12-11: PR #8; 335 backend + 56 UI tests, e2e with two browsers through nginx (13 checks).
- [x] M04 Room messaging (v0.5.0). 2.5.2-2.5.6, 3.2, 3.3, 4.2, 4.3. Send/receive, multiline, emoji, 3 KB
  limit, replies, edit with indicator, delete, keyset-paginated history with infinite scroll, autoscroll rules.
  Done 2026-12-11: PR #10; 454 backend + 70 UI tests, e2e with two browsers through nginx (14 checks, 69 ms delivery).
- [x] M05 Contacts and personal dialogs (v0.6.0). 2.3.1-2.3.6, 2.5.1. Friend requests, confirmation,
  removal, user-to-user ban with frozen history, personal chats on the same chat model.
  Done 2026-12-11: PR #12; 653 backend + 83 UI tests, e2e with three browsers through nginx (15 checks).
- [x] M06 Attachments (v0.7.0). 2.6.1-2.6.5, 3.4. Upload button and paste, 20 MB / 3 MB limits, original
  file name, comment, access control, deletion with the room.
  Done 2026-12-11: PR #14; 795 backend + 88 UI tests, e2e with two browsers through nginx (15 checks, real paste).
- [x] M07 Unread indicators (v0.8.0). 2.7.1, 4.4. Per-room and per-contact, cleared on open, delivery to
  users who were offline.
  Done 2026-12-11: PR #16; 862 backend + 98 UI tests, e2e with two browsers and two tabs through nginx (11 checks).
- [x] M08 Account deletion and consistency (v0.9.0). 2.1.5, 2.4.6, 3.6. Cascades, audit of membership,
  bans, file access and role rules with tests for each.
  Done 2026-12-11: PR #18; 912 backend + 101 UI tests, e2e with two browsers through nginx (8 checks).
- [x] M09 UI and accessibility pass (v0.10.0). Section 4 and Appendix A wireframes. Layout, accordion
  sidebar, a11y audit, Playwright end-to-end suite with screenshots reviewed.
  Done 2026-12-11: PR #20; 914 backend + 114 UI tests, axe-core clean on 16 screens, e2e suite `run-all.sh` (9 scenarios).
- [x] M10 Hardening and release (v1.0.0). Security review, load check (300 WebSocket clients, a room with
  10,000 messages, 1000 members), traceability audit of every requirement ID, final README, verify a clean
  clone runs with `docker compose up`, tag v1.0.0 on `main`.
  Done 2026-12-11: PR #22; 951 backend + 114 UI tests, load check PASS (`docs/load-check.md`), clean clone runs.

## Stretch (branch `next`, never merged to `main` or `dev`)

- [x] S01 Jabber/XMPP, requirement section 6. Start with an ADR on the approach. ADR 0006, `docs/xmpp.md`.
  - [x] S01a Prosody servers A (chat accounts) and B (peer) in compose, federation, 50+50 load check (PR #25).
  - [x] S01b Web UI: Jabber connect info for users; admin screens for connections and federation traffic.
- [ ] S02 Improvements chosen by the builder. List each one here before starting it.
  - [x] S02a Web user bans (2.3.5) apply over Jabber: Prosody asks the backend before passing a stanza between
    two chat accounts and refuses it when either has banned the other; a new ban removes the pair from each
    other's Jabber contact list. Closes the S01 follow-up "a banned user can still message over Jabber".
    Done 2026-12-11: PR #27; 1018 backend tests, live `xmpp_ban_check` PASS, federation 50+50 unchanged (p95 0.53 s).
  - [x] S02b Jabber admin page follow-ups (PR #26 review): a manual refresh racing an auto-refresh can no
    longer show an older snapshot; polling stops when the session ends (401); the pause button keeps one
    accessible state (a changing label, no `aria-pressed`); header and profile share one `/api/xmpp` request;
    the "admin link hidden" test waits for that request. Also: an `/api/unread` load answered after a newer one is
    dropped (the cause of the intermittent unread test), and e2e `s01-jabber.mjs` can rerun on a used database.
    Done 2026-12-11: PR #28; Vitest 133/133, e2e `s01-jabber` and `m09-ui` (axe) pass, review MERGE.
  - [x] S02c A chat reconnect keeps the older history the reader has loaded (4.2; follow-up from PR #10):
    after `ready` the hook reloads the whole loaded window page by page (up to 1000 messages) instead of only the
    newest page, so a reader scrolled far up keeps their place; overlapping reloads apply only the newest.
    Done 2026-12-11: PR #29; Vitest 143/143, new e2e `s02c-reconnect` (fails on the old hook), m04/m07/m09 pass,
    review FIX then MERGE.
  - [x] S02d An edit is never undone by a page that was fetched before it (2.5.4; follow-up from PR #29): a
    `message_updated` frame (or the reader's own edit) that lands while a reconnect reload or an older page is in
    flight is kept when that page applies, by comparing `edited_at`; replies quoting it keep the new text, and
    replies quoting a message deleted meanwhile drop the quote.
    Done 2026-12-11: PR #30; Vitest 154/154 (11 new, 8 fail on the old hook), e2e m04 and s02c pass,
    review FIX then MERGE.
  - [x] S02e Concurrent edits of one message get `edited_at` in commit order (2.5.4; follow-up from PR #30): the
    edit time is read from the clock after the row lock, not the transaction start, so the client's "newer copy"
    rule (S02d) always keeps the text the server kept.
    Done 2026-12-11: PR #31; 1019 backend tests (the new one fails on the old code), review MERGE.
  - [x] S02f The view stays still while a reader is scrolled up (4.2; follow-up from PR #29): when a message above
    the visible area is edited or deleted (live or by a reconnect reload), the first visible message keeps its
    place on screen instead of moving.
    Done 2026-12-11: PR #32; Vitest 155/155 (new test fails on the old code), new e2e `s02f-anchor` (fails on the
    old code, moved 264 px), m04/m06/m07/m09/s02c pass, review MERGE.
  - [x] S02g Offline delivery across federation is checked (requirement 6 with 2.5.6; follow-up from PR #25): a
    new `loadtest.xmpp_offline_check` sends a Jabber message from A to a signed-out user on B and from B to a
    signed-out chat user on A, and checks each arrives when the recipient signs in; a message to a name with no
    chat account is bounced. Runs in CI after the ban check.
    Done 2026-12-11: PR #33; live runs and CI PASS (stored copies carry the delay stamp, bounce is
    `service-unavailable`), review MERGE.
  - [x] S02h Account deletion racing the same user's other tab (2.1.5, 3.6; follow-up from PR #18): a room joined or
    created in another tab just before the deletion locks is no longer missed (its members get `room_changed`, a
    created room's files are removed), and a join or creation that loses the race answers `401` instead of a
    foreign-key `500` (or a misleading `409 room_name_taken`).
    Done 2026-12-11: PR #34; 1023 backend tests (the 401 tests fail on the old code: FK 500 and 409), CI green,
    review MERGE.
