"""M08 acceptance tests: `POST /api/auth/account/delete` (account removal).

Requirements: 2.1.5 account removal (account removed, only owned rooms deleted with all their messages and
files, membership in other rooms removed), 2.4.6 room deletion (owned rooms), 2.4.8 / 2.6.4 / 2.6.5 (files of
the deleted user in other rooms stay for the members), 2.2.4 / 2.1.3 (every session of the user ends),
2.2.1 (others see the user go offline), 2.1.2 (email and username free again), 2.3.x (contacts removed),
2.5.1 (personal dialogs deleted).
Contract: docs/api.md, "M08 Account deletion and consistency", with M01 (auth, CSRF, rate limits), M02 (close
code 4401, presence), M03 (rooms, frames), M04 (Message), M05 (contacts, dialogs, frames), M06 (attachments),
M07 (unread).

Stored files are observed in `UPLOAD_DIR` (set to a temp directory by conftest.py): a test snapshots the
files before and after each upload, so it knows which files belong to it without knowing how they are named.
Registration is rate limited (10 per 60 s per IP, fresh app per test), so a test registers at most 10 users.
"""

import os
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.helpers import (
    COOKIE_NAME,
    PASSWORD,
    bare_client,
    login,
    me_status,
    open_ws,
    register,
    session_token,
)
from tests.test_m02_presence import assert_alive, expect_close, read_ready, wait_presence
from tests.test_m03_realtime import INVITATIONS_CHANGED, assert_gets, changed, ready_all, removed
from tests.test_m03_rooms import (
    ClientFactory,
    Json,
    Person,
    ban,
    ban_list,
    catalog_names,
    create_room,
    expect,
    get_room,
    invitation_list,
    invite,
    join,
    joined,
    leave,
    make_admin,
    member_list,
    my_room_ids,
    people,
    person,
)
from tests.test_m04_messages import get_history, history_items, send
from tests.test_m05_contacts import (
    befriend,
    dialog_list,
    dialog_url,
    dm,
    friend_ids,
    get_dm_history,
    incoming_ids,
    outgoing_ids,
    request_friend,
    send_request,
    user_ban,
    user_ban_list,
)
from tests.test_m05_realtime import expect_contacts_changed
from tests.test_m06_attachments import (
    FILE_BYTES,
    assert_no_access,
    dm_file,
    expect_invalid,
    fetch,
    image,
    room_file,
)

DELETE_URL = "/api/auth/account/delete"
MAX_PASSWORD_CHARS = 128


# --- shared helpers (also used by test_m08_consistency.py) ---------------------------------------


async def delete_account(who: Person | httpx.AsyncClient, password: Any = PASSWORD) -> httpx.Response:
    """POST /api/auth/account/delete with `{"password": ...}` from that user's browser."""
    http = who.http if isinstance(who, Person) else who
    return await http.post(DELETE_URL, json={"password": password})


def stored_files() -> set[Path]:
    """Every file currently stored under UPLOAD_DIR."""
    root = Path(os.environ["UPLOAD_DIR"])
    return {path for path in root.rglob("*") if path.is_file()}


async def tracked(upload: Awaitable[Json]) -> tuple[Json, set[Path]]:
    """Await an upload helper (`room_file(...)` / `dm_file(...)`); return the Message and the new files it
    stored (exactly one is expected)."""
    before = stored_files()
    message: Json = await upload
    new = stored_files() - before
    assert len(new) == 1, f"one upload should store one file, found {sorted(map(str, new))}"
    return message, new


def assert_files_gone(files: set[Path]) -> None:
    """The files are no longer stored in UPLOAD_DIR (checked once the HTTP response has arrived)."""
    left = {path for path in files if path.exists()}
    assert not left, f"files still stored: {sorted(map(str, left))}"


def assert_files_kept(files: set[Path]) -> None:
    missing = {path for path in files if not path.exists()}
    assert not missing, f"files were removed: {sorted(map(str, missing))}"


# --- the endpoint: success, errors, check order ----------------------------------------------------


async def test_2_1_5_delete_account_returns_204_and_clears_cookie(make_client: ClientFactory) -> None:
    """2.1.5: the right password deletes the account: 204, the cookie is cleared, the browser is signed out
    and the old credentials no longer sign in."""
    alice = await person(make_client, "alice")
    old_token = session_token(alice.http)

    response = await delete_account(alice)

    assert response.status_code == 204, response.text
    assert alice.http.cookies.get(COOKIE_NAME) is None  # cookie cleared
    assert await me_status(alice.http) == 401

    replay = make_client()
    replay.cookies.set(COOKIE_NAME, old_token)
    assert await me_status(replay) == 401
    expect(await login(make_client(), "alice@example.com"), 401, "invalid_credentials")


async def test_2_1_5_wrong_password_is_400_and_nothing_changes(make_client: ClientFactory) -> None:
    """2.1.5 forbidden case: a wrong password is 400 invalid_password; the account, its session, its rooms,
    messages and friends are untouched."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    message = await send(alice, room["id"], "still here")
    await befriend(alice, bob)

    for wrong in ("wrong-password", PASSWORD.upper(), PASSWORD + " ", "x"):
        expect(await delete_account(alice, wrong), 400, "invalid_password")

    assert await me_status(alice.http) == 200
    assert (await get_room(bob, room["id"])).status_code == 200
    assert [m["id"] for m in await history_items(bob, room["id"])] == [message["id"]]
    assert (await history_items(bob, room["id"]))[0]["author"] == alice.ref
    assert await friend_ids(bob) == [alice.id]
    assert (await login(make_client(), "alice@example.com")).status_code == 200


async def test_2_1_5_requires_authentication(make_client: ClientFactory) -> None:
    """Contract: *auth*: without a session 401 not_authenticated (also with a correct password, and before
    body validation)."""
    await person(make_client, "alice")
    anonymous = make_client()
    expect(await delete_account(anonymous), 401, "not_authenticated")
    expect(await delete_account(anonymous, "p" * (MAX_PASSWORD_CHARS + 1)), 401, "not_authenticated")
    expect(await anonymous.post(DELETE_URL, json={}), 401, "not_authenticated")
    assert (await login(make_client(), "alice@example.com")).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"password": "p" * (MAX_PASSWORD_CHARS + 1)},
        {},
        {"password": None},
        {"password": 12345678},
    ],
    ids=["too_long", "missing", "null", "not_a_string"],
)
async def test_2_1_5_invalid_body_is_422(make_client: ClientFactory, body: Json) -> None:
    """Contract: the password is a string of at most 128 characters, else 422 (validation comes before the
    password check); the account stays."""
    alice = await person(make_client, "alice")
    expect_invalid(await alice.http.post(DELETE_URL, json=body))
    assert await me_status(alice.http) == 200


async def test_2_1_5_password_of_128_characters_is_checked_not_rejected(make_client: ClientFactory) -> None:
    """Contract boundary: a 128-character password passes validation and is checked: wrong -> 400; the
    right 128-character password deletes the account."""
    long_password = "L" * MAX_PASSWORD_CHARS
    http = make_client()
    await register(http, "alice@example.com", "alice", long_password)
    expect(await delete_account(http, "W" * MAX_PASSWORD_CHARS), 400, "invalid_password")
    expect(await delete_account(http, long_password), 204)


async def test_2_1_5_csrf_header_required(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract (CSRF): with a valid cookie but without X-CSRF-Protection: 403 csrf_check_failed, the account
    stays. CSRF runs before authentication: no cookie and no header is 403 too."""
    alice = await person(make_client, "alice")
    async with bare_client(app) as attacker:
        attacker.cookies.set(COOKIE_NAME, session_token(alice.http))
        expect(await attacker.post(DELETE_URL, json={"password": PASSWORD}), 403, "csrf_check_failed")
        assert await me_status(attacker) == 200
    async with bare_client(app) as anonymous:
        expect(await anonymous.post(DELETE_URL, json={"password": PASSWORD}), 403, "csrf_check_failed")
    assert await me_status(alice.http) == 200


async def test_2_1_5_delete_account_rate_limited(make_client: ClientFactory) -> None:
    """Contract (rate limit): 10 attempts per 60 s per IP; the 11th is 429 rate_limited with Retry-After,
    even with the right password, and the account stays."""
    alice = await person(make_client, "alice")
    for attempt in range(10):
        response = await delete_account(alice, "wrong-password")
        assert response.status_code == 400, f"attempt {attempt + 1}: {response.text}"
    response = await delete_account(alice)
    expect(response, 429, "rate_limited")
    assert 0 < int(response.headers["retry-after"]) <= 60
    assert await me_status(alice.http) == 200


# --- account and sessions --------------------------------------------------------------------------


async def test_2_1_5_all_sessions_of_the_user_end(make_client: ClientFactory) -> None:
    """2.1.5 / 2.2.4: every session of the user ends, not only the current one: other browsers signed in as
    the user get 401; other users stay signed in."""
    alice, bob = await people(make_client, "alice", "bob")
    second = make_client()
    third = make_client()
    for browser in (second, third):
        assert (await login(browser, "alice@example.com")).status_code == 200

    expect(await delete_account(alice), 204)

    for browser in (alice.http, second, third):
        assert await me_status(browser) == 401
        expect(await browser.get("/api/sessions"), 401, "not_authenticated")
    assert await me_status(bob.http) == 200


async def test_2_1_5_open_sockets_close_4401_and_others_see_offline(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.1.5 / 2.2.1 / contract M02: every open socket of the user (all browsers) is closed with 4401; other
    users see the user go offline within 2 s; their own sockets stay open."""
    alice, bob = await people(make_client, "alice", "bob")
    alice_other = make_client()
    assert (await login(alice_other, "alice@example.com")).status_code == 200

    async with open_ws(app, bob.http) as bob_ws:
        await read_ready(bob_ws)
        async with open_ws(app, alice.http) as tab_a, open_ws(app, alice_other) as tab_b:
            await ready_all(tab_a, tab_b)
            await wait_presence(bob_ws, alice.id, "online")

            expect(await delete_account(alice), 204)

            await expect_close(tab_a, 4401)
            await expect_close(tab_b, 4401)
            await wait_presence(bob_ws, alice.id, "offline")
            await assert_alive(bob_ws)


async def test_2_1_5_email_and_username_can_be_registered_again(make_client: ClientFactory) -> None:
    """2.1.5 / 2.1.2: after deletion the email and the username are free: a new registration with both
    succeeds and is a new, empty account (new id, no rooms, friends, invitations or roles of the old one)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(bob, "general")
    await joined(alice, room["id"])
    expect(await make_admin(bob, room["id"], alice.id), 204)
    secret = await create_room(bob, "secret", visibility="private")
    expect(await invite(bob, secret["id"], "alice"), 204)
    await befriend(alice, bob)

    expect(await delete_account(alice), 204)

    fresh = make_client()
    user = await register(fresh, "alice@example.com", "alice")
    assert user["username"] == "alice"
    assert user["id"] != alice.id
    new_alice = Person(fresh, user["id"], user["username"])
    assert await my_room_ids(new_alice) == []
    assert await invitation_list(new_alice) == []
    assert await friend_ids(new_alice) == []
    assert (expect(await get_room(new_alice, room["id"]), 200))["my_role"] is None
    assert "alice" not in {m["username"] for m in await member_list(bob, room["id"])}


async def test_2_1_5_email_and_username_are_free_case_insensitively(make_client: ClientFactory) -> None:
    """2.1.2 / 2.1.5: uniqueness is case-insensitive, so the freed name is free in any case."""
    http = make_client()
    await register(http, "Alice@Example.com", "Alice")
    expect(await delete_account(http), 204)
    user = await register(make_client(), "ALICE@example.com", "aLiCe")
    assert user["username"] == "aLiCe"


# --- owned rooms -----------------------------------------------------------------------------------


async def test_2_1_5_owned_rooms_are_deleted_with_messages_and_files(make_client: ClientFactory) -> None:
    """2.1.5 / 2.4.6: rooms owned by the user (public and private) are deleted: gone from the catalog and from
    members' room lists, GET room and history 404 room_not_found, every file of those rooms (also those other
    members uploaded) 404 and removed from storage, unread counts gone. The name is free again. Pending
    invitations to those rooms are gone."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    lobby = await create_room(alice, "lobby", "alice's public room")
    secret = await create_room(alice, "secret", visibility="private")
    await joined(bob, lobby["id"])
    expect(await invite(alice, secret["id"], "bob"), 204)
    await joined(bob, secret["id"])
    expect(await invite(alice, secret["id"], "carol"), 204)

    await send(alice, lobby["id"], "welcome")
    own_file, own_paths = await tracked(room_file(alice, lobby["id"], filename="alice.txt"))
    bob_file, bob_paths = await tracked(
        room_file(bob, lobby["id"], content=image("png"), filename="bob.png", content_type="image/png")
    )
    secret_file, secret_paths = await tracked(room_file(alice, secret["id"], filename="secret.txt"))
    assert {entry["room_id"] for entry in expect(await bob.http.get("/api/unread"), 200)["rooms"]} == {
        lobby["id"],
        secret["id"],
    }

    expect(await delete_account(alice), 204)

    assert "lobby" not in await catalog_names(bob)
    assert await my_room_ids(bob) == []
    for room in (lobby, secret):
        expect(await get_room(bob, room["id"]), 404, "room_not_found")
        expect(await get_history(bob, room["id"]), 404, "room_not_found")
        expect(await join(bob, room["id"]), 404, "room_not_found")
    for message in (own_file, bob_file, secret_file):
        await assert_no_access(bob, message)
    assert_files_gone(own_paths | bob_paths | secret_paths)
    assert expect(await bob.http.get("/api/unread"), 200)["rooms"] == []
    assert await invitation_list(carol) == []
    expect(await join(carol, secret["id"]), 404, "room_not_found")

    again = await create_room(bob, "lobby")
    assert await history_items(bob, again["id"]) == []


async def test_2_1_5_only_owned_rooms_are_deleted(make_client: ClientFactory) -> None:
    """2.1.5 forbidden case: rooms the user did not own survive, also when the user was their admin."""
    alice, bob = await people(make_client, "alice", "bob")
    owned = await create_room(alice, "mine")
    general = await create_room(bob, "general")
    await joined(alice, general["id"])
    expect(await make_admin(bob, general["id"], alice.id), 204)

    expect(await delete_account(alice), 204)

    expect(await get_room(bob, owned["id"]), 404, "room_not_found")
    room = expect(await get_room(bob, general["id"]), 200)
    assert room["owner"] == bob.ref
    assert room["member_count"] == 1
    assert "general" in await catalog_names(bob)


async def test_2_4_6_owned_room_deletion_notifies_members_and_invitees(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """2.4.6 / contract M03 frames: members of each owned room get room_removed with reason "deleted"; a user
    with a pending invitation to an owned room gets invitations_changed."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    lobby = await create_room(alice, "lobby")
    secret = await create_room(alice, "secret", visibility="private")
    await joined(bob, lobby["id"])
    expect(await invite(alice, secret["id"], "bob"), 204)
    await joined(bob, secret["id"])
    expect(await invite(alice, secret["id"], "carol"), 204)

    async with open_ws(app, bob.http) as bob_ws, open_ws(app, carol.http) as carol_ws:
        await ready_all(bob_ws, carol_ws)
        expect(await delete_account(alice), 204)
        await assert_gets(bob_ws, removed(lobby["id"], "deleted"), removed(secret["id"], "deleted"))
        await assert_gets(carol_ws, INVITATIONS_CHANGED)


# --- other rooms -----------------------------------------------------------------------------------


async def test_2_1_5_membership_in_other_rooms_is_removed_and_content_stays(
    make_client: ClientFactory,
) -> None:
    """2.1.5 / 2.6.5 / contract: in rooms the user did not own, the membership and admin role are removed;
    their messages stay with author null (also in quotes) and still count as unread; files they uploaded stay
    stored and downloadable by members; bans they placed stay with banned_by null; invitations they sent stay
    with invited_by null and still work; bans of the user are removed."""
    alice, bob, carol, eve = await people(make_client, "alice", "bob", "carol", "eve")
    general = await create_room(bob, "general")
    core = await create_room(bob, "core", visibility="private")
    other = await create_room(bob, "random")
    await joined(alice, general["id"])
    await joined(carol, general["id"])
    await joined(eve, general["id"])
    expect(await make_admin(bob, general["id"], alice.id), 204)
    expect(await invite(bob, core["id"], "alice"), 204)
    await joined(alice, core["id"])

    said = await send(alice, general["id"], "hello from alice")
    reply = await send(carol, general["id"], "hi alice", reply_to_id=said["id"])
    upload, paths = await tracked(room_file(alice, general["id"], filename="alice-notes.txt"))
    expect(await ban(alice, general["id"], eve.id), 204)  # placed by alice as admin
    expect(await invite(alice, core["id"], "carol"), 204)  # sent by alice
    expect(await ban(bob, other["id"], alice.id), 204)  # a ban of alice

    expect(await delete_account(alice), 204)

    # Membership and role gone; the room itself stays.
    assert [m["username"] for m in await member_list(bob, general["id"])] == ["bob", "carol"]
    assert expect(await get_room(bob, general["id"]), 200)["member_count"] == 2
    assert [m["username"] for m in await member_list(bob, core["id"])] == ["bob"]

    # Messages kept, author null, quotes too.
    items = await history_items(carol, general["id"])
    assert [m["id"] for m in items] == [said["id"], reply["id"], upload["id"]]
    assert items[0]["author"] is None
    assert items[0]["text"] == "hello from alice"
    assert items[1]["author"] == carol.ref
    assert items[1]["reply_to"] is not None
    assert items[1]["reply_to"]["author"] is None
    assert items[1]["reply_to"]["text"] == "hello from alice"
    assert items[2]["author"] is None
    assert items[2]["attachment"] == upload["attachment"]

    # Files stay stored and downloadable for members (2.6.5); still hidden from non-members.
    assert_files_kept(paths)
    assert await fetch(carol, upload) == FILE_BYTES
    assert await fetch(bob, upload) == FILE_BYTES
    await assert_no_access(eve, upload)

    # Unread: messages of a deleted account still count as someone else's (M07).
    unread = {e["room_id"]: e["count"] for e in expect(await bob.http.get("/api/unread"), 200)["rooms"]}
    assert unread.get(general["id"]) == 3

    # Bans placed by alice stay, banned_by null; eve still cannot rejoin.
    bans = await ban_list(bob, general["id"])
    assert [(b["user"], b["banned_by"]) for b in bans] == [(eve.ref, None)]
    expect(await join(eve, general["id"]), 403, "banned_from_room")

    # Invitations sent by alice stay, invited_by null, and still let the invitee join.
    invitations = await invitation_list(carol)
    assert [(i["room"]["id"], i["invited_by"]) for i in invitations] == [(core["id"], None)]
    await joined(carol, core["id"])

    # The ban of alice is removed.
    assert await ban_list(bob, other["id"]) == []


async def test_2_1_5_other_rooms_get_room_changed(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract: remaining members of each room the user was a member of get room_changed."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    general = await create_room(bob, "general")
    core = await create_room(carol, "core", visibility="private")
    await joined(alice, general["id"])
    await joined(carol, general["id"])
    expect(await invite(carol, core["id"], "alice"), 204)
    await joined(alice, core["id"])

    async with open_ws(app, bob.http) as bob_ws, open_ws(app, carol.http) as carol_ws:
        await ready_all(bob_ws, carol_ws)
        expect(await delete_account(alice), 204)
        await assert_gets(bob_ws, changed(general["id"]), not_=(changed(core["id"]),))
        await assert_gets(carol_ws, changed(general["id"]), changed(core["id"]))


async def test_2_1_5_rooms_that_banned_or_invited_the_user_get_room_changed(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """M08 follow-up: rooms where the user was only banned or invited (not a member) also get room_changed,
    so their admins' Banned users and Invitations tabs refresh."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    lobby = await create_room(bob, "lobby")
    core = await create_room(carol, "core", visibility="private")
    await joined(alice, lobby["id"])
    expect(await ban(bob, lobby["id"], alice.id), 204)
    expect(await invite(carol, core["id"], "alice"), 204)

    async with open_ws(app, bob.http) as bob_ws, open_ws(app, carol.http) as carol_ws:
        await ready_all(bob_ws, carol_ws)
        expect(await delete_account(alice), 204)
        await assert_gets(bob_ws, changed(lobby["id"]))
        await assert_gets(carol_ws, changed(core["id"]))


async def test_2_1_5_rooms_where_the_user_banned_someone_get_room_changed(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """M08 follow-up: a ban placed by the user as admin shows "banned by"; after the user left the room and
    deleted the account, the room still gets room_changed (banned_by becomes null)."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    lobby = await create_room(bob, "lobby")
    await joined(alice, lobby["id"])
    await joined(carol, lobby["id"])
    expect(await make_admin(bob, lobby["id"], alice.id), 204)
    expect(await ban(alice, lobby["id"], carol.id), 204)
    expect(await leave(alice, lobby["id"]), 204)

    async with open_ws(app, bob.http) as bob_ws:
        await ready_all(bob_ws)
        expect(await delete_account(alice), 204)
        await assert_gets(bob_ws, changed(lobby["id"]))


# --- contacts and dialogs ------------------------------------------------------------------------


async def test_2_1_5_contacts_are_removed_and_the_user_is_unknown(make_client: ClientFactory) -> None:
    """2.1.5 / contract: friendships, friend requests both ways and user bans both ways are removed; the old
    id and username answer like an unknown user (404 user_not_found)."""
    alice, bob, carol, dave, eve, frank = await people(
        make_client, "alice", "bob", "carol", "dave", "eve", "frank"
    )
    await befriend(alice, bob)
    await request_friend(alice, carol)
    await request_friend(dave, alice)
    expect(await user_ban(alice, eve.id), 204)
    expect(await user_ban(frank, alice.id), 204)

    expect(await delete_account(alice), 204)

    assert await friend_ids(bob) == []
    assert await incoming_ids(carol) == []
    assert await outgoing_ids(dave) == []
    assert await user_ban_list(frank) == []
    for who in (bob, carol, dave, eve, frank):
        expect(await send_request(who, "alice"), 404, "user_not_found")
        expect(await who.http.get(dialog_url(alice.id)), 404, "user_not_found")
        expect(await get_dm_history(who, alice.id), 404, "user_not_found")
    expect(await user_ban(bob, alice.id), 404, "user_not_found")
    room = await create_room(bob, "lobby")
    expect(await ban(bob, room["id"], alice.id), 404, "user_not_found")


async def test_2_1_5_contacts_changed_goes_to_every_affected_user(
    app: FastAPI, make_client: ClientFactory
) -> None:
    """Contract: each other user affected by a removed friendship, request, ban or dialog gets
    contacts_changed."""
    alice, bob, carol, dave, eve, frank = await people(
        make_client, "alice", "bob", "carol", "dave", "eve", "frank"
    )
    await befriend(alice, bob)
    await request_friend(alice, carol)
    await request_friend(dave, alice)
    expect(await user_ban(alice, eve.id), 204)
    expect(await user_ban(frank, alice.id), 204)

    async with (
        open_ws(app, bob.http) as bob_ws,
        open_ws(app, carol.http) as carol_ws,
        open_ws(app, dave.http) as dave_ws,
        open_ws(app, eve.http) as eve_ws,
        open_ws(app, frank.http) as frank_ws,
    ):
        sockets = (bob_ws, carol_ws, dave_ws, eve_ws, frank_ws)
        await ready_all(*sockets)
        expect(await delete_account(alice), 204)
        await expect_contacts_changed(*sockets)


async def test_2_1_5_dialogs_are_deleted_with_messages_and_files(make_client: ClientFactory) -> None:
    """2.1.5 / 2.5.1 / contract: personal dialogs of the user are deleted with all messages and files (also
    the peer's own messages and uploads, also frozen dialogs): the peer's dialog list no longer has them,
    downloads are 404 and the stored files are removed, unread counts are gone. Dialogs between other users
    are untouched."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    await befriend(alice, bob)
    await befriend(alice, carol)
    await befriend(bob, carol)
    await dm(alice, bob, "hi bob")
    await dm(bob, alice, "hi alice")
    from_alice, alice_paths = await tracked(dm_file(alice, bob, filename="for-bob.txt"))
    from_bob, bob_paths = await tracked(
        dm_file(bob, alice, content=image("jpeg"), filename="me.jpg", content_type="image/jpeg")
    )
    to_carol, carol_paths = await tracked(dm_file(alice, carol, filename="for-carol.txt"))
    expect(await user_ban(carol, alice.id), 204)  # frozen dialog
    kept = await dm(bob, carol, "between us")
    kept_file, kept_paths = await tracked(dm_file(carol, bob, filename="kept.txt"))
    assert any(e["peer_id"] == alice.id for e in expect(await bob.http.get("/api/unread"), 200)["dialogs"])

    expect(await delete_account(alice), 204)

    assert [d["peer"]["id"] for d in await dialog_list(bob)] == [carol.id]
    assert [d["peer"]["id"] for d in await dialog_list(carol)] == [bob.id]
    for who, message in ((bob, from_alice), (bob, from_bob), (carol, to_carol)):
        await assert_no_access(who, message)
    assert_files_gone(alice_paths | bob_paths | carol_paths)
    assert all(e["peer_id"] != alice.id for e in expect(await bob.http.get("/api/unread"), 200)["dialogs"])

    assert_files_kept(kept_paths)
    assert await fetch(carol, kept_file) == FILE_BYTES
    page = expect(await get_dm_history(bob, carol.id), 200)
    assert [m["id"] for m in page["items"]] == [kept["id"], kept_file["id"]]
