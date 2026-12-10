# Traceability: requirement ID -> tests

Every requirement ID in `docs/requirements.md` needs at least one test. Milestones add rows here.

| Requirement | Tests | Milestone |
|---|---|---|
| 7 (buildable with `docker compose up`) | CI job `compose` in `.github/workflows/ci.yml`; `backend/tests/test_health.py`; `frontend/src/components/HealthStatus.test.tsx` | M00 |
| 2.1.1 Registration | `backend/tests/test_m01_auth.py` (`test_2_1_1_*`); `frontend/src/pages/auth.test.tsx` (register); e2e `frontend/e2e/m01-accounts.mjs` | M01 |
| 2.1.2 Registration rules | `test_m01_auth.py` (`test_2_1_2_*`: unique email/username, immutable username, no verification); `auth.test.tsx`; e2e | M01 |
| 2.1.3 Authentication | `test_m01_auth.py` (`test_2_1_3_*`: sign in, sign out current only, persistent cookie, CSRF, rate limit); `auth.test.tsx` (sign in); e2e | M01 |
| 2.1.4 Password management | `backend/tests/test_m01_password.py` (`test_2_1_4_*`: change, forgot, reset); `test_m01_internals.py::test_2_1_4_passwords_are_stored_as_argon2_hashes`; `auth.test.tsx`; e2e (reset through Mailpit) | M01 |
| 2.2.4 Active sessions | `backend/tests/test_m01_sessions.py` (`test_2_2_4_*`); `test_m01_internals.py::test_2_2_4_browser_label`; `auth.test.tsx` (sessions); e2e | M01 |
| 3.5 Session behavior | `test_m01_internals.py::test_3_5_session_expires_only_after_ttl_without_use`; `test_m01_sessions.py::test_3_5_*`; `test_m01_auth.py` persistent-cookie tests | M01 |
| 2.2.1 Presence states | `backend/tests/test_m02_presence.py` (`test_2_2_1_*`); `test_m02_internals.py::test_2_2_2_afk_timer_*`; `frontend/src/realtime/presence.test.tsx`; e2e `frontend/e2e/m02-presence.mjs` | M02 |
| 2.2.2 AFK rule | `test_m02_presence.py` (`test_2_2_2_*`: AFK after the limit and not before, activity keeps/returns online); `presence.test.tsx` (activity throttle); e2e (real 60 s limit) | M02 |
| 2.2.3 Multi-tab | `test_m02_presence.py` (`test_2_2_3_*`: one of two tabs closed, all tabs idle, activity in any tab, two browsers); e2e | M02 |
| 2.2.4 Active sessions (socket side) | `test_m02_presence.py` (`test_2_2_4_*`, `test_2_1_3_logout_*`, `test_2_1_4_password_*`: ending a session closes only its sockets with 4401); `presence.test.tsx` (4401 signs out locally); e2e | M02 |
| 2.7.2 Presence update speed | `test_m02_presence.py` (`*_within_2s`, measured); e2e (measured through nginx) | M02 |
| 3.2 Performance (presence < 2 s) | same as 2.7.2; `test_m02_internals.py::test_3_2_a_client_that_stops_reading_*` (a slow client cannot hold others up). Message delivery under 3 s: M04 | M02 |
| 2.4.1 Room creation | `backend/tests/test_m03_rooms.py` (`test_2_4_1_*`); `frontend/src/rooms/rooms.test.tsx` (create room); e2e `frontend/e2e/m03-rooms.mjs` | M03 |
| 2.4.2 Room properties | `test_m03_rooms.py` (`test_2_4_2_*`: name/description rules, unique names, visibility); `rooms.test.tsx` (create, name check) | M03 |
| 2.4.3 Public rooms | `test_m03_rooms.py` (`test_2_4_3_*`: catalog only public, search, member count, order, paging); `rooms.test.tsx` (catalog); e2e | M03 |
| 2.4.4 Private rooms | `test_m03_invitations.py`, `test_m03_moderation.py` (`test_2_4_4_*`: hidden, 404 on every route for outsiders); e2e | M03 |
| 2.4.5 Join and leave | `test_m03_rooms.py` (`test_2_4_5_*`: join, leave, owner cannot leave, banned cannot join); `test_m03_realtime.py`; `rooms.test.tsx` (room view); e2e | M03 |
| 2.4.6 Room deletion | `test_m03_rooms.py` (`test_2_4_6_*`); `test_m03_realtime.py` (`room_removed` deleted); `rooms.test.tsx` (settings tab); e2e. Messages/files: M04/M06 | M03 |
| 2.4.7 Owner and admin roles | `test_m03_moderation.py` (`test_2_4_7_*`: admins, owner keeps admin, admin vs owner powers, 403 table); `rooms.test.tsx` (Manage Room actions per role) | M03 |
| 2.4.8 Room ban rules | `test_m03_moderation.py` (`test_2_4_8_*`: removal is a ban, ban list with banned_by, unban); `test_m03_realtime.py`; `rooms.test.tsx`; e2e | M03 |
| 2.4.9 Room invitations | `test_m03_invitations.py` (`test_2_4_9_*`); `test_m03_realtime.py`; `rooms.test.tsx` (invite, accept, decline); e2e | M03 |
| 4.5 Admin UI | `rooms.test.tsx` (Manage Room modal: members, admins, banned users, settings, confirm dialogs); e2e screenshots `m03-manage-*.png`. Delete messages: M04 | M03 |
