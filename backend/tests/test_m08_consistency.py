"""M08 acceptance tests: the 3.6 reliability audit.

Requirement 3.6: the system preserves the consistency of membership, room bans, file access rights, message
history and admin/owner permissions. Related: 2.4.5 (owner cannot leave), 2.4.6 (room deletion), 2.4.7
(roles), 2.4.8 (removal is a ban; losing access), 2.6.4 / 2.6.5 (file access, files persist), 2.5.6 (history
persisted), 2.1.5 (account deletion).
Contract: docs/api.md, "M08 Account deletion and consistency" -> "Consistency (3.6)", and the M03-M06 rules it
refers to.

Many single rules already have detailed tests in earlier milestones; this file keeps one clear test per rule
as an audit, then races pairs of requests from two browsers with `asyncio.gather` and checks that every
outcome is one the contract allows (never 500) and that the end state is consistent.
"""

import asyncio
from typing import Any

import httpx
import pytest

from app.main import create_app
from tests.helpers import login
from tests.test_m03_rooms import (
    ClientFactory,
    Json,
    Person,
    ban,
    ban_list,
    create_room,
    expect,
    get_room,
    invitation_list,
    invite,
    join,
    joined,
    leave,
    make_admin,
    member_list,
    my_room_ids,
    people,
    remove_admin,
    remove_member,
    roles,
    unban,
)
from tests.test_m04_messages import (
    delete_message,
    edit_message,
    get_history,
    history_ids,
    history_items,
    post_message,
    send,
)
from tests.test_m05_contacts import (
    befriend,
    dialog_list,
    dialog_url,
    get_dm_history,
    outgoing_ids,
    post_dm,
    send_request,
    user_ban,
    user_unban,
)
from tests.test_m06_attachments import (
    FILE_BYTES,
    assert_no_access,
    dm_upload_url,
    download,
    fetch,
    room_file,
    room_upload_url,
    upload,
)
from tests.test_m08_account_deletion import assert_files_gone, delete_account, stored_files

ROUNDS = 5


def outcome(response: httpx.Response) -> tuple[int, Any]:
    """(status, error detail or None) of a response, for comparing against the allowed outcomes."""
    assert response.status_code != 500, f"{response.request.method} {response.request.url.path}: 500"
    if response.status_code < 300 or not response.content:
        return response.status_code, None
    body: Json = response.json()
    return response.status_code, body.get("detail")


# --- membership --------------------------------------------------------------------------------------


async def test_3_6_membership_owner_stays_until_the_room_is_deleted(make_client: ClientFactory) -> None:
    """3.6 / 2.4.5 / 2.4.7: the owner cannot leave, be removed or be banned, so a room never loses its owner;
    only deleting the room ends the owner's membership, and then nobody is a member any more."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    await joined(carol, room["id"])
    expect(await make_admin(alice, room["id"], bob.id), 204)

    expect(await leave(alice, room["id"]), 409, "owner_cannot_leave")
    expect(await remove_member(bob, room["id"], alice.id), 403, "cannot_target_owner")
    expect(await ban(bob, room["id"], alice.id), 403, "cannot_target_owner")
    assert await roles(carol, room["id"]) == {"alice": "owner", "bob": "admin", "carol": "member"}

    expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 204)
    for who in (alice, bob, carol):
        assert await my_room_ids(who) == []
        expect(await get_room(who, room["id"]), 404, "room_not_found")


async def test_3_6_membership_count_matches_members_after_account_deletion(
    make_client: ClientFactory,
) -> None:
    """3.6 / 2.1.5: member_count, the member list and the deleted user's room list agree after a member
    deletes their account."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    await joined(carol, room["id"])

    expect(await delete_account(bob), 204)

    members = await member_list(alice, room["id"])
    assert [m["username"] for m in members] == ["alice", "carol"]
    assert expect(await get_room(carol, room["id"]), 200)["member_count"] == len(members)


# --- room bans ---------------------------------------------------------------------------------------


async def test_3_6_room_bans_removed_member_cannot_rejoin_until_unbanned(make_client: ClientFactory) -> None:
    """3.6 / 2.4.8: a member removed by an admin is banned: cannot rejoin (403 banned_from_room) until
    unbanned; after the unban they may join again (they are not re-added by the unban itself)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])

    expect(await remove_member(alice, room["id"], bob.id), 204)
    assert [b["user"] for b in await ban_list(alice, room["id"])] == [bob.ref]
    expect(await join(bob, room["id"]), 403, "banned_from_room")
    expect(await join(bob, room["id"]), 403, "banned_from_room")

    expect(await unban(alice, room["id"], bob.id), 204)
    assert bob.id not in {m["id"] for m in await member_list(alice, room["id"])}
    await joined(bob, room["id"])
    assert await ban_list(alice, room["id"]) == []


async def test_3_6_room_bans_banned_user_holds_no_invitation(make_client: ClientFactory) -> None:
    """3.6 / 2.4.8 / 2.4.9: a banned user cannot be invited (409 user_banned), and banning a user deletes
    their pending invitation, so they cannot join a private room they are banned from."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "core", visibility="private")

    expect(await ban(alice, room["id"], bob.id), 204)
    expect(await invite(alice, room["id"], "bob"), 409, "user_banned")
    assert await invitation_list(bob) == []

    expect(await invite(alice, room["id"], "carol"), 204)
    expect(await ban(alice, room["id"], carol.id), 204)
    assert await invitation_list(carol) == []
    expect(await join(carol, room["id"]), 404, "room_not_found")


# --- file access rights ------------------------------------------------------------------------------


async def test_3_6_file_access_follows_membership_and_files_persist(make_client: ClientFactory) -> None:
    """3.6 / 2.6.4 / 2.6.5: a banned member loses download access to the room's files (own uploads included)
    while the file stays stored for members; after unban and rejoin the same bytes download again."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    before = stored_files()
    own = await room_file(bob, room["id"], filename="bob.txt")
    files = stored_files() - before

    expect(await ban(alice, room["id"], bob.id), 204)
    await assert_no_access(bob, own)
    assert await fetch(alice, own) == FILE_BYTES
    assert all(path.exists() for path in files)

    expect(await unban(alice, room["id"], bob.id), 204)
    await assert_no_access(bob, own)  # unbanned but not a member yet
    await joined(bob, room["id"])
    assert await fetch(bob, own) == FILE_BYTES


# --- message history ---------------------------------------------------------------------------------


async def test_3_6_message_history_is_persisted_across_sessions_and_restarts(
    make_client: ClientFactory,
) -> None:
    """3.6 / 2.5.6 / 3.3: history is stored persistently: the same messages, in the same order, are read
    from a new browser after signing out, and by a freshly started application instance."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    sent = [await send(alice if i % 2 else bob, room["id"], f"message {i}") for i in range(6)]
    expected = await history_items(bob, room["id"])
    assert [m["id"] for m in expected] == [m["id"] for m in sent]

    expect(await bob.http.post("/api/auth/logout"), 204)
    browser = make_client()
    assert (await login(browser, "bob@example.com")).status_code == 200
    again = Person(browser, bob.id, bob.username)
    assert await history_items(again, room["id"]) == expected

    restarted = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=restarted), base_url="http://test"
    ) as fresh:
        fresh.cookies = browser.cookies
        page = expect(await fresh.get(f"/api/rooms/{room['id']}/messages"), 200)
        assert page["items"] == expected


async def test_3_6_message_history_of_a_deleted_room_is_gone(make_client: ClientFactory) -> None:
    """3.6 / 2.4.6: a deleted room's messages are gone for good: a new room with the same name starts empty,
    and the old message ids are not found there."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    old = [await send(alice, room["id"], "one"), await send(bob, room["id"], "two")]

    expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 204)
    expect(await get_history(bob, room["id"]), 404, "room_not_found")

    again = await create_room(alice, "lobby")
    assert await history_items(alice, again["id"]) == []
    for message in old:
        expect(await edit_message(alice, again["id"], message["id"], "x"), 404, "message_not_found")
        expect(await delete_message(alice, again["id"], message["id"]), 404, "message_not_found")


# --- admin / owner permissions -----------------------------------------------------------------------


async def test_3_6_admin_owner_permissions_hold(make_client: ClientFactory) -> None:
    """3.6 / 2.4.7: the owner cannot lose admin status (not even by their own request); an admin cannot
    remove or ban the owner or another admin (owner only); a member cannot grant roles. Roles are unchanged
    after the refused requests. Allowed: an admin removes another admin's status; the owner removes an
    admin."""
    alice, bob, carol, dave = await people(make_client, "alice", "bob", "carol", "dave")
    room = await create_room(alice, "lobby")
    for who in (bob, carol, dave):
        await joined(who, room["id"])
    expect(await make_admin(alice, room["id"], bob.id), 204)
    expect(await make_admin(alice, room["id"], carol.id), 204)

    expect(await remove_admin(bob, room["id"], alice.id), 403, "cannot_target_owner")
    expect(await remove_admin(alice, room["id"], alice.id), 403, "cannot_target_owner")
    expect(await remove_member(bob, room["id"], alice.id), 403, "cannot_target_owner")
    expect(await remove_member(bob, room["id"], carol.id), 403, "not_owner")
    expect(await ban(bob, room["id"], carol.id), 403, "not_owner")
    expect(await make_admin(dave, room["id"], dave.id), 403, "not_admin")
    assert await roles(dave, room["id"]) == {
        "alice": "owner",
        "bob": "admin",
        "carol": "admin",
        "dave": "member",
    }

    expect(await remove_admin(bob, room["id"], carol.id), 204)  # admins may demote other admins
    expect(await remove_member(alice, room["id"], bob.id), 204)  # the owner removes an admin
    assert await roles(dave, room["id"]) == {"alice": "owner", "carol": "member", "dave": "member"}


# --- races -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("visibility", ["public", "private"])
async def test_3_6_race_join_and_ban_never_leave_a_banned_member(
    make_client: ClientFactory, visibility: str
) -> None:
    """3.6 / contract M03: a join and a ban of the same user on the same room at the same moment are
    serialized: the ban always wins in the end (banned and not a member), the join answers 200 (it came first)
    or the error it would get after the ban; never both a member and banned."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby", visibility=visibility)
    refused = (403, "banned_from_room") if visibility == "public" else (404, "room_not_found")

    for _ in range(ROUNDS):
        if visibility == "private":
            expect(await invite(alice, room["id"], "bob"), 204)
        joining, banning = await asyncio.gather(join(bob, room["id"]), ban(alice, room["id"], bob.id))
        assert outcome(banning) == (204, None), banning.text
        assert outcome(joining) in [(200, None), refused], joining.text

        assert bob.id not in {m["id"] for m in await member_list(alice, room["id"])}
        assert [b["user"]["id"] for b in await ban_list(alice, room["id"])] == [bob.id]
        assert room["id"] not in await my_room_ids(bob)
        assert await invitation_list(bob) == []
        assert expect(await get_room(alice, room["id"]), 200)["member_count"] == 1
        assert outcome(await join(bob, room["id"])) == refused

        expect(await unban(alice, room["id"], bob.id), 204)


async def test_3_6_race_invitation_and_user_ban(make_client: ClientFactory) -> None:
    """3.6 / contract M08: an invitation from bob to alice and alice's user ban of bob are serialized: the
    invitation either committed before the ban (204, and it exists) or is refused (403 blocked, and none
    exists); after the ban no new invitation from bob to alice can be made."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(bob, "core", visibility="private")

    for _ in range(ROUNDS):
        inviting, banning = await asyncio.gather(invite(bob, room["id"], "alice"), user_ban(alice, bob.id))
        assert outcome(banning) == (204, None), banning.text
        result = outcome(inviting)
        assert result in [(204, None), (403, "blocked")], inviting.text

        invitations = await invitation_list(alice)
        if result == (204, None):
            assert [i["room"]["id"] for i in invitations] == [room["id"]]
            expect(await alice.http.delete(f"/api/invitations/{room['id']}"), 204)
        else:
            assert invitations == []
        expect(await invite(bob, room["id"], "alice"), 403, "blocked")
        assert await invitation_list(alice) == []

        expect(await user_unban(alice, bob.id), 204)


async def test_3_6_race_upload_and_ban_leaves_files_only_for_accepted_uploads(
    make_client: ClientFactory,
) -> None:
    """3.6 / contract M08: an upload racing a ban of the uploader is 201 (before the ban; the file stays,
    2.6.5) or 403 not_a_member (after; no file is left behind). Stored files match the accepted uploads."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")

    for _ in range(ROUNDS):
        await joined(bob, room["id"])
        before = stored_files()
        uploading, banning = await asyncio.gather(
            upload(bob, room_upload_url(room["id"])), ban(alice, room["id"], bob.id)
        )
        assert outcome(banning) == (204, None), banning.text
        result = outcome(uploading)
        assert result in [(201, None), (403, "not_a_member")], uploading.text

        new = stored_files() - before
        if result[0] == 201:
            assert len(new) == 1
            message: Json = uploading.json()
            assert await fetch(alice, message) == FILE_BYTES
            await assert_no_access(bob, message)
        else:
            assert new == set(), f"refused upload left files: {new}"
        expect(await unban(alice, room["id"], bob.id), 204)


async def test_3_6_race_upload_and_room_deletion_leave_no_file(make_client: ClientFactory) -> None:
    """3.6 / 2.4.6 / contract M08: an upload racing the room's deletion is 201 (then deleted with the room)
    or 404 room_not_found; either way no stored file is left behind."""
    alice, bob = await people(make_client, "alice", "bob")

    for round_ in range(ROUNDS):
        room = await create_room(alice, f"doomed-{round_}")
        await joined(bob, room["id"])
        before = stored_files()
        uploading, deleting = await asyncio.gather(
            upload(bob, room_upload_url(room["id"])), alice.http.delete(f"/api/rooms/{room['id']}")
        )
        assert outcome(deleting) == (204, None), deleting.text
        assert outcome(uploading) in [(201, None), (404, "room_not_found")], uploading.text
        if uploading.status_code == 201:
            expect(await download(bob, uploading.json()["attachment"]["id"]), 404, "attachment_not_found")
        assert_files_gone(stored_files() - before)


async def test_3_6_race_room_message_and_owner_account_deletion(make_client: ClientFactory) -> None:
    """3.6 / 2.1.5 / contract M08: a message sent to a room while its owner deletes the account is 201 (it
    came first and is then deleted with the room) or 404 room_not_found; never 500. Afterwards the room and
    its messages are gone for the sender."""
    owners = await people(make_client, "alice", "carol", "dave")
    (bob,) = await people(make_client, "bob")

    for index, owner in enumerate(owners):
        room = await create_room(owner, f"owned-{index}")
        await joined(bob, room["id"])
        sending, deleting = await asyncio.gather(
            post_message(bob, room["id"], "are you there?"), delete_account(owner)
        )
        assert outcome(deleting) == (204, None), deleting.text
        assert outcome(sending) in [(201, None), (404, "room_not_found")], sending.text

        expect(await get_room(bob, room["id"]), 404, "room_not_found")
        expect(await get_history(bob, room["id"]), 404, "room_not_found")
        assert room["id"] not in await my_room_ids(bob)
        unread = expect(await bob.http.get("/api/unread"), 200)
        assert all(entry["room_id"] != room["id"] for entry in unread["rooms"])


async def test_3_6_race_room_upload_and_owner_account_deletion(make_client: ClientFactory) -> None:
    """3.6 / 2.1.5 / contract M08: an upload to a room while its owner deletes the account is 201 or 404
    room_not_found, never 500, and leaves no stored file behind."""
    owners = await people(make_client, "alice", "carol", "dave")
    (bob,) = await people(make_client, "bob")

    for index, owner in enumerate(owners):
        room = await create_room(owner, f"owned-{index}")
        await joined(bob, room["id"])
        before = stored_files()
        uploading, deleting = await asyncio.gather(
            upload(bob, room_upload_url(room["id"])), delete_account(owner)
        )
        assert outcome(deleting) == (204, None), deleting.text
        assert outcome(uploading) in [(201, None), (404, "room_not_found")], uploading.text
        assert_files_gone(stored_files() - before)


async def test_3_6_race_dialog_send_and_peer_account_deletion(make_client: ClientFactory) -> None:
    """3.6 / 2.1.5 / contract M08: a personal message to a peer who is deleting the account is 201 (then
    deleted with the dialog) or refused (404 user_not_found, as if the account were gone; 403 tolerated);
    never 500. Afterwards the dialog is gone and the peer is unknown."""
    peers = await people(make_client, "alice", "carol", "dave")
    (bob,) = await people(make_client, "bob")
    for peer in peers:
        await befriend(bob, peer)

    for peer in peers:
        sending, deleting = await asyncio.gather(post_dm(bob, peer.id, "hello?"), delete_account(peer))
        assert outcome(deleting) == (204, None), deleting.text
        assert outcome(sending) in [
            (201, None),
            (404, "user_not_found"),
            (403, "not_friends"),
            (403, "blocked"),
        ], sending.text

        expect(await bob.http.get(dialog_url(peer.id)), 404, "user_not_found")
        expect(await get_dm_history(bob, peer.id), 404, "user_not_found")
        assert all(d["peer"]["id"] != peer.id for d in await dialog_list(bob))


async def test_3_6_race_dialog_upload_and_peer_account_deletion(make_client: ClientFactory) -> None:
    """3.6 / contract M08: a dialog upload racing the peer's account deletion is 201 or refused (404
    user_not_found; 403 tolerated), never 500, and leaves no stored file behind."""
    peers = await people(make_client, "alice", "carol", "dave")
    (bob,) = await people(make_client, "bob")
    for peer in peers:
        await befriend(bob, peer)

    for peer in peers:
        before = stored_files()
        uploading, deleting = await asyncio.gather(upload(bob, dm_upload_url(peer.id)), delete_account(peer))
        assert outcome(deleting) == (204, None), deleting.text
        assert outcome(uploading) in [
            (201, None),
            (404, "user_not_found"),
            (403, "not_friends"),
            (403, "blocked"),
        ], uploading.text
        assert_files_gone(stored_files() - before)
        expect(await get_dm_history(bob, peer.id), 404, "user_not_found")


async def test_3_6_race_friend_request_and_account_deletion(make_client: ClientFactory) -> None:
    """3.6 / contract M08: a friend request to a user who is deleting the account is 201 (then removed) or
    404 user_not_found; no request to the deleted account is left."""
    targets = await people(make_client, "alice", "carol", "dave")
    (bob,) = await people(make_client, "bob")

    for target in targets:
        requesting, deleting = await asyncio.gather(
            send_request(bob, target.username), delete_account(target)
        )
        assert outcome(deleting) == (204, None), deleting.text
        assert outcome(requesting) in [(201, None), (404, "user_not_found")], requesting.text
        assert await outgoing_ids(bob) == []
        expect(await send_request(bob, target.username), 404, "user_not_found")


async def test_3_6_race_join_and_owner_account_deletion(make_client: ClientFactory) -> None:
    """3.6 / contract M08: joining a room while its owner deletes the account is 200 or 404 room_not_found;
    the joiner is not left a member of a deleted room."""
    owners = await people(make_client, "alice", "carol", "dave")
    (bob,) = await people(make_client, "bob")

    for index, owner in enumerate(owners):
        room = await create_room(owner, f"owned-{index}")
        joining, deleting = await asyncio.gather(join(bob, room["id"]), delete_account(owner))
        assert outcome(deleting) == (204, None), deleting.text
        assert outcome(joining) in [(200, None), (404, "room_not_found")], joining.text
        assert await my_room_ids(bob) == []
        expect(await get_room(bob, room["id"]), 404, "room_not_found")


async def test_3_6_race_member_sends_while_deleting_own_account(make_client: ClientFactory) -> None:
    """3.6 / 2.1.5: messages a member sends while deleting their own account are either accepted (and kept
    with author null) or refused; the room's history holds exactly the accepted ones, in id order."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])

    results = await asyncio.gather(
        *(post_message(bob, room["id"], f"m{i}") for i in range(3)),
        delete_account(bob),
        *(post_message(bob, room["id"], f"m{i}") for i in range(3, 6)),
    )
    assert outcome(results[3]) == (204, None), results[3].text
    accepted: list[int] = []
    for response in results[:3] + results[4:]:
        result = outcome(response)
        # After the deletion bob's browser is signed out, so a late send is 401; an early one is 201.
        assert result in [(201, None), (401, "not_authenticated"), (403, "not_a_member")], response.text
        if result[0] == 201:
            accepted.append(response.json()["id"])
    assert await history_ids(alice, room["id"]) == sorted(accepted)
    assert all(m["author"] is None for m in await history_items(alice, room["id"]))
