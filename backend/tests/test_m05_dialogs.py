"""M05 acceptance tests: personal dialogs over HTTP.

Requirements: 2.5.1 a dialog is a chat with a fixed participant list of two, same message features as
rooms, no admins; 2.3.5 frozen (read-only) history after a ban; 2.3.6 personal messages only between
friends who have not banned each other; 2.5.2 content and the 3 KB limit, 2.5.3 replies, 2.5.4 editing,
2.5.5 deletion (author only), 2.5.6 persistent chronological history with paging, as they apply to dialogs.
Contract: docs/api.md, "M05 Contacts and personal dialogs" -> "Dialogs" (Message object from M04).

Isolation is tested from three sides: a third user never reads or changes a dialog of two others, a
message id from one dialog is unknown in another, and ids of room messages and dialog messages are not
interchangeable (reply target, edit, delete), in either direction.
"""

from datetime import datetime

import pytest
from fastapi import FastAPI

from tests.helpers import bare_client, login
from tests.test_m03_rooms import ClientFactory, Json, Person, expect, people
from tests.test_m04_messages import (
    MAX_TEXT_BYTES,
    delete_message,
    edit_message,
    history_items,
    post_message,
    room_with,
    send,
    utf8_len,
)
from tests.test_m05_contacts import (
    assert_dm_shape,
    assert_pair_state,
    befriend,
    befriended,
    delete_dm,
    dialog,
    dialog_list,
    dialog_url,
    dm,
    dm_history,
    dm_ids,
    dm_items,
    dm_message_url,
    dm_url,
    edit_dm,
    get_dm_history,
    post_dm,
    request_friend,
    unfriend,
    user_ban,
    user_unban,
)


def dialog_of(peer: Person, state: str, last_message_id: int | None) -> Json:
    return {"peer": peer.ref, "state": state, "last_message_id": last_message_id}


# --- peer checks ---------------------------------------------------------------------------------


async def test_2_5_1_dialog_with_oneself_is_409(make_client: ClientFactory) -> None:
    """2.5.1: a dialog has two distinct participants: every dialog route with oneself as the peer is 409
    cannot_target_self."""
    (alice,) = await people(make_client, "alice")
    expect(await alice.http.get(dialog_url(alice.id)), 409, "cannot_target_self")
    expect(await get_dm_history(alice, alice.id), 409, "cannot_target_self")
    expect(await post_dm(alice, alice.id, "note to self"), 409, "cannot_target_self")
    expect(await edit_dm(alice, alice.id, 1, "x"), 409, "cannot_target_self")
    expect(await delete_dm(alice, alice.id, 1), 409, "cannot_target_self")
    assert await dialog_list(alice) == []


async def test_2_5_1_dialog_with_unknown_user_is_404(make_client: ClientFactory) -> None:
    """Contract: a peer id that is no user is 404 user_not_found on every dialog route."""
    (alice,) = await people(make_client, "alice")
    missing = alice.id + 1000
    expect(await alice.http.get(dialog_url(missing)), 404, "user_not_found")
    expect(await get_dm_history(alice, missing), 404, "user_not_found")
    expect(await post_dm(alice, missing, "hello?"), 404, "user_not_found")
    expect(await edit_dm(alice, missing, 1, "x"), 404, "user_not_found")
    expect(await delete_dm(alice, missing, 1), 404, "user_not_found")


@pytest.mark.parametrize("bad", ["0", "-1", "abc", "1.5"])
async def test_2_5_1_bad_path_ids_are_422(make_client: ClientFactory, bad: str) -> None:
    """Contract: path ids are integers >= 1, else 422 (peer and message id alike)."""
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm(alice, bob, "x")
    expect(await alice.http.get(dialog_url(bad)), 422)
    expect(await alice.http.get(dm_url(bad)), 422)
    expect(await alice.http.post(dm_url(bad), json={"text": "x"}), 422)
    expect(await alice.http.patch(dm_message_url(bad, message["id"]), json={"text": "x"}), 422)
    expect(await alice.http.delete(dm_message_url(bad, message["id"])), 422)
    expect(await alice.http.patch(dm_message_url(bob.id, bad), json={"text": "x"}), 422)
    expect(await alice.http.delete(dm_message_url(bob.id, bad)), 422)
    assert await dm_items(alice, bob.id) == [message]


async def test_check_order_validation_before_peer_checks(make_client: ClientFactory) -> None:
    """Contract order: 422 (body) comes before cannot_target_self and user_not_found."""
    (alice,) = await people(make_client, "alice")
    for peer_id in (alice.id, alice.id + 1000):
        expect(await post_dm(alice, peer_id, ""), 422)
        expect(await post_dm(alice, peer_id, "a" * (MAX_TEXT_BYTES + 1)), 422)
        expect(await edit_dm(alice, peer_id, 1, "   "), 422)
        expect(await get_dm_history(alice, peer_id, limit=0), 422)


async def test_check_order_peer_checks_before_state_checks(make_client: ClientFactory) -> None:
    """Contract order: cannot_target_self / user_not_found come before blocked, not_friends and the
    message checks."""
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm(alice, bob, "x")
    expect(await user_ban(alice, bob.id), 204)
    expect(await post_dm(alice, alice.id, "x", reply_to_id=message["id"] + 1000), 409, "cannot_target_self")
    expect(await edit_dm(alice, alice.id, message["id"], "y"), 409, "cannot_target_self")
    expect(await delete_dm(alice, bob.id + 1000, message["id"]), 404, "user_not_found")


# --- dialog object and list ----------------------------------------------------------------------


async def test_2_5_1_dialog_state_follows_the_pair(make_client: ClientFactory) -> None:
    """Contract: GET /dialogs/{peer} works before any message (last_message_id null). State is
    not_friends for strangers, active for friends, blocked after a ban (either side), not_friends again
    after the unban."""
    alice, bob = await people(make_client, "alice", "bob")
    assert await dialog(alice, bob.id) == dialog_of(bob, "not_friends", None)
    assert await dialog(bob, alice.id) == dialog_of(alice, "not_friends", None)

    await befriend(alice, bob)
    assert await dialog(alice, bob.id) == dialog_of(bob, "active", None)
    assert await dialog(bob, alice.id) == dialog_of(alice, "active", None)

    expect(await user_ban(bob, alice.id), 204)
    assert await dialog(alice, bob.id) == dialog_of(bob, "blocked", None)
    assert await dialog(bob, alice.id) == dialog_of(alice, "blocked", None)

    expect(await user_unban(bob, alice.id), 204)
    await assert_pair_state(alice, bob, "not_friends")


async def test_2_5_1_first_message_creates_the_dialog(make_client: ClientFactory) -> None:
    """2.5.1 / contract: a dialog needs no creation; the list holds only dialogs with at least one message,
    and the first message puts it in both participants' lists with the other side as peer."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    assert await dialog_list(alice) == []
    assert await dialog_list(bob) == []

    message = await dm(bob, alice, "first")
    assert await dialog_list(alice) == [dialog_of(bob, "active", message["id"])]
    assert await dialog_list(bob) == [dialog_of(alice, "active", message["id"])]
    assert await dialog_list(carol) == []
    assert (await dialog(alice, bob.id))["last_message_id"] == message["id"]
    assert (await dialog(alice, carol.id))["last_message_id"] is None


async def test_2_5_1_dialog_list_newest_activity_first(make_client: ClientFactory) -> None:
    """Contract: GET /dialogs is ordered by last_message_id descending; a message from either side counts."""
    alice, bob, carol, dave = await befriended(make_client, "alice", "bob", "carol", "dave")
    await dm(alice, bob, "1")
    await dm(alice, carol, "2")
    to_bob = await dm(alice, bob, "3")
    assert [d["peer"] for d in await dialog_list(alice)] == [bob.ref, carol.ref]

    from_carol = await dm(carol, alice, "4")
    assert await dialog_list(alice) == [
        dialog_of(carol, "active", from_carol["id"]),
        dialog_of(bob, "active", to_bob["id"]),
    ]
    assert dave.ref not in [d["peer"] for d in await dialog_list(alice)]


async def test_2_5_1_dialog_list_shows_every_state(make_client: ClientFactory) -> None:
    """Contract: dialogs stay listed after unfriending (not_friends) and a ban (blocked)."""
    alice, bob, carol, dave = await befriended(make_client, "alice", "bob", "carol", "dave")
    m_bob = await dm(alice, bob, "b")
    m_carol = await dm(alice, carol, "c")
    m_dave = await dm(alice, dave, "d")
    expect(await unfriend(alice, carol.id), 204)
    expect(await user_ban(dave, alice.id), 204)

    assert await dialog_list(alice) == [
        dialog_of(dave, "blocked", m_dave["id"]),
        dialog_of(carol, "not_friends", m_carol["id"]),
        dialog_of(bob, "active", m_bob["id"]),
    ]
    assert await dialog_list(dave) == [dialog_of(alice, "blocked", m_dave["id"])]


async def test_2_5_5_last_message_id_follows_deletions(make_client: ClientFactory) -> None:
    """Contract: last_message_id is the newest existing message; when every message is deleted the dialog
    leaves the list and last_message_id is null again."""
    alice, bob = await befriended(make_client, "alice", "bob")
    first = await dm(alice, bob, "one")
    second = await dm(bob, alice, "two")
    expect(await delete_dm(bob, alice.id, second["id"]), 204)
    assert await dialog_list(alice) == [dialog_of(bob, "active", first["id"])]

    expect(await delete_dm(alice, bob.id, first["id"]), 204)
    assert await dialog_list(alice) == []
    assert await dialog_list(bob) == []
    assert await dialog(alice, bob.id) == dialog_of(bob, "active", None)


# --- 2.5.1 / 2.5.2 sending -----------------------------------------------------------------------


async def test_2_5_1_friends_exchange_messages(make_client: ClientFactory) -> None:
    """2.5.1 / 2.3.6: friends exchange personal messages: 201 with a Message (room_id null, author the
    sender); both sides read the same history, oldest first."""
    alice, bob = await befriended(make_client, "alice", "bob")
    first = await dm(alice, bob, "Hi Bob")
    second = await dm(bob, alice, "Hi Alice")
    assert first["author"] == alice.ref
    assert second["author"] == bob.ref
    for message in (first, second):
        assert message["room_id"] is None
        assert message["edited_at"] is None
        assert message["reply_to"] is None
    assert first["id"] < second["id"]
    assert await dm_items(alice, bob.id) == [first, second]
    assert await dm_items(bob, alice.id) == [first, second]


async def test_2_3_6_strangers_cannot_message(make_client: ClientFactory) -> None:
    """2.3.6 forbidden case: users who are not friends get 403 not_friends both ways, also with a pending
    request; nothing is stored and no dialog appears."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await post_dm(alice, bob.id, "hi"), 403, "not_friends")
    await request_friend(alice, bob)
    expect(await post_dm(alice, bob.id, "hi"), 403, "not_friends")
    expect(await post_dm(bob, alice.id, "hi"), 403, "not_friends")
    assert await dm_history(alice, bob.id) == {"items": [], "has_more": False}
    assert await dialog_list(alice) == []
    assert await dialog_list(bob) == []


@pytest.mark.parametrize(
    "text",
    [
        "line one\nline two\n\nline four",
        "Hello 😀👍🎉",
        "family: 👨‍👩‍👧‍👦",
        "Привет, 世界, مرحبا",
        "tab\tseparated",
        "  not trimmed  ",
        "<b>plain</b> & text",
        "​",  # invisible format character counts as content
    ],
)
async def test_2_5_2_dialog_text_is_stored_exactly(make_client: ClientFactory, text: str) -> None:
    """2.5.1 / 2.5.2: dialogs support the same content as rooms: multiline, emoji, any UTF-8, stored and
    returned exactly."""
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm(alice, bob, text)
    assert message["text"] == text
    assert [m["text"] for m in await dm_items(bob, alice.id)] == [text]


async def test_2_5_2_dialog_line_endings_are_normalised(make_client: ClientFactory) -> None:
    """Contract (M04 field rules): `\\r\\n` and `\\r` become `\\n` in dialogs too."""
    alice, bob = await befriended(make_client, "alice", "bob")
    assert (await dm(alice, bob, "a\r\nb\rc"))["text"] == "a\nb\nc"


@pytest.mark.parametrize(
    "text",
    [
        "a" * MAX_TEXT_BYTES,
        "😀" * (MAX_TEXT_BYTES // 4),
        "€" * (MAX_TEXT_BYTES // 3),
        "a" * (MAX_TEXT_BYTES - 1) + "\r\n",  # 3072 bytes after \r\n -> \n
    ],
)
async def test_2_5_2_dialog_text_of_3072_bytes_is_accepted(make_client: ClientFactory, text: str) -> None:
    """2.5.2 boundary: exactly 3 KB (3072 UTF-8 bytes) is accepted in a dialog."""
    alice, bob = await befriended(make_client, "alice", "bob")
    assert utf8_len((await dm(alice, bob, text))["text"]) == MAX_TEXT_BYTES


@pytest.mark.parametrize(
    "text",
    [
        "a" * (MAX_TEXT_BYTES + 1),
        "😀" * (MAX_TEXT_BYTES // 4) + "a",
        "😀" * 1000,  # 1000 characters, 4000 bytes
        "",
        "   ",
        "\n\t\n",
        "nul\x00",
        "esc\x1b[0m",
        "form\x0cfeed",
    ],
)
async def test_2_5_2_dialog_text_rules_are_enforced(make_client: ClientFactory, text: str) -> None:
    """2.5.2 forbidden cases: over 3072 bytes, blank, or with control characters other than \\n and \\t
    is 422 in a dialog, and nothing is stored."""
    alice, bob = await befriended(make_client, "alice", "bob")
    expect(await post_dm(alice, bob.id, text), 422)
    assert await dm_items(alice, bob.id) == []


@pytest.mark.parametrize(
    "body",
    [{}, {"text": None}, {"text": 1}, {"text": "ok", "reply_to_id": "x"}, {"text": "ok", "reply_to_id": 1.5}],
)
async def test_2_5_2_malformed_dialog_body_is_422(make_client: ClientFactory, body: Json) -> None:
    alice, bob = await befriended(make_client, "alice", "bob")
    expect(await alice.http.post(dm_url(bob.id), json=body), 422)
    assert await dm_items(alice, bob.id) == []


async def test_2_5_6_messages_to_an_offline_friend_are_kept(make_client: ClientFactory) -> None:
    """2.5.6: messages to a friend who never opened the app are persisted; they read them later, also in
    a new session."""
    alice, bob = await befriended(make_client, "alice", "bob")
    sent = [await dm(alice, bob, f"m{i}") for i in range(3)]
    expect(await bob.http.post("/api/auth/logout"), 204)
    expect(await get_dm_history(bob, alice.id), 401, "not_authenticated")
    expect(await login(bob.http, "bob@example.com"), 200)
    assert await dm_items(bob, alice.id) == sent


# --- 2.5.3 replies -------------------------------------------------------------------------------


async def test_2_5_3_reply_in_dialog_carries_quote(make_client: ClientFactory) -> None:
    """2.5.3: a dialog reply carries reply_to = {id, author, text}; replying to one's own message and to a
    reply works; explicit null is not a reply."""
    alice, bob = await befriended(make_client, "alice", "bob")
    original = await dm(alice, bob, "question")
    reply = await dm(bob, alice, "answer", reply_to_id=original["id"])
    assert reply["reply_to"] == {
        "id": original["id"],
        "author": alice.ref,
        "text": "question",
        "attachment_name": None,
    }
    again = await dm(bob, alice, "and more", reply_to_id=reply["id"])
    assert again["reply_to"] == {
        "id": reply["id"],
        "author": bob.ref,
        "text": "answer",
        "attachment_name": None,
    }

    plain = expect(await post_dm(alice, bob.id, "no reply", reply_to_id=None), 201)
    assert plain["reply_to"] is None
    assert [m["reply_to"] for m in await dm_items(alice, bob.id)] == [
        None,
        reply["reply_to"],
        again["reply_to"],
        None,
    ]


async def test_2_5_3_quote_follows_edit_and_deletion(make_client: ClientFactory) -> None:
    """2.5.3: the quote shows the current text after an edit and becomes null when the original is
    deleted; the reply stays."""
    alice, bob = await befriended(make_client, "alice", "bob")
    original = await dm(alice, bob, "draft")
    reply = await dm(bob, alice, "ok", reply_to_id=original["id"])
    expect(await edit_dm(alice, bob.id, original["id"], "final"), 200)
    assert (await dm_items(bob, alice.id))[1]["reply_to"]["text"] == "final"

    expect(await delete_dm(alice, bob.id, original["id"]), 204)
    items = await dm_items(bob, alice.id)
    assert [m["id"] for m in items] == [reply["id"]]
    assert items[0]["reply_to"] is None
    expect(await post_dm(bob, alice.id, "late", reply_to_id=original["id"]), 404, "reply_not_found")


async def test_2_5_3_reply_to_unknown_message_is_404(make_client: ClientFactory) -> None:
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm(alice, bob, "x")
    expect(await post_dm(alice, bob.id, "y", reply_to_id=message["id"] + 1000), 404, "reply_not_found")
    assert await dm_items(alice, bob.id) == [message]


async def test_2_5_3_reply_target_must_be_in_this_dialog(make_client: ClientFactory) -> None:
    """2.5.1 isolation: a message of another dialog (even one the caller is part of) is not a reply target:
    404 reply_not_found."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    await befriend(bob, carol)
    with_carol = await dm(alice, carol, "alice to carol")
    bob_carol = await dm(bob, carol, "bob to carol")
    expect(await post_dm(alice, bob.id, "x", reply_to_id=with_carol["id"]), 404, "reply_not_found")
    expect(await post_dm(alice, bob.id, "x", reply_to_id=bob_carol["id"]), 404, "reply_not_found")
    assert await dm_items(alice, bob.id) == []


async def test_2_5_3_room_and_dialog_ids_are_not_interchangeable_as_reply_targets(
    make_client: ClientFactory,
) -> None:
    """2.5.1 isolation: a room message id is not a reply target in a dialog, and a dialog message id is
    not a reply target in a room (both 404 reply_not_found), even for a user who can see both."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    room_messages = [await send(alice, room["id"], f"room {i}") for i in range(3)]
    dms = [await dm(alice, bob, f"dm {i}") for i in range(3)]
    dm_id_set = {m["id"] for m in dms}
    room_id_set = {m["id"] for m in room_messages}
    room_only = next(m["id"] for m in room_messages if m["id"] not in dm_id_set)
    dm_only = next(m["id"] for m in dms if m["id"] not in room_id_set)

    expect(await post_dm(bob, alice.id, "x", reply_to_id=room_only), 404, "reply_not_found")
    expect(await post_message(bob, room["id"], "x", reply_to_id=dm_only), 404, "reply_not_found")
    assert await dm_items(bob, alice.id) == dms
    assert await history_items(bob, room["id"]) == room_messages


# --- 2.5.4 editing -------------------------------------------------------------------------------


async def test_2_5_4_author_edits_own_dialog_message(make_client: ClientFactory) -> None:
    """2.5.4: the author edits their dialog message: 200, new text, edited_at set, id/author/created_at
    unchanged; both sides see the edit."""
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm(alice, bob, "teh")
    edited: Json = expect(await edit_dm(alice, bob.id, message["id"], "the"), 200)
    assert_dm_shape(edited)
    assert edited["id"] == message["id"]
    assert edited["text"] == "the"
    assert edited["author"] == alice.ref
    assert edited["created_at"] == message["created_at"]
    assert edited["edited_at"] is not None
    assert datetime.fromisoformat(edited["edited_at"]) >= datetime.fromisoformat(edited["created_at"])
    assert await dm_items(bob, alice.id) == [edited]
    assert await dm_items(alice, bob.id) == [edited]


async def test_2_5_4_edit_applies_text_rules(make_client: ClientFactory) -> None:
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm(alice, bob, "x")
    expect(await edit_dm(alice, bob.id, message["id"], "   "), 422)
    expect(await edit_dm(alice, bob.id, message["id"], "a" * (MAX_TEXT_BYTES + 1)), 422)
    expect(await edit_dm(alice, bob.id, message["id"], "bad\x00"), 422)
    expect(await alice.http.patch(dm_message_url(bob.id, message["id"]), json={}), 422)
    ok: Json = expect(await edit_dm(alice, bob.id, message["id"], "€" * (MAX_TEXT_BYTES // 3)), 200)
    assert utf8_len(ok["text"]) == MAX_TEXT_BYTES


async def test_2_5_4_peer_cannot_edit(make_client: ClientFactory) -> None:
    """2.5.4 / 2.5.1 forbidden case: the other participant cannot edit the author's message: 403
    not_author, nothing changes."""
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm(alice, bob, "mine")
    expect(await edit_dm(bob, alice.id, message["id"], "hijack"), 403, "not_author")
    assert await dm_items(alice, bob.id) == [message]


async def test_2_5_4_edit_unknown_or_foreign_message_is_404(make_client: ClientFactory) -> None:
    """Contract: a message id that is not in this dialog (unknown, or in another dialog of the caller) is
    404 message_not_found."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    to_bob = await dm(alice, bob, "to bob")
    to_carol = await dm(alice, carol, "to carol")
    expect(await edit_dm(alice, bob.id, to_bob["id"] + 1000, "x"), 404, "message_not_found")
    expect(await edit_dm(alice, bob.id, to_carol["id"], "x"), 404, "message_not_found")
    expect(await edit_dm(alice, carol.id, to_bob["id"], "x"), 404, "message_not_found")
    assert await dm_items(alice, carol.id) == [to_carol]
    assert await dm_items(alice, bob.id) == [to_bob]


async def test_2_5_4_room_and_dialog_ids_are_not_interchangeable_for_edit_and_delete(
    make_client: ClientFactory,
) -> None:
    """2.5.1 isolation: a room message cannot be edited or deleted through a dialog route, and a dialog
    message cannot be edited or deleted through a room route (404 message_not_found), even by its author."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    room_messages = [await send(alice, room["id"], f"room {i}") for i in range(3)]
    dms = [await dm(alice, bob, f"dm {i}") for i in range(3)]
    room_only = next(m["id"] for m in room_messages if m["id"] not in {d["id"] for d in dms})
    dm_only = next(m["id"] for m in dms if m["id"] not in {r["id"] for r in room_messages})

    expect(await edit_dm(alice, bob.id, room_only, "x"), 404, "message_not_found")
    expect(await delete_dm(alice, bob.id, room_only), 404, "message_not_found")
    expect(await edit_message(alice, room["id"], dm_only, "x"), 404, "message_not_found")
    expect(await delete_message(alice, room["id"], dm_only), 404, "message_not_found")
    assert await dm_items(bob, alice.id) == dms
    assert await history_items(bob, room["id"]) == room_messages


async def test_2_5_1_dialog_messages_are_not_in_room_history(make_client: ClientFactory) -> None:
    """2.5.1: dialog messages never appear in a room history and room messages never in a dialog."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    in_room = await send(alice, room["id"], "room")
    in_dialog = await dm(alice, bob, "dialog")
    assert await history_items(bob, room["id"]) == [in_room]
    assert await dm_items(bob, alice.id) == [in_dialog]


# --- 2.5.5 deletion ------------------------------------------------------------------------------


async def test_2_5_5_author_deletes_dialog_message(make_client: ClientFactory) -> None:
    """2.5.5: the author deletes their dialog message: 204, gone for both sides; deleting again is 404."""
    alice, bob = await befriended(make_client, "alice", "bob")
    keep = await dm(bob, alice, "keep")
    gone = await dm(alice, bob, "gone")
    expect(await delete_dm(alice, bob.id, gone["id"]), 204)
    assert await dm_items(alice, bob.id) == [keep]
    assert await dm_items(bob, alice.id) == [keep]
    expect(await delete_dm(alice, bob.id, gone["id"]), 404, "message_not_found")
    expect(await edit_dm(alice, bob.id, gone["id"], "x"), 404, "message_not_found")


async def test_2_5_5_peer_cannot_delete_no_admins_in_dialogs(make_client: ClientFactory) -> None:
    """2.5.1 / 2.5.5 forbidden case: dialogs have no admins: the other participant cannot delete the
    author's message (403 not_author), also when they are an admin of a room both are in."""
    room, (bob, alice) = await room_with(make_client, "bob", "alice")  # bob owns the room
    await befriend(alice, bob)
    message = await dm(alice, bob, "mine")
    expect(await delete_dm(bob, alice.id, message["id"]), 403, "not_author")
    assert await dm_items(alice, bob.id) == [message]
    assert room["owner"] == bob.ref


async def test_2_5_5_delete_unknown_or_foreign_message_is_404(make_client: ClientFactory) -> None:
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    to_bob = await dm(alice, bob, "to bob")
    to_carol = await dm(alice, carol, "to carol")
    expect(await delete_dm(alice, bob.id, to_bob["id"] + 1000), 404, "message_not_found")
    expect(await delete_dm(alice, bob.id, to_carol["id"]), 404, "message_not_found")
    assert await dm_items(alice, carol.id) == [to_carol]


# --- 2.3.5 / 2.3.6 write rules by state ----------------------------------------------------------


async def test_2_3_6_unfriended_dialog_is_read_only(make_client: ClientFactory) -> None:
    """2.3.6: after unfriending, the history stays readable by both, but send, edit and delete are 403
    not_friends (also for one's own messages)."""
    alice, bob = await befriended(make_client, "alice", "bob")
    mine = await dm(alice, bob, "mine")
    theirs = await dm(bob, alice, "theirs")
    expect(await unfriend(bob, alice.id), 204)

    expect(await post_dm(alice, bob.id, "x"), 403, "not_friends")
    expect(await edit_dm(alice, bob.id, mine["id"], "x"), 403, "not_friends")
    expect(await delete_dm(alice, bob.id, mine["id"]), 403, "not_friends")
    expect(await delete_dm(bob, alice.id, theirs["id"]), 403, "not_friends")
    assert await dm_items(alice, bob.id) == [mine, theirs]
    assert await dm_items(bob, alice.id) == [mine, theirs]


async def test_2_3_5_blocked_dialog_is_frozen_for_both(make_client: ClientFactory) -> None:
    """2.3.5: after a ban the history stays visible to both, but is read-only for both: send, edit and
    delete are 403 blocked, for the banner too."""
    alice, bob = await befriended(make_client, "alice", "bob")
    mine = await dm(alice, bob, "mine")
    theirs = await dm(bob, alice, "theirs", reply_to_id=mine["id"])
    expect(await user_ban(alice, bob.id), 204)

    for actor, peer, own in ((alice, bob, mine), (bob, alice, theirs)):
        expect(await post_dm(actor, peer.id, "x"), 403, "blocked")
        expect(await edit_dm(actor, peer.id, own["id"], "x"), 403, "blocked")
        expect(await delete_dm(actor, peer.id, own["id"]), 403, "blocked")
    assert await dm_items(alice, bob.id) == [mine, theirs]
    assert await dm_items(bob, alice.id) == [mine, theirs]
    assert await dialog(bob, alice.id) == dialog_of(alice, "blocked", theirs["id"])


async def test_2_3_5_frozen_history_pages_like_any_other(make_client: ClientFactory) -> None:
    """2.3.5 / contract: reading is allowed in every state, with the same paging."""
    alice, bob = await befriended(make_client, "alice", "bob")
    ids = [(await dm(alice, bob, f"m{i}"))["id"] for i in range(5)]
    expect(await user_ban(bob, alice.id), 204)
    page = await dm_history(alice, bob.id, limit=2)
    assert [m["id"] for m in page["items"]] == ids[-2:]
    assert page["has_more"] is True
    assert await dm_ids(bob, alice.id, before=ids[2]) == ids[:2]


async def test_check_order_blocked_before_not_friends_before_message_checks(
    make_client: ClientFactory,
) -> None:
    """Contract order after the peer checks: blocked, not_friends, then reply_not_found /
    message_not_found, then not_author."""
    alice, bob = await befriended(make_client, "alice", "bob")
    mine = await dm(alice, bob, "mine")
    theirs = await dm(bob, alice, "theirs")
    missing = theirs["id"] + 1000

    expect(await unfriend(alice, bob.id), 204)  # not friends, not blocked
    expect(await post_dm(alice, bob.id, "x", reply_to_id=missing), 403, "not_friends")
    expect(await edit_dm(alice, bob.id, missing, "x"), 403, "not_friends")
    expect(await edit_dm(alice, bob.id, theirs["id"], "x"), 403, "not_friends")
    expect(await delete_dm(alice, bob.id, missing), 403, "not_friends")
    expect(await delete_dm(alice, bob.id, theirs["id"]), 403, "not_friends")

    expect(await user_ban(bob, alice.id), 204)  # blocked and not friends: blocked wins
    expect(await post_dm(alice, bob.id, "x", reply_to_id=missing), 403, "blocked")
    expect(await edit_dm(alice, bob.id, missing, "x"), 403, "blocked")
    expect(await delete_dm(alice, bob.id, theirs["id"]), 403, "blocked")

    expect(await user_unban(bob, alice.id), 204)
    await befriend(alice, bob)  # active: message checks come next
    expect(await edit_dm(alice, bob.id, missing, "x"), 404, "message_not_found")
    expect(await edit_dm(alice, bob.id, theirs["id"], "x"), 403, "not_author")
    expect(await delete_dm(alice, bob.id, missing), 404, "message_not_found")
    expect(await delete_dm(alice, bob.id, theirs["id"]), 403, "not_author")
    expect(await post_dm(alice, bob.id, "x", reply_to_id=missing), 404, "reply_not_found")
    assert await dm_items(alice, bob.id) == [mine, theirs]


async def test_2_3_6_writing_resumes_after_refriending(make_client: ClientFactory) -> None:
    """2.3.6: after unban and a new friendship, the same dialog is active again with its old history."""
    alice, bob = await befriended(make_client, "alice", "bob")
    old = await dm(alice, bob, "old")
    expect(await user_ban(alice, bob.id), 204)
    expect(await user_unban(alice, bob.id), 204)
    expect(await post_dm(alice, bob.id, "x"), 403, "not_friends")
    await befriend(bob, alice)
    new = await dm(bob, alice, "new", reply_to_id=old["id"])
    assert await dm_items(alice, bob.id) == [old, new]
    edited: Json = expect(await edit_dm(alice, bob.id, old["id"], "old, edited"), 200)
    assert edited["edited_at"] is not None


# --- 2.5.1 isolation from third users ------------------------------------------------------------


async def test_2_5_1_third_user_cannot_read_or_touch_a_dialog_of_others(make_client: ClientFactory) -> None:
    """2.5.1: a dialog has a fixed participant list of two. Carol, friends with both alice and bob, cannot
    read their dialog (her dialog with either of them is her own and empty), cannot edit, delete or reply
    to its messages (404), and it is not in her dialog list."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    await befriend(bob, carol)
    first = await dm(alice, bob, "private one")
    second = await dm(bob, alice, "private two")

    for peer in (alice, bob):
        page = await dm_history(carol, peer.id)
        assert page == {"items": [], "has_more": False}
        assert await dm_items(carol, peer.id, before=second["id"] + 1) == []
        assert (await dialog(carol, peer.id))["last_message_id"] is None
        for message in (first, second):
            response = await edit_dm(carol, peer.id, message["id"], "hijack")
            expect(response, 404, "message_not_found")
            assert "private" not in response.text
            expect(await delete_dm(carol, peer.id, message["id"]), 404, "message_not_found")
            expect(await post_dm(carol, peer.id, "x", reply_to_id=message["id"]), 404, "reply_not_found")
    assert await dialog_list(carol) == []
    assert await dm_items(alice, bob.id) == [first, second]


async def test_2_5_1_stranger_cannot_touch_a_dialog_of_others(make_client: ClientFactory) -> None:
    """2.5.1: eve, friends with nobody, gets only her own (empty) dialog views and 403 not_friends on
    writes; the alice-bob messages never show."""
    alice, bob, eve = await people(make_client, "alice", "bob", "eve")
    await befriend(alice, bob)
    message = await dm(alice, bob, "secret")
    for peer in (alice, bob):
        response = await get_dm_history(eve, peer.id)
        assert expect(response, 200) == {"items": [], "has_more": False}
        assert "secret" not in response.text
        expect(await edit_dm(eve, peer.id, message["id"], "x"), 403, "not_friends")
        expect(await delete_dm(eve, peer.id, message["id"]), 403, "not_friends")
    assert await dm_items(bob, alice.id) == [message]


async def test_2_5_1_each_pair_has_its_own_history(make_client: ClientFactory) -> None:
    """2.5.1: alice's dialogs with bob and with carol hold only their own messages, also when paging with
    an id from the other dialog."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    b1 = await dm(alice, bob, "b1")
    c1 = await dm(carol, alice, "c1")
    b2 = await dm(bob, alice, "b2")
    c2 = await dm(alice, carol, "c2")
    assert await dm_ids(alice, bob.id) == [b1["id"], b2["id"]]
    assert await dm_ids(alice, carol.id) == [c1["id"], c2["id"]]
    assert await dm_ids(alice, bob.id, before=c2["id"]) == [b1["id"], b2["id"]]
    assert await dm_ids(carol, alice.id) == [c1["id"], c2["id"]]


# --- 2.5.6 history and paging --------------------------------------------------------------------


async def test_2_5_6_empty_dialog_history(make_client: ClientFactory) -> None:
    """Contract: an empty page when no message exists (friends or not)."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    await befriend(alice, bob)
    assert await dm_history(alice, bob.id) == {"items": [], "has_more": False}
    assert await dm_history(alice, carol.id) == {"items": [], "has_more": False}


async def test_2_5_6_and_3_3_dialog_paging(make_client: ClientFactory) -> None:
    """2.5.6 / 3.3: dialog history pages exactly like room history: newest page first (default 50), then
    `before` = oldest loaded id, every message once, in order, has_more false only on the last page."""
    alice, bob = await befriended(make_client, "alice", "bob")
    sent = [(await dm(alice if i % 2 else bob, bob if i % 2 else alice, f"m{i}"))["id"] for i in range(60)]

    newest = await dm_history(bob, alice.id)
    assert [m["id"] for m in newest["items"]] == sent[-50:]
    assert newest["has_more"] is True

    collected: list[int] = []
    sizes: list[int] = []
    params: dict[str, str | int] = {"limit": 25}
    while True:
        page = await dm_history(alice, bob.id, **params)
        ids = [m["id"] for m in page["items"]]
        assert ids == sorted(ids)
        sizes.append(len(ids))
        collected = ids + collected
        if not page["has_more"]:
            break
        assert len(sizes) < 10, "paging does not end"
        params = {"limit": 25, "before": ids[0]}
    assert collected == sent
    assert sizes == [25, 25, 10]


@pytest.mark.parametrize(("count", "limit", "has_more"), [(3, 3, False), (3, 2, True), (1, 1, False)])
async def test_2_5_6_dialog_has_more_boundary(
    make_client: ClientFactory, count: int, limit: int, has_more: bool
) -> None:
    alice, bob = await befriended(make_client, "alice", "bob")
    ids = [(await dm(alice, bob, f"m{i}"))["id"] for i in range(count)]
    page = await dm_history(alice, bob.id, limit=limit)
    assert [m["id"] for m in page["items"]] == ids[-limit:]
    assert page["has_more"] is has_more


async def test_2_5_6_dialog_limit_bounds(make_client: ClientFactory) -> None:
    alice, bob = await befriended(make_client, "alice", "bob")
    ids = [(await dm(alice, bob, f"m{i}"))["id"] for i in range(3)]
    assert await dm_ids(alice, bob.id, limit=1) == ids[-1:]
    assert await dm_ids(alice, bob.id, limit=100) == ids
    assert await dm_ids(alice, bob.id, before=ids[0]) == []
    assert await dm_ids(alice, bob.id, before=ids[-1] + 1000) == ids


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 101}, {"limit": "ten"}, {"before": 0}, {"before": "abc"}, {"before": "1.5"}],
)
async def test_2_5_6_bad_dialog_paging_parameters_are_422(
    make_client: ClientFactory, params: dict[str, str | int]
) -> None:
    """Contract: same validation as room history: before >= 1, limit 1-100, integers; else 422."""
    alice, bob = await befriended(make_client, "alice", "bob")
    await dm(alice, bob, "x")
    expect(await get_dm_history(alice, bob.id, **params), 422)


# --- authentication and CSRF ---------------------------------------------------------------------


DIALOG_ROUTES: list[tuple[str, str, Json | None]] = [
    ("GET", "/api/dialogs", None),
    ("GET", "/api/dialogs/1", None),
    ("GET", "/api/dialogs/1/messages", None),
    ("GET", "/api/dialogs/1/messages?limit=0", None),  # 401 before 422
    ("POST", "/api/dialogs/1/messages", {"text": "x"}),
    ("POST", "/api/dialogs/1/messages", {"text": ""}),  # 401 before 422
    ("PATCH", "/api/dialogs/1/messages/1", {"text": "x"}),
    ("DELETE", "/api/dialogs/1/messages/1", None),
]


@pytest.mark.parametrize(("method", "url", "body"), DIALOG_ROUTES)
async def test_dialog_routes_need_authentication(
    make_client: ClientFactory, method: str, url: str, body: Json | None
) -> None:
    """Contract: all dialog routes are auth: 401 not_authenticated without a session, before validation."""
    anonymous = make_client()
    expect(await anonymous.request(method, url, json=body), 401, "not_authenticated")


async def test_dialog_writes_need_csrf_header(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: POST, PATCH and DELETE on dialog routes without the CSRF header are 403
    csrf_check_failed and change nothing."""
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm(alice, bob, "x")
    async with bare_client(app) as browser:
        browser.cookies = alice.http.cookies
        expect(await browser.post(dm_url(bob.id), json={"text": "y"}), 403, "csrf_check_failed")
        expect(
            await browser.patch(dm_message_url(bob.id, message["id"]), json={"text": "y"}),
            403,
            "csrf_check_failed",
        )
        expect(await browser.delete(dm_message_url(bob.id, message["id"])), 403, "csrf_check_failed")
    assert await dm_items(bob, alice.id) == [message]
