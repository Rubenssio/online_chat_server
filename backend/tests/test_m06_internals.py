"""M06 internals: what happens to stored files on disk. The API cannot show this (it only answers 404).

These tests look at `app.state.files` (the upload directory), so they belong to the implementation, unlike
the acceptance tests in test_m06_attachments.py.
"""

from pathlib import Path

from fastapi import FastAPI
from sqlalchemy import select

from app.db import get_sessionmaker
from app.files import FileStore, clean_filename, sniff_image
from app.models import Attachment
from tests.test_m03_rooms import ClientFactory, create_room, expect, people
from tests.test_m04_messages import delete_message
from tests.test_m05_contacts import befriended
from tests.test_m06_attachments import dm_file, image, room_file, room_upload_url, upload


def _store(app: FastAPI) -> FileStore:
    files: FileStore = app.state.files
    return files


async def _path(app: FastAPI, attachment_id: int) -> Path:
    async with get_sessionmaker()() as db:
        key = await db.scalar(select(Attachment.storage_key).where(Attachment.id == attachment_id))
    assert key is not None
    return _store(app).path(key)


def _stored(app: FastAPI) -> set[str]:
    root = _store(app).root
    return {p.name for p in root.iterdir()} if root.is_dir() else set()


async def test_file_is_stored_under_a_random_key(app: FastAPI, make_client: ClientFactory) -> None:
    (alice,) = await people(make_client, "alice")
    room = await create_room(alice, "files-a")
    message = await room_file(alice, room["id"], filename="../../etc/passwd")
    path = await _path(app, message["attachment"]["id"])
    assert path.parent == _store(app).root
    assert len(path.name) == 32


async def test_deleting_a_message_removes_its_file(app: FastAPI, make_client: ClientFactory) -> None:
    (alice,) = await people(make_client, "alice")
    room = await create_room(alice, "files-b")
    message = await room_file(alice, room["id"])
    path = await _path(app, message["attachment"]["id"])
    assert path.is_file()
    expect(await delete_message(alice, room["id"], message["id"]), 204)
    assert not path.exists()


async def test_deleting_a_dialog_message_removes_its_file(app: FastAPI, make_client: ClientFactory) -> None:
    alice, bob = await befriended(make_client, "alice", "bob")
    message = await dm_file(alice, bob)
    path = await _path(app, message["attachment"]["id"])
    expect(await alice.http.delete(f"/api/dialogs/{bob.id}/messages/{message['id']}"), 204)
    assert not path.exists()


async def test_deleting_a_room_removes_its_files_only(app: FastAPI, make_client: ClientFactory) -> None:
    (alice,) = await people(make_client, "alice")
    doomed = await create_room(alice, "files-c")
    kept = await create_room(alice, "files-d")
    gone = [await _path(app, (await room_file(alice, doomed["id"]))["attachment"]["id"]) for _ in range(3)]
    stay = await _path(app, (await room_file(alice, kept["id"]))["attachment"]["id"])
    expect(await alice.http.delete(f"/api/rooms/{doomed['id']}"), 204)
    assert not any(p.exists() for p in gone)
    assert stay.is_file()


async def test_refused_uploads_leave_no_file(app: FastAPI, make_client: ClientFactory) -> None:
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "files-e")
    before = _stored(app)
    # Refused after the file was stored: the reply target is checked last.
    expect(await upload(alice, room_upload_url(room["id"]), reply_to_id=999_999_999), 404)
    # Refused before anything is stored.
    expect(await upload(bob, room_upload_url(room["id"])), 403)
    expect(await upload(alice, room_upload_url(room["id"]), content=image("png", 3 * 1024 * 1024 + 1)), 413)
    expect(await upload(alice, room_upload_url(room["id"]), content=b""), 422)
    assert _stored(app) == before


def test_sweep_removes_only_unknown_files(tmp_path: Path) -> None:
    store = FileStore(str(tmp_path))
    (tmp_path / ("a" * 32)).write_bytes(b"kept")
    (tmp_path / ("b" * 32)).write_bytes(b"orphan")
    (tmp_path / "README").write_bytes(b"not ours")
    assert store.sweep_orphans({"a" * 32}) == 1
    assert {p.name for p in tmp_path.iterdir()} == {"a" * 32, "README"}
    assert FileStore(str(tmp_path / "missing")).sweep_orphans(set()) == 0


def test_clean_filename_and_sniffing() -> None:
    assert clean_filename("C:\\Users\\me\\report.pdf") == "report.pdf"
    assert clean_filename("  a\x00b.txt ") == "ab.txt"
    assert clean_filename(None) == "file"
    assert clean_filename("/") == "file"
    assert sniff_image(b"GIF87a....") == "image/gif"
    assert sniff_image(b"RIFF\x00\x00\x00\x00WEBP") == "image/webp"
    assert sniff_image(b"RIFF\x00\x00\x00\x00WAVE") is None
    assert sniff_image(b"<svg") is None
