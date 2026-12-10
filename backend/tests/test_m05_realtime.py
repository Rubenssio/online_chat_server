"""M05 acceptance tests: WebSocket frames for contacts and personal dialogs.

Requirements: 2.3.2-2.3.5 (both users learn about requests, friendships and bans at once), 2.5.1 / 2.5.2 /
2.5.4 / 2.5.5 (both dialog participants see new, edited and deleted personal messages live, and nobody
else does), 3.2 (a message reaches its recipient within 3 seconds).
Contract: docs/api.md, "M05 Contacts and personal dialogs" -> "WebSocket frames (server -> client)".

- `{"type": "contacts_changed"}` goes to both users of a pair after any change to their requests,
  friendship or bans. It carries no data.
- Dialog frames are the M04 frames plus `peer_id`, the other participant from the recipient's point of
  view, sent to every open socket of both participants (the author's own tabs included).
- Room frames keep the exact M04 shape (no `peer_id`).
Presence frames also arrive on these sockets; the helpers skip frames of other types.
"""

import asyncio
from typing import Any, cast

from fastapi import FastAPI
from httpx_ws import AsyncWebSocketSession

from tests.helpers import open_ws
from tests.test_m02_presence import LATENCY, collect, read_ready, wait_for
from tests.test_m03_realtime import ready_all
from tests.test_m03_rooms import ClientFactory, Json, expect, people
from tests.test_m04_messages import room_with, send
from tests.test_m04_realtime import (
    DELIVERY,
    QUIET,
    assert_no_message_frames,
    expect_deleted_frame,
    expect_message_frame,
    message_frames,
    now,
)
from tests.test_m05_contacts import (
    accept,
    assert_dm_shape,
    befriend,
    befriended,
    delete_dm,
    dm,
    drop_request,
    edit_dm,
    post_dm,
    request_friend,
    send_request,
    unfriend,
    user_ban,
    user_unban,
)

Frame = dict[str, Any]
CONTACTS_CHANGED: Frame = {"type": "contacts_changed"}
DRAIN = 0.2  # after an expected hint, swallow duplicates so the next step starts clean


# --- helpers -------------------------------------------------------------------------------------


def is_contacts_changed(frame: Frame) -> bool:
    return frame.get("type") == "contacts_changed"


async def expect_contacts_changed(*sockets: AsyncWebSocketSession) -> None:
    """Each socket gets exactly `{"type": "contacts_changed"}` within 2 s (3.2); further copies of the
    hint that follow at once are drained."""
    for ws in sockets:
        frame = await wait_for(ws, is_contacts_changed, LATENCY, "contacts_changed")
        assert frame == CONTACTS_CHANGED, frame
    for ws in sockets:
        await collect(ws, DRAIN)


async def assert_no_contacts_changed(*sockets: AsyncWebSocketSession, within: float = QUIET) -> None:
    """No contacts_changed arrives: the first socket is watched for `within` seconds; by then any frame for
    the others has arrived too, so they are only drained briefly."""
    for index, ws in enumerate(sockets):
        frames = [f for f in await collect(ws, within if index == 0 else 0.05) if is_contacts_changed(f)]
        assert frames == [], f"unexpected contacts_changed: {frames}"


async def expect_dm_frame(
    ws: AsyncWebSocketSession, frame_type: str, message: Json, peer_id: int, started: float
) -> None:
    """Wait for `frame_type` about `message["id"]`; it is exactly {type, message, peer_id}, the message
    equals the HTTP answer, and it arrived within 3 s (3.2) of `started`."""

    def match(frame: Frame) -> bool:
        body: Any = frame.get("message")
        if frame.get("type") != frame_type or not isinstance(body, dict):
            return False
        return cast(Frame, body).get("id") == message["id"]

    frame = await wait_for(ws, match, DELIVERY, f"{frame_type} for dialog message {message['id']}")
    elapsed = now() - started
    assert elapsed < DELIVERY, f"{frame_type} took {elapsed:.2f} s"
    assert set(frame) == {"type", "message", "peer_id"}, frame
    assert_dm_shape(frame["message"])
    assert frame["message"] == message
    assert frame["peer_id"] == peer_id, f"peer_id {frame['peer_id']}, expected {peer_id}"


async def expect_dm_deleted(ws: AsyncWebSocketSession, message_id: int, peer_id: int, started: float) -> None:
    expected: Frame = {
        "type": "message_deleted",
        "room_id": None,
        "peer_id": peer_id,
        "message_id": message_id,
    }

    def match(frame: Frame) -> bool:
        return frame.get("type") == "message_deleted" and frame.get("message_id") == message_id

    frame = await wait_for(ws, match, DELIVERY, f"message_deleted for dialog message {message_id}")
    assert now() - started < DELIVERY
    assert frame == expected, frame


# --- contacts_changed ----------------------------------------------------------------------------


async def test_2_3_2_request_sends_contacts_changed_to_both_users(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.3.2: sending a request notifies both users (every tab of the sender included); a third user gets
    nothing."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    async with (
        open_ws(app, alice.http) as alice_tab1,
        open_ws(app, alice.http) as alice_tab2,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_tab1, alice_tab2, bob_ws, carol_ws)
        await request_friend(alice, bob, "hi")
        await expect_contacts_changed(alice_tab1, alice_tab2, bob_ws)
        await assert_no_contacts_changed(carol_ws)


async def test_2_3_3_accept_decline_cancel_send_contacts_changed(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.3.3: accepting, declining and cancelling a request each notify both users."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws)
        await request_friend(alice, bob)
        await expect_contacts_changed(alice_ws, bob_ws)

        expect(await accept(bob, alice.id), 204)
        await expect_contacts_changed(alice_ws, bob_ws)

        await request_friend(carol, alice)
        await expect_contacts_changed(alice_ws, carol_ws)
        expect(await drop_request(alice, carol.id), 204)  # decline
        await expect_contacts_changed(alice_ws, carol_ws)

        await request_friend(carol, alice)
        await expect_contacts_changed(alice_ws, carol_ws)
        expect(await drop_request(carol, alice.id), 204)  # cancel
        await expect_contacts_changed(alice_ws, carol_ws)
        await assert_no_contacts_changed(bob_ws)


async def test_2_3_2_crossing_request_sends_contacts_changed(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """Contract: a request that makes the pair friends at once (both asked) notifies both users."""
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(bob, alice)
    async with open_ws(app, alice.http) as alice_ws, open_ws(app, bob.http) as bob_ws:
        await ready_all(alice_ws, bob_ws)
        assert expect(await send_request(alice, "bob"), 201) == {"status": "friends"}
        await expect_contacts_changed(alice_ws, bob_ws)


async def test_2_3_4_unfriend_sends_contacts_changed(app: FastAPI, make_client: ClientFactory) -> None:
    """2.3.4: removing a friend notifies both users; the other friend gets nothing."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws)
        expect(await unfriend(bob, alice.id), 204)
        await expect_contacts_changed(alice_ws, bob_ws)
        await assert_no_contacts_changed(carol_ws)


async def test_2_3_5_ban_and_unban_send_contacts_changed(app: FastAPI, make_client: ClientFactory) -> None:
    """2.3.5: a ban and an unban each notify both users (the banned user's dialog state changes, the
    banner's ban list changes), also between strangers."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    await befriend(alice, bob)
    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws)
        expect(await user_ban(alice, bob.id), 204)
        await expect_contacts_changed(alice_ws, bob_ws)
        expect(await user_unban(alice, bob.id), 204)
        await expect_contacts_changed(alice_ws, bob_ws)

        expect(await user_ban(carol, alice.id), 204)  # strangers
        await expect_contacts_changed(alice_ws, carol_ws)
        await assert_no_contacts_changed(bob_ws)


async def test_2_3_refused_contact_requests_send_nothing(app: FastAPI, make_client: ClientFactory) -> None:
    """Forbidden cases change nothing, so nobody gets contacts_changed: unknown user, oneself, blocked,
    already friends, missing request, not a friend, unknown ban, 422."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    await befriend(alice, bob)
    expect(await user_ban(carol, alice.id), 204)
    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws)
        expect(await send_request(alice, "nobody"), 404, "user_not_found")
        expect(await send_request(alice, "alice"), 409, "cannot_target_self")
        expect(await send_request(alice, "carol"), 403, "blocked")
        expect(await send_request(alice, "bob"), 409, "already_friends")
        expect(await send_request(alice, "bob", "x" * 501), 422)
        expect(await accept(alice, carol.id), 404, "request_not_found")
        expect(await drop_request(alice, carol.id), 404, "request_not_found")
        expect(await unfriend(alice, carol.id), 404, "friend_not_found")
        expect(await user_ban(alice, alice.id), 409, "cannot_target_self")
        expect(await user_unban(alice, carol.id), 404, "ban_not_found")
        await assert_no_contacts_changed(alice_ws, bob_ws, carol_ws)


# --- dialog message frames -----------------------------------------------------------------------


async def test_2_5_1_and_3_2_dialog_message_reaches_both_participants_with_peer_id(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.1 / 3.2: a personal message reaches every tab of both participants within 3 s, the sender's own
    tabs included; peer_id is the other participant from each recipient's point of view. Carol (friends
    with both, in a room with both) and eve (a stranger) get nothing."""
    _room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    await befriend(alice, bob)
    await befriend(alice, carol)
    await befriend(bob, carol)
    (eve,) = await people(make_client, "eve")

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
        message = await dm(alice, bob, "Hi Bob 👋\nsecond line")
        for ws in (alice_tab1, alice_tab2):
            await expect_dm_frame(ws, "message_created", message, bob.id, started)
        for ws in (bob_tab1, bob_tab2):
            await expect_dm_frame(ws, "message_created", message, alice.id, started)
        await assert_no_message_frames(carol_ws)
        await assert_no_message_frames(eve_ws, 0.1)


async def test_2_5_3_dialog_reply_frame_carries_quote(app: FastAPI, make_client: ClientFactory) -> None:
    """2.5.3: a reply's message_created frame carries the same reply_to quote as the HTTP answer."""
    alice, bob = await befriended(make_client, "alice", "bob")
    original = await dm(alice, bob, "question")
    async with open_ws(app, alice.http) as alice_ws:
        await read_ready(alice_ws)
        started = now()
        reply = await dm(bob, alice, "answer", reply_to_id=original["id"])
        await expect_dm_frame(alice_ws, "message_created", reply, bob.id, started)
        assert reply["reply_to"] == {
            "id": original["id"],
            "author": alice.ref,
            "text": "question",
            "attachment_name": None,
        }


async def test_2_5_4_dialog_edit_reaches_both_with_peer_id(app: FastAPI, make_client: ClientFactory) -> None:
    """2.5.4: an edit sends message_updated (edited Message) with per-recipient peer_id to both
    participants, and to nobody else."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    message = await dm(bob, alice, "teh")
    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws)
        started = now()
        edited: Json = expect(await edit_dm(bob, alice.id, message["id"], "the"), 200)
        assert edited["edited_at"] is not None
        await expect_dm_frame(alice_ws, "message_updated", edited, bob.id, started)
        await expect_dm_frame(bob_ws, "message_updated", edited, alice.id, started)
        await assert_no_message_frames(carol_ws)


async def test_2_5_5_dialog_delete_reaches_both_with_peer_id(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.5: a deletion sends exactly {type, room_id: null, peer_id, message_id} to both participants,
    with per-recipient peer_id, and to nobody else."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    message = await dm(alice, bob, "oops")
    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws)
        started = now()
        expect(await delete_dm(alice, bob.id, message["id"]), 204)
        await expect_dm_deleted(alice_ws, message["id"], bob.id, started)
        await expect_dm_deleted(bob_ws, message["id"], alice.id, started)
        await assert_no_message_frames(carol_ws)


async def test_2_5_1_frames_of_one_dialog_do_not_reach_another(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.1: bob gets no frame for alice's messages to carol, and carol none for alice's to bob."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws)
        started = now()
        to_carol = await dm(alice, carol, "for carol")
        await expect_dm_frame(carol_ws, "message_created", to_carol, alice.id, started)
        await expect_dm_frame(alice_ws, "message_created", to_carol, carol.id, started)
        await assert_no_message_frames(bob_ws)

        started = now()
        to_bob = await dm(alice, bob, "for bob")
        await expect_dm_frame(bob_ws, "message_created", to_bob, alice.id, started)
        await expect_dm_frame(alice_ws, "message_created", to_bob, bob.id, started)
        await assert_no_message_frames(carol_ws, 0.1)


async def test_2_3_6_refused_dialog_writes_send_no_frames(app: FastAPI, make_client: ClientFactory) -> None:
    """2.3.5 / 2.3.6 forbidden cases: refused sends, edits and deletes (not_friends, blocked, not_author,
    422) change nothing, so neither participant gets a message frame."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    to_bob = await dm(alice, bob, "hi bob")
    to_carol = await dm(alice, carol, "hi carol")
    expect(await unfriend(alice, carol.id), 204)
    expect(await user_ban(bob, alice.id), 204)
    await befriend(bob, carol)
    from_bob = await dm(bob, carol, "bob to carol")

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws)
        expect(await post_dm(alice, bob.id, "x"), 403, "blocked")
        expect(await edit_dm(alice, bob.id, to_bob["id"], "x"), 403, "blocked")
        expect(await post_dm(alice, carol.id, "x"), 403, "not_friends")
        expect(await delete_dm(alice, carol.id, to_carol["id"]), 403, "not_friends")
        expect(await edit_dm(carol, bob.id, from_bob["id"], "x"), 403, "not_author")
        expect(await delete_dm(carol, bob.id, from_bob["id"]), 403, "not_author")
        expect(await post_dm(carol, bob.id, "   "), 422)
        for ws in (alice_ws, bob_ws, carol_ws):
            await assert_no_message_frames(ws, 0.2)


async def test_2_3_5_ban_stops_dialog_frames(app: FastAPI, make_client: ClientFactory) -> None:
    """2.3.5: once banned, the banned user cannot reach the banner: their attempt is refused and the
    banner's socket gets no message frame."""
    alice, bob = await befriended(make_client, "alice", "bob")
    async with open_ws(app, alice.http) as alice_ws, open_ws(app, bob.http) as bob_ws:
        await ready_all(alice_ws, bob_ws)
        started = now()
        before = await dm(bob, alice, "before the ban")
        await expect_dm_frame(alice_ws, "message_created", before, bob.id, started)
        expect(await user_ban(alice, bob.id), 204)
        expect(await post_dm(bob, alice.id, "after the ban"), 403, "blocked")
        await assert_no_message_frames(alice_ws)


async def test_2_5_6_dialog_message_to_offline_user_is_in_history_on_return(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.6: a message sent while the recipient had no open tab is persisted; after they connect again
    the history has it (frames sent while offline are not replayed)."""
    alice, bob = await befriended(make_client, "alice", "bob")
    async with open_ws(app, alice.http) as alice_ws:
        await read_ready(alice_ws)
        message = await dm(alice, bob, "while you were away")
    async with open_ws(app, bob.http) as bob_ws:
        await read_ready(bob_ws)
        assert await message_frames(bob_ws, 0.2) == []
        page: Json = expect(await bob.http.get(f"/api/dialogs/{alice.id}/messages"), 200)
        assert page["items"] == [message]


# --- room frames unchanged -----------------------------------------------------------------------


async def test_2_5_1_room_frames_keep_their_shape(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: room message frames are unchanged by M05 (no peer_id): message_created and
    message_updated are exactly {type, message}, message_deleted exactly {type, room_id, message_id},
    also between friends."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    async with open_ws(app, alice.http) as alice_ws, open_ws(app, bob.http) as bob_ws:
        await ready_all(alice_ws, bob_ws)
        started = now()
        message = await send(alice, room["id"], "room message")
        for ws in (alice_ws, bob_ws):
            await expect_message_frame(ws, "message_created", message, started)

        started = now()
        edited: Json = expect(
            await alice.http.patch(f"/api/rooms/{room['id']}/messages/{message['id']}", json={"text": "e"}),
            200,
        )
        for ws in (alice_ws, bob_ws):
            await expect_message_frame(ws, "message_updated", edited, started)

        started = now()
        expect(await alice.http.delete(f"/api/rooms/{room['id']}/messages/{message['id']}"), 204)
        for ws in (alice_ws, bob_ws):
            await expect_deleted_frame(ws, room["id"], message["id"], started)


async def test_2_5_1_room_and_dialog_frames_are_told_apart(app: FastAPI, make_client: ClientFactory) -> None:
    """2.5.1: on one socket, a room message arrives without peer_id and with its room_id, a dialog message
    with peer_id and room_id null."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    async with open_ws(app, bob.http) as bob_ws:
        await read_ready(bob_ws)
        in_room = await send(alice, room["id"], "room")
        in_dialog = await dm(alice, bob, "dialog")
        frames: list[Frame] = []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + DELIVERY
        while len(frames) < 2 and loop.time() < deadline:
            frames += await message_frames(bob_ws, 0.2)
        assert len(frames) == 2, frames
        room_frame = next(f for f in frames if f["message"] == in_room)
        dialog_frame = next(f for f in frames if f["message"] == in_dialog)
        assert room_frame == {"type": "message_created", "message": in_room}
        assert dialog_frame == {"type": "message_created", "message": in_dialog, "peer_id": alice.id}


async def test_2_3_contact_changes_do_not_send_room_or_message_frames(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """Contract: contacts_changed carries no data; contact changes produce no message frames."""
    alice, bob = await people(make_client, "alice", "bob")
    async with open_ws(app, alice.http) as alice_ws, open_ws(app, bob.http) as bob_ws:
        await ready_all(alice_ws, bob_ws)
        await befriend(alice, bob)
        expect(await user_ban(bob, alice.id), 204)
        for ws in (alice_ws, bob_ws):
            frames = await collect(ws, QUIET)
            hints = [f for f in frames if is_contacts_changed(f)]
            assert hints, frames
            assert all(f == CONTACTS_CHANGED for f in hints), hints
            assert not [f for f in frames if str(f.get("type", "")).startswith("message_")], frames
