"""S01 acceptance tests: Jabber (XMPP), backend part.

Requirement: section 6 (Jabber protocol support: clients connect with a Jabber client; admin connection
dashboard and federation traffic statistics).
Contract: docs/api.md, "S01 Jabber (XMPP)".

Test hooks (not public contract):
- Dev defaults of the settings (the test container does not set them): `XMPP_INTERNAL_SECRET=dev-xmpp-secret`,
  `XMPP_DOMAIN=chat-a.test`, `XMPP_CLIENT_HOST=localhost`, `XMPP_CLIENT_PORT=5222`, `SITE_ADMINS=admin`.
- `app.state.xmpp_admin` is replaced by a fake with `async def status()`, so no Prosody is needed.

Registration is limited to 10 per 60 s per IP (fresh per test), so a test registers only a few users.
"""

from collections.abc import Callable
from email.message import EmailMessage
from typing import Any

import httpx
from fastapi import FastAPI

from app.xmpp import XmppUnavailable
from tests.helpers import PASSWORD, bare_client, register, reset_token_from

SECRET = "dev-xmpp-secret"  # noqa: S105  # dev default of XMPP_INTERNAL_SECRET
INTERNAL = {"X-Internal-Secret": SECRET}
DOMAIN = "chat-a.test"
AUTH_URL = "/internal/xmpp/auth"
EXISTS_URL = "/internal/xmpp/user-exists"
AUTH_LIMIT = 20  # attempts per 15 minutes per lowercased username

STATUS: dict[str, Any] = {
    "domain": DOMAIN,
    "started_at": "2026-12-11T09:00:00+00:00",
    "now": "2026-12-11T10:00:00+00:00",
    "clients": [
        {
            "jid": "alice@chat-a.test/phone",
            "ip": "172.18.0.1",
            "secure": True,
            "connected_at": "2026-12-11T09:30:00+00:00",
            "idle": False,
        },
        {"jid": "bob@chat-a.test/laptop", "ip": None, "secure": False, "connected_at": None, "idle": True},
    ],
    "servers": [
        {
            "direction": "out",
            "remote": "chat-b.test",
            "secure": True,
            "authenticated": True,
            "connected_at": "2026-12-11T09:05:00+00:00",
        },
        {
            "direction": "in",
            "remote": "chat-b.test",
            "secure": True,
            "authenticated": True,
            "connected_at": None,
        },
    ],
    "traffic": [
        {
            "remote": "chat-b.test",
            "stanzas_in": 12,
            "stanzas_out": 15,
            "messages_in": 7,
            "messages_out": 9,
            "bytes_in": 3456,
            "bytes_out": 4567,
            "connections_in": 1,
            "connections_out": 1,
            "last_activity": "2026-12-11T09:59:00+00:00",
        }
    ],
}


class FakeXmppAdmin:
    """Stands in for `app.state.xmpp_admin`; returns a canned status or raises XmppUnavailable."""

    def __init__(self, result: dict[str, Any] | None = None, *, down: bool = False) -> None:
        self.result = result if result is not None else STATUS
        self.down = down
        self.calls = 0
        self.ended: list[tuple[str, bool]] = []

    def end_user(self, username: str, *, purge: bool) -> None:
        self.ended.append((username, purge))

    async def status(self) -> dict[str, Any]:
        self.calls += 1
        if self.down:
            raise XmppUnavailable()
        return self.result


def detail(response: httpx.Response) -> Any:
    return response.json().get("detail")


async def xmpp_auth(
    client: httpx.AsyncClient, username: str, password: str, headers: dict[str, str] | None = None
) -> httpx.Response:
    return await client.post(
        AUTH_URL,
        json={"username": username, "password": password},
        headers=INTERNAL if headers is None else headers,
    )


async def user_exists(
    client: httpx.AsyncClient, username: str, headers: dict[str, str] | None = None
) -> httpx.Response:
    return await client.post(
        EXISTS_URL, json={"username": username}, headers=INTERNAL if headers is None else headers
    )


# --- 6: POST /internal/xmpp/auth ---------------------------------------------------------------------------


async def test_s01_6_auth_accepts_right_password(client: httpx.AsyncClient) -> None:
    user = await register(client, "alice@example.com", "alice")
    response = await xmpp_auth(client, "alice", PASSWORD)
    assert response.status_code == 200, response.text
    assert response.json() == {"user_id": user["id"]}


async def test_s01_6_auth_matches_username_case_insensitively(client: httpx.AsyncClient) -> None:
    """Prosody lowercases the local part; a chat user registered as `Alice` must still sign in."""
    await register(client, "alice@example.com", "Alice")
    response = await xmpp_auth(client, "alice", PASSWORD)
    assert response.status_code == 200, response.text
    upper = await xmpp_auth(client, "ALICE", PASSWORD)
    assert upper.status_code == 200, upper.text


async def test_s01_6_auth_wrong_password_is_invalid_credentials(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    response = await xmpp_auth(client, "alice", "wrong-password")
    assert response.status_code == 401, response.text
    assert detail(response) == "invalid_credentials"


async def test_s01_6_auth_unknown_user_gets_same_answer_as_wrong_password(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    unknown = await xmpp_auth(client, "nobody", PASSWORD)
    wrong = await xmpp_auth(client, "alice", "wrong-password")
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json() == {"detail": "invalid_credentials"}


async def test_s01_6_auth_does_not_sign_in_by_email(client: httpx.AsyncClient) -> None:
    """The XMPP local part is a username; an email address is not a username."""
    await register(client, "alice@example.com", "alice")
    response = await xmpp_auth(client, "alice@example.com", PASSWORD)
    assert response.status_code == 401, response.text
    assert detail(response) == "invalid_credentials"


async def test_s01_6_auth_without_secret_is_forbidden_even_with_valid_credentials(
    client: httpx.AsyncClient,
) -> None:
    await register(client, "alice@example.com", "alice")
    response = await xmpp_auth(client, "alice", PASSWORD, headers={})
    assert response.status_code == 403, response.text
    assert response.json() == {"detail": "forbidden"}


async def test_s01_6_auth_with_wrong_secret_is_forbidden_even_with_valid_credentials(
    client: httpx.AsyncClient,
) -> None:
    await register(client, "alice@example.com", "alice")
    for secret in ("wrong-secret", "", SECRET.upper(), SECRET + "x", SECRET[:-1]):
        response = await xmpp_auth(client, "alice", PASSWORD, headers={"X-Internal-Secret": secret})
        assert response.status_code == 403, (secret, response.text)
        assert response.json() == {"detail": "forbidden"}


async def test_s01_6_auth_secret_is_checked_before_validation(client: httpx.AsyncClient) -> None:
    for headers in ({}, {"X-Internal-Secret": "wrong-secret"}):
        missing_field = await client.post(AUTH_URL, json={"username": "alice"}, headers=headers)
        assert missing_field.status_code == 403, missing_field.text
        assert missing_field.json() == {"detail": "forbidden"}
        not_json = await client.post(AUTH_URL, content=b"not json", headers=headers)
        assert not_json.status_code == 403, not_json.text
        assert not_json.json() == {"detail": "forbidden"}


async def test_s01_6_auth_does_not_need_csrf_header_or_cookie(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    await register(client, "alice@example.com", "alice")
    async with bare_client(app) as bare:
        response = await xmpp_auth(bare, "alice", PASSWORD)
        assert response.status_code == 200, response.text
        exists = await user_exists(bare, "alice")
        assert exists.status_code == 200, exists.text


async def test_s01_6_auth_rejects_missing_fields(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    for body in ({"username": "alice"}, {"password": PASSWORD}, {}):
        response = await client.post(AUTH_URL, json=body, headers=INTERNAL)
        assert response.status_code == 422, (body, response.text)


async def test_s01_6_auth_rejects_non_string_fields(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    body: dict[str, Any]
    for body in ({"username": 1, "password": PASSWORD}, {"username": "alice", "password": None}):
        response = await client.post(AUTH_URL, json=body, headers=INTERNAL)
        assert response.status_code == 422, (body, response.text)


async def test_s01_6_auth_password_length_boundary_128(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    at_limit = await xmpp_auth(client, "alice", "x" * 128)
    assert at_limit.status_code == 401, at_limit.text  # valid shape, wrong password
    over = await xmpp_auth(client, "alice", "x" * 129)
    assert over.status_code == 422, over.text


async def test_s01_6_auth_username_over_128_chars_is_rejected(client: httpx.AsyncClient) -> None:
    response = await xmpp_auth(client, "a" * 129, PASSWORD)
    assert response.status_code == 422, response.text


async def test_s01_6_auth_rate_limited_per_username_after_20_attempts(client: httpx.AsyncClient) -> None:
    """Every attempt counts (also successful ones); the 21st is refused even with the right password."""
    await register(client, "alice@example.com", "alice")
    for attempt in range(AUTH_LIMIT):
        password = PASSWORD if attempt % 2 == 0 else "wrong-password"
        response = await xmpp_auth(client, "alice", password)
        assert response.status_code in (200, 401), (attempt, response.text)
    refused = await xmpp_auth(client, "alice", PASSWORD)
    assert refused.status_code == 429, refused.text
    assert detail(refused) == "rate_limited"


async def test_s01_6_auth_rate_limit_key_is_lowercased_username(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    for attempt in range(AUTH_LIMIT):
        name = "alice" if attempt % 2 == 0 else "ALICE"
        response = await xmpp_auth(client, name, "wrong-password")
        assert response.status_code == 401, (attempt, response.text)
    refused = await xmpp_auth(client, "Alice", PASSWORD)
    assert refused.status_code == 429, refused.text
    assert detail(refused) == "rate_limited"


async def test_s01_6_auth_rate_limit_is_per_username(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    await register(client, "bob@example.com", "bob")
    for _ in range(AUTH_LIMIT):
        await xmpp_auth(client, "alice", "wrong-password")
    assert (await xmpp_auth(client, "alice", PASSWORD)).status_code == 429
    other = await xmpp_auth(client, "bob", PASSWORD)
    assert other.status_code == 200, other.text


# --- 6: POST /internal/xmpp/user-exists --------------------------------------------------------------------


async def test_s01_6_user_exists_for_registered_user(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    response = await user_exists(client, "alice")
    assert response.status_code == 200, response.text
    assert response.json() == {}


async def test_s01_6_user_exists_is_case_insensitive(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "Alice")
    for name in ("alice", "ALICE", "Alice"):
        response = await user_exists(client, name)
        assert response.status_code == 200, (name, response.text)


async def test_s01_6_user_exists_unknown_user_is_404(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    response = await user_exists(client, "nobody")
    assert response.status_code == 404, response.text
    assert detail(response) == "user_not_found"


async def test_s01_6_user_exists_needs_secret(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    for headers in ({}, {"X-Internal-Secret": "wrong-secret"}):
        response = await user_exists(client, "alice", headers=headers)
        assert response.status_code == 403, response.text
        assert response.json() == {"detail": "forbidden"}
        invalid = await client.post(EXISTS_URL, json={}, headers=headers)
        assert invalid.status_code == 403, invalid.text
        assert invalid.json() == {"detail": "forbidden"}


async def test_s01_6_user_exists_rejects_missing_field(client: httpx.AsyncClient) -> None:
    response = await client.post(EXISTS_URL, json={}, headers=INTERNAL)
    assert response.status_code == 422, response.text


# --- 6: internal endpoints are not under /api --------------------------------------------------------------


async def test_s01_6_internal_endpoints_are_not_under_api(client: httpx.AsyncClient) -> None:
    """nginx proxies only /api; the internal paths must not exist below it."""
    await register(client, "alice@example.com", "alice")
    auth = await client.post(
        "/api" + AUTH_URL, json={"username": "alice", "password": PASSWORD}, headers=INTERNAL
    )
    assert auth.status_code == 404, auth.text
    exists = await client.post("/api" + EXISTS_URL, json={"username": "alice"}, headers=INTERNAL)
    assert exists.status_code == 404, exists.text


# --- 6: GET /api/xmpp --------------------------------------------------------------------------------------


async def test_s01_6_connect_info_requires_auth(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/xmpp")
    assert response.status_code == 401, response.text
    assert detail(response) == "not_authenticated"


async def test_s01_6_connect_info_for_normal_user(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    response = await client.get("/api/xmpp")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "domain": DOMAIN,
        "jid": f"alice@{DOMAIN}",
        "client_host": "localhost",
        "client_port": 5222,
        "is_admin": False,
    }


async def test_s01_6_connect_info_jid_is_lowercased(client: httpx.AsyncClient) -> None:
    await register(client, "carol@example.com", "CaRoL")
    body = (await client.get("/api/xmpp")).json()
    assert body["jid"] == f"carol@{DOMAIN}"
    assert body["is_admin"] is False


async def test_s01_6_connect_info_site_admin_is_case_insensitive(client: httpx.AsyncClient) -> None:
    """SITE_ADMINS defaults to `admin`; a user registered as `Admin` is a site admin."""
    await register(client, "admin@example.com", "Admin")
    response = await client.get("/api/xmpp")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_admin"] is True
    assert body["jid"] == f"admin@{DOMAIN}"


async def test_s01_6_connect_info_name_containing_admin_is_not_admin(client: httpx.AsyncClient) -> None:
    await register(client, "admins@example.com", "admins")
    assert (await client.get("/api/xmpp")).json()["is_admin"] is False


# --- 6: GET /api/admin/xmpp/status (connection dashboard, federation traffic) -------------------------------


async def test_s01_6_admin_status_requires_auth(app: FastAPI, client: httpx.AsyncClient) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    response = await client.get("/api/admin/xmpp/status")
    assert response.status_code == 401, response.text
    assert detail(response) == "not_authenticated"
    assert fake.calls == 0


async def test_s01_6_admin_status_forbidden_for_non_admin(app: FastAPI, client: httpx.AsyncClient) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    await register(client, "alice@example.com", "alice")
    response = await client.get("/api/admin/xmpp/status")
    assert response.status_code == 403, response.text
    assert detail(response) == "not_admin"
    assert fake.calls == 0


async def test_s01_6_admin_status_forbidden_for_room_owner(app: FastAPI, client: httpx.AsyncClient) -> None:
    """Room roles are unrelated to the site admin role."""
    app.state.xmpp_admin = FakeXmppAdmin()
    await register(client, "alice@example.com", "alice")
    created = await client.post(
        "/api/rooms", json={"name": "s01-room", "description": "", "visibility": "public"}
    )
    assert created.status_code == 201, created.text
    response = await client.get("/api/admin/xmpp/status")
    assert response.status_code == 403, response.text
    assert detail(response) == "not_admin"


async def test_s01_6_admin_status_returns_dashboard_and_traffic(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    await register(client, "admin@example.com", "admin")
    response = await client.get("/api/admin/xmpp/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert fake.calls == 1
    for key in ("domain", "started_at", "now", "clients", "servers", "traffic"):
        assert body[key] == STATUS[key], key


async def test_s01_6_admin_status_for_admin_registered_in_other_case(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    app.state.xmpp_admin = FakeXmppAdmin()
    await register(client, "admin@example.com", "ADMIN")
    response = await client.get("/api/admin/xmpp/status")
    assert response.status_code == 200, response.text
    assert response.json()["traffic"] == STATUS["traffic"]


async def test_s01_6_admin_status_with_empty_lists(app: FastAPI, client: httpx.AsyncClient) -> None:
    empty: dict[str, Any] = {**STATUS, "clients": [], "servers": [], "traffic": []}
    app.state.xmpp_admin = FakeXmppAdmin(empty)
    await register(client, "admin@example.com", "admin")
    response = await client.get("/api/admin/xmpp/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["clients"] == [] and body["servers"] == [] and body["traffic"] == []
    assert body["domain"] == DOMAIN


async def test_s01_6_admin_status_xmpp_unavailable_is_503(app: FastAPI, client: httpx.AsyncClient) -> None:
    app.state.xmpp_admin = FakeXmppAdmin(down=True)
    await register(client, "admin@example.com", "admin")
    response = await client.get("/api/admin/xmpp/status")
    assert response.status_code == 503, response.text
    assert detail(response) == "xmpp_unavailable"


async def test_s01_6_admin_status_is_per_admin_user_not_per_browser(
    app: FastAPI, make_client: Callable[[], httpx.AsyncClient]
) -> None:
    """An admin and a normal user side by side: only the admin's browser gets the dashboard."""
    app.state.xmpp_admin = FakeXmppAdmin()
    admin, alice = make_client(), make_client()
    await register(admin, "admin@example.com", "admin")
    await register(alice, "alice@example.com", "alice")
    assert (await admin.get("/api/admin/xmpp/status")).status_code == 200
    assert (await alice.get("/api/admin/xmpp/status")).status_code == 403


# --- review round 1: per-IP failures and a name reused by a new account -----------------------------------


async def _auth_from(client: httpx.AsyncClient, username: str, password: str, ip: str) -> httpx.Response:
    return await client.post(
        AUTH_URL, json={"username": username, "password": password, "ip": ip}, headers=INTERNAL
    )


async def test_s01_6_auth_failures_limited_per_ip(client: httpx.AsyncClient) -> None:
    """20 failed sign-ins from one IP (over any usernames) block that IP, even with the right password."""
    await register(client, "alice@example.com", "alice")
    for n in range(20):
        failed = await _auth_from(client, f"user{n}", "wrong-password", "203.0.113.7")
        assert failed.status_code == 401, failed.text
    blocked = await _auth_from(client, "alice", PASSWORD, "203.0.113.7")
    assert blocked.status_code == 429, blocked.text
    assert blocked.json() == {"detail": "rate_limited"}
    other_ip = await _auth_from(client, "alice", PASSWORD, "203.0.113.8")
    assert other_ip.status_code == 200, other_ip.text


async def test_s01_6_auth_successes_do_not_count_per_ip(client: httpx.AsyncClient) -> None:
    """Many users behind one address (or the federation load check) can all sign in."""
    await register(client, "alice@example.com", "alice")
    for _ in range(19):
        ok = await _auth_from(client, "alice", PASSWORD, "203.0.113.9")
        assert ok.status_code == 200, ok.text
    for n in range(5):
        assert (await _auth_from(client, f"nobody{n}", "x", "203.0.113.9")).status_code == 401
    assert (await _auth_from(client, "alice", PASSWORD, "203.0.113.9")).status_code == 200


async def test_s01_6_auth_user_id_changes_when_a_name_is_reused(
    client: httpx.AsyncClient, make_client: Callable[[], httpx.AsyncClient]
) -> None:
    """Prosody wipes stored Jabber data when the id behind a username changes (deleted, re-registered)."""
    first = await register(client, "alice@example.com", "alice")
    deleted = await client.post("/api/auth/account/delete", json={"password": PASSWORD})
    assert deleted.status_code == 204, deleted.text
    other = make_client()
    second = await register(other, "alice2@example.com", "alice")
    response = await xmpp_auth(other, "alice", PASSWORD)
    assert response.status_code == 200, response.text
    assert response.json() == {"user_id": second["id"]}
    assert second["id"] != first["id"]


# --- account changes reach the Jabber server (review round 2) ---------------------------------------------


async def test_s01_6_account_deletion_ends_and_purges_jabber_user(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    await register(client, "alice@example.com", "Alice")
    deleted = await client.post("/api/auth/account/delete", json={"password": PASSWORD})
    assert deleted.status_code == 204, deleted.text
    assert fake.ended == [("Alice", True)]


async def test_s01_6_wrong_password_deletion_leaves_jabber_alone(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    await register(client, "alice@example.com", "alice")
    refused = await client.post("/api/auth/account/delete", json={"password": "not-the-password"})
    assert refused.status_code == 400, refused.text
    assert fake.ended == []


async def test_s01_6_password_reset_ends_jabber_sessions_without_purge(
    app: FastAPI, client: httpx.AsyncClient, outbox: list[EmailMessage]
) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    await register(client, "alice@example.com", "alice")
    forgot = await client.post("/api/auth/password/forgot", json={"email": "alice@example.com"})
    assert forgot.status_code in (200, 202), forgot.text
    token = reset_token_from(outbox[-1])
    reset = await client.post(
        "/api/auth/password/reset", json={"token": token, "new_password": "brand-new-pass-1"}
    )
    assert reset.status_code == 204, reset.text
    assert fake.ended == [("alice", False)]
