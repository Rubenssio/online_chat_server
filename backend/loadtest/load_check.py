"""Load check for the release (requirements 1, 3.1, 3.2): run against the running stack, through nginx.

What it does:
1. Seeds `--members` users (emails `*@load.test`) with sessions, one public room `load-room` with all of
   them as members and `--history` messages. Seeding goes straight to the database: registration is rate
   limited per IP, and the check is about realtime and history, not sign-up.
2. Opens `--clients` WebSockets at once, one per user, through nginx (`ws://web/ws`).
3. Measures presence propagation (one more user comes online, then goes offline) to every open socket.
4. Sends `--sends` messages from several members over HTTP and measures delivery to every open socket.
5. Times history pages (newest, oldest, the whole history) and the member list of the big room.
6. Deletes everything it seeded (unless `--keep`).

Development databases only: it deletes every `*@load.test` user and the room `load-room` in DATABASE_URL.

Run (stack up):
  docker compose -f <abs>/compose.yaml --profile test run --rm backend-test python -m loadtest.load_check
"""

import argparse
import asyncio
import json
import statistics
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from websockets.asyncio.client import ClientConnection, connect

from app.auth import hash_password, hash_token, new_token
from app.db import get_engine

DOMAIN = "load.test"
ROOM = "load-room"
CSRF = {"X-CSRF-Protection": "1"}
MESSAGE_LIMIT_S = 3.0
PRESENCE_LIMIT_S = 2.0


class CheckError(Exception):
    pass


@dataclass
class Seeded:
    room_id: int
    user_ids: list[int]
    tokens: list[str]


@dataclass
class Client:
    user_id: int
    ws: ClientConnection
    # message text -> arrival time (perf_counter)
    messages: dict[str, float] = field(default_factory=dict[str, float])
    # (user_id, status) -> arrival time
    presence: dict[tuple[int, str], float] = field(default_factory=dict[tuple[int, str], float])
    reader: asyncio.Task[None] | None = None


async def cleanup(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        # The room first (its messages go with it), then the users and their sessions.
        await conn.execute(text("DELETE FROM rooms WHERE name = :name"), {"name": ROOM})
        await conn.execute(text("DELETE FROM users WHERE email LIKE :p"), {"p": f"%@{DOMAIN}"})


async def seed(engine: AsyncEngine, members: int, history: int) -> Seeded:
    await cleanup(engine)
    password_hash = await hash_password(new_token())  # nobody signs in with it
    tokens = [new_token() for _ in range(members)]
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO users (email, username, password_hash) "
                "SELECT 'load' || n || '@' || :domain, 'load_' || n, :hash "
                "FROM generate_series(1, :count) AS n RETURNING id"
            ),
            {"domain": DOMAIN, "hash": password_hash, "count": members},
        )
        user_ids = sorted(int(uid) for uid in result.scalars())
        await conn.execute(
            text("INSERT INTO user_sessions (user_id, token_hash, user_agent) VALUES (:u, :t, 'load-check')"),
            [{"u": uid, "t": hash_token(tok)} for uid, tok in zip(user_ids, tokens, strict=True)],
        )
        room_id = int(
            (
                await conn.execute(
                    text(
                        "INSERT INTO rooms (name, description, is_public, owner_id) "
                        "VALUES (:name, 'Load check', true, :owner) RETURNING id"
                    ),
                    {"name": ROOM, "owner": user_ids[0]},
                )
            ).scalar_one()
        )
        await conn.execute(
            text(
                "INSERT INTO messages (room_id, author_id, text) "
                "SELECT :room, (CAST(:ids AS bigint[]))[1 + n % :members], 'history message ' || n "
                "FROM generate_series(1, :count) AS n"
            ),
            {"room": room_id, "ids": user_ids, "members": members, "count": history},
        )
        await conn.execute(
            text(
                "INSERT INTO room_members (room_id, user_id, is_admin, last_read_id) "
                "SELECT :room, u, u = :owner, "
                "  (SELECT coalesce(max(id), 0) FROM messages WHERE room_id = :room) "
                "FROM unnest(CAST(:ids AS bigint[])) AS u"
            ),
            {"room": room_id, "owner": user_ids[0], "ids": user_ids},
        )
    return Seeded(room_id=room_id, user_ids=user_ids, tokens=tokens)


async def read_frames(client: Client) -> None:
    async for raw in client.ws:
        frame: dict[str, Any] = json.loads(raw)
        now = time.perf_counter()
        kind = frame.get("type")
        if kind == "message_created":
            client.messages[frame["message"]["text"]] = now
        elif kind == "presence":
            client.presence[(frame["user_id"], frame["status"])] = now


async def open_client(ws_url: str, user_id: int, token: str) -> Client:
    ws = await connect(ws_url, additional_headers={"Cookie": f"chat_session={token}"}, max_size=2**22)
    ready: dict[str, Any] = json.loads(await asyncio.wait_for(ws.recv(), 10))
    if ready.get("type") != "ready":
        raise CheckError(f"expected ready, got {ready}")
    client = Client(user_id=user_id, ws=ws)
    client.reader = asyncio.create_task(read_frames(client))
    return client


def summary(values: Sequence[float]) -> str:
    if not values:
        return "n=0"
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    return (
        f"n={len(ordered)} p50={statistics.median(ordered) * 1000:.0f} ms "
        f"p95={p95 * 1000:.0f} ms max={ordered[-1] * 1000:.0f} ms"
    )


async def poll(check: Callable[[], bool], seconds: float) -> bool:
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        if check():
            return True
        await asyncio.sleep(0.02)
    return check()


async def timed_get(
    http: httpx.AsyncClient, url: str, token: str, params: dict[str, int]
) -> tuple[float, Any]:
    started = time.perf_counter()
    response = await http.get(url, params=params, headers={"Cookie": f"chat_session={token}"})
    elapsed = time.perf_counter() - started
    response.raise_for_status()
    return elapsed, response.json()


def verdict(passed: bool, limit: float) -> str:
    return f"[{'ok' if passed else 'FAIL'}, limit {limit:.0f} s]"


async def check_presence(ws_url: str, seeded: Seeded, clients: list[Client], index: int) -> bool:
    """User `index` (no socket yet) comes online, then goes offline; every socket must hear both."""
    user_id = seeded.user_ids[index]
    ok = True
    t0 = time.perf_counter()
    newcomer = await open_client(ws_url, user_id, seeded.tokens[index])
    ok &= await report_presence(clients, (user_id, "online"), t0)
    t0 = time.perf_counter()
    await newcomer.ws.close()
    ok &= await report_presence(clients, (user_id, "offline"), t0)
    return ok


async def report_presence(clients: list[Client], key: tuple[int, str], t0: float) -> bool:
    got_all = await poll(lambda: all(key in c.presence for c in clients), 10)
    latencies = [c.presence[key] - t0 for c in clients if key in c.presence]
    passed = got_all and max(latencies) < PRESENCE_LIMIT_S
    print(
        f"presence '{key[1]}' to {len(latencies)}/{len(clients)} sockets: {summary(latencies)} "
        f"{verdict(passed, PRESENCE_LIMIT_S)}"
    )
    return passed


async def check_messages(http: httpx.AsyncClient, seeded: Seeded, clients: list[Client], sends: int) -> bool:
    """Members post at ten messages a second; every open socket must get every message within 3 s."""
    sent: dict[str, float] = {}

    async def send(i: int) -> None:
        marker = f"load message {i}"
        sent[marker] = time.perf_counter()
        response = await http.post(
            f"/api/rooms/{seeded.room_id}/messages",
            json={"text": marker},
            headers={**CSRF, "Cookie": f"chat_session={seeded.tokens[i % len(clients)]}"},
        )
        response.raise_for_status()

    tasks: list[asyncio.Task[None]] = []
    for i in range(sends):
        tasks.append(asyncio.create_task(send(i)))
        await asyncio.sleep(0.1)
    await asyncio.gather(*tasks)
    got_all = await poll(lambda: all(len(c.messages) >= sends for c in clients), 15)
    latencies = [c.messages[m] - t for c in clients for m, t in sent.items() if m in c.messages]
    passed = got_all and max(latencies) < MESSAGE_LIMIT_S
    print(
        f"messages: {sends} sent, {len(latencies)}/{len(clients) * sends} deliveries: {summary(latencies)} "
        f"{verdict(passed, MESSAGE_LIMIT_S)}"
    )
    return passed


async def check_reads(http: httpx.AsyncClient, engine: AsyncEngine, seeded: Seeded) -> None:
    """Big history and big member list, timed through nginx while the sockets stay open."""
    token = seeded.tokens[1]
    room = f"/api/rooms/{seeded.room_id}"
    elapsed, _ = await timed_get(http, f"{room}/messages", token, {"limit": 50})
    print(f"history, newest page: {elapsed * 1000:.0f} ms")
    async with engine.connect() as conn:
        oldest = int(
            (
                await conn.execute(
                    text("SELECT min(id) FROM messages WHERE room_id = :r"), {"r": seeded.room_id}
                )
            ).scalar_one()
        )
    elapsed, _ = await timed_get(http, f"{room}/messages", token, {"before": oldest + 51, "limit": 50})
    print(f"history, oldest page: {elapsed * 1000:.0f} ms")

    started = time.perf_counter()
    params = {"limit": 100}
    pages = total = 0
    while True:
        _, page = await timed_get(http, f"{room}/messages", token, params)
        items: list[dict[str, Any]] = page["items"]
        pages += 1
        total += len(items)
        if not page["has_more"]:
            break
        params = {"limit": 100, "before": int(items[0]["id"])}
    walk = time.perf_counter() - started
    print(
        f"history, all of it: {total} messages in {pages} pages, {walk:.1f} s "
        f"({walk / pages * 1000:.0f} ms/page)"
    )

    elapsed, members = await timed_get(http, f"{room}/members", token, {})
    print(f"member list: {len(members)} members in {elapsed * 1000:.0f} ms")
    elapsed, _ = await timed_get(http, "/api/rooms", token, {})
    print(f"public catalog: {elapsed * 1000:.0f} ms")


async def run(args: argparse.Namespace) -> bool:
    engine = get_engine()
    started = time.perf_counter()
    seeded = await seed(engine, args.members, args.history)
    print(
        f"seeded {args.members} users, room {seeded.room_id} with {args.members} members and "
        f"{args.history} messages in {time.perf_counter() - started:.1f} s"
    )
    ws_url = args.base.replace("http", "ws", 1) + "/ws"
    clients: list[Client] = []
    ok = True
    try:
        started = time.perf_counter()
        for first in range(0, args.clients, 50):
            batch = range(first, min(first + 50, args.clients))
            clients += await asyncio.gather(
                *(open_client(ws_url, seeded.user_ids[i], seeded.tokens[i]) for i in batch)
            )
        print(f"opened {len(clients)} WebSockets in {time.perf_counter() - started:.1f} s")

        ok &= await check_presence(ws_url, seeded, clients, args.clients)
        async with httpx.AsyncClient(base_url=args.base, timeout=30) as http:
            ok &= await check_messages(http, seeded, clients, args.sends)
            await check_reads(http, engine, seeded)

        alive = sum(1 for c in clients if c.reader is not None and not c.reader.done())
        ok &= alive == len(clients)
        print(f"sockets still open at the end: {alive}/{len(clients)}")
    finally:
        for c in clients:
            await c.ws.close()
        if not args.keep:
            await cleanup(engine)
            print("seeded data deleted")
        await engine.dispose()
    print("RESULT:", "PASS" if ok else "FAIL")
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base", default="http://web", help="app URL as seen from the container")
    parser.add_argument("--clients", type=int, default=300, help="WebSockets open at once (3.1)")
    parser.add_argument("--members", type=int, default=1000, help="members of the big room (3.1)")
    parser.add_argument("--history", type=int, default=10_000, help="messages in the big room (3.2)")
    parser.add_argument("--sends", type=int, default=50, help="messages sent during the check")
    parser.add_argument("--keep", action="store_true", help="keep the seeded data")
    args = parser.parse_args()
    if args.clients >= args.members:
        parser.error("--clients must be smaller than --members (one member is kept for the presence check)")
    raise SystemExit(0 if asyncio.run(run(args)) else 1)


if __name__ == "__main__":
    main()
