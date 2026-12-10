"""M04 tests that need the database directly: large history (3.2, 3.3) and the room lock for writes (3.6)."""

import asyncio
import time

import httpx
from sqlalchemy import text

from app.db import get_engine
from tests.test_m03_rooms import ClientFactory, person

HISTORY_SIZE = 10_000


async def _room_with_history(make_client: ClientFactory, size: int) -> tuple[httpx.AsyncClient, int]:
    owner = await person(make_client, "alice")
    room = (await owner.http.post("/api/rooms", json={"name": "big-room"})).json()
    async with get_engine().begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO messages (room_id, author_id, text) "
                "SELECT :room, :author, 'message ' || n FROM generate_series(1, :size) AS n"
            ),
            {"room": room["id"], "author": owner.id, "size": size},
        )
    return owner.http, room["id"]


async def test_3_2_history_of_10000_messages_pages_quickly(make_client: ClientFactory) -> None:
    http, room_id = await _room_with_history(make_client, HISTORY_SIZE)

    started = time.perf_counter()
    newest = (await http.get(f"/api/rooms/{room_id}/messages")).json()
    assert [m["text"] for m in newest["items"]][-1] == f"message {HISTORY_SIZE}"
    assert newest["has_more"] is True

    # Walk the whole history backwards, 100 at a time: no gaps, no duplicates, oldest first in each page.
    seen = [m["id"] for m in newest["items"]]
    before = newest["items"][0]["id"]
    has_more = True
    while has_more:
        params = {"before": before, "limit": 100}
        page = (await http.get(f"/api/rooms/{room_id}/messages", params=params)).json()
        ids = [m["id"] for m in page["items"]]
        assert ids == sorted(ids)
        seen = ids + seen
        has_more = page["has_more"]
        if ids:
            before = ids[0]
    elapsed = time.perf_counter() - started

    assert len(seen) == HISTORY_SIZE
    assert len(set(seen)) == HISTORY_SIZE
    # 101 requests; keyset paging keeps each one cheap however deep it goes. Generous for slow CI.
    assert elapsed < 30, f"paging 10,000 messages took {elapsed:.1f} s"


async def test_3_2_one_page_deep_in_history_is_as_fast_as_the_newest(make_client: ClientFactory) -> None:
    http, room_id = await _room_with_history(make_client, HISTORY_SIZE)
    oldest_page = (await http.get(f"/api/rooms/{room_id}/messages", params={"before": 60})).json()
    # Ids start at 1 in each test (tables are truncated with RESTART IDENTITY).
    assert oldest_page["items"][0]["text"] == "message 10"

    async def timed(params: dict[str, int]) -> float:
        started = time.perf_counter()
        response = await http.get(f"/api/rooms/{room_id}/messages", params=params)
        assert response.status_code == 200
        return time.perf_counter() - started

    newest = min([await timed({}) for _ in range(3)])
    deep = min([await timed({"before": 60}) for _ in range(3)])
    assert deep < max(0.25, newest * 5), f"deep page {deep:.3f} s vs newest {newest:.3f} s"


async def test_2_4_6_deleting_a_room_with_10000_messages_deletes_them(make_client: ClientFactory) -> None:
    http, room_id = await _room_with_history(make_client, HISTORY_SIZE)
    assert (await http.delete(f"/api/rooms/{room_id}")).status_code == 204
    async with get_engine().connect() as conn:
        left = await conn.scalar(text("SELECT count(*) FROM messages WHERE room_id = :r"), {"r": room_id})
    assert left == 0


async def test_3_6_a_send_waits_for_a_ban_in_progress_and_is_then_refused(make_client: ClientFactory) -> None:
    owner = await person(make_client, "alice")
    bob = await person(make_client, "bob")
    room = (await owner.http.post("/api/rooms", json={"name": "lobby"})).json()
    assert (await bob.http.post(f"/api/rooms/{room['id']}/join")).status_code == 200

    # Another transaction holds the room lock, as a ban does while it removes the member.
    async with get_engine().connect() as conn:
        tx = await conn.begin()
        await conn.execute(text("SELECT id FROM rooms WHERE id = :r FOR UPDATE"), {"r": room["id"]})
        send = asyncio.create_task(bob.http.post(f"/api/rooms/{room['id']}/messages", json={"text": "hi"}))
        await asyncio.sleep(0.3)
        assert not send.done(), "a message write must wait for the room lock"
        await conn.execute(
            text("DELETE FROM room_members WHERE room_id = :r AND user_id = :u"),
            {"r": room["id"], "u": bob.id},
        )
        await tx.commit()
        response = await asyncio.wait_for(send, timeout=5)

    assert response.status_code == 403
    assert response.json() == {"detail": "not_a_member"}
    history = (await owner.http.get(f"/api/rooms/{room['id']}/messages")).json()
    assert history["items"] == []
