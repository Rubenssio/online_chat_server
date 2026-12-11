"""S02h: account deletion racing a join or a room creation in another tab of the same user (2.1.5, 3.6).

The deletion reads the user's rooms before it locks them. A join or a creation that commits in between used
to be missed: the other members got no `room_changed`, and a created room went without its files being
removed. One that ran after the deletion had locked the user row failed on the foreign key (500).

These pin the interleavings by wrapping the deletion's room-list read; the API alone cannot hit them reliably.
"""

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import account
from app.db import get_engine
from tests.helpers import open_ws
from tests.test_m03_realtime import changed, ready_all, room_frames
from tests.test_m03_rooms import ClientFactory, create_room, expect, join, member_list, people
from tests.test_m06_attachments import room_file
from tests.test_m08_account_deletion import assert_files_gone, delete_account, tracked
from tests.test_m08_consistency import outcome

RoomIds = Callable[[AsyncSession, int], Awaitable[set[int]]]


def after_read(monkeypatch: pytest.MonkeyPatch, call: int, step: Callable[[], Awaitable[None]]) -> list[int]:
    """Run `step` right after the deletion's `call`-th room-list read (1 = before any lock, 2 = after the user
    row is locked). Returns the list of calls made, for checking that the deletion started over."""
    real: RoomIds = account._member_room_ids  # pyright: ignore[reportPrivateUsage]
    calls: list[int] = []

    async def wrapped(db: AsyncSession, me: int) -> set[int]:
        found = await real(db, me)
        calls.append(len(calls) + 1)
        if len(calls) == call:
            await step()
        return found

    monkeypatch.setattr(account, "_member_room_ids", wrapped)
    return calls


async def wait_for_lock_wait() -> None:
    """Until some database session waits on a lock (the racing request has reached the user row)."""
    query = text(
        "SELECT count(*) FROM pg_stat_activity"
        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    async with get_engine().connect() as conn:
        for _ in range(250):  # 5 s; polling the database, nothing to wait on in-process
            if await conn.scalar(query):
                return
            await asyncio.sleep(0.02)
    raise AssertionError("no session waits on a lock")


async def test_3_6_room_joined_before_the_locks_is_notified(
    app: FastAPI, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice, carol = await people(make_client, "alice", "carol")
    lobby = await create_room(carol, "lobby")

    async def other_tab_joins() -> None:
        expect(await join(alice, lobby["id"]), 200)

    calls = after_read(monkeypatch, 1, other_tab_joins)
    async with open_ws(app, carol.http) as carol_ws:
        await ready_all(carol_ws)
        expect(await delete_account(alice), 204)
        # One room_changed for the join, one for alice leaving with her account: the room is not missed.
        frames = await room_frames(carol_ws, 1.0)
    assert frames == [changed(lobby["id"])] * 2, frames
    assert len(calls) == 4, "the deletion should start over once"
    assert [m["username"] for m in await member_list(carol, lobby["id"])] == ["carol"]


async def test_2_1_5_room_created_before_the_locks_goes_with_its_files(
    make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    (alice,) = await people(make_client, "alice")
    files: set[Path] = set()
    created: list[int] = []

    async def other_tab_creates_and_uploads() -> None:
        room = await create_room(alice, "fresh")
        created.append(room["id"])
        _, stored = await tracked(room_file(alice, room["id"]))
        files.update(stored)

    calls = after_read(monkeypatch, 1, other_tab_creates_and_uploads)
    expect(await delete_account(alice), 204)
    assert len(calls) == 4, "the deletion should start over once"
    assert created and files
    assert_files_gone(files)


@pytest.mark.parametrize("action", ["join", "create"])
async def test_3_6_join_or_create_after_the_user_lock_is_401_not_500(
    make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    alice, carol = await people(make_client, "alice", "carol")
    lobby = await create_room(carol, "lobby")
    racing: list[asyncio.Task[httpx.Response]] = []

    async def other_tab_acts_and_waits() -> None:
        if action == "join":
            racing.append(asyncio.create_task(join(alice, lobby["id"])))
        else:
            racing.append(asyncio.create_task(alice.http.post("/api/rooms", json={"name": "late"})))
        await wait_for_lock_wait()
        assert not racing[0].done(), "the request should wait for the deletion"

    calls = after_read(monkeypatch, 2, other_tab_acts_and_waits)
    expect(await delete_account(alice), 204)
    response = await asyncio.wait_for(racing[0], timeout=5)
    assert outcome(response) == (401, "not_authenticated"), response.text
    assert len(calls) == 2
    assert [m["username"] for m in await member_list(carol, lobby["id"])] == ["carol"]
