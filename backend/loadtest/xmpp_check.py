# slixmpp's annotations are incomplete (many parameters untyped), so calls into it are partially unknown.
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false
"""Jabber federation check and load test (requirement 6): run against the running stack.

What it does:
1. Seeds `--clients` chat users (emails `*@xmpp.test`, usernames `xmpp_a_N`) straight in the database with
   one known password. They sign in to server A (`xmpp`, domain chat-a.test) as Jabber users, which
   exercises the sign-in check against the web chat accounts.
2. Registers `--clients` accounts on server B (`xmpp-peer`, domain chat-b.test) in-band (XEP-0077).
3. Connects all clients at once: N to A, N to B, over STARTTLS (self-signed certificates accepted).
4. Pairs them up (A_i with B_i). Every A client sends `--messages` messages to its B partner and every B
   client sends as many to its A partner, all at the same time (after one warm-up message each way opens
   the server-to-server links). Each message must arrive, and the
   one-way delivery time is reported (all clients run in this process, so one clock).
5. Reads server A's admin status (connections and federation traffic) and checks it saw the clients and
   the traffic to chat-b.test.
6. Removes the B accounts and the seeded chat users (unless `--keep`).

Development stacks only: it deletes every `*@xmpp.test` user in DATABASE_URL.

Run (stack up):
  docker compose -f <abs>/compose.yaml --profile test run --rm backend-test python -m loadtest.xmpp_check
"""

import argparse
import asyncio
import contextlib
import json
import logging
import secrets
import ssl
import statistics
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, cast

import httpx
from slixmpp import JID, ClientXMPP
from slixmpp.exceptions import IqError, IqTimeout
from slixmpp.stanza import Iq, Message
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import hash_password
from app.config import get_settings
from app.db import get_engine

EMAIL_DOMAIN = "xmpp.test"
DELIVERY_LIMIT_S = 3.0  # same target as the web chat (3.2)


class CheckError(Exception):
    pass


@dataclass
class Client:
    name: str
    jid: str
    xmpp: ClientXMPP
    # message body -> arrival time (perf_counter)
    received: dict[str, float] = field(default_factory=dict[str, float])
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    failed: str | None = None


def make_client(jid: str, password: str, *, register: bool = False) -> Client:
    xmpp = ClientXMPP(jid, password)
    # The dev servers use self-signed certificates (ADR 0006).
    xmpp.ssl_context.check_hostname = False
    xmpp.ssl_context.verify_mode = ssl.CERT_NONE
    client = Client(name=jid.split("@", 1)[0], jid=jid, xmpp=xmpp)

    if register:
        xmpp.register_plugin("xep_0077")
        xmpp.plugin["xep_0077"].force_registration = True

        async def on_register(_: Any) -> None:
            iq: Iq = xmpp.Iq()
            iq["type"] = "set"
            iq["register"]["username"] = xmpp.boundjid.user
            iq["register"]["password"] = password
            try:
                await iq.send(timeout=30)
            except (IqError, IqTimeout) as exc:
                client.failed = f"registration failed: {exc}"
                client.ready.set()

        xmpp.add_event_handler("register", on_register)

    async def on_start(_: Any) -> None:
        xmpp.send_presence()
        client.ready.set()

    def on_message(msg: Message) -> None:
        if msg["type"] in ("chat", "normal"):
            client.received[str(msg["body"])] = time.perf_counter()

    def on_failed(_: Any) -> None:
        client.failed = "authentication failed"
        client.ready.set()

    xmpp.add_event_handler("session_start", on_start)
    xmpp.add_event_handler("message", on_message)
    xmpp.add_event_handler("failed_auth", on_failed)
    return client


async def connect_all(clients: Sequence[Client], host: str, wait_s: float) -> None:
    for c in clients:
        c.xmpp.connect(host=host, port=5222)
    try:
        await asyncio.wait_for(asyncio.gather(*(c.ready.wait() for c in clients)), wait_s)
    except TimeoutError:
        missing = [c.jid for c in clients if not c.ready.is_set()]
        raise CheckError(
            f"{len(missing)} client(s) on {host} not ready after {wait_s}s: {missing[:5]}"
        ) from None
    failed = [f"{c.jid}: {c.failed}" for c in clients if c.failed]
    if failed:
        raise CheckError(f"{len(failed)} client(s) on {host} failed: {failed[:5]}")


async def disconnect_all(clients: Sequence[Client]) -> None:
    async def one(c: Client) -> None:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(c.xmpp.disconnect(), 10)

    await asyncio.gather(*(one(c) for c in clients))


async def seed_chat_users(engine: AsyncEngine, count: int, password: str) -> None:
    await cleanup_chat_users(engine)
    password_hash = await hash_password(password)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO users (email, username, password_hash) "
                "SELECT 'xmpp' || n || '@' || :domain, 'xmpp_a_' || n, :hash "
                "FROM generate_series(1, :count) n"
            ),
            {"domain": EMAIL_DOMAIN, "hash": password_hash, "count": count},
        )


async def cleanup_chat_users(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM users WHERE email LIKE :p"), {"p": f"%@{EMAIL_DOMAIN}"})


async def purge_on_a(url: str, secret: str, count: int) -> None:
    """Delete the seeded users' Jabber data on A, as account deletion in the web chat does."""
    async with httpx.AsyncClient(timeout=10) as http:
        for n in range(1, count + 1):
            with contextlib.suppress(httpx.HTTPError):
                await http.post(
                    f"{url}/chat_admin/end-user",
                    json={"username": f"xmpp_a_{n}", "purge": True},
                    headers={"X-Internal-Secret": secret},
                )


async def unregister_all(clients: Sequence[Client]) -> None:
    async def one(c: Client) -> None:
        with contextlib.suppress(Exception):
            await c.xmpp.plugin["xep_0077"].cancel_registration(timeout=10)

    await asyncio.gather(*(one(c) for c in clients))


def summary(values: Sequence[float]) -> str:
    if not values:
        return "no samples"
    ordered = sorted(values)
    p95 = ordered[max(0, round(0.95 * len(ordered)) - 1)]
    return (
        f"n={len(values)} median={statistics.median(values) * 1000:.0f} ms "
        f"p95={p95 * 1000:.0f} ms max={max(values) * 1000:.0f} ms"
    )


Sent = list[tuple[Client, str, float]]


async def exchange(senders: Sequence[Client], receivers: Sequence[Client], label: str, messages: int) -> Sent:
    """Every sender sends `messages` messages to its partner; returns (receiver, body, send time)."""
    sent: Sent = []
    for i in range(messages):
        for sender, receiver in zip(senders, receivers, strict=True):
            body = f"{label} {sender.name}->{receiver.name} #{i} {secrets.token_hex(4)}"
            sender.xmpp.send_message(mto=JID(receiver.jid), mbody=body, mtype="chat")
            sent.append((receiver, body, time.perf_counter()))
        await asyncio.sleep(0)  # let the transport write
    return sent


async def collect(sent: Sent, wait_s: float) -> tuple[list[float], int]:
    deadline = time.perf_counter() + wait_s
    while time.perf_counter() < deadline:
        if all(body in receiver.received for receiver, body, _ in sent):
            break
        await asyncio.sleep(0.1)
    times = [receiver.received[body] - t0 for receiver, body, t0 in sent if body in receiver.received]
    return times, len(sent) - len(times)


async def admin_status(url: str, secret: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10) as http:
        response = await http.get(f"{url}/chat_admin/status", headers={"X-Internal-Secret": secret})
    response.raise_for_status()
    data: dict[str, Any] = response.json()
    return data


def as_list(value: Any) -> list[dict[str, Any]]:
    # Prosody encodes an empty list as `{}`.
    if not isinstance(value, list):
        return []
    return [row for row in cast(list[object], value) if isinstance(row, dict)]


async def run(args: argparse.Namespace) -> bool:
    settings = get_settings()
    engine = get_engine()
    password = secrets.token_urlsafe(16)
    run_id = secrets.token_hex(3)
    a_clients = [make_client(f"xmpp_a_{n}@{args.domain_a}", password) for n in range(1, args.clients + 1)]
    b_clients = [
        make_client(f"xmpp_b_{run_id}_{n}@{args.domain_b}", password, register=True)
        for n in range(1, args.clients + 1)
    ]
    passed = True
    try:
        await seed_chat_users(engine, args.clients, password)
        print(f"Seeded {args.clients} chat users; connecting {args.clients} clients to A and B ...")
        t0 = time.perf_counter()
        await asyncio.gather(
            connect_all(a_clients, args.host_a, args.timeout),
            connect_all(b_clients, args.host_b, args.timeout),
        )
        print(f"Connected {2 * args.clients} clients in {time.perf_counter() - t0:.1f} s")

        # The first stanza to a peer domain waits for the s2s link (DNS, TLS, dialback). Open both links
        # first and report that once; the delivery limit is about messages on a working federation.
        warm = [*await exchange(a_clients[:1], b_clients[:1], "warmup", 1)]
        warm += await exchange(b_clients[:1], a_clients[:1], "warmup", 1)
        warm_times, warm_lost = await collect(warm, args.timeout)
        if warm_lost:
            raise CheckError("no federation: warm-up messages did not arrive")
        print(f"Server-to-server links up; first message each way: {summary(warm_times)}")

        before = await admin_status(args.admin_url, settings.xmpp_internal_secret)
        sent_ab = await exchange(a_clients, b_clients, "a2b", args.messages)
        sent_ba = await exchange(b_clients, a_clients, "b2a", args.messages)
        ab, lost_ab = await collect(sent_ab, args.timeout)
        ba, lost_ba = await collect(sent_ba, args.timeout)
        for label, times, lost in (("A -> B", ab, lost_ab), ("B -> A", ba, lost_ba)):
            ok = lost == 0 and bool(times) and max(times) <= DELIVERY_LIMIT_S
            passed &= ok
            print(
                f"{label}: {summary(times)}; lost {lost}  [{'PASS' if ok else 'FAIL'} < {DELIVERY_LIMIT_S} s]"
            )

        after = await admin_status(args.admin_url, settings.xmpp_internal_secret)
        clients_on_a = [
            c for c in as_list(after.get("clients")) if str(c.get("jid", "")).startswith("xmpp_a_")
        ]
        servers = [s for s in as_list(after.get("servers")) if s.get("remote") == args.domain_b]

        def traffic(status: dict[str, Any]) -> dict[str, Any]:
            rows = [t for t in as_list(status.get("traffic")) if t.get("remote") == args.domain_b]
            return rows[0] if rows else {}

        t_before, t_after = traffic(before), traffic(after)
        out_delta = int(t_after.get("messages_out", 0)) - int(t_before.get("messages_out", 0))
        in_delta = int(t_after.get("messages_in", 0)) - int(t_before.get("messages_in", 0))
        expected = args.clients * args.messages
        status_ok = len(clients_on_a) >= args.clients and bool(servers) and out_delta >= expected
        status_ok &= in_delta >= expected
        passed &= status_ok
        print(
            f"Admin status of A: {len(clients_on_a)} test clients connected, "
            f"{len(servers)} connection(s) with {args.domain_b}, "
            f"messages to B +{out_delta}, from B +{in_delta} (expected >= {expected})  "
            f"[{'PASS' if status_ok else 'FAIL'}]"
        )
        if args.verbose:
            print(json.dumps(t_after, indent=2))
        if args.hold > 0:
            print(f"Holding {2 * args.clients} clients connected for {args.hold:.0f} s ...")
            await asyncio.sleep(args.hold)
    finally:
        if not args.keep:
            await unregister_all(b_clients)
        await disconnect_all([*a_clients, *b_clients])
        if not args.keep:
            await purge_on_a(args.admin_url, settings.xmpp_internal_secret, args.clients)
            await cleanup_chat_users(engine)
        await engine.dispose()
    print("RESULT:", "PASS" if passed else "FAIL")
    return passed


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--clients", type=int, default=50, help="clients per server (default 50)")
    parser.add_argument("--messages", type=int, default=5, help="messages per client and direction")
    parser.add_argument("--host-a", default="xmpp")
    parser.add_argument("--host-b", default="xmpp-peer")
    parser.add_argument("--domain-a", default="chat-a.test")
    parser.add_argument("--domain-b", default="chat-b.test")
    parser.add_argument("--admin-url", default="http://xmpp:5280")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--keep", action="store_true", help="keep the seeded users and B accounts")
    parser.add_argument(
        "--hold",
        type=float,
        default=0,
        help="seconds to stay connected after the checks (to watch the dashboard)",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    raise SystemExit(0 if asyncio.run(run(args)) else 1)


if __name__ == "__main__":
    main()
