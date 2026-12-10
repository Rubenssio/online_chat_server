"""M04 acceptance tests: room messages over HTTP (send, reply, edit, delete, history, access).

Requirements: 2.5.2 message content and the 3 KB limit, 2.5.3 replies, 2.5.4 editing, 2.5.5 deletion,
2.5.6 / 3.3 persistent chronological history with paging, 3.2 (history stays fast: keyset paging),
2.4.6 room deletion deletes its messages, 2.4.8 losing membership means losing access to messages.
Contract: docs/api.md, "M04 Room messaging" (room setup from "M03 Rooms").

The helpers at the top are shared with `test_m04_realtime.py` (import them from here).
Each user is a separate browser from `make_client`; a test registers at most 10 users (rate limit).
"""

import asyncio
from datetime import datetime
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
    is_iso_datetime,
    joined,
    leave,
    make_admin,
    people,
    remove_admin,
    remove_member,
    unban,
)

MESSAGE_KEYS = {"id", "room_id", "author", "text", "created_at", "edited_at", "reply_to", "attachment"}
REPLY_KEYS = {"id", "author", "text", "attachment_name"}
MAX_TEXT_BYTES = 3072  # 2.5.2: 3 KB, measured in UTF-8 bytes
_UNSET: Any = object()


# --- shared helpers ------------------------------------------------------------------------------


def messages_url(room_id: int) -> str:
    return f"/api/rooms/{room_id}/messages"


def message_url(room_id: int, message_id: int) -> str:
    return f"/api/rooms/{room_id}/messages/{message_id}"


def assert_message_shape(message: Json) -> None:
    """The `Message` object has exactly the documented fields with the documented types."""
    assert set(message) == MESSAGE_KEYS, message
    assert isinstance(message["id"], int)
    assert isinstance(message["room_id"], int)
    assert isinstance(message["text"], str)
    assert is_iso_datetime(message["created_at"]), message
    assert message["edited_at"] is None or is_iso_datetime(message["edited_at"]), message
    author = message["author"]
    assert author is None or set(author) == {"id", "username"}, message
    reply = message["reply_to"]
    if reply is not None:
        assert set(reply) == REPLY_KEYS, message
        assert reply["author"] is None or set(reply["author"]) == {"id", "username"}, message


async def post_message(
    who: Person, room_id: int, text: Any = "hello", reply_to_id: Any = _UNSET
) -> httpx.Response:
    """POST a message; `reply_to_id` left out of the body unless given (it may be given as None)."""
    body: Json = {"text": text}
    if reply_to_id is not _UNSET:
        body["reply_to_id"] = reply_to_id
    return await who.http.post(messages_url(room_id), json=body)


async def send(who: Person, room_id: int, text: str = "hello", reply_to_id: int | None = None) -> Json:
    """Send and assert success; returns the Message."""
    response = await post_message(who, room_id, text, _UNSET if reply_to_id is None else reply_to_id)
    message: Json = expect(response, 201)
    assert_message_shape(message)
    return message


async def edit_message(who: Person, room_id: int, message_id: int, text: Any) -> httpx.Response:
    return await who.http.patch(message_url(room_id, message_id), json={"text": text})


async def delete_message(who: Person, room_id: int, message_id: int) -> httpx.Response:
    return await who.http.delete(message_url(room_id, message_id))


async def get_history(who: Person, room_id: int, **params: str | int) -> httpx.Response:
    return await who.http.get(messages_url(room_id), params=params)


async def history(who: Person, room_id: int, **params: str | int) -> Json:
    """One history page `{"items", "has_more"}`, asserted 200 and well formed."""
    page: Json = expect(await get_history(who, room_id, **params), 200)
    assert set(page) == {"items", "has_more"}, page
    assert isinstance(page["has_more"], bool)
    for message in page["items"]:
        assert_message_shape(message)
    return page


async def history_items(who: Person, room_id: int, **params: str | int) -> list[Json]:
    items: list[Json] = (await history(who, room_id, **params))["items"]
    return items


async def history_ids(who: Person, room_id: int, **params: str | int) -> list[int]:
    return [message["id"] for message in await history_items(who, room_id, **params)]


async def room_with(
    make_client: ClientFactory, *usernames: str, name: str = "lobby", visibility: str | None = None
) -> tuple[Json, list[Person]]:
    """Register `usernames`; the first creates the room, the others join it (by invitation if private)."""
    users = await people(make_client, *usernames)
    room = await create_room(users[0], name, visibility=visibility)
    for user in users[1:]:
        if visibility == "private":
            expect(await invite(users[0], room["id"], user.username), 204)
        await joined(user, room["id"])
    return room, users


def utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


# --- 2.5.2 sending and message content -----------------------------------------------------------


async def test_2_5_2_send_returns_message_and_it_is_in_history(make_client: ClientFactory) -> None:
    """2.5.2: a member sends a message: 201 with a Message (author, room, no edit, no reply), and it is
    then in the room history for every member."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")

    message = await send(bob, room["id"], "Hello team")
    assert message["room_id"] == room["id"]
    assert message["author"] == bob.ref
    assert message["text"] == "Hello team"
    assert message["edited_at"] is None
    assert message["reply_to"] is None

    for who in (alice, bob):
        assert await history_items(who, room["id"]) == [message]


async def test_2_5_2_owner_can_send(make_client: ClientFactory) -> None:
    """2.5.2: the owner is a member and can send (and read) like anyone else."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await send(alice, room["id"], "first")
    assert message["author"] == alice.ref
    assert await history_ids(alice, room["id"]) == [message["id"]]


@pytest.mark.parametrize(
    "text",
    [
        "line one\nline two\n\nline four",  # multiline
        "Hello 😀👍🎉",  # emoji
        "family: 👨‍👩‍👧‍👦",  # zero-width joiner sequence
        "flag 🇦🇲 and skin tone 👋🏽",
        "Привет, 世界, مرحبا, שלום",  # UTF-8, other scripts and directions
        "tab\tseparated\tvalues",  # \t is allowed
        "  padded on both sides  ",  # not trimmed
        "\n\nleading and trailing newlines\n\n",  # not trimmed
        "a",  # one character is enough
        "<script>alert(1)</script> & \"quotes\" 'single'",  # stored as plain text
    ],
)
async def test_2_5_2_text_is_stored_and_returned_exactly(make_client: ClientFactory, text: str) -> None:
    """2.5.2: multiline text, emoji (including ZWJ sequences) and any UTF-8 are stored and returned exactly
    as sent, without trimming."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await send(alice, room["id"], text)
    assert message["text"] == text
    assert [m["text"] for m in await history_items(bob, room["id"])] == [text]


@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        ("one\r\ntwo", "one\ntwo"),
        ("one\rtwo", "one\ntwo"),
        ("a\r\nb\rc\nd", "a\nb\nc\nd"),
        ("\r\n\r\nx\r\n", "\n\nx\n"),
    ],
)
async def test_2_5_2_line_endings_are_normalised(make_client: ClientFactory, raw: str, stored: str) -> None:
    """Contract: `\\r\\n` and `\\r` become `\\n`; nothing else changes."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await send(alice, room["id"], raw)
    assert message["text"] == stored
    assert [m["text"] for m in await history_items(alice, room["id"])] == [stored]


@pytest.mark.parametrize(
    "text",
    [
        "a" * MAX_TEXT_BYTES,  # 3072 one-byte characters
        "é" * (MAX_TEXT_BYTES // 2),  # 1536 two-byte characters
        "€" * (MAX_TEXT_BYTES // 3),  # 1024 three-byte characters
        "😀" * (MAX_TEXT_BYTES // 4),  # 768 four-byte characters
        "a" * (MAX_TEXT_BYTES - 1) + "\r\n",  # 3073 bytes as sent, 3072 after \r\n -> \n
    ],
)
async def test_2_5_2_text_up_to_3072_utf8_bytes_is_accepted(make_client: ClientFactory, text: str) -> None:
    """2.5.2 boundary: exactly 3 KB (3072 bytes in UTF-8, measured after the line-ending change) is
    accepted."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await send(alice, room["id"], text)
    assert utf8_len(message["text"]) == MAX_TEXT_BYTES


@pytest.mark.parametrize(
    "text",
    [
        "a" * (MAX_TEXT_BYTES + 1),
        "é" * (MAX_TEXT_BYTES // 2) + "a",  # 3073 bytes
        "€" * (MAX_TEXT_BYTES // 3 + 1),  # 1025 characters, 3075 bytes
        "😀" * (MAX_TEXT_BYTES // 4) + "a",  # 3073 bytes
        "😀" * 1000,  # only 1000 characters but 4000 bytes: the limit is bytes, not characters
        "a" * (MAX_TEXT_BYTES - 1) + "\r\n\r\n",  # 3073 bytes after \r\n -> \n
    ],
)
async def test_2_5_2_text_over_3072_utf8_bytes_is_rejected(make_client: ClientFactory, text: str) -> None:
    """2.5.2 forbidden case: more than 3072 UTF-8 bytes is 422, and nothing is stored."""
    room, (alice,) = await room_with(make_client, "alice")
    assert utf8_len(text.replace("\r\n", "\n")) > MAX_TEXT_BYTES
    expect(await post_message(alice, room["id"], text), 422)
    assert await history_items(alice, room["id"]) == []


@pytest.mark.parametrize("text", ["", " ", "   ", "\n", "\n\n\n", "\t", " \t\n ", "\r\n", "\r"])
async def test_2_5_2_blank_text_is_rejected(make_client: ClientFactory, text: str) -> None:
    """Contract: the text must contain at least one non-whitespace character; otherwise 422."""
    room, (alice,) = await room_with(make_client, "alice")
    expect(await post_message(alice, room["id"], text), 422)
    assert await history_items(alice, room["id"]) == []


@pytest.mark.parametrize(
    "text",
    [
        "nul\x00byte",
        "bell\x07",
        "\x1b[31mred\x1b[0m",  # ANSI escape
        "vertical\x0btab",  # Cc, although Python counts it as whitespace
        "form\x0cfeed",
        "del\x7f",
        "next\x85line",  # C1 control (NEL)
        "c1\x9b",
    ],
)
async def test_2_5_2_control_characters_are_rejected(make_client: ClientFactory, text: str) -> None:
    """Contract: Unicode Cc characters other than \\n and \\t are rejected with 422."""
    room, (alice,) = await room_with(make_client, "alice")
    expect(await post_message(alice, room["id"], text), 422)
    assert await history_items(alice, room["id"]) == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"text": None},
        {"text": 123},
        {"text": ["a"]},
        {"text": "ok", "reply_to_id": "abc"},
        {"text": "ok", "reply_to_id": 1.5},
        {"text": "ok", "reply_to_id": [1]},
    ],
)
async def test_2_5_2_malformed_body_is_rejected(make_client: ClientFactory, body: Json) -> None:
    """Contract: `text` is a required string; `reply_to_id` is an optional int or null; otherwise 422."""
    room, (alice,) = await room_with(make_client, "alice")
    expect(await alice.http.post(messages_url(room["id"]), json=body), 422)
    assert await history_items(alice, room["id"]) == []


# --- 2.5.3 replies -------------------------------------------------------------------------------


async def test_2_5_3_reply_carries_quote_of_original(make_client: ClientFactory) -> None:
    """2.5.3: a reply carries `reply_to` = {id, author, text} of the replied-to message, in the POST
    response and in history."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    original = await send(alice, room["id"], "Hello team")

    reply = await send(bob, room["id"], "Hi Alice", reply_to_id=original["id"])
    quote = {"id": original["id"], "author": alice.ref, "text": "Hello team", "attachment_name": None}
    assert reply["reply_to"] == quote
    assert reply["author"] == bob.ref

    items = await history_items(alice, room["id"])
    assert [m["id"] for m in items] == [original["id"], reply["id"]]
    assert items[0]["reply_to"] is None
    assert items[1]["reply_to"] == quote


async def test_2_5_3_explicit_null_reply_to_id_is_not_a_reply(make_client: ClientFactory) -> None:
    """Contract: `reply_to_id` may be null, which means no reply."""
    room, (alice,) = await room_with(make_client, "alice")
    message: Json = expect(await post_message(alice, room["id"], "plain", reply_to_id=None), 201)
    assert message["reply_to"] is None


async def test_2_5_3_reply_to_own_message_and_to_a_reply(make_client: ClientFactory) -> None:
    """2.5.3: any message in the room can be replied to, including one's own and a reply."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    first = await send(alice, room["id"], "first")
    own = await send(alice, room["id"], "self reply", reply_to_id=first["id"])
    assert own["reply_to"] == {
        "id": first["id"],
        "author": alice.ref,
        "text": "first",
        "attachment_name": None,
    }
    nested = await send(bob, room["id"], "reply to reply", reply_to_id=own["id"])
    assert nested["reply_to"] == {
        "id": own["id"],
        "author": alice.ref,
        "text": "self reply",
        "attachment_name": None,
    }


async def test_2_5_3_reply_to_unknown_message_is_404(make_client: ClientFactory) -> None:
    """Contract: replying to a message id that does not exist is 404 reply_not_found; nothing stored."""
    room, (alice,) = await room_with(make_client, "alice")
    existing = await send(alice, room["id"], "exists")
    expect(
        await post_message(alice, room["id"], "x", reply_to_id=existing["id"] + 1000), 404, "reply_not_found"
    )
    assert await history_ids(alice, room["id"]) == [existing["id"]]


async def test_2_5_3_reply_to_message_in_another_room_is_404(make_client: ClientFactory) -> None:
    """Contract forbidden case: a reply must reference a message of the same room, even if the caller
    is a member of both rooms: 404 reply_not_found."""
    alice, bob = await people(make_client, "alice", "bob")
    room_a = await create_room(alice, "room-a")
    room_b = await create_room(alice, "room-b")
    await joined(bob, room_a["id"])
    await joined(bob, room_b["id"])
    in_a = await send(alice, room_a["id"], "in room a")

    expect(await post_message(bob, room_b["id"], "x", reply_to_id=in_a["id"]), 404, "reply_not_found")
    assert await history_items(bob, room_b["id"]) == []


async def test_2_5_3_reply_to_message_of_a_room_the_caller_cannot_see_is_404(
    make_client: ClientFactory,
) -> None:
    """2.4.8 / contract: a message id from a private room the caller is not in cannot be quoted
    (404 reply_not_found, no text leaks)."""
    alice, eve = await people(make_client, "alice", "eve")
    secret = await create_room(alice, "secret", visibility="private")
    hidden = await send(alice, secret["id"], "top secret")
    lobby = await create_room(eve, "lobby")

    response = await post_message(eve, lobby["id"], "x", reply_to_id=hidden["id"])
    expect(response, 404, "reply_not_found")
    assert "top secret" not in response.text


async def test_2_5_3_quote_shows_current_text_after_edit(make_client: ClientFactory) -> None:
    """Contract: `reply_to` shows the replied-to message as it is now (its edited text)."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    original = await send(alice, room["id"], "draft")
    reply = await send(bob, room["id"], "answer", reply_to_id=original["id"])

    expect(await edit_message(alice, room["id"], original["id"], "final"), 200)
    items = {m["id"]: m for m in await history_items(bob, room["id"])}
    assert items[reply["id"]]["reply_to"] == {
        "id": original["id"],
        "author": alice.ref,
        "text": "final",
        "attachment_name": None,
    }


async def test_2_5_3_reply_stays_and_quote_becomes_null_when_original_deleted(
    make_client: ClientFactory,
) -> None:
    """Contract: deleting the replied-to message keeps the reply; its `reply_to` becomes null. A new
    reply to the deleted message is 404 reply_not_found."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    original = await send(alice, room["id"], "to be deleted")
    reply = await send(bob, room["id"], "answer", reply_to_id=original["id"])

    expect(await delete_message(alice, room["id"], original["id"]), 204)
    items = await history_items(bob, room["id"])
    assert [m["id"] for m in items] == [reply["id"]]
    assert items[0]["text"] == "answer"
    assert items[0]["reply_to"] is None

    expect(await post_message(bob, room["id"], "late", reply_to_id=original["id"]), 404, "reply_not_found")


# --- 2.5.4 editing -------------------------------------------------------------------------------


async def test_2_5_4_author_edits_own_message(make_client: ClientFactory) -> None:
    """2.5.4: the author edits their message: 200 with the new text and `edited_at` set; id, author and
    created_at are unchanged; history shows the edit to everyone."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await send(bob, room["id"], "teh typo")

    edited: Json = expect(await edit_message(bob, room["id"], message["id"], "the typo"), 200)
    assert_message_shape(edited)
    assert edited["id"] == message["id"]
    assert edited["text"] == "the typo"
    assert edited["author"] == bob.ref
    assert edited["created_at"] == message["created_at"]
    assert edited["edited_at"] is not None
    assert datetime.fromisoformat(edited["edited_at"]) >= datetime.fromisoformat(edited["created_at"])

    assert await history_items(alice, room["id"]) == [edited]


async def test_2_5_4_every_edit_updates_edited_at(make_client: ClientFactory) -> None:
    """Contract: `edited_at` is set on the first edit and updated on every later one."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await send(alice, room["id"], "v1")
    first: Json = expect(await edit_message(alice, room["id"], message["id"], "v2"), 200)
    await asyncio.sleep(0.05)
    second: Json = expect(await edit_message(alice, room["id"], message["id"], "v3"), 200)
    assert second["text"] == "v3"
    assert datetime.fromisoformat(second["edited_at"]) > datetime.fromisoformat(first["edited_at"])


async def test_2_5_4_edit_keeps_reply_reference(make_client: ClientFactory) -> None:
    """2.5.3 / 2.5.4: editing a reply changes its text only; it is still a reply to the same message."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    original = await send(alice, room["id"], "question")
    reply = await send(bob, room["id"], "answr", reply_to_id=original["id"])
    edited: Json = expect(await edit_message(bob, room["id"], reply["id"], "answer"), 200)
    assert edited["reply_to"] == {
        "id": original["id"],
        "author": alice.ref,
        "text": "question",
        "attachment_name": None,
    }


async def test_2_5_4_edit_applies_text_rules(make_client: ClientFactory) -> None:
    """Contract: edited text follows the same field rules (blank, > 3072 bytes, control characters ->
    422; \\r\\n normalised); a rejected edit changes nothing."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await send(alice, room["id"], "original")
    for bad in ("", "  \n ", "a" * (MAX_TEXT_BYTES + 1), "😀" * 769, "bad\x00", None, 5):
        expect(await edit_message(alice, room["id"], message["id"], bad), 422)
    items = await history_items(alice, room["id"])
    assert items[0]["text"] == "original"
    assert items[0]["edited_at"] is None

    edited: Json = expect(await edit_message(alice, room["id"], message["id"], "x\r\ny"), 200)
    assert edited["text"] == "x\ny"
    limit: Json = expect(await edit_message(alice, room["id"], message["id"], "😀" * 768), 200)
    assert limit["text"] == "😀" * 768


async def test_2_5_4_other_members_cannot_edit(make_client: ClientFactory) -> None:
    """2.5.4 forbidden case: only the author may edit, not another member, not an admin and not the owner
    (403 not_author); the message is unchanged."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    expect(await make_admin(alice, room["id"], carol.id), 204)
    message = await send(bob, room["id"], "mine")

    for who in (alice, carol):  # owner, admin
        expect(await edit_message(who, room["id"], message["id"], "hijacked"), 403, "not_author")
    dave = (await people(make_client, "dave"))[0]  # plain member
    await joined(dave, room["id"])
    expect(await edit_message(dave, room["id"], message["id"], "hijacked"), 403, "not_author")

    items = await history_items(bob, room["id"])
    assert items[0]["text"] == "mine"
    assert items[0]["edited_at"] is None


async def test_2_5_4_edit_unknown_message_is_404(make_client: ClientFactory) -> None:
    """Contract: editing a message id that does not exist (or was deleted) is 404 message_not_found."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await send(alice, room["id"], "x")
    expect(await edit_message(alice, room["id"], message["id"] + 1000, "y"), 404, "message_not_found")
    expect(await delete_message(alice, room["id"], message["id"]), 204)
    expect(await edit_message(alice, room["id"], message["id"], "y"), 404, "message_not_found")


async def test_2_5_4_edit_message_through_another_room_is_404(make_client: ClientFactory) -> None:
    """Contract forbidden case: a message is addressed through its own room only. The author, a member
    of both rooms, gets 404 message_not_found through the other room; a non-author gets the same 404
    (message_not_found is checked before not_author)."""
    alice, bob = await people(make_client, "alice", "bob")
    room_a = await create_room(alice, "room-a")
    room_b = await create_room(alice, "room-b")
    await joined(bob, room_a["id"])
    await joined(bob, room_b["id"])
    message = await send(alice, room_a["id"], "in a")

    expect(await edit_message(alice, room_b["id"], message["id"], "moved?"), 404, "message_not_found")
    expect(await edit_message(bob, room_b["id"], message["id"], "moved?"), 404, "message_not_found")
    assert (await history_items(alice, room_a["id"]))[0]["text"] == "in a"


async def test_2_5_4_former_member_cannot_edit_own_message(make_client: ClientFactory) -> None:
    """2.4.8 / contract: editing needs membership; an author who left gets 403 not_a_member (public
    room) and the message stays unchanged."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await send(bob, room["id"], "before leaving")
    expect(await leave(bob, room["id"]), 204)

    expect(await edit_message(bob, room["id"], message["id"], "after"), 403, "not_a_member")
    assert (await history_items(alice, room["id"]))[0]["text"] == "before leaving"


# --- 2.5.5 deletion ------------------------------------------------------------------------------


async def test_2_5_5_author_deletes_own_message(make_client: ClientFactory) -> None:
    """2.5.5: the author deletes their message: 204, gone from history for everyone; deleting it again
    is 404 message_not_found (not recoverable)."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    keep = await send(bob, room["id"], "keep")
    gone = await send(bob, room["id"], "delete me")

    expect(await delete_message(bob, room["id"], gone["id"]), 204)
    assert await history_ids(alice, room["id"]) == [keep["id"]]
    assert await history_ids(bob, room["id"]) == [keep["id"]]
    expect(await delete_message(bob, room["id"], gone["id"]), 404, "message_not_found")


async def test_2_5_5_admin_and_owner_delete_any_message(make_client: ClientFactory) -> None:
    """2.5.5 / 2.4.7: a room admin deletes another member's message, the owner deletes an admin's
    message, and an admin may delete the owner's message (any message in the room)."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    expect(await make_admin(alice, room["id"], carol.id), 204)
    by_bob = await send(bob, room["id"], "member message")
    by_carol = await send(carol, room["id"], "admin message")
    by_alice = await send(alice, room["id"], "owner message")
    survivor = await send(bob, room["id"], "survivor")

    expect(await delete_message(carol, room["id"], by_bob["id"]), 204)  # admin -> member's
    expect(await delete_message(alice, room["id"], by_carol["id"]), 204)  # owner -> admin's
    expect(await delete_message(carol, room["id"], by_alice["id"]), 204)  # admin -> owner's
    assert await history_ids(bob, room["id"]) == [survivor["id"]]


async def test_2_5_5_plain_member_cannot_delete_others_message(make_client: ClientFactory) -> None:
    """2.5.5 forbidden case: a member who is neither the author nor an admin gets 403 not_author, for a
    member's and for the owner's message; the messages stay."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    by_bob = await send(bob, room["id"], "bob's")
    by_alice = await send(alice, room["id"], "alice's")

    expect(await delete_message(carol, room["id"], by_bob["id"]), 403, "not_author")
    expect(await delete_message(carol, room["id"], by_alice["id"]), 403, "not_author")
    assert await history_ids(alice, room["id"]) == [by_bob["id"], by_alice["id"]]


async def test_2_5_5_demoted_admin_loses_delete_right(make_client: ClientFactory) -> None:
    """2.4.7 / 2.5.5: after losing admin status, a member can no longer delete others' messages."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    expect(await make_admin(alice, room["id"], carol.id), 204)
    expect(await remove_admin(alice, room["id"], carol.id), 204)
    message = await send(bob, room["id"], "bob's")

    expect(await delete_message(carol, room["id"], message["id"]), 403, "not_author")
    assert await history_ids(bob, room["id"]) == [message["id"]]


async def test_2_5_5_former_member_cannot_delete_own_message(make_client: ClientFactory) -> None:
    """2.4.8 / contract: an author deletes only while a member. After leaving: 403 not_a_member; after
    being removed (banned) from a public room: 403 not_a_member. The messages stay."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    by_bob = await send(bob, room["id"], "bob's")
    by_carol = await send(carol, room["id"], "carol's")
    expect(await leave(bob, room["id"]), 204)
    expect(await remove_member(alice, room["id"], carol.id), 204)

    expect(await delete_message(bob, room["id"], by_bob["id"]), 403, "not_a_member")
    expect(await delete_message(carol, room["id"], by_carol["id"]), 403, "not_a_member")
    assert await history_ids(alice, room["id"]) == [by_bob["id"], by_carol["id"]]


async def test_2_5_5_admin_deletes_message_of_former_member(make_client: ClientFactory) -> None:
    """2.5.5 / 2.5.6: a former member's messages stay in history (author still shown) and an admin can
    still delete them."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await send(bob, room["id"], "left behind")
    expect(await leave(bob, room["id"]), 204)

    items = await history_items(alice, room["id"])
    assert items == [message]
    assert items[0]["author"] == bob.ref
    expect(await delete_message(alice, room["id"], message["id"]), 204)
    assert await history_items(alice, room["id"]) == []


async def test_2_5_5_delete_message_through_another_room_is_404(make_client: ClientFactory) -> None:
    """Contract forbidden case: an admin of room B cannot delete a message of room A through room B
    (404 message_not_found); the author gets the same."""
    alice, bob = await people(make_client, "alice", "bob")
    room_a = await create_room(alice, "room-a")
    room_b = await create_room(bob, "room-b")
    await joined(alice, room_b["id"])
    await joined(bob, room_a["id"])
    message = await send(alice, room_a["id"], "in a")

    expect(await delete_message(bob, room_b["id"], message["id"]), 404, "message_not_found")  # owner of b
    expect(await delete_message(alice, room_b["id"], message["id"]), 404, "message_not_found")  # author
    assert await history_ids(alice, room_a["id"]) == [message["id"]]


async def test_2_5_5_delete_unknown_message_is_404(make_client: ClientFactory) -> None:
    """Contract: deleting a message id that does not exist is 404 message_not_found, also for a member
    who could not delete it anyway (message_not_found before not_author)."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await send(alice, room["id"], "x")
    expect(await delete_message(alice, room["id"], message["id"] + 1000), 404, "message_not_found")
    expect(await delete_message(bob, room["id"], message["id"] + 1000), 404, "message_not_found")


# --- 2.5.6 / 3.3 history and paging --------------------------------------------------------------


async def test_2_5_6_empty_room_has_empty_history(make_client: ClientFactory) -> None:
    room, (alice,) = await room_with(make_client, "alice")
    assert await history(alice, room["id"]) == {"items": [], "has_more": False}


async def test_2_5_6_history_is_chronological(make_client: ClientFactory) -> None:
    """2.5.6: messages from several authors come back oldest first, ids increasing (id order is
    chronological order)."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    sent = [
        await send(alice, room["id"], "1"),
        await send(bob, room["id"], "2"),
        await send(alice, room["id"], "3"),
        await send(bob, room["id"], "4"),
    ]
    ids = [m["id"] for m in sent]
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)
    items = await history_items(bob, room["id"])
    assert [m["text"] for m in items] == ["1", "2", "3", "4"]
    assert [m["id"] for m in items] == ids
    created = [datetime.fromisoformat(m["created_at"]) for m in items]
    assert created == sorted(created)


async def test_2_5_6_and_3_3_paging_through_120_messages(make_client: ClientFactory) -> None:
    """2.5.6 / 3.3 infinite scroll: without `before` the newest page (default limit 50); paging back with
    `before` = oldest loaded id returns every message exactly once, in order, with has_more false only
    on the last page."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    sent_ids = [(await send(alice if i % 2 else bob, room["id"], f"m{i}"))["id"] for i in range(120)]

    newest = await history(alice, room["id"])
    assert [m["id"] for m in newest["items"]] == sent_ids[-50:]
    assert newest["has_more"] is True

    for limit, sizes in ((50, [50, 50, 20]), (100, [100, 20]), (7, [7] * 17 + [1])):
        collected: list[int] = []
        page_sizes: list[int] = []
        params: dict[str, str | int] = {"limit": limit}
        while True:
            page = await history(alice, room["id"], **params)
            ids = [m["id"] for m in page["items"]]
            assert ids == sorted(ids), "each page is oldest first"
            page_sizes.append(len(ids))
            collected = ids + collected
            if not page["has_more"]:
                break
            assert len(page_sizes) < 30, "paging does not end"
            params = {"limit": limit, "before": ids[0]}
        assert collected == sent_ids, f"limit={limit}: gaps, duplicates or wrong order"
        assert page_sizes == sizes


@pytest.mark.parametrize(
    ("count", "limit", "has_more"), [(5, 5, False), (5, 4, True), (5, 6, False), (1, 1, False)]
)
async def test_2_5_6_has_more_boundary(
    make_client: ClientFactory, count: int, limit: int, has_more: bool
) -> None:
    """Contract: has_more is true only when older messages exist beyond the returned ones."""
    room, (alice,) = await room_with(make_client, "alice")
    ids = [(await send(alice, room["id"], f"m{i}"))["id"] for i in range(count)]
    page = await history(alice, room["id"], limit=limit)
    assert [m["id"] for m in page["items"]] == ids[-limit:]
    assert page["has_more"] is has_more


async def test_2_5_6_before_returns_older_messages_only(make_client: ClientFactory) -> None:
    """Contract: `before` returns the newest `limit` messages with id < before; it need not be an existing
    id (a deleted one, one above all ids, or below all ids)."""
    room, (alice,) = await room_with(make_client, "alice")
    ids = [(await send(alice, room["id"], f"m{i}"))["id"] for i in range(6)]

    page = await history(alice, room["id"], before=ids[3], limit=2)
    assert [m["id"] for m in page["items"]] == ids[1:3]
    assert page["has_more"] is True

    page = await history(alice, room["id"], before=ids[3])
    assert [m["id"] for m in page["items"]] == ids[:3]
    assert page["has_more"] is False

    expect(await delete_message(alice, room["id"], ids[4]), 204)
    page = await history(alice, room["id"], before=ids[4])  # deleted id
    assert [m["id"] for m in page["items"]] == ids[:4]

    page = await history(alice, room["id"], before=ids[-1] + 1000)  # beyond all ids
    assert [m["id"] for m in page["items"]] == ids[:4] + ids[5:]
    assert page["has_more"] is False

    assert await history(alice, room["id"], before=ids[0]) == {"items": [], "has_more": False}


async def test_2_5_6_history_is_per_room(make_client: ClientFactory) -> None:
    """2.5.6: a room's history holds only its own messages, also when paging with ids from another room."""
    alice = (await people(make_client, "alice"))[0]
    room_a = await create_room(alice, "room-a")
    room_b = await create_room(alice, "room-b")
    a1 = await send(alice, room_a["id"], "a1")
    b1 = await send(alice, room_b["id"], "b1")
    a2 = await send(alice, room_a["id"], "a2")
    b2 = await send(alice, room_b["id"], "b2")

    assert await history_ids(alice, room_a["id"]) == [a1["id"], a2["id"]]
    assert await history_ids(alice, room_b["id"]) == [b1["id"], b2["id"]]
    assert await history_ids(alice, room_a["id"], before=b2["id"]) == [a1["id"], a2["id"]]
    assert all(m["room_id"] == room_b["id"] for m in await history_items(alice, room_b["id"]))


@pytest.mark.parametrize("limit", [1, 100])
async def test_2_5_6_limit_bounds_accepted(make_client: ClientFactory, limit: int) -> None:
    """Contract boundary: limit 1 and 100 are accepted."""
    room, (alice,) = await room_with(make_client, "alice")
    ids = [(await send(alice, room["id"], f"m{i}"))["id"] for i in range(3)]
    assert await history_ids(alice, room["id"], limit=limit) == ids[-limit:]


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 101}, {"limit": -1}, {"limit": "ten"}, {"before": "abc"}, {"before": "1.5"}],
)
async def test_2_5_6_bad_paging_parameters_are_422(
    make_client: ClientFactory, params: dict[str, str | int]
) -> None:
    """Contract: limit outside 1-100 or a non-integer limit/before is 422."""
    room, (alice,) = await room_with(make_client, "alice")
    await send(alice, room["id"], "x")
    expect(await get_history(alice, room["id"], **params), 422)


async def test_2_5_6_messages_persist_across_sessions(make_client: ClientFactory) -> None:
    """2.5.6 / 3.3: messages are stored, not held per session: after signing out and in again (a new
    session), the history is the same."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    sent = [await send(alice, room["id"], "one"), await send(alice, room["id"], "two")]
    expect(await bob.http.post("/api/auth/logout"), 204)
    expect(await get_history(bob, room["id"]), 401, "not_authenticated")
    expect(await login(bob.http, "bob@example.com"), 200)
    assert await history_items(bob, room["id"]) == sent


# --- 2.4.8 access ---------------------------------------------------------------------------------


async def test_2_4_8_non_member_of_public_room_is_403(make_client: ClientFactory) -> None:
    """Contract: reading and writing need membership, also in public rooms: a non-member gets 403
    not_a_member for history, send, edit and delete."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    eve = (await people(make_client, "eve"))[0]
    message = await send(bob, room["id"], "public but members only")

    for response in (
        await get_history(eve, room["id"]),
        await post_message(eve, room["id"], "hi"),
        await edit_message(eve, room["id"], message["id"], "x"),
        await delete_message(eve, room["id"], message["id"]),
    ):
        expect(response, 403, "not_a_member")
        assert "public but members only" not in response.text
    assert await history_items(alice, room["id"]) == [message]


async def test_2_4_8_non_member_of_private_room_gets_404(make_client: ClientFactory) -> None:
    """Contract: a private room does not exist for a non-member, including a user with a pending
    invitation: 404 room_not_found for history, send, edit and delete."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob", visibility="private")
    eve, ivan = await people(make_client, "eve", "ivan")
    expect(await invite(alice, room["id"], "ivan"), 204)  # ivan only holds an invitation
    message = await send(bob, room["id"], "secret")

    for outsider in (eve, ivan):
        for response in (
            await get_history(outsider, room["id"]),
            await post_message(outsider, room["id"], "hi"),
            await edit_message(outsider, room["id"], message["id"], "x"),
            await delete_message(outsider, room["id"], message["id"]),
        ):
            expect(response, 404, "room_not_found")
            assert "secret" not in response.text
    assert await history_items(alice, room["id"]) == [message]


async def test_2_4_8_unknown_room_is_404(make_client: ClientFactory) -> None:
    room, (alice,) = await room_with(make_client, "alice")
    missing = room["id"] + 1000
    expect(await get_history(alice, missing), 404, "room_not_found")
    expect(await post_message(alice, missing, "x"), 404, "room_not_found")
    expect(await edit_message(alice, missing, 1, "x"), 404, "room_not_found")
    expect(await delete_message(alice, missing, 1), 404, "room_not_found")


async def test_2_4_8_left_member_loses_access_and_regains_on_rejoin(make_client: ClientFactory) -> None:
    """2.4.8: a member who leaves a public room loses access to its messages at once (403 not_a_member);
    after joining again they can read and send."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await send(alice, room["id"], "before")
    expect(await leave(bob, room["id"]), 204)

    expect(await get_history(bob, room["id"]), 403, "not_a_member")
    expect(await post_message(bob, room["id"], "x"), 403, "not_a_member")

    await joined(bob, room["id"])
    expect(await get_history(bob, room["id"]), 200)
    await send(bob, room["id"], "back")


async def test_2_4_8_removed_or_banned_member_loses_access(make_client: ClientFactory) -> None:
    """2.4.8: a member removed by an admin, or banned through the ban list, loses access to the room's
    messages at once (public room: 403 not_a_member); the ban keeps them out until unbanned."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    message = await send(alice, room["id"], "hello")
    expect(await remove_member(alice, room["id"], bob.id), 204)
    expect(await ban(alice, room["id"], carol.id), 204)

    for gone in (bob, carol):
        expect(await get_history(gone, room["id"]), 403, "not_a_member")
        expect(await post_message(gone, room["id"], "x"), 403, "not_a_member")
        expect(await edit_message(gone, room["id"], message["id"], "x"), 403, "not_a_member")
        expect(await delete_message(gone, room["id"], message["id"]), 403, "not_a_member")
        expect(await gone.http.post(f"/api/rooms/{room['id']}/join"), 403, "banned_from_room")

    expect(await unban(alice, room["id"], bob.id), 204)
    expect(await get_history(bob, room["id"]), 403, "not_a_member")  # unban does not re-add
    await joined(bob, room["id"])
    expect(await get_history(bob, room["id"]), 200)


async def test_2_4_8_removed_member_of_private_room_gets_404(make_client: ClientFactory) -> None:
    """2.4.8: after removal from (or leaving) a private room the room is invisible: 404 room_not_found."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol", visibility="private")
    message = await send(bob, room["id"], "mine")
    expect(await remove_member(alice, room["id"], bob.id), 204)
    expect(await leave(carol, room["id"]), 204)

    for gone in (bob, carol):
        expect(await get_history(gone, room["id"]), 404, "room_not_found")
        expect(await post_message(gone, room["id"], "x"), 404, "room_not_found")
        expect(await edit_message(gone, room["id"], message["id"], "x"), 404, "room_not_found")
        expect(await delete_message(gone, room["id"], message["id"]), 404, "room_not_found")
    assert await history_items(alice, room["id"]) == [message]


async def test_2_4_8_routes_need_authentication(make_client: ClientFactory) -> None:
    """Contract: all message routes are auth: 401 not_authenticated without a session."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await send(alice, room["id"], "x")
    anonymous = make_client()
    expect(await anonymous.get(messages_url(room["id"])), 401, "not_authenticated")
    expect(await anonymous.post(messages_url(room["id"]), json={"text": "x"}), 401, "not_authenticated")
    expect(
        await anonymous.patch(message_url(room["id"], message["id"]), json={"text": "y"}),
        401,
        "not_authenticated",
    )
    expect(await anonymous.delete(message_url(room["id"], message["id"])), 401, "not_authenticated")


async def test_2_4_8_writes_need_csrf_header(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: POST, PATCH and DELETE without the CSRF header are 403 csrf_check_failed and change
    nothing."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await send(alice, room["id"], "x")
    async with bare_client(app) as browser:
        browser.cookies = alice.http.cookies
        expect(await browser.post(messages_url(room["id"]), json={"text": "y"}), 403, "csrf_check_failed")
        expect(
            await browser.patch(message_url(room["id"], message["id"]), json={"text": "y"}),
            403,
            "csrf_check_failed",
        )
        expect(await browser.delete(message_url(room["id"], message["id"])), 403, "csrf_check_failed")
    assert await history_items(alice, room["id"]) == [message]


# --- check order ---------------------------------------------------------------------------------


async def test_check_order_body_validated_before_room_checks(make_client: ClientFactory) -> None:
    """Contract: request bodies are validated first (422), then room_not_found / not_a_member."""
    alice, eve = await people(make_client, "alice", "eve")
    public = await create_room(alice, "lobby")
    private = await create_room(alice, "secret", visibility="private")
    message = await send(alice, public["id"], "x")
    missing = private["id"] + 1000

    for room_id in (missing, private["id"], public["id"]):  # 404, 404, 403 without the bad body
        expect(await post_message(eve, room_id, ""), 422)
        expect(await post_message(eve, room_id, "a" * (MAX_TEXT_BYTES + 1)), 422)
        expect(await edit_message(eve, room_id, message["id"], "   "), 422)


async def test_check_order_room_checks_before_route_checks(make_client: ClientFactory) -> None:
    """Contract: room checks come before reply_not_found, message_not_found and not_author."""
    alice, eve = await people(make_client, "alice", "eve")
    public = await create_room(alice, "lobby")
    private = await create_room(alice, "secret", visibility="private")
    in_public = await send(alice, public["id"], "x")
    in_private = await send(alice, private["id"], "y")

    # not a member of a public room: 403 even with a bad reply id, unknown message, or someone else's message
    expect(
        await post_message(eve, public["id"], "x", reply_to_id=in_public["id"] + 1000), 403, "not_a_member"
    )
    expect(await edit_message(eve, public["id"], in_public["id"] + 1000, "x"), 403, "not_a_member")
    expect(await edit_message(eve, public["id"], in_public["id"], "x"), 403, "not_a_member")
    expect(await delete_message(eve, public["id"], in_public["id"] + 1000), 403, "not_a_member")
    expect(await delete_message(eve, public["id"], in_public["id"]), 403, "not_a_member")
    # private room: 404 room_not_found before anything else
    expect(
        await post_message(eve, private["id"], "x", reply_to_id=in_private["id"] + 1000),
        404,
        "room_not_found",
    )
    expect(await edit_message(eve, private["id"], in_private["id"] + 1000, "x"), 404, "room_not_found")
    expect(await delete_message(eve, private["id"], in_private["id"]), 404, "room_not_found")


# --- 2.4.6 room deletion -------------------------------------------------------------------------


async def test_2_4_6_room_deletion_deletes_its_messages(make_client: ClientFactory) -> None:
    """2.4.6: after the owner deletes a room its messages are gone: the old room id is 404 for history,
    send, edit and delete; a new room with the same name starts empty and cannot reference the old
    messages."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    first = await send(alice, room["id"], "old one")
    second = await send(bob, room["id"], "old two", reply_to_id=first["id"])
    other = await create_room(alice, "other")
    kept = await send(alice, other["id"], "unrelated room")

    expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 204)
    for who in (alice, bob):
        expect(await get_history(who, room["id"]), 404, "room_not_found")
        expect(await post_message(who, room["id"], "x"), 404, "room_not_found")
    expect(await edit_message(alice, room["id"], first["id"], "x"), 404, "room_not_found")
    expect(await delete_message(alice, room["id"], second["id"]), 404, "room_not_found")

    again = await create_room(alice, "lobby")
    assert again["id"] != room["id"]
    assert await history(alice, again["id"]) == {"items": [], "has_more": False}
    expect(await post_message(alice, again["id"], "x", reply_to_id=first["id"]), 404, "reply_not_found")
    expect(await edit_message(alice, again["id"], first["id"], "x"), 404, "message_not_found")
    expect(await delete_message(alice, again["id"], second["id"]), 404, "message_not_found")
    # deleting one room leaves the others alone
    assert await history_items(alice, other["id"]) == [kept]
