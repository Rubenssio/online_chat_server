# 0005. Email through SMTP (Mailpit in dev) and files on a local volume, all configured by env

Status: accepted (2026-12-10, owner decision)

## Context
Password reset (2.1.4) sends email. Files are stored on the local file system (3.4). The app will later
be hosted publicly, so moving to real SMTP and real hosting must not need code changes.

## Decision
The backend sends mail with SMTP using host, port, credentials and sender from env vars. In Compose
these point to a Mailpit container (UI on http://localhost:8025, SMTP only on the compose network).
Uploaded files go to a directory from an env var, backed by a named Docker volume. Every setting has a
dev default so `docker compose up` works without `.env`.

## Consequences
- The reset screen in dev tells the user to look in Mailpit.
- Hosting is a config change: real SMTP settings, a persistent volume, a public URL.
