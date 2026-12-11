# Online Chat Server

A classic web chat: accounts, sessions, presence, friends, public and private rooms, personal dialogs,
attachments and moderation. Requirements: [docs/requirements.md](docs/requirements.md).

## Run it

Requires Docker with Compose v2.

```sh
git clone https://github.com/Rubenssio/online_chat_server.git
cd online_chat_server
docker compose up
```

Open http://localhost:3080. Mail sent by the app in development (for example password reset) appears in
Mailpit at http://localhost:8025.

No `.env` is needed. To change ports or credentials, copy `.env.example` to `.env` and edit it. Data (database
and uploaded files) lives in Docker volumes; `docker compose down -v` deletes it.

## What it does

- **Accounts**: register with email, username and password; sign in with "keep me signed in"; sign out of this
  browser only; change the password; reset it by mail; delete the account. An active-sessions screen shows
  browser and IP and signs out any one session.
- **Presence**: online, AFK (no activity in any tab for a minute) and offline (all tabs closed), updated live
  across tabs and browsers.
- **Rooms**: public rooms in a searchable catalog, private rooms by invitation. The owner and admins delete
  messages, remove and ban members, manage admins and the ban list (with who banned whom) in a Manage room
  dialog. Deleting a room deletes its messages and files.
- **Contacts**: friend requests by username or from a room's member list, with optional text; removing friends;
  banning a user, which freezes the personal dialog as read-only history.
- **Messages**: multiline text with emoji (up to 3 KB), replies with a quote, editing with an "edited" mark,
  deletion, history with infinite scroll and sensible autoscroll. Personal dialogs work like rooms.
- **Attachments**: files up to 20 MB and images up to 3 MB, by button or paste, with the original name and an
  optional comment. Only current members of the chat can download them.
- **Unread indicators** next to rooms and contacts, cleared when the chat is opened, also for messages that
  arrived while the user was offline.
- Keyboard use, visible focus and screen-reader announcements for new messages; axe-core checks every screen.
- **Jabber (XMPP)** (branch `next`): sign in with any Jabber client as `<username>@chat-a.test` on
  `localhost:5222` with your chat password. A second server, `chat-b.test`, runs alongside to demonstrate
  federation. Site admins (`SITE_ADMINS`, default `admin`) get connection and federation-traffic screens.
  Details: [docs/xmpp.md](docs/xmpp.md).

Requirement-by-requirement test coverage: [docs/traceability.md](docs/traceability.md).
Load check (300 users, a 1000-member room, 10,000 messages; Jabber federation with 50+50 clients):
[docs/load-check.md](docs/load-check.md).

## Hosting

All settings are environment variables (see `.env.example`). For a public deployment: serve it over HTTPS,
set `PUBLIC_URL` to the public address, `COOKIE_SECURE=true`, real SMTP settings with an empty
`DEV_MAILBOX_URL`, a strong `POSTGRES_PASSWORD`, add an HSTS header in `frontend/security-headers.conf`, and do
not publish the Mailpit port. The backend runs as one process by design
([ADR 0004](docs/decisions/0004-single-process-realtime.md)); `docs/architecture.md` says what scaling out
would need.

## Develop

- Stack and structure: [docs/architecture.md](docs/architecture.md), decisions in [docs/decisions/](docs/decisions/).
- HTTP and WebSocket contract: [docs/api.md](docs/api.md).
- Commands for lint, tests, end-to-end tests, the load check and migrations: the "Commands" section of
  [CLAUDE.md](CLAUDE.md). They use the original builder's absolute path in `C=...`; replace it with your clone's
  path.
- Plan and progress: [docs/plan.md](docs/plan.md). Decisions made while building:
  [docs/decisions-log.md](docs/decisions-log.md).

Status: v1.0.0, every requirement in sections 1-5 and 7. Section 6 (Jabber/XMPP) is a stretch goal, built on
the `next` branch after the release.
