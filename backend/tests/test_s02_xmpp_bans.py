"""S02a acceptance tests: user-to-user bans over Jabber (XMPP), backend part.

Requirements: 2.3.5 (user-to-user ban: the banned user cannot contact the banner in any way; the friendship
ends) and 2.3.6 (personal messaging rule). Over XMPP only the ban half of 2.3.6 applies (ADR 0006).
Contract: docs/api.md, "S01 Jabber (XMPP)": `POST /internal/xmpp/may-contact` and the paragraph about
`POST :5280/chat_admin/ban` / `app.state.xmpp_admin.ban(a, b)`; "User bans" in the M05 section.

Test hooks (not public contract):
- Dev default `XMPP_INTERNAL_SECRET=dev-xmpp-secret` (the test container does not set it).
- `app.state.xmpp_admin` is replaced by a fake whose `ban(a, b)` records calls synchronously. The real call is
  fire-and-forget and never raises, so by the time the HTTP response arrives the fake has been called.

Registration is limited to 10 per 60 s per IP (fresh per test), so a test registers only a few users.
"""

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.helpers import bare_client, register

SECRET = "dev-xmpp-secret"  # noqa: S105  # dev default of XMPP_INTERNAL_SECRET
INTERNAL = {"X-Internal-Secret": SECRET}
MAY_CONTACT_URL = "/internal/xmpp/may-contact"


class FakeXmppAdmin:
    """Stands in for `app.state.xmpp_admin`; records `ban` and `end_user` calls."""

    def __init__(self) -> None:
        self.bans: list[tuple[str, str]] = []
        self.ended: list[tuple[str, bool]] = []

    def ban(self, a: str, b: str) -> None:
        self.bans.append((a, b))

    def end_user(self, username: str, *, purge: bool) -> None:
        self.ended.append((username, purge))

    async def status(self) -> dict[str, Any]:
        return {}


def detail(response: httpx.Response) -> Any:
    return response.json().get("detail")


async def may_contact(
    client: httpx.AsyncClient, sender: Any, recipient: Any, headers: dict[str, str] | None = None
) -> httpx.Response:
    return await client.post(
        MAY_CONTACT_URL,
        json={"sender": sender, "recipient": recipient},
        headers=INTERNAL if headers is None else headers,
    )


async def allowed(client: httpx.AsyncClient, sender: str, recipient: str) -> bool:
    response = await may_contact(client, sender, recipient)
    assert response.status_code == 200, (sender, recipient, response.text)
    body = response.json()
    assert set(body) == {"allowed"}, body
    assert isinstance(body["allowed"], bool), body
    result: bool = body["allowed"]
    return result


async def ban(client: httpx.AsyncClient, user_id: int) -> httpx.Response:
    return await client.post("/api/user-bans", json={"user_id": user_id})


async def make_friends(a: httpx.AsyncClient, b: httpx.AsyncClient, b_name: str, a_id: int) -> None:
    sent = await a.post("/api/friend-requests", json={"username": b_name})
    assert sent.status_code == 201, sent.text
    accepted = await b.post(f"/api/friend-requests/{a_id}/accept")
    assert accepted.status_code == 204, accepted.text


# --- 2.3.5: POST /internal/xmpp/may-contact, secret ---------------------------------------------------------


async def test_s02a_2_3_5_may_contact_without_secret_is_forbidden(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "alice")
    for headers in ({}, {"X-Internal-Secret": "wrong-secret"}, {"X-Internal-Secret": SECRET.upper()}):
        response = await may_contact(client, "alice", "bob", headers=headers)
        assert response.status_code == 403, (headers, response.text)
        assert response.json() == {"detail": "forbidden"}


async def test_s02a_2_3_5_may_contact_secret_is_checked_before_validation(client: httpx.AsyncClient) -> None:
    for headers in ({}, {"X-Internal-Secret": "wrong-secret"}):
        missing = await client.post(MAY_CONTACT_URL, json={"sender": "alice"}, headers=headers)
        assert missing.status_code == 403, missing.text
        assert missing.json() == {"detail": "forbidden"}
        too_long = await may_contact(client, "a" * 129, "bob", headers=headers)
        assert too_long.status_code == 403, too_long.text
        not_json = await client.post(MAY_CONTACT_URL, content=b"not json", headers=headers)
        assert not_json.status_code == 403, not_json.text
        assert not_json.json() == {"detail": "forbidden"}


async def test_s02a_2_3_5_may_contact_needs_no_csrf_header_or_cookie(app: FastAPI) -> None:
    async with bare_client(app) as bare:
        response = await may_contact(bare, "alice", "bob")
        assert response.status_code == 200, response.text
        assert response.json() == {"allowed": True}


async def test_s02a_2_3_5_may_contact_is_not_under_api(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api" + MAY_CONTACT_URL, json={"sender": "alice", "recipient": "bob"}, headers=INTERNAL
    )
    assert response.status_code == 404, response.text


# --- 2.3.5 / 2.3.6: may-contact decisions -------------------------------------------------------------------


async def test_s02a_2_3_5_allowed_when_no_ban(make_client: Callable[[], httpx.AsyncClient]) -> None:
    alice, bob = make_client(), make_client()
    await register(alice, "alice@example.com", "alice")
    await register(bob, "bob@example.com", "bob")
    assert await allowed(alice, "alice", "bob") is True
    assert await allowed(alice, "bob", "alice") is True


async def test_s02a_2_3_6_friendship_not_required_over_xmpp(
    make_client: Callable[[], httpx.AsyncClient],
) -> None:
    """Non-friends, no pending request: still allowed (2.3.6 friendship part is not applied over XMPP)."""
    alice, bob = make_client(), make_client()
    await register(alice, "alice@example.com", "alice")
    await register(bob, "bob@example.com", "bob")
    friends = await alice.get("/api/friends")
    assert friends.status_code == 200, friends.text
    assert friends.json() == []
    assert await allowed(alice, "alice", "bob") is True


async def test_s02a_2_3_5_friends_are_allowed(make_client: Callable[[], httpx.AsyncClient]) -> None:
    alice, bob = make_client(), make_client()
    a = await register(alice, "alice@example.com", "alice")
    await register(bob, "bob@example.com", "bob")
    await make_friends(alice, bob, "bob", a["id"])
    assert await allowed(alice, "alice", "bob") is True
    assert await allowed(alice, "bob", "alice") is True


async def test_s02a_2_3_5_denied_when_sender_banned_recipient(
    make_client: Callable[[], httpx.AsyncClient],
) -> None:
    alice, bob = make_client(), make_client()
    await register(alice, "alice@example.com", "alice")
    b = await register(bob, "bob@example.com", "bob")
    response = await ban(alice, b["id"])
    assert response.status_code == 204, response.text
    assert await allowed(alice, "alice", "bob") is False


async def test_s02a_2_3_5_denied_when_recipient_banned_sender(
    make_client: Callable[[], httpx.AsyncClient],
) -> None:
    """The banned user cannot contact the user who banned them in any way."""
    alice, bob = make_client(), make_client()
    await register(alice, "alice@example.com", "alice")
    b = await register(bob, "bob@example.com", "bob")
    assert (await ban(alice, b["id"])).status_code == 204
    assert await allowed(alice, "bob", "alice") is False


async def test_s02a_2_3_5_denied_when_friends_then_banned(
    make_client: Callable[[], httpx.AsyncClient],
) -> None:
    alice, bob = make_client(), make_client()
    a = await register(alice, "alice@example.com", "alice")
    b = await register(bob, "bob@example.com", "bob")
    await make_friends(alice, bob, "bob", a["id"])
    assert (await ban(bob, a["id"])).status_code == 204
    assert await allowed(alice, "alice", "bob") is False
    assert await allowed(alice, "bob", "alice") is False
    assert b["id"] != a["id"]


async def test_s02a_2_3_5_ban_does_not_affect_third_user(
    make_client: Callable[[], httpx.AsyncClient],
) -> None:
    alice, bob, carol = make_client(), make_client(), make_client()
    await register(alice, "alice@example.com", "alice")
    b = await register(bob, "bob@example.com", "bob")
    await register(carol, "carol@example.com", "carol")
    assert (await ban(alice, b["id"])).status_code == 204
    assert await allowed(alice, "carol", "alice") is True
    assert await allowed(alice, "bob", "carol") is True
    assert await allowed(alice, "alice", "carol") is True


async def test_s02a_2_3_5_names_match_case_insensitively(
    make_client: Callable[[], httpx.AsyncClient],
) -> None:
    alice, bob = make_client(), make_client()
    await register(alice, "alice@example.com", "Alice")
    b = await register(bob, "bob@example.com", "BoB")
    assert (await ban(alice, b["id"])).status_code == 204
    for sender, recipient in (("alice", "bob"), ("ALICE", "BOB"), ("Alice", "BoB"), ("bob", "alice")):
        assert await allowed(alice, sender, recipient) is False, (sender, recipient)


async def test_s02a_2_3_5_unknown_sender_or_recipient_is_allowed(
    make_client: Callable[[], httpx.AsyncClient],
) -> None:
    alice, bob = make_client(), make_client()
    await register(alice, "alice@example.com", "alice")
    b = await register(bob, "bob@example.com", "bob")
    assert (await ban(alice, b["id"])).status_code == 204
    assert await allowed(alice, "nobody", "alice") is True
    assert await allowed(alice, "alice", "nobody") is True
    assert await allowed(alice, "nobody", "ghost") is True


async def test_s02a_2_3_5_same_user_on_both_sides_is_allowed(client: httpx.AsyncClient) -> None:
    await register(client, "alice@example.com", "Alice")
    assert await allowed(client, "alice", "alice") is True
    assert await allowed(client, "ALICE", "alice") is True


async def test_s02a_2_3_5_allowed_again_after_unban(make_client: Callable[[], httpx.AsyncClient]) -> None:
    alice, bob = make_client(), make_client()
    await register(alice, "alice@example.com", "alice")
    b = await register(bob, "bob@example.com", "bob")
    assert (await ban(alice, b["id"])).status_code == 204
    assert await allowed(alice, "bob", "alice") is False
    unbanned = await alice.delete(f"/api/user-bans/{b['id']}")
    assert unbanned.status_code == 204, unbanned.text
    assert await allowed(alice, "bob", "alice") is True
    assert await allowed(alice, "alice", "bob") is True


async def test_s02a_2_3_5_mutual_ban_needs_both_unbans(make_client: Callable[[], httpx.AsyncClient]) -> None:
    alice, bob = make_client(), make_client()
    a = await register(alice, "alice@example.com", "alice")
    b = await register(bob, "bob@example.com", "bob")
    assert (await ban(alice, b["id"])).status_code == 204
    assert (await ban(bob, a["id"])).status_code == 204
    assert (await alice.delete(f"/api/user-bans/{b['id']}")).status_code == 204
    assert await allowed(alice, "alice", "bob") is False
    assert (await bob.delete(f"/api/user-bans/{a['id']}")).status_code == 204
    assert await allowed(alice, "alice", "bob") is True


# --- may-contact validation ---------------------------------------------------------------------------------


async def test_s02a_may_contact_rejects_missing_fields(client: httpx.AsyncClient) -> None:
    body: dict[str, Any]
    for body in ({"sender": "alice"}, {"recipient": "bob"}, {}):
        response = await client.post(MAY_CONTACT_URL, json=body, headers=INTERNAL)
        assert response.status_code == 422, (body, response.text)


async def test_s02a_may_contact_length_boundary_128(client: httpx.AsyncClient) -> None:
    at_limit = await may_contact(client, "a" * 128, "b" * 128)
    assert at_limit.status_code == 200, at_limit.text
    assert at_limit.json() == {"allowed": True}
    for sender, recipient in (("a" * 129, "bob"), ("alice", "b" * 129)):
        over = await may_contact(client, sender, recipient)
        assert over.status_code == 422, over.text


async def test_s02a_may_contact_rejects_non_string_fields(client: httpx.AsyncClient) -> None:
    for sender, recipient in ((1, "bob"), ("alice", None), (["alice"], "bob"), ("alice", {"x": 1})):
        response = await may_contact(client, sender, recipient)
        assert response.status_code == 422, (sender, recipient, response.text)


# --- 2.3.5: a committed ban reaches the Jabber server -------------------------------------------------------


async def test_s02a_2_3_5_ban_calls_xmpp_admin_ban_once_with_both_users(
    app: FastAPI, make_client: Callable[[], httpx.AsyncClient]
) -> None:
    """The ban ends the friendship, also on the Jabber contact lists (order of a/b is not in the contract)."""
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    alice, bob = make_client(), make_client()
    await register(alice, "alice@example.com", "Alice")
    b = await register(bob, "bob@example.com", "BoB")
    response = await ban(alice, b["id"])
    assert response.status_code == 204, response.text
    assert len(fake.bans) == 1, fake.bans
    assert sorted(name.lower() for name in fake.bans[0]) == ["alice", "bob"]


async def test_s02a_2_3_5_xmpp_admin_ban_sends_lowercased_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """The client class lowercases (as `end_user` does): Prosody gets XMPP local parts."""
    from app.xmpp import XmppAdmin

    sent: list[tuple[str, dict[str, Any]]] = []

    async def fake_post(_: XmppAdmin, path: str, payload: dict[str, Any], what: str) -> None:
        sent.append((path, payload))

    monkeypatch.setattr(XmppAdmin, "_post", fake_post)
    admin = XmppAdmin("http://xmpp:5280", "secret")
    admin.ban("Alice", "BoB")
    await asyncio.sleep(0)
    assert sent == [("/ban", {"a": "alice", "b": "bob"})]


async def test_s02a_2_3_5_ban_of_friend_calls_xmpp_admin_ban(
    app: FastAPI, make_client: Callable[[], httpx.AsyncClient]
) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    alice, bob = make_client(), make_client()
    a = await register(alice, "alice@example.com", "alice")
    await register(bob, "bob@example.com", "bob")
    await make_friends(alice, bob, "bob", a["id"])
    assert (await ban(bob, a["id"])).status_code == 204
    assert len(fake.bans) == 1, fake.bans
    assert sorted(fake.bans[0]) == ["alice", "bob"]


async def test_s02a_2_3_5_banning_self_does_not_call_xmpp_admin(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    me = await register(client, "alice@example.com", "alice")
    response = await ban(client, me["id"])
    assert response.status_code == 409, response.text
    assert detail(response) == "cannot_target_self"
    assert fake.bans == []


async def test_s02a_2_3_5_banning_unknown_user_does_not_call_xmpp_admin(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    await register(client, "alice@example.com", "alice")
    response = await ban(client, 999_999)
    assert response.status_code == 404, response.text
    assert detail(response) == "user_not_found"
    assert fake.bans == []


async def test_s02a_2_3_5_unauthenticated_ban_does_not_call_xmpp_admin(
    app: FastAPI, make_client: Callable[[], httpx.AsyncClient]
) -> None:
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    bob, anonymous = make_client(), make_client()
    b = await register(bob, "bob@example.com", "bob")
    response = await ban(anonymous, b["id"])
    assert response.status_code == 401, response.text
    assert fake.bans == []


async def test_s02a_2_3_5_unban_does_not_call_xmpp_admin_ban(
    app: FastAPI, make_client: Callable[[], httpx.AsyncClient]
) -> None:
    """Unbanning restores nothing on either side."""
    fake = FakeXmppAdmin()
    app.state.xmpp_admin = fake
    alice, bob = make_client(), make_client()
    await register(alice, "alice@example.com", "alice")
    b = await register(bob, "bob@example.com", "bob")
    assert (await ban(alice, b["id"])).status_code == 204
    assert (await alice.delete(f"/api/user-bans/{b['id']}")).status_code == 204
    assert len(fake.bans) == 1, fake.bans
