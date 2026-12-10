"""The WebSocket endpoint `/ws` (contract: docs/api.md, section M02).

Handshake checks Origin, then the session cookie; then the socket is registered with the realtime hub
(`app.state.realtime`) and two tasks run: a reader for client frames and the connection's writer.
"""

import asyncio
import json
import logging
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket
from sqlalchemy import select

from app.auth import COOKIE_NAME, resolve_session
from app.config import get_settings
from app.db import get_sessionmaker
from app.models import UserSession
from app.realtime import (
    CLOSE_FORBIDDEN_ORIGIN,
    CLOSE_NOT_AUTHENTICATED,
    CLOSE_TOO_BIG,
    Connection,
    Realtime,
)

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_FRAME_BYTES = 64 * 1024


def origin_allowed(origin: str | None, host: str | None, public_url: str) -> bool:
    """Cross-site WebSocket hijacking defence: browsers always send Origin and CORS does not apply.

    No Origin: not a browser, nothing to hijack. Otherwise the page must come from this host (same host
    and port as the Host header) or from the configured public URL.
    """
    if origin is None:
        return True
    parsed = urlsplit(origin)
    netloc = parsed.netloc.lower()
    if host and netloc == host.lower():
        return True
    public = urlsplit(public_url)
    return bool(netloc) and (parsed.scheme.lower(), netloc) == (public.scheme.lower(), public.netloc.lower())


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    # Accept first so the client can read the close code (a rejected handshake is just an HTTP 403).
    await websocket.accept()
    if not origin_allowed(
        websocket.headers.get("origin"), websocket.headers.get("host"), get_settings().public_url
    ):
        await websocket.close(CLOSE_FORBIDDEN_ORIGIN)
        return
    # A short-lived DB session, not the `get_session` dependency: that would live as long as the socket.
    async with get_sessionmaker()() as db:
        resolved = await resolve_session(db, websocket.cookies.get(COOKIE_NAME))
    if resolved is None:
        await websocket.close(CLOSE_NOT_AUTHENTICATED)
        return
    auth, _ = resolved

    hub: Realtime = websocket.app.state.realtime
    conn = hub.connect(websocket, auth.user.id, auth.session.id)
    writer = asyncio.create_task(conn.run_writer())
    conn.writer = writer
    reader = asyncio.create_task(_read_frames(websocket, hub, conn))
    try:
        # A sign-out committed between the lookup above and `connect` did not see this socket in the hub.
        # Checking again after registering closes that gap: a later sign-out finds the socket in the hub.
        # Inside `try`, so a failing query still unregisters the socket.
        async with get_sessionmaker()() as db:
            still_valid = await db.scalar(select(UserSession.id).where(UserSession.id == auth.session.id))
        if still_valid is None:
            conn.close(CLOSE_NOT_AUTHENTICATED)
        # The reader ends when the client leaves; the writer ends when the server closes the socket.
        await asyncio.wait({reader, writer}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        hub.disconnect(conn)
        reader.cancel()
        if not writer.done():
            conn.close(1000)
            await asyncio.wait({writer}, timeout=2)
            writer.cancel()


async def _read_frames(websocket: WebSocket, hub: Realtime, conn: Connection) -> None:
    try:
        await _read_loop(websocket, hub, conn)
    except Exception:
        # Frame contents are not logged: later milestones carry messages over this socket.
        logger.exception("WebSocket reader failed (user %s)", conn.user_id)
        conn.close(1011)


async def _read_loop(websocket: WebSocket, hub: Realtime, conn: Connection) -> None:
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return
        text: str | None = message.get("text")
        raw: bytes | None = message.get("bytes")
        size = len(text.encode()) if text is not None else len(raw or b"")
        if size > MAX_FRAME_BYTES:
            conn.close(CLOSE_TOO_BIG)
            return
        frame_type = _frame_type(text)
        if frame_type == "activity":
            hub.activity(conn)
        elif frame_type == "ping":
            conn.send({"type": "pong"})
        else:
            conn.send({"type": "error", "detail": "bad_message"})


def _frame_type(text: str | None) -> str | None:
    if text is None:
        return None
    try:
        frame: object = json.loads(text)
    except ValueError:
        return None
    if not isinstance(frame, dict):
        return None
    value: object = frame.get("type")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return value if isinstance(value, str) else None
