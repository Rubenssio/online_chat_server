# slixmpp's annotations are incomplete (many parameters untyped), so calls into it are partially unknown.
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false
"""Check offline delivery across federation (S02g, requirement 6 with 2.5.6): run against the running stack.

What it does:
1. Seeds one chat user (`xmpp_a_1`, email `*@xmpp.test`) for server A and registers one account on server B,
   connects both and exchanges a message each way, which opens the server-to-server links.
2. B's user signs out; A's user sends it a message. A's user signs out too. B's user signs in again and must
   get the message (Prosody stores it on B and delivers it on the next sign-in).
3. B's user sends a message to A's user, who is signed out; A's user signs in again and must get it. On A the
   recipient's existence is answered by the web chat backend, so this also covers that path.
4. B's user sends a message to a name on A that has no chat account; the sender must get an error back
   (bounced, not stored).
5. Removes the B account, the seeded user and its Jabber data (unless `--keep`).

Development stacks only: it deletes every `*@xmpp.test` user in DATABASE_URL.

Run (stack up):
  docker compose -f <abs>/compose.yaml --profile test run --rm backend-test \
    python -m loadtest.xmpp_offline_check
"""

import argparse
import asyncio
import logging
import secrets

from slixmpp import JID
from slixmpp.stanza import Message

from app.config import get_settings
from app.db import get_engine
from loadtest.xmpp_ban_check import report, send, wait_until, watch
from loadtest.xmpp_check import (
    CheckError,
    Client,
    cleanup_chat_users,
    connect_all,
    disconnect_all,
    make_client,
    purge_on_a,
    seed_chat_users,
    unregister_all,
)

# A signed-out client's session must be gone on its server before a message for it is sent, or the message
# would go to the closing session instead of offline storage.
SETTLE_S = 1.0
DELAY = "{urn:xmpp:delay}delay"  # XEP-0203 stamp that Prosody adds to messages it stored offline


def track_stored(client: Client) -> set[str]:
    """Bodies of messages that arrive with a delay stamp, that is, out of offline storage."""
    stored: set[str] = set()

    def on_message(msg: Message) -> None:
        if msg.xml.find(DELAY) is not None:
            stored.add(str(msg["body"]))

    client.xmpp.add_event_handler("message", on_message)
    return stored


async def sign_in(jid: str, password: str, host: str, wait_s: float) -> tuple[Client, set[str]]:
    client = make_client(jid, password)
    stored = track_stored(client)  # before connecting: stored messages follow the initial presence at once
    await connect_all([client], host, wait_s)
    return client, stored


async def sign_out(client: Client) -> None:
    await disconnect_all([client])
    await asyncio.sleep(SETTLE_S)


async def remove_b_account(jid: str, password: str, host: str, opened: list[Client]) -> None:
    """Cancel the B registration from a fresh session (the run's own B client may be signed out)."""
    try:
        client, _ = await sign_in(jid, password, host, 10)
    except CheckError:
        return  # never registered, or B is down: nothing to remove here
    opened.append(client)
    client.xmpp.register_plugin("xep_0077")
    await unregister_all([client])


async def run(args: argparse.Namespace) -> bool:
    settings = get_settings()
    engine = get_engine()
    password = secrets.token_urlsafe(16)
    run_id = secrets.token_hex(3)
    t = args.timeout
    jid_a = f"xmpp_a_1@{args.domain_a}"
    jid_b = f"xmpp_b_{run_id}_off@{args.domain_b}"
    a = make_client(jid_a, password)
    b = make_client(jid_b, password, register=True)
    # Every client this run opened, to disconnect at the end whatever happened.
    opened: list[Client] = [a, b]
    passed = True
    try:
        await seed_chat_users(engine, 1, password)
        await asyncio.gather(connect_all([a], args.host_a, t), connect_all([b], args.host_b, t))
        print(f"Connected {jid_a} and {jid_b} (registered on B)")

        # The first stanza to a peer domain waits for the s2s link; open both links while both are online.
        send(a, b, "warmup-a2b")
        send(b, a, "warmup-b2a")
        linked = await wait_until(lambda: "warmup-a2b" in b.received and "warmup-b2a" in a.received, t)
        if not linked:
            raise CheckError("no federation: warm-up messages did not arrive")
        print("Server-to-server links up")

        # A -> B while B is signed out.
        await sign_out(b)
        body_ab = f"offline-a2b {secrets.token_hex(4)}"
        a.xmpp.send_message(mto=JID(jid_b), mbody=body_ab, mtype="chat")
        await asyncio.sleep(SETTLE_S)  # let it cross to B before A's user leaves too
        await sign_out(a)
        b, stored_b = await sign_in(jid_b, password, args.host_b, t)
        opened.append(b)
        passed &= report(
            "A -> B: message to a signed-out user arrives from offline storage on the next sign-in",
            await wait_until(lambda: body_ab in stored_b, t),
        )

        # B -> A while A is signed out (the backend answers that the chat account exists).
        body_ba = f"offline-b2a {secrets.token_hex(4)}"
        b.xmpp.send_message(mto=JID(jid_a), mbody=body_ba, mtype="chat")
        await asyncio.sleep(SETTLE_S)
        a, stored_a = await sign_in(jid_a, password, args.host_a, t)
        opened.append(a)
        passed &= report(
            "B -> A: message to a signed-out chat user arrives from offline storage on the next sign-in",
            await wait_until(lambda: body_ba in stored_a, t),
        )

        # B -> a name on A without a chat account: bounced to the sender. Any other error (a broken link, say)
        # must not count, so the condition is checked too.
        seen = watch(b)
        ghost = make_client(f"xmpp_nobody_{run_id}@{args.domain_a}", password)  # never connected
        ghost_id = send(b, ghost, "to-nobody")
        await wait_until(lambda: ghost_id in seen.errors, t)
        condition = seen.errors.get(ghost_id)
        passed &= report(
            f"B -> unknown name on A: sender gets service-unavailable (got {condition})",
            condition == "service-unavailable",
        )
    finally:
        if not args.keep:
            await remove_b_account(jid_b, password, args.host_b, opened)
        await disconnect_all(opened)
        if not args.keep:
            await purge_on_a(args.admin_url, settings.xmpp_internal_secret, 1)
            await cleanup_chat_users(engine)
        await engine.dispose()
    print("RESULT:", "PASS" if passed else "FAIL")
    return passed


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--host-a", default="xmpp")
    parser.add_argument("--host-b", default="xmpp-peer")
    parser.add_argument("--domain-a", default="chat-a.test")
    parser.add_argument("--domain-b", default="chat-b.test")
    parser.add_argument("--admin-url", default="http://xmpp:5280")
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--keep", action="store_true", help="keep the seeded user and the B account")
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
