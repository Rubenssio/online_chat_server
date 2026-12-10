"""M03 acceptance tests: WebSocket hints about rooms and invitations.

Requirements: 2.4.5 / 2.4.6 / 2.4.7 / 2.4.8 / 2.4.9 (clients learn about membership, role, ban, settings
and invitation changes), 2.4.8 (a user who lost access gets no further room hints), 3.2 delivery latency.
Contract: docs/api.md, "M03 Rooms" -> "WebSocket frames (server -> client)".

Frames are hints with no room data: `room_changed` goes to every member after the change,
`room_removed` to every user who lost membership, `invitations_changed` to a user whose invitations
changed. Presence frames from M02 also arrive on these sockets; the helpers ignore them.
"""

import asyncio
from typing import Any

from fastapi import FastAPI
from httpx_ws import AsyncWebSocketSession

from tests.helpers import open_ws
from tests.test_m02_presence import LATENCY, collect, next_frame, read_ready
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
    unban,
)

Frame = dict[str, Any]
ROOM_FRAME_TYPES = {"room_changed", "room_removed", "invitations_changed"}
INVITATIONS_CHANGED: Frame = {"type": "invitations_changed"}


def changed(room_id: int) -> Frame:
    return {"type": "room_changed", "room_id": room_id}


def removed(room_id: int, reason: str) -> Frame:
    return {"type": "room_removed", "room_id": room_id, "reason": reason}


async def room_frames(ws: AsyncWebSocketSession, within: float = LATENCY) -> list[Frame]:
    """Room/invitation frames that arrive on this socket within `within` seconds (others skipped)."""
    return [frame for frame in await collect(ws, within) if frame.get("type") in ROOM_FRAME_TYPES]


async def assert_gets(
    ws: AsyncWebSocketSession, *expected: Frame, not_: tuple[Frame, ...] = (), tail: float = 0.3
) -> None:
    """Every frame in `expected` arrives (3.2: within 2 s); none of `not_` arrives, also during a short
    `tail` after the last expected one."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + LATENCY
    frames: list[Frame] = []
    async with asyncio.timeout(LATENCY + 1):
        while any(frame not in frames for frame in expected) and (remaining := deadline - loop.time()) > 0:
            try:
                frame = await next_frame(ws, within=remaining)
            except TimeoutError:
                break
            if frame.get("type") in ROOM_FRAME_TYPES:
                frames.append(frame)
    for frame in expected:
        assert frame in frames, f"missing {frame} within {LATENCY} s; got {frames}"
    frames += await room_frames(ws, tail)
    for frame in not_:
        assert frame not in frames, f"unexpected {frame}; got {frames}"


async def assert_quiet(ws: AsyncWebSocketSession, within: float = 0.5) -> None:
    """No room or invitation frame at all (nothing leaks to an outsider)."""
    frames = await room_frames(ws, within)
    assert frames == [], f"unexpected room frames: {frames}"


async def ready_all(*sockets: AsyncWebSocketSession) -> None:
    for ws in sockets:
        await read_ready(ws)


# --- membership: join, leave ---------------------------------------------------------------------


async def test_2_4_5_join_sends_room_changed_to_members_only(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.4.5: when someone joins, every member (the joiner included) gets room_changed; an outsider gets
    nothing."""
    alice, bob, eve = await people(make_client, "alice", "bob", "eve")
    room = await create_room(alice, "lobby")

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_ws, bob_ws, eve_ws)
        await joined(bob, room["id"])
        await assert_gets(alice_ws, changed(room["id"]))
        await assert_gets(bob_ws, changed(room["id"]))
        await assert_quiet(eve_ws)


async def test_2_4_5_leave_sends_room_removed_to_all_leaver_tabs(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.4.5: the leaver's tabs get room_removed (left) and no room_changed; remaining members get
    room_changed; an outsider gets nothing."""
    alice, bob, eve = await people(make_client, "alice", "bob", "eve")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_tab1,
        open_ws(app, bob.http) as bob_tab2,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_ws, bob_tab1, bob_tab2, eve_ws)
        expect(await leave(bob, room["id"]), 204)
        for tab in (bob_tab1, bob_tab2):
            await assert_gets(tab, removed(room["id"], "left"), not_=(changed(room["id"]),))
        await assert_gets(alice_ws, changed(room["id"]), not_=(removed(room["id"], "left"),))
        await assert_quiet(eve_ws)


async def test_2_4_5_owner_cannot_leave_sends_nothing(app: FastAPI, make_client: ClientFactory) -> None:
    """2.4.5 forbidden case: a refused leave (owner) changes nothing, so no frame is sent."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])

    async with open_ws(app, alice.http) as alice_ws, open_ws(app, bob.http) as bob_ws:
        await ready_all(alice_ws, bob_ws)
        expect(await leave(alice, room["id"]), 409, "owner_cannot_leave")
        await assert_quiet(alice_ws)
        await assert_quiet(bob_ws)


# --- 2.4.8 removal and bans ----------------------------------------------------------------------


async def test_2_4_8_removed_member_gets_room_removed_banned(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.4.8: a removed member gets room_removed (banned) and no room_changed; the remaining members get
    room_changed; an outsider gets nothing."""
    alice, bob, carol, eve = await people(make_client, "alice", "bob", "carol", "eve")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    await joined(carol, room["id"])

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws, eve_ws)
        expect(await remove_member(alice, room["id"], bob.id), 204)
        await assert_gets(bob_ws, removed(room["id"], "banned"), not_=(changed(room["id"]),))
        await assert_gets(alice_ws, changed(room["id"]))
        await assert_gets(carol_ws, changed(room["id"]), not_=(removed(room["id"], "banned"),))
        await assert_quiet(eve_ws)


async def test_2_4_8_banned_member_gets_room_removed_banned(app: FastAPI, make_client: ClientFactory) -> None:
    """2.4.8: banning a member through the ban list sends them room_removed (banned); members get
    room_changed."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    await joined(carol, room["id"])

    async with open_ws(app, bob.http) as bob_ws, open_ws(app, carol.http) as carol_ws:
        await ready_all(bob_ws, carol_ws)
        expect(await ban(alice, room["id"], bob.id), 204)
        await assert_gets(bob_ws, removed(room["id"], "banned"), not_=(changed(room["id"]),))
        await assert_gets(carol_ws, changed(room["id"]))


async def test_2_4_8_ban_and_unban_of_non_member(app: FastAPI, make_client: ClientFactory) -> None:
    """2.4.7 / 2.4.8: the ban list is part of the room, so members get room_changed on ban and unban; the
    banned non-member lost no membership and gets no room frame."""
    alice, bob, eve = await people(make_client, "alice", "bob", "eve")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])

    async with open_ws(app, bob.http) as bob_ws, open_ws(app, eve.http) as eve_ws:
        await ready_all(bob_ws, eve_ws)
        expect(await ban(alice, room["id"], eve.id), 204)
        await assert_gets(bob_ws, changed(room["id"]))
        await assert_quiet(eve_ws)

        expect(await unban(alice, room["id"], eve.id), 204)
        await assert_gets(bob_ws, changed(room["id"]))
        await assert_quiet(eve_ws)


async def test_2_4_8_user_who_lost_access_gets_no_more_hints(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.4.8: after losing access, a user gets no further frames about the room (no leak)."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    await joined(carol, room["id"])
    expect(await remove_member(alice, room["id"], bob.id), 204)

    async with open_ws(app, bob.http) as bob_ws, open_ws(app, carol.http) as carol_ws:
        await ready_all(bob_ws, carol_ws)
        expect(await alice.http.patch(f"/api/rooms/{room['id']}", json={"description": "new"}), 200)
        expect(await make_admin(alice, room["id"], carol.id), 204)
        await assert_gets(carol_ws, changed(room["id"]))
        await assert_quiet(bob_ws)


# --- 2.4.7 settings and roles --------------------------------------------------------------------


async def test_2_4_7_settings_and_role_changes_reach_members(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.4.7: editing the room and changing admins send room_changed to every member; an invitee who is
    not a member and an outsider get no room_changed."""
    alice, bob, carol, eve = await people(make_client, "alice", "bob", "carol", "eve")
    room = await create_room(alice, "core", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])
    expect(await invite(alice, room["id"], "carol"), 204)  # carol stays only invited

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws, eve_ws)
        expect(await alice.http.patch(f"/api/rooms/{room['id']}", json={"name": "core-2"}), 200)
        await assert_gets(alice_ws, changed(room["id"]))
        await assert_gets(bob_ws, changed(room["id"]))

        expect(await make_admin(alice, room["id"], bob.id), 204)
        await assert_gets(alice_ws, changed(room["id"]))
        await assert_gets(bob_ws, changed(room["id"]))

        frames = await room_frames(carol_ws, 0.5)
        assert changed(room["id"]) not in frames, frames
        await assert_quiet(eve_ws)


# --- 2.4.6 deletion ------------------------------------------------------------------------------


async def test_2_4_6_deletion_sends_room_removed_deleted(app: FastAPI, make_client: ClientFactory) -> None:
    """2.4.6: deleting a room sends room_removed (deleted) to every member, the owner's tabs included;
    a pending invitee gets invitations_changed; an outsider gets nothing."""
    alice, bob, carol, eve = await people(make_client, "alice", "bob", "carol", "eve")
    room = await create_room(alice, "core", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])
    expect(await invite(alice, room["id"], "carol"), 204)

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws, eve_ws)
        expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 204)
        for ws in (alice_ws, bob_ws):
            await assert_gets(ws, removed(room["id"], "deleted"), not_=(changed(room["id"]),))
        await assert_gets(carol_ws, INVITATIONS_CHANGED, not_=(removed(room["id"], "deleted"),))
        await assert_quiet(eve_ws)


# --- 2.4.9 invitations ---------------------------------------------------------------------------


async def test_2_4_9_invite_and_decline_send_invitations_changed(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.4.9: the invitee gets invitations_changed when invited and when they decline; others get no
    invitations_changed."""
    alice, carol, eve = await people(make_client, "alice", "carol", "eve")
    room = await create_room(alice, "core", visibility="private")

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, carol.http) as carol_ws,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_ws, carol_ws, eve_ws)
        expect(await invite(alice, room["id"], "carol"), 204)
        await assert_gets(carol_ws, INVITATIONS_CHANGED)
        await assert_quiet(eve_ws)

        expect(await carol.http.delete(f"/api/invitations/{room['id']}"), 204)
        await assert_gets(carol_ws, INVITATIONS_CHANGED)
        assert INVITATIONS_CHANGED not in await room_frames(alice_ws, 0.5)


async def test_2_4_9_joining_by_invitation_sends_both_hints(app: FastAPI, make_client: ClientFactory) -> None:
    """2.4.9: accepting (join) removes the invitation and adds a member: the joiner gets
    invitations_changed and room_changed; the owner gets room_changed."""
    alice, carol = await people(make_client, "alice", "carol")
    room = await create_room(alice, "core", visibility="private")
    expect(await invite(alice, room["id"], "carol"), 204)

    async with open_ws(app, alice.http) as alice_ws, open_ws(app, carol.http) as carol_ws:
        await ready_all(alice_ws, carol_ws)
        await joined(carol, room["id"])
        await assert_gets(carol_ws, INVITATIONS_CHANGED, changed(room["id"]))
        await assert_gets(alice_ws, changed(room["id"]))


async def test_2_4_8_banning_invitee_sends_invitations_changed(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.4.8 / 2.4.9: banning a user with a pending invitation deletes it; they get invitations_changed
    but no room_removed (they were not a member)."""
    alice, carol = await people(make_client, "alice", "carol")
    room = await create_room(alice, "core", visibility="private")
    expect(await invite(alice, room["id"], "carol"), 204)

    async with open_ws(app, carol.http) as carol_ws:
        await read_ready(carol_ws)
        expect(await ban(alice, room["id"], carol.id), 204)
        await assert_gets(
            carol_ws, INVITATIONS_CHANGED, not_=(removed(room["id"], "banned"), changed(room["id"]))
        )


async def test_2_4_9_frames_carry_no_room_data(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: frames are hints only, exactly the documented fields (no names, members or text)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core", "secret description", visibility="private")

    async with open_ws(app, bob.http) as bob_ws:
        await read_ready(bob_ws)
        expect(await invite(alice, room["id"], "bob"), 204)
        await joined(bob, room["id"])
        expect(await leave(bob, room["id"]), 204)
        frames = await room_frames(bob_ws)
        allowed = [INVITATIONS_CHANGED, changed(room["id"]), removed(room["id"], "left")]
        assert frames, "no frames at all"
        for frame in frames:
            assert frame in allowed, f"frame with unexpected content: {frame}"
