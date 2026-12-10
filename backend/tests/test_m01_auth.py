"""M01 acceptance tests: registration, sign in, sign out, the session cookie, CSRF and rate limits.

Requirements 2.1.1, 2.1.2, 2.1.3, 3.5; contract docs/api.md ("Conventions", "M01 Accounts and sessions").
"""

from collections.abc import Callable

import httpx
import pytest
from fastapi import FastAPI

from tests.conftest import CSRF_HEADERS
from tests.helpers import (
    COOKIE_NAME,
    PASSWORD,
    USER_KEYS,
    bare_client,
    cookie_attributes,
    login,
    me_status,
    register,
    session_set_cookie,
    session_token,
)

ClientFactory = Callable[[], httpx.AsyncClient]
THIRTY_DAYS = 30 * 24 * 3600


# ---------------------------------------------------------------- 2.1.1 Registration


async def test_2_1_1_register_returns_user_and_signs_in(client: httpx.AsyncClient) -> None:
    """2.1.1: self-registration with email, password and username -> 201 User, signed in."""
    response = await client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "username": "alice", "password": PASSWORD},
    )

    assert response.status_code == 201, response.text
    user = response.json()
    assert set(user) == USER_KEYS  # no password hash or other internals leak
    assert user["email"] == "alice@example.com"
    assert user["username"] == "alice"
    assert isinstance(user["id"], int)
    assert isinstance(user["created_at"], str)
    session_set_cookie(response)

    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json() == user


async def test_2_1_1_register_cookie_is_persistent(client: httpx.AsyncClient) -> None:
    """2.1.1 / 3.5: the cookie set on registration is persistent (has Max-Age)."""
    response = await client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "username": "alice", "password": PASSWORD},
    )

    attributes = cookie_attributes(session_set_cookie(response))
    assert "max-age" in attributes
    assert int(attributes["max-age"]) > 0


async def test_2_1_1_email_is_trimmed_and_lowercased(client: httpx.AsyncClient) -> None:
    """2.1.1 (contract field rule): email is trimmed and lowercased."""
    user = await register(client, email="  Alice@Example.COM ", username="alice")

    assert user["email"] == "alice@example.com"


async def test_2_1_1_username_is_stored_as_typed(client: httpx.AsyncClient) -> None:
    """2.1.1 (contract field rule): username keeps its case as typed."""
    user = await register(client, username="Alice_Smith.1-x")

    assert user["username"] == "Alice_Smith.1-x"


@pytest.mark.parametrize(
    "username",
    ["abc", "a" * 32, "A.b-c_9"],
    ids=["3-chars-min", "32-chars-max", "all-allowed-char-classes"],
)
async def test_2_1_1_username_boundaries_accepted(client: httpx.AsyncClient, username: str) -> None:
    """2.1.1: usernames of 3 and 32 characters from A-Z a-z 0-9 _ . - are accepted."""
    user = await register(client, username=username)

    assert user["username"] == username


@pytest.mark.parametrize(
    "username",
    ["ab", "a" * 33, "", "bad name", "bad@name", "bad/name", "имя_юзера", "tab\tname", "emoji😀x"],
    ids=["2-chars", "33-chars", "empty", "space", "at-sign", "slash", "non-ascii", "tab", "emoji"],
)
async def test_2_1_1_invalid_username_rejected(client: httpx.AsyncClient, username: str) -> None:
    """2.1.1: usernames outside 3..32 chars of A-Z a-z 0-9 _ . - are rejected with 422."""
    response = await client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "username": username, "password": PASSWORD},
    )

    assert response.status_code == 422
    assert COOKIE_NAME not in response.headers.get("set-cookie", "")


@pytest.mark.parametrize("password", ["a" * 8, "a" * 128], ids=["8-chars-min", "128-chars-max"])
async def test_2_1_1_password_boundaries_accepted(client: httpx.AsyncClient, password: str) -> None:
    """2.1.1: passwords of 8 and 128 characters are accepted."""
    await register(client, password=password)


@pytest.mark.parametrize("password", ["a" * 7, "a" * 129, ""], ids=["7-chars", "129-chars", "empty"])
async def test_2_1_1_invalid_password_rejected(client: httpx.AsyncClient, password: str) -> None:
    """2.1.1: passwords shorter than 8 or longer than 128 characters -> 422."""
    response = await client.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "username": "alice", "password": password},
    )

    assert response.status_code == 422


@pytest.mark.parametrize(
    "email",
    [
        "no-at-sign.example.com",
        "two@@example.com",
        "a@b@example.com",
        "@example.com",
        "alice@localhost",
        "ali ce@example.com",
        "",
        "a" * 64 + "@" + ".".join(["b" * 62, "b" * 61, "b" * 61]) + ".com",  # 255 characters
    ],
    ids=["no-at", "double-at", "two-ats", "empty-local", "domain-no-dot", "whitespace", "empty", "255-chars"],
)
async def test_2_1_1_invalid_email_rejected(client: httpx.AsyncClient, email: str) -> None:
    """2.1.1: malformed or over-long (more than 254 characters) emails -> 422."""
    response = await client.post(
        "/api/auth/register", json={"email": email, "username": "alice", "password": PASSWORD}
    )

    assert response.status_code == 422


async def test_2_1_1_email_of_254_chars_accepted(client: httpx.AsyncClient) -> None:
    """2.1.1: an email of exactly 254 characters is accepted."""
    email = "a" * 64 + "@" + ".".join(["b" * 61] * 3) + ".com"
    assert len(email) == 254

    user = await register(client, email=email)

    assert user["email"] == email


@pytest.mark.parametrize("missing", ["email", "username", "password"])
async def test_2_1_1_register_requires_all_fields(client: httpx.AsyncClient, missing: str) -> None:
    """2.1.1: email, username and password are all required."""
    body = {"email": "alice@example.com", "username": "alice", "password": PASSWORD}
    del body[missing]

    response = await client.post("/api/auth/register", json=body)

    assert response.status_code == 422


# ---------------------------------------------------------------- 2.1.2 Registration rules


@pytest.mark.parametrize(
    "second_email",
    ["alice@example.com", "ALICE@Example.com", " alice@example.com "],
    ids=["same", "different-case", "surrounding-spaces"],
)
async def test_2_1_2_email_must_be_unique(
    client: httpx.AsyncClient, make_client: ClientFactory, second_email: str
) -> None:
    """2.1.2: email is unique, case-insensitively -> 409 email_taken."""
    await register(client, email="alice@example.com", username="alice")

    response = await make_client().post(
        "/api/auth/register",
        json={"email": second_email, "username": "bob", "password": PASSWORD},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "email_taken"}


@pytest.mark.parametrize("second_username", ["Alice", "alice", "ALICE"])
async def test_2_1_2_username_must_be_unique(
    client: httpx.AsyncClient, make_client: ClientFactory, second_username: str
) -> None:
    """2.1.2: username is unique, case-insensitively -> 409 username_taken."""
    await register(client, email="alice@example.com", username="Alice")

    response = await make_client().post(
        "/api/auth/register",
        json={"email": "bob@example.com", "username": second_username, "password": PASSWORD},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "username_taken"}


async def test_2_1_2_failed_duplicate_does_not_sign_in(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.2: a rejected duplicate registration creates no session."""
    await register(client)
    other = make_client()

    response = await other.post(
        "/api/auth/register",
        json={"email": "alice@example.com", "username": "bob", "password": PASSWORD},
    )

    assert response.status_code == 409
    assert await me_status(other) == 401


@pytest.mark.parametrize("method", ["PATCH", "PUT"])
async def test_2_1_2_username_is_immutable(client: httpx.AsyncClient, method: str) -> None:
    """2.1.2: username is immutable; there is no endpoint that changes it."""
    user = await register(client, username="alice")

    response = await client.request(method, "/api/auth/me", json={"username": "mallory"})

    assert response.status_code in (404, 405)
    me = await client.get("/api/auth/me")
    assert me.json()["username"] == "alice"
    assert me.json() == user


async def test_2_1_2_no_email_verification_needed(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.2: email verification is not required; a new account can sign in at once."""
    await register(client)

    response = await login(make_client())

    assert response.status_code == 200


# ---------------------------------------------------------------- 2.1.3 Authentication


async def test_2_1_3_login_with_email_and_password(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3: sign in with email and password -> 200 User and a working session cookie."""
    user = await register(client)
    browser = make_client()

    response = await login(browser)

    assert response.status_code == 200
    assert response.json() == user
    session_set_cookie(response)
    me = await browser.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json() == user


async def test_2_1_3_login_email_is_case_insensitive(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3: the email is matched case-insensitively at sign in."""
    await register(client, email="alice@example.com")

    response = await login(make_client(), email="ALICE@Example.Com")

    assert response.status_code == 200


async def test_2_1_3_wrong_password_and_unknown_email_look_the_same(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3: wrong password and unknown email both -> 401 invalid_credentials, no cookie."""
    await register(client)

    wrong_password = await login(make_client(), password="not-the-password")  # noqa: S106
    unknown_email = await login(make_client(), email="nobody@example.com")

    for response in (wrong_password, unknown_email):
        assert response.status_code == 401
        assert response.json() == {"detail": "invalid_credentials"}
        assert not [h for h in response.headers.get_list("set-cookie") if h.startswith(f"{COOKIE_NAME}=")]


async def test_2_1_3_password_is_case_sensitive(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3: the password must match exactly (different case is rejected)."""
    await register(client, password="Secret-Pass")  # noqa: S106

    response = await login(make_client(), password="secret-pass")  # noqa: S106

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid_credentials"}


async def test_2_1_3_login_validation_error(client: httpx.AsyncClient) -> None:
    """2.1.3: a login body without a password is a validation error (422)."""
    response = await client.post("/api/auth/login", json={"email": "alice@example.com"})

    assert response.status_code == 422


async def test_2_1_3_cookie_is_httponly_lax_root_path(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3 / 2.2.4: the session cookie is HttpOnly, SameSite=Lax, Path=/."""
    await register(client)

    response = await login(make_client())

    attributes = cookie_attributes(session_set_cookie(response))
    assert "httponly" in attributes
    assert attributes.get("samesite", "").lower() == "lax"
    assert attributes.get("path") == "/"


@pytest.mark.parametrize("remember", [True, None], ids=["remember-true", "remember-default"])
async def test_2_1_3_remember_me_sets_persistent_cookie(
    client: httpx.AsyncClient, make_client: ClientFactory, remember: bool | None
) -> None:
    """2.1.3 / 3.5: remember=true (the default) -> cookie with Max-Age of the 30-day session lifetime."""
    await register(client)

    response = await login(make_client(), remember=remember)

    assert response.status_code == 200
    attributes = cookie_attributes(session_set_cookie(response))
    assert "max-age" in attributes
    max_age = int(attributes["max-age"])
    assert THIRTY_DAYS - 3600 <= max_age <= THIRTY_DAYS


async def test_2_1_3_no_remember_sets_browser_session_cookie(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3: remember=false -> cookie without Max-Age/Expires (ends when the browser closes), still works."""
    await register(client)
    browser = make_client()

    response = await login(browser, remember=False)

    assert response.status_code == 200
    attributes = cookie_attributes(session_set_cookie(response))
    assert "max-age" not in attributes
    assert "expires" not in attributes
    assert await me_status(browser) == 200


async def test_2_1_3_each_login_creates_a_separate_session(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3: every sign in creates a new session with its own token."""
    await register(client)
    first, second = make_client(), make_client()
    await login(first)
    await login(second)

    tokens = {session_token(client), session_token(first), session_token(second)}

    assert len(tokens) == 3


async def test_2_1_3_persistent_login_survives_browser_restart(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3 / 3.5: a fresh browser holding only the cookie value is still signed in."""
    user = await register(client)
    token = session_token(client)

    restarted = make_client()
    restarted.cookies.set(COOKIE_NAME, token)
    me = await restarted.get("/api/auth/me")

    assert me.status_code == 200
    assert me.json() == user


async def test_3_5_same_session_works_in_multiple_tabs(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """3.5: two tabs sharing the same cookie both work, concurrently and independently."""
    await register(client)
    tab = make_client()
    tab.cookies.set(COOKIE_NAME, session_token(client))

    assert await me_status(client) == 200
    assert await me_status(tab) == 200
    assert await me_status(client) == 200


async def test_2_1_3_logout_ends_only_current_session(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3: sign out logs out the current browser only; other sessions are not affected."""
    await register(client)
    other_browser = make_client()
    await login(other_browser)
    old_token = session_token(client)

    response = await client.post("/api/auth/logout")

    assert response.status_code == 204
    assert client.cookies.get(COOKIE_NAME) is None  # cookie cleared
    assert await me_status(client) == 401
    assert await me_status(other_browser) == 200

    # The server deleted the session: replaying the old cookie does not work.
    replay = make_client()
    replay.cookies.set(COOKIE_NAME, old_token)
    assert await me_status(replay) == 401


async def test_2_1_3_logout_then_login_again(client: httpx.AsyncClient) -> None:
    """2.1.3: after sign out the user can sign in again in the same browser."""
    await register(client)
    await client.post("/api/auth/logout")

    response = await login(client)

    assert response.status_code == 200
    assert await me_status(client) == 200


# ---------------------------------------------------------------- 401 on auth endpoints


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/auth/me"),
        ("POST", "/api/auth/logout"),
        ("POST", "/api/auth/password/change"),
        ("GET", "/api/sessions"),
        ("DELETE", "/api/sessions/1"),
    ],
)
async def test_2_1_3_auth_endpoints_require_session(
    client: httpx.AsyncClient, method: str, path: str
) -> None:
    """2.1.3 / 2.2.4: every *auth* endpoint returns 401 not_authenticated without a cookie."""
    body = {"current_password": PASSWORD, "new_password": "another-pass"} if path.endswith("change") else None

    response = await client.request(method, path, json=body)

    assert response.status_code == 401
    assert response.json() == {"detail": "not_authenticated"}


async def test_2_1_3_garbage_cookie_is_not_authenticated(client: httpx.AsyncClient) -> None:
    """2.1.3: an unknown session token is rejected with 401 not_authenticated."""
    client.cookies.set(COOKIE_NAME, "not-a-real-token")

    response = await client.get("/api/auth/me")

    assert response.status_code == 401
    assert response.json() == {"detail": "not_authenticated"}


# ---------------------------------------------------------------- CSRF (quality bar, cookie auth)


async def test_2_1_3_csrf_header_required_on_login(client: httpx.AsyncClient, app: FastAPI) -> None:
    """2.1.3 (CSRF): login without X-CSRF-Protection -> 403 csrf_check_failed, no cookie."""
    await register(client)
    async with bare_client(app) as attacker:
        response = await login(attacker)
        assert response.status_code == 403
        assert response.json() == {"detail": "csrf_check_failed"}
        assert attacker.cookies.get(COOKIE_NAME) is None

        # Control: the same request with the header succeeds.
        ok = await attacker.post(
            "/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD}, headers=CSRF_HEADERS
        )
        assert ok.status_code == 200


async def test_2_1_1_csrf_header_required_on_register(app: FastAPI) -> None:
    """2.1.1 (CSRF): register without the header -> 403 csrf_check_failed and no account created."""
    async with bare_client(app) as attacker:
        response = await attacker.post(
            "/api/auth/register",
            json={"email": "alice@example.com", "username": "alice", "password": PASSWORD},
        )
        assert response.status_code == 403
        assert response.json() == {"detail": "csrf_check_failed"}

        # No account was created: the same registration now succeeds.
        again = await attacker.post(
            "/api/auth/register",
            json={"email": "alice@example.com", "username": "alice", "password": PASSWORD},
            headers=CSRF_HEADERS,
        )
        assert again.status_code == 201


async def test_2_1_3_csrf_runs_before_validation(app: FastAPI) -> None:
    """2.1.3 (CSRF): the CSRF check runs before validation (an invalid body still gets 403)."""
    async with bare_client(app) as attacker:
        response = await attacker.post("/api/auth/login", json={})

    assert response.status_code == 403
    assert response.json() == {"detail": "csrf_check_failed"}


async def test_2_1_3_csrf_runs_before_authentication(app: FastAPI) -> None:
    """2.1.3 (CSRF): without cookie and header, logout is 403 (CSRF), not 401."""
    async with bare_client(app) as attacker:
        response = await attacker.post("/api/auth/logout")

    assert response.status_code == 403
    assert response.json() == {"detail": "csrf_check_failed"}


async def test_2_1_3_csrf_header_required_on_logout(client: httpx.AsyncClient, app: FastAPI) -> None:
    """2.1.3 (CSRF): logout with a valid cookie but no header -> 403, and the session stays valid."""
    await register(client)
    async with bare_client(app) as attacker:
        attacker.cookies.set(COOKIE_NAME, session_token(client))

        response = await attacker.post("/api/auth/logout")
        assert response.status_code == 403
        assert response.json() == {"detail": "csrf_check_failed"}

        # Safe methods do not need the header.
        assert await me_status(attacker) == 200
    assert await me_status(client) == 200


# ---------------------------------------------------------------- Rate limits (auth endpoints)


async def test_2_1_3_login_rate_limited_after_10_per_minute(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.3 (rate limit): the 11th login in 60 s -> 429 rate_limited with Retry-After; all attempts count."""
    await register(client)
    browser = make_client()
    for attempt in range(10):
        password = PASSWORD if attempt % 2 == 0 else "wrong-password"
        response = await login(browser, password=password)
        assert response.status_code in (200, 401), f"attempt {attempt + 1}: {response.status_code}"

    response = await login(browser)

    assert response.status_code == 429
    assert response.json() == {"detail": "rate_limited"}
    retry_after = int(response.headers["retry-after"])
    assert 0 < retry_after <= 60


async def test_2_1_1_register_rate_limited_after_10_per_minute(make_client: ClientFactory) -> None:
    """2.1.1 (rate limit): the 11th registration in 60 s -> 429 rate_limited with Retry-After."""
    for n in range(10):
        response = await make_client().post(
            "/api/auth/register",
            json={"email": f"user{n}@example.com", "username": f"user{n}", "password": PASSWORD},
        )
        assert response.status_code == 201, f"registration {n + 1}: {response.status_code}"

    response = await make_client().post(
        "/api/auth/register",
        json={"email": "user10@example.com", "username": "user10", "password": PASSWORD},
    )

    assert response.status_code == 429
    assert response.json() == {"detail": "rate_limited"}
    retry_after = int(response.headers["retry-after"])
    assert 0 < retry_after <= 60
