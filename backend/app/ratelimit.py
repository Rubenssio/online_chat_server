"""In-memory fixed-window rate limits (one backend process, ADR 0004): per IP, per account, per user."""

import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status


@dataclass
class RateLimiter:
    # key -> (window start, count, window length); each key keeps its own rule's window for pruning.
    _windows: dict[str, tuple[float, int, float]] = field(default_factory=dict[str, tuple[float, int, float]])
    clock: Callable[[], float] = time.monotonic

    def hit(self, key: str, limit: int, window_seconds: float) -> float | None:
        """Count one request. Returns seconds to wait if the limit is exceeded, else None."""
        now = self.clock()
        start, count, _ = self._windows.get(key, (now, 0, window_seconds))
        if now - start >= window_seconds:
            start, count = now, 0
        count += 1
        self._windows[key] = (start, count, window_seconds)
        if len(self._windows) > 50_000:
            self._prune(now)
        if count > limit:
            return start + window_seconds - now
        return None

    def blocked(self, key: str, limit: int, window_seconds: float) -> float | None:
        """Like `hit`, but does not count: seconds to wait if `key` is already over the limit, else None."""
        now = self.clock()
        start, count, _ = self._windows.get(key, (now, 0, window_seconds))
        if now - start >= window_seconds or count < limit:
            return None
        return start + window_seconds - now

    def _prune(self, now: float) -> None:
        stale = [k for k, (start, _, window) in self._windows.items() if now - start >= window]
        for k in stale:
            del self._windows[k]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _refused(wait: float) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="rate_limited",
        headers={"Retry-After": str(max(1, math.ceil(wait)))},
    )


def rate_limit(name: str, limit: int, window_seconds: float) -> Callable[[Request], Awaitable[None]]:
    """FastAPI dependency: limit requests per client IP for one endpoint."""

    async def dependency(request: Request) -> None:
        limiter: RateLimiter = request.app.state.rate_limiter
        wait = limiter.hit(f"{name}:{client_ip(request)}", limit, window_seconds)
        if wait is not None:
            raise _refused(wait)

    return dependency


@dataclass(frozen=True)
class Limit:
    name: str
    limit: int
    window_seconds: float


# Per account and per user (docs/api.md, M10). Generous for people, a brake for scripts.
LOGIN_PER_EMAIL = Limit("login_email", 20, 15 * 60)
# Jabber sign-in checks from Prosody, per lowercased username (S01).
XMPP_LOGIN = Limit("xmpp_login", 20, 15 * 60)
# Failed Jabber sign-ins per client IP. Only failures count: many users behind one address (or the federation
# load check) sign in fine, while guessing across usernames from one host is slowed down.
XMPP_FAILURES_PER_IP = Limit("xmpp_fail_ip", 20, 5 * 60)
# Messages and attachments, rooms and dialogs together.
SEND = Limit("send", 120, 60)
CREATE_ROOM = Limit("create_room", 10, 60)
FRIEND_REQUEST = Limit("friend_request", 30, 60)
INVITE = Limit("invite", 30, 60)


def get_limiter(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


Limiter = Annotated[RateLimiter, Depends(get_limiter)]


def refuse_if_blocked(limiter: RateLimiter, rule: Limit, key: str | int) -> None:
    """Raise 429 when `key` is already over `rule`, without counting this request (see `count`)."""
    wait = limiter.blocked(f"{rule.name}:{key}", rule.limit, rule.window_seconds)
    if wait is not None:
        raise _refused(wait)


def count(limiter: RateLimiter, rule: Limit, key: str | int) -> None:
    """Count one event (for example a failure) for `key` under `rule`, without refusing anything."""
    limiter.hit(f"{rule.name}:{key}", rule.limit, rule.window_seconds)


def enforce(limiter: RateLimiter, rule: Limit, key: str | int) -> None:
    """Count one request for `key` under `rule`; raise 429 when over the limit.

    Call it at the top of the endpoint body, so requests that fail authentication or validation do not count.
    """
    wait = limiter.hit(f"{rule.name}:{key}", rule.limit, rule.window_seconds)
    if wait is not None:
        raise _refused(wait)
