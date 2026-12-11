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
  username and password with the backend (`POST /internal/xmpp/auth`), so there is one password and argon2
  stays the only hash. Jabber sign-in has its own per-username limit (20 per 15 minutes, like the web
  sign-in's) and a per-IP limit on failures (Prosody passes the client IP). JID:
  `<lowercased username>@XMPP_DOMAIN` (usernames are case-insensitively unique and use only characters
  valid in a JID local part). Accounts are not created or deleted over XMPP.
- **Internal API safety:** `/internal/xmpp/*` is outside `/api`, so nginx never proxies it, and it needs
  a shared secret (`XMPP_INTERNAL_SECRET`). The backend port is not published.
- **Federation:** a second Prosody service, `xmpp-peer` (domain `chat-b.test`), with its own accounts and
  in-band registration, runs in the default `docker compose up`. Docker network aliases make both XMPP
  domains resolvable, and s2s goes over TLS with dialback, because the dev certificates are self-signed
  (`s2s_secure_auth=false`). Only server A's client port 5222 is published, on 127.0.0.1 by default
  (`XMPP_BIND`), like Mailpit. The peer's client port and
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
  web friendship (2.3.6) does not govern XMPP; Jabber users manage subscriptions and blocking (XEP-0191)
  in their client. A bridge is a possible later stretch item.
- **User bans (amended in S02a):** web user bans (2.3.5, "cannot contact in any way") do apply over XMPP
  between two chat accounts. Our module `mod_chat_policy` asks the backend
  (`POST /internal/xmpp/may-contact`) before passing a stanza from a client to another local user and
  refuses it when either has banned the other; it fails closed when the backend cannot be asked. A new
  ban also removes the two from each other's Jabber contacts (`POST :5280/chat_admin/ban`, best effort).
  Options rejected: pushing the ban list into Prosody's memory (faster, but a missed push leaves a ban
  unenforced until a resync); a short answer cache (a new ban would take effect late). Friendship is not
  required over XMPP: Jabber's own subscription approval plays that role, and requiring web friendship on
  top would be a second approval step that Jabber clients cannot show (logged as would-have-asked).

## Consequences
- Two more small containers in `docker compose up`. Prosody keeps rosters and offline messages in the
  volumes `xmpp-data` and `xmpp-peer-data`.
- Clients see a self-signed certificate in dev and must accept it once.
- Account deletion closes the user's Jabber sessions and deletes their Jabber data (roster, offline
  messages, vCard ...); a password reset closes the sessions. Both are best-effort calls to Prosody. As a
  backstop, Prosody remembers which chat account id owns each username's data and wipes it when a new
  account signs in under a name that was freed. A password change keeps sessions, as on the web (M01).
- The admin traffic counters live in Prosody's memory and reset when it restarts.
