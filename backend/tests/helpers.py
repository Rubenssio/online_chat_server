"""Small helpers shared by the acceptance tests. Built only on the HTTP contract in docs/api.md."""

import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from email.message import EmailMessage
from typing import Any
from urllib.parse import unquote

import httpx
from fastapi import FastAPI
from httpx_ws import AsyncWebSocketSession, aconnect_ws
from httpx_ws.transport import ASGIWebSocketTransport

COOKIE_NAME = "chat_session"
PASSWORD = "s3cret-pass"  # 11 characters, inside the 8..128 rule  # noqa: S105
USER_KEYS = {"id", "email", "username", "created_at"}
SESSION_KEYS = {"id", "browser", "user_agent", "ip", "created_at", "last_seen_at", "current"}

CHROME_WINDOWS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
FIREFOX_LINUX_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"

RESET_LINK = re.compile(r"https?://\S+?/reset-password\?token=([A-Za-z0-9_\-.~%]+)")


async def register(
    client: httpx.AsyncClient,
    email: str = "alice@example.com",
    username: str = "alice",
    password: str = PASSWORD,
) -> dict[str, Any]:
    """Register a user (which also signs this client in) and return the User object."""
    response = await client.post(
        "/api/auth/register", json={"email": email, "username": username, "password": password}
    )
    assert response.status_code == 201, response.text
    user: dict[str, Any] = response.json()
    return user


async def login(
    client: httpx.AsyncClient,
    email: str = "alice@example.com",
    password: str = PASSWORD,
    remember: bool | None = None,
) -> httpx.Response:
    """POST /api/auth/login; `remember=None` leaves the field out so the default applies."""
    body: dict[str, Any] = {"email": email, "password": password}
    if remember is not None:
        body["remember"] = remember
    return await client.post("/api/auth/login", json=body)


async def me_status(client: httpx.AsyncClient) -> int:
    return (await client.get("/api/auth/me")).status_code


def session_token(client: httpx.AsyncClient) -> str:
    """The session cookie value held by this client's cookie jar."""
    value = client.cookies.get(COOKIE_NAME)
    assert value, "client holds no session cookie"
    return value


def session_set_cookie(response: httpx.Response) -> str:
    """The raw Set-Cookie header that sets the session cookie."""
    headers = [h for h in response.headers.get_list("set-cookie") if h.startswith(f"{COOKIE_NAME}=")]
    assert len(headers) == 1, f"expected one {COOKIE_NAME} Set-Cookie header, got {headers}"
    return headers[0]


def cookie_attributes(set_cookie: str) -> dict[str, str]:
    """Attributes of a Set-Cookie header, names lowercased; flag attributes map to ""."""
    attributes: dict[str, str] = {}
    for part in set_cookie.split(";")[1:]:
        name, _, value = part.strip().partition("=")
        attributes[name.strip().lower()] = value.strip()
    return attributes


def bare_client(app: FastAPI) -> httpx.AsyncClient:
    """A client WITHOUT the CSRF header (simulates a cross-site request). Close it after use."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def mail_text(message: EmailMessage) -> str:
    """The plain-text body of a captured mail."""
    body = message.get_body(("plain",))
    if body is not None:
        content: str = body.get_content()
        return content
    parts: list[str] = []
    for part in message.walk():
        if part.get_content_type() == "text/plain":
            payload = part.get_payload(decode=True)
            if isinstance(payload, bytes):
                parts.append(payload.decode(part.get_content_charset() or "utf-8"))
    return "\n".join(parts)


def reset_token_from(message: EmailMessage) -> str:
    """Extract the token from the reset link `{PUBLIC_URL}/reset-password?token=<token>`."""
    match = RESET_LINK.search(mail_text(message))
    assert match, "reset mail does not contain a /reset-password?token=... link"
    return unquote(match.group(1))


@asynccontextmanager
async def open_ws(
    app: FastAPI, client: httpx.AsyncClient, headers: dict[str, str] | None = None
) -> AsyncGenerator[AsyncWebSocketSession]:
    """Open `/ws` as the browser `client` (its cookies are sent). One call = one browser tab.

    Use it with `async with` inside the test body: the WebSocket transport runs a task group that must be
    entered and exited in the same task, so it cannot live in a pytest fixture.
    """
    async with (
        httpx.AsyncClient(
            transport=ASGIWebSocketTransport(app=app), base_url="http://test", cookies=client.cookies
        ) as http,
        # httpx-ws calls headers.update(...), so it needs a dict, never None.
        aconnect_ws("/ws", http, headers=dict(headers or {})) as ws,
    ):
        yield ws
