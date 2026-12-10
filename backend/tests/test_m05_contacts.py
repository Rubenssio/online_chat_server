"""M05 acceptance tests: friends, friend requests, user-to-user bans, and the room invitation change.

Requirements: 2.3.1 friend list, 2.3.2 sending friend requests (by username, also from a room's member
list, optional text), 2.3.3 confirmation by the recipient, 2.3.4 removing friends, 2.3.5 user-to-user ban,
2.3.6 personal messaging only between friends who have not banned each other, 3.6 consistency (friend
requests, acceptance, removal and bans of one pair are serialized).
Contract: docs/api.md, "M05 Contacts and personal dialogs" (and "Room invitations (change to M03)").

The helpers at the top are shared with `test_m05_dialogs.py` and `test_m05_realtime.py` (import them from
here). Each user is a separate browser from `make_client`; a test registers at most 10 users (rate limit).
"""

import asyncio
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.helpers import bare_client
from tests.test_m03_rooms import (
    ClientFactory,
    Json,
    Person,
    ban,
    create_room,
    expect,
    invitation_list,
    invite,
    is_iso_datetime,
    joined,
    member_list,
    people,
)
from tests.test_m04_messages import MESSAGE_KEYS, REPLY_KEYS

FRIEND_KEYS = {"user", "since"}
REQUEST_KEYS = {"user", "text", "created_at"}
USER_BAN_KEYS = {"user", "created_at"}
DIALOG_KEYS = {"peer", "state", "last_message_id"}
MAX_REQUEST_TEXT = 500
_UNSET: Any = object()


# --- shared helpers: friends and requests --------------------------------------------------------


async def send_request(who: Person, username: Any, text: Any = _UNSET) -> httpx.Response:
    """POST /api/friend-requests; `text` is left out of the body unless given."""
    body: Json = {"username": username}
    if text is not _UNSET:
        body["text"] = text
    return await who.http.post("/api/friend-requests", json=body)


async def request_friend(who: Person, target: Person, text: Any = _UNSET) -> None:
    """Send a request that must end up pending."""
    assert expect(await send_request(who, target.username, text), 201) == {"status": "pending"}


async def accept(who: Person, sender_id: int) -> httpx.Response:
    return await who.http.post(f"/api/friend-requests/{sender_id}/accept")


async def drop_request(who: Person, other_id: int) -> httpx.Response:
    """DELETE /api/friend-requests/{id}: decline an incoming or cancel an outgoing request."""
    return await who.http.delete(f"/api/friend-requests/{other_id}")


async def befriend(a: Person, b: Person) -> None:
    """`a` asks, `b` accepts: they are friends."""
    await request_friend(a, b)
    expect(await accept(b, a.id), 204)


async def befriended(make_client: ClientFactory, *usernames: str) -> list[Person]:
    """Register `usernames`; the first one becomes friends with each of the others."""
    users = await people(make_client, *usernames)
    for other in users[1:]:
        await befriend(users[0], other)
    return users


async def unfriend(who: Person, other_id: int) -> httpx.Response:
    return await who.http.delete(f"/api/friends/{other_id}")


async def friend_list(who: Person) -> list[Json]:
    friends: list[Json] = expect(await who.http.get("/api/friends"), 200)
    for friend in friends:
        assert set(friend) == FRIEND_KEYS, friend
        assert set(friend["user"]) == {"id", "username"}, friend
        assert is_iso_datetime(friend["since"]), friend
    return friends


async def friend_ids(who: Person) -> list[int]:
    return [friend["user"]["id"] for friend in await friend_list(who)]


async def request_lists(who: Person) -> Json:
    """`{"incoming": [FriendRequest], "outgoing": [FriendRequest]}`, asserted well formed."""
    lists: Json = expect(await who.http.get("/api/friend-requests"), 200)
    assert set(lists) == {"incoming", "outgoing"}, lists
    for request in lists["incoming"] + lists["outgoing"]:
        assert set(request) == REQUEST_KEYS, request
        assert set(request["user"]) == {"id", "username"}, request
        assert isinstance(request["text"], str), request
        assert is_iso_datetime(request["created_at"]), request
    return lists


async def incoming_ids(who: Person) -> list[int]:
    return [r["user"]["id"] for r in (await request_lists(who))["incoming"]]


async def outgoing_ids(who: Person) -> list[int]:
    return [r["user"]["id"] for r in (await request_lists(who))["outgoing"]]


async def assert_no_requests(*who: Person) -> None:
    for person in who:
        assert await request_lists(person) == {"incoming": [], "outgoing": []}, person.username


# --- shared helpers: user bans -------------------------------------------------------------------


async def user_ban(who: Person, user_id: Any) -> httpx.Response:
    return await who.http.post("/api/user-bans", json={"user_id": user_id})


async def user_unban(who: Person, user_id: int) -> httpx.Response:
    return await who.http.delete(f"/api/user-bans/{user_id}")


async def user_ban_list(who: Person) -> list[Json]:
    bans: list[Json] = expect(await who.http.get("/api/user-bans"), 200)
    for entry in bans:
        assert set(entry) == USER_BAN_KEYS, entry
        assert set(entry["user"]) == {"id", "username"}, entry
        assert is_iso_datetime(entry["created_at"]), entry
    return bans


# --- shared helpers: dialogs ---------------------------------------------------------------------


def dialog_url(peer_id: Any) -> str:
    return f"/api/dialogs/{peer_id}"


def dm_url(peer_id: Any) -> str:
    return f"/api/dialogs/{peer_id}/messages"


def dm_message_url(peer_id: Any, message_id: Any) -> str:
    return f"/api/dialogs/{peer_id}/messages/{message_id}"


def assert_dm_shape(message: Json) -> None:
    """A dialog `Message`: the M04 fields, with `room_id` null."""
    assert set(message) == MESSAGE_KEYS, message
    assert isinstance(message["id"], int)
    assert message["room_id"] is None, message
    assert isinstance(message["text"], str)
    assert is_iso_datetime(message["created_at"]), message
    assert message["edited_at"] is None or is_iso_datetime(message["edited_at"]), message
    author = message["author"]
    assert author is None or set(author) == {"id", "username"}, message
    reply = message["reply_to"]
    if reply is not None:
        assert set(reply) == REPLY_KEYS, message


def assert_dialog_shape(dialog: Json) -> None:
    assert set(dialog) == DIALOG_KEYS, dialog
    assert set(dialog["peer"]) == {"id", "username"}, dialog
    assert dialog["state"] in {"active", "not_friends", "blocked"}, dialog
    assert dialog["last_message_id"] is None or isinstance(dialog["last_message_id"], int), dialog


async def post_dm(
    who: Person, peer_id: Any, text: Any = "hello", reply_to_id: Any = _UNSET
) -> httpx.Response:
    body: Json = {"text": text}
    if reply_to_id is not _UNSET:
        body["reply_to_id"] = reply_to_id
    return await who.http.post(dm_url(peer_id), json=body)


async def dm(who: Person, peer: Person, text: str = "hello", reply_to_id: int | None = None) -> Json:
    """Send a personal message and assert success; returns the Message."""
    response = await post_dm(who, peer.id, text, _UNSET if reply_to_id is None else reply_to_id)
    message: Json = expect(response, 201)
    assert_dm_shape(message)
    return message


async def edit_dm(who: Person, peer_id: Any, message_id: Any, text: Any) -> httpx.Response:
    return await who.http.patch(dm_message_url(peer_id, message_id), json={"text": text})


async def delete_dm(who: Person, peer_id: Any, message_id: Any) -> httpx.Response:
    return await who.http.delete(dm_message_url(peer_id, message_id))


async def get_dm_history(who: Person, peer_id: Any, **params: str | int) -> httpx.Response:
    return await who.http.get(dm_url(peer_id), params=params)


async def dm_history(who: Person, peer_id: int, **params: str | int) -> Json:
    page: Json = expect(await get_dm_history(who, peer_id, **params), 200)
    assert set(page) == {"items", "has_more"}, page
    assert isinstance(page["has_more"], bool)
    for message in page["items"]:
        assert_dm_shape(message)
    return page


async def dm_items(who: Person, peer_id: int, **params: str | int) -> list[Json]:
    items: list[Json] = (await dm_history(who, peer_id, **params))["items"]
    return items


async def dm_ids(who: Person, peer_id: int, **params: str | int) -> list[int]:
    return [message["id"] for message in await dm_items(who, peer_id, **params)]


async def dialog(who: Person, peer_id: int) -> Json:
    found: Json = expect(await who.http.get(dialog_url(peer_id)), 200)
    assert_dialog_shape(found)
    return found


async def dialog_state(who: Person, peer_id: int) -> str:
    state: str = (await dialog(who, peer_id))["state"]
    return state


async def dialog_list(who: Person) -> list[Json]:
    dialogs: list[Json] = expect(await who.http.get("/api/dialogs"), 200)
    for found in dialogs:
        assert_dialog_shape(found)
    return dialogs


async def assert_pair_state(a: Person, b: Person, state: str) -> None:
    """Both sides see the same dialog state."""
    assert await dialog_state(a, b.id) == state, f"{a.username} -> {b.username}"
    assert await dialog_state(b, a.id) == state, f"{b.username} -> {a.username}"


# --- 2.3.1 friend list ---------------------------------------------------------------------------


async def test_2_3_1_new_user_has_empty_contact_lists(make_client: ClientFactory) -> None:
    """2.3.1: every user has a personal friend list; a new user has no friends, requests or bans."""
    (alice,) = await people(make_client, "alice")
    assert await friend_list(alice) == []
    await assert_no_requests(alice)
    assert await user_ban_list(alice) == []


async def test_2_3_1_friend_list_is_personal_and_symmetric(make_client: ClientFactory) -> None:
    """2.3.1: friendship is symmetric (both list each other, with the same `since`); a third user's list
    is unaffected."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    await befriend(alice, bob)

    alice_friends = await friend_list(alice)
    bob_friends = await friend_list(bob)
    assert [f["user"] for f in alice_friends] == [bob.ref]
    assert [f["user"] for f in bob_friends] == [alice.ref]
    assert alice_friends[0]["since"] == bob_friends[0]["since"]
    assert await friend_list(carol) == []


async def test_2_3_1_friend_list_ordered_by_username_case_insensitively(make_client: ClientFactory) -> None:
    """Contract: GET /api/friends is ordered by username case-insensitively (names shown as typed)."""
    zoe, carol, bob, ann = await befriended(make_client, "zoe", "carol", "Bob", "ann")
    assert [f["user"] for f in await friend_list(zoe)] == [ann.ref, bob.ref, carol.ref]


# --- 2.3.2 sending friend requests ---------------------------------------------------------------


async def test_2_3_2_request_by_username_is_pending_for_both_sides(make_client: ClientFactory) -> None:
    """2.3.2: a request by username is 201 {"status": "pending"}; the sender sees it as outgoing (user =
    recipient), the recipient as incoming (user = sender), with text "" when none was given."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    assert expect(await send_request(alice, "bob"), 201) == {"status": "pending"}

    alice_lists = await request_lists(alice)
    bob_lists = await request_lists(bob)
    assert alice_lists["incoming"] == []
    assert [(r["user"], r["text"]) for r in alice_lists["outgoing"]] == [(bob.ref, "")]
    assert bob_lists["outgoing"] == []
    assert [(r["user"], r["text"]) for r in bob_lists["incoming"]] == [(alice.ref, "")]
    assert alice_lists["outgoing"][0]["created_at"] == bob_lists["incoming"][0]["created_at"]
    await assert_no_requests(carol)


async def test_2_3_2_username_is_matched_case_insensitively(make_client: ClientFactory) -> None:
    """Contract: the target username is matched case-insensitively; the UserRef shows it as registered."""
    alice, bob = await people(make_client, "alice", "Bob")
    expect(await send_request(alice, "bOB"), 201)
    assert await outgoing_ids(alice) == [bob.id]
    assert (await request_lists(alice))["outgoing"][0]["user"] == {"id": bob.id, "username": "Bob"}


async def test_2_3_2_request_from_room_member_list(make_client: ClientFactory) -> None:
    """2.3.2: a user can send a request to someone found in a room's member list (by that username)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    usernames = [m["username"] for m in await member_list(alice, room["id"]) if m["id"] != alice.id]
    assert usernames == ["bob"]
    expect(await send_request(alice, usernames[0]), 201)
    assert await incoming_ids(bob) == [alice.id]


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ("Hi, it's Alice from the lobby", "Hi, it's Alice from the lobby"),
        ("line one\nline two", "line one\nline two"),
        ("  padded  ", "padded"),  # trimmed
        ("\n  hello\n\n", "hello"),  # trimmed, newlines included
        ("   ", ""),  # only whitespace: trimmed to empty, which is the default
        ("", ""),
        ("Привет 😀👍 世界", "Привет 😀👍 世界"),
    ],
)
async def test_2_3_2_request_text_is_optional_and_trimmed(
    make_client: ClientFactory, sent: str, stored: str
) -> None:
    """2.3.2: a request may include optional text; it is trimmed, may be multiline and any Unicode."""
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(alice, bob, sent)
    assert [r["text"] for r in (await request_lists(bob))["incoming"]] == [stored]
    assert [r["text"] for r in (await request_lists(alice))["outgoing"]] == [stored]


@pytest.mark.parametrize(
    "text",
    [
        "a" * MAX_REQUEST_TEXT,
        "😀" * MAX_REQUEST_TEXT,  # 500 characters (2000 bytes): the limit counts characters
        "é" * MAX_REQUEST_TEXT,
        ("x\n" * (MAX_REQUEST_TEXT // 2))[:-1] + "y",  # 500 characters with newlines
    ],
)
async def test_2_3_2_request_text_of_500_characters_is_accepted(
    make_client: ClientFactory, text: str
) -> None:
    """Contract boundary: request text of exactly 500 characters is accepted and stored."""
    assert len(text) == MAX_REQUEST_TEXT
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(alice, bob, text)
    assert [r["text"] for r in (await request_lists(bob))["incoming"]] == [text]


@pytest.mark.parametrize(
    "text",
    [
        "a" * (MAX_REQUEST_TEXT + 1),
        "😀" * (MAX_REQUEST_TEXT + 1),
        "tab\tinside",  # Cc other than \n
        "carriage\rreturn",
        "nul\x00byte",
        "bell\x07",
        "\x1b[31mred",
        "del\x7f",
        "c1\x85control",
    ],
)
async def test_2_3_2_request_text_rules_are_enforced(make_client: ClientFactory, text: str) -> None:
    """Contract forbidden cases: text over 500 characters, or with a control character other than \\n,
    is 422 and no request is created."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await send_request(alice, "bob", text), 422)
    await assert_no_requests(alice, bob)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"username": None},
        {"username": 5},
        {"username": ["bob"]},
        {"username": "b" * 65},
        {"username": "bob", "text": 5},
        {"username": "bob", "text": ["hi"]},
    ],
)
async def test_2_3_2_malformed_request_body_is_422(make_client: ClientFactory, body: Json) -> None:
    """Contract: `username` is a required string of at most 64 characters, `text` an optional string;
    otherwise 422 and nothing is created."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await alice.http.post("/api/friend-requests", json=body), 422)
    await assert_no_requests(alice, bob)


async def test_2_3_2_username_length_boundary(make_client: ClientFactory) -> None:
    """Contract boundary: a 64-character username is valid input (unknown user -> 404); 65 is 422."""
    (alice,) = await people(make_client, "alice")
    expect(await send_request(alice, "u" * 64), 404, "user_not_found")
    expect(await send_request(alice, "u" * 65), 422)


async def test_2_3_2_request_errors(make_client: ClientFactory) -> None:
    """Contract errors: unknown user -> 404 user_not_found; oneself (any case) -> 409 cannot_target_self;
    an existing friend, either direction -> 409 already_friends. None of them creates a request."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await send_request(alice, "nobody"), 404, "user_not_found")
    expect(await send_request(alice, "alice"), 409, "cannot_target_self")
    expect(await send_request(alice, "ALICE"), 409, "cannot_target_self")

    await befriend(alice, bob)
    expect(await send_request(alice, "bob"), 409, "already_friends")
    expect(await send_request(bob, "alice"), 409, "already_friends")
    await assert_no_requests(alice, bob)
    assert await friend_ids(alice) == [bob.id]


async def test_2_3_2_request_check_order(make_client: ClientFactory) -> None:
    """Contract order: 422 (body) comes before user_not_found and cannot_target_self; user_not_found
    applies before anything about the pair."""
    (alice,) = await people(make_client, "alice")
    expect(await send_request(alice, "nobody", "x" * (MAX_REQUEST_TEXT + 1)), 422)
    expect(await send_request(alice, "alice", "x" * (MAX_REQUEST_TEXT + 1)), 422)
    expect(await send_request(alice, "alice", "bad\x00"), 422)
    expect(await send_request(alice, "nobody", "fine"), 404, "user_not_found")


async def test_2_3_2_sending_again_while_pending_is_a_no_op(make_client: ClientFactory) -> None:
    """Contract: sending again while a request is pending is 201 pending and keeps the original text and
    time; there is still exactly one request."""
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(alice, bob, "first")
    before = await request_lists(bob)

    assert expect(await send_request(alice, "bob", "second"), 201) == {"status": "pending"}
    after = await request_lists(bob)
    assert after == before
    assert [r["text"] for r in after["incoming"]] == ["first"]
    assert len((await request_lists(alice))["outgoing"]) == 1


async def test_2_3_2_requests_listed_newest_first(make_client: ClientFactory) -> None:
    """Contract: incoming and outgoing lists are each newest first."""
    alice, bob, carol, dave, eve = await people(make_client, "alice", "bob", "carol", "dave", "eve")
    await request_friend(alice, bob)
    await request_friend(alice, carol)
    await request_friend(dave, alice)
    await request_friend(eve, alice)

    lists = await request_lists(alice)
    assert [r["user"] for r in lists["outgoing"]] == [carol.ref, bob.ref]
    assert [r["user"] for r in lists["incoming"]] == [eve.ref, dave.ref]


async def test_2_3_2_crossing_requests_make_friends_at_once(make_client: ClientFactory) -> None:
    """Contract: if B has a pending request to A and A sends one to B, both asked: 201 {"status":
    "friends"}, they are friends and no request remains either way."""
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(bob, alice, "hi alice")

    assert expect(await send_request(alice, "bob"), 201) == {"status": "friends"}
    assert await friend_ids(alice) == [bob.id]
    assert await friend_ids(bob) == [alice.id]
    await assert_no_requests(alice, bob)


async def test_2_3_2_one_user_may_have_requests_with_many_users(make_client: ClientFactory) -> None:
    """2.3.2: requests are per pair; one user may have several pending at once in both directions."""
    alice, bob, carol, dave = await people(make_client, "alice", "bob", "carol", "dave")
    await request_friend(alice, bob)
    await request_friend(alice, carol)
    await request_friend(dave, alice)
    assert sorted(await outgoing_ids(alice)) == sorted([bob.id, carol.id])
    assert await incoming_ids(alice) == [dave.id]
    assert await incoming_ids(bob) == [alice.id]
    assert await incoming_ids(carol) == [alice.id]


# --- 2.3.3 confirmation --------------------------------------------------------------------------


async def test_2_3_3_request_alone_does_not_make_friends(make_client: ClientFactory) -> None:
    """2.3.3: adding a friend requires the recipient's confirmation: while the request is pending neither
    lists the other as a friend and the dialog is not_friends (no personal messages, 2.3.6)."""
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(alice, bob)
    assert await friend_list(alice) == []
    assert await friend_list(bob) == []
    await assert_pair_state(alice, bob, "not_friends")
    expect(await post_dm(alice, bob.id, "hi"), 403, "not_friends")


async def test_2_3_3_recipient_accepts(make_client: ClientFactory) -> None:
    """2.3.3: the recipient accepts: 204, both are friends, the request is gone on both sides, and the
    dialog becomes active."""
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(alice, bob, "let's be friends")

    expect(await accept(bob, alice.id), 204)
    assert [f["user"] for f in await friend_list(alice)] == [bob.ref]
    assert [f["user"] for f in await friend_list(bob)] == [alice.ref]
    await assert_no_requests(alice, bob)
    await assert_pair_state(alice, bob, "active")


async def test_2_3_3_sender_cannot_accept_own_request(make_client: ClientFactory) -> None:
    """2.3.3 forbidden case: only the recipient confirms. The sender accepting their own outgoing request
    is 404 request_not_found and the request stays pending."""
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(alice, bob)
    expect(await accept(alice, bob.id), 404, "request_not_found")
    assert await friend_list(alice) == []
    assert await outgoing_ids(alice) == [bob.id]


async def test_2_3_3_third_user_cannot_accept(make_client: ClientFactory) -> None:
    """2.3.3 forbidden case: a third user cannot accept a request that was not sent to them."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    await request_friend(alice, bob)
    expect(await accept(carol, alice.id), 404, "request_not_found")
    assert await friend_list(alice) == []
    assert await friend_list(carol) == []
    assert await incoming_ids(bob) == [alice.id]


async def test_2_3_3_accept_errors(make_client: ClientFactory) -> None:
    """Contract: accepting without a pending incoming request (none ever, unknown user, oneself, twice)
    is 404 request_not_found; bad path ids are 422."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    expect(await accept(bob, alice.id), 404, "request_not_found")
    expect(await accept(bob, carol.id + 1000), 404, "request_not_found")
    expect(await accept(bob, bob.id), 404, "request_not_found")

    await request_friend(alice, bob)
    expect(await accept(bob, alice.id), 204)
    expect(await accept(bob, alice.id), 404, "request_not_found")

    for bad in ("0", "-1", "abc", "1.5"):
        expect(await bob.http.post(f"/api/friend-requests/{bad}/accept"), 422)


async def test_2_3_3_recipient_declines(make_client: ClientFactory) -> None:
    """2.3.3: the recipient declines: 204, the request is gone for both sides, they are not friends; the
    sender may ask again later."""
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(alice, bob)

    expect(await drop_request(bob, alice.id), 204)
    await assert_no_requests(alice, bob)
    assert await friend_list(alice) == []
    expect(await accept(bob, alice.id), 404, "request_not_found")

    await request_friend(alice, bob, "second try")
    assert await incoming_ids(bob) == [alice.id]


async def test_2_3_3_sender_cancels(make_client: ClientFactory) -> None:
    """Contract: the sender cancels their outgoing request with the same route: 204, gone for both."""
    alice, bob = await people(make_client, "alice", "bob")
    await request_friend(alice, bob)

    expect(await drop_request(alice, bob.id), 204)
    await assert_no_requests(alice, bob)
    expect(await accept(bob, alice.id), 404, "request_not_found")


async def test_2_3_3_decline_errors(make_client: ClientFactory) -> None:
    """Contract: DELETE /api/friend-requests/{id} with no request either way (none, already dropped,
    already friends, unknown user, a request between two other users) is 404 request_not_found; bad ids
    are 422."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    expect(await drop_request(alice, bob.id), 404, "request_not_found")
    expect(await drop_request(alice, carol.id + 1000), 404, "request_not_found")

    await request_friend(bob, carol)
    expect(await drop_request(alice, bob.id), 404, "request_not_found")
    expect(await drop_request(alice, carol.id), 404, "request_not_found")
    assert await incoming_ids(carol) == [bob.id]

    await request_friend(alice, bob)
    expect(await drop_request(bob, alice.id), 204)
    expect(await drop_request(bob, alice.id), 404, "request_not_found")
    expect(await drop_request(alice, bob.id), 404, "request_not_found")

    await befriend(alice, bob)
    expect(await drop_request(alice, bob.id), 404, "request_not_found")
    assert await friend_ids(alice) == [bob.id]

    for bad in ("0", "-3", "abc"):
        expect(await alice.http.delete(f"/api/friend-requests/{bad}"), 422)


# --- 2.3.4 removing friends ----------------------------------------------------------------------


@pytest.mark.parametrize("remover", ["alice", "bob"])
async def test_2_3_4_either_side_removes_the_friend(make_client: ClientFactory, remover: str) -> None:
    """2.3.4: either friend removes the other: 204, the friendship ends for both; their dialog stays
    readable but is not_friends."""
    alice, bob = await people(make_client, "alice", "bob")
    await befriend(alice, bob)
    message = await dm(alice, bob, "before removal")
    actor, other = (alice, bob) if remover == "alice" else (bob, alice)

    expect(await unfriend(actor, other.id), 204)
    assert await friend_list(alice) == []
    assert await friend_list(bob) == []
    await assert_pair_state(alice, bob, "not_friends")
    assert await dm_items(alice, bob.id) == [message]
    assert await dm_items(bob, alice.id) == [message]
    expect(await unfriend(other, actor.id), 404, "friend_not_found")


async def test_2_3_4_remove_affects_only_that_pair(make_client: ClientFactory) -> None:
    """2.3.4: removing one friend leaves the other friendships alone."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    expect(await unfriend(alice, bob.id), 204)
    assert await friend_ids(alice) == [carol.id]
    assert await friend_ids(carol) == [alice.id]
    await assert_pair_state(alice, carol, "active")


async def test_2_3_4_remove_errors(make_client: ClientFactory) -> None:
    """Contract: removing someone who is not a friend (stranger, unknown id, oneself, someone with only a
    pending request) is 404 friend_not_found; bad ids are 422."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    expect(await unfriend(alice, bob.id), 404, "friend_not_found")
    expect(await unfriend(alice, carol.id + 1000), 404, "friend_not_found")
    expect(await unfriend(alice, alice.id), 404, "friend_not_found")
    await request_friend(alice, carol)
    expect(await unfriend(alice, carol.id), 404, "friend_not_found")
    expect(await unfriend(carol, alice.id), 404, "friend_not_found")

    for bad in ("0", "-1", "abc"):
        expect(await alice.http.delete(f"/api/friends/{bad}"), 422)


async def test_2_3_4_removed_friend_can_be_befriended_again(make_client: ClientFactory) -> None:
    """2.3.4: after removal a new request is possible (the pair is not blocked), and accepting it makes
    them friends again with an active dialog and the old history."""
    alice, bob = await people(make_client, "alice", "bob")
    await befriend(alice, bob)
    old = await dm(bob, alice, "old")
    expect(await unfriend(alice, bob.id), 204)

    await befriend(bob, alice)
    await assert_pair_state(alice, bob, "active")
    new = await dm(alice, bob, "again")
    assert await dm_items(bob, alice.id) == [old, new]


# --- 2.3.5 user-to-user ban ----------------------------------------------------------------------


async def test_2_3_5_ban_is_listed_for_the_banner_only(make_client: ClientFactory) -> None:
    """2.3.5: a user bans another: 204; GET /api/user-bans lists it for the banner only (the ban is
    one-directional); the pair is blocked for both."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await user_ban(alice, bob.id), 204)

    bans = await user_ban_list(alice)
    assert [b["user"] for b in bans] == [bob.ref]
    assert await user_ban_list(bob) == []
    await assert_pair_state(alice, bob, "blocked")


async def test_2_3_5_ban_ends_friendship(make_client: ClientFactory) -> None:
    """2.3.5: the friend relationship is terminated for both sides by a ban; other friendships stay."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    expect(await user_ban(alice, bob.id), 204)
    assert await friend_ids(alice) == [carol.id]
    assert await friend_list(bob) == []
    expect(await unfriend(alice, bob.id), 404, "friend_not_found")


async def test_2_3_5_banned_side_cannot_unfriend_or_befriend(make_client: ClientFactory) -> None:
    """2.3.5: the banned user's friendship is gone too (they cannot remove it again)."""
    alice, bob = await befriended(make_client, "alice", "bob")
    expect(await user_ban(bob, alice.id), 204)
    expect(await unfriend(alice, bob.id), 404, "friend_not_found")
    expect(await unfriend(bob, alice.id), 404, "friend_not_found")


@pytest.mark.parametrize("direction", ["banner_asked", "banned_asked"])
async def test_2_3_5_ban_deletes_pending_requests_both_ways(
    make_client: ClientFactory, direction: str
) -> None:
    """Contract: a ban deletes pending requests between the two, whichever way they go; requests with
    other users stay."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    if direction == "banner_asked":
        await request_friend(alice, bob)
    else:
        await request_friend(bob, alice)
    await request_friend(carol, alice)
    await request_friend(bob, carol)

    expect(await user_ban(alice, bob.id), 204)
    lists = await request_lists(alice)
    assert [r["user"]["id"] for r in lists["incoming"]] == [carol.id]
    assert lists["outgoing"] == []
    assert (await request_lists(bob))["incoming"] == []
    assert await outgoing_ids(bob) == [carol.id]
    expect(await accept(alice, bob.id), 404, "request_not_found")
    expect(await accept(bob, alice.id), 404, "request_not_found")


async def test_2_3_5_no_friend_requests_either_way_while_blocked(make_client: ClientFactory) -> None:
    """2.3.5: the banned user cannot contact the banner in any way: a friend request either way is
    403 blocked and nothing is created."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await user_ban(alice, bob.id), 204)
    expect(await send_request(bob, "alice", "please"), 403, "blocked")
    expect(await send_request(alice, "bob"), 403, "blocked")
    expect(await send_request(bob, "ALICE"), 403, "blocked")
    await assert_no_requests(alice, bob)


async def test_2_3_5_and_2_3_6_no_personal_messages_while_blocked(make_client: ClientFactory) -> None:
    """2.3.5 / 2.3.6: new personal messaging is blocked both ways (403 blocked); existing history stays
    visible to both sides, frozen."""
    alice, bob = await befriended(make_client, "alice", "bob")
    first = await dm(alice, bob, "hi")
    second = await dm(bob, alice, "hello", reply_to_id=first["id"])
    expect(await user_ban(alice, bob.id), 204)

    expect(await post_dm(bob, alice.id, "let me in"), 403, "blocked")
    expect(await post_dm(alice, bob.id, "last word"), 403, "blocked")
    assert await dm_items(alice, bob.id) == [first, second]
    assert await dm_items(bob, alice.id) == [first, second]


async def test_2_3_5_banning_again_is_a_no_op(make_client: ClientFactory) -> None:
    """Contract: banning an already banned user is 204 and keeps the original time."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await user_ban(alice, bob.id), 204)
    before = await user_ban_list(alice)
    expect(await user_ban(alice, bob.id), 204)
    assert await user_ban_list(alice) == before
    assert len(before) == 1


async def test_2_3_5_ban_list_newest_first(make_client: ClientFactory) -> None:
    """Contract: GET /api/user-bans is newest first; strangers can be banned too."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    expect(await user_ban(alice, bob.id), 204)
    expect(await user_ban(alice, carol.id), 204)
    assert [b["user"] for b in await user_ban_list(alice)] == [carol.ref, bob.ref]


async def test_2_3_5_ban_errors(make_client: ClientFactory) -> None:
    """Contract: banning oneself -> 409 cannot_target_self; an unknown user -> 404 user_not_found;
    nothing is stored."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await user_ban(alice, alice.id), 409, "cannot_target_self")
    expect(await user_ban(alice, bob.id + 1000), 404, "user_not_found")
    assert await user_ban_list(alice) == []


@pytest.mark.parametrize(
    "body", [{}, {"user_id": None}, {"user_id": 0}, {"user_id": -1}, {"user_id": "abc"}, {"user_id": 1.5}]
)
async def test_2_3_5_ban_body_is_validated(make_client: ClientFactory, body: Json) -> None:
    """Contract: `user_id` in a body is an integer >= 1, else 422 (before cannot_target_self)."""
    (alice,) = await people(make_client, "alice")
    expect(await alice.http.post("/api/user-bans", json=body), 422)
    assert await user_ban_list(alice) == []


async def test_2_3_5_unban_does_not_restore_friendship(make_client: ClientFactory) -> None:
    """2.3.5 / contract: removing the ban is 204; the pair is no longer blocked but they are not friends
    again (dialog not_friends); a new request then works."""
    alice, bob = await befriended(make_client, "alice", "bob")
    expect(await user_ban(alice, bob.id), 204)

    expect(await user_unban(alice, bob.id), 204)
    assert await user_ban_list(alice) == []
    assert await friend_list(alice) == []
    assert await friend_list(bob) == []
    await assert_pair_state(alice, bob, "not_friends")
    expect(await post_dm(alice, bob.id, "hi"), 403, "not_friends")

    await befriend(bob, alice)
    await assert_pair_state(alice, bob, "active")


async def test_2_3_5_banned_user_cannot_lift_the_ban(make_client: ClientFactory) -> None:
    """2.3.5 forbidden case: only the banner can lift their ban; the banned user's unban is 404
    ban_not_found and the pair stays blocked."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await user_ban(alice, bob.id), 204)
    expect(await user_unban(bob, alice.id), 404, "ban_not_found")
    await assert_pair_state(alice, bob, "blocked")
    expect(await send_request(bob, "alice"), 403, "blocked")


async def test_2_3_5_mutual_bans_block_until_both_are_lifted(make_client: ClientFactory) -> None:
    """Contract: the pair is blocked while EITHER side has banned the other: after one unban it stays
    blocked; after both it is not_friends."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await user_ban(alice, bob.id), 204)
    expect(await user_ban(bob, alice.id), 204)

    expect(await user_unban(alice, bob.id), 204)
    await assert_pair_state(alice, bob, "blocked")
    expect(await send_request(alice, "bob"), 403, "blocked")

    expect(await user_unban(bob, alice.id), 204)
    await assert_pair_state(alice, bob, "not_friends")
    await request_friend(alice, bob)


async def test_2_3_5_unban_errors(make_client: ClientFactory) -> None:
    """Contract: unbanning a user who is not banned by the caller (never, already lifted, unknown) is 404
    ban_not_found; bad ids are 422."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await user_unban(alice, bob.id), 404, "ban_not_found")
    expect(await user_unban(alice, bob.id + 1000), 404, "ban_not_found")
    expect(await user_ban(alice, bob.id), 204)
    expect(await user_unban(alice, bob.id), 204)
    expect(await user_unban(alice, bob.id), 404, "ban_not_found")
    for bad in ("0", "-1", "abc"):
        expect(await alice.http.delete(f"/api/user-bans/{bad}"), 422)


async def test_2_3_5_ban_does_not_touch_other_pairs(make_client: ClientFactory) -> None:
    """2.3.5: a ban affects only the two users: the banned user's friendships and dialogs with others stay
    active."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    await befriend(bob, carol)
    await befriend(alice, carol)
    expect(await user_ban(alice, bob.id), 204)
    await assert_pair_state(bob, carol, "active")
    await assert_pair_state(alice, carol, "active")
    await dm(bob, carol, "still fine")


# --- 2.3.5 room invitations (change to M03) ------------------------------------------------------


async def test_2_3_5_banned_user_cannot_invite_the_banner(make_client: ClientFactory) -> None:
    """2.3.5 / contract: a room invitation from the banned user to the banning user is 403 blocked and
    creates nothing; after the ban is lifted it works."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(bob, "core-team", visibility="private")
    expect(await user_ban(alice, bob.id), 204)

    expect(await invite(bob, room["id"], "alice"), 403, "blocked")
    expect(await invite(bob, room["id"], "ALICE"), 403, "blocked")
    assert await invitation_list(alice) == []

    expect(await user_unban(alice, bob.id), 204)
    expect(await invite(bob, room["id"], "alice"), 204)
    assert [i["room"]["id"] for i in await invitation_list(alice)] == [room["id"]]


async def test_2_3_5_banner_may_still_invite_the_banned_user(make_client: ClientFactory) -> None:
    """Contract: only invitations *from the banned user to the banner* are stopped (the check is "the
    invitee has banned the caller"); the banner inviting the banned user is not refused."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core-team", visibility="private")
    expect(await user_ban(alice, bob.id), 204)
    expect(await invite(alice, room["id"], "bob"), 204)
    assert [i["room"]["id"] for i in await invitation_list(bob)] == [room["id"]]


async def test_2_3_5_invitation_check_order(make_client: ClientFactory) -> None:
    """Contract order for POST /rooms/{id}/invitations: room_not_private, user_not_found, then blocked,
    then already_member and user_banned."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    private = await create_room(carol, "core-team", visibility="private")
    public = await create_room(bob, "lobby")
    own = await create_room(bob, "bobs-room", visibility="private")
    for user in (alice, bob):
        expect(await invite(carol, private["id"], user.username), 204)
        await joined(user, private["id"])
    expect(await user_ban(alice, bob.id), 204)

    expect(await invite(bob, public["id"], "alice"), 409, "room_not_private")  # before blocked
    expect(await invite(bob, private["id"], "nobody"), 404, "user_not_found")
    expect(await invite(bob, private["id"], "alice"), 403, "blocked")  # before already_member
    expect(await ban(bob, own["id"], alice.id), 204)  # alice is banned from bob's room
    expect(await invite(bob, own["id"], "alice"), 403, "blocked")  # before user_banned
    # without the user ban, the M03 codes come back
    expect(await user_unban(alice, bob.id), 204)
    expect(await invite(bob, private["id"], "alice"), 409, "already_member")
    expect(await invite(bob, own["id"], "alice"), 409, "user_banned")


# --- 3.6 consistency -----------------------------------------------------------------------------


async def test_3_6_concurrent_accept_and_ban_never_leave_friends_next_to_a_ban(
    make_client: ClientFactory,
) -> None:
    """3.6 / contract: acceptance and a ban of the same pair are serialized: whatever the order, the end
    state is blocked with no friendship and no request; each request answers 204 or a documented error."""
    alice, bob = await people(make_client, "alice", "bob")
    for _ in range(5):
        await request_friend(bob, alice)
        accepted, banned = await asyncio.gather(accept(alice, bob.id), user_ban(alice, bob.id))
        assert banned.status_code == 204, banned.text
        assert (accepted.status_code, accepted.json() if accepted.content else None) in [
            (204, None),
            (404, {"detail": "request_not_found"}),
        ], accepted.text
        assert await friend_list(alice) == []
        assert await friend_list(bob) == []
        await assert_no_requests(alice, bob)
        await assert_pair_state(alice, bob, "blocked")
        expect(await user_unban(alice, bob.id), 204)


async def test_3_6_concurrent_request_and_ban_leave_no_request(make_client: ClientFactory) -> None:
    """3.6: a friend request racing a ban by the other side never survives the ban."""
    alice, bob = await people(make_client, "alice", "bob")
    for _ in range(5):
        requested, banned = await asyncio.gather(send_request(bob, "alice"), user_ban(alice, bob.id))
        assert banned.status_code == 204, banned.text
        assert requested.status_code in {201, 403}, requested.text
        if requested.status_code == 403:
            assert requested.json() == {"detail": "blocked"}
        await assert_no_requests(alice, bob)
        await assert_pair_state(alice, bob, "blocked")
        expect(await user_unban(alice, bob.id), 204)


async def test_3_6_concurrent_crossing_requests_make_one_friendship(make_client: ClientFactory) -> None:
    """3.6 / contract: at most one pending request exists per pair: two users asking each other at the same
    time end up friends exactly once, with no request left."""
    alice, bob = await people(make_client, "alice", "bob")
    for _ in range(5):
        first, second = await asyncio.gather(send_request(alice, "bob"), send_request(bob, "alice"))
        statuses = sorted([expect(first, 201)["status"], expect(second, 201)["status"]])
        assert statuses == ["friends", "pending"], statuses
        assert await friend_ids(alice) == [bob.id]
        assert await friend_ids(bob) == [alice.id]
        await assert_no_requests(alice, bob)
        expect(await unfriend(alice, bob.id), 204)


async def test_3_6_concurrent_messages_and_ban(make_client: ClientFactory) -> None:
    """3.6 / contract: a ban and personal messages between the same users cannot interleave: every send is
    201 or 403 blocked; exactly the 201 ones are in the history; after the ban every send is refused."""
    alice, bob = await befriended(make_client, "alice", "bob")
    sends = [post_dm(bob if i % 2 else alice, (alice if i % 2 else bob).id, f"m{i}") for i in range(10)]
    results = await asyncio.gather(*sends[:5], user_ban(alice, bob.id), *sends[5:])
    banned = results[5]
    assert banned.status_code == 204, banned.text
    stored: list[int] = []
    for response in results[:5] + results[6:]:
        assert response.status_code in {201, 403}, response.text
        if response.status_code == 201:
            stored.append(response.json()["id"])
        else:
            assert response.json() == {"detail": "blocked"}
    assert await dm_ids(alice, bob.id) == sorted(stored)
    expect(await post_dm(bob, alice.id, "after"), 403, "blocked")
    expect(await post_dm(alice, bob.id, "after"), 403, "blocked")


# --- authentication and CSRF ---------------------------------------------------------------------


CONTACT_ROUTES: list[tuple[str, str, Json | None]] = [
    ("GET", "/api/friends", None),
    ("DELETE", "/api/friends/1", None),
    ("GET", "/api/friend-requests", None),
    ("POST", "/api/friend-requests", {"username": "bob"}),
    ("POST", "/api/friend-requests", {}),  # 401 before 422
    ("POST", "/api/friend-requests/1/accept", None),
    ("DELETE", "/api/friend-requests/1", None),
    ("GET", "/api/user-bans", None),
    ("POST", "/api/user-bans", {"user_id": 1}),
    ("POST", "/api/user-bans", {"user_id": 0}),  # 401 before 422
    ("DELETE", "/api/user-bans/1", None),
]


@pytest.mark.parametrize(("method", "url", "body"), CONTACT_ROUTES)
async def test_contacts_routes_need_authentication(
    make_client: ClientFactory, method: str, url: str, body: Json | None
) -> None:
    """Contract: all M05 routes are auth: 401 not_authenticated without a session, before validation."""
    anonymous = make_client()
    expect(await anonymous.request(method, url, json=body), 401, "not_authenticated")


async def test_contacts_writes_need_csrf_header(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: POST and DELETE on the contact routes without the CSRF header are 403 csrf_check_failed
    and change nothing."""
    alice, bob, carol, dave = await people(make_client, "alice", "bob", "carol", "dave")
    await befriend(alice, bob)
    await request_friend(carol, alice)
    expect(await user_ban(alice, dave.id), 204)
    friends_before = await friend_list(alice)
    requests_before = await request_lists(alice)
    bans_before = await user_ban_list(alice)

    async with bare_client(app) as browser:
        browser.cookies = alice.http.cookies
        for method, url, body in [
            ("POST", "/api/friend-requests", {"username": "dave"}),
            ("POST", f"/api/friend-requests/{carol.id}/accept", None),
            ("DELETE", f"/api/friend-requests/{carol.id}", None),
            ("DELETE", f"/api/friends/{bob.id}", None),
            ("POST", "/api/user-bans", {"user_id": bob.id}),
            ("DELETE", f"/api/user-bans/{dave.id}", None),
        ]:
            expect(await browser.request(method, url, json=body), 403, "csrf_check_failed")
        # CSRF runs before authentication too
        browser.cookies.clear()
        expect(await browser.post("/api/user-bans", json={"user_id": bob.id}), 403, "csrf_check_failed")

    assert await friend_list(alice) == friends_before
    assert await request_lists(alice) == requests_before
    assert await user_ban_list(alice) == bans_before
