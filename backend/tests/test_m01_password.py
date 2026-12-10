"""M01 acceptance tests: password change, forgot password and reset (requirement 2.1.4).

Contract: docs/api.md, "M01 Accounts and sessions". Hashed storage (2.1.4) is not observable through
the API and is not tested here.
"""

from collections.abc import Callable
from email.message import EmailMessage

import httpx
import pytest
from fastapi import FastAPI

from tests.helpers import (
    COOKIE_NAME,
    PASSWORD,
    bare_client,
    login,
    mail_text,
    me_status,
    register,
    reset_token_from,
    session_token,
)

ClientFactory = Callable[[], httpx.AsyncClient]
NEW_PASSWORD = "brand-new-pass"  # noqa: S105


async def change_password(client: httpx.AsyncClient, current: str, new: str) -> httpx.Response:
    return await client.post(
        "/api/auth/password/change", json={"current_password": current, "new_password": new}
    )


async def forgot(client: httpx.AsyncClient, email: str) -> httpx.Response:
    return await client.post("/api/auth/password/forgot", json={"email": email})


async def reset(client: httpx.AsyncClient, token: str, new_password: str = NEW_PASSWORD) -> httpx.Response:
    return await client.post("/api/auth/password/reset", json={"token": token, "new_password": new_password})


async def issue_reset_token(client: httpx.AsyncClient, outbox: list[EmailMessage], email: str) -> str:
    response = await forgot(client, email)
    assert response.status_code == 202
    assert outbox, "no reset mail was sent"
    return reset_token_from(outbox[-1])


# ---------------------------------------------------------------- password change


async def test_2_1_4_change_password(client: httpx.AsyncClient, make_client: ClientFactory) -> None:
    """2.1.4: a signed-in user changes the password; old stops working, new works."""
    await register(client)

    response = await change_password(client, PASSWORD, NEW_PASSWORD)

    assert response.status_code == 204
    old = await login(make_client(), password=PASSWORD)
    assert old.status_code == 401
    assert old.json() == {"detail": "invalid_credentials"}
    assert (await login(make_client(), password=NEW_PASSWORD)).status_code == 200


async def test_2_1_4_change_password_keeps_all_sessions(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.4: after a password change the current and the other sessions stay valid."""
    await register(client)
    other_browser = make_client()
    await login(other_browser)

    response = await change_password(client, PASSWORD, NEW_PASSWORD)

    assert response.status_code == 204
    assert await me_status(client) == 200
    assert await me_status(other_browser) == 200


async def test_2_1_4_change_password_wrong_current(
    client: httpx.AsyncClient, make_client: ClientFactory
) -> None:
    """2.1.4: a wrong current password -> 400 invalid_current_password; password unchanged."""
    await register(client)

    response = await change_password(client, "wrong-password", NEW_PASSWORD)

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_current_password"}
    assert (await login(make_client(), password=PASSWORD)).status_code == 200
    assert (await login(make_client(), password=NEW_PASSWORD)).status_code == 401


@pytest.mark.parametrize("new_password", ["a" * 7, "a" * 129], ids=["7-chars", "129-chars"])
async def test_2_1_4_change_password_validates_new(
    client: httpx.AsyncClient, make_client: ClientFactory, new_password: str
) -> None:
    """2.1.4: the new password follows the 8..128 rule (422 otherwise); password unchanged."""
    await register(client)

    response = await change_password(client, PASSWORD, new_password)

    assert response.status_code == 422
    assert (await login(make_client(), password=PASSWORD)).status_code == 200


async def test_2_1_4_change_password_requires_csrf_header(client: httpx.AsyncClient, app: FastAPI) -> None:
    """2.1.4 (CSRF): password change with a cookie but without the header -> 403, password unchanged."""
    await register(client)
    async with bare_client(app) as attacker:
        attacker.cookies.set(COOKIE_NAME, session_token(client))
        response = await change_password(attacker, PASSWORD, NEW_PASSWORD)

    assert response.status_code == 403
    assert response.json() == {"detail": "csrf_check_failed"}
    assert (await change_password(client, PASSWORD, "third-password")).status_code == 204


async def test_2_1_4_change_password_rate_limited(client: httpx.AsyncClient) -> None:
    """2.1.4 (rate limit): the 11th password change in 60 s -> 429 rate_limited with Retry-After."""
    await register(client)
    for attempt in range(10):
        response = await change_password(client, "wrong-password", NEW_PASSWORD)
        assert response.status_code == 400, f"attempt {attempt + 1}"

    response = await change_password(client, "wrong-password", NEW_PASSWORD)

    assert response.status_code == 429
    assert response.json() == {"detail": "rate_limited"}
    assert 0 < int(response.headers["retry-after"]) <= 60


# ---------------------------------------------------------------- forgot password


async def test_2_1_4_forgot_password_sends_reset_link(
    client: httpx.AsyncClient, make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4: forgot password for a registered email -> 202 and one mail with the reset link."""
    await register(client, email="alice@example.com")
    anonymous = make_client()

    response = await forgot(anonymous, "alice@example.com")

    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"dev_mailbox_url"}
    assert body["dev_mailbox_url"] is None or isinstance(body["dev_mailbox_url"], str)
    assert len(outbox) == 1
    assert "alice@example.com" in str(outbox[0]["To"])
    assert "/reset-password?token=" in mail_text(outbox[0])
    assert reset_token_from(outbox[0])


async def test_2_1_4_forgot_password_unknown_email_looks_the_same(
    client: httpx.AsyncClient, make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4: an unknown email gets the same 202 body but no mail (no account enumeration)."""
    await register(client, email="alice@example.com")

    known = await forgot(make_client(), "alice@example.com")
    outbox.clear()
    unknown = await forgot(make_client(), "nobody@example.com")

    assert unknown.status_code == 202
    assert unknown.json() == known.json()
    assert outbox == []


async def test_2_1_4_forgot_password_email_is_case_insensitive(
    client: httpx.AsyncClient, make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4: the email in forgot password is normalised (trimmed, lowercased) like everywhere else."""
    await register(client, email="alice@example.com")

    response = await forgot(make_client(), " ALICE@Example.com ")

    assert response.status_code == 202
    assert len(outbox) == 1
    assert "alice@example.com" in str(outbox[0]["To"]).lower()


async def test_2_1_4_forgot_password_rate_limited(make_client: ClientFactory) -> None:
    """2.1.4 (rate limit): the 6th forgot-password request in 15 min -> 429 rate_limited with Retry-After."""
    for attempt in range(5):
        response = await forgot(make_client(), f"nobody{attempt}@example.com")
        assert response.status_code == 202, f"attempt {attempt + 1}"

    response = await forgot(make_client(), "nobody@example.com")

    assert response.status_code == 429
    assert response.json() == {"detail": "rate_limited"}
    assert 0 < int(response.headers["retry-after"]) <= 15 * 60


# ---------------------------------------------------------------- reset password


async def test_2_1_4_reset_password_with_mailed_token(
    client: httpx.AsyncClient, make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4: the mailed token resets the password; the old one stops working."""
    await register(client)
    anonymous = make_client()
    token = await issue_reset_token(anonymous, outbox, "alice@example.com")

    response = await reset(anonymous, token)

    assert response.status_code == 204
    assert (await login(make_client(), password=PASSWORD)).status_code == 401
    assert (await login(make_client(), password=NEW_PASSWORD)).status_code == 200


async def test_2_1_4_reset_token_is_single_use(
    client: httpx.AsyncClient, make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4: a reset token works once; the second use -> 400 invalid_or_expired_token."""
    await register(client)
    anonymous = make_client()
    token = await issue_reset_token(anonymous, outbox, "alice@example.com")
    assert (await reset(anonymous, token)).status_code == 204

    response = await reset(anonymous, token, "yet-another-pass")

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_or_expired_token"}
    assert (await login(make_client(), password=NEW_PASSWORD)).status_code == 200


@pytest.mark.parametrize("token", ["not-a-real-token", "x"], ids=["unknown", "short"])
async def test_2_1_4_reset_with_bad_token(
    client: httpx.AsyncClient, make_client: ClientFactory, token: str
) -> None:
    """2.1.4: an unknown token -> 400 invalid_or_expired_token; the password is unchanged."""
    await register(client)

    response = await reset(make_client(), token)

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_or_expired_token"}
    assert (await login(make_client(), password=PASSWORD)).status_code == 200


async def test_2_1_4_reset_signs_out_all_sessions(
    client: httpx.AsyncClient, make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4: a password reset signs out every session of the user."""
    await register(client)
    other_browser = make_client()
    await login(other_browser)
    token = await issue_reset_token(make_client(), outbox, "alice@example.com")

    response = await reset(make_client(), token)

    assert response.status_code == 204
    assert await me_status(client) == 401
    assert await me_status(other_browser) == 401


async def test_2_1_4_reset_only_affects_token_owner(
    client: httpx.AsyncClient, make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4: resetting Alice's password does not touch Bob's password or sessions."""
    await register(client, email="alice@example.com", username="alice")
    bob = make_client()
    await register(bob, email="bob@example.com", username="bob")
    token = await issue_reset_token(make_client(), outbox, "alice@example.com")

    assert (await reset(make_client(), token)).status_code == 204

    assert await me_status(bob) == 200
    assert (await login(make_client(), email="bob@example.com", password=PASSWORD)).status_code == 200


async def test_2_1_4_reset_validates_new_password(
    client: httpx.AsyncClient, make_client: ClientFactory, outbox: list[EmailMessage]
) -> None:
    """2.1.4: the new password in a reset follows the 8..128 rule -> 422; password unchanged."""
    await register(client)
    token = await issue_reset_token(make_client(), outbox, "alice@example.com")

    response = await reset(make_client(), token, "a" * 7)

    assert response.status_code == 422
    assert (await login(make_client(), password=PASSWORD)).status_code == 200


async def test_2_1_4_reset_rate_limited(make_client: ClientFactory) -> None:
    """2.1.4 (rate limit): the 11th reset in 60 s -> 429 rate_limited with Retry-After."""
    for attempt in range(10):
        response = await reset(make_client(), f"bogus-{attempt}")
        assert response.status_code == 400, f"attempt {attempt + 1}"

    response = await reset(make_client(), "bogus")

    assert response.status_code == 429
    assert response.json() == {"detail": "rate_limited"}
    assert 0 < int(response.headers["retry-after"]) <= 60
