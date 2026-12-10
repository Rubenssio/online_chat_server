"""M05 tests that need the database directly: the pair lock between bans and dialog writes (3.6), and the
one-chat rule on messages."""

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import get_engine
from tests.test_m03_rooms import ClientFactory, Person, person

PAIR_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"


async def _friends(make_client: ClientFactory) -> tuple[Person, Person]:
    alice = await person(make_client, "alice")
    bob = await person(make_client, "bob")
    sent = await alice.http.post("/api/friend-requests", json={"username": "bob"})
    assert sent.status_code == 201
    assert (await bob.http.post(f"/api/friend-requests/{alice.id}/accept")).status_code == 204
    return alice, bob


async def test_3_6_a_dialog_send_waits_for_a_ban_in_progress_and_is_then_refused(
    make_client: ClientFactory,
) -> None:
    alice, bob = await _friends(make_client)
    low, high = sorted((alice.id, bob.id))

    # Another transaction holds the pair lock, as a ban does while it ends the friendship.
    async with get_engine().connect() as conn:
        tx = await conn.begin()
        await conn.execute(text(PAIR_LOCK), {"key": f"pair:{low}:{high}"})
        send = asyncio.create_task(bob.http.post(f"/api/dialogs/{alice.id}/messages", json={"text": "hi"}))
        await asyncio.sleep(0.3)
        assert not send.done(), "a dialog write must wait for the pair lock"
        await conn.execute(
            text("INSERT INTO user_bans (banner_id, banned_id) VALUES (:a, :b)"), {"a": alice.id, "b": bob.id}
        )
        await conn.execute(
            text("DELETE FROM friendships WHERE user_a_id = :a AND user_b_id = :b"), {"a": low, "b": high}
        )
        await tx.commit()
        response = await asyncio.wait_for(send, timeout=5)

    assert response.status_code == 403
    assert response.json() == {"detail": "blocked"}
    history = (await alice.http.get(f"/api/dialogs/{bob.id}/messages")).json()
    assert history["items"] == []


async def test_dialog_sends_do_not_block_each_other(make_client: ClientFactory) -> None:
    """Writes take the pair lock in shared mode: both sides can send at the same time."""
    alice, bob = await _friends(make_client)
    results = await asyncio.gather(
        *(
            sender.http.post(f"/api/dialogs/{peer.id}/messages", json={"text": f"{sender.username} {n}"})
            for n in range(5)
            for sender, peer in ((alice, bob), (bob, alice))
        )
    )
    assert [r.status_code for r in results] == [201] * 10
    history = (await alice.http.get(f"/api/dialogs/{bob.id}/messages")).json()
    assert len(history["items"]) == 10
    # One dialog row for the pair, however many concurrent first messages created it.
    async with get_engine().connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM dialogs")) == 1


async def test_a_message_belongs_to_exactly_one_chat(make_client: ClientFactory) -> None:
    alice = await person(make_client, "alice")
    async with get_engine().connect() as conn:
        with pytest.raises(IntegrityError, match="ck_messages_one_chat"):
            await conn.execute(
                text("INSERT INTO messages (author_id, text) VALUES (:a, 'nowhere')"), {"a": alice.id}
            )
