# slixmpp's annotations are incomplete (many parameters untyped), so calls into it are partially unknown.
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false
"""Check that web chat user bans apply over Jabber (S02a, requirement 2.3.5): run against the running stack.

What it does:
1. Seeds three chat users (`xmpp_a_1..3`, emails `*@xmpp.test`) and connects them to server A as Jabber
   clients. Users 1 and 2 add each other as Jabber contacts (mutual subscription) and exchange a message.
2. User 1 bans user 2 in the web chat (`POST /api/user-bans` on the backend, as the browser does).
3. Checks: user 2 disappears from user 1's Jabber contacts and the other way round; messages between them
   are refused (the sender gets an error) and not delivered, in both directions; a new subscription request
   does not arrive; user 3 can still message user 1.
4. User 1 lifts the ban (`DELETE /api/user-bans/{id}`); a message between 1 and 2 is delivered again.
5. Removes the users and their Jabber data (unless `--keep`).

Development stacks only: it deletes every `*@xmpp.test` user in DATABASE_URL.

Run (stack up):
  docker compose -f <abs>/compose.yaml --profile test run --rm backend-test python -m loadtest.xmpp_ban_check
"""

import argparse
import asyncio
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from slixmpp.stanza import Message, Presence
from sqlalchemy import text

from app.config import get_settings
from app.db import get_engine
from loadtest.xmpp_check import (
    EMAIL_DOMAIN,
    CheckError,
    Client,
    cleanup_chat_users,
    connect_all,
    disconnect_all,
    make_client,
    purge_on_a,
    seed_chat_users,
)

USERS = 3


@dataclass
class Watch:
    """What one client saw besides chat messages: errors to its messages and subscription requests."""

    errors: dict[str, str] = field(default_factory=dict[str, str])  # message id -> error condition
    subscribe_from: set[str] = field(default_factory=set[str])
    texts: list[str] = field(default_factory=list[str])  # status and error texts that arrived
    unavailable_from: set[str] = field(default_factory=set[str])


def watch(client: Client) -> Watch:
    seen = Watch()

    def on_error(msg: Message) -> None:
        seen.errors[str(msg["id"])] = str(msg["error"]["condition"])
        seen.texts += [str(msg["body"]), str(msg["error"]["text"])]

    def on_subscribe(pres: Presence) -> None:
        seen.subscribe_from.add(str(pres["from"].bare))

    def on_unavailable(pres: Presence) -> None:
        seen.unavailable_from.add(str(pres["from"].bare))
        seen.texts.append(str(pres["status"]))

    client.xmpp.add_event_handler("message_error", on_error)
    client.xmpp.add_event_handler("presence_unavailable", on_unavailable)
    client.xmpp.add_event_handler("presence_subscribe", on_subscribe)
    return seen


async def wait_until(condition: Callable[[], bool], limit_s: float) -> bool:
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.1)
    return bool(condition())


def send(sender: Client, receiver: Client, body: str) -> str:
    msg = sender.xmpp.make_message(mto=receiver.jid, mbody=body, mtype="chat")
    msg_id = sender.xmpp.new_id()
    msg["id"] = msg_id
    msg.send()
    return msg_id


def in_roster(client: Client, other: Client) -> bool:
    # Indexing slixmpp's roster creates the entry, so look at the keys first.
    if other.jid not in client.xmpp.client_roster.keys():  # noqa: SIM118
        return False
    return client.xmpp.client_roster[other.jid]["subscription"] in ("both", "to", "from")


class WebUser:
    """Signs in to the backend's web API like a browser (cookie and the CSRF header)."""

    def __init__(self, base: str, email: str, password: str) -> None:
        self._base = base
        self._email = email
        self._password = password
        self._headers = {"X-CSRF-Protection": "1"}

    async def __aenter__(self) -> "WebUser":
        self._http = httpx.AsyncClient(base_url=self._base, timeout=10)
        response = await self._http.post(
            "/api/auth/login", json={"email": self._email, "password": self._password}, headers=self._headers
        )
        if response.status_code != 200:
            raise CheckError(f"web sign-in failed: HTTP {response.status_code}")
        # The session cookie may be marked Secure; send it explicitly over the internal plain HTTP.
        self._headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in response.cookies.items())
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._http.aclose()

    async def ban(self, user_id: int) -> None:
        response = await self._http.post("/api/user-bans", json={"user_id": user_id}, headers=self._headers)
        if response.status_code != 204:
            raise CheckError(f"ban failed: HTTP {response.status_code}")

    async def unban(self, user_id: int) -> None:
        response = await self._http.delete(f"/api/user-bans/{user_id}", headers=self._headers)
        if response.status_code != 204:
            raise CheckError(f"unban failed: HTTP {response.status_code}")


def report(label: str, ok: bool) -> bool:
    print(f"{label}  [{'PASS' if ok else 'FAIL'}]")
    return ok


async def run(args: argparse.Namespace) -> bool:
    settings = get_settings()
    engine = get_engine()
    password = secrets.token_urlsafe(16)
    c1, c2, c3 = clients = [make_client(f"xmpp_a_{n}@{args.domain}", password) for n in range(1, USERS + 1)]
    for c in clients:
        # Accept subscription requests and subscribe back, like a user who adds the contact.
        c.xmpp.auto_authorize = True
        c.xmpp.auto_subscribe = True
    w1, w2 = watch(c1), watch(c2)
    t = args.timeout
    passed = True
    try:
        await seed_chat_users(engine, USERS, password)
        async with engine.connect() as conn:
            user2_id = int(
                (await conn.execute(text("SELECT id FROM users WHERE username = 'xmpp_a_2'"))).scalar_one()
            )
        await connect_all(clients, args.host, t)
        # A client that has fetched its roster gets roster pushes (that is how a removal shows up).
        await asyncio.gather(*(c.xmpp.get_roster() for c in clients))
        print(f"Connected {USERS} clients to {args.domain}")

        c1.xmpp.send_presence(pto=c2.jid, ptype="subscribe")
        subscribed = await wait_until(lambda: in_roster(c1, c2) and in_roster(c2, c1), t)
        passed &= report("Before the ban: 1 and 2 are Jabber contacts", subscribed)
        send(c1, c2, "hello-before")
        passed &= report(
            "Before the ban: 1 -> 2 delivered", await wait_until(lambda: "hello-before" in c2.received, t)
        )

        async with WebUser(args.api, f"xmpp1@{EMAIL_DOMAIN}", password) as user1:
            await user1.ban(user2_id)
            print("User 1 banned user 2 in the web chat")

            removed = await wait_until(lambda: not in_roster(c1, c2) and not in_roster(c2, c1), t)
            passed &= report("After the ban: removed from each other's Jabber contacts", removed)

            id12 = send(c1, c2, "banned-1-to-2")
            id21 = send(c2, c1, "banned-2-to-1")
            refused = await wait_until(lambda: id12 in w1.errors and id21 in w2.errors, t)
            passed &= report(
                f"After the ban: both senders get an error ({w1.errors.get(id12)}, {w2.errors.get(id21)})",
                refused,
            )
            await asyncio.sleep(1)
            leaked = "banned-1-to-2" in c2.received or "banned-2-to-1" in c1.received
            passed &= report("After the ban: neither message delivered", not leaked)

            w1.subscribe_from.clear()  # the request 2 sent back during the setup
            c2.xmpp.send_presence(pto=c1.jid, ptype="subscribe")
            await asyncio.sleep(1)
            passed &= report(
                "After the ban: subscription request from 2 not delivered", c2.jid not in w1.subscribe_from
            )

            # Stanzas that end or answer something still pass, but must not carry text (review of PR #27).
            w1.texts.clear()
            c2.xmpp.send_presence(pto=c1.jid, ptype="unavailable", pstatus="leak-status")
            error = c2.xmpp.make_message(mto=c1.xmpp.boundjid.full, mbody="leak-error", mtype="error")
            error["error"]["condition"] = "undefined-condition"
            error["error"]["text"] = "leak-error-text"
            error.send()
            await asyncio.sleep(1)
            leaked_text = [x for x in w1.texts if x.startswith("leak-")]
            arrived = "(the sign-out arrived without its text)" if c2.jid in w1.unavailable_from else ""
            passed &= report(
                f"After the ban: no text in unavailable presence or errors {arrived}", not leaked_text
            )

            send(c3, c1, "from-3")
            passed &= report(
                "Unbanned user 3 -> 1 still delivered", await wait_until(lambda: "from-3" in c1.received, t)
            )

            await user1.unban(user2_id)
            print("User 1 lifted the ban")
            send(c1, c2, "after-unban")
            passed &= report(
                "After the unban: 1 -> 2 delivered", await wait_until(lambda: "after-unban" in c2.received, t)
            )
    finally:
        await disconnect_all(clients)
        if not args.keep:
            await purge_on_a(args.admin_url, settings.xmpp_internal_secret, USERS)
            await cleanup_chat_users(engine)
        await engine.dispose()
    print("RESULT:", "PASS" if passed else "FAIL")
    return passed


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--host", default="xmpp")
    parser.add_argument("--domain", default="chat-a.test")
    parser.add_argument("--api", default="http://backend:8000", help="backend base URL (web API)")
    parser.add_argument("--admin-url", default="http://xmpp:5280")
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--keep", action="store_true", help="keep the seeded users")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.ERROR)
    try:
        ok = asyncio.run(run(args))
    except CheckError as exc:
        print("ERROR:", exc)
        ok = False
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
