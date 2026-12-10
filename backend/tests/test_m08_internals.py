"""M08 internals: foreign-key error mapping, the user-row hold, and the M07 read-marker migration data step.

These test implementation details that the acceptance tests cannot reach through the API (the races they
guard against are too narrow to hit reliably from outside).
"""

import asyncio
import os
from typing import BinaryIO

import pytest
from alembic.config import Config
from fastapi import FastAPI, HTTPException
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command
from app.api.messages import commit_message
from app.api.users import hold_users
from app.db import get_sessionmaker
from app.files import FileStore, Stored
from app.models import Message
from tests.conftest import TEST_DATABASE_URL
from tests.test_m03_rooms import ClientFactory, ban, create_room, expect, joined, people
from tests.test_m05_contacts import befriend, befriended, dm, user_ban
from tests.test_m06_attachments import room_upload_url, upload
from tests.test_m08_account_deletion import delete_account


async def test_3_6_reply_target_gone_maps_to_reply_not_found(make_client: ClientFactory) -> None:
    (alice,) = await people(make_client, "alice")
    room = await create_room(alice, "general")
    async with get_sessionmaker()() as db:
        with pytest.raises(HTTPException) as caught:
            await commit_message(
                db, Message(room_id=room["id"], author_id=alice.id, text="x", reply_to_id=999)
            )
    assert (caught.value.status_code, caught.value.detail) == (404, "reply_not_found")


async def test_3_6_author_gone_maps_to_not_authenticated(make_client: ClientFactory) -> None:
    (alice,) = await people(make_client, "alice")
    room = await create_room(alice, "general")
    async with get_sessionmaker()() as db:
        with pytest.raises(HTTPException) as caught:
            await commit_message(db, Message(room_id=room["id"], author_id=999, text="x"))
    assert (caught.value.status_code, caught.value.detail) == (401, "not_authenticated")


async def test_3_6_hold_users_reports_a_missing_user(make_client: ClientFactory) -> None:
    alice, bob = await people(make_client, "alice", "bob")
    async with get_sessionmaker()() as db:
        assert await hold_users(db, alice.id, bob.id)
        assert await hold_users(db, bob.id, alice.id, alice.id)
        assert not await hold_users(db, alice.id, 999)


async def test_3_6_hold_users_makes_an_account_deletion_wait(make_client: ClientFactory) -> None:
    """While a request holds a user row, deleting that user waits for it (no foreign-key failure later)."""
    (alice,) = await people(make_client, "alice")
    maker = get_sessionmaker()
    async with maker() as holder, maker() as deleter:
        assert await hold_users(holder, alice.id)
        await deleter.execute(text("SET lock_timeout = '300ms'"))
        with pytest.raises(Exception, match="lock timeout"):
            await deleter.execute(text("DELETE FROM users WHERE id = :id"), {"id": alice.id})
        await deleter.rollback()
        await holder.commit()


# ---- M07 migration data step (follow-up from PR #16) -------------------------------------------------

BEFORE_READ_MARKERS = "151047e6229a"
READ_MARKERS = "6ce9cc5cfda2"
SEED = [
    "INSERT INTO users (id, email, username, password_hash) "
    "VALUES (1, 'a@x.io', 'a', 'h'), (2, 'b@x.io', 'b', 'h'), (3, 'c@x.io', 'c', 'h')",
    "INSERT INTO rooms (id, name, is_public, owner_id) VALUES (1, 'busy', true, 1), (2, 'empty', true, 1)",
    "INSERT INTO room_members (room_id, user_id, is_admin) VALUES (1, 1, true), (1, 2, false), (2, 1, true)",
    "INSERT INTO dialogs (id, user_a_id, user_b_id) VALUES (1, 1, 2), (2, 1, 3)",
    "INSERT INTO messages (id, room_id, dialog_id, author_id, text) VALUES "
    "(10, 1, NULL, 1, 'r1'), (11, 1, NULL, 2, 'r2'), (12, NULL, 1, 2, 'd1'), (13, 1, NULL, 1, 'r3')",
]


def _alembic(url: str, revision: str) -> None:
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, revision)


async def test_2_7_1_read_marker_migration_marks_existing_history_read() -> None:
    """Existing memberships and dialogs start at their chat's newest message; empty chats at 0."""
    url = make_url(TEST_DATABASE_URL)
    scratch = url.set(database=f"{url.database}_migration")
    admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS "{scratch.database}" WITH (FORCE)'))
        await conn.execute(text(f'CREATE DATABASE "{scratch.database}"'))
    scratch_url = scratch.render_as_string(hide_password=False)
    engine = create_async_engine(scratch_url)
    try:
        await asyncio.to_thread(_alembic, scratch_url, BEFORE_READ_MARKERS)
        async with engine.begin() as conn:
            for statement in SEED:
                await conn.execute(text(statement))
        await asyncio.to_thread(_alembic, scratch_url, READ_MARKERS)
        async with engine.connect() as conn:
            members = (
                await conn.execute(
                    text("SELECT room_id, user_id, last_read_id FROM room_members ORDER BY 1, 2")
                )
            ).all()
            dialogs = (
                await conn.execute(
                    text("SELECT id, user_a_last_read_id, user_b_last_read_id FROM dialogs ORDER BY id")
                )
            ).all()
    finally:
        await engine.dispose()
        async with admin.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{scratch.database}" WITH (FORCE)'))
        await admin.dispose()
    assert [tuple(row) for row in members] == [(1, 1, 13), (1, 2, 13), (2, 1, 0)]
    assert [tuple(row) for row in dialogs] == [(1, 12, 12), (2, 0, 0)]


# ---- uploads racing a ban or a room deletion (follow-up from PR #14) ---------------------------------


def _stored_names(app: FastAPI) -> set[str]:
    files: FileStore = app.state.files
    return {p.name for p in files.root.iterdir()} if files.root.is_dir() else set()


@pytest.mark.parametrize("action", ["ban", "delete_room"])
async def test_3_6_upload_refused_when_access_ends_during_the_copy(
    app: FastAPI, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """Unlocked pre-check passes, access ends while the file is copied, the locked re-check refuses."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "general")
    await joined(bob, room["id"])
    files: FileStore = app.state.files
    real_save = files.save

    async def save_then_end_access(source: BinaryIO) -> Stored:
        stored = await real_save(source)
        if action == "ban":
            expect(await ban(alice, room["id"], bob.id), 204)
        else:
            expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 204)
        return stored

    monkeypatch.setattr(files, "save", save_then_end_access)
    before = _stored_names(app)
    response = await upload(bob, room_upload_url(room["id"]))
    if action == "ban":
        expect(response, 403, "not_a_member")
    else:
        expect(response, 404, "room_not_found")
    assert _stored_names(app) == before, "the refused upload left its file behind"


async def test_3_6_two_deletions_at_once_both_succeed(make_client: ClientFactory) -> None:
    """Two users who share a dialog, rooms and a mutual ban delete their accounts at the same moment."""
    alice, bob = await befriended(make_client, "alice", "bob")
    await dm(alice, bob, "hi")
    await dm(bob, alice, "hello")
    for owner, other in ((alice, bob), (bob, alice)):
        room = await create_room(owner, f"room-of-{owner.username}")
        await joined(other, room["id"])
    expect(await user_ban(alice, bob.id), 204)
    expect(await user_ban(bob, alice.id), 204)
    for _ in range(3):
        results = await asyncio.gather(delete_account(alice), delete_account(bob))
        assert [r.status_code for r in results] == [204, 204], [r.text for r in results]
        alice, bob = await people(make_client, "alice", "bob")
        await befriend(alice, bob)
        await dm(alice, bob, "again")
