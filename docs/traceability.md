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
| 3.2 Performance (presence < 2 s) | same as 2.7.2; `test_m02_internals.py::test_3_2_a_client_that_stops_reading_*` (a slow client cannot hold others up). Message delivery under 3 s: see the M04 row | M02 |
| 2.4.1 Room creation | `backend/tests/test_m03_rooms.py` (`test_2_4_1_*`); `frontend/src/rooms/rooms.test.tsx` (create room); e2e `frontend/e2e/m03-rooms.mjs` | M03 |
| 2.4.2 Room properties | `test_m03_rooms.py` (`test_2_4_2_*`: name/description rules, unique names, visibility); `rooms.test.tsx` (create, name check) | M03 |
| 2.4.3 Public rooms | `test_m03_rooms.py` (`test_2_4_3_*`: catalog only public, search, member count, order, paging); `rooms.test.tsx` (catalog); e2e | M03 |
| 2.4.4 Private rooms | `test_m03_invitations.py`, `test_m03_moderation.py` (`test_2_4_4_*`: hidden, 404 on every route for outsiders); e2e | M03 |
| 2.4.5 Join and leave | `test_m03_rooms.py` (`test_2_4_5_*`: join, leave, owner cannot leave, banned cannot join); `test_m03_realtime.py`; `rooms.test.tsx` (room view); e2e | M03 |
| 2.4.6 Room deletion | `test_m03_rooms.py` (`test_2_4_6_*`); `test_m03_realtime.py` (`room_removed` deleted); `rooms.test.tsx` (settings tab); e2e. Messages: see the M04 rows; files: the M06 rows | M03 |
| 2.4.7 Owner and admin roles | `test_m03_moderation.py` (`test_2_4_7_*`: admins, owner keeps admin, admin vs owner powers, 403 table); `rooms.test.tsx` (Manage Room actions per role) | M03 |
| 2.4.8 Room ban rules | `test_m03_moderation.py` (`test_2_4_8_*`: removal is a ban, ban list with banned_by, unban); `test_m03_realtime.py`; `rooms.test.tsx`; e2e | M03 |
| 2.4.9 Room invitations | `test_m03_invitations.py` (`test_2_4_9_*`); `test_m03_realtime.py`; `rooms.test.tsx` (invite, accept, decline); e2e | M03 |
| 4.5 Admin UI | `rooms.test.tsx` (Manage Room modal: members, admins, banned users, settings, confirm dialogs); e2e screenshots `m03-manage-*.png`. Delete messages: see the M04 row | M03 |
| 2.5.2 Message content | `backend/tests/test_m04_messages.py` (`test_2_5_2_*`: multiline, emoji and ZWJ sequences, 3072-byte boundary in UTF-8, blank and control characters rejected, line endings); `test_m04_realtime.py`; `frontend/src/messages/messages.test.tsx` (composing: Enter/Shift+Enter, emoji picker, byte limit); e2e `frontend/e2e/m04-messages.mjs` | M04 |
| 2.5.3 Replies | `test_m04_messages.py` (`test_2_5_3_*`: quote, other room 404, quote follows edits, null after delete); `test_m04_realtime.py`; `messages.test.tsx` (reply); e2e | M04 |
| 2.5.4 Editing | `test_m04_messages.py` (`test_2_5_4_*`: author only, `edited_at`, former member cannot); `test_m04_realtime.py`; `messages.test.tsx` (edit, "(edited)"); e2e (gray marker checked) | M04 |
| 2.5.5 Deletion | `test_m04_messages.py` (`test_2_5_5_*`: author, admin, owner; member cannot; demoted admin cannot); `test_m04_realtime.py`; `messages.test.tsx` (admin delete through dialog); e2e | M04 |
| 2.5.6 Ordering and history | `test_m04_messages.py` (`test_2_5_6_*`: chronological, paging without gaps, `has_more`, `before`); `test_m04_realtime.py` (`test_2_5_6_*`: messages sent while offline are in history); `messages.test.tsx` (history, reload after reconnect); e2e | M04 |
| 3.2 Performance (messages < 3 s, 10,000 messages) | `test_m04_realtime.py` (every frame measured under 3 s); `backend/tests/test_m04_internals.py` (`test_3_2_*`: 10,000-message history paged, deep page as fast as the newest); e2e (delivery time measured through nginx) | M04 |
| 3.3 Persistence | `test_m04_messages.py` (`test_2_5_6_messages_persist_across_sessions`, paging); `test_m04_internals.py` | M04 |
| 3.6 Reliability (messages vs bans) | `test_m04_internals.py::test_3_6_a_send_waits_for_a_ban_in_progress_and_is_then_refused` | M04 |
| 2.4.6 / 2.4.8 for messages | `test_m04_messages.py` (`test_2_4_6_room_deletion_deletes_its_messages`, `test_2_4_8_*`: non-members, left, removed and banned users lose access); `test_m04_realtime.py::test_2_4_8_former_members_get_no_message_frames`; `test_m04_internals.py::test_2_4_6_*` | M04 |
| 4.2 Chat window behavior | `messages.test.tsx` (infinite scroll and autoscroll); e2e (older pages on scroll, view kept, no forced autoscroll, follows at bottom) | M04 |
| 4.3 Message composition | `messages.test.tsx` (multiline, emoji, reply; attachments since M06); e2e | M04 |
| 4.5 Admin UI: delete messages | `messages.test.tsx` (admin deletes through a modal); e2e screenshot `m04-delete-dialog.png` | M04 |
| 2.3.1 Friend list | `backend/tests/test_m05_contacts.py` (`test_2_3_1_*`: empty, symmetric, ordered); `frontend/src/contacts/contacts.test.tsx` (friends with presence, sidebar); e2e `frontend/e2e/m05-contacts.mjs` | M05 |
| 2.3.2 Sending friend requests | `test_m05_contacts.py` (`test_2_3_2_*`: by username, from a room's member list, optional text and its 500-character limit, error order, crossing requests); `test_m05_realtime.py`; `contacts.test.tsx` (by username, from the member list); e2e (both ways) | M05 |
| 2.3.3 Friendship confirmation | `test_m05_contacts.py` (`test_2_3_3_*`: request alone is not friendship, accept, decline, cancel, only the recipient accepts); `test_m05_realtime.py`; `contacts.test.tsx` (accept); e2e | M05 |
| 2.3.4 Removing friends | `test_m05_contacts.py` (`test_2_3_4_*`: either side, history stays read-only); `contacts.test.tsx` (remove through a modal); e2e | M05 |
| 2.3.5 User-to-user ban | `test_m05_contacts.py` (`test_2_3_5_*`: ends friendship, deletes requests, no contact while blocked, invitations blocked, unban does not restore); `test_m05_dialogs.py` (frozen history readable, not writable); `test_m05_realtime.py`; `contacts.test.tsx` (ban modal, frozen dialog, live switch to read-only); e2e (live freeze, request refused) | M05 |
| 2.3.6 Personal messaging rule | `test_m05_dialogs.py` (`test_2_3_6_*`, check order blocked before not_friends); `test_m05_realtime.py` (refused writes send no frames); `contacts.test.tsx` (non-friend dialog read-only); e2e | M05 |
| 2.5.1 Room and personal chat model | `test_m05_dialogs.py` (`test_2_5_1_*` plus 2.5.2-2.5.6 rules in dialogs: text limits, replies, edits, deletes by author only, paging, offline delivery, isolation from rooms and third users); `test_m05_realtime.py` (`peer_id` per recipient, nobody else); `test_m05_internals.py` (one chat per message); `contacts.test.tsx` (dialog on the shared chat view, frame routing); e2e (send, reply, edit in a dialog) | M05 |
| 3.6 Reliability (contacts) | `test_m05_contacts.py` (`test_3_6_*`: accept or request racing a ban, crossing requests, messages racing a ban); `test_m05_internals.py` (a dialog send waits for a ban holding the pair lock; concurrent sends create one dialog) | M05 |
| 2.6.1 Supported attachments | `backend/tests/test_m06_attachments.py` (`test_2_6_1_*`: files and images, detection by content, any file type offered as download, empty text allowed); `test_m06_realtime.py` (frames carry the attachment); `test_m06_internals.py` (sniffing); `frontend/src/messages/messages.test.tsx` (attachments: file and image display); e2e `frontend/e2e/m06-attachments.mjs` | M06 |
| 2.6.2 Upload methods | `test_m06_attachments.py` (`test_2_6_2_*`: one multipart request, CSRF); `messages.test.tsx` (Attach button, paste); e2e (button and a real paste event) | M06 |
| 2.6.3 Attachment metadata | `test_m06_attachments.py` (`test_2_6_3_*`: original name incl. Unicode, paths, control characters, 255-character cut, optional comment and its limit); `test_m06_internals.py::test_clean_filename_and_sniffing`; `messages.test.tsx` (comment sent and shown); e2e | M06 |
| 2.6.4 Access control | `test_m06_attachments.py` (`test_2_6_4_*`: members only, private rooms, dialog participants only, frozen dialogs, same 404 for no access and unknown id, headers, sign-out); `test_m06_realtime.py` (no frames for refused uploads); e2e (banned user gets 404) | M06 |
| 2.6.5 Persistence of attachments | `test_m06_attachments.py` (`test_2_6_5_*`: uploader who leaves or is banned loses access, file kept and served again after rejoin); e2e | M06 |
| 3.4 File storage | `test_m06_attachments.py` (`test_3_4_*`: exactly 20 MiB / 3 MiB accepted, one byte more refused, empty refused, dialogs too); `test_m06_internals.py` (random key on local disk, refused uploads leave no file, orphan sweep); `messages.test.tsx` (early warning); e2e (limits through nginx) | M06 |
| 2.4.6 / 2.4.8 / 2.5.5 for files | `test_m06_attachments.py` (`test_2_4_6_room_deletion_deletes_its_files`, `test_2_4_8_*`, message deletion by author and admin); `test_m06_internals.py` (files removed from disk with the message and the room, other rooms untouched); `test_m06_realtime.py::test_2_4_8_former_member_gets_no_attachment_frames`; e2e | M06 |
