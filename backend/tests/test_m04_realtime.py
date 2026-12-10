"""M04 acceptance tests: WebSocket delivery of room messages.

Requirements: 2.5.2 / 2.5.4 / 2.5.5 (members see new, edited and deleted messages live), 3.2 (a message
reaches recipients within 3 seconds), 2.4.8 (a user who lost membership gets no message data), 2.5.6
(messages sent while a member is offline are in history when they come back).
Contract: docs/api.md, "M04 Room messaging" -> "WebSocket frames (server -> client)".

Frames go to every open socket of every current member, the acting user's own tabs included, and to
nobody else. Presence and M03 room frames also arrive on these sockets; the helpers skip them.
"""

import asyncio
from typing import Any, cast

from fastapi import FastAPI
from httpx_ws import AsyncWebSocketSession

from tests.helpers import open_ws
from tests.test_m02_presence import collect, read_ready, wait_for
from tests.test_m03_realtime import ready_all
from tests.test_m03_rooms import (
    ClientFactory,
    ban,
    create_room,
    expect,
    invite,
    joined,
    leave,
    make_admin,
    people,
    remove_member,
)
from tests.test_m04_messages import (
    assert_message_shape,
    delete_message,
    edit_message,
    history,
    history_items,
    post_message,
    room_with,
    send,
)

Frame = dict[str, Any]
MESSAGE_FRAME_TYPES = {"message_created", "message_updated", "message_deleted"}
DELIVERY = 3.0  # 3.2: a sent message reaches recipients within 3 seconds
QUIET = 0.5  # how long "no frame arrives" is observed


# --- helpers -------------------------------------------------------------------------------------


def deleted(room_id: int, message_id: int) -> Frame:
    return {"type": "message_deleted", "room_id": room_id, "message_id": message_id}


async def message_frames(ws: AsyncWebSocketSession, within: float = QUIET) -> list[Frame]:
    """Message frames that arrive on this socket within `within` seconds (other frames skipped)."""
    return [frame for frame in await collect(ws, within) if frame.get("type") in MESSAGE_FRAME_TYPES]


async def assert_no_message_frames(ws: AsyncWebSocketSession, within: float = QUIET) -> None:
    frames = await message_frames(ws, within)
    assert frames == [], f"unexpected message frames: {frames}"


async def expect_message_frame(
    ws: AsyncWebSocketSession, frame_type: str, message: Frame, started: float
) -> Frame:
    """Wait for `frame_type` about `message["id"]`; its message equals `message`, and it arrived within
    3 s (3.2) of `started` (loop time taken before the HTTP request)."""

    def match(frame: Frame) -> bool:
        body: Any = frame.get("message")
        if frame.get("type") != frame_type or not isinstance(body, dict):
            return False
        return cast(Frame, body).get("id") == message["id"]

    frame = await wait_for(ws, match, DELIVERY, f"{frame_type} for message {message['id']}")
    elapsed = asyncio.get_running_loop().time() - started
    assert elapsed < DELIVERY, f"{frame_type} took {elapsed:.2f} s"
    assert set(frame) == {"type", "message"}, frame
    assert_message_shape(frame["message"])
    assert frame["message"] == message
    return frame


async def expect_deleted_frame(
    ws: AsyncWebSocketSession, room_id: int, message_id: int, started: float
) -> None:
    expected = deleted(room_id, message_id)
    await wait_for(ws, lambda frame: frame == expected, DELIVERY, f"{expected}")
    elapsed = asyncio.get_running_loop().time() - started
    assert elapsed < DELIVERY, f"message_deleted took {elapsed:.2f} s"


def now() -> float:
    return asyncio.get_running_loop().time()


# --- 2.5.2 / 3.2 message_created -----------------------------------------------------------------


async def test_2_5_2_and_3_2_message_created_reaches_every_member_tab_within_3s(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.2 / 3.2: a new message reaches every open tab of every member within 3 s, the sender's own
    tabs included (the sending tab and another one); an outsider's socket gets nothing."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    eve = (await people(make_client, "eve"))[0]

    async with (
        open_ws(app, alice.http) as alice_tab1,
        open_ws(app, alice.http) as alice_tab2,
        open_ws(app, bob.http) as bob_tab1,
        open_ws(app, bob.http) as bob_tab2,
        open_ws(app, carol.http) as carol_ws,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_tab1, alice_tab2, bob_tab1, bob_tab2, carol_ws, eve_ws)
        started = now()
        message = await send(bob, room["id"], "Hello team 👋\nsecond line")
        for ws in (alice_tab1, alice_tab2, bob_tab1, bob_tab2, carol_ws):
            await expect_message_frame(ws, "message_created", message, started)
        await assert_no_message_frames(eve_ws)


async def test_2_5_3_reply_frame_carries_quote(app: FastAPI, make_client: ClientFactory) -> None:
    """2.5.3: the message_created frame of a reply carries the same `reply_to` quote as the HTTP answer."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    original = await send(alice, room["id"], "question")

    async with open_ws(app, alice.http) as alice_ws:
        await read_ready(alice_ws)
        started = now()
        reply = await send(bob, room["id"], "answer", reply_to_id=original["id"])
        frame = await expect_message_frame(alice_ws, "message_created", reply, started)
        assert frame["message"]["reply_to"] == {
            "id": original["id"],
            "author": alice.ref,
            "text": "question",
            "attachment_name": None,
        }


async def test_3_2_private_room_messages_reach_members_only(app: FastAPI, make_client: ClientFactory) -> None:
    """2.4.4 / 3.2: in a private room, members get the frame within 3 s; a user who only holds an
    invitation and an outsider get nothing."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob", name="core", visibility="private")
    ivan, eve = await people(make_client, "ivan", "eve")
    expect(await invite(alice, room["id"], "ivan"), 204)

    async with (
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, ivan.http) as ivan_ws,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(bob_ws, ivan_ws, eve_ws)
        started = now()
        message = await send(alice, room["id"], "private news")
        await expect_message_frame(bob_ws, "message_created", message, started)
        await assert_no_message_frames(ivan_ws)
        await assert_no_message_frames(eve_ws, 0.1)


async def test_2_5_2_messages_of_other_rooms_do_not_arrive(app: FastAPI, make_client: ClientFactory) -> None:
    """2.5.2: a member of room A gets no frame for a message in room B they are not in."""
    alice, bob = await people(make_client, "alice", "bob")
    room_a = await create_room(alice, "room-a")
    room_b = await create_room(alice, "room-b")
    await joined(bob, room_a["id"])

    async with open_ws(app, bob.http) as bob_ws:
        await read_ready(bob_ws)
        await send(alice, room_b["id"], "only for room b")
        await assert_no_message_frames(bob_ws)


async def test_2_5_2_refused_requests_send_no_frames(app: FastAPI, make_client: ClientFactory) -> None:
    """2.5.2 / 2.5.4 / 2.5.5 forbidden cases: a rejected send (422, 403), edit (not_author) or delete
    (not_author) changes nothing, so no member gets a frame."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    eve = (await people(make_client, "eve"))[0]
    message = await send(alice, room["id"], "original")

    async with open_ws(app, alice.http) as alice_ws, open_ws(app, bob.http) as bob_ws:
        await ready_all(alice_ws, bob_ws)
        expect(await post_message(bob, room["id"], "   "), 422)
        expect(await post_message(bob, room["id"], "a" * 3073), 422)
        expect(await post_message(eve, room["id"], "intruder"), 403, "not_a_member")
        expect(await edit_message(carol, room["id"], message["id"], "hijack"), 403, "not_author")
        expect(await delete_message(carol, room["id"], message["id"]), 403, "not_author")
        await assert_no_message_frames(alice_ws)
        await assert_no_message_frames(bob_ws, 0.1)


# --- 2.5.4 message_updated -----------------------------------------------------------------------


async def test_2_5_4_and_3_2_message_updated_reaches_members(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.4: an edit sends message_updated (the edited Message, `edited_at` set) to every member's tabs,
    the editor's included, within 3 s; an outsider gets nothing."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    eve = (await people(make_client, "eve"))[0]
    message = await send(bob, room["id"], "teh")

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_ws, bob_ws, eve_ws)
        started = now()
        edited: Frame = expect(await edit_message(bob, room["id"], message["id"], "the"), 200)
        assert edited["edited_at"] is not None
        for ws in (alice_ws, bob_ws):
            frame = await expect_message_frame(ws, "message_updated", edited, started)
            assert frame["message"]["text"] == "the"
        await assert_no_message_frames(eve_ws)


# --- 2.5.5 message_deleted -----------------------------------------------------------------------


async def test_2_5_5_and_3_2_message_deleted_reaches_members(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.5: deleting (by the author, and by an admin) sends exactly {type, room_id, message_id} to every
    member's tabs, the author's and the actor's included, within 3 s; an outsider gets nothing."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    eve = (await people(make_client, "eve"))[0]
    expect(await make_admin(alice, room["id"], carol.id), 204)
    own = await send(bob, room["id"], "deleted by me")
    moderated = await send(bob, room["id"], "deleted by an admin")

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws, eve_ws)
        started = now()
        expect(await delete_message(bob, room["id"], own["id"]), 204)
        for ws in (alice_ws, bob_ws, carol_ws):
            await expect_deleted_frame(ws, room["id"], own["id"], started)

        started = now()
        expect(await delete_message(carol, room["id"], moderated["id"]), 204)
        for ws in (alice_ws, bob_ws, carol_ws):
            await expect_deleted_frame(ws, room["id"], moderated["id"], started)
        await assert_no_message_frames(eve_ws)


# --- 2.4.8 no data after losing membership ------------------------------------------------------


async def test_2_4_8_former_members_get_no_message_frames(app: FastAPI, make_client: ClientFactory) -> None:
    """2.4.8: users who were removed, banned or left before a message was sent get no frame about it
    (created, updated or deleted), even with their sockets open; remaining members do."""
    room, (alice, bob, carol, dave) = await room_with(make_client, "alice", "bob", "carol", "dave")
    early = await send(alice, room["id"], "sent while everyone was a member")

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
        open_ws(app, dave.http) as dave_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws, dave_ws)
        expect(await remove_member(alice, room["id"], bob.id), 204)
        expect(await ban(alice, room["id"], carol.id), 204)
        expect(await leave(dave, room["id"]), 204)

        started = now()
        message = await send(alice, room["id"], "after they left")
        await expect_message_frame(alice_ws, "message_created", message, started)
        edited: Frame = expect(await edit_message(alice, room["id"], message["id"], "edited"), 200)
        await expect_message_frame(alice_ws, "message_updated", edited, now())
        expect(await delete_message(alice, room["id"], early["id"]), 204)
        await expect_deleted_frame(alice_ws, room["id"], early["id"], now())

        for ws in (bob_ws, carol_ws, dave_ws):
            await assert_no_message_frames(ws, 0.3)


async def test_2_4_5_new_member_gets_frames_after_joining(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: frames go to whoever is a member at that moment: a user gets nothing before joining and
    gets frames from the moment they join (same socket)."""
    room, (alice,) = await room_with(make_client, "alice")
    bob = (await people(make_client, "bob"))[0]

    async with open_ws(app, bob.http) as bob_ws:
        await read_ready(bob_ws)
        await send(alice, room["id"], "before bob joined")
        await assert_no_message_frames(bob_ws)

        await joined(bob, room["id"])
        started = now()
        message = await send(alice, room["id"], "after bob joined")
        await expect_message_frame(bob_ws, "message_created", message, started)


# --- 2.5.6 offline delivery ----------------------------------------------------------------------


async def test_2_5_6_messages_sent_while_offline_are_in_history_on_return(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.6: messages sent while a member had no open tab are persisted; when the member opens the app
    again (new socket, ready), the newest history page has them all, in order, with edits applied and
    deletions gone."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")

    async with open_ws(app, carol.http) as carol_ws:  # carol was online once, then closes her only tab
        await read_ready(carol_ws)
        await carol_ws.close()

    async with open_ws(app, alice.http) as alice_ws:
        await read_ready(alice_ws)
        first = await send(alice, room["id"], "while you were away")
        second = await send(bob, room["id"], "me too", reply_to_id=first["id"])
        gone = await send(alice, room["id"], "oops")
        expect(await delete_message(alice, room["id"], gone["id"]), 204)
        third: Frame = expect(
            await edit_message(alice, room["id"], (await send(alice, room["id"], "draft"))["id"], "final"),
            200,
        )

    async with open_ws(app, carol.http) as carol_ws:
        await read_ready(carol_ws)
        page = await history(carol, room["id"])
        assert page["items"] == [first, second, third]
        assert page["has_more"] is False
        assert page["items"][1]["reply_to"] == {
            "id": first["id"],
            "author": alice.ref,
            "text": first["text"],
            "attachment_name": None,
        }
        assert page["items"][2]["text"] == "final"


async def test_2_5_6_member_who_never_connected_sees_history(make_client: ClientFactory) -> None:
    """2.5.6: a member with no socket at all gets no frames but reads everything over HTTP."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    sent = [await send(alice, room["id"], f"m{i}") for i in range(3)]
    assert await history_items(bob, room["id"]) == sent
