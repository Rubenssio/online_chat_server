"""M06 acceptance tests: WebSocket delivery of messages with attachments.

Requirements: 2.6.1 / 2.5.1 (a message with a file or image reaches every member of the room, or both
participants of the dialog, like any message), 3.2 (within 3 seconds), 2.6.4 / 2.4.8 (users who cannot
read the chat get no frame, so no attachment metadata leaks), 2.5.4 / 2.5.5 (edit keeps the attachment in
`message_updated`; delete sends `message_deleted`).
Contract: docs/api.md, "M06 Attachments" (frames from M04 and M05).
"""

from fastapi import FastAPI

from tests.helpers import open_ws
from tests.test_m03_realtime import ready_all
from tests.test_m03_rooms import ClientFactory, Json, ban, expect, people
from tests.test_m04_messages import delete_message, edit_message, room_with
from tests.test_m04_realtime import (
    assert_no_message_frames,
    expect_deleted_frame,
    expect_message_frame,
    now,
)
from tests.test_m05_contacts import befriend, befriended, user_ban
from tests.test_m05_realtime import expect_dm_frame
from tests.test_m06_attachments import (
    MAX_IMAGE_BYTES,
    dm_file,
    dm_upload_url,
    image,
    room_file,
    room_upload_url,
    upload,
)


async def test_2_6_1_and_3_2_room_upload_reaches_every_member_tab_with_attachment(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.6.1 / 3.2: an upload is pushed as `message_created` within 3 s to every open tab of every member
    (the uploader's own included); the frame's message equals the HTTP answer, attachment included. A
    non-member's socket gets nothing."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    (eve,) = await people(make_client, "eve")

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_tab1,
        open_ws(app, bob.http) as bob_tab2,
        open_ws(app, eve.http) as eve_ws,
    ):
        await ready_all(alice_ws, bob_tab1, bob_tab2, eve_ws)
        started = now()
        message = await room_file(bob, room["id"], filename="spec.pdf", text="here", comment="latest")
        assert message["attachment"]["filename"] == "spec.pdf"
        for ws in (alice_ws, bob_tab1, bob_tab2):
            frame = await expect_message_frame(ws, "message_created", message, started)
            assert frame["message"]["attachment"] == message["attachment"]
        await assert_no_message_frames(eve_ws)


async def test_2_6_1_image_upload_frame_marks_the_image(app: FastAPI, make_client: ClientFactory) -> None:
    """2.6.1: the frame for an image upload carries is_image true and the image content type."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    async with open_ws(app, alice.http) as alice_ws:
        await ready_all(alice_ws)
        started = now()
        message = await room_file(bob, room["id"], content=image("png"), filename="pic.png")
        frame = await expect_message_frame(alice_ws, "message_created", message, started)
        assert frame["message"]["attachment"]["is_image"] is True
        assert frame["message"]["attachment"]["content_type"] == "image/png"


async def test_2_5_1_and_3_2_dialog_upload_reaches_both_participants(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.1 / 3.2: a dialog upload reaches every tab of both participants within 3 s, with `peer_id` from
    each recipient's point of view; a third user (friend of both) gets nothing."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    await befriend(bob, carol)

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
    ):
        await ready_all(alice_ws, bob_ws, carol_ws)
        started = now()
        message = await dm_file(alice, bob, content=image("jpeg"), filename="selfie.jpg", comment="me")
        await expect_dm_frame(alice_ws, "message_created", message, bob.id, started)
        await expect_dm_frame(bob_ws, "message_created", message, alice.id, started)
        await assert_no_message_frames(carol_ws)


async def test_2_6_4_refused_uploads_send_no_frames(app: FastAPI, make_client: ClientFactory) -> None:
    """3.4 / 2.6.4 / 2.3.6: refused uploads (empty, too large, non-member, banned, not friends, blocked)
    send no frame to anyone."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    carol, dave = await people(make_client, "carol", "dave")
    await befriend(alice, dave)
    expect(await user_ban(dave, alice.id), 204)
    expect(await ban(alice, room["id"], bob.id), 204)

    async with (
        open_ws(app, alice.http) as alice_ws,
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, dave.http) as dave_ws,
    ):
        await ready_all(alice_ws, bob_ws, dave_ws)
        url = room_upload_url(room["id"])
        expect(await upload(alice, url, content=b""), 422, "empty_file")
        expect(await upload(alice, url, content=image("png", MAX_IMAGE_BYTES + 1)), 413, "image_too_large")
        expect(await upload(bob, url), 403, "not_a_member")
        expect(await upload(carol, url), 403, "not_a_member")
        expect(await upload(alice, dm_upload_url(carol.id)), 403, "not_friends")
        expect(await upload(alice, dm_upload_url(dave.id)), 403, "blocked")
        for ws in (alice_ws, bob_ws, dave_ws):
            await assert_no_message_frames(ws)


async def test_2_4_8_former_member_gets_no_attachment_frames(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.4.8 / 2.6.4: after a ban the former member's socket gets no frame for new uploads in that room."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    expect(await ban(alice, room["id"], bob.id), 204)
    async with open_ws(app, bob.http) as bob_ws:
        await ready_all(bob_ws)
        await room_file(alice, room["id"], filename="after-ban.txt")
        await assert_no_message_frames(bob_ws)


async def test_2_5_4_and_2_5_5_edit_and_delete_frames_for_attachment_message(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.5.4 / 2.5.5: editing a message with an attachment sends `message_updated` with the attachment
    unchanged; deleting it sends `message_deleted`."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await room_file(alice, room["id"], text="draft")

    async with open_ws(app, bob.http) as bob_ws:
        await ready_all(bob_ws)
        started = now()
        edited: Json = expect(await edit_message(alice, room["id"], message["id"], "final"), 200)
        frame = await expect_message_frame(bob_ws, "message_updated", edited, started)
        assert frame["message"]["attachment"] == message["attachment"]

        started = now()
        expect(await delete_message(alice, room["id"], message["id"]), 204)
        await expect_deleted_frame(bob_ws, room["id"], message["id"], started)
