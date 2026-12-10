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

No `.env` is needed. To change ports or credentials, copy `.env.example` to `.env` and edit it.

## Develop

- Stack and structure: [docs/architecture.md](docs/architecture.md), decisions in [docs/decisions/](docs/decisions/).
- Commands for tests, lint and migrations: the "Commands" section of [CLAUDE.md](CLAUDE.md).
- Plan and progress: [docs/plan.md](docs/plan.md).

Status: accounts and sessions (v0.2.0): register, sign in/out with "keep me signed in", password change and
reset by mail, and an active-sessions screen. Further features arrive milestone by milestone.
