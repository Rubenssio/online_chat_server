"""M10 acceptance tests: hardening.

Requirements: 2.1.3 (sign in: per-email login limit), 2.1.4 (password reset tokens die when the password
is set again), 2.2.4 (sockets of an expired or deleted session are closed; at most 50 sockets per user),
3.2 (per-user limits on sending messages and attachments, creating rooms, friend requests and invitations,
so one user cannot degrade delivery for everyone), 3.5 (no inactivity logout: a recently used session keeps
its sockets; many tabs).
Contract: docs/api.md, "M10 Hardening", plus "Conventions" (rate limits), M01 (password change) and M02 (close
code 4429).

Test hooks (not public contract):
- `app.api.ws.SESSION_RECHECK_SECONDS`: the socket session re-check interval (5 minutes), shortened here.
- The client IP of an in-process request is the `client` of httpx's `ASGITransport`; tests vary it so the
  per-email login limit can be reached without the per-IP login limit (10 per 60 s) triggering first.
- `app.config.get_settings` is cached (backend/CLAUDE.md); the API_DOCS test clears the cache around it.

Registration is limited to 10 per 60 s per IP (fresh per test), so a test registers at most 10 users.
"""

import asyncio
import importlib
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AsyncExitStack
from email.message import EmailMessage
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx_ws import AsyncWebSocketSession, WebSocketDisconnect
from sqlalchemy import text

from app.db import get_engine
from tests.conftest import CSRF_HEADERS
from tests.helpers import PASSWORD, login, me_status, open_ws, register
from tests.test_m01_password import NEW_PASSWORD, change_password, issue_reset_token, reset
from tests.test_m01_sessions import current_session, list_sessions
from tests.test_m02_presence import assert_alive, expect_close, handshake_close_code, next_frame, read_ready
from tests.test_m03_rooms import (
    ClientFactory,
    Json,
    Person,
    create_room,
    expect,
    invitation_list,
    invite,
    joined,
    my_rooms,
    people,
)
from tests.test_m04_messages import history_ids, post_message, send
from tests.test_m05_contacts import befriend, dm, dm_ids, post_dm, request_lists, send_request
from tests.test_m06_attachments import dm_upload_url, room_upload_url, upload

IpClientFactory = Callable[[str], httpx.AsyncClient]

LOGIN_EMAIL_LIMIT = 20  # per 15 min
LOGIN_EMAIL_WINDOW = 15 * 60
MESSAGE_LIMIT = 120  # per 60 s, rooms and dialogs, messages and attachments together
ROOM_LIMIT = 10  # per 60 s
FRIEND_REQUEST_LIMIT = 30  # per 60 s
INVITATION_LIMIT = 30  # per 60 s
MINUTE = 60
SOCKET_LIMIT = 50
RECHECK = 0.2  # shortened session re-check interval (contract: 5 minutes)
CLOSE_WITHIN = 2.0  # a few re-check periods, generous for slow CI
WRONG_PASSWORD = "wrong-password"  # noqa: S105
THIRD_PASSWORD = "third-password"  # noqa: S105
TOO_LONG_USERNAME = "u" * 65  # friend request / invitation username: at most 64 characters, else 422


# --- helpers -------------------------------------------------------------------------------------


def assert_rate_limited(response: httpx.Response, window: int) -> None:
    """429 rate_limited with a Retry-After (seconds) inside the limit's window."""
    assert response.status_code == 429, (
        f"{response.request.method} {response.request.url.path}: expected 429, "
        f"got {response.status_code}: {response.text}"
    )
    assert response.json() == {"detail": "rate_limited"}
    assert "retry-after" in response.headers, "429 without a Retry-After header"
    retry_after = int(response.headers["retry-after"])
    assert 0 < retry_after <= window, f"Retry-After {retry_after} outside (0, {window}]"


@pytest.fixture
async def client_at(app: FastAPI) -> AsyncIterator[IpClientFactory]:
    """Factory for browsers that connect from a given client IP. Closed at the end of the test."""
    created: list[httpx.AsyncClient] = []

    def factory(ip: str) -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=app, client=(ip, 50000))
        http = httpx.AsyncClient(transport=transport, base_url="http://test", headers=CSRF_HEADERS)
        created.append(http)
        return http

    yield factory
    for http in created:
        await http.aclose()


@pytest.fixture
def fast_recheck(monkeypatch: pytest.MonkeyPatch) -> bool:
    """Shorten the socket session re-check to RECHECK seconds. Returns whether the hook existed.

    List it before `app` / `make_client` in a test's arguments so it is set before the app is created.
    """
    ws_module = importlib.import_module("app.api.ws")
    existed = hasattr(ws_module, "SESSION_RECHECK_SECONDS")
    monkeypatch.setattr(ws_module, "SESSION_RECHECK_SECONDS", RECHECK, raising=False)
    return existed


async def current_session_id(browser: httpx.AsyncClient) -> int:
    session_id: int = current_session(await list_sessions(browser))["id"]
    return session_id


async def age_session(session_id: int, days: int) -> None:
    """Pretend the session was last used `days` days ago."""
    async with get_engine().begin() as conn:
        await conn.execute(
            text(
                "UPDATE user_sessions SET last_seen_at = now() - make_interval(days => :days) WHERE id = :id"
            ),
            {"days": days, "id": session_id},
        )


async def delete_session_row(session_id: int) -> None:
    """Delete the session row directly (not through the API, so nothing tells the realtime hub)."""
    async with get_engine().begin() as conn:
        await conn.execute(text("DELETE FROM user_sessions WHERE id = :id"), {"id": session_id})


async def opens_ready(app: FastAPI, browser: httpx.AsyncClient) -> bool:
    """Open one socket; True if the server greets it with `ready`, False if it closes it at once."""
    async with open_ws(app, browser) as ws:
        try:
            frame = await next_frame(ws)
        except WebSocketDisconnect:
            return False
        return frame.get("type") == "ready"


async def newest_room_message_id(who: Person, room_id: int) -> int | None:
    ids = await history_ids(who, room_id, limit=1)
    return ids[-1] if ids else None


async def newest_dm_id(who: Person, peer_id: int) -> int | None:
    ids = await dm_ids(who, peer_id, limit=1)
    return ids[-1] if ids else None


# --- 2.1.3 login limit per email -----------------------------------------------------------------


async def test_2_1_3_login_limited_to_20_per_email_across_ips(
    make_client: ClientFactory, client_at: IpClientFactory
) -> None:
    """2.1.3 (M10): the 21st login for one email in 15 min -> 429, even from a new IP; every attempt counts.

    Attempts are spread over four IPs (5 each) so the per-IP limit (10 per 60 s) never triggers. Successful
    and failed attempts both count, and the email is matched lowercased.
    """
    await register(make_client(), "alice@example.com", "alice")
    attempt = 0
    for ip_index in range(4):
        browser = client_at(f"10.0.0.{ip_index + 1}")
        for _ in range(LOGIN_EMAIL_LIMIT // 4):
            email = "ALICE@example.com" if attempt % 3 == 0 else "alice@example.com"
            password = PASSWORD if attempt % 2 == 0 else WRONG_PASSWORD
            response = await login(browser, email=email, password=password)
            expected = 200 if password == PASSWORD else 401
            assert response.status_code == expected, f"attempt {attempt + 1}: {response.text}"
            attempt += 1

    fresh_ip = client_at("10.0.9.1")
    response = await login(fresh_ip, email="alice@example.com", password=PASSWORD)

    assert_rate_limited(response, LOGIN_EMAIL_WINDOW)


async def test_2_1_3_refused_login_signs_nobody_in(
    make_client: ClientFactory, client_at: IpClientFactory
) -> None:
    """2.1.3 (M10): a login refused by the per-email limit sets no cookie and creates no session."""
    alice = make_client()
    await register(alice, "alice@example.com", "alice")
    for ip_index in range(4):
        browser = client_at(f"10.0.0.{ip_index + 1}")
        for _ in range(LOGIN_EMAIL_LIMIT // 4):
            assert (await login(browser, password=WRONG_PASSWORD)).status_code == 401
    sessions_before = len(await list_sessions(alice))

    fresh_ip = client_at("10.0.9.1")
    response = await login(fresh_ip, password=PASSWORD)

    assert_rate_limited(response, LOGIN_EMAIL_WINDOW)
    assert "chat_session" not in fresh_ip.cookies
    assert await me_status(fresh_ip) == 401
    assert len(await list_sessions(alice)) == sessions_before


async def test_2_1_3_login_email_limit_is_per_email(
    make_client: ClientFactory, client_at: IpClientFactory
) -> None:
    """2.1.3 (M10): once alice's email is limited, bob still signs in, from the same IP as the refused try."""
    await register(make_client(), "alice@example.com", "alice")
    await register(make_client(), "bob@example.com", "bob")
    for ip_index in range(4):
        browser = client_at(f"10.0.0.{ip_index + 1}")
        for _ in range(LOGIN_EMAIL_LIMIT // 4):
            response = await login(browser, email="alice@example.com", password=WRONG_PASSWORD)
            assert response.status_code == 401
    fresh_ip = client_at("10.0.9.1")
    assert_rate_limited(await login(fresh_ip, email="alice@example.com"), LOGIN_EMAIL_WINDOW)

    response = await login(fresh_ip, email="bob@example.com")

    assert response.status_code == 200, response.text
    assert await me_status(fresh_ip) == 200


async def test_2_1_3_login_422_does_not_count_for_the_email_limit(
    make_client: ClientFactory, client_at: IpClientFactory
) -> None:
    """2.1.3 (M10): login requests failing validation (422) do not count toward the per-email limit."""
    await register(make_client(), "alice@example.com", "alice")
    invalid = client_at("10.0.1.1")
    for _ in range(3):
        response = await invalid.post("/api/auth/login", json={"email": "alice@example.com"})
        assert response.status_code == 422

    for ip_index in range(4):
        browser = client_at(f"10.0.0.{ip_index + 1}")
        for n in range(LOGIN_EMAIL_LIMIT // 4):
            response = await login(browser, password=WRONG_PASSWORD)
            assert response.status_code == 401, f"IP {ip_index + 1}, attempt {n + 1}: {response.text}"
    assert_rate_limited(await login(client_at("10.0.9.1")), LOGIN_EMAIL_WINDOW)


async def test_2_1_3_per_ip_login_limit_still_applies(client_at: IpClientFactory) -> None:
    """2.1.3: the per-email limit is on top of the per-IP one: 11 logins for 11 emails from one IP -> 429.

    Another IP is not affected (this also checks the IP mechanism the per-email tests rely on).
    """
    browser = client_at("10.0.3.1")
    for n in range(10):
        response = await login(browser, email=f"nobody{n}@example.com", password=WRONG_PASSWORD)
        assert response.status_code == 401, f"attempt {n + 1}"

    assert_rate_limited(await login(browser, email="other@example.com"), MINUTE)
    other_ip = await login(client_at("10.0.3.2"), email="other@example.com", password=WRONG_PASSWORD)
    assert other_ip.status_code == 401, other_ip.text


# --- 2.1.4 reset tokens die when the password is set again ---------------------------------------


@pytest.mark.parametrize("used", ["newer", "older"])
async def test_2_1_4_reset_makes_other_reset_tokens_unusable(
    make_client: ClientFactory, outbox: list[EmailMessage], used: str
) -> None:
    """2.1.4 (M10): two reset mails; after a reset with one, the other -> 400 invalid_or_expired_token."""
    await register(make_client(), "alice@example.com", "alice")
    anonymous = make_client()
    older = await issue_reset_token(anonymous, outbox, "alice@example.com")
    newer = await issue_reset_token(anonymous, outbox, "alice@example.com")
    assert older != newer
    first, other = (newer, older) if used == "newer" else (older, newer)
    assert (await reset(anonymous, first)).status_code == 204

    response = await reset(anonymous, other, THIRD_PASSWORD)

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_or_expired_token"}
    assert (await login(make_client(), password=NEW_PASSWORD)).status_code == 200
    assert (await login(make_client(), password=THIRD_PASSWORD)).status_code == 401


async def test_2_1_4_password_change_makes_reset_tokens_unusable(
    make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4 (M10): after a successful password change, an earlier reset mail cannot be used."""
    alice = make_client()
    await register(alice, "alice@example.com", "alice")
    token = await issue_reset_token(make_client(), outbox, "alice@example.com")
    assert (await change_password(alice, PASSWORD, NEW_PASSWORD)).status_code == 204

    response = await reset(make_client(), token, THIRD_PASSWORD)

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_or_expired_token"}
    assert (await login(make_client(), password=NEW_PASSWORD)).status_code == 200
    assert await me_status(alice) == 200


async def test_2_1_4_failed_password_change_keeps_reset_token(
    make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4 (M10): only a successful change kills reset tokens; a wrong current password keeps them."""
    alice = make_client()
    await register(alice, "alice@example.com", "alice")
    token = await issue_reset_token(make_client(), outbox, "alice@example.com")
    assert (await change_password(alice, WRONG_PASSWORD, "whatever-pass")).status_code == 400

    response = await reset(make_client(), token)

    assert response.status_code == 204
    assert (await login(make_client(), password=NEW_PASSWORD)).status_code == 200


async def test_2_1_4_token_issued_after_change_still_works(
    make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4 (M10): a reset mail requested after the password change is usable."""
    alice = make_client()
    await register(alice, "alice@example.com", "alice")
    assert (await change_password(alice, PASSWORD, NEW_PASSWORD)).status_code == 204
    token = await issue_reset_token(make_client(), outbox, "alice@example.com")

    assert (await reset(make_client(), token, THIRD_PASSWORD)).status_code == 204
    assert (await login(make_client(), password=THIRD_PASSWORD)).status_code == 200


async def test_2_1_4_reset_does_not_touch_other_users_tokens(
    make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4 (M10): alice's reset leaves bob's pending reset token usable."""
    await register(make_client(), "alice@example.com", "alice")
    await register(make_client(), "bob@example.com", "bob")
    anonymous = make_client()
    alice_token = await issue_reset_token(anonymous, outbox, "alice@example.com")
    bob_token = await issue_reset_token(anonymous, outbox, "bob@example.com")
    assert (await reset(anonymous, alice_token)).status_code == 204

    assert (await reset(anonymous, bob_token)).status_code == 204
    assert (await login(make_client(), email="bob@example.com", password=NEW_PASSWORD)).status_code == 200


# --- 3.2 per-user limits: messages and attachments -----------------------------------------------


async def _chatting_pair(make_client: ClientFactory) -> tuple[Person, Person, int]:
    """alice and bob: friends, and both members of a public room. Returns (alice, bob, room_id)."""
    alice, bob = await people(make_client, "alice", "bob")
    await befriend(alice, bob)
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    return alice, bob, room["id"]


async def _use_message_budget(alice: Person, bob: Person, room_id: int) -> None:
    """Spend alice's whole message budget on a mix of room/dialog messages and uploads."""
    for n in range(MESSAGE_LIMIT - 30):
        await send(alice, room_id, f"room {n}")
    for n in range(20):
        await dm(alice, bob, f"dm {n}")
    for n in range(5):
        expect(await upload(alice, room_upload_url(room_id), filename=f"r{n}.txt"), 201)
    for n in range(5):
        expect(await upload(alice, dm_upload_url(bob.id), filename=f"d{n}.txt"), 201)


@pytest.mark.parametrize("kind", ["room_message", "dialog_message", "room_upload", "dialog_upload"])
async def test_3_2_messages_and_uploads_share_a_limit_of_120_per_minute(
    make_client: ClientFactory, kind: str
) -> None:
    """3.2 (M10): 120 sends per 60 s per user, rooms and dialogs, text and attachments together.

    After 120 mixed sends, the next send of any kind -> 429 with Retry-After, and nothing is stored.
    """
    alice, bob, room_id = await _chatting_pair(make_client)
    await _use_message_budget(alice, bob, room_id)
    room_before = await newest_room_message_id(bob, room_id)
    dm_before = await newest_dm_id(bob, alice.id)

    if kind == "room_message":
        response = await post_message(alice, room_id, "one too many")
    elif kind == "dialog_message":
        response = await post_dm(alice, bob.id, "one too many")
    elif kind == "room_upload":
        response = await upload(alice, room_upload_url(room_id), filename="late.txt")
    else:
        response = await upload(alice, dm_upload_url(bob.id), filename="late.txt")

    assert_rate_limited(response, MINUTE)
    assert await newest_room_message_id(bob, room_id) == room_before
    assert await newest_dm_id(bob, alice.id) == dm_before


async def test_3_2_message_limit_is_per_user(make_client: ClientFactory) -> None:
    """3.2 (M10): alice hitting her message limit does not stop bob sending in the same room and dialog."""
    alice, bob, room_id = await _chatting_pair(make_client)
    await _use_message_budget(alice, bob, room_id)
    assert_rate_limited(await post_message(alice, room_id, "refused"), MINUTE)

    await send(bob, room_id, "bob still talks")
    await dm(bob, alice, "bob still writes")
    expect(await upload(bob, room_upload_url(room_id), filename="bob.txt"), 201)


async def test_3_2_message_limit_boundary_120th_is_accepted(make_client: ClientFactory) -> None:
    """3.2 (M10): exactly 120 sends in a minute are all accepted (the limit is not off by one)."""
    alice, _bob, room_id = await _chatting_pair(make_client)
    for n in range(MESSAGE_LIMIT - 1):
        await send(alice, room_id, f"m{n}")

    last = await post_message(alice, room_id, "the 120th")

    assert last.status_code == 201, last.text
    assert_rate_limited(await post_message(alice, room_id, "the 121st"), MINUTE)


async def test_3_2_invalid_messages_do_not_count(make_client: ClientFactory) -> None:
    """3.2 (M10): sends failing validation (422) and unauthenticated sends (401) do not use the budget."""
    alice, bob, room_id = await _chatting_pair(make_client)
    for _ in range(5):
        assert (await post_message(alice, room_id, "   ")).status_code == 422
        assert (await post_dm(alice, bob.id, "   ")).status_code == 422
    anonymous = make_client()
    for _ in range(3):
        response = await anonymous.post(f"/api/rooms/{room_id}/messages", json={"text": "hi"})
        assert response.status_code == 401

    for n in range(MESSAGE_LIMIT):
        response = await post_message(alice, room_id, f"m{n}")
        assert response.status_code == 201, f"send {n + 1}: {response.status_code} {response.text}"
    assert_rate_limited(await post_message(alice, room_id, "refused"), MINUTE)


# --- 3.2 per-user limits: rooms, friend requests, invitations ------------------------------------


async def test_3_2_room_creation_limited_to_10_per_minute(make_client: ClientFactory) -> None:
    """3.2 / 2.4.1 (M10): the 11th room creation in 60 s -> 429; failed (409) ones count, 422 ones do not."""
    (alice,) = await people(make_client, "alice")
    for _ in range(3):
        assert (await alice.http.post("/api/rooms", json={"name": "ab"})).status_code == 422
    for n in range(ROOM_LIMIT - 1):
        await create_room(alice, f"room-{n}")
    duplicate = await alice.http.post("/api/rooms", json={"name": "room-0"})
    assert duplicate.status_code == 409, duplicate.text

    response = await alice.http.post("/api/rooms", json={"name": "one-too-many"})

    assert_rate_limited(response, MINUTE)
    names = [room["name"] for room in await my_rooms(alice)]
    assert "one-too-many" not in names
    assert len(names) == ROOM_LIMIT - 1


async def test_3_2_room_creation_limit_is_per_user(make_client: ClientFactory) -> None:
    """3.2 / 2.4.1 (M10): alice at her room limit does not stop bob creating a room."""
    alice, bob = await people(make_client, "alice", "bob")
    for n in range(ROOM_LIMIT):
        await create_room(alice, f"room-{n}")
    assert_rate_limited(await alice.http.post("/api/rooms", json={"name": "refused"}), MINUTE)

    room = await create_room(bob, "bobs-room")

    assert room["owner"] == bob.ref


async def test_3_2_friend_requests_limited_to_30_per_minute(make_client: ClientFactory) -> None:
    """3.2 / 2.3.2 (M10): the 31st friend request in 60 s -> 429 and no request is created; 422s do not count.

    Repeated requests to the same user (a no-op while pending) still count.
    """
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    for _ in range(3):
        assert (await send_request(alice, TOO_LONG_USERNAME)).status_code == 422
    for n in range(FRIEND_REQUEST_LIMIT):
        response = await send_request(alice, bob.username)
        assert response.status_code == 201, f"request {n + 1}: {response.text}"

    response = await send_request(alice, carol.username)

    assert_rate_limited(response, MINUTE)
    assert (await request_lists(carol))["incoming"] == []


async def test_3_2_friend_request_limit_is_per_user(make_client: ClientFactory) -> None:
    """3.2 / 2.3.2 (M10): alice at her friend-request limit does not stop carol sending one to alice."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    for _ in range(FRIEND_REQUEST_LIMIT):
        assert (await send_request(alice, bob.username)).status_code == 201
    assert_rate_limited(await send_request(alice, carol.username), MINUTE)

    response = await send_request(carol, alice.username)

    assert response.status_code == 201, response.text
    assert response.json() == {"status": "pending"}


async def test_3_2_invitations_limited_to_30_per_minute(make_client: ClientFactory) -> None:
    """3.2 / 2.4.9 (M10): the 31st invitation in 60 s -> 429 and nothing is created; 422s do not count."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "secret", visibility="private")
    for _ in range(3):
        assert (await invite(alice, room["id"], TOO_LONG_USERNAME)).status_code == 422
    for n in range(INVITATION_LIMIT):
        response = await invite(alice, room["id"], bob.username)
        assert response.status_code == 204, f"invitation {n + 1}: {response.text}"

    response = await invite(alice, room["id"], carol.username)

    assert_rate_limited(response, MINUTE)
    assert await invitation_list(carol) == []


async def test_3_2_invitation_limit_is_per_user(make_client: ClientFactory) -> None:
    """3.2 / 2.4.9 (M10): alice at her invitation limit does not stop dave, a member, inviting carol."""
    alice, bob, carol, dave = await people(make_client, "alice", "bob", "carol", "dave")
    room = await create_room(alice, "secret", visibility="private")
    expect(await invite(alice, room["id"], dave.username), 204)
    await joined(dave, room["id"])
    for _ in range(INVITATION_LIMIT - 1):
        expect(await invite(alice, room["id"], bob.username), 204)
    assert_rate_limited(await invite(alice, room["id"], carol.username), MINUTE)

    expect(await invite(dave, room["id"], carol.username), 204)

    invitations: list[Json] = await invitation_list(carol)
    assert [entry["room"]["id"] for entry in invitations] == [room["id"]]
    assert invitations[0]["invited_by"] == dave.ref


# --- 2.2.4 / 3.5 socket cap ----------------------------------------------------------------------


async def _open_many(
    stack: AsyncExitStack, app: FastAPI, browsers: list[httpx.AsyncClient], count: int
) -> list[AsyncWebSocketSession]:
    """Open `count` sockets, spread round-robin over `browsers`; each must be greeted with `ready`."""
    sockets: list[AsyncWebSocketSession] = []
    for n in range(count):
        ws = await stack.enter_async_context(open_ws(app, browsers[n % len(browsers)]))
        await read_ready(ws)
        sockets.append(ws)
    return sockets


async def test_2_2_4_fifty_first_socket_is_closed_with_4429(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4 / 3.5 (M10): 50 open sockets per user (over two browsers); the 51st -> closed at once with 4429.

    The 50 open sockets are not affected: each still answers ping with pong.
    """
    await register(client, "alice@example.com", "alice")
    other_browser = make_client()
    assert (await login(other_browser)).status_code == 200

    async with AsyncExitStack() as stack:
        sockets = await _open_many(stack, app, [client, other_browser], SOCKET_LIMIT)

        assert await handshake_close_code(app, client) == 4429
        assert await handshake_close_code(app, other_browser) == 4429

        for ws in sockets:
            await assert_alive(ws)


async def test_2_2_4_socket_cap_counts_open_sockets_only(app: FastAPI, client: httpx.AsyncClient) -> None:
    """2.2.4 (M10): after one of the 50 sockets closes, a new one is accepted again."""
    await register(client, "alice@example.com", "alice")

    async with AsyncExitStack() as stack:
        sockets = await _open_many(stack, app, [client], SOCKET_LIMIT)
        assert await handshake_close_code(app, client) == 4429

        await sockets[0].close()
        accepted = False
        for _ in range(10):  # the server notices the close asynchronously; retry like the client does
            if await opens_ready(app, client):
                accepted = True
                break
            await asyncio.sleep(0.1)

        assert accepted, "a socket was refused although only 49 were open"
        await assert_alive(sockets[-1])


async def test_2_2_4_socket_cap_is_per_user(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4 (M10): alice at 50 sockets does not stop bob from opening one."""
    await register(client, "alice@example.com", "alice")
    bob = make_client()
    await register(bob, "bob@example.com", "bob")

    async with AsyncExitStack() as stack:
        await _open_many(stack, app, [client], SOCKET_LIMIT)
        assert await handshake_close_code(app, client) == 4429

        async with open_ws(app, bob) as bob_ws:
            ready = await read_ready(bob_ws)
            assert ready["user_id"] != (await client.get("/api/auth/me")).json()["id"]
            await assert_alive(bob_ws)


# --- 2.2.4 / 3.5 session re-check of open sockets ------------------------------------------------


async def test_2_2_4_socket_of_expired_session_is_closed_4401(
    fast_recheck: bool, app: FastAPI, client: httpx.AsyncClient
) -> None:
    """2.2.4 (M10): a session unused for 31 days expires; its open socket is closed with 4401 (re-check)."""
    assert fast_recheck, "test hook app.api.ws.SESSION_RECHECK_SECONDS is missing"
    await register(client, "alice@example.com", "alice")
    session_id = await current_session_id(client)

    async with open_ws(app, client) as ws:
        await read_ready(ws)
        await age_session(session_id, days=31)

        await expect_close(ws, 4401, within=CLOSE_WITHIN)


async def test_2_2_4_socket_of_deleted_session_is_closed_4401(
    fast_recheck: bool, app: FastAPI, client: httpx.AsyncClient
) -> None:
    """2.2.4 (M10): a session deleted other than through the API: its open socket is closed with 4401."""
    assert fast_recheck, "test hook app.api.ws.SESSION_RECHECK_SECONDS is missing"
    await register(client, "alice@example.com", "alice")
    session_id = await current_session_id(client)

    async with open_ws(app, client) as ws:
        await read_ready(ws)
        await delete_session_row(session_id)

        await expect_close(ws, 4401, within=CLOSE_WITHIN)


async def test_2_2_4_recheck_closes_only_the_ended_session(
    fast_recheck: bool, app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4 (M10): when one of alice's sessions expires, her other session's socket and bob's stay open."""
    assert fast_recheck, "test hook app.api.ws.SESSION_RECHECK_SECONDS is missing"
    await register(client, "alice@example.com", "alice")
    other_browser = make_client()
    assert (await login(other_browser)).status_code == 200
    bob = make_client()
    await register(bob, "bob@example.com", "bob")
    expired_id = await current_session_id(client)

    async with (
        open_ws(app, client) as expiring,
        open_ws(app, other_browser) as staying,
        open_ws(app, bob) as bob_ws,
    ):
        for ws in (expiring, staying, bob_ws):
            await read_ready(ws)
        await age_session(expired_id, days=31)

        await expect_close(expiring, 4401, within=CLOSE_WITHIN)
        await assert_alive(staying)
        await assert_alive(bob_ws)
        assert await me_status(other_browser) == 200


async def test_3_5_socket_of_session_used_29_days_ago_stays_open(
    fast_recheck: bool, app: FastAPI, client: httpx.AsyncClient
) -> None:
    """3.5 (M10): no inactivity logout under 30 days: the re-check keeps a 29-day-old session's socket."""
    assert fast_recheck, "test hook app.api.ws.SESSION_RECHECK_SECONDS is missing"
    await register(client, "alice@example.com", "alice")
    session_id = await current_session_id(client)

    async with open_ws(app, client) as ws:
        await read_ready(ws)
        await age_session(session_id, days=29)

        try:
            frame: Any = await ws.receive_json(timeout=CLOSE_WITHIN)
        except TimeoutError:
            frame = None
        except WebSocketDisconnect as closed:
            pytest.fail(f"socket of a valid session was closed with {closed.code}")
        assert frame is None or isinstance(frame, dict)
        await assert_alive(ws)
    assert await me_status(client) == 200


# --- API documentation ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/docs", "/api/openapi.json"])
async def test_m10_api_docs_are_off_by_default(client: httpx.AsyncClient, path: str) -> None:
    """M10 hardening: the generated OpenAPI pages answer 404 unless API_DOCS=true."""
    response = await client.get(path)

    assert response.status_code == 404


@pytest.fixture
def api_docs_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """API_DOCS=true for an app created after this fixture; the settings cache is cleared around it."""
    from app.config import get_settings

    monkeypatch.setenv("API_DOCS", "true")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("API_DOCS")
    get_settings.cache_clear()


@pytest.mark.parametrize("path", ["/api/docs", "/api/openapi.json"])
async def test_m10_api_docs_can_be_turned_on(api_docs_on: None, app: FastAPI, path: str) -> None:
    """M10 hardening: with API_DOCS=true the OpenAPI pages are served."""
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.get(path)

    assert response.status_code == 200


async def test_2_1_3_login_email_is_bounded(client_at: IpClientFactory) -> None:
    """Review of PR #22: the email is a rate-limit key kept in memory, so an oversized one is a 422."""
    response = await client_at("10.0.4.1").post(
        "/api/auth/login", json={"email": "a" * 400 + "@example.com", "password": PASSWORD}
    )
    assert response.status_code == 422


def test_rate_limiter_prunes_each_key_by_its_own_window() -> None:
    """Review of PR #22: pruning triggered by a 60 s rule must not reset a 15-minute counter early."""
    from app.ratelimit import RateLimiter

    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    for _ in range(3):
        assert limiter.hit("long", 3, 900) is None
    now[0] = 120.0
    for n in range(50_001):  # enough keys to trigger pruning, all on a 60 s window
        limiter.hit(f"short:{n}", 10, 60)
    assert limiter.hit("long", 3, 900) is not None, "the 15-minute counter was pruned too early"
