"""Realtime hub: the open WebSockets and the presence derived from them (ADR 0004, docs/api.md M02).

One process holds everything in memory. Each socket is one browser tab. A tab is *active* if it opened or
reported user activity within `afk_seconds`; a user is online with any active tab, AFK with tabs that are
all idle, offline with none (requirements 2.2.1-2.2.3).

Every state change and every frame it causes happens synchronously (no `await` in between), so all
sockets see presence changes in the same order. Frames go into a bounded per-socket queue drained by a
writer task; a client too slow to keep up is disconnected instead of blocking everyone else.
"""

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterable
from typing import Any, Literal

from starlette.websockets import WebSocket

logger = logging.getLogger(__name__)

Status = Literal["online", "afk", "offline"]
Frame = dict[str, Any]

CLOSE_NOT_AUTHENTICATED = 4401
CLOSE_FORBIDDEN_ORIGIN = 4403
CLOSE_TOO_BIG = 1009
CLOSE_TOO_SLOW = 1008
CLOSE_TOO_MANY_SOCKETS = 4429
# Frames waiting for one socket. Presence alone produces a handful; overflowing means the client is stuck.
OUTBOX_LIMIT = 512
# Timers can fire a hair early; re-checking a moment later is cheaper than reasoning about float drift.
_TIMER_SLACK = 0.01


class Connection:
    """One open WebSocket (one browser tab)."""

    def __init__(self, websocket: WebSocket, user_id: int, session_id: int, now: float) -> None:
        self.websocket = websocket
        self.user_id = user_id
        self.session_id = session_id
        self.last_active = now
        self._outbox: asyncio.Queue[Frame | int] = asyncio.Queue(maxsize=OUTBOX_LIMIT)
        self._closing = False
        self.writer: asyncio.Task[None] | None = None

    @property
    def closing(self) -> bool:
        return self._closing

    def send(self, frame: Frame) -> None:
        """Queue a frame without waiting. A full queue disconnects the slow client."""
        if self._closing:
            return
        try:
            self._outbox.put_nowait(frame)
        except asyncio.QueueFull:
            logger.warning("closing a WebSocket that stopped reading (user %s)", self.user_id)
            self.close(CLOSE_TOO_SLOW)

    def close(self, code: int) -> None:
        """Ask the writer to close the socket after nothing else (queued frames are dropped)."""
        if self._closing:
            return
        self._closing = True
        while not self._outbox.empty():
            self._outbox.get_nowait()
        self._outbox.put_nowait(code)

    async def run_writer(self) -> None:
        """Send queued frames until a close code comes, or the client is gone."""
        try:
            while True:
                item = await self._outbox.get()
                if isinstance(item, int):
                    with contextlib.suppress(Exception):
                        await self.websocket.close(item)
                    return
                await self.websocket.send_json(item)
        except Exception:  # the client went away mid-send; the reader notices that too
            return


class Realtime:
    """Registry of open sockets and per-user presence."""

    def __init__(self, afk_seconds: float) -> None:
        # Public so tests can shorten it on a fresh app.
        self.afk_seconds = afk_seconds
        self._by_user: dict[int, set[Connection]] = {}
        # Only users who are not offline.
        self._status: dict[int, Status] = {}
        self._afk_timers: dict[int, asyncio.TimerHandle] = {}

    @staticmethod
    def _now() -> float:
        return asyncio.get_running_loop().time()

    def status_of(self, user_id: int) -> Status:
        return self._status.get(user_id, "offline")

    def socket_count(self, user_id: int) -> int:
        return len(self._by_user.get(user_id, ()))

    def connect(self, websocket: WebSocket, user_id: int, session_id: int) -> Connection:
        """Register a new tab and queue its `ready` frame. The caller starts `run_writer`."""
        conn = Connection(websocket, user_id, session_id, self._now())
        self._by_user.setdefault(user_id, set()).add(conn)
        # Others hear about the change; this socket learns the state from `ready` instead.
        self._update(user_id, skip=conn)
        conn.send(
            {
                "type": "ready",
                "user_id": user_id,
                "presence": [{"user_id": uid, "status": status} for uid, status in self._status.items()],
            }
        )
        return conn

    def disconnect(self, conn: Connection) -> None:
        """Forget a tab. Safe to call more than once."""
        conns = self._by_user.get(conn.user_id)
        if conns is None or conn not in conns:
            return
        conns.discard(conn)
        if not conns:
            del self._by_user[conn.user_id]
        self._update(conn.user_id)

    def activity(self, conn: Connection) -> None:
        conn.last_active = self._now()
        self._update(conn.user_id)

    def notify(self, user_ids: Iterable[int], frame: Frame) -> None:
        """Queue `frame` on every open socket of these users (offline users simply miss it)."""
        for user_id in set(user_ids):
            for conn in list(self._by_user.get(user_id, ())):
                conn.send(frame)

    async def end_sessions(self, session_ids: set[int]) -> None:
        """Close (4401) every socket of these sessions, e.g. after sign-out or revocation."""
        await self._close_where(lambda c: c.session_id in session_ids)

    async def end_user(self, user_id: int) -> None:
        """Close (4401) every socket of this user, e.g. after a password reset ended all sessions."""
        await self._close_where(lambda c: c.user_id == user_id)

    async def _close_where(self, match: Callable[[Connection], bool]) -> None:
        targets = [c for conns in self._by_user.values() for c in conns if match(c)]
        for conn in targets:
            conn.close(CLOSE_NOT_AUTHENTICATED)
            self.disconnect(conn)
        writers = [c.writer for c in targets if c.writer is not None]
        if writers:
            # Let the close frames go out before the HTTP response that caused them.
            await asyncio.wait(writers, timeout=2)

    def _update(self, user_id: int, skip: Connection | None = None) -> None:
        """Recompute one user's status; broadcast it if it changed; arm the AFK timer."""
        timer = self._afk_timers.pop(user_id, None)
        if timer is not None:
            timer.cancel()
        conns = self._by_user.get(user_id)
        new: Status
        if not conns:
            new = "offline"
        else:
            now = self._now()
            latest = max(c.last_active for c in conns)
            idle_for = now - latest
            if idle_for < self.afk_seconds:
                new = "online"
                delay = self.afk_seconds - idle_for + _TIMER_SLACK
                self._afk_timers[user_id] = asyncio.get_running_loop().call_later(
                    delay, self._update, user_id
                )
            else:
                new = "afk"
        if new == self.status_of(user_id):
            return
        if new == "offline":
            del self._status[user_id]
        else:
            self._status[user_id] = new
        self._broadcast({"type": "presence", "user_id": user_id, "status": new}, skip=skip)

    def _broadcast(self, frame: Frame, skip: Connection | None = None) -> None:
        # Presence is visible to every signed-in user (docs/api.md). 300 users: a loop is fine.
        for conns in list(self._by_user.values()):
            for conn in list(conns):
                if conn is not skip:
                    conn.send(frame)
