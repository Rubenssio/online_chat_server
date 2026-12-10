"""M07 acceptance tests: the `unread` WebSocket frame.

Requirements: 2.7.1 (the indicator is cleared when the user opens the chat, in every tab of that user),
3.5 / 2.2.3 (the application works across multiple tabs of the same user), 2.5.6 (messages sent while the
recipient had no open tab are counted when they next open the application).
Contract: docs/api.md, "M07 Unread indicators" -> "WebSocket frames (server -> client)".

- `{"type": "unread", "room_id": int | null, "peer_id": int | null, "count": int}` is sent after a
  successful `POST .../read` to every open socket of the caller (the calling tab included), and to nobody
  else. Exactly one of `room_id` and `peer_id` is set; `count` is the count the read answered.
Presence and other frames also arrive on these sockets; the helpers skip them.
"""

from typing import Any

from fastapi import FastAPI
from httpx_ws import AsyncWebSocketSession

from tests.helpers import bare_client, login, open_ws
from tests.test_m02_presence import LATENCY, collect, read_ready, wait_for
from tests.test_m03_realtime import ready_all
from tests.test_m03_rooms import ClientFactory, create_room, expect, people
from tests.test_m04_messages import room_with, send
from tests.test_m04_realtime import message_frames
from tests.test_m05_contacts import befriend, befriended, dm
from tests.test_m07_unread import (
    FAR,
    count_of,
    dialog_counts,
    dialog_read_url,
    read_dialog,
    read_room,
    room_counts,
    room_read_url,
)

Frame = dict[str, Any]
QUIET = 0.5  # how long "no frame arrives" is observed


# --- helpers -------------------------------------------------------------------------------------


def room_unread(room_id: int, count: int) -> Frame:
    return {"type": "unread", "room_id": room_id, "peer_id": None, "count": count}


def dialog_unread(peer_id: int, count: int) -> Frame:
    return {"type": "unread", "room_id": None, "peer_id": peer_id, "count": count}


def is_unread(frame: Frame) -> bool:
    return frame.get("type") == "unread"


async def expect_unread(ws: AsyncWebSocketSession, expected: Frame) -> None:
    """The next `unread` frame on this socket (within the 2 s presence bound, 3.2) is exactly `expected`."""
    frame = await wait_for(ws, is_unread, LATENCY, "unread frame")
    assert frame == expected, frame


async def assert_no_unread(*sockets: AsyncWebSocketSession, within: float = QUIET) -> None:
    """No `unread` frame arrives: the first socket is watched for `within` seconds; by then any frame for the
    others has arrived too, so they are only drained briefly."""
    for index, ws in enumerate(sockets):
        frames = [f for f in await collect(ws, within if index == 0 else 0.05) if is_unread(f)]
        assert frames == [], f"unexpected unread frames: {frames}"


# --- the frame goes to all of the caller's tabs, and only to them --------------------------------


async def test_2_7_1_room_read_sends_unread_to_every_tab_of_the_caller(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.7.1 / 2.2.3: opening a room in one tab clears the indicator in all tabs of that user: every socket
    of the caller (the calling tab included) gets `unread` with room_id set and peer_id null. Other members
    of the room and other users get nothing."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    await send(bob, room["id"], "one")
    newest = await send(bob, room["id"], "two")
    async with (
        open_ws(app, alice.http) as alice_tab1,
        open_ws(app, alice.http) as alice_tab2,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_tab1, alice_tab2, bob_ws, carol_ws)
        assert count_of(await read_room(alice, room["id"], newest["id"])) == 0
        for ws in (alice_tab1, alice_tab2):
            await expect_unread(ws, room_unread(room["id"], 0))
        await assert_no_unread(bob_ws, carol_ws)


async def test_2_7_1_dialog_read_sends_unread_to_every_tab_of_the_caller(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.7.1 / 2.2.3: opening a dialog sends `unread` with peer_id set and room_id null to every tab of the
    caller; the peer and third users get nothing."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    newest = await dm(bob, alice, "hi")
    async with (
        open_ws(app, alice.http) as alice_tab1,
        open_ws(app, alice.http) as alice_tab2,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_tab1, alice_tab2, bob_ws, carol_ws)
        assert count_of(await read_dialog(alice, bob.id, newest["id"])) == 0
        for ws in (alice_tab1, alice_tab2):
            await expect_unread(ws, dialog_unread(bob.id, 0))
        await assert_no_unread(bob_ws, carol_ws)


async def test_2_7_1_frame_reaches_tabs_of_the_callers_other_browsers(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.7.1 / contract: "every open socket of the caller" means the user, not the session: a tab in another
    browser (another session of the same user) is cleared too."""
    alice, bob = await befriended(make_client, "alice", "bob")
    newest = await dm(bob, alice, "hi")
    phone = make_client()
    expect(await login(phone, "alice@example.com"), 200)
    async with open_ws(app, alice.http) as laptop_ws, open_ws(app, phone) as phone_ws:
        await ready_all(laptop_ws, phone_ws)
        assert count_of(await read_dialog(alice, bob.id, newest["id"])) == 0
        await expect_unread(laptop_ws, dialog_unread(bob.id, 0))
        await expect_unread(phone_ws, dialog_unread(bob.id, 0))


async def test_2_7_1_frame_count_matches_the_read_answer(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: `count` in the frame is the caller's count afterwards (it replaces the client's count), the
    same number the HTTP answer carries, also for a partial read."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    room_messages = [await send(bob, room["id"], f"r{n}") for n in range(4)]
    dialog_messages = [await dm(bob, alice, f"d{n}") for n in range(3)]
    async with open_ws(app, alice.http) as alice_ws:
        await read_ready(alice_ws)
        assert count_of(await read_room(alice, room["id"], room_messages[0]["id"])) == 3
        await expect_unread(alice_ws, room_unread(room["id"], 3))
        assert count_of(await read_dialog(alice, bob.id, dialog_messages[1]["id"])) == 1
        await expect_unread(alice_ws, dialog_unread(bob.id, 1))


async def test_2_7_1_every_successful_read_sends_a_frame(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: the frame follows every successful read, also one that moves nothing (an older id, which
    never moves the marker back) and a dialog read before any dialog exists (count 0)."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    first = await send(bob, room["id"], "one")
    newest = await send(bob, room["id"], "two")
    async with open_ws(app, alice.http) as alice_ws:
        await read_ready(alice_ws)
        assert count_of(await read_room(alice, room["id"], newest["id"])) == 0
        await expect_unread(alice_ws, room_unread(room["id"], 0))
        assert count_of(await read_room(alice, room["id"], first["id"])) == 0
        await expect_unread(alice_ws, room_unread(room["id"], 0))
        assert count_of(await read_dialog(alice, carol.id, FAR)) == 0
        await expect_unread(alice_ws, dialog_unread(carol.id, 0))


async def test_2_7_1_refused_reads_send_no_frame(app: FastAPI, make_client: ClientFactory) -> None:
    """Forbidden cases change nothing, so no `unread` frame is sent: 422, 404 room_not_found, 403
    not_a_member, 409 cannot_target_self, 404 user_not_found, and a POST without the CSRF header."""
    alice, bob = await people(make_client, "alice", "bob")
    public = await create_room(bob, "public-room")
    private = await create_room(bob, "private-room", visibility="private")
    mine = await create_room(alice, "mine")
    await send(bob, public["id"], "x")
    async with open_ws(app, alice.http) as alice_ws, open_ws(app, bob.http) as bob_ws:
        await ready_all(alice_ws, bob_ws)
        expect(await read_room(alice, mine["id"], 0), 422)
        expect(await alice.http.post(dialog_read_url(bob.id), json={}), 422)
        expect(await read_room(alice, FAR, 1), 404, "room_not_found")
        expect(await read_room(alice, private["id"], 1), 404, "room_not_found")
        expect(await read_room(alice, public["id"], 1), 403, "not_a_member")
        expect(await read_dialog(alice, alice.id, 1), 409, "cannot_target_self")
        expect(await read_dialog(alice, FAR, 1), 404, "user_not_found")
        async with bare_client(app) as browser:
            browser.cookies = alice.http.cookies
            response = await browser.post(room_read_url(mine["id"]), json={"message_id": 1})
            expect(response, 403, "csrf_check_failed")
        await assert_no_unread(alice_ws, bob_ws)


# --- 2.5.6 offline delivery ----------------------------------------------------------------------


async def test_2_5_6_messages_sent_while_offline_are_counted_on_return(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.6 / 2.7.1: while bob has no open tab, frames sent for new messages are lost, but the messages are
    persisted: when bob opens the app again he gets no replayed frames, and GET /api/unread (which the
    client refetches after `ready`) has the counts."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    async with open_ws(app, bob.http) as bob_ws:
        await read_ready(bob_ws)
    async with open_ws(app, alice.http) as alice_ws:
        await read_ready(alice_ws)
        await send(alice, room["id"], "room, while away")
        await dm(alice, bob, "dialog, while away")
        await dm(alice, bob, "and again")

    async with open_ws(app, bob.http) as bob_ws:
        await read_ready(bob_ws)
        assert await message_frames(bob_ws, 0.2) == []
        assert await room_counts(bob) == {room["id"]: 1}
        assert await dialog_counts(bob) == {alice.id: 2}
