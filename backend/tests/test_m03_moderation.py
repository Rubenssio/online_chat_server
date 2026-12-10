"""M03 acceptance tests: owner and admin roles, removal, room bans (server side of the admin UI).

Requirements: 2.4.5 (banned users cannot join), 2.4.7 owner and admin roles, 2.4.8 room ban rules,
3.6 consistency of membership / bans / admin permissions, 4.5 admin actions (ban/unban, remove member,
manage admins, view banned users, delete room; delete messages comes with M04).
Contract: docs/api.md, "M03 Rooms".
"""

from dataclasses import dataclass

import pytest

from tests.test_m03_rooms import (
    BAN_KEYS,
    MEMBER_KEYS,
    ClientFactory,
    Json,
    Person,
    ban,
    ban_list,
    create_room,
    expect,
    get_room,
    invite,
    is_iso_datetime,
    join,
    joined,
    leave,
    make_admin,
    member_count,
    member_list,
    my_room_ids,
    people,
    remove_admin,
    remove_member,
    roles,
    unban,
)


@dataclass
class Staffed:
    """A public room "engineering" owned by alice, with admin dave and members bob and carol."""

    room_id: int
    alice: Person  # owner
    dave: Person  # admin
    bob: Person  # member
    carol: Person  # member


async def staffed_room(make_client: ClientFactory, visibility: str = "public") -> Staffed:
    alice, dave, bob, carol = await people(make_client, "alice", "dave", "bob", "carol")
    room = await create_room(alice, "engineering", visibility=visibility)
    for who in (dave, bob, carol):
        if visibility == "private":
            expect(await invite(alice, room["id"], who.username), 204)
        await joined(who, room["id"])
    expect(await make_admin(alice, room["id"], dave.id), 204)
    return Staffed(room["id"], alice, dave, bob, carol)


# --- member list ---------------------------------------------------------------------------------


async def test_2_4_7_member_list_order_and_roles(make_client: ClientFactory) -> None:
    """2.4.7 / contract: members are listed owner first, then admins, then members, each group by
    username case-insensitively, with their roles."""
    mike, alice, bob_admin, carol, dave, eve = await people(
        make_client, "mike", "alice", "Bob", "Carol", "dave", "Eve"
    )
    room = await create_room(mike, "lobby")
    for who in (eve, dave, carol, bob_admin, alice):
        await joined(who, room["id"])
    expect(await make_admin(mike, room["id"], bob_admin.id), 204)
    expect(await make_admin(mike, room["id"], alice.id), 204)

    members = await member_list(carol, room["id"])
    assert [(m["username"], m["role"]) for m in members] == [
        ("mike", "owner"),
        ("alice", "admin"),
        ("Bob", "admin"),
        ("Carol", "member"),
        ("dave", "member"),
        ("Eve", "member"),
    ]
    for member in members:
        assert set(member) == MEMBER_KEYS
        assert is_iso_datetime(member["joined_at"])
    assert {m["username"]: m["id"] for m in members}["Eve"] == eve.id


async def test_2_4_7_member_list_needs_membership(make_client: ClientFactory) -> None:
    """Contract: listing members needs membership: public room -> 403 not_a_member, private -> 404."""
    alice, eve = await people(make_client, "alice", "eve")
    public = await create_room(alice, "lobby")
    private = await create_room(alice, "core", visibility="private")
    expect(await eve.http.get(f"/api/rooms/{public['id']}/members"), 403, "not_a_member")
    expect(await eve.http.get(f"/api/rooms/{private['id']}/members"), 404, "room_not_found")


# --- admins --------------------------------------------------------------------------------------


async def test_2_4_7_owner_makes_member_admin(make_client: ClientFactory) -> None:
    """2.4.7 / 4.5 manage admins: the owner makes a member an admin; repeating it is a no-op."""
    s = await staffed_room(make_client)
    expect(await make_admin(s.alice, s.room_id, s.bob.id), 204)
    expect(await make_admin(s.alice, s.room_id, s.bob.id), 204)
    assert (await roles(s.carol, s.room_id))["bob"] == "admin"
    assert expect(await get_room(s.bob, s.room_id), 200)["my_role"] == "admin"


async def test_2_4_7_admin_makes_member_admin(make_client: ClientFactory) -> None:
    """Contract: making an admin is an admin action (not owner-only)."""
    s = await staffed_room(make_client)
    expect(await make_admin(s.dave, s.room_id, s.carol.id), 204)
    assert (await roles(s.alice, s.room_id))["carol"] == "admin"


async def test_2_4_7_member_cannot_make_admin(make_client: ClientFactory) -> None:
    """2.4.7 forbidden case: a plain member cannot grant admin, not even to themself."""
    s = await staffed_room(make_client)
    expect(await make_admin(s.bob, s.room_id, s.carol.id), 403, "not_admin")
    expect(await make_admin(s.bob, s.room_id, s.bob.id), 403, "not_admin")
    assert await roles(s.alice, s.room_id) == {
        "alice": "owner",
        "dave": "admin",
        "bob": "member",
        "carol": "member",
    }


async def test_2_4_7_make_admin_needs_a_member_target(make_client: ClientFactory) -> None:
    """Contract: only a current member can be made admin -> else 404 member_not_found."""
    s = await staffed_room(make_client)
    (eve,) = await people(make_client, "eve")
    expect(await make_admin(s.alice, s.room_id, eve.id), 404, "member_not_found")
    expect(await make_admin(s.alice, s.room_id, 999999), 404, "member_not_found")
    expect(await leave(s.carol, s.room_id), 204)
    expect(await make_admin(s.alice, s.room_id, s.carol.id), 404, "member_not_found")


async def test_2_4_7_owner_removes_admin_status(make_client: ClientFactory) -> None:
    """2.4.7: the owner may remove any admin; the admin stays a member."""
    s = await staffed_room(make_client)
    expect(await remove_admin(s.alice, s.room_id, s.dave.id), 204)
    assert (await roles(s.alice, s.room_id))["dave"] == "member"
    expect(await make_admin(s.dave, s.room_id, s.bob.id), 403, "not_admin")


async def test_2_4_7_admin_removes_other_admins_status(make_client: ClientFactory) -> None:
    """2.4.7: admins may remove admin status from other admins."""
    s = await staffed_room(make_client)
    expect(await make_admin(s.alice, s.room_id, s.bob.id), 204)
    expect(await remove_admin(s.dave, s.room_id, s.bob.id), 204)
    assert (await roles(s.alice, s.room_id))["bob"] == "member"


async def test_2_4_7_admin_may_drop_own_admin_status(make_client: ClientFactory) -> None:
    """Contract: an admin may remove their own admin status."""
    s = await staffed_room(make_client)
    expect(await remove_admin(s.dave, s.room_id, s.dave.id), 204)
    assert (await roles(s.alice, s.room_id))["dave"] == "member"


async def test_2_4_7_owner_cannot_lose_admin_status(make_client: ClientFactory) -> None:
    """2.4.7: the owner is always an admin and cannot lose admin privileges, not even by their own hand
    -> 403 cannot_target_owner."""
    s = await staffed_room(make_client)
    expect(await remove_admin(s.dave, s.room_id, s.alice.id), 403, "cannot_target_owner")
    expect(await remove_admin(s.alice, s.room_id, s.alice.id), 403, "cannot_target_owner")
    assert (await roles(s.bob, s.room_id))["alice"] == "owner"
    assert expect(await get_room(s.alice, s.room_id), 200)["my_role"] == "owner"


async def test_2_4_7_remove_admin_edge_cases(make_client: ClientFactory) -> None:
    """Contract: removing admin status from a plain member is a no-op 204; from a non-member -> 404
    member_not_found; a plain member may not do it -> 403 not_admin."""
    s = await staffed_room(make_client)
    (eve,) = await people(make_client, "eve")
    expect(await remove_admin(s.alice, s.room_id, s.bob.id), 204)
    assert (await roles(s.alice, s.room_id))["bob"] == "member"
    expect(await remove_admin(s.alice, s.room_id, eve.id), 404, "member_not_found")
    expect(await remove_admin(s.bob, s.room_id, s.dave.id), 403, "not_admin")
    assert (await roles(s.alice, s.room_id))["dave"] == "admin"


async def test_2_4_7_leaving_drops_admin_status(make_client: ClientFactory) -> None:
    """3.6 / contract: losing membership removes admin status; rejoining makes a plain member."""
    s = await staffed_room(make_client)
    expect(await leave(s.dave, s.room_id), 204)
    assert (await joined(s.dave, s.room_id))["my_role"] == "member"
    assert (await roles(s.alice, s.room_id))["dave"] == "member"


# --- 2.4.8 removing a member is a ban ------------------------------------------------------------


async def test_2_4_8_admin_removes_member_which_is_a_ban(make_client: ClientFactory) -> None:
    """2.4.7 / 2.4.8 / 4.5 remove member: the member is removed and banned by the admin; they cannot
    rejoin."""
    s = await staffed_room(make_client)
    expect(await remove_member(s.dave, s.room_id, s.bob.id), 204)

    assert "bob" not in await roles(s.alice, s.room_id)
    assert await member_count(s.alice, s.room_id) == 3
    assert await my_room_ids(s.bob) == []
    bans = await ban_list(s.alice, s.room_id)
    assert [(b["user"], b["banned_by"]) for b in bans] == [(s.bob.ref, s.dave.ref)]
    expect(await join(s.bob, s.room_id), 403, "banned_from_room")
    assert "bob" not in await roles(s.alice, s.room_id)


async def test_2_4_8_removed_member_loses_access(make_client: ClientFactory) -> None:
    """2.4.8: a user who loses access to a room loses access to it through the API: a public room shows
    my_role null and members are hidden; a private room no longer exists for them."""
    s = await staffed_room(make_client, visibility="private")
    expect(await remove_member(s.alice, s.room_id, s.carol.id), 204)
    expect(await get_room(s.carol, s.room_id), 404, "room_not_found")
    expect(await s.carol.http.get(f"/api/rooms/{s.room_id}/members"), 404, "room_not_found")
    expect(await join(s.carol, s.room_id), 404, "room_not_found")
    assert await my_room_ids(s.carol) == []


async def test_2_4_8_public_room_banned_user_sees_no_members(make_client: ClientFactory) -> None:
    """2.4.8: a banned user of a public room is no longer a member: members list -> 403 not_a_member,
    my_role null, leave -> 403 not_a_member."""
    s = await staffed_room(make_client)
    expect(await remove_member(s.alice, s.room_id, s.bob.id), 204)
    assert expect(await get_room(s.bob, s.room_id), 200)["my_role"] is None
    expect(await s.bob.http.get(f"/api/rooms/{s.room_id}/members"), 403, "not_a_member")
    expect(await leave(s.bob, s.room_id), 403, "not_a_member")


async def test_2_4_7_admin_cannot_remove_another_admin_but_owner_can(make_client: ClientFactory) -> None:
    """2.4.7: removing an admin is an owner action: an admin -> 403 not_owner; the owner -> 204, and
    the removed admin is banned and loses admin status."""
    s = await staffed_room(make_client)
    expect(await make_admin(s.alice, s.room_id, s.bob.id), 204)
    expect(await remove_member(s.dave, s.room_id, s.bob.id), 403, "not_owner")
    assert (await roles(s.alice, s.room_id))["bob"] == "admin"

    expect(await remove_member(s.alice, s.room_id, s.bob.id), 204)
    assert "bob" not in await roles(s.alice, s.room_id)
    expect(await unban(s.alice, s.room_id, s.bob.id), 204)
    assert (await joined(s.bob, s.room_id))["my_role"] == "member"


async def test_2_4_7_nobody_removes_the_owner(make_client: ClientFactory) -> None:
    """2.4.7: the owner cannot be removed -> 403 cannot_target_owner."""
    s = await staffed_room(make_client)
    expect(await remove_member(s.dave, s.room_id, s.alice.id), 403, "cannot_target_owner")
    response = await remove_member(s.alice, s.room_id, s.alice.id)
    assert response.status_code in {403, 409}, response.text
    assert response.json()["detail"] in {"cannot_target_owner", "cannot_target_self"}
    assert (await roles(s.bob, s.room_id))["alice"] == "owner"


async def test_2_4_7_remove_member_errors(make_client: ClientFactory) -> None:
    """Contract: removing oneself -> 409 cannot_target_self (use leave); a non-member target -> 404
    member_not_found; a plain member may not remove -> 403 not_admin."""
    s = await staffed_room(make_client)
    (eve,) = await people(make_client, "eve")
    expect(await remove_member(s.dave, s.room_id, s.dave.id), 409, "cannot_target_self")
    expect(await remove_member(s.dave, s.room_id, eve.id), 404, "member_not_found")
    expect(await remove_member(s.bob, s.room_id, s.carol.id), 403, "not_admin")
    expect(await remove_member(s.bob, s.room_id, s.dave.id), 403, "not_admin")
    assert await member_count(s.alice, s.room_id) == 4
    assert await ban_list(s.alice, s.room_id) == []


# --- bans: POST/GET/DELETE /bans -----------------------------------------------------------------


async def test_2_4_8_admin_bans_member(make_client: ClientFactory) -> None:
    """2.4.7 / 4.5 ban user: banning a member removes them from the room; they cannot rejoin."""
    s = await staffed_room(make_client)
    expect(await ban(s.dave, s.room_id, s.carol.id), 204)
    assert "carol" not in await roles(s.alice, s.room_id)
    assert await my_room_ids(s.carol) == []
    expect(await join(s.carol, s.room_id), 403, "banned_from_room")


async def test_2_4_5_banned_non_member_cannot_join_public_room(make_client: ClientFactory) -> None:
    """2.4.3 / 2.4.5: any existing user may be banned, member or not; a banned user cannot join a public
    room ("unless banned")."""
    s = await staffed_room(make_client)
    (eve,) = await people(make_client, "eve")
    expect(await ban(s.alice, s.room_id, eve.id), 204)
    expect(await join(eve, s.room_id), 403, "banned_from_room")
    assert await my_room_ids(eve) == []
    assert [b["user"] for b in await ban_list(s.dave, s.room_id)] == [eve.ref]


async def test_2_4_8_ban_list_shows_who_banned_and_when_newest_first(make_client: ClientFactory) -> None:
    """2.4.7 / 4.5 view banned users: admins see the ban list with who banned each user and when,
    newest first."""
    s = await staffed_room(make_client)
    (eve,) = await people(make_client, "eve")
    expect(await ban(s.alice, s.room_id, eve.id), 204)
    expect(await remove_member(s.dave, s.room_id, s.bob.id), 204)

    for viewer in (s.alice, s.dave):
        bans = await ban_list(viewer, s.room_id)
        for entry in bans:
            assert set(entry) == BAN_KEYS
            assert is_iso_datetime(entry["created_at"])
        assert [(b["user"], b["banned_by"]) for b in bans] == [
            (s.bob.ref, s.dave.ref),
            (eve.ref, s.alice.ref),
        ]
        assert bans[0]["created_at"] >= bans[1]["created_at"]


async def test_2_4_8_ban_list_is_admin_only(make_client: ClientFactory) -> None:
    """2.4.7 forbidden case: a plain member cannot view the ban list -> 403 not_admin; a non-member of
    a public room -> 403; of a private room -> 404."""
    s = await staffed_room(make_client)
    (eve,) = await people(make_client, "eve")
    expect(await s.bob.http.get(f"/api/rooms/{s.room_id}/bans"), 403, "not_admin")
    response = await eve.http.get(f"/api/rooms/{s.room_id}/bans")
    expect(response, 403)
    assert response.json()["detail"] in {"not_a_member", "not_admin"}
    private = await create_room(s.alice, "core", visibility="private")
    expect(await eve.http.get(f"/api/rooms/{private['id']}/bans"), 404, "room_not_found")


async def test_2_4_8_banning_twice_keeps_original_banner(make_client: ClientFactory) -> None:
    """Contract: banning a banned user is a no-op 204; the original banned_by stays."""
    s = await staffed_room(make_client)
    expect(await ban(s.dave, s.room_id, s.carol.id), 204)
    expect(await ban(s.alice, s.room_id, s.carol.id), 204)
    bans = await ban_list(s.alice, s.room_id)
    assert [(b["user"], b["banned_by"]) for b in bans] == [(s.carol.ref, s.dave.ref)]


async def test_2_4_7_ban_targets_owner_admin_self(make_client: ClientFactory) -> None:
    """2.4.7: nobody bans the owner (403 cannot_target_owner); an admin cannot ban another admin
    (403 not_owner) but the owner can; nobody bans themself (409 cannot_target_self)."""
    s = await staffed_room(make_client)
    expect(await make_admin(s.alice, s.room_id, s.bob.id), 204)

    expect(await ban(s.dave, s.room_id, s.alice.id), 403, "cannot_target_owner")
    expect(await ban(s.dave, s.room_id, s.bob.id), 403, "not_owner")
    expect(await ban(s.dave, s.room_id, s.dave.id), 409, "cannot_target_self")
    assert await roles(s.alice, s.room_id) == {
        "alice": "owner",
        "bob": "admin",
        "dave": "admin",
        "carol": "member",
    }
    assert await ban_list(s.alice, s.room_id) == []

    expect(await ban(s.alice, s.room_id, s.bob.id), 204)
    assert "bob" not in await roles(s.alice, s.room_id)
    assert [b["banned_by"] for b in await ban_list(s.alice, s.room_id)] == [s.alice.ref]


async def test_2_4_7_ban_errors(make_client: ClientFactory) -> None:
    """Contract: unknown user -> 404 user_not_found; a plain member cannot ban -> 403 not_admin;
    a body without user_id -> 422."""
    s = await staffed_room(make_client)
    expect(await ban(s.alice, s.room_id, 999999), 404, "user_not_found")
    expect(await ban(s.bob, s.room_id, s.carol.id), 403, "not_admin")
    expect(await s.alice.http.post(f"/api/rooms/{s.room_id}/bans", json={}), 422)
    assert await ban_list(s.alice, s.room_id) == []
    assert await member_count(s.alice, s.room_id) == 4


async def test_2_4_8_unban_lets_user_rejoin_but_does_not_re_add(make_client: ClientFactory) -> None:
    """2.4.7 / 2.4.8 / 4.5 unban: removing a user from the ban list lets them join again; they are not
    re-added automatically."""
    s = await staffed_room(make_client)
    expect(await remove_member(s.dave, s.room_id, s.bob.id), 204)
    expect(await unban(s.dave, s.room_id, s.bob.id), 204)

    assert await ban_list(s.alice, s.room_id) == []
    assert "bob" not in await roles(s.alice, s.room_id)
    assert await my_room_ids(s.bob) == []
    assert (await joined(s.bob, s.room_id))["my_role"] == "member"


async def test_2_4_8_unban_errors(make_client: ClientFactory) -> None:
    """Contract: unbanning a user who is not banned -> 404 ban_not_found; a plain member cannot unban
    -> 403 not_admin (the ban stays)."""
    s = await staffed_room(make_client)
    expect(await unban(s.alice, s.room_id, s.carol.id), 404, "ban_not_found")
    expect(await ban(s.alice, s.room_id, s.carol.id), 204)
    expect(await unban(s.bob, s.room_id, s.carol.id), 403, "not_admin")
    assert [b["user"] for b in await ban_list(s.alice, s.room_id)] == [s.carol.ref]
    expect(await join(s.carol, s.room_id), 403, "banned_from_room")


# --- role table: insufficient role -> 403 with the right code ------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/rooms/{room}/bans", None),
        ("POST", "/api/rooms/{room}/bans", "target"),
        ("DELETE", "/api/rooms/{room}/bans/{target}", None),
        ("DELETE", "/api/rooms/{room}/members/{target}", None),
        ("PUT", "/api/rooms/{room}/admins/{target}", None),
        ("DELETE", "/api/rooms/{room}/admins/{target}", None),
    ],
    ids=["view-bans", "ban", "unban", "remove-member", "make-admin", "remove-admin"],
)
async def test_2_4_7_admin_actions_refuse_plain_members(
    make_client: ClientFactory, method: str, path: str, body: str | None
) -> None:
    """2.4.7 / quality bar: every admin action refuses a plain member with 403 not_admin."""
    s = await staffed_room(make_client)
    url = path.format(room=s.room_id, target=s.carol.id)
    json: Json | None = {"user_id": s.carol.id} if body else None
    expect(await s.bob.http.request(method, url, json=json), 403, "not_admin")
    assert (await roles(s.alice, s.room_id))["carol"] == "member"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/rooms/{room}/members", None),
        ("POST", "/api/rooms/{room}/leave", None),
        ("POST", "/api/rooms/{room}/invitations", {"username": "carol"}),
    ],
    ids=["members", "leave", "invite"],
)
async def test_2_4_7_member_actions_refuse_non_members(
    make_client: ClientFactory, method: str, path: str, body: Json | None
) -> None:
    """Contract: member-only actions on a visible (public) room refuse a non-member with 403
    not_a_member."""
    s = await staffed_room(make_client)
    (eve,) = await people(make_client, "eve")
    expect(await eve.http.request(method, path.format(room=s.room_id), json=body), 403, "not_a_member")


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/rooms/{room}", None),
        ("PATCH", "/api/rooms/{room}", {"description": "x"}),
        ("DELETE", "/api/rooms/{room}", None),
        ("POST", "/api/rooms/{room}/join", None),
        ("POST", "/api/rooms/{room}/leave", None),
        ("GET", "/api/rooms/{room}/members", None),
        ("GET", "/api/rooms/{room}/bans", None),
        ("POST", "/api/rooms/{room}/bans", "target"),
        ("DELETE", "/api/rooms/{room}/bans/{target}", None),
        ("DELETE", "/api/rooms/{room}/members/{target}", None),
        ("PUT", "/api/rooms/{room}/admins/{target}", None),
        ("DELETE", "/api/rooms/{room}/admins/{target}", None),
        ("POST", "/api/rooms/{room}/invitations", {"username": "carol"}),
    ],
    ids=[
        "view",
        "edit",
        "delete",
        "join",
        "leave",
        "members",
        "view-bans",
        "ban",
        "unban",
        "remove-member",
        "make-admin",
        "remove-admin",
        "invite",
    ],
)
async def test_2_4_4_private_room_does_not_exist_for_outsiders(
    make_client: ClientFactory, method: str, path: str, body: Json | str | None
) -> None:
    """2.4.4 / contract check 1: for a non-member without an invitation every route of a private room
    answers 404 room_not_found, before any role check."""
    s = await staffed_room(make_client, visibility="private")
    (eve,) = await people(make_client, "eve")
    url = path.format(room=s.room_id, target=s.carol.id)
    json: Json | None = (
        {"user_id": s.carol.id} if body == "target" else body if isinstance(body, dict) else None
    )
    expect(await eve.http.request(method, url, json=json), 404, "room_not_found")
    assert await member_count(s.alice, s.room_id) == 4
