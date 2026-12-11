# Follow-ups

Non-blocking review findings and ideas, to pick up in a later milestone. Newest at the bottom.
Format: `- [Mxx] finding (source: PR #n)`. Items marked `[post-1.0]` were reviewed in M10 and left for after the
release: small race windows and tidy-ups, none a requirement or security gap.
- [post-1.0] Sign out / revoke-current can send two `Set-Cookie` headers (refresh, then delete) when the session's
  last-used time was due for refresh; harmless, untidy (source: PR #4 round 2).
- [post-1.0] Alembic post-write hook `ruff check --fix` errors on unfixable findings although the revision is
  written; consider `--exit-zero` (source: PR #4 round 2).
- [M03/M05] Presence is broadcast to every signed-in user (logged decision); revisit if rooms or contacts
  need presence to be private (source: PR #6).
- [M04] Room row lock (`FOR UPDATE`) will briefly block message inserts that reference the room (FK
  `KEY SHARE`); switch membership changes to `FOR NO KEY UPDATE` if it shows (source: PR #8).
- [post-1.0] Test the 64-character limit on the invite username; consider allowing the emoji zero-width joiner
  between two emoji in room names (Cf is rejected as a whole) (source: PR #8 round 2).
- [post-1.0] (done in S02c, up to 20 pages) Room chat: a reconnect reloads the newest page and drops older loaded pages, so a reader scrolled far
  up loses their place; consider fetching only what changed (source: PR #10).
- [M05] (already done: the reload bumps the generation again when it applies) `useRoomMessages`: an older-page load that starts while a newest-page reload is in flight can still be
  accepted; bump the generation again when the reload applies its result (source: PR #10 round 2).
- [post-1.0] `_error` helper is repeated in contacts, dialogs, messages and rooms modules (source: PR #12).
- [M07] (already done in M08: `ContactsContext` bumps the dialog on each message) Sidebar dialog list is not refetched for messages from already listed peers, so `last_message_id` and
  the "Other dialogs" order go stale until a reconnect or contact change; update from the frame when unread
  indicators land (source: PR #12 round 2).
- [post-1.0] Upload cancelled mid-copy leaves the stored file until the next startup sweep (the thread copy
  finishes after the request is gone) (source: PR #14).
- [post-1.0] An upload cancelled during the commit itself can leave a committed message whose file was just
  removed by the cleanup (tiny window) (source: PR #14 round 2).
- [post-1.0] Unread: `GET /api/unread` replaces the whole map, so a message arriving between the server's snapshot and
  the response is undercounted until the next reconnect (millisecond window) (source: PR #16).
- [post-1.0] Unread: another tab can briefly show 0 when a read's count is computed just before a new message commits
  but its `unread` frame arrives after that message's frame; only when no visible tab shows that chat
  (source: PR #16).
- [post-1.0] `unread.py` raises `HTTPException` directly instead of an `_error` helper; fold into the shared helper
  (source: PR #16).
- [post-1.0] (done in S02h) Account deletion reads the user's room list before locking: a room joined or created in another tab
  during the deletion gets no `room_changed`, and a join/create losing that race answers 500 to the deleting
  user's own tab (source: PR #18).
- [post-1.0] Account deletion racing `DELETE /api/rooms/{id}` on a room the user wrote in can deadlock (both
  cascade through the same message rows); Postgres aborts one with a 500. Rare (source: PR #18).
- [post-1.0] Vitest: one run in nine failed one test right after a checkout (not reproduced, test unknown); likely a
  first lazy-page import slower than the 3 s `findBy*` wait. Watch CI; preload pages in `setup.ts` if it recurs
  (source: PR #20 round 2).
- [S01] (done in S02a: bans apply; friends-only deliberately not) Web user bans and the friends-only rule
  (2.3.5, 2.3.6) do not govern XMPP between two chat accounts: a banned user can still message over Jabber. Cheap partial fix: a Prosody hook on messages and subscription
  requests between two local users that asks the backend about a ban (source: PR #25 review).
- [S01] (done in S02g: `loadtest/xmpp_offline_check.py`) No test of offline delivery between A and B (message to an offline Jabber user, delivered on next
  sign-in) (source: PR #25 review).
- [S01] Jabber conversations are not bridged into web dialogs and rooms; web friendships and user bans do not
  govern XMPP (source: ADR 0006).
- [S01] A name whose chat account was deleted while Prosody was down, and which never signed in over Jabber,
  keeps offline messages sent to it until a new owner signs in under that name (then they are shown, as no
  ownership record exists). Narrow; a fix would purge on the first sign-in of an account (source: PR #25 round 2).
- [S01] `user_exists` answers true while the backend is unreachable, so messages to unknown names are stored
  offline instead of bounced during an outage (source: PR #25 round 2).
- [post-1.0] (done in S02b: stale loads were applied; `UnreadProvider` now drops them) The intermittent Vitest failure (see PR #20 above) is `unread.test.tsx` "refetches counts after a
  message is deleted in a chat with unread messages": 1 of 4 full runs on S01b, 0 of 6 runs of the file alone.
  It counts exact `GET /api/unread` calls after the socket event; under load a second refetch (likely `ready`) lands
  first. Make it assert the final count only, or count calls after a baseline (source: S01b).
- [S01] (done in S02b) Jabber admin page: "Refresh now" during an auto-refresh can let an older snapshot replace a newer one
  (add a request counter); polling continues on 401 (stop like on 403); the pause button has both
  `aria-pressed` and a changing label (keep one) (source: PR #26).
- [S01] (done in S02b, except the Lua marker test) UI tests: "admin link is not shown to other users" does not wait for `/api/xmpp` to answer; the profile
  page fetches `/api/xmpp` twice (header and page; a small context would share it); no automated test of the
  Lua `user_id = false` marker (source: PR #26).
- [S02a] Ban check cost: each local-to-local stanza is one backend call (new connection, two queries), sequential
  per session; a sign-in with 50 local contacts makes about 100. Unmeasured (the federation check is s2s only).
  If it shows: keep-alive connection pool in Lua, or a ban list pushed to Prosody (source: PR #27).
- [S02a] PEP notifications (`module:send`) bypass the ban hook; nodes with the `open` access model keep reaching a
  banned pair while both are online. Offline messages stored before a ban are still delivered (source: PR #27).
- [S02a] No automated test of fail-closed (backend down) or of iq results between a banned pair (source: PR #27).
- [S02a] `ban_user` reads the target's username in an extra query; `hold_users` could return it (source: PR #27).
- [S02a] A refused unsubscribe between a banned pair updates only the recipient's roster (the bare copy skips
  outbound handling); matters only if `/chat_admin/ban` was missed. Sign-outs now wait on the backend per local
  contact; where Prosody cannot wait, the stripped copy loses status text for non-banned contacts too. The 5 s
  timer per check is never cancelled and a timed-out request is not aborted (cheap) (source: PR #27 round 2).
- [S02b] Unread: loads are ordered only against each other; a load sent before a live `unread`/`message_created`
  update but answered after it still overwrites that update until the next frame or load (pre-existing)
  (source: PR #28).
- [S02b] Both ordering fixes assume a later request returns newer data; true for one backend, worth a comment if
  requests ever go to different replicas. The `UnreadProvider` counters must never be reset on user change
  (they only grow; a reset would break the ordering) (source: PR #28).
- [S02b] `xmpp.test.tsx` "admin link is not shown to other users" waits by reading the mock's recorded results;
  a hand-held reply like the other S02b tests would read better (source: PR #28).
- [S02c] (done in S02d, by `edited_at`) A `message_updated` frame that arrives after its page was fetched by a reconnect reload is overwritten by
  the older copy (pre-existing; the multi-page reload makes the window longer). Fix: remember ids edited by frame
  during a reload and keep the newer copy (source: PR #29).
- [S02c] (done in S02f) Edits and deletions above the visible area (live or applied by a reload) still move the view; anchoring
  the scroll to the first visible message would fix it (source: PR #29).
- [S02c] A replaced reload stops between pages but its request in flight is not aborted (the API client has no
  signal parameter). After a backend restart about 300 clients reload at once, each open chat up to 20 pages;
  most readers have 1-2 loaded. Add a small random delay before the reload if that shows (source: PR #29).
- [S02c] A reader with more than 20 pages loaded still loses the older ones on reconnect (documented limit)
  (source: PR #29).
- [S02d] A reload in flight when the socket drops can apply before the next `ready` and briefly show a quote from
  a remembered edit older than an edit made offline; the `ready` reload corrects it. Quotes carry no `edited_at`,
  so no cheap fix (source: PR #30 round 2).
- [S02d] (done in S02e: `clock_timestamp()` after the lock) Two concurrent edits of one message (author in two tabs) can commit in the opposite order to their
  `edited_at` (`func.now()` is the transaction start, the row lock comes later); the client then keeps the text
  the server overwrote. Use `clock_timestamp()` after the lock (source: PR #30).
- [S02e] The concurrent-edit test runs the slow edit through `get_message`/`apply_edit` directly, not the
  HTTP endpoint; the dialog edit path shares that code but has no such test (source: PR #31).
- [S02f] A lazy image above the view that loads in the same frame as a scroll event is measured by `onScroll`
  before the resize observer runs, so that growth is not corrected (not a regression: images were never
  corrected before). Restoring in `onScroll` instead would cancel the reader's own scroll in that frame
  (source: PR #32).
- [S02f] Height changes above the list without a message change (error alert after a failed older-page load) and
  a height-only window resize at the bottom are not corrected (pre-existing) (source: PR #32).
- [S02f] No unit test of the image-resize path (jsdom has no `ResizeObserver`; would need a stub) (source: PR #32).
- [S02g] Each offline check run signs in `xmpp_a_1` twice; the ban and federation checks use the same name. Several
  local re-runs within 15 minutes can hit the per-name sign-in limit (20) and fail as "authentication failed".
  CI is unaffected (source: PR #33).
- [S02g] Server B keeps accounts left by interrupted federation check runs (`xmpp_b_<run>_N`); nothing removes old
  ones by name pattern (source: PR #33).
- [S02h] Sign-in (`start_session`) inserts a session row without holding the user row, so a sign-in racing the
  same account's deletion can still fail with a foreign-key 500 (pre-existing) (source: PR #34).
