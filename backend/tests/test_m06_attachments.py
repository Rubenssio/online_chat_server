"""M06 acceptance tests: attachments (files and images) in rooms and dialogs, over HTTP.

Requirements: 2.6.1 images and arbitrary files, 2.6.2 upload (server side: one multipart request; paste is
UI only), 2.6.3 original file name and optional comment, 2.6.4 download only by people who can read the
chat, 2.6.5 a file stays stored after its uploader loses access, 3.4 size limits (20 MiB file, 3 MiB
image), 2.4.6 room deletion deletes its files, 2.4.8 losing membership removes file access, 2.5.1 dialogs
have the same attachment features, 2.5.3 / 2.5.4 / 2.5.5 replies, edits and deletion of messages with an
attachment.
Contract: docs/api.md, "M06 Attachments" (Message from M04, rooms from M03, dialogs from M05).

The helpers at the top are shared with `test_m06_realtime.py` (import them from here).
Images are built in the test from their format signature (PNG, JPEG, GIF89a, RIFF....WEBP); big payloads
are built once per size and cached.
"""

import re
from functools import cache
from typing import Any
from urllib.parse import unquote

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
    invite,
    joined,
    leave,
    make_admin,
    people,
    remove_member,
    unban,
)
from tests.test_m04_messages import (
    MAX_TEXT_BYTES,
    assert_message_shape,
    delete_message,
    edit_message,
    history_items,
    room_with,
    send,
)
from tests.test_m05_contacts import (
    assert_dm_shape,
    befriend,
    befriended,
    delete_dm,
    dm,
    dm_items,
    edit_dm,
    unfriend,
    user_ban,
    user_unban,
)

ATTACHMENT_KEYS = {"id", "filename", "size", "content_type", "is_image", "comment"}
MAX_FILE_BYTES = 20 * 1024 * 1024  # 3.4: 20 MiB = 20971520
MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3.4: 3 MiB = 3145728
MAX_FILENAME_CHARS = 255
MAX_COMMENT_CHARS = 500
OCTET = "application/octet-stream"
CSP = "default-src 'none'; sandbox"
IMAGE_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
FILE_BYTES = b"Quarterly numbers, final.\nSecond line.\n"


# --- shared helpers: payloads --------------------------------------------------------------------


@cache
def image(kind: str, size: int = 64) -> bytes:
    """A payload of exactly `size` bytes whose content is recognised as `kind` by its signature."""
    if kind == "png":
        head = (
            b"\x89PNG\r\n\x1a\n"
            + b"\x00\x00\x00\x0dIHDR"
            + b"\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
        )
    elif kind == "jpeg":
        head = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    elif kind == "gif":
        head = b"GIF89a\x01\x00\x01\x00\x00\x00\x00"
    elif kind == "webp":
        head = b"RIFF" + (size - 8).to_bytes(4, "little") + b"WEBPVP8 "
    else:
        raise ValueError(kind)
    assert size >= len(head)
    return head + b"\x00" * (size - len(head))


@cache
def plain(size: int) -> bytes:
    """A non-image payload of exactly `size` bytes."""
    return b"x" * size


# --- shared helpers: URLs and requests -----------------------------------------------------------


def room_upload_url(room_id: Any) -> str:
    return f"/api/rooms/{room_id}/attachments"


def dm_upload_url(peer_id: Any) -> str:
    return f"/api/dialogs/{peer_id}/attachments"


def attachment_url(attachment_id: Any) -> str:
    return f"/api/attachments/{attachment_id}"


async def upload(
    who: Person,
    url: str,
    content: bytes = FILE_BYTES,
    filename: str = "notes.txt",
    content_type: str = "text/plain",
    text: str | None = None,
    comment: str | None = None,
    reply_to_id: Any = None,
) -> httpx.Response:
    """One multipart upload; form fields that are None are left out."""
    data: dict[str, str] = {}
    if text is not None:
        data["text"] = text
    if comment is not None:
        data["comment"] = comment
    if reply_to_id is not None:
        data["reply_to_id"] = str(reply_to_id)
    return await who.http.post(url, data=data, files={"file": (filename, content, content_type)})


async def raw_upload(
    who: Person,
    url: str,
    filename: str | None = "notes.txt",
    content: bytes = FILE_BYTES,
    fields: dict[str, str] | None = None,
) -> httpx.Response:
    """A hand-built multipart body, for file names httpx would escape (control characters).

    The file name goes into the part header as raw UTF-8, as browsers send it. `filename=None` sends no
    file part at all.
    """
    boundary = "m06-acceptance-boundary-7MA4YWxkTrZu0gW"
    body = bytearray()
    for name, value in (fields or {}).items():
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        body += value.encode() + b"\r\n"
    if filename is not None:
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="'.encode()
        body += filename.encode() + b'"\r\nContent-Type: application/octet-stream\r\n\r\n'
        body += content + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return await who.http.post(
        url, content=bytes(body), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )


def assert_attachment_shape(attachment: Json) -> None:
    assert set(attachment) == ATTACHMENT_KEYS, attachment
    assert isinstance(attachment["id"], int)
    assert isinstance(attachment["filename"], str)
    assert isinstance(attachment["size"], int)
    assert isinstance(attachment["is_image"], bool)
    assert isinstance(attachment["comment"], str)
    if attachment["is_image"]:
        assert attachment["content_type"] in IMAGE_TYPES.values(), attachment
    else:
        assert attachment["content_type"] == OCTET, attachment


async def room_file(who: Person, room_id: int, **kwargs: Any) -> Json:
    """Upload to a room and assert success; returns the Message (with its attachment)."""
    message: Json = expect(await upload(who, room_upload_url(room_id), **kwargs), 201)
    assert_message_shape(message)
    assert message["room_id"] == room_id
    assert message["author"] == who.ref
    assert message["attachment"] is not None, message
    assert_attachment_shape(message["attachment"])
    return message


async def dm_file(who: Person, peer: Person, **kwargs: Any) -> Json:
    """Upload to a dialog and assert success; returns the Message (with its attachment)."""
    message: Json = expect(await upload(who, dm_upload_url(peer.id), **kwargs), 201)
    assert_dm_shape(message)
    assert message["author"] == who.ref
    assert message["attachment"] is not None, message
    assert_attachment_shape(message["attachment"])
    return message


async def download(who: Person, attachment_id: Any) -> httpx.Response:
    return await who.http.get(attachment_url(attachment_id))


async def fetch(who: Person, message: Json) -> bytes:
    """Download the message's attachment and assert 200."""
    response = await download(who, message["attachment"]["id"])
    assert response.status_code == 200, f"download: {response.status_code} {response.text[:200]}"
    return response.content


async def assert_no_access(who: Person, message: Json) -> None:
    expect(await download(who, message["attachment"]["id"]), 404, "attachment_not_found")


def expect_invalid(response: httpx.Response) -> None:
    """FastAPI's standard request validation error: 422 with a list as `detail` (not a route error code)."""
    expect(response, 422)
    assert isinstance(response.json()["detail"], list), response.text


def media_type(response: httpx.Response) -> str:
    return response.headers["content-type"].split(";")[0].strip().lower()


def disposition(response: httpx.Response) -> tuple[str, str]:
    """(`inline` | `attachment`, file name) from Content-Disposition; `filename*` wins over `filename`."""
    header = response.headers["content-disposition"]
    kind = header.split(";", 1)[0].strip().lower()
    extended = re.search(r"filename\*\s*=\s*([^;]+)", header, re.IGNORECASE)
    if extended:
        charset, _, rest = extended.group(1).strip().partition("'")
        _language, _, encoded = rest.partition("'")
        assert charset.lower() == "utf-8", header
        return kind, unquote(encoded, encoding="utf-8", errors="strict")
    quoted = re.search(r'filename\s*=\s*"((?:[^"\\]|\\.)*)"', header, re.IGNORECASE)
    if quoted:
        return kind, re.sub(r"\\(.)", r"\1", quoted.group(1))
    token = re.search(r"filename\s*=\s*([^;\s]+)", header, re.IGNORECASE)
    assert token, f"no file name in Content-Disposition: {header}"
    return kind, token.group(1)


# --- 2.6.1 / 2.6.2 sending files and images ------------------------------------------------------


async def test_2_6_1_room_file_upload_returns_message_and_is_in_history(make_client: ClientFactory) -> None:
    """2.6.1 / 2.6.2: a member uploads a file with text and a comment in one multipart request: 201 with
    the Message and its Attachment; every member sees the same message in history and can download the
    exact bytes."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")

    message = await room_file(
        bob,
        room["id"],
        filename="spec-v3.pdf",
        content_type="application/pdf",
        text="Here's the file",
        comment="latest requirements",
    )
    assert message["text"] == "Here's the file"
    assert message["edited_at"] is None
    assert message["reply_to"] is None
    attachment = message["attachment"]
    assert attachment["filename"] == "spec-v3.pdf"
    assert attachment["size"] == len(FILE_BYTES)
    assert attachment["content_type"] == OCTET
    assert attachment["is_image"] is False
    assert attachment["comment"] == "latest requirements"

    for who in (alice, bob):
        assert await history_items(who, room["id"]) == [message]
        assert await fetch(who, message) == FILE_BYTES


async def test_2_6_1_text_messages_have_null_attachment(make_client: ClientFactory) -> None:
    """Contract: every Message carries `attachment`; it is null for a plain text message, and a quote of a
    message without attachment has `attachment_name` null."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    original = await send(alice, room["id"], "plain")
    reply = await send(bob, room["id"], "re", reply_to_id=original["id"])
    assert original["attachment"] is None
    assert reply["attachment"] is None
    assert reply["reply_to"] == {
        "id": original["id"],
        "author": alice.ref,
        "text": "plain",
        "attachment_name": None,
    }
    assert [m["attachment"] for m in await history_items(bob, room["id"])] == [None, None]


@pytest.mark.parametrize("kind", sorted(IMAGE_TYPES))
async def test_2_6_1_images_are_recognised_and_shown_inline(make_client: ClientFactory, kind: str) -> None:
    """2.6.1: PNG, JPEG, GIF and WebP content is an image: is_image true, its own content type, and the
    download is served inline with that type."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    content = image(kind)
    message = await room_file(
        alice, room["id"], content=content, filename=f"picture.{kind}", content_type=IMAGE_TYPES[kind]
    )
    attachment = message["attachment"]
    assert attachment["is_image"] is True
    assert attachment["content_type"] == IMAGE_TYPES[kind]
    assert attachment["size"] == len(content)

    response = await download(bob, attachment["id"])
    assert response.status_code == 200
    assert response.content == content
    assert media_type(response) == IMAGE_TYPES[kind]
    assert disposition(response) == ("inline", f"picture.{kind}")


async def test_2_6_1_image_is_detected_by_content_not_by_name_or_declared_type(
    make_client: ClientFactory,
) -> None:
    """Contract: a PNG named `notes.txt` and declared text/plain is an image; text named `photo.png` and
    declared image/png is a file (octet-stream, offered as a download). The name is kept either way."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")

    disguised = await room_file(
        alice, room["id"], content=image("png"), filename="notes.txt", content_type="text/plain"
    )
    assert disguised["attachment"]["is_image"] is True
    assert disguised["attachment"]["content_type"] == "image/png"
    assert disguised["attachment"]["filename"] == "notes.txt"
    response = await download(bob, disguised["attachment"]["id"])
    assert media_type(response) == "image/png"
    assert disposition(response) == ("inline", "notes.txt")

    fake = await room_file(
        alice, room["id"], content=b"not really a picture", filename="photo.png", content_type="image/png"
    )
    assert fake["attachment"]["is_image"] is False
    assert fake["attachment"]["content_type"] == OCTET
    assert fake["attachment"]["filename"] == "photo.png"
    response = await download(bob, fake["attachment"]["id"])
    assert response.content == b"not really a picture"
    assert media_type(response) == OCTET
    assert disposition(response) == ("attachment", "photo.png")


@pytest.mark.parametrize(
    ("filename", "content_type", "content"),
    [
        (
            "drawing.svg",
            "image/svg+xml",
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        ),
        ("page.html", "text/html", b"<!doctype html><html><script>alert(1)</script></html>"),
        ("bitmap.bmp", "image/bmp", b"BM" + b"\x00" * 62),
        ("doc.pdf", "application/pdf", b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"),
        ("archive.zip", "application/zip", b"PK\x03\x04" + b"\x00" * 26),
        ("binary.bin", "application/octet-stream", bytes(range(256))),
    ],
    ids=["svg", "html", "bmp", "pdf", "zip", "binary"],
)
async def test_2_6_1_arbitrary_file_types_are_files_offered_as_download(
    make_client: ClientFactory, filename: str, content_type: str, content: bytes
) -> None:
    """2.6.1: any other content (SVG, HTML, BMP, PDF, ZIP, raw bytes) is accepted as a file: is_image
    false, application/octet-stream, served as `attachment` with the exact bytes."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await room_file(
        alice, room["id"], content=content, filename=filename, content_type=content_type
    )
    assert message["attachment"]["is_image"] is False
    assert message["attachment"]["content_type"] == OCTET
    response = await download(bob, message["attachment"]["id"])
    assert response.status_code == 200
    assert response.content == content
    assert media_type(response) == OCTET
    assert disposition(response) == ("attachment", filename)


@pytest.mark.parametrize("text", [None, "", "   ", " \n\t \n"])
async def test_2_6_1_message_with_attachment_may_have_empty_text(
    make_client: ClientFactory, text: str | None
) -> None:
    """Contract: with an attachment the text may be left out, empty or only whitespace; it is stored as
    ""."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(alice, room["id"], text=text)
    assert message["text"] == ""
    assert (await history_items(alice, room["id"]))[0]["text"] == ""


@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        ("line one\nline two", "line one\nline two"),
        ("windows\r\nline", "windows\nline"),
        ("old mac\rline", "old mac\nline"),
        ("emoji 😀👍🏽 and family 👨‍👩‍👧", "emoji 😀👍🏽 and family 👨‍👩‍👧"),
        ("  padded\ttext  ", "  padded\ttext  "),
        ("é" * (MAX_TEXT_BYTES // 2), "é" * (MAX_TEXT_BYTES // 2)),
    ],
)
async def test_2_5_2_attachment_text_follows_message_text_rules(
    make_client: ClientFactory, raw: str, stored: str
) -> None:
    """2.5.2: the text next to an attachment is multiline, UTF-8 (emoji), line endings become \\n, not
    trimmed, up to exactly 3072 UTF-8 bytes."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(alice, room["id"], text=raw)
    assert message["text"] == stored


@pytest.mark.parametrize(
    "text",
    ["a" * (MAX_TEXT_BYTES + 1), "é" * (MAX_TEXT_BYTES // 2) + "a", "bell\x07", "nul\x00", "esc\x1b[0m"],
)
async def test_2_5_2_attachment_text_over_3_kb_or_with_control_chars_is_422(
    make_client: ClientFactory, text: str
) -> None:
    """2.5.2: text over 3072 UTF-8 bytes or with control characters other than \\n and \\t: 422, nothing
    stored."""
    room, (alice,) = await room_with(make_client, "alice")
    expect_invalid(await upload(alice, room_upload_url(room["id"]), text=text))
    assert await history_items(alice, room["id"]) == []


async def test_2_6_2_upload_needs_a_file_part(make_client: ClientFactory) -> None:
    """2.6.2: an upload is one multipart request with a `file` part. Without it (multipart with only text,
    a url-encoded form, a JSON body, no body): 422, and no message is created."""
    room, (alice,) = await room_with(make_client, "alice")
    url = room_upload_url(room["id"])
    expect_invalid(await raw_upload(alice, url, filename=None, fields={"text": "where is the file?"}))
    expect_invalid(await alice.http.post(url, data={"text": "where is the file?"}))
    expect_invalid(await alice.http.post(url, json={"text": "where is the file?"}))
    expect_invalid(await alice.http.post(url))
    assert await history_items(alice, room["id"]) == []


async def test_2_6_1_each_upload_is_its_own_attachment(make_client: ClientFactory) -> None:
    """Contract: one attachment per message; two uploads of the same bytes are two attachments with their
    own ids; deleting one message leaves the other file downloadable."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    first = await room_file(alice, room["id"])
    second = await room_file(bob, room["id"])
    assert first["attachment"]["id"] != second["attachment"]["id"]
    assert first["id"] != second["id"]

    expect(await delete_message(alice, room["id"], first["id"]), 204)
    await assert_no_access(bob, first)
    assert await fetch(alice, second) == FILE_BYTES


# --- 2.6.3 file name and comment -----------------------------------------------------------------


@pytest.mark.parametrize(
    "filename",
    [
        "Quarterly report (final) v2.pdf",
        "отчёт за май.docx",
        "数据.csv",
        "party 🎉.txt",
        "no_extension",
        ".hidden",
        "semi;colon,comma & 'quote' 100%.txt",
        "a" * MAX_FILENAME_CHARS,
    ],
)
async def test_2_6_3_original_file_name_is_preserved(make_client: ClientFactory, filename: str) -> None:
    """2.6.3: the original file name (any Unicode, up to 255 characters) is kept exactly, in the Message,
    in history and in the download's Content-Disposition."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await room_file(alice, room["id"], filename=filename)
    assert message["attachment"]["filename"] == filename
    assert (await history_items(bob, room["id"]))[0]["attachment"]["filename"] == filename
    response = await download(bob, message["attachment"]["id"])
    assert disposition(response) == ("attachment", filename)


@pytest.mark.parametrize("filename", ["отчёт.pdf", "数据.csv", "party 🎉.txt", "café.txt"])
async def test_2_6_3_non_ascii_name_is_sent_as_utf8_filename_star(
    make_client: ClientFactory, filename: str
) -> None:
    """Contract: a name that is not plain ASCII is sent as `filename*=UTF-8''...` in Content-Disposition."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(alice, room["id"], filename=filename)
    response = await download(alice, message["attachment"]["id"])
    assert re.search(r"filename\*\s*=\s*utf-8''", response.headers["content-disposition"], re.IGNORECASE), (
        response.headers["content-disposition"]
    )
    assert disposition(response)[1] == filename


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("C:\\Users\\me\\Documents\\report.txt", "report.txt"),
        ("/home/me/report.txt", "report.txt"),
        ("dir/sub/report.txt", "report.txt"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\boot.ini", "boot.ini"),
        ("mixed\\path/to\\report.txt", "report.txt"),
        ("  spaced name.txt  ", "spaced name.txt"),
    ],
)
async def test_2_6_3_path_part_is_dropped_and_name_trimmed(
    make_client: ClientFactory, sent: str, kept: str
) -> None:
    """Contract: anything up to the last `/` or `\\` is dropped (browsers may send a path); surrounding
    whitespace is trimmed."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(alice, room["id"], filename=sent)
    assert message["attachment"]["filename"] == kept


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("re\x01port.txt", "report.txt"),
        ("\x1freport\x7f.txt", "report.txt"),
        ("tab\there.txt", "tabhere.txt"),
        ("\x02 spaced.txt \x03", "spaced.txt"),
    ],
)
async def test_2_6_3_control_characters_are_removed_from_name(
    make_client: ClientFactory, sent: str, kept: str
) -> None:
    """Contract: control characters are removed from the file name (then it is trimmed)."""
    room, (alice,) = await room_with(make_client, "alice")
    message: Json = expect(await raw_upload(alice, room_upload_url(room["id"]), filename=sent), 201)
    assert message["attachment"]["filename"] == kept


@pytest.mark.parametrize("sent", ["   ", "dir/", "C:\\folder\\", "a/b/  ", "\x01\x02"])
async def test_2_6_3_name_with_nothing_left_becomes_file(make_client: ClientFactory, sent: str) -> None:
    """Contract: if nothing is left of the name, it becomes `file`."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    url = room_upload_url(room["id"])
    # httpx percent-escapes control characters, so only such names go through the hand-built body.
    if sent.isprintable():
        response = await upload(alice, url, filename=sent)
    else:
        response = await raw_upload(alice, url, filename=sent)
    message: Json = expect(response, 201)
    assert message["attachment"]["filename"] == "file"
    assert disposition(await download(bob, message["attachment"]["id"])) == ("attachment", "file")


@pytest.mark.parametrize("unit", ["a", "é", "数", "🎉"])
async def test_2_6_3_long_name_is_cut_to_255_characters(make_client: ClientFactory, unit: str) -> None:
    """Contract: a longer name is cut to 255 characters (characters, not bytes)."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(alice, room["id"], filename=unit * 300)
    assert message["attachment"]["filename"] == unit * MAX_FILENAME_CHARS


async def test_2_6_3_comment_is_optional_and_trimmed(make_client: ClientFactory) -> None:
    """2.6.3: the comment is optional ("" by default), trimmed, may be multiline and is kept in history."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    without = await room_file(alice, room["id"])
    assert without["attachment"]["comment"] == ""
    blank = await room_file(alice, room["id"], comment="   ")
    assert blank["attachment"]["comment"] == ""
    trimmed = await room_file(alice, room["id"], comment="  line one\nline two 🎉  ")
    assert trimmed["attachment"]["comment"] == "line one\nline two 🎉"
    assert [m["attachment"]["comment"] for m in await history_items(bob, room["id"])] == [
        "",
        "",
        "line one\nline two 🎉",
    ]


@pytest.mark.parametrize(
    "comment", ["c" * MAX_COMMENT_CHARS, "é" * MAX_COMMENT_CHARS, "  " + "c" * 500 + "  "]
)
async def test_2_6_3_comment_up_to_500_characters_is_accepted(
    make_client: ClientFactory, comment: str
) -> None:
    """Contract: a comment of at most 500 characters (counted after trimming, characters not bytes) is
    accepted."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(alice, room["id"], comment=comment)
    assert message["attachment"]["comment"] == comment.strip()


@pytest.mark.parametrize("comment", ["c" * (MAX_COMMENT_CHARS + 1), "tab\there", "bell\x07", "nul\x00"])
async def test_2_6_3_bad_comment_is_422(make_client: ClientFactory, comment: str) -> None:
    """Contract: a comment over 500 characters or with control characters other than \\n: 422, nothing
    stored."""
    room, (alice,) = await room_with(make_client, "alice")
    expect_invalid(await upload(alice, room_upload_url(room["id"]), comment=comment))
    assert await history_items(alice, room["id"]) == []


# --- download headers ----------------------------------------------------------------------------


async def test_2_6_4_file_download_headers(make_client: ClientFactory) -> None:
    """Contract: a file download has Content-Type octet-stream, Content-Disposition attachment with the
    name, a sandboxing CSP, nosniff and Cache-Control `private, no-cache`."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(
        alice, room["id"], content=b"<html>hi</html>", filename="page.html", content_type="text/html"
    )
    response = await download(alice, message["attachment"]["id"])
    assert response.status_code == 200
    assert response.content == b"<html>hi</html>"
    assert media_type(response) == OCTET
    assert disposition(response) == ("attachment", "page.html")
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-cache"


async def test_2_6_4_image_download_headers(make_client: ClientFactory) -> None:
    """Contract: an image download is inline with its image type, and has the same CSP, nosniff and
    Cache-Control headers."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(
        alice, room["id"], content=image("jpeg"), filename="cat.jpg", content_type="image/jpeg"
    )
    response = await download(alice, message["attachment"]["id"])
    assert media_type(response) == "image/jpeg"
    assert disposition(response) == ("inline", "cat.jpg")
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-cache"


# --- 3.4 size limits -----------------------------------------------------------------------------


async def test_3_4_file_of_exactly_20_mib_is_accepted(make_client: ClientFactory) -> None:
    """3.4: a file of exactly 20971520 bytes is accepted and downloads intact."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    content = plain(MAX_FILE_BYTES)
    message = await room_file(alice, room["id"], content=content, filename="big.bin")
    assert message["attachment"]["size"] == MAX_FILE_BYTES
    assert message["attachment"]["is_image"] is False
    assert await fetch(bob, message) == content


async def test_3_4_file_over_20_mib_is_413(make_client: ClientFactory) -> None:
    """3.4: one byte over 20 MiB: 413 file_too_large, nothing stored."""
    room, (alice,) = await room_with(make_client, "alice")
    response = await upload(
        alice, room_upload_url(room["id"]), content=plain(MAX_FILE_BYTES + 1), filename="big.bin"
    )
    expect(response, 413, "file_too_large")
    assert await history_items(alice, room["id"]) == []


@pytest.mark.parametrize("kind", sorted(IMAGE_TYPES))
async def test_3_4_image_of_exactly_3_mib_is_accepted(make_client: ClientFactory, kind: str) -> None:
    """3.4: an image of exactly 3145728 bytes is accepted as an image."""
    room, (alice,) = await room_with(make_client, "alice")
    content = image(kind, MAX_IMAGE_BYTES)
    message = await room_file(alice, room["id"], content=content, filename=f"photo.{kind}")
    assert message["attachment"]["is_image"] is True
    assert message["attachment"]["size"] == MAX_IMAGE_BYTES
    assert await fetch(alice, message) == content


@pytest.mark.parametrize("kind", sorted(IMAGE_TYPES))
async def test_3_4_image_over_3_mib_is_413_not_stored_as_file(make_client: ClientFactory, kind: str) -> None:
    """3.4: an image one byte over 3 MiB is refused with 413 image_too_large; it is not stored as a file
    instead."""
    room, (alice,) = await room_with(make_client, "alice")
    response = await upload(
        alice, room_upload_url(room["id"]), content=image(kind, MAX_IMAGE_BYTES + 1), filename=f"photo.{kind}"
    )
    expect(response, 413, "image_too_large")
    assert await history_items(alice, room["id"]) == []


async def test_3_4_image_too_large_even_when_named_as_a_file(make_client: ClientFactory) -> None:
    """3.4 / contract: the image limit follows the content: a 4 MB PNG named `data.bin` is still
    image_too_large."""
    room, (alice,) = await room_with(make_client, "alice")
    response = await upload(
        alice,
        room_upload_url(room["id"]),
        content=image("png", 4_000_000),
        filename="data.bin",
        content_type="application/octet-stream",
    )
    expect(response, 413, "image_too_large")


async def test_3_4_non_image_over_3_mib_is_a_file(make_client: ClientFactory) -> None:
    """3.4: the 3 MiB limit applies to images only; a file of 3 MiB + 1 byte named `.png` is accepted as a
    file."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(
        alice, room["id"], content=plain(MAX_IMAGE_BYTES + 1), filename="looks.png", content_type="image/png"
    )
    assert message["attachment"]["is_image"] is False
    assert message["attachment"]["size"] == MAX_IMAGE_BYTES + 1


async def test_3_4_empty_upload_is_422_empty_file(make_client: ClientFactory) -> None:
    """Contract: a 0-byte upload is refused with 422 empty_file, nothing stored."""
    room, (alice,) = await room_with(make_client, "alice")
    expect(
        await upload(alice, room_upload_url(room["id"]), content=b"", text="see attached"), 422, "empty_file"
    )
    assert await history_items(alice, room["id"]) == []


async def test_3_4_and_2_5_1_dialog_limits(make_client: ClientFactory) -> None:
    """3.4 / 2.5.1: the same limits apply in dialogs: empty_file, file_too_large, image_too_large; an
    image of exactly 3 MiB is accepted."""
    alice, bob = await befriended(make_client, "alice", "bob")
    url = dm_upload_url(bob.id)
    expect(await upload(alice, url, content=b""), 422, "empty_file")
    expect(await upload(alice, url, content=plain(MAX_FILE_BYTES + 1)), 413, "file_too_large")
    expect(await upload(alice, url, content=image("gif", MAX_IMAGE_BYTES + 1)), 413, "image_too_large")
    assert await dm_items(alice, bob.id) == []
    message = await dm_file(alice, bob, content=image("gif", MAX_IMAGE_BYTES), filename="anim.gif")
    assert message["attachment"]["is_image"] is True


# --- 2.5.3 replies -------------------------------------------------------------------------------


async def test_2_5_3_quote_of_attachment_message_names_the_file(make_client: ClientFactory) -> None:
    """2.5.3 / contract: a reply to a message with an attachment (and no text) quotes it with
    `attachment_name`, both for a text reply and for an upload that replies."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    original = await room_file(alice, room["id"], filename="spec-v3.pdf")
    quote = {"id": original["id"], "author": alice.ref, "text": "", "attachment_name": "spec-v3.pdf"}

    text_reply = await send(bob, room["id"], "thanks", reply_to_id=original["id"])
    assert text_reply["reply_to"] == quote
    file_reply = await room_file(bob, room["id"], filename="review.txt", reply_to_id=original["id"])
    assert file_reply["reply_to"] == quote

    items = await history_items(alice, room["id"])
    assert [m["reply_to"] for m in items] == [None, quote, quote]


async def test_2_5_3_upload_replying_to_a_text_message(make_client: ClientFactory) -> None:
    """2.5.3: an upload may reply to a plain text message; the quote has `attachment_name` null."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    question = await send(alice, room["id"], "send me the spec?")
    answer = await room_file(bob, room["id"], text="here", reply_to_id=question["id"])
    assert answer["reply_to"] == {
        "id": question["id"],
        "author": alice.ref,
        "text": "send me the spec?",
        "attachment_name": None,
    }


async def test_2_5_3_upload_reply_to_unknown_or_foreign_message_is_404(make_client: ClientFactory) -> None:
    """Contract: reply_to_id must be a message of this chat, else 404 reply_not_found and nothing stored
    (unknown id, a message of another room, a dialog message)."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    other = await create_room(alice, "elsewhere")
    foreign = await send(alice, other["id"], "other room")
    await befriend(alice, bob)
    private = await dm(alice, bob, "dm")
    url = room_upload_url(room["id"])
    for target in (foreign["id"] + 1000, foreign["id"], private["id"]):
        expect(await upload(alice, url, reply_to_id=target), 404, "reply_not_found")
    assert await history_items(alice, room["id"]) == []


@pytest.mark.parametrize("bad", ["0", "-3", "abc", "1.5"])
async def test_2_5_3_bad_reply_to_id_is_422(make_client: ClientFactory, bad: str) -> None:
    """Contract: reply_to_id is an integer >= 1, else 422."""
    room, (alice,) = await room_with(make_client, "alice")
    expect_invalid(await upload(alice, room_upload_url(room["id"]), reply_to_id=bad))


# --- 2.5.4 / 2.5.5 editing and deleting ----------------------------------------------------------


async def test_2_5_4_edit_changes_text_and_keeps_attachment(make_client: ClientFactory) -> None:
    """2.5.4 / contract: editing a message with an attachment changes only its text; the attachment stays
    the same and downloadable. It cannot be edited to empty text (422)."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await room_file(alice, room["id"], text="draft", comment="v1")

    edited: Json = expect(await edit_message(alice, room["id"], message["id"], "final"), 200)
    assert edited["text"] == "final"
    assert edited["edited_at"] is not None
    assert edited["attachment"] == message["attachment"]
    assert await fetch(bob, edited) == FILE_BYTES

    expect_invalid(await edit_message(alice, room["id"], message["id"], ""))
    expect_invalid(await edit_message(alice, room["id"], message["id"], "   "))
    assert await history_items(bob, room["id"]) == [edited]


async def test_2_5_5_author_deleting_message_deletes_attachment(make_client: ClientFactory) -> None:
    """2.5.5 / contract: deleting a message also deletes its attachment: no one can download it any more."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    message = await room_file(bob, room["id"])
    expect(await delete_message(bob, room["id"], message["id"]), 204)
    for who in (alice, bob):
        await assert_no_access(who, message)
    assert await history_items(alice, room["id"]) == []


async def test_2_5_5_admin_deleting_message_deletes_attachment(make_client: ClientFactory) -> None:
    """2.5.5 / 2.4.7: a room admin deletes another member's message with an attachment; the file is gone
    for everyone, the uploader included."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    expect(await make_admin(alice, room["id"], bob.id), 204)
    message = await room_file(carol, room["id"], content=image("webp"), filename="meme.webp")
    expect(await delete_message(bob, room["id"], message["id"]), 204)
    for who in (alice, bob, carol):
        await assert_no_access(who, message)


async def test_2_5_5_plain_member_cannot_delete_others_attachment(make_client: ClientFactory) -> None:
    """2.5.5: a plain member cannot delete another member's message with an attachment (403 not_author);
    the file stays."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    message = await room_file(bob, room["id"])
    expect(await delete_message(carol, room["id"], message["id"]), 403, "not_author")
    assert await fetch(alice, message) == FILE_BYTES


# --- 2.6.4 / 2.4.8 / 2.6.5 access in rooms -------------------------------------------------------


async def test_2_6_4_only_current_members_download_room_files(make_client: ClientFactory) -> None:
    """2.6.4: a public room's file is downloadable by its members only; a signed-in non-member gets 404
    attachment_not_found, the same answer as for an id that does not exist."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    (eve,) = await people(make_client, "eve")
    message = await room_file(alice, room["id"])

    for who in (alice, bob):
        assert await fetch(who, message) == FILE_BYTES
    outsider = await download(eve, message["attachment"]["id"])
    missing = await download(eve, message["attachment"]["id"] + 1000)
    expect(outsider, 404, "attachment_not_found")
    expect(missing, 404, "attachment_not_found")
    assert outsider.content == missing.content


async def test_2_6_4_private_room_files_are_hidden_from_outsiders(make_client: ClientFactory) -> None:
    """2.6.4: a private room's file is downloadable by its members only; an outsider and a user with a
    pending invitation get 404 attachment_not_found until they join."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob", visibility="private")
    eve, ivan = await people(make_client, "eve", "ivan")
    message = await room_file(bob, room["id"], content=image("png"), filename="secret.png")

    expect(await invite(alice, room["id"], "ivan"), 204)
    for who in (eve, ivan):
        await assert_no_access(who, message)
    await joined(ivan, room["id"])
    assert await fetch(ivan, message) == image("png")


async def test_2_6_4_non_member_cannot_upload(make_client: ClientFactory) -> None:
    """2.6.4 / contract: uploading needs membership: a non-member of a public room gets 403 not_a_member, of
    a private room 404 room_not_found; an unknown room is 404 room_not_found."""
    public, (alice,) = await room_with(make_client, "alice")
    private = await create_room(alice, "hidden", visibility="private")
    (eve,) = await people(make_client, "eve")
    expect(await upload(eve, room_upload_url(public["id"])), 403, "not_a_member")
    expect(await upload(eve, room_upload_url(private["id"])), 404, "room_not_found")
    expect(await upload(eve, room_upload_url(private["id"] + 1000)), 404, "room_not_found")
    assert await history_items(alice, public["id"]) == []
    assert await history_items(alice, private["id"]) == []


async def test_2_4_8_leaving_removes_file_access_even_for_uploader(make_client: ClientFactory) -> None:
    """2.4.8 / 2.6.5: a member who leaves loses access to the room's files at once, their own upload
    included; the file stays stored (other members still get it, and the leaver gets it again after
    rejoining)."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    own = await room_file(bob, room["id"], filename="mine.txt")
    other = await room_file(alice, room["id"], content=image("png"), filename="alice.png")

    expect(await leave(bob, room["id"]), 204)
    for message in (own, other):
        await assert_no_access(bob, message)
    assert await fetch(alice, own) == FILE_BYTES

    await joined(bob, room["id"])
    assert await fetch(bob, own) == FILE_BYTES
    assert await fetch(bob, other) == image("png")


@pytest.mark.parametrize("how", ["remove", "ban"])
async def test_2_4_8_removed_or_banned_member_loses_file_access(make_client: ClientFactory, how: str) -> None:
    """2.4.8 / 2.6.4 / 2.6.5: a member removed or banned by an admin cannot download the room's files (own
    uploads included) nor upload, while the file stays stored for the members; after an unban and rejoin
    the same bytes are downloadable again."""
    room, (alice, bob, carol) = await room_with(make_client, "alice", "bob", "carol")
    own = await room_file(bob, room["id"], content=image("gif"), filename="bob.gif")

    action = remove_member if how == "remove" else ban
    expect(await action(alice, room["id"], bob.id), 204)
    await assert_no_access(bob, own)
    expect(await upload(bob, room_upload_url(room["id"])), 403, "not_a_member")
    assert await fetch(carol, own) == image("gif")

    expect(await unban(alice, room["id"], bob.id), 204)
    await joined(bob, room["id"])
    assert await fetch(bob, own) == image("gif")


async def test_2_6_5_uploader_without_access_cannot_see_or_manage_the_file(
    make_client: ClientFactory,
) -> None:
    """2.6.5: after losing access the uploader can no longer see (history, download) or manage (edit,
    delete) the message with their file; it stays stored and visible to the members."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    own = await room_file(bob, room["id"], text="my upload")
    expect(await ban(alice, room["id"], bob.id), 204)

    expect(await bob.http.get(f"/api/rooms/{room['id']}/messages"), 403, "not_a_member")
    await assert_no_access(bob, own)
    expect(await edit_message(bob, room["id"], own["id"], "changed"), 403, "not_a_member")
    expect(await delete_message(bob, room["id"], own["id"]), 403, "not_a_member")

    assert await history_items(alice, room["id"]) == [own]
    assert await fetch(alice, own) == FILE_BYTES


async def test_2_4_8_removed_member_of_private_room_loses_file_access(make_client: ClientFactory) -> None:
    """2.4.8: removal from a private room removes access to its files."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob", visibility="private")
    message = await room_file(alice, room["id"])
    expect(await remove_member(alice, room["id"], bob.id), 204)
    await assert_no_access(bob, message)
    expect(await upload(bob, room_upload_url(room["id"])), 404, "room_not_found")


async def test_2_4_6_room_deletion_deletes_its_files(make_client: ClientFactory) -> None:
    """2.4.6: deleting a room deletes all its files and images permanently: nobody, the owner included,
    can download them; files of other rooms are not affected."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    other = await create_room(bob, "survivor")
    doomed = [
        await room_file(alice, room["id"]),
        await room_file(bob, room["id"], content=image("png"), filename="pic.png"),
    ]
    kept = await room_file(bob, other["id"], filename="kept.txt")

    expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 204)
    for message in doomed:
        for who in (alice, bob):
            await assert_no_access(who, message)
    assert await fetch(bob, kept) == FILE_BYTES

    # A new room with the same name starts empty; the old files do not come back.
    again = await create_room(alice, room["name"])
    assert await history_items(alice, again["id"]) == []
    for message in doomed:
        await assert_no_access(alice, message)


# --- 2.5.1 / 2.6.4 dialogs -----------------------------------------------------------------------


async def test_2_5_1_dialog_upload_works_like_room_upload(make_client: ClientFactory) -> None:
    """2.5.1 / 2.6.1 / 2.6.3: a friend uploads a file and an image into the dialog with text and comment;
    both participants see them in history and can download them."""
    alice, bob = await befriended(make_client, "alice", "bob")
    doc = await dm_file(alice, bob, filename="notes.txt", text="for you", comment="read later")
    pic = await dm_file(bob, alice, content=image("jpeg"), filename="selfie.jpg", content_type="image/jpeg")

    assert doc["attachment"]["filename"] == "notes.txt"
    assert doc["attachment"]["comment"] == "read later"
    assert doc["attachment"]["is_image"] is False
    assert doc["text"] == "for you"
    assert pic["attachment"]["is_image"] is True
    assert pic["attachment"]["content_type"] == "image/jpeg"
    assert pic["text"] == ""

    for who, peer in ((alice, bob), (bob, alice)):
        assert await dm_items(who, peer.id) == [doc, pic]
        assert await fetch(who, doc) == FILE_BYTES
        assert await fetch(who, pic) == image("jpeg")


async def test_2_6_4_third_user_cannot_download_dialog_files(make_client: ClientFactory) -> None:
    """2.6.4: only the two participants may download a dialog's files; a third user (even a friend of
    both) gets 404 attachment_not_found."""
    alice, bob, carol = await befriended(make_client, "alice", "bob", "carol")
    await befriend(bob, carol)
    message = await dm_file(alice, bob)
    await assert_no_access(carol, message)


@pytest.mark.parametrize("how", ["unfriend", "ban_by_sender", "ban_by_recipient"])
async def test_2_6_4_frozen_dialog_files_stay_downloadable(make_client: ClientFactory, how: str) -> None:
    """2.3.5 / 2.6.4: after unfriending or a ban either way, both participants still read the dialog and
    download its files (frozen history stays visible), but new uploads are refused."""
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm_file(alice, bob, content=image("png"), filename="pic.png")

    if how == "unfriend":
        expect(await unfriend(bob, alice.id), 204)
        refusal = "not_friends"
    else:
        banner, banned = (alice, bob) if how == "ban_by_sender" else (bob, alice)
        expect(await user_ban(banner, banned.id), 204)
        refusal = "blocked"

    for who, peer in ((alice, bob), (bob, alice)):
        assert await dm_items(who, peer.id) == [message]
        assert await fetch(who, message) == image("png")
        expect(await upload(who, dm_upload_url(peer.id)), 403, refusal)


async def test_2_3_6_dialog_upload_needs_friendship(make_client: ClientFactory) -> None:
    """2.3.6: strangers cannot upload into a dialog (403 not_friends); nothing is stored."""
    alice, bob = await people(make_client, "alice", "bob")
    expect(await upload(alice, dm_upload_url(bob.id)), 403, "not_friends")
    assert await dm_items(alice, bob.id) == []


async def test_2_3_5_dialog_upload_after_unban_still_needs_friendship(make_client: ClientFactory) -> None:
    """2.3.5: unbanning does not restore the friendship: upload is still 403 not_friends until they are
    friends again."""
    alice, bob = await befriended(make_client, "alice", "bob")
    expect(await user_ban(alice, bob.id), 204)
    expect(await user_unban(alice, bob.id), 204)
    expect(await upload(bob, dm_upload_url(alice.id)), 403, "not_friends")
    await befriend(alice, bob)
    await dm_file(bob, alice)


async def test_2_5_1_dialog_edit_and_delete_of_attachment_message(make_client: ClientFactory) -> None:
    """2.5.1 / 2.5.4 / 2.5.5: in a dialog the author edits the text (attachment kept) and deletes the
    message (file gone for both); the other participant cannot delete it (no admins in dialogs)."""
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm_file(alice, bob, text="v1")

    edited: Json = expect(await edit_dm(alice, bob.id, message["id"], "v2"), 200)
    assert edited["attachment"] == message["attachment"]
    assert edited["text"] == "v2"
    expect(await delete_dm(bob, alice.id, message["id"]), 403, "not_author")
    assert await fetch(bob, message) == FILE_BYTES

    expect(await delete_dm(alice, bob.id, message["id"]), 204)
    for who in (alice, bob):
        await assert_no_access(who, message)


async def test_2_5_3_dialog_upload_replies(make_client: ClientFactory) -> None:
    """2.5.3 / 2.5.1: a dialog upload may reply to a message of the same dialog; a room message id is
    404 reply_not_found."""
    alice, bob = await befriended(make_client, "alice", "bob")
    first = await dm_file(alice, bob, filename="a.txt")
    reply = await dm_file(bob, alice, filename="b.txt", reply_to_id=first["id"])
    assert reply["reply_to"] == {
        "id": first["id"],
        "author": alice.ref,
        "text": "",
        "attachment_name": "a.txt",
    }

    room = await create_room(alice, "lobby")
    room_message = await send(alice, room["id"], "room")
    expect(await upload(alice, dm_upload_url(bob.id), reply_to_id=room_message["id"]), 404, "reply_not_found")


async def test_2_5_1_room_and_dialog_attachments_are_separate(make_client: ClientFactory) -> None:
    """2.6.4: membership of a room does not grant access to dialog files and vice versa: a room member who
    is not a dialog participant cannot download, and a dialog participant who is not a room member
    cannot."""
    room, (alice, carol) = await room_with(make_client, "alice", "carol")
    (bob,) = await people(make_client, "bob")
    await befriend(alice, bob)
    room_message = await room_file(alice, room["id"], filename="room.txt")
    dm_message = await dm_file(alice, bob, filename="dm.txt")
    await assert_no_access(bob, room_message)
    await assert_no_access(carol, dm_message)


# --- auth, CSRF, path validation -----------------------------------------------------------------


async def test_2_6_4_routes_need_authentication(make_client: ClientFactory) -> None:
    """Contract: all attachment routes are auth: 401 not_authenticated without a session (downloads
    included)."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    message = await room_file(alice, room["id"])
    anonymous = make_client()
    files = {"file": ("x.txt", b"x", "text/plain")}
    expect(await anonymous.post(room_upload_url(room["id"]), files=files), 401, "not_authenticated")
    expect(await anonymous.post(dm_upload_url(bob.id), files=files), 401, "not_authenticated")
    expect(await anonymous.get(attachment_url(message["attachment"]["id"])), 401, "not_authenticated")
    expect(await anonymous.get(attachment_url(1)), 401, "not_authenticated")


async def test_2_6_4_downloads_end_with_sign_out(make_client: ClientFactory) -> None:
    """Contract: a signed-out browser cannot download (401), even with a known id."""
    room, (alice,) = await room_with(make_client, "alice")
    message = await room_file(alice, room["id"])
    expect(await alice.http.post("/api/auth/logout"), 204)
    expect(await download(alice, message["attachment"]["id"]), 401, "not_authenticated")


async def test_2_6_2_uploads_need_csrf_header(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: an upload without the CSRF header is 403 csrf_check_failed and stores nothing."""
    room, (alice, bob) = await room_with(make_client, "alice", "bob")
    await befriend(alice, bob)
    files = {"file": ("x.txt", b"x", "text/plain")}
    async with bare_client(app) as browser:
        browser.cookies = alice.http.cookies
        expect(await browser.post(room_upload_url(room["id"]), files=files), 403, "csrf_check_failed")
        expect(await browser.post(dm_upload_url(bob.id), files=files), 403, "csrf_check_failed")
    assert await history_items(alice, room["id"]) == []
    assert await dm_items(alice, bob.id) == []


@pytest.mark.parametrize("bad", ["0", "-1", "abc", "1.5"])
async def test_bad_path_ids_are_422(make_client: ClientFactory, bad: str) -> None:
    """Contract: path ids (room, peer, attachment) are integers >= 1, else 422."""
    (alice,) = await people(make_client, "alice")
    expect_invalid(await upload(alice, room_upload_url(bad)))
    expect_invalid(await upload(alice, dm_upload_url(bad)))
    expect_invalid(await alice.http.get(attachment_url(bad)))


# --- check order ---------------------------------------------------------------------------------


async def test_check_order_room_validation_before_room_checks(make_client: ClientFactory) -> None:
    """Contract order: form validation (422) comes before room_not_found and not_a_member."""
    public, _ = await room_with(make_client, "alice")
    (eve,) = await people(make_client, "eve")
    for room_id in (public["id"], public["id"] + 1000):
        url = room_upload_url(room_id)
        expect_invalid(await raw_upload(eve, url, filename=None, fields={"text": "x"}))
        expect_invalid(await upload(eve, url, comment="c" * (MAX_COMMENT_CHARS + 1)))
        expect_invalid(await upload(eve, url, text="a" * (MAX_TEXT_BYTES + 1)))
        expect_invalid(await upload(eve, url, reply_to_id="0"))


async def test_check_order_room_checks_before_content_checks(make_client: ClientFactory) -> None:
    """Contract order: room_not_found, then not_a_member, come before empty_file, the size limits and
    reply_not_found."""
    public, (alice,) = await room_with(make_client, "alice")
    private = await create_room(alice, "hidden", visibility="private")
    (eve,) = await people(make_client, "eve")
    cases: list[tuple[int, int, str]] = [
        (private["id"], 404, "room_not_found"),
        (public["id"] + 1000, 404, "room_not_found"),
        (public["id"], 403, "not_a_member"),
    ]
    for room_id, status, code in cases:
        url = room_upload_url(room_id)
        expect(await upload(eve, url, content=b""), status, code)
        expect(await upload(eve, url, content=plain(MAX_FILE_BYTES + 1)), status, code)
        expect(await upload(eve, url, content=image("png", MAX_IMAGE_BYTES + 1)), status, code)
        expect(await upload(eve, url, reply_to_id=999_999), status, code)


async def test_check_order_room_content_checks(make_client: ClientFactory) -> None:
    """Contract order after the room checks: empty_file, file_too_large, image_too_large, reply_not_found.
    A PNG over 20 MiB is file_too_large; size errors win over a bad reply target."""
    room, (alice,) = await room_with(make_client, "alice")
    url = room_upload_url(room["id"])
    expect(await upload(alice, url, content=b"", reply_to_id=999_999), 422, "empty_file")
    expect(await upload(alice, url, content=image("png", MAX_FILE_BYTES + 1)), 413, "file_too_large")
    expect(
        await upload(alice, url, content=plain(MAX_FILE_BYTES + 1), reply_to_id=999_999),
        413,
        "file_too_large",
    )
    expect(
        await upload(alice, url, content=image("png", MAX_IMAGE_BYTES + 1), reply_to_id=999_999),
        413,
        "image_too_large",
    )
    assert await history_items(alice, room["id"]) == []


async def test_check_order_dialog_validation_and_peer_checks(make_client: ClientFactory) -> None:
    """Contract order for dialog uploads: 422 (form) before cannot_target_self and user_not_found;
    cannot_target_self and user_not_found before the pair and content checks."""
    (alice,) = await people(make_client, "alice")
    for peer_id in (alice.id, alice.id + 1000):
        url = dm_upload_url(peer_id)
        expect_invalid(await raw_upload(alice, url, filename=None, fields={"text": "x"}))
        expect_invalid(await upload(alice, url, comment="bad\x07"))
        expect_invalid(await upload(alice, url, reply_to_id="abc"))
    self_url = dm_upload_url(alice.id)
    missing_url = dm_upload_url(alice.id + 1000)
    expect(await upload(alice, self_url, content=b""), 409, "cannot_target_self")
    expect(await upload(alice, self_url), 409, "cannot_target_self")
    expect(await upload(alice, missing_url, content=b""), 404, "user_not_found")
    expect(await upload(alice, missing_url, content=image("png", MAX_IMAGE_BYTES + 1)), 404, "user_not_found")


async def test_check_order_dialog_pair_checks_before_content_checks(make_client: ClientFactory) -> None:
    """Contract order: blocked before not_friends; both before empty_file, the size limits and
    reply_not_found."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    expect(await user_ban(bob, alice.id), 204)
    for content in (b"", plain(MAX_FILE_BYTES + 1), image("webp", MAX_IMAGE_BYTES + 1), FILE_BYTES):
        expect(
            await upload(alice, dm_upload_url(bob.id), content=content, reply_to_id=999_999), 403, "blocked"
        )
        expect(
            await upload(alice, dm_upload_url(carol.id), content=content, reply_to_id=999_999),
            403,
            "not_friends",
        )


async def test_check_order_dialog_content_checks(make_client: ClientFactory) -> None:
    """Contract order in an active dialog: empty_file, file_too_large, image_too_large, reply_not_found."""
    alice, bob = await befriended(make_client, "alice", "bob")
    url = dm_upload_url(bob.id)
    expect(await upload(alice, url, content=b"", reply_to_id=999_999), 422, "empty_file")
    expect(await upload(alice, url, content=image("jpeg", MAX_FILE_BYTES + 1)), 413, "file_too_large")
    expect(
        await upload(alice, url, content=image("jpeg", MAX_IMAGE_BYTES + 1), reply_to_id=999_999),
        413,
        "image_too_large",
    )
    expect(await upload(alice, url, reply_to_id=999_999), 404, "reply_not_found")
    assert await dm_items(alice, bob.id) == []
