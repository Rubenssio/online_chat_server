"""M03 acceptance tests: private rooms and invitations.

Requirements: 2.4.4 private rooms (not in the catalog, join only by invitation), 2.4.9 room invitations,
2.4.8 (a banned user cannot hold an invitation), 3.6 consistency of membership and bans.
Contract: docs/api.md, "M03 Rooms" (POST /rooms/{id}/invitations, GET /invitations,
DELETE /invitations/{room_id}, POST /rooms/{id}/join).
"""

from tests.test_m03_rooms import (
    INVITATION_KEYS,
    ClientFactory,
    ban,
    catalog_names,
    create_room,
    expect,
    get_room,
    invitation_list,
    invite,
    is_iso_datetime,
    join,
    joined,
    leave,
    member_count,
    my_room_ids,
    people,
    roles,
    unban,
)

# --- 2.4.4 private rooms are invisible -----------------------------------------------------------


async def test_2_4_4_private_room_hidden_from_non_members(make_client: ClientFactory) -> None:
    """2.4.4: a private room is not in the catalog (not even when searched by exact name), and for a
    non-member it does not exist: view and join -> 404 room_not_found."""
    alice, eve = await people(make_client, "alice", "eve")
    room = await create_room(alice, "core-team", "secret plans", visibility="private")

    assert await catalog_names(eve) == []
    assert await catalog_names(eve, q="core-team") == []
    assert await catalog_names(eve, q="secret") == []
    expect(await get_room(eve, room["id"]), 404, "room_not_found")
    expect(await join(eve, room["id"]), 404, "room_not_found")
    assert await my_room_ids(eve) == []
    assert await member_count(alice, room["id"]) == 1


async def test_2_4_4_private_room_visible_to_members(make_client: ClientFactory) -> None:
    """2.4.4: members of a private room see it (view, my rooms) but still not in the catalog."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])

    seen = expect(await get_room(bob, room["id"]), 200)
    assert seen["visibility"] == "private"
    assert seen["my_role"] == "member"
    assert seen["member_count"] == 2
    assert await my_room_ids(bob) == [room["id"]]
    assert await catalog_names(bob) == []


# --- 2.4.9 invitation flow -----------------------------------------------------------------------


async def test_2_4_9_owner_invites_by_username_and_invitee_joins(make_client: ClientFactory) -> None:
    """2.4.9 / 2.4.4: a member invites by username (case-insensitively); the invitee sees the invitation
    with room name/description and inviter; joining accepts it and uses it up."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", "inner circle", visibility="private")

    expect(await invite(alice, room["id"], "BOB"), 204)
    invitations = await invitation_list(bob)
    assert len(invitations) == 1
    invitation = invitations[0]
    assert set(invitation) == INVITATION_KEYS
    assert invitation["room"] == {"id": room["id"], "name": "core-team", "description": "inner circle"}
    assert invitation["invited_by"] == alice.ref
    assert is_iso_datetime(invitation["created_at"])
    assert await invitation_list(alice) == []

    seen = await joined(bob, room["id"])
    assert seen["my_role"] == "member"
    assert seen["member_count"] == 2
    assert await invitation_list(bob) == []
    assert await roles(alice, room["id"]) == {"alice": "owner", "bob": "member"}


async def test_2_4_9_invitation_is_used_up_by_joining(make_client: ClientFactory) -> None:
    """2.4.4 / contract: the invitation is used up on join; after leaving, the private room needs a new
    invitation."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])
    expect(await leave(bob, room["id"]), 204)

    expect(await join(bob, room["id"]), 404, "room_not_found")
    expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])


async def test_2_4_9_any_member_may_invite(make_client: ClientFactory) -> None:
    """2.4.9 / contract: inviting is a member action, not admin-only."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])

    expect(await invite(bob, room["id"], "carol"), 204)
    assert [i["invited_by"] for i in await invitation_list(carol)] == [bob.ref]
    assert (await joined(carol, room["id"]))["member_count"] == 3


async def test_2_4_9_non_member_cannot_invite(make_client: ClientFactory) -> None:
    """2.4.9 forbidden case: a non-member cannot invite to a private room (it does not exist for them),
    not even themself or someone they hold an invitation from."""
    alice, bob, eve = await people(make_client, "alice", "bob", "eve")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(eve, room["id"], "bob"), 404, "room_not_found")
    expect(await invite(eve, room["id"], "eve"), 404, "room_not_found")
    assert await invitation_list(bob) == []
    assert await invitation_list(eve) == []

    expect(await invite(alice, room["id"], "bob"), 204)
    expect(await invite(bob, room["id"], "eve"), 404, "room_not_found")  # invited, not yet a member
    assert await invitation_list(eve) == []


async def test_2_4_9_invitations_only_for_private_rooms(make_client: ClientFactory) -> None:
    """2.4.9 / contract: inviting to a public room -> 409 room_not_private (anyone may join it)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    expect(await invite(alice, room["id"], "bob"), 409, "room_not_private")
    assert await invitation_list(bob) == []


async def test_2_4_9_invite_errors(make_client: ClientFactory) -> None:
    """Contract: unknown username -> 404 user_not_found; a member (the owner or oneself included) ->
    409 already_member; a body without username -> 422."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])

    expect(await invite(alice, room["id"], "nobody"), 404, "user_not_found")
    expect(await invite(alice, room["id"], "bob"), 409, "already_member")
    expect(await invite(alice, room["id"], "Bob"), 409, "already_member")
    expect(await invite(bob, room["id"], "alice"), 409, "already_member")
    expect(await invite(alice, room["id"], "alice"), 409, "already_member")
    expect(await alice.http.post(f"/api/rooms/{room['id']}/invitations", json={}), 422)


async def test_2_4_9_cannot_invite_banned_user(make_client: ClientFactory) -> None:
    """2.4.8 / contract: a banned user cannot hold an invitation -> 409 user_banned; after unban they can
    be invited again and join (not re-added automatically)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await ban(alice, room["id"], bob.id), 204)

    expect(await invite(alice, room["id"], "bob"), 409, "user_banned")
    assert await invitation_list(bob) == []
    expect(await join(bob, room["id"]), 404, "room_not_found")

    expect(await unban(alice, room["id"], bob.id), 204)
    assert await my_room_ids(bob) == []
    expect(await join(bob, room["id"]), 404, "room_not_found")
    expect(await invite(alice, room["id"], "bob"), 204)
    assert (await joined(bob, room["id"]))["my_role"] == "member"


async def test_2_4_8_ban_deletes_pending_invitation(make_client: ClientFactory) -> None:
    """2.4.8 / contract: banning a user deletes their pending invitation, so they cannot join."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    expect(await ban(alice, room["id"], bob.id), 204)

    assert await invitation_list(bob) == []
    expect(await join(bob, room["id"]), 404, "room_not_found")
    expect(await unban(alice, room["id"], bob.id), 204)
    expect(await join(bob, room["id"]), 404, "room_not_found")  # the invitation does not come back


async def test_2_4_9_reinviting_is_a_no_op(make_client: ClientFactory) -> None:
    """Contract: inviting an already-invited user -> 204 and still one invitation."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(alice, room["id"], "carol"), 204)
    expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])

    expect(await invite(alice, room["id"], "carol"), 204)
    expect(await invite(bob, room["id"], "carol"), 204)
    invitations = await invitation_list(carol)
    assert len(invitations) == 1
    assert invitations[0]["room"]["id"] == room["id"]


async def test_2_4_9_invitation_list_newest_first(make_client: ClientFactory) -> None:
    """Contract: GET /invitations lists the caller's pending invitations, newest first."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    first = await create_room(alice, "room-first", visibility="private")
    second = await create_room(bob, "room-second", "two", visibility="private")
    expect(await invite(alice, first["id"], "carol"), 204)
    expect(await invite(bob, second["id"], "carol"), 204)

    invitations = await invitation_list(carol)
    assert [i["room"]["id"] for i in invitations] == [second["id"], first["id"]]
    assert [i["invited_by"] for i in invitations] == [bob.ref, alice.ref]
    assert invitations[0]["created_at"] >= invitations[1]["created_at"]
    assert await invitation_list(alice) == []
    assert await invitation_list(bob) == []


async def test_2_4_9_decline_invitation(make_client: ClientFactory) -> None:
    """2.4.9 / contract: the invitee may decline; then the invitation is gone and joining -> 404.
    Declining twice -> 404 invitation_not_found."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)

    expect(await bob.http.delete(f"/api/invitations/{room['id']}"), 204)
    assert await invitation_list(bob) == []
    expect(await join(bob, room["id"]), 404, "room_not_found")
    expect(await bob.http.delete(f"/api/invitations/{room['id']}"), 404, "invitation_not_found")
    assert await member_count(alice, room["id"]) == 1


async def test_2_4_9_decline_needs_own_invitation(make_client: ClientFactory) -> None:
    """Contract forbidden case: one can only decline one's own invitation; someone else's or a missing
    one -> 404 invitation_not_found, and the real invitation stays."""
    alice, bob, eve = await people(make_client, "alice", "bob", "eve")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)

    expect(await eve.http.delete(f"/api/invitations/{room['id']}"), 404, "invitation_not_found")
    expect(await alice.http.delete(f"/api/invitations/{room['id']}"), 404, "invitation_not_found")
    expect(await bob.http.delete("/api/invitations/999999"), 404, "invitation_not_found")
    assert len(await invitation_list(bob)) == 1


async def test_2_4_9_invitation_survives_room_turning_public(make_client: ClientFactory) -> None:
    """Contract: making a room public keeps pending invitations; joining then uses the invitation up."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    expect(await alice.http.patch(f"/api/rooms/{room['id']}", json={"visibility": "public"}), 200)

    assert [i["room"]["id"] for i in await invitation_list(bob)] == [room["id"]]
    await joined(bob, room["id"])
    assert await invitation_list(bob) == []


async def test_2_4_9_private_rename_shows_in_invitation(make_client: ClientFactory) -> None:
    """2.4.9: the invitation shows the room's current name and description."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", "old", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    expect(
        await alice.http.patch(f"/api/rooms/{room['id']}", json={"name": "inner", "description": "new"}), 200
    )
    assert (await invitation_list(bob))[0]["room"] == {
        "id": room["id"],
        "name": "inner",
        "description": "new",
    }
