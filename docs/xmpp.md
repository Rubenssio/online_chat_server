# Jabber (XMPP)

Stretch item S01, requirement 6. Design: ADR 0006. HTTP contract: `docs/api.md`, section S01.

## Connect with a Jabber client
`docker compose up` starts two XMPP servers next to the web chat:

| Service | XMPP domain | Accounts | Client port on the host |
|---|---|---|---|
| `xmpp` (server A) | `chat-a.test` (`XMPP_DOMAIN`) | the web chat accounts | 5222 on 127.0.0.1 (`XMPP_PORT`, `XMPP_BIND`) |
| `xmpp-peer` (server B) | `chat-b.test` (`XMPP_PEER_DOMAIN`) | its own, in-band registration | not published |

1. Register in the web chat, for example as `alice`.
2. In a Jabber client (Gajim, Psi+, Dino, Conversations ...), add an account:
   - JID `alice@chat-a.test`, password: your chat password.
   - Server / host `localhost`, port `5222` (the domain does not resolve outside Docker, so set the host).
   - Accept the self-signed certificate (development only).
3. Chat with other chat users who are signed in with Jabber, for example `bob@chat-a.test`, or with
   users on server B, for example `carol@chat-b.test` (federation).

The username is case-insensitive in the JID (`Alice` signs in as `alice@chat-a.test`). Accounts are
created, have their passwords changed and are deleted only in the web chat. Deleting the chat account
also ends its Jabber sessions and deletes its Jabber contacts and stored messages; a password reset ends
the Jabber sessions. The Profile page in the web app shows your JID and the server address.

Jabber conversations are separate from the web chat's rooms and dialogs (not bridged). Web friendships do
not apply over XMPP: add contacts in your Jabber client. Web user bans do apply (S02a): when either of two
chat users has banned the other in the web chat, their messages, contact requests and presence do not reach
each other over Jabber either (the sender's client shows "service unavailable"), and the ban removes them
from each other's Jabber contact list. Lifting the ban lets them write again; re-add the contact in the
client. Users of other servers (chat-b.test) are not chat accounts, so web bans do not cover them; use your
client's blocking for them. Limits: a sign-out between banned users still arrives, without its status text;
messages stored offline before the ban are still delivered; PEP notifications (for example "now playing")
are not checked: those limited to contacts stop with the removed contacts, `open` ones do not. If the backend is down, messages between chat accounts
on Jabber are refused (the ban check fails closed).

## Admin screens
Users listed in `SITE_ADMINS` (default `admin`) see *Jabber* in the top menu. To try it in development,
register a user named `admin`. The page has two tabs:
- **Connections**: connected Jabber clients (JID and resource, IP, TLS, connected since, idle) and
  server-to-server connections (direction, peer domain, TLS, authenticated).
- **Federation**: traffic per peer domain since the XMPP server started: stanzas, messages and bytes in
  each direction, connections opened, last activity, and rates since the previous refresh.

## Federation check and load test
With the stack up:
```sh
docker compose -f <abs>/compose.yaml --profile test run --rm backend-test python -m loadtest.xmpp_check
```
It seeds 50 chat users on A (directly in the database) and registers 50 accounts on B, connects all 100
clients, sends 5 messages per client in each direction (A to B and B to A) at the same time, checks that
all arrive within 3 s, and checks A's admin status counters. Then it removes what it created. Options:
`--clients N`, `--messages N`, `--keep`, `--verbose`, `--hold SECONDS` (stay connected afterwards, to
watch the admin dashboard). Results: `docs/load-check.md`.

## Ban check
With the stack up, `python -m loadtest.xmpp_ban_check` (same `docker compose ... run` as above) connects three
chat users over Jabber, bans one pair through the web API and checks that contacts are removed, messages and
contact requests are refused both ways, a third user is unaffected, and an unban lets messages through again.
CI runs it after the federation check.

## Offline delivery check
With the stack up, `python -m loadtest.xmpp_offline_check` (same `docker compose ... run` as above) checks that a
message sent across federation to a signed-out user is stored and delivered on the next sign-in, from A to B
and from B to A (on A the backend answers that the chat account exists), and that a message to a name on A
with no chat account is bounced to the sender. CI runs it after the ban check.

## Hosting
- Set `XMPP_DOMAIN` to a real domain and `XMPP_BIND=0.0.0.0`, publish 5269 too for federation, mount a
  real certificate as `/var/lib/prosody/certs/<domain>.crt` and `.key` in the `xmpp-data` volume, and
  set `XMPP_S2S_SECURE_AUTH=true`.
- Failed Jabber sign-ins are limited per client IP. Through Docker's port publishing every client may show up
  as the gateway address, so all of them would share one limit; give Prosody the real client addresses
  (host networking for the `xmpp` service, or a proxy that keeps them) when hosting.
- Set `XMPP_INTERNAL_SECRET` to a random value (backend and Prosody read the same variable) and
  `SITE_ADMINS` to the real admins.
- Remove `xmpp-peer` (it exists to demonstrate federation inside one compose project).
