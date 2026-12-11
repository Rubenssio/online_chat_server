# 0006. Jabber (XMPP) through Prosody, with chat accounts and a federated peer in compose

Status: accepted (2026-12-11, S01, logged as would-have-asked)

## Context
Requirement 6 (advanced, optional): users connect with a Jabber client; servers federate; use an
existing Jabber library; load test 50+ clients on each of two federated servers; admin screens for
connections and federation traffic. The stack is Python (FastAPI). Python has good XMPP *client* and
component libraries (slixmpp), but no maintained XMPP *server*. The note in the task says this is
"integration rather than coding".

## Decision
- **Server:** Prosody 13 (Debian trixie package) in our own image `xmpp/`, one service per XMPP domain.
  Options rejected: writing a server on slixmpp (months of protocol work); ejabberd (its external auth
  needs a script runtime in the image and its admin API is larger than we need); the `prosody/prosody`
  Docker Hub image (still Prosody 0.11 on Debian 10).
- **Accounts:** the Jabber account *is* the chat account. Our Prosody module `mod_auth_chat` checks the
  username and password with the backend (`POST /internal/xmpp/auth`), so there is one password, argon2
  stays the only hash, and the per-account sign-in limit applies to Jabber too. JID:
  `<lowercased username>@XMPP_DOMAIN` (usernames are case-insensitively unique and use only characters
  valid in a JID local part). Accounts are not created or deleted over XMPP.
- **Internal API safety:** `/internal/xmpp/*` is outside `/api`, so nginx never proxies it, and it needs
  a shared secret (`XMPP_INTERNAL_SECRET`). The backend port is not published.
- **Federation:** a second Prosody service, `xmpp-peer` (domain `chat-b.test`), with its own accounts and
  in-band registration, runs in the default `docker compose up`. Docker network aliases make both XMPP
  domains resolvable, and s2s goes over TLS with dialback, because the dev certificates are self-signed
  (`s2s_secure_auth=false`). Only server A's client port 5222 is published. The peer's client port and
  both s2s ports stay on the compose network. Real federation means real certificates,
  `XMPP_S2S_SECURE_AUTH=true` and publishing 5269.
- **Admin screens:** our Prosody module `mod_chat_admin` reports client connections, s2s connections and
  per-domain traffic counters (stanzas, messages, bytes, connections) as JSON on Prosody's internal HTTP
  port, behind the same secret. The backend serves it to *site admins*: usernames listed in
  `SITE_ADMINS` (dev default `admin`). The requirements have no site-wide role; this is the smallest one.
- **Library:** slixmpp, used by the federation load check (`backend/loadtest/xmpp_check.py`).
- **Scope (support level):** RFC 6120/6121 messaging and presence, rosters, offline messages, carbons,
  blocking, vCard, PEP, stream management, client state indication, server-to-server federation. Jabber
  conversations are Prosody's own. They are **not** bridged into the web chat's dialogs and rooms, and
  web friendship and user bans (2.3.5, 2.3.6) do not govern XMPP; Jabber users manage subscriptions and
  blocking (XEP-0191) in their client. A bridge is a possible later stretch item.

## Consequences
- Two more small containers in `docker compose up`. Prosody keeps rosters and offline messages in the
  volumes `xmpp-data` and `xmpp-peer-data`.
- Clients see a self-signed certificate in dev and must accept it once.
- XMPP sessions are not ended by web sign-out, password change or account deletion; the next sign-in
  fails after a password change or deletion. Listed in `docs/followups.md`.
- The admin traffic counters live in Prosody's memory and reset when it restarts.
