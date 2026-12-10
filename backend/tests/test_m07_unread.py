"""M07 acceptance tests: unread indicators over HTTP.

Requirements: 2.7.1 an unread indicator per room and per personal dialog, cleared when the user opens the
chat; 4.4 unread shown near room names and contact names (the counts are keyed by room id and by peer id);
2.5.6 (last sentence) messages sent to an offline user are persisted and delivered when the recipient next
opens the application (their counts are there on the next `GET /api/unread`).
Contract: docs/api.md, "M07 Unread indicators" (rooms from M03/M04, dialogs from M05).

The helpers at the top are shared by `test_m07_realtime.py` (import them from here).
Message ids come from one sequence for all chats and start at 1 in every test (tables are truncated with
RESTART IDENTITY), so an id like 1_000_000 is above every message of a test.
"""

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.helpers import bare_client, login
from tests.test_m03_rooms import (
    ClientFactory,
    Json,
    Person,
    ban,
    create_room,
    expect,
    invite,
    joined,
    leave,
    people,
    remove_member,
    unban,
)
from tests.test_m04_messages import delete_message, edit_message, room_with, send
from tests.test_m05_contacts import befriend, befriended, delete_dm, dm, edit_dm, unfriend, user_ban

CAP = 100  # contract: counts are capped at 100 ("100 or more")
FAR = 1_000_000  # a message id above every message of a test


# --- shared helpers ------------------------------------------------------------------------------


async def unread(who: Person) -> Json:
    """`GET /api/unread`, asserted 200 and shaped exactly like `UnreadCounts`."""
    counts: Json = expect(await who.http.get("/api/unread"), 200)
    assert set(counts) == {"rooms", "dialogs"}, counts
    for entry in counts["rooms"]:
        assert set(entry) == {"room_id", "count"}, counts
        assert isinstance(entry["room_id"], int) and isinstance(entry["count"], int), counts
        assert 0 < entry["count"] <= CAP, counts
    for entry in counts["dialogs"]:
        assert set(entry) == {"peer_id", "count"}, counts
        assert isinstance(entry["peer_id"], int) and isinstance(entry["count"], int), counts
        assert 0 < entry["count"] <= CAP, counts
    room_ids = [entry["room_id"] for entry in counts["rooms"]]
    peer_ids = [entry["peer_id"] for entry in counts["dialogs"]]
    assert len(room_ids) == len(set(room_ids)), counts
    assert len(peer_ids) == len(set(peer_ids)), counts
    return counts


async def room_counts(who: Person) -> dict[int, int]:
    """room_id -> unread count, for the rooms listed by `GET /api/unread`."""
    return {entry["room_id"]: entry["count"] for entry in (await unread(who))["rooms"]}


async def dialog_counts(who: Person) -> dict[int, int]:
    """peer_id -> unread count, for the dialogs listed by `GET /api/unread`."""
    return {entry["peer_id"]: entry["count"] for entry in (await unread(who))["dialogs"]}


def room_read_url(room_id: Any) -> str:
    return f"/api/rooms/{room_id}/read"


def dialog_read_url(peer_id: Any) -> str:
    return f"/api/dialogs/{peer_id}/read"


async def read_room(who: Person, room_id: Any, message_id: Any) -> httpx.Response:
    return await who.http.post(room_read_url(room_id), json={"message_id": message_id})


async def read_dialog(who: Person, peer_id: Any, message_id: Any) -> httpx.Response:
    return await who.http.post(dialog_read_url(peer_id), json={"message_id": message_id})


def count_of(response: httpx.Response) -> int:
    """A successful read: exactly `{"count": int}`; returns the count."""
    body: Json = expect(response, 200)
    assert set(body) == {"count"}, body
    count = body["count"]
    assert isinstance(count, int) and 0 <= count <= CAP, body
    return count


async def mark_room(who: Person, room_id: int, message_id: int) -> int:
    return count_of(await read_room(who, room_id, message_id))


async def mark_dialog(who: Person, peer_id: int, message_id: int) -> int:
    return count_of(await read_dialog(who, peer_id, message_id))


# --- 2.7.1 / 4.4 counts --------------------------------------------------------------------------


async def test_2_7_1_new_user_has_nothing_unread(make_client: ClientFactory) -> None:
    """2.7.1: a user with no chats gets empty lists."""
    (alice,) = await people(make_client, "alice")
    assert await unread(alice) == {"rooms": [], "dialogs": []}


async def test_2_7_1_and_4_4_room_messages_of_others_are_counted_per_room(make_client: ClientFactory) -> None:
    """2.7.1 / 4.4: each member's count for a room is the number of messages others wrote there; one's own
    messages are never counted. The entry is keyed by room id (shown next to the room name)."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    await send(bob, room["id"], "b1")
    await send(bob, room["id"], "b2")
    await send(carol, room["id"], "c1")
    await send(alice, room["id"], "a1")

    assert await unread(alice) == {"rooms": [{"room_id": room["id"], "count": 3}], "dialogs": []}
    assert await room_counts(bob) == {room["id"]: 2}
    assert await room_counts(carol) == {room["id"]: 3}


async def test_2_7_1_and_4_4_dialog_messages_of_the_peer_are_counted_per_contact(
    make_client: ClientFactory,
) -> None:
    """2.7.1 / 4.4: every message from the peer is unread until the user opens the dialog, from the very
    first one; the entry is keyed by the peer's user id (shown next to the contact name). The author's
    own messages are not unread for them."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    await dm(bob, alice, "one")
    await dm(bob, alice, "two")
    await dm(carol, alice, "three")
    await dm(alice, bob, "reply")

    assert (await unread(alice))["rooms"] == []
    assert await dialog_counts(alice) == {bob.id: 2, carol.id: 1}
    assert await dialog_counts(bob) == {alice.id: 1}
    assert await dialog_counts(carol) == {}


async def test_2_7_1_own_messages_are_never_unread(make_client: ClientFactory) -> None:
    """2.7.1: messages one wrote oneself never show as unread, in a room or in a dialog."""
    alice, bob = await befriended(make_client, "alice", "bob")
    room = await create_room(alice, "solo")
    for n in range(3):
        await send(alice, room["id"], f"note {n}")
        await dm(alice, bob, f"dm {n}")
    assert await unread(alice) == {"rooms": [], "dialogs": []}
    assert await dialog_counts(bob) == {alice.id: 3}


async def test_2_7_1_only_chats_with_unread_messages_are_listed(make_client: ClientFactory) -> None:
    """Contract: only chats with a count above 0 are listed; a room or dialog with nothing unread is absent,
    and a chat drops out of the list once read."""
    alice, bob = await befriended(make_client, "alice", "bob")
    quiet = await create_room(alice, "quiet")
    busy = await create_room(alice, "busy")
    await joined(bob, quiet["id"])
    await joined(bob, busy["id"])
    message = await send(alice, busy["id"], "hello")
    await dm(bob, alice, "hi")  # alice -> bob dialog: nothing unread for bob

    assert await room_counts(bob) == {busy["id"]: 1}
    assert await dialog_counts(bob) == {}
    assert await mark_room(bob, busy["id"], message["id"]) == 0
    assert await unread(bob) == {"rooms": [], "dialogs": []}


async def test_2_7_1_counts_cover_rooms_and_dialogs_together(make_client: ClientFactory) -> None:
    """2.7.1: one answer carries room and dialog counts side by side, each chat counted on its own."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    other = await create_room(carol, "other")
    await joined(alice, other["id"])
    await befriend(alice, bob)
    await send(bob, room["id"], "r1")
    await send(carol, other["id"], "o1")
    await send(carol, other["id"], "o2")
    await dm(bob, alice, "d1")

    assert await room_counts(alice) == {room["id"]: 1, other["id"]: 2}
    assert await dialog_counts(alice) == {bob.id: 1}


async def test_2_5_6_offline_user_sees_counts_when_they_next_open_the_app(make_client: ClientFactory) -> None:
    """2.5.6 / 2.7.1: messages sent while the recipient was signed out are counted from the database, so
    the counts are there when they sign in again."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    expect(await bob.http.post("/api/auth/logout"), 204)

    await send(alice, room["id"], "while you were away")
    await send(alice, room["id"], "still away?")
    await dm(alice, bob, "ping")

    expect(await bob.http.get("/api/unread"), 401, "not_authenticated")
    expect(await login(bob.http, "bob@example.com"), 200)
    assert await room_counts(bob) == {room["id"]: 2}
    assert await dialog_counts(bob) == {alice.id: 1}


async def test_2_7_1_editing_a_message_does_not_make_it_unread_again(make_client: ClientFactory) -> None:
    """2.7.1: unread is about new messages; an edit of a read message keeps it read."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    in_room = await send(bob, room["id"], "teh")
    in_dialog = await dm(bob, alice, "teh")
    assert await mark_room(alice, room["id"], in_room["id"]) == 0
    assert await mark_dialog(alice, bob.id, in_dialog["id"]) == 0

    expect(await edit_message(bob, room["id"], in_room["id"], "the"), 200)
    expect(await edit_dm(bob, alice.id, in_dialog["id"], "the"), 200)
    assert await unread(alice) == {"rooms": [], "dialogs": []}


# --- rooms: joining, leaving, bans ---------------------------------------------------------------


@pytest.mark.parametrize("visibility", ["public", "private"])
async def test_2_7_1_history_from_before_joining_is_not_unread(
    make_client: ClientFactory, visibility: str
) -> None:
    """Contract: joining a room sets the marker to its newest message, so older history is not unread
    (public join and private join by invitation alike); messages after the join are."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "history", visibility=visibility)
    for n in range(3):
        await send(alice, room["id"], f"old {n}")
    if visibility == "private":
        expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])
    assert await room_counts(bob) == {}

    await send(alice, room["id"], "new")
    assert await room_counts(bob) == {room["id"]: 1}


async def test_2_7_1_joining_an_empty_room_then_messages_arrive(make_client: ClientFactory) -> None:
    """Boundary: joining a room with no messages; the first message after the join is unread."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "empty")
    await joined(bob, room["id"])
    assert await room_counts(bob) == {}
    await send(alice, room["id"], "first")
    assert await room_counts(bob) == {room["id"]: 1}


async def test_2_7_1_rejoining_an_already_joined_room_keeps_the_count(make_client: ClientFactory) -> None:
    """Contract: joining a room one is already a member of is a no-op, so it does not clear the count."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await send(alice, room["id"], "one")
    await send(alice, room["id"], "two")
    await joined(bob, room["id"])
    assert await room_counts(bob) == {room["id"]: 2}


async def test_2_7_1_leaving_removes_the_room_and_rejoin_starts_at_newest(make_client: ClientFactory) -> None:
    """Contract: losing membership by leaving removes the room from the counts, also for messages sent
    after leaving; rejoining starts at the room's newest message."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await send(alice, room["id"], "before leaving")
    assert await room_counts(bob) == {room["id"]: 1}

    expect(await leave(bob, room["id"]), 204)
    assert await room_counts(bob) == {}
    await send(alice, room["id"], "while away")
    assert await room_counts(bob) == {}

    await joined(bob, room["id"])
    assert await room_counts(bob) == {}
    await send(alice, room["id"], "welcome back")
    assert await room_counts(bob) == {room["id"]: 1}


@pytest.mark.parametrize("how", ["remove_member", "ban"])
async def test_2_4_8_banned_user_loses_counts_and_after_unban_starts_at_newest(
    make_client: ClientFactory, how: str
) -> None:
    """2.4.8 / contract: removal and ban take the room out of the counts (no access to its messages);
    while banned nothing is counted; after the unban and a rejoin the marker starts at the newest
    message, so nothing sent meanwhile is unread."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await send(alice, room["id"], "before")
    assert await room_counts(bob) == {room["id"]: 1}

    if how == "remove_member":
        expect(await remove_member(alice, room["id"], bob.id), 204)
    else:
        expect(await ban(alice, room["id"], bob.id), 204)
    assert await room_counts(bob) == {}
    await send(alice, room["id"], "while banned")
    assert await room_counts(bob) == {}
    expect(await read_room(bob, room["id"], FAR), 403, "not_a_member")

    expect(await unban(alice, room["id"], bob.id), 204)
    assert await room_counts(bob) == {}  # unban does not re-add
    await joined(bob, room["id"])
    assert await room_counts(bob) == {}
    await send(alice, room["id"], "after")
    assert await room_counts(bob) == {room["id"]: 1}


async def test_2_4_6_deleted_room_disappears_from_counts(make_client: ClientFactory) -> None:
    """2.4.6 / contract: rooms are the caller's current rooms; a deleted room is no longer listed."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await send(alice, room["id"], "soon gone")
    assert await room_counts(bob) == {room["id"]: 1}
    expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 204)
    assert await room_counts(bob) == {}


# --- 2.7.1 clearing: the read marker -------------------------------------------------------------


async def test_2_7_1_opening_a_room_clears_its_indicator(make_client: ClientFactory) -> None:
    """2.7.1: marking the room read up to its newest message clears the count; a later message from
    someone else is unread again."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await send(bob, room["id"], "one")
    newest = await send(bob, room["id"], "two")
    assert await mark_room(alice, room["id"], newest["id"]) == 0
    assert await room_counts(alice) == {}

    await send(bob, room["id"], "three")
    assert await room_counts(alice) == {room["id"]: 1}


async def test_2_7_1_opening_a_dialog_clears_its_indicator(make_client: ClientFactory) -> None:
    """2.7.1: marking the dialog read up to its newest message clears the count; a later message from the
    peer is unread again."""
    alice, bob = await befriended(make_client, "alice", "bob")
    await dm(bob, alice, "one")
    newest = await dm(bob, alice, "two")
    assert await mark_dialog(alice, bob.id, newest["id"]) == 0
    assert await dialog_counts(alice) == {}

    await dm(bob, alice, "three")
    assert await dialog_counts(alice) == {bob.id: 1}


async def test_2_7_1_partial_read_counts_only_newer_messages(make_client: ClientFactory) -> None:
    """Contract: the answer is the unread count afterwards: messages by others above the marker. It
    matches GET /api/unread. Own messages above the marker do not count."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    sent = [await send(bob, room["id"], f"m{n}") for n in range(5)]
    await send(alice, room["id"], "mine, above the marker")
    assert await mark_room(alice, room["id"], sent[1]["id"]) == 3
    assert await room_counts(alice) == {room["id"]: 3}

    dms = [await dm(bob, alice, f"d{n}") for n in range(4)]
    await dm(alice, bob, "mine")
    assert await mark_dialog(alice, bob.id, dms[0]["id"]) == 3
    assert await dialog_counts(alice) == {bob.id: 3}


async def test_2_7_1_room_marker_is_clamped_to_the_newest_message(make_client: ClientFactory) -> None:
    """Contract: a marker beyond the room's newest message is stored as the newest message, so a message
    sent afterwards (with a smaller id than the requested marker) is still unread."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await send(bob, room["id"], "one")
    assert await mark_room(alice, room["id"], FAR) == 0
    later = await send(bob, room["id"], "two")
    assert later["id"] < FAR
    assert await room_counts(alice) == {room["id"]: 1}


async def test_2_7_1_room_marker_in_an_empty_room_is_clamped(make_client: ClientFactory) -> None:
    """Boundary: reading an empty room far ahead changes nothing; the first message is still unread."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "empty")
    await joined(bob, room["id"])
    assert await mark_room(bob, room["id"], FAR) == 0
    await send(alice, room["id"], "first")
    assert await room_counts(bob) == {room["id"]: 1}


async def test_2_7_1_dialog_marker_is_clamped_to_the_newest_message(make_client: ClientFactory) -> None:
    """Contract: the dialog marker is clamped to the dialog's newest message the same way."""
    alice, bob = await befriended(make_client, "alice", "bob")
    await dm(bob, alice, "one")
    assert await mark_dialog(alice, bob.id, FAR) == 0
    await dm(bob, alice, "two")
    assert await dialog_counts(alice) == {bob.id: 1}


async def test_2_7_1_dialog_marker_is_clamped_to_this_dialog_not_others(make_client: ClientFactory) -> None:
    """Contract: 'newest message' means the newest of this chat: a newer message elsewhere (ids are one
    sequence) does not let the marker skip ahead."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    await dm(bob, alice, "from bob")
    elsewhere = await dm(carol, alice, "from carol")
    assert await mark_dialog(alice, bob.id, elsewhere["id"]) == 0
    await dm(bob, alice, "from bob again")
    assert await dialog_counts(alice) == {bob.id: 1, carol.id: 1}


async def test_2_7_1_marker_never_moves_backwards(make_client: ClientFactory) -> None:
    """Contract: a marker only moves forward: reading an older id (or the same id) is a 200 that keeps the
    marker where it was."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    first = await send(bob, room["id"], "one")
    newest = await send(bob, room["id"], "two")
    assert await mark_room(alice, room["id"], newest["id"]) == 0
    assert await mark_room(alice, room["id"], first["id"]) == 0
    assert await mark_room(alice, room["id"], 1) == 0
    assert await mark_room(alice, room["id"], newest["id"]) == 0
    assert await room_counts(alice) == {}

    d1 = await dm(bob, alice, "one")
    d2 = await dm(bob, alice, "two")
    assert await mark_dialog(alice, bob.id, d2["id"]) == 0
    assert await mark_dialog(alice, bob.id, d1["id"]) == 0
    assert await dialog_counts(alice) == {}


async def test_2_7_1_message_id_need_not_exist_in_the_chat(make_client: ClientFactory) -> None:
    """Contract: `message_id` need not exist: an id from another chat (between this chat's messages) sets
    the marker to that id, so only this chat's messages above it are unread."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    other = await create_room(carol, "elsewhere")
    await send(bob, room["id"], "m1")
    foreign = await send(carol, other["id"], "not in alice's room")
    await send(bob, room["id"], "m2")
    await send(bob, room["id"], "m3")
    assert await mark_room(alice, room["id"], foreign["id"]) == 2
    assert await room_counts(alice) == {room["id"]: 2}


async def test_2_5_5_deleted_unread_messages_are_not_counted(make_client: ClientFactory) -> None:
    """Contract / 2.5.5: deleted messages are not counted, whether the author or a room admin deleted them,
    in rooms and in dialogs."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    await befriend(bob, carol)
    first = await send(bob, room["id"], "one")
    second = await send(bob, room["id"], "two")
    await send(bob, room["id"], "three")
    assert await room_counts(carol) == {room["id"]: 3}
    expect(await delete_message(bob, room["id"], first["id"]), 204)  # author
    expect(await delete_message(alice, room["id"], second["id"]), 204)  # admin (owner)
    assert await room_counts(carol) == {room["id"]: 1}

    d1 = await dm(bob, carol, "one")
    await dm(bob, carol, "two")
    expect(await delete_dm(bob, carol.id, d1["id"]), 204)
    assert await dialog_counts(carol) == {bob.id: 1}


async def test_2_5_5_dialog_whose_unread_messages_were_all_deleted_is_not_listed(
    make_client: ClientFactory,
) -> None:
    """Contract: deleting every unread message brings the count to 0, so the dialog is not listed."""
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm(bob, alice, "oops")
    expect(await delete_dm(bob, alice.id, message["id"]), 204)
    assert await dialog_counts(alice) == {}


async def test_2_7_1_counts_are_capped_at_100(make_client: ClientFactory) -> None:
    """Contract: counts are capped at 100 ("100 or more"). Boundaries: 101 unread -> 100, exactly 100 ->
    100, 99 -> 99. The cap applies to the read answer and to GET /api/unread."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    sent = [await send(bob, room["id"], f"m{n}") for n in range(CAP + 1)]
    assert await room_counts(alice) == {room["id"]: CAP}
    assert await mark_room(alice, room["id"], sent[0]["id"]) == CAP  # 100 left
    assert await room_counts(alice) == {room["id"]: CAP}
    assert await mark_room(alice, room["id"], sent[1]["id"]) == CAP - 1  # 99 left
    assert await room_counts(alice) == {room["id"]: CAP - 1}


async def test_2_7_1_dialog_counts_are_capped_at_100(make_client: ClientFactory) -> None:
    """Contract: the cap of 100 applies to dialogs too."""
    alice, bob = await befriended(make_client, "alice", "bob")
    for n in range(CAP + 1):
        await dm(bob, alice, f"m{n}")
    assert await dialog_counts(alice) == {bob.id: CAP}
    assert count_of(await read_dialog(alice, bob.id, 1)) == CAP


# --- dialogs: no dialog yet, frozen dialogs ------------------------------------------------------


async def test_2_7_1_dialog_read_without_a_dialog_is_count_0_and_changes_nothing(
    make_client: ClientFactory,
) -> None:
    """Contract: reading a dialog that does not exist yet (also between strangers) is 200 with count 0 and
    sets no marker: the peer's first later message is still unread."""
    alice, bob = await people(make_client, "alice", "bob")
    assert await mark_dialog(alice, bob.id, FAR) == 0
    assert await dialog_counts(alice) == {}
    await befriend(alice, bob)
    await dm(bob, alice, "first")
    assert await dialog_counts(alice) == {bob.id: 1}


@pytest.mark.parametrize("how", ["reader_bans_peer", "peer_bans_reader", "unfriended"])
async def test_2_3_5_frozen_dialog_still_counts_and_can_be_read(make_client: ClientFactory, how: str) -> None:
    """2.3.5 / contract: markers survive unfriending and bans; the frozen history's unread messages are
    still counted, and the dialog can still be marked read."""
    alice, bob = await befriended(make_client, "alice", "bob")
    await dm(bob, alice, "one")
    newest = await dm(bob, alice, "two")
    if how == "reader_bans_peer":
        expect(await user_ban(alice, bob.id), 204)
    elif how == "peer_bans_reader":
        expect(await user_ban(bob, alice.id), 204)
    else:
        expect(await unfriend(alice, bob.id), 204)

    assert await dialog_counts(alice) == {bob.id: 2}
    assert await mark_dialog(alice, bob.id, newest["id"]) == 0
    assert await dialog_counts(alice) == {}


async def test_2_3_5_read_marker_survives_a_ban_and_refriending(make_client: ClientFactory) -> None:
    """Contract: markers survive bans: after an unban and new friendship, read messages stay read and only
    new ones count."""
    alice, bob = await befriended(make_client, "alice", "bob")
    await dm(bob, alice, "one")
    newest = await dm(bob, alice, "two")
    assert await mark_dialog(alice, bob.id, newest["id"]) == 0
    expect(await user_ban(alice, bob.id), 204)
    expect(await alice.http.delete(f"/api/user-bans/{bob.id}"), 204)
    await befriend(alice, bob)
    assert await dialog_counts(alice) == {}
    await dm(bob, alice, "three")
    assert await dialog_counts(alice) == {bob.id: 1}


# --- isolation -----------------------------------------------------------------------------------


async def test_2_7_1_one_users_read_does_not_change_anothers_counts(make_client: ClientFactory) -> None:
    """2.7.1: markers are per user: alice opening a chat clears only her indicator, not carol's (same
    room) nor carol's dialog with the same peer, and not the peer's own count for alice's messages."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    await befriend(bob, alice)
    await befriend(bob, carol)
    newest = await send(bob, room["id"], "one")
    to_alice = await dm(bob, alice, "for alice")
    await dm(bob, carol, "for carol")
    await dm(alice, bob, "for bob")

    assert await mark_room(alice, room["id"], newest["id"]) == 0
    assert await mark_dialog(alice, bob.id, to_alice["id"]) == 0

    assert await unread(alice) == {"rooms": [], "dialogs": []}
    assert await room_counts(carol) == {room["id"]: 1}
    assert await dialog_counts(carol) == {bob.id: 1}
    assert await dialog_counts(bob) == {alice.id: 1}


async def test_2_7_1_reading_one_chat_does_not_clear_another(make_client: ClientFactory) -> None:
    """2.7.1: a read marks one chat only: other rooms and dialogs keep their counts, even when the
    message_id given is above their messages."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    other = await create_room(bob, "other")
    await joined(alice, other["id"])
    await befriend(alice, bob)
    await send(bob, other["id"], "other room")
    await dm(bob, alice, "dialog")
    newest = await send(bob, room["id"], "this room")

    assert await mark_room(alice, room["id"], newest["id"]) == 0
    assert await room_counts(alice) == {other["id"]: 1}
    assert await dialog_counts(alice) == {bob.id: 1}


# --- errors and check order ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("GET", "/api/unread", None),
        ("POST", "/api/rooms/1/read", {"message_id": 1}),
        ("POST", "/api/dialogs/1/read", {"message_id": 1}),
        ("POST", "/api/rooms/0/read", {"message_id": 0}),  # 401 comes before 422
        ("POST", "/api/dialogs/0/read", {}),
    ],
)
async def test_unread_routes_need_a_session(
    make_client: ClientFactory, method: str, url: str, body: Json | None
) -> None:
    """Contract: all M07 routes are auth: 401 not_authenticated without a session, before validation."""
    anonymous = make_client()
    expect(await anonymous.request(method, url, json=body), 401, "not_authenticated")


async def test_read_routes_need_the_csrf_header(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: POSTs without the CSRF header are 403 csrf_check_failed and move no marker."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    newest = await send(bob, room["id"], "room")
    in_dialog = await dm(bob, alice, "dialog")
    async with bare_client(app) as browser:
        browser.cookies = alice.http.cookies
        response = await browser.post(room_read_url(room["id"]), json={"message_id": newest["id"]})
        expect(response, 403, "csrf_check_failed")
        response = await browser.post(dialog_read_url(bob.id), json={"message_id": in_dialog["id"]})
        expect(response, 403, "csrf_check_failed")
    assert await room_counts(alice) == {room["id"]: 1}
    assert await dialog_counts(alice) == {bob.id: 1}


BAD_BODIES: list[Any] = [
    {"message_id": 0},
    {"message_id": -1},
    {},
    {"message_id": None},
    {"message_id": "abc"},
    {"message_id": 1.5},
]


@pytest.mark.parametrize("body", BAD_BODIES)
async def test_room_read_validates_message_id(make_client: ClientFactory, body: Any) -> None:
    """Contract: message_id is an integer >= 1 (0, negative, missing, null, not a number: 422); 422 comes
    before the room checks (a missing room still answers 422)."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await send(bob, room["id"], "x")
    expect(await alice.http.post(room_read_url(room["id"]), json=body), 422)
    expect(await alice.http.post(room_read_url(FAR), json=body), 422)
    assert await room_counts(alice) == {room["id"]: 1}


@pytest.mark.parametrize("body", BAD_BODIES)
async def test_dialog_read_validates_message_id(make_client: ClientFactory, body: Any) -> None:
    """Contract: same body rule for dialogs; 422 comes before cannot_target_self and user_not_found."""
    alice, bob = await befriended(make_client, "alice", "bob")
    await dm(bob, alice, "x")
    expect(await alice.http.post(dialog_read_url(bob.id), json=body), 422)
    expect(await alice.http.post(dialog_read_url(alice.id), json=body), 422)
    expect(await alice.http.post(dialog_read_url(FAR), json=body), 422)
    assert await dialog_counts(alice) == {bob.id: 1}


@pytest.mark.parametrize("bad", ["0", "-1", "abc", "1.5"])
async def test_read_routes_validate_path_ids(make_client: ClientFactory, bad: str) -> None:
    """Contract: path ids are integers >= 1, else 422."""
    (alice,) = await people(make_client, "alice")
    expect(await alice.http.post(room_read_url(bad), json={"message_id": 1}), 422)
    expect(await alice.http.post(dialog_read_url(bad), json={"message_id": 1}), 422)


async def test_room_read_errors(make_client: ClientFactory) -> None:
    """Contract (as in M04): 404 room_not_found for a missing room and for a private room the caller is not
    a member of (also with a pending invitation); 403 not_a_member for a public room."""
    alice, bob = await people(make_client, "alice", "bob")
    public = await create_room(alice, "public-room")
    private = await create_room(alice, "private-room", visibility="private")
    await send(alice, public["id"], "x")
    await send(alice, private["id"], "y")

    expect(await read_room(bob, FAR, 1), 404, "room_not_found")
    expect(await read_room(bob, private["id"], 1), 404, "room_not_found")
    expect(await invite(alice, private["id"], "bob"), 204)
    expect(await read_room(bob, private["id"], 1), 404, "room_not_found")
    expect(await read_room(bob, public["id"], 1), 403, "not_a_member")
    assert await room_counts(bob) == {}


async def test_dialog_read_errors(make_client: ClientFactory) -> None:
    """Contract: 409 cannot_target_self (peer is the caller), then 404 user_not_found."""
    (alice,) = await people(make_client, "alice")
    expect(await read_dialog(alice, alice.id, 1), 409, "cannot_target_self")
    expect(await read_dialog(alice, FAR, 1), 404, "user_not_found")
