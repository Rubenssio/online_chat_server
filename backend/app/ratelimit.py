"""In-memory fixed-window rate limits for auth endpoints (one backend process, ADR 0004)."""

import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from fastapi import HTTPException, Request, status


@dataclass
class RateLimiter:
    # key -> (window start, count)
    _windows: dict[str, tuple[float, int]] = field(default_factory=dict[str, tuple[float, int]])
    clock: Callable[[], float] = time.monotonic

    def hit(self, key: str, limit: int, window_seconds: float) -> float | None:
        """Count one request. Returns seconds to wait if the limit is exceeded, else None."""
        now = self.clock()
        start, count = self._windows.get(key, (now, 0))
        if now - start >= window_seconds:
            start, count = now, 0
        count += 1
        self._windows[key] = (start, count)
        if len(self._windows) > 50_000:
            self._prune(now, window_seconds)
        if count > limit:
            return start + window_seconds - now
        return None

    def _prune(self, now: float, window_seconds: float) -> None:
        stale = [k for k, (start, _) in self._windows.items() if now - start >= window_seconds]
        for k in stale:
            del self._windows[k]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def rate_limit(name: str, limit: int, window_seconds: float) -> Callable[[Request], Awaitable[None]]:
    """FastAPI dependency: limit requests per client IP for one endpoint."""

    async def dependency(request: Request) -> None:
        limiter: RateLimiter = request.app.state.rate_limiter
        wait = limiter.hit(f"{name}:{client_ip(request)}", limit, window_seconds)
        if wait is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="rate_limited",
                headers={"Retry-After": str(max(1, math.ceil(wait)))},
            )

    return dependency
