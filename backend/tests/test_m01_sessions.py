"""M01 acceptance tests: active sessions list and revocation (requirement 2.2.4, also 2.1.3 and 3.5).

Contract: docs/api.md, "GET /api/sessions" and "DELETE /api/sessions/{id}".
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx
from fastapi import FastAPI

from tests.helpers import (
    CHROME_WINDOWS_UA,
    COOKIE_NAME,
    FIREFOX_LINUX_UA,
    SESSION_KEYS,
    bare_client,
    login,
    me_status,
    register,
    session_token,
)

ClientFactory = Callable[[], httpx.AsyncClient]


async def list_sessions(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    response = await client.get("/api/sessions")
    assert response.status_code == 200, response.text
    sessions: list[dict[str, Any]] = response.json()
    return sessions


async def signed_in_browser(make_client: ClientFactory, user_agent: str | None = None) -> httpx.AsyncClient:
    """A new browser for alice (already registered), optionally with a given User-Agent."""
    browser = make_client()
    if user_agent is not None:
        browser.headers["User-Agent"] = user_agent
    response = await login(browser)
    assert response.status_code == 200, response.text
    return browser


def current_session(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    current = [s for s in sessions if s["current"] is True]
    assert len(current) == 1, f"expected exactly one current session, got {current}"
    return current[0]


async def test_2_2_4_list_shows_all_active_sessions(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4: the user sees all their active sessions with the documented fields."""
    await register(client)
    await signed_in_browser(make_client)
    await signed_in_browser(make_client)

    sessions = await list_sessions(client)

    assert len(sessions) == 3  # registration + two logins
    assert len({s["id"] for s in sessions}) == 3
    for session in sessions:
        assert set(session) == SESSION_KEYS
        assert isinstance(session["id"], int)
        assert isinstance(session["browser"], str)
        assert isinstance(session["user_agent"], str)
        assert session["ip"] is None or isinstance(session["ip"], str)
        datetime.fromisoformat(session["created_at"])
        datetime.fromisoformat(session["last_seen_at"])
        assert isinstance(session["current"], bool)


async def test_2_2_4_browser_label_from_user_agent(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4: each session shows browser details derived from its User-Agent."""
    await register(client)
    chrome = await signed_in_browser(make_client, CHROME_WINDOWS_UA)
    firefox = await signed_in_browser(make_client, FIREFOX_LINUX_UA)

    chrome_session = current_session(await list_sessions(chrome))
    firefox_session = current_session(await list_sessions(firefox))

    assert chrome_session["browser"] == "Chrome on Windows"
    assert chrome_session["user_agent"] == CHROME_WINDOWS_UA
    assert firefox_session["browser"] == "Firefox on Linux"
    assert firefox_session["user_agent"] == FIREFOX_LINUX_UA


async def test_2_2_4_unrecognised_user_agent(client: httpx.AsyncClient, make_client: ClientFactory) -> None:
    """2.2.4: a User-Agent that is not a known browser is labelled "Unknown browser"."""
    await register(client)
    odd = await signed_in_browser(make_client, "zz-odd-agent")

    session = current_session(await list_sessions(odd))

    assert session["browser"] == "Unknown browser"
    assert session["user_agent"] == "zz-odd-agent"


async def test_2_2_4_ip_detail_present(client: httpx.AsyncClient) -> None:
    """2.2.4: each session carries an IP field (may be null when unknown)."""
    await register(client)

    session = current_session(await list_sessions(client))

    assert "ip" in session


async def test_2_2_4_current_flag_marks_requesting_session(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4: `current` is true only for the session making the request."""
    await register(client)
    other = await signed_in_browser(make_client)

    from_client = await list_sessions(client)
    from_other = await list_sessions(other)

    mine = current_session(from_client)
    theirs = current_session(from_other)
    assert mine["id"] != theirs["id"]
    assert {s["id"] for s in from_client} == {s["id"] for s in from_other}


async def test_2_2_4_newest_first(client: httpx.AsyncClient, make_client: ClientFactory) -> None:
    """2.2.4: sessions are listed newest first."""
    await register(client)
    await signed_in_browser(make_client)
    newest = await signed_in_browser(make_client)

    sessions = await list_sessions(newest)

    created = [datetime.fromisoformat(s["created_at"]) for s in sessions]
    assert created == sorted(created, reverse=True)
    assert sessions[0]["current"] is True


async def test_2_2_4_only_own_sessions_listed(client: httpx.AsyncClient, make_client: ClientFactory) -> None:
    """2.2.4: a user never sees another user's sessions."""
    await register(client)
    bob = make_client()
    await register(bob, email="bob@example.com", username="bob")

    alice_sessions = await list_sessions(client)
    bob_sessions = await list_sessions(bob)

    assert len(alice_sessions) == 1
    assert len(bob_sessions) == 1
    assert alice_sessions[0]["id"] != bob_sessions[0]["id"]


async def test_2_2_4_logout_removes_session_from_list(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4 / 2.1.3: after signing out in one browser, its session leaves the list; others stay."""
    await register(client)
    other = await signed_in_browser(make_client)
    other_id = current_session(await list_sessions(other))["id"]

    assert (await other.post("/api/auth/logout")).status_code == 204

    ids = {s["id"] for s in await list_sessions(client)}
    assert other_id not in ids
    assert len(ids) == 1


async def test_2_2_4_revoke_other_session(client: httpx.AsyncClient, make_client: ClientFactory) -> None:
    """2.2.4: logging out a selected session ends it at once; the current one stays valid."""
    await register(client)
    other = await signed_in_browser(make_client)
    other_id = current_session(await list_sessions(other))["id"]

    response = await client.delete(f"/api/sessions/{other_id}")

    assert response.status_code == 204
    other_me = await other.get("/api/auth/me")
    assert other_me.status_code == 401
    assert other_me.json() == {"detail": "not_authenticated"}
    assert await me_status(client) == 200
    assert other_id not in {s["id"] for s in await list_sessions(client)}


async def test_2_2_4_revoke_only_selected_session(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4: revoking one session leaves the user's other sessions valid."""
    await register(client)
    doomed = await signed_in_browser(make_client)
    survivor = await signed_in_browser(make_client)
    doomed_id = current_session(await list_sessions(doomed))["id"]

    assert (await client.delete(f"/api/sessions/{doomed_id}")).status_code == 204

    assert await me_status(doomed) == 401
    assert await me_status(survivor) == 200
    assert await me_status(client) == 200


async def test_2_2_4_revoke_current_session(client: httpx.AsyncClient, make_client: ClientFactory) -> None:
    """2.2.4: revoking the current session signs this browser out and clears the cookie."""
    await register(client)
    other = await signed_in_browser(make_client)
    my_id = current_session(await list_sessions(client))["id"]
    old_token = session_token(client)

    response = await client.delete(f"/api/sessions/{my_id}")

    assert response.status_code == 204
    assert client.cookies.get(COOKIE_NAME) is None
    assert await me_status(client) == 401
    assert await me_status(other) == 200
    replay = make_client()
    replay.cookies.set(COOKIE_NAME, old_token)
    assert await me_status(replay) == 401


async def test_2_2_4_cannot_revoke_another_users_session(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4: revoking another user's session id -> 404 session_not_found; that session survives."""
    await register(client)
    bob = make_client()
    await register(bob, email="bob@example.com", username="bob")
    bob_id = current_session(await list_sessions(bob))["id"]

    response = await client.delete(f"/api/sessions/{bob_id}")

    assert response.status_code == 404
    assert response.json() == {"detail": "session_not_found"}
    assert await me_status(bob) == 200


async def test_2_2_4_revoke_unknown_session(client: httpx.AsyncClient) -> None:
    """2.2.4: revoking a session id that does not exist -> 404 session_not_found."""
    await register(client)

    response = await client.delete("/api/sessions/999999")

    assert response.status_code == 404
    assert response.json() == {"detail": "session_not_found"}


async def test_2_2_4_revoke_already_revoked_session(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4: a revoked session is gone; revoking it again -> 404 session_not_found."""
    await register(client)
    other = await signed_in_browser(make_client)
    other_id = current_session(await list_sessions(other))["id"]
    assert (await client.delete(f"/api/sessions/{other_id}")).status_code == 204

    response = await client.delete(f"/api/sessions/{other_id}")

    assert response.status_code == 404
    assert response.json() == {"detail": "session_not_found"}


async def test_2_2_4_revoked_browser_can_sign_in_again(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.2.4: a revoked browser is not locked out; it can sign in again with a new session."""
    await register(client)
    other = await signed_in_browser(make_client)
    other_id = current_session(await list_sessions(other))["id"]
    await client.delete(f"/api/sessions/{other_id}")

    assert (await login(other)).status_code == 200
    assert await me_status(other) == 200


async def test_2_2_4_revoke_requires_csrf_header(client: httpx.AsyncClient, app: FastAPI) -> None:
    """2.2.4 (CSRF): DELETE /api/sessions/{id} without the header -> 403; the session stays valid."""
    await register(client)
    my_id = current_session(await list_sessions(client))["id"]
    async with bare_client(app) as attacker:
        attacker.cookies.set(COOKIE_NAME, session_token(client))
        response = await attacker.delete(f"/api/sessions/{my_id}")

    assert response.status_code == 403
    assert response.json() == {"detail": "csrf_check_failed"}
    assert await me_status(client) == 200
