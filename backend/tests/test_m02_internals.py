"""Unit tests for M02 internals that the WebSocket acceptance tests cannot reach directly."""

import asyncio
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from httpx_ws import WebSocketDisconnect
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.websockets import WebSocket

from app.api.ws import origin_allowed
from app.db import get_sessionmaker
from app.models import UserSession
from app.realtime import CLOSE_TOO_SLOW, OUTBOX_LIMIT, Connection, Realtime
from tests.helpers import open_ws, register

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


async def test_2_2_4_socket_opened_while_its_session_ends_is_closed(
    app: FastAPI, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sign-out lands between the handshake's session lookup and registering the socket."""
    await register(client)
    hub: Realtime = app.state.realtime
    real_connect = hub.connect

    def connect_after_sign_out(websocket: WebSocket, user_id: int, session_id: int) -> Connection:
        async def sign_out() -> None:
            async with get_sessionmaker()() as db:
                await db.execute(delete(UserSession).where(UserSession.id == session_id))
                await db.commit()

        # The logout's own hub sweep already ran (it found nothing); only the database row is gone.
        sign_out_done.append(asyncio.ensure_future(sign_out()))
        return real_connect(websocket, user_id, session_id)

    sign_out_done: list[asyncio.Future[None]] = []
    monkeypatch.setattr(hub, "connect", connect_after_sign_out)
    original_scalar = AsyncSession.scalar

    async def scalar_after_sign_out(self: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        if sign_out_done:
            await asyncio.gather(*sign_out_done)
        return await original_scalar(self, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "scalar", scalar_after_sign_out)
    async with open_ws(app, client) as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(3):
                await ws.receive_json(timeout=2)
        assert closed.value.code == 4401
    assert hub.status_of(1) == "offline"
