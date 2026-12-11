# Load check (M10)

Requirements: 1 and 3.1 (300 simultaneous users, 1000 participants in a room), 3.2 (messages delivered within
3 s, presence under 2 s, 10,000-message history stays usable).

## How to run

With the stack up (`docker compose up -d --wait`):

```sh
docker compose -f /abs/path/compose.yaml --profile test run --rm backend-test python -m loadtest.load_check
```

Run it only against a development database: it writes to the database in `DATABASE_URL` and deletes every user
whose email ends in `@load.test` and the room named `load-room`.

Options: `--clients 300 --members 1000 --history 10000 --sends 50 --keep` (`--help` for details). The exit code
is 0 on PASS. The script is `backend/loadtest/load_check.py`.

## What it does

1. Seeds 1000 users (`*@load.test`) with a session each, a public room `load-room` with all 1000 as members,
   and 10,000 messages, directly in the database. Registration is rate limited per IP; the check is about
   realtime and history, not sign-up.
2. Opens 300 WebSockets at once, one per user, through nginx (`ws://web/ws`), exactly as browsers do.
3. Presence: one more member opens a socket, then closes it. Every one of the 300 sockets must receive the
   `online` and then the `offline` frame within 2 s.
4. Messages: 50 messages, ten per second, from different members over HTTP. Every one of the 300 sockets must
   receive every message within 3 s (15,000 deliveries).
5. Reads, through nginx while the 300 sockets stay open: newest history page, the oldest page, the whole
   10,000-message history in pages of 100, the 1000-member list, the public catalog.
6. Deletes everything it seeded.

All clients run in one Python process in one container, so the measured times include that client's own
scheduling delay; the server side is at least this fast.

## Result (2026-12-11, one laptop, WSL2, all containers on the same machine)

| Check | Result | Limit |
|---|---|---|
| 300 WebSockets opened | 5.5 s (in batches of 50) | |
| Presence `online` to 300 sockets | p50 52 ms, p95 66 ms, max 67 ms | 2 s |
| Presence `offline` to 300 sockets | p50 18 ms, p95 32 ms, max 34 ms | 2 s |
| 50 messages to 300 sockets (15,000 deliveries, all received) | p50 31 ms, p95 48 ms, max 90 ms | 3 s |
| History, newest page / oldest page | 36 ms / 18 ms | |
| Whole history, 10,050 messages in 101 pages | 1.9 s (19 ms per page) | |
| Member list, 1000 members | 27 ms | |
| Public catalog | 16 ms | |
| Sockets still open at the end | 300/300 | |

Result: PASS. A second run on the final M10 code (after the review fixes) gave presence max 25 ms, messages p95 44 ms
and max 78 ms, history 18 ms per page, member list 20 ms: PASS.

Not measured here: many rooms per user (3.1 sizing: about 20 rooms and 50 contacts per user). Room and
contact lists are single indexed queries per user; the backend tests cover their behaviour, not their speed.

## Jabber federation (S01, `loadtest/xmpp_check.py`)

Requirement 6: 50+ clients on server A, 50+ on server B, messages from A to B and back. See
`docs/xmpp.md` for the steps. All 100 clients connect over STARTTLS; A's clients sign in with web chat
accounts (password checked by the backend). Every client sends 5 messages to its partner on the other
server, both directions at once (500 messages crossing the federation).

Result (2026-12-11, same laptop):

| Check | Result | Limit |
|---|---|---|
| 100 clients connected and signed in (50 per server) | 3.2 s | |
| First message each way, opens the s2s links (cold start) | about 1.9 s | |
| A to B, 250 messages, all received | p50 273 ms, p95 530 ms, max 570 ms | 3 s |
| B to A, 250 messages, all received | p50 266 ms, p95 545 ms, max 547 ms | 3 s |
| A's admin status | 50 clients listed, s2s in and out with chat-b.test, +250 messages each way | |

Result: PASS (a second run gave the same picture). The check sends one warm-up message each way before
measuring, because the first stanza to a new peer domain waits for the s2s connection (DNS, TLS,
dialback). That happens once per peer while the link stays up.
