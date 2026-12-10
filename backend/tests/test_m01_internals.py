"""M01 unit tests for internals the HTTP contract cannot reach easily: UA labels, rate-limit windows,
session expiry (2.2.4, 3.5) and password hashing (2.1.4)."""

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select, update

from app.auth import browser_label, hash_password, verify_password
from app.db import get_sessionmaker
from app.models import User, UserSession
from app.ratelimit import RateLimiter

CHROME_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
EDGE_WIN = CHROME_WIN + " Edg/131.0.0.0"
SAFARI_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.5 Safari/605.1.15"
)
FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"
CHROME_ANDROID = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36"
)


@pytest.mark.parametrize(
    ("ua", "label"),
    [
        (CHROME_WIN, "Chrome on Windows"),
        (EDGE_WIN, "Edge on Windows"),
        (SAFARI_MAC, "Safari on macOS"),
        (FIREFOX_LINUX, "Firefox on Linux"),
        (CHROME_ANDROID, "Chrome on Android"),
        ("python-httpx/0.29.0", "Unknown browser"),
        ("", "Unknown browser"),
    ],
)
def test_2_2_4_browser_label(ua: str, label: str) -> None:
    assert browser_label(ua) == label


def test_rate_limiter_window_resets() -> None:
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    assert all(limiter.hit("k", 2, 60) is None for _ in range(2))
    wait = limiter.hit("k", 2, 60)
    assert wait == pytest.approx(60)
    assert limiter.hit("other", 2, 60) is None
    now[0] = 61
    assert limiter.hit("k", 2, 60) is None


async def test_2_1_4_passwords_are_stored_as_argon2_hashes(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/auth/register", json={"email": "h@example.com", "username": "hasher", "password": "s3cret-pass"}
    )
    assert response.status_code == 201
    async with get_sessionmaker()() as db:
        stored = await db.scalar(select(User.password_hash).where(User.username == "hasher"))
    assert stored is not None
    assert stored.startswith("$argon2")
    assert "s3cret-pass" not in stored
    assert await verify_password(stored, "s3cret-pass")
    assert not await verify_password(stored, "wrong-pass")
    assert not await verify_password(None, "anything")
    assert (await hash_password("x" * 8)) != (await hash_password("x" * 8))  # salted


async def test_3_5_session_expires_only_after_ttl_without_use(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/auth/register", json={"email": "e@example.com", "username": "expiry", "password": "s3cret-pass"}
    )
    assert response.status_code == 201

    async def age_sessions(days: int) -> None:
        async with get_sessionmaker()() as db:
            await db.execute(
                update(UserSession).values(last_seen_at=UserSession.last_seen_at - timedelta(days=days))
            )
            await db.commit()

    # Unused for 29 days: still signed in (no short inactivity logout), and use refreshes it.
    await age_sessions(29)
    assert (await client.get("/api/auth/me")).status_code == 200
    await age_sessions(29)
    assert (await client.get("/api/auth/me")).status_code == 200
    # Unused for more than 30 days: expired.
    await age_sessions(31)
    response = await client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json() == {"detail": "not_authenticated"}


async def _age_sessions_minutes(minutes: int) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(UserSession).values(last_seen_at=UserSession.last_seen_at - timedelta(minutes=minutes))
        )
        await db.commit()


async def test_3_5_persistent_cookie_slides_with_use(client: httpx.AsyncClient) -> None:
    """A "keep me signed in" cookie is re-sent with a fresh Max-Age when the session is used."""
    await client.post(
        "/api/auth/register", json={"email": "s@example.com", "username": "slider", "password": "s3cret-pass"}
    )
    await _age_sessions_minutes(5)
    response = await client.get("/api/auth/me")
    assert response.status_code == 200
    cookie = response.headers.get("set-cookie", "")
    assert cookie.startswith("chat_session=")
    assert f"Max-Age={30 * 86400}" in cookie
    # Within a minute of the last refresh nothing is re-sent.
    assert "set-cookie" not in (await client.get("/api/auth/me")).headers


async def test_3_5_browser_session_cookie_is_not_made_persistent(client: httpx.AsyncClient) -> None:
    """Without "keep me signed in" the cookie is not turned into a persistent one on use."""
    await client.post(
        "/api/auth/register", json={"email": "t@example.com", "username": "temp", "password": "s3cret-pass"}
    )
    client.cookies.clear()
    login = await client.post(
        "/api/auth/login", json={"email": "t@example.com", "password": "s3cret-pass", "remember": False}
    )
    assert login.status_code == 200
    await _age_sessions_minutes(5)
    response = await client.get("/api/auth/me")
    assert response.status_code == 200
    assert "set-cookie" not in response.headers
