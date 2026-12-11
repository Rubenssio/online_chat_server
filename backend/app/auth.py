"""Authentication building blocks: password hashing, session tokens and the current-user dependency.

Design (ADR 0002): the cookie holds a random 256-bit token; the database stores only its SHA-256, so a
database leak does not leak usable sessions. A session lives `session_ttl_days` after its last use.
"""

import asyncio
import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app.config import Settings, get_settings
from app.db import get_session
from app.models import User, UserSession

COOKIE_NAME = "chat_session"
# Writing last_seen_at on every request is wasteful; once a minute is precise enough for the list.
LAST_SEEN_RESOLUTION = timedelta(minutes=1)

_hasher = PasswordHasher()
# Verified against when the email is unknown, so both failure paths take the same time.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-password")


async def hash_password(password: str) -> str:
    # argon2 is deliberately slow (tens of ms); keep it off the event loop.
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(password_hash: str | None, password: str) -> bool:
    def check() -> bool:
        try:
            ok = _hasher.verify(password_hash or _DUMMY_HASH, password)
        except (VerificationError, InvalidHashError):
            return False
        return ok and password_hash is not None

    return await asyncio.to_thread(check)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def now_utc() -> datetime:
    return datetime.now(UTC)


def session_expired(session: UserSession, settings: Settings, now: datetime) -> bool:
    return session.last_seen_at + timedelta(days=settings.session_ttl_days) <= now


async def start_session(
    db: AsyncSession, request: Request, response: Response, user: User, *, remember: bool
) -> UserSession:
    """Create a session row for this browser and set the cookie."""
    token = new_token()
    session = UserSession(
        user_id=user.id,
        token_hash=hash_token(token),
        user_agent=request.headers.get("user-agent", "")[:512],
        ip=request.client.host if request.client else None,
        persistent=remember,
    )
    db.add(session)
    await db.flush()
    _set_cookie(response, token, persistent=remember)
    return session


def _set_cookie(response: Response, token: str, *, persistent: bool) -> None:
    settings = get_settings()
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.session_ttl_days * 86400 if persistent else None,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def clear_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=settings.cookie_secure
    )


@dataclass
class CurrentAuth:
    user: User
    session: UserSession


async def resolve_session(db: AsyncSession, token: str | None) -> tuple[CurrentAuth, bool] | None:
    """Look up a session by its cookie token and count this as a use of it.

    Returns None for a missing, unknown or expired token. The flag says whether the last-used time was
    refreshed (then a persistent cookie should be re-sent). Used by HTTP requests and the WebSocket.
    Always ends the transaction, so the caller holds no database connection afterwards.
    """
    if not token:
        return None
    row = (
        await db.execute(
            select(UserSession, User)
            .join(User, User.id == UserSession.user_id)
            .where(UserSession.token_hash == hash_token(token))
        )
    ).one_or_none()
    if row is None:
        await db.commit()
        return None
    session, user = row
    now = now_utc()
    if session_expired(session, get_settings(), now):
        await db.delete(session)
        await db.commit()
        return None
    refreshed = now - session.last_seen_at >= LAST_SEEN_RESOLUTION
    if refreshed:
        # A statement, not an ORM flush: if the row was deleted meanwhile (sign-out in another tab), this
        # finds nothing and the request is unauthenticated, instead of the flush raising StaleDataError.
        still_there = await db.scalar(
            update(UserSession)
            .where(UserSession.id == session.id)
            .values(last_seen_at=now)
            .returning(UserSession.id)
        )
        if still_there is None:
            await db.commit()
            return None
        set_committed_value(session, "last_seen_at", now)
    await db.commit()
    return CurrentAuth(user=user, session=session), refreshed


async def get_current_auth(
    request: Request, response: Response, db: Annotated[AsyncSession, Depends(get_session)]
) -> CurrentAuth:
    token = request.cookies.get(COOKIE_NAME)
    resolved = await resolve_session(db, token)
    if resolved is None:
        raise _unauthenticated()
    auth, refreshed = resolved
    if refreshed and token and auth.session.persistent:
        # Slide the browser's expiry along with the server's, so active users stay signed in (3.5).
        _set_cookie(response, token, persistent=True)
    return auth


def _unauthenticated() -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="not_authenticated")


Auth = Annotated[CurrentAuth, Depends(get_current_auth)]


_BROWSERS: list[tuple[str, str]] = [
    # Order matters: Edge and Opera also say "Chrome"; Chrome also says "Safari".
    (r"Edg(e|A|iOS)?/", "Edge"),
    (r"OPR/|Opera", "Opera"),
    (r"Firefox/|FxiOS/", "Firefox"),
    (r"Chrome/|CriOS/", "Chrome"),
    (r"Safari/", "Safari"),
]
_SYSTEMS: list[tuple[str, str]] = [
    (r"Android", "Android"),
    (r"iPhone|iPad|iPod", "iOS"),
    (r"Windows", "Windows"),
    (r"Mac OS X|Macintosh", "macOS"),
    (r"CrOS", "ChromeOS"),
    (r"Linux", "Linux"),
]


def browser_label(user_agent: str) -> str:
    """A short, human label such as "Chrome on Windows". Good enough for a sessions list."""
    browser = next((name for pattern, name in _BROWSERS if re.search(pattern, user_agent)), None)
    system = next((name for pattern, name in _SYSTEMS if re.search(pattern, user_agent)), None)
    if browser and system:
        return f"{browser} on {system}"
    if browser:
        return browser
    if system:
        return f"Unknown browser on {system}"
    return "Unknown browser"
