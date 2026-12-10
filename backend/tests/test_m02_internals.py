"""Unit tests for M02 internals that the WebSocket acceptance tests cannot reach directly."""

import asyncio
from typing import Any, cast

import pytest
from starlette.websockets import WebSocket

from app.api.ws import origin_allowed
from app.realtime import CLOSE_TOO_SLOW, OUTBOX_LIMIT, Connection, Realtime

PUBLIC = "http://localhost:3080"


@pytest.mark.parametrize(
    ("origin", "host", "allowed"),
    [
        (None, "chat.example", True),  # not a browser
        ("http://localhost:3080", "localhost:3080", True),  # same host and port
        ("http://LOCALHOST:3080", "localhost:3080", True),
        ("http://localhost:3080", "localhost", True),  # nginx without the port: PUBLIC_URL still matches
        ("http://localhost:9999", "localhost", False),
        ("https://evil.example", "localhost:3080", False),
        ("http://localhost:3080.evil.example", "localhost:3080.evil", False),
        ("null", "localhost:3080", False),  # sandboxed iframes, file:// pages
        ("https://localhost:3080", "other:1", False),  # scheme differs from PUBLIC_URL
    ],
)
def test_csrf_websocket_origin_rule(origin: str | None, host: str, allowed: bool) -> None:
    assert origin_allowed(origin, host, PUBLIC) is allowed


class _RecordingSocket:
    """Stands in for a Starlette WebSocket that never drains (a stuck client)."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.closed_with: int | None = None

    async def send_json(self, data: dict[str, Any]) -> None:
        self.sent.append(data)

    async def close(self, code: int = 1000) -> None:
        self.closed_with = code


async def test_3_2_a_client_that_stops_reading_is_disconnected_not_waited_for() -> None:
    socket = _RecordingSocket()
    conn = Connection(cast(WebSocket, socket), user_id=1, session_id=1, now=0.0)
    for i in range(OUTBOX_LIMIT + 1):  # no writer running: nothing drains the queue
        conn.send({"n": i})
    assert conn.closing
    await asyncio.wait_for(conn.run_writer(), timeout=1)
    assert socket.closed_with == CLOSE_TOO_SLOW
    assert socket.sent == []  # queued frames are dropped once closing


async def test_2_2_2_afk_timer_fires_without_any_client_traffic() -> None:
    hub = Realtime(afk_seconds=0.05)
    socket = _RecordingSocket()
    conn = hub.connect(cast(WebSocket, socket), user_id=7, session_id=1)
    assert hub.status_of(7) == "online"
    await asyncio.sleep(0.15)
    assert hub.status_of(7) == "afk"
    hub.activity(conn)
    assert hub.status_of(7) == "online"
    hub.disconnect(conn)
    hub.disconnect(conn)  # idempotent
    assert hub.status_of(7) == "offline"
