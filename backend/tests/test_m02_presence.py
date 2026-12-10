"""M02 acceptance tests: WebSocket handshake, presence and session-end closes.

Requirements: 2.2.1 presence states, 2.2.2 AFK rule, 2.2.3 multi-tab, 2.7.2 and 3.2 presence latency
(below 2 s), 2.2.4 / 2.1.3 ending a session closes only that session's sockets.
Contract: docs/api.md, "M02 Realtime and presence (WebSocket)".

Conventions here:
- One browser = one HTTP client (`client` or `make_client()`); one tab = one `open_ws(...)`.
- Tabs are nested `async with` blocks, which must exit in reverse order. To close a tab in the middle of
  a test, call `await ws.close()` (the server sees a normal disconnect).
- Test hook, not public contract: `app.state.realtime.afk_seconds` shortens the AFK limit, so AFK tests
  run in about a second instead of a minute.
"""

import asyncio
import os
import time
from collections.abc import Callable
from email.message import EmailMessage
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from httpx_ws import AsyncWebSocketSession, WebSocketDisconnect

from tests.helpers import COOKIE_NAME, PASSWORD, login, open_ws, register, session_token
from tests.test_m01_password import issue_reset_token, reset

ClientFactory = Callable[[], httpx.AsyncClient]
Frame = dict[str, Any]
Predicate = Callable[[Frame], bool]

LATENCY = 2.0  # 3.2: status updates propagate in under 2 seconds
AFK_TICK = 1.0  # contract: the change to afk is sent within 1 s after the limit is crossed
FAST_AFK = 0.5  # AFK limit used by the fast AFK tests
QUIET = 0.5  # how long "no frame arrives" is observed
FOREIGN_ORIGIN = "http://evil.example"


# --- helpers -------------------------------------------------------------------------------------


def set_afk_seconds(app: FastAPI, seconds: float) -> None:
    """Test hook: shorten the AFK limit for this test's app. Call before opening sockets."""
    app.state.realtime.afk_seconds = seconds


async def next_frame(ws: AsyncWebSocketSession, within: float = LATENCY) -> Frame:
    frame = await ws.receive_json(timeout=within)
    assert isinstance(frame, dict), f"frame is not a JSON object: {frame!r}"
    return frame  # pyright: ignore[reportUnknownVariableType]  # JSON object, keys are str


async def wait_for(
    ws: AsyncWebSocketSession, predicate: Predicate, within: float = LATENCY, what: str = "frame"
) -> Frame:
    """Skip frames until one matches; fail if none matches within `within` seconds."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + within
    seen: list[Frame] = []
    async with asyncio.timeout(within + 1):
        while (remaining := deadline - loop.time()) > 0:
            try:
                frame = await next_frame(ws, within=remaining)
            except TimeoutError:
                break
            if predicate(frame):
                return frame
            seen.append(frame)
    raise AssertionError(f"no {what} within {within} s; other frames: {seen}")


async def collect(ws: AsyncWebSocketSession, duration: float) -> list[Frame]:
    """All frames that arrive within `duration` seconds."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + duration
    frames: list[Frame] = []
    async with asyncio.timeout(duration + 1):
        while (remaining := deadline - loop.time()) > 0:
            try:
                frames.append(await next_frame(ws, within=remaining))
            except TimeoutError:
                break
    return frames


def presence(user_id: int, status: str | None = None) -> Predicate:
    """Matches a presence frame about `user_id` (with `status`, if given)."""

    def match(frame: Frame) -> bool:
        return (
            frame.get("type") == "presence"
            and frame.get("user_id") == user_id
            and (status is None or frame.get("status") == status)
        )

    return match


async def wait_presence(
    ws: AsyncWebSocketSession, user_id: int, status: str, within: float = LATENCY
) -> Frame:
    frame = await wait_for(ws, presence(user_id, status), within, f"presence {status} for user {user_id}")
    assert set(frame) >= {"type", "user_id", "status"}
    return frame


async def assert_no_presence(
    ws: AsyncWebSocketSession, user_id: int, duration: float = QUIET, status: str | None = None
) -> None:
    frames = await collect(ws, duration)
    unexpected = [f for f in frames if presence(user_id, status)(f)]
    assert not unexpected, f"unexpected presence frames for user {user_id}: {unexpected}"


async def read_ready(ws: AsyncWebSocketSession) -> Frame:
    frame = await next_frame(ws)
    assert frame.get("type") == "ready", f"first frame must be ready, got {frame}"
    return frame


def statuses(ready: Frame) -> dict[int, str]:
    """user_id -> status from a ready frame's presence list."""
    entries: list[dict[str, Any]] = ready["presence"]
    return {entry["user_id"]: entry["status"] for entry in entries}


async def assert_alive(ws: AsyncWebSocketSession) -> None:
    """The socket is open and answers ping with pong (other frames in between are skipped)."""
    await ws.send_json({"type": "ping"})
    await wait_for(ws, lambda f: f.get("type") == "pong", what="pong")


async def expect_close(ws: AsyncWebSocketSession, code: int, within: float = 1.0) -> None:
    """The server closes this socket with `code` within `within` s (frames before the close are skipped)."""
    seen: list[Frame] = []
    try:
        async with asyncio.timeout(within + 1):
            while True:
                seen.append(await next_frame(ws, within=within))
    except WebSocketDisconnect as closed:
        assert closed.code == code, f"closed with {closed.code}, expected {code}"
        return
    except TimeoutError:
        pass
    raise AssertionError(f"socket not closed within {within} s; frames: {seen}")


def _disconnect_in(error: BaseException) -> WebSocketDisconnect | None:
    """The WebSocketDisconnect in `error`, which may be wrapped in (nested) exception groups."""
    if isinstance(error, WebSocketDisconnect):
        return error
    if isinstance(error, BaseExceptionGroup):
        found, _ = cast(BaseExceptionGroup[BaseException], error).split(WebSocketDisconnect)
        while found is not None:
            first = found.exceptions[0]
            if isinstance(first, WebSocketDisconnect):
                return first
            found = first
    return None


async def handshake_close_code(
    app: FastAPI, client: httpx.AsyncClient, headers: dict[str, str] | None = None
) -> int:
    """Open a socket that the server must refuse: accept, send nothing, close at once. Returns the code."""
    frames: list[Frame] = []
    try:
        async with open_ws(app, client, headers=headers) as ws:
            try:
                while True:
                    frames.append(await next_frame(ws, within=LATENCY))
            except WebSocketDisconnect as closed:
                assert frames == [], f"server must send nothing before the close, sent {frames}"
                return closed.code
            except TimeoutError:
                pytest.fail(f"server neither closed the socket nor stopped sending; frames: {frames}")
    except Exception as error:
        refused = _disconnect_in(error)
        if refused is None:
            raise
        pytest.fail(
            f"server closed the handshake before accepting (code {refused.code}); "
            "contract: accept, then close, so the browser sees the code"
        )


async def two_users(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> tuple[int, httpx.AsyncClient, int]:
    """alice signed in on `client`, bob on a new browser. Returns (alice_id, bob_browser, bob_id)."""
    alice = await register(client, "alice@example.com", "alice")
    bob_browser = make_client()
    bob = await register(bob_browser, "bob@example.com", "bob")
    return alice["id"], bob_browser, bob["id"]


async def list_sessions(http: httpx.AsyncClient) -> list[dict[str, Any]]:
    response = await http.get("/api/sessions")
    assert response.status_code == 200, response.text
    sessions: list[dict[str, Any]] = response.json()
    return sessions


# --- handshake: auth and origin ------------------------------------------------------------------


async def test_2_2_4_handshake_without_cookie_closes_4401(app: FastAPI, client: httpx.AsyncClient) -> None:
    """2.2.4: a socket needs a valid session; no cookie -> accepted, then closed with 4401."""
    assert await handshake_close_code(app, client) == 4401


async def test_2_2_4_handshake_with_unknown_cookie_closes_4401(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    """2.2.4: an unknown session token is refused with 4401."""
    client.cookies.set(COOKIE_NAME, "not-a-real-session-token")
    assert await handshake_close_code(app, client) == 4401


async def test_2_1_3_handshake_with_signed_out_session_closes_4401(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3: the token of a signed-out session no longer opens sockets."""
    await register(client)
    old_token = session_token(client)
    assert (await client.post("/api/auth/logout")).status_code == 204

    replay = make_client()
    replay.cookies.set(COOKIE_NAME, old_token)
    assert await handshake_close_code(app, replay) == 4401


async def test_ws_origin_foreign_closes_4403(app: FastAPI, client: httpx.AsyncClient) -> None:
    """Origin rule (cross-site WebSocket hijacking): a foreign Origin is refused with 4403 even when
    the cookie is valid."""
    await register(client)
    assert await handshake_close_code(app, client, headers={"Origin": FOREIGN_ORIGIN}) == 4403


@pytest.mark.parametrize(
    "origin",
    [
        "http://test:8080",  # same host name, different port
        "http://test.evil.example",  # host name only starts with ours
        "null",  # sandboxed iframes and file:// pages
    ],
)
async def test_ws_origin_near_misses_close_4403(app: FastAPI, client: httpx.AsyncClient, origin: str) -> None:
    """Origin rule boundary: host and port must both equal the request's Host (`test`)."""
    await register(client)
    assert await handshake_close_code(app, client, headers={"Origin": origin}) == 4403


async def test_ws_origin_checked_before_auth(app: FastAPI, client: httpx.AsyncClient) -> None:
    """Contract: the origin is checked first, so a foreign origin without a cookie gets 4403, not 4401."""
    assert await handshake_close_code(app, client, headers={"Origin": FOREIGN_ORIGIN}) == 4403


@pytest.mark.parametrize(
    "headers",
    [
        None,  # no Origin header (non-browser client)
        {"Origin": "http://test"},  # same host and port as the Host header
        {"Origin": os.environ.get("PUBLIC_URL", "http://localhost:3080").rstrip("/")},  # PUBLIC_URL
    ],
    ids=["no-origin", "same-host", "public-url"],
)
async def test_ws_origin_allowed(
    app: FastAPI, client: httpx.AsyncClient, headers: dict[str, str] | None
) -> None:
    """Origin rule: no Origin, the request's own host, or PUBLIC_URL's origin are accepted."""
    user = await register(client)
    async with open_ws(app, client, headers=headers) as ws:
        ready = await read_ready(ws)
        assert ready["user_id"] == user["id"]


# --- frames: ready, ping, bad_message, size -----------------------------------------------------


async def test_2_2_1_ready_frame_lists_non_offline_users(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.1: `ready` names the signed-in user and lists everyone not offline, the user included.
    Users without an open socket are offline and not listed."""
    alice_id, bob_browser, bob_id = await two_users(client, make_client)
    carol = await register(make_client(), "carol@example.com", "carol")  # never connects: offline

    async with open_ws(app, client) as alice_ws:
        ready = await read_ready(alice_ws)
        assert ready["user_id"] == alice_id
        assert statuses(ready) == {alice_id: "online"}

        async with open_ws(app, bob_browser) as bob_ws:
            ready = await read_ready(bob_ws)
            assert ready["user_id"] == bob_id
            assert statuses(ready) == {alice_id: "online", bob_id: "online"}
            assert carol["id"] not in statuses(ready)
            for entry in ready["presence"]:
                assert set(entry) >= {"user_id", "status"}


async def test_2_2_1_ready_frame_shows_afk_users(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.1: an AFK user appears in a newcomer's `ready` with status afk."""
    set_afk_seconds(app, FAST_AFK)
    alice_id, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, bob_browser) as bob_ws:
        await read_ready(bob_ws)
        async with open_ws(app, client) as watcher:
            await read_ready(watcher)
            await wait_presence(watcher, bob_id, "afk", within=FAST_AFK + AFK_TICK + 0.5)
            await watcher.close()  # this tab is done; alice goes offline

            async with open_ws(app, client) as alice_ws:
                ready = await read_ready(alice_ws)
                assert statuses(ready) == {alice_id: "online", bob_id: "afk"}


async def test_ws_ping_pong(app: FastAPI, client: httpx.AsyncClient) -> None:
    """Contract: ping is answered with pong; unknown fields are ignored."""
    await register(client)
    async with open_ws(app, client) as ws:
        await read_ready(ws)
        await ws.send_json({"type": "ping"})
        assert await next_frame(ws) == {"type": "pong"}
        await ws.send_json({"type": "ping", "extra": [1, 2, 3]})
        assert await next_frame(ws) == {"type": "pong"}


@pytest.mark.parametrize(
    "text",
    ["not json", "[1, 2]", '"ping"', "42", '{"type": "nope"}', '{"kind": "ping"}', '{"type": 5}'],
    ids=["not-json", "array", "string", "number", "unknown-type", "no-type", "type-not-string"],
)
async def test_ws_bad_message_keeps_socket_open(app: FastAPI, client: httpx.AsyncClient, text: str) -> None:
    """Contract: anything that is not a known frame gets error bad_message; the socket stays open."""
    await register(client)
    async with open_ws(app, client) as ws:
        await read_ready(ws)
        await ws.send_text(text)
        assert await next_frame(ws) == {"type": "error", "detail": "bad_message"}
        await ws.send_json({"type": "ping"})
        assert await next_frame(ws) == {"type": "pong"}


async def test_ws_oversized_frame_closes_1009(app: FastAPI, client: httpx.AsyncClient) -> None:
    """Contract: a frame larger than 64 KiB closes the socket with 1009."""
    await register(client)
    async with open_ws(app, client) as ws:
        await read_ready(ws)
        await ws.send_text('{"type": "ping", "pad": "' + "x" * (65 * 1024) + '"}')
        await expect_close(ws, 1009)


# --- 2.2.1 online / offline, 2.7.2 and 3.2 latency -----------------------------------------------


async def test_2_2_1_and_3_2_online_on_connect_reaches_others_within_2s(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.1, 2.7.2, 3.2: a user opening the app is shown online to another user within 2 s.
    Presence is visible to every signed-in user (alice and bob share no room or friendship)."""
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        started = time.monotonic()
        async with open_ws(app, bob_browser) as bob_ws:
            frame = await wait_presence(alice_ws, bob_id, "online")
            assert time.monotonic() - started < LATENCY
            assert frame == {"type": "presence", "user_id": bob_id, "status": "online"}

            # The socket whose opening caused the change gets no presence frame about itself.
            await read_ready(bob_ws)
            await assert_no_presence(bob_ws, bob_id)


async def test_2_2_1_and_3_2_offline_on_last_close_within_2s(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.1, 2.7.2, 3.2: closing the only tab shows the user offline to others within 2 s."""
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as bob_ws:
            await read_ready(bob_ws)
            await wait_presence(alice_ws, bob_id, "online")
            started = time.monotonic()
            await bob_ws.close()
            await wait_presence(alice_ws, bob_id, "offline")
            assert time.monotonic() - started < LATENCY


async def test_2_2_1_no_frame_when_status_unchanged(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.1 / contract: presence frames are sent only on a change; activity while online sends none."""
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as bob_ws:
            await read_ready(bob_ws)
            await wait_presence(alice_ws, bob_id, "online")
            await bob_ws.send_json({"type": "activity"})
            await bob_ws.send_json({"type": "activity", "extra": True})
            await assert_no_presence(alice_ws, bob_id)
            await assert_no_presence(bob_ws, bob_id, duration=0.1)


# --- 2.2.3 multi-tab -----------------------------------------------------------------------------


async def test_2_2_3_second_tab_sends_no_presence_frame(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.3: opening a second tab while already online changes nothing, so nobody gets a frame."""
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as tab1:
            await read_ready(tab1)
            await wait_presence(alice_ws, bob_id, "online")
            async with open_ws(app, bob_browser) as tab2:
                ready = await read_ready(tab2)
                assert statuses(ready)[bob_id] == "online"
                await assert_no_presence(alice_ws, bob_id)
                await assert_no_presence(tab1, bob_id, duration=0.1)


async def test_2_2_3_closing_one_of_two_tabs_keeps_online(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.3: offline only when all tabs are closed; closing one of two tabs sends nothing."""
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as tab1, open_ws(app, bob_browser) as tab2:
            await read_ready(tab1)
            await read_ready(tab2)
            await wait_presence(alice_ws, bob_id, "online")

            await tab1.close()
            await assert_no_presence(alice_ws, bob_id)
            await assert_alive(tab2)

            await tab2.close()
            await wait_presence(alice_ws, bob_id, "offline")


async def test_2_2_3_tabs_in_two_browsers_count_together(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.3 / 3.5: tabs in two browsers (two sessions) of the same user keep them online together."""
    _, bob_browser, bob_id = await two_users(client, make_client)
    bob_other_browser = make_client()
    assert (await login(bob_other_browser, "bob@example.com", PASSWORD)).status_code == 200

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as tab_a, open_ws(app, bob_other_browser) as tab_b:
            await read_ready(tab_a)
            await read_ready(tab_b)
            await wait_presence(alice_ws, bob_id, "online")

            await tab_a.close()
            await assert_no_presence(alice_ws, bob_id)
            await tab_b.close()
            await wait_presence(alice_ws, bob_id, "offline")


# --- 2.2.2 AFK and 2.2.3 AFK across tabs ---------------------------------------------------------


async def test_2_2_2_idle_user_becomes_afk_after_limit_not_before(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.2: no interaction for more than the limit -> afk, sent within 1 s after the limit;
    never before the limit."""
    limit = 1.0
    set_afk_seconds(app, limit)
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        opened = time.monotonic()
        async with open_ws(app, bob_browser) as bob_ws:
            await read_ready(bob_ws)
            await wait_presence(alice_ws, bob_id, "online")
            early = await collect(alice_ws, opened + limit * 0.8 - time.monotonic())
            assert not [f for f in early if presence(bob_id, "afk")(f)], f"afk before the limit: {early}"

            await wait_presence(
                alice_ws, bob_id, "afk", within=opened + limit + AFK_TICK + 0.3 - time.monotonic()
            )
            assert time.monotonic() - opened >= limit


async def test_2_2_2_activity_keeps_user_online(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.2: a user who keeps interacting stays online past the limit; when they stop, they go afk."""
    set_afk_seconds(app, FAST_AFK)
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as bob_ws:
            await read_ready(bob_ws)
            await wait_presence(alice_ws, bob_id, "online")
            for _ in range(8):  # about 1.6 s, more than three times the limit
                await bob_ws.send_json({"type": "activity"})
                await assert_no_presence(alice_ws, bob_id, duration=0.2, status="afk")

            await wait_presence(alice_ws, bob_id, "afk", within=FAST_AFK + AFK_TICK + 0.5)


async def test_2_2_2_and_3_2_activity_from_afk_returns_online_within_2s(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.2, 2.7.2, 3.2: activity by an afk user makes them online at once (measured below 2 s)."""
    set_afk_seconds(app, FAST_AFK)
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as bob_ws:
            await read_ready(bob_ws)
            await wait_presence(alice_ws, bob_id, "afk", within=FAST_AFK + AFK_TICK + 0.5)

            started = time.monotonic()
            await bob_ws.send_json({"type": "activity"})
            await wait_presence(alice_ws, bob_id, "online")
            assert time.monotonic() - started < LATENCY


async def test_2_2_2_afk_user_closing_last_tab_goes_offline(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.1 / 2.2.2: afk -> offline when the last tab closes."""
    set_afk_seconds(app, FAST_AFK)
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as bob_ws:
            await read_ready(bob_ws)
            await wait_presence(alice_ws, bob_id, "afk", within=FAST_AFK + AFK_TICK + 0.5)
            await bob_ws.close()
            await wait_presence(alice_ws, bob_id, "offline")


async def test_2_2_3_afk_only_when_all_tabs_idle(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.3: activity in one tab keeps the user online while another tab is idle; afk once all are idle."""
    set_afk_seconds(app, FAST_AFK)
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as idle_tab, open_ws(app, bob_browser) as busy_tab:
            await read_ready(idle_tab)
            await read_ready(busy_tab)
            await wait_presence(alice_ws, bob_id, "online")
            for _ in range(8):  # about 1.6 s; idle_tab is idle well past the limit
                await busy_tab.send_json({"type": "activity"})
                await assert_no_presence(alice_ws, bob_id, duration=0.2, status="afk")

            await wait_presence(alice_ws, bob_id, "afk", within=FAST_AFK + AFK_TICK + 0.5)


async def test_2_2_3_activity_in_any_tab_returns_online_and_reaches_own_tabs(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.3: when all tabs are idle the user is afk; activity in one tab makes them online.
    Presence frames reach the user's own other tabs too."""
    set_afk_seconds(app, FAST_AFK)
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as tab1, open_ws(app, bob_browser) as tab2:
            await read_ready(tab1)
            await read_ready(tab2)
            await wait_presence(alice_ws, bob_id, "afk", within=FAST_AFK + AFK_TICK + 0.5)
            await wait_presence(tab1, bob_id, "afk")
            await wait_presence(tab2, bob_id, "afk")

            await tab1.send_json({"type": "activity"})
            await wait_presence(alice_ws, bob_id, "online")
            await wait_presence(tab2, bob_id, "online")


async def test_2_2_3_new_tab_of_afk_user_makes_them_online(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.3: opening a tab counts as activity. Others and the user's old tab get online; the new tab
    gets no presence frame, its ready already shows online."""
    set_afk_seconds(app, FAST_AFK)
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as old_tab:
            await read_ready(old_tab)
            await wait_presence(alice_ws, bob_id, "afk", within=FAST_AFK + AFK_TICK + 0.5)
            await wait_presence(old_tab, bob_id, "afk")

            async with open_ws(app, bob_browser) as new_tab:
                ready = await read_ready(new_tab)
                assert statuses(ready)[bob_id] == "online"
                await wait_presence(alice_ws, bob_id, "online")
                await wait_presence(old_tab, bob_id, "online")
                await assert_no_presence(new_tab, bob_id, duration=0.3)


# --- 2.2.4 / 2.1.3 session end closes that session's sockets -------------------------------------


async def test_2_1_3_logout_closes_only_that_sessions_sockets(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3, 2.2.4: sign-out closes every tab of this browser with 4401; another browser of the same
    user and other users stay connected, and the user stays online."""
    _, bob_browser, bob_id = await two_users(client, make_client)
    bob_other_browser = make_client()
    assert (await login(bob_other_browser, "bob@example.com", PASSWORD)).status_code == 200

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with (
            open_ws(app, bob_browser) as tab1,
            open_ws(app, bob_browser) as tab2,
            open_ws(app, bob_other_browser) as other_tab,
        ):
            for ws in (tab1, tab2, other_tab):
                await read_ready(ws)
            await wait_presence(alice_ws, bob_id, "online")

            assert (await bob_browser.post("/api/auth/logout")).status_code == 204
            await expect_close(tab1, 4401)
            await expect_close(tab2, 4401)

            await assert_alive(other_tab)
            await assert_alive(alice_ws)
            await assert_no_presence(alice_ws, bob_id)


async def test_2_1_3_logout_of_only_session_shows_offline(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3, 2.2.1: signing out the only session closes its socket and observers see offline."""
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as bob_ws:
            await read_ready(bob_ws)
            await wait_presence(alice_ws, bob_id, "online")

            assert (await bob_browser.post("/api/auth/logout")).status_code == 204
            await expect_close(bob_ws, 4401)
            await wait_presence(alice_ws, bob_id, "offline")


async def test_2_2_4_revoking_other_session_closes_its_sockets_only(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4: revoking a session on the sessions screen closes that session's sockets with 4401;
    the current session's sockets stay open."""
    await register(client)
    other_browser = make_client()
    assert (await login(other_browser)).status_code == 200
    other = [s for s in await list_sessions(client) if not s["current"]]
    assert len(other) == 1

    async with open_ws(app, client) as current_ws, open_ws(app, other_browser) as other_ws:
        await read_ready(current_ws)
        await read_ready(other_ws)

        assert (await client.delete(f"/api/sessions/{other[0]['id']}")).status_code == 204
        await expect_close(other_ws, 4401)
        await assert_alive(current_ws)


async def test_2_2_4_revoking_current_session_closes_own_sockets(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4: revoking the current session from the sessions screen closes this browser's sockets."""
    await register(client)
    other_browser = make_client()
    assert (await login(other_browser)).status_code == 200
    current = [s for s in await list_sessions(client) if s["current"]]

    async with open_ws(app, client) as current_ws, open_ws(app, other_browser) as other_ws:
        await read_ready(current_ws)
        await read_ready(other_ws)

        assert (await client.delete(f"/api/sessions/{current[0]['id']}")).status_code == 204
        await expect_close(current_ws, 4401)
        await assert_alive(other_ws)


async def test_2_1_4_password_reset_closes_all_sockets_of_user(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4, 2.2.4: a password reset ends all sessions of the user: all their sockets close with 4401,
    observers see them offline, other users' sockets stay open."""
    _, bob_browser, bob_id = await two_users(client, make_client)
    bob_other_browser = make_client()
    assert (await login(bob_other_browser, "bob@example.com", PASSWORD)).status_code == 200

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as tab_a, open_ws(app, bob_other_browser) as tab_b:
            await read_ready(tab_a)
            await read_ready(tab_b)
            await wait_presence(alice_ws, bob_id, "online")

            anonymous = make_client()
            token = await issue_reset_token(anonymous, outbox, "bob@example.com")
            assert (await reset(anonymous, token)).status_code == 204

            await expect_close(tab_a, 4401)
            await expect_close(tab_b, 4401)
            await wait_presence(alice_ws, bob_id, "offline")
            await assert_alive(alice_ws)


async def test_2_1_4_password_change_keeps_sockets_open(
    app: FastAPI, client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.4 (forbidden case for the close rule): changing the password keeps all sessions, so no socket
    closes and the user stays online."""
    _, bob_browser, bob_id = await two_users(client, make_client)

    async with open_ws(app, client) as alice_ws:
        await read_ready(alice_ws)
        async with open_ws(app, bob_browser) as bob_ws:
            await read_ready(bob_ws)
            await wait_presence(alice_ws, bob_id, "online")

            response = await bob_browser.post(
                "/api/auth/password/change",
                json={"current_password": PASSWORD, "new_password": "another-pass-1"},
            )
            assert response.status_code == 204
            await assert_alive(bob_ws)
            await assert_no_presence(alice_ws, bob_id)
