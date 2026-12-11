"""S02e: concurrent edits of one message get `edited_at` in the order they commit (2.5.4).

The client keeps the copy with the newer `edited_at` (S02d), so the edit the server keeps must also carry
the newer time. An edit whose transaction started first but took the row lock last commits last; its time
must come from after the lock, not from the transaction start.
"""

from datetime import datetime

from sqlalchemy import select, text

from app.api.messages import apply_edit, get_message
from app.db import get_sessionmaker
from app.models.message import Message
from tests.test_m03_rooms import ClientFactory, person


async def test_2_5_4_edit_that_commits_last_has_the_newest_edited_at(make_client: ClientFactory) -> None:
    alice = await person(make_client, "alice")
    room = (await alice.http.post("/api/rooms", json={"name": "edits"})).json()
    sent = (await alice.http.post(f"/api/rooms/{room['id']}/messages", json={"text": "v0"})).json()

    async with get_sessionmaker()() as slow:
        # The slow edit's transaction starts here (its `now()` is fixed from this point) ...
        await slow.execute(text("SELECT now()"))
        # ... another tab's edit starts later but commits first.
        fast = (
            await alice.http.patch(f"/api/rooms/{room['id']}/messages/{sent['id']}", json={"text": "fast"})
        ).json()
        # The slow edit now takes the row lock and commits last: the server keeps its text.
        message = await get_message(slow, Message.room_id == room["id"], sent["id"])
        slow_out = await apply_edit(slow, message, "slow")

    assert slow_out.edited_at is not None
    assert slow_out.edited_at > datetime.fromisoformat(fast["edited_at"])
    async with get_sessionmaker()() as db:
        stored = await db.scalar(select(Message).where(Message.id == sent["id"]))
    assert stored is not None and stored.text == "slow"
    assert stored.edited_at == slow_out.edited_at

    # Every reader sees the kept text with the newest time.
    page = (await alice.http.get(f"/api/rooms/{room['id']}/messages")).json()
    [item] = page["items"]
    assert item["text"] == "slow"
    assert datetime.fromisoformat(item["edited_at"]) > datetime.fromisoformat(fast["edited_at"])
