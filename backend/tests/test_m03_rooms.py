"""M03 acceptance tests: room creation, properties, public catalog, join/leave, edit and delete.

Requirements: 2.4.1 creation, 2.4.2 properties and unique names, 2.4.3 public catalog and search,
2.4.5 joining and leaving, 2.4.6 room deletion, 2.4.7 (owner-only edit/delete), plus authentication and
CSRF on every room route.
Contract: docs/api.md, "M03 Rooms".

The helpers at the top are shared by the other `test_m03_*` files (import them from here).
Each user is a separate browser from `make_client`. Registration is rate limited (10 per 60 s per IP,
fresh per test), so a test registers at most 10 users.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tests.helpers import bare_client, register

ClientFactory = Callable[[], httpx.AsyncClient]
Json = dict[str, Any]

ROOM_KEYS = {"id", "name", "description", "visibility", "owner", "member_count", "created_at", "my_role"}
MEMBER_KEYS = {"id", "username", "role", "joined_at"}
BAN_KEYS = {"user", "banned_by", "created_at"}
INVITATION_KEYS = {"room", "invited_by", "created_at"}


# --- shared helpers ------------------------------------------------------------------------------


@dataclass
class Person:
    """A registered user signed in on their own browser."""

    http: httpx.AsyncClient
    id: int
    username: str

    @property
    def ref(self) -> Json:
        """The `UserRef` object for this user."""
        return {"id": self.id, "username": self.username}


async def person(make_client: ClientFactory, username: str) -> Person:
    """Register `username` (email `<lowercased username>@example.com`) on a new browser."""
    http = make_client()
    user = await register(http, f"{username.lower()}@example.com", username)
    return Person(http, user["id"], user["username"])


async def people(make_client: ClientFactory, *usernames: str) -> list[Person]:
    return [await person(make_client, name) for name in usernames]


def expect(response: httpx.Response, status: int, detail: str | None = None) -> Any:
    """Assert the status (and the error code, if given); return the JSON body or None."""
    assert response.status_code == status, (
        f"{response.request.method} {response.request.url.path}: expected {status}, "
        f"got {response.status_code}: {response.text}"
    )
    if detail is not None:
        assert response.json() == {"detail": detail}, response.text
    return response.json() if response.content else None


def is_iso_datetime(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


async def create_room(
    owner: Person, name: str, description: str | None = None, visibility: str | None = None
) -> Json:
    body: Json = {"name": name}
    if description is not None:
        body["description"] = description
    if visibility is not None:
        body["visibility"] = visibility
    room: Json = expect(await owner.http.post("/api/rooms", json=body), 201)
    return room


async def get_room(who: Person, room_id: int) -> httpx.Response:
    return await who.http.get(f"/api/rooms/{room_id}")


async def join(who: Person, room_id: int) -> httpx.Response:
    return await who.http.post(f"/api/rooms/{room_id}/join")


async def joined(who: Person, room_id: int) -> Json:
    """Join and assert success; returns the Room."""
    room: Json = expect(await join(who, room_id), 200)
    return room


async def leave(who: Person, room_id: int) -> httpx.Response:
    return await who.http.post(f"/api/rooms/{room_id}/leave")


async def invite(who: Person, room_id: int, username: str) -> httpx.Response:
    return await who.http.post(f"/api/rooms/{room_id}/invitations", json={"username": username})


async def ban(who: Person, room_id: int, user_id: int) -> httpx.Response:
    return await who.http.post(f"/api/rooms/{room_id}/bans", json={"user_id": user_id})


async def unban(who: Person, room_id: int, user_id: int) -> httpx.Response:
    return await who.http.delete(f"/api/rooms/{room_id}/bans/{user_id}")


async def remove_member(who: Person, room_id: int, user_id: int) -> httpx.Response:
    return await who.http.delete(f"/api/rooms/{room_id}/members/{user_id}")


async def make_admin(who: Person, room_id: int, user_id: int) -> httpx.Response:
    return await who.http.put(f"/api/rooms/{room_id}/admins/{user_id}")


async def remove_admin(who: Person, room_id: int, user_id: int) -> httpx.Response:
    return await who.http.delete(f"/api/rooms/{room_id}/admins/{user_id}")


async def member_list(who: Person, room_id: int) -> list[Json]:
    members: list[Json] = expect(await who.http.get(f"/api/rooms/{room_id}/members"), 200)
    return members


async def roles(who: Person, room_id: int) -> dict[str, str]:
    """username -> role, as seen by `who` (a member)."""
    return {m["username"]: m["role"] for m in await member_list(who, room_id)}


async def ban_list(who: Person, room_id: int) -> list[Json]:
    bans: list[Json] = expect(await who.http.get(f"/api/rooms/{room_id}/bans"), 200)
    return bans


async def invitation_list(who: Person) -> list[Json]:
    invitations: list[Json] = expect(await who.http.get("/api/invitations"), 200)
    return invitations


async def my_rooms(who: Person) -> list[Json]:
    rooms: list[Json] = expect(await who.http.get("/api/rooms/mine"), 200)
    return rooms


async def my_room_ids(who: Person) -> list[int]:
    return [room["id"] for room in await my_rooms(who)]


async def catalog(who: Person, **params: str | int) -> Json:
    page: Json = expect(await who.http.get("/api/rooms", params=params), 200)
    assert set(page) == {"items", "total"}, page
    return page


async def catalog_names(who: Person, **params: str | int) -> list[str]:
    return [room["name"] for room in (await catalog(who, **params))["items"]]


async def member_count(who: Person, room_id: int) -> int:
    room: Json = expect(await get_room(who, room_id), 200)
    count: int = room["member_count"]
    return count


def assert_room_object(room: Json) -> None:
    assert set(room) == ROOM_KEYS, room
    assert isinstance(room["id"], int)
    assert room["visibility"] in {"public", "private"}
    assert set(room["owner"]) == {"id", "username"}
    assert room["my_role"] in {"owner", "admin", "member", None}
    assert is_iso_datetime(room["created_at"]), room["created_at"]


# --- 2.4.1 creation ------------------------------------------------------------------------------


async def test_2_4_1_any_user_creates_room_and_becomes_owner(make_client: ClientFactory) -> None:
    """2.4.1: any registered user may create a room; the creator is its owner and only member."""
    alice = await person(make_client, "alice")
    room = await create_room(alice, "general", "Classic chat")

    assert_room_object(room)
    assert room["name"] == "general"
    assert room["description"] == "Classic chat"
    assert room["visibility"] == "public"  # default
    assert room["owner"] == alice.ref
    assert room["member_count"] == 1
    assert room["my_role"] == "owner"

    assert expect(await get_room(alice, room["id"]), 200) == room
    members = await member_list(alice, room["id"])
    assert len(members) == 1
    assert set(members[0]) == MEMBER_KEYS
    assert members[0]["id"] == alice.id
    assert members[0]["username"] == "alice"
    assert members[0]["role"] == "owner"
    assert is_iso_datetime(members[0]["joined_at"])
    assert await my_room_ids(alice) == [room["id"]]


async def test_2_4_1_create_private_room(make_client: ClientFactory) -> None:
    """2.4.1 / 2.4.2: visibility may be set to private at creation."""
    alice = await person(make_client, "alice")
    room = await create_room(alice, "core-team", visibility="private")
    assert room["visibility"] == "private"
    assert room["my_role"] == "owner"
    assert room["member_count"] == 1
    assert room["description"] == ""  # default


async def test_2_4_1_several_users_may_each_create_rooms(make_client: ClientFactory) -> None:
    """2.4.1: any registered user (not only the first) may create rooms, and more than one."""
    alice, bob = await people(make_client, "alice", "bob")
    await create_room(alice, "room-one")
    await create_room(alice, "room-two")
    bobs = await create_room(bob, "room-three", visibility="private")
    assert bobs["owner"] == bob.ref
    assert len(await my_room_ids(alice)) == 2
    assert await my_room_ids(bob) == [bobs["id"]]


# --- 2.4.2 properties and field rules ------------------------------------------------------------


async def test_2_4_2_name_and_description_are_trimmed(make_client: ClientFactory) -> None:
    """2.4.2 field rules: name and description are trimmed; a blank description becomes ""."""
    alice = await person(make_client, "alice")
    room = await create_room(alice, "  General Chat  ", "  hello  ")
    assert room["name"] == "General Chat"
    assert room["description"] == "hello"
    other = await create_room(alice, "random", "   ")
    assert other["description"] == ""


@pytest.mark.parametrize(
    "name", ["abc", "x" * 64, "ж" * 64, "Room #1 (100%)"], ids=["3", "64", "64-utf8", "symbols"]
)
async def test_2_4_2_valid_names_accepted(make_client: ClientFactory, name: str) -> None:
    """2.4.2 boundaries: 3 and 64 characters (counted as characters, not bytes) are accepted."""
    alice = await person(make_client, "alice")
    room = await create_room(alice, name)
    assert room["name"] == name


@pytest.mark.parametrize(
    "name",
    [
        "ab",
        "x" * 65,
        "  ab  ",
        "",
        "   ",
        "bad\nname",
        "bad\tname",
        "bad\x07name",
        "lobby\u200b",
        "\u202elobby",
    ],
    ids=["2", "65", "2-after-trim", "empty", "blank", "newline", "tab", "bell", "zero-width", "rtl-override"],
)
async def test_2_4_2_invalid_names_rejected(make_client: ClientFactory, name: str) -> None:
    """2.4.2 boundaries: fewer than 3 or more than 64 characters (after trimming), or control characters
    -> 422, and nothing is created."""
    alice = await person(make_client, "alice")
    expect(await alice.http.post("/api/rooms", json={"name": name}), 422)
    assert await my_rooms(alice) == []


async def test_2_4_2_name_is_required(make_client: ClientFactory) -> None:
    """2.4.2: a room has a name; a body without one -> 422."""
    alice = await person(make_client, "alice")
    expect(await alice.http.post("/api/rooms", json={"description": "no name"}), 422)


async def test_2_4_2_description_length_boundary(make_client: ClientFactory) -> None:
    """2.4.2 field rules: description at most 500 characters."""
    alice = await person(make_client, "alice")
    room = await create_room(alice, "long-desc", "d" * 500)
    assert room["description"] == "d" * 500
    expect(await alice.http.post("/api/rooms", json={"name": "too-long", "description": "d" * 501}), 422)


@pytest.mark.parametrize("visibility", ["secret", "PUBLIC", ""])
async def test_2_4_2_invalid_visibility_rejected(make_client: ClientFactory, visibility: str) -> None:
    """2.4.2: visibility is exactly "public" or "private"."""
    alice = await person(make_client, "alice")
    expect(await alice.http.post("/api/rooms", json={"name": "room", "visibility": visibility}), 422)


async def test_2_4_2_room_names_unique_case_insensitively(make_client: ClientFactory) -> None:
    """2.4.2 / 5: room names are unique, case-insensitively, across all users and visibilities;
    the name is stored as typed."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "General")
    assert room["name"] == "General"

    for taken in ("General", "general", "GENERAL", "  general  "):
        expect(await bob.http.post("/api/rooms", json={"name": taken}), 409, "room_name_taken")
    expect(
        await bob.http.post("/api/rooms", json={"name": "general", "visibility": "private"}),
        409,
        "room_name_taken",
    )
    # A private room's name is taken too.
    await create_room(alice, "Secret", visibility="private")
    expect(await bob.http.post("/api/rooms", json={"name": "secret"}), 409, "room_name_taken")
    assert await my_rooms(bob) == []


# --- 2.4.3 public catalog ------------------------------------------------------------------------


async def test_2_4_3_catalog_lists_only_public_rooms(make_client: ClientFactory) -> None:
    """2.4.3 / 2.4.4: the catalog shows public rooms with name, description and member count; private
    rooms never appear, not even for their own members."""
    alice, bob = await people(make_client, "alice", "bob")
    public = await create_room(alice, "lobby", "Say hi")
    await create_room(alice, "hidden", "Top secret", visibility="private")

    for viewer in (alice, bob):
        page = await catalog(viewer)
        assert page["total"] == 1
        assert [room["name"] for room in page["items"]] == ["lobby"]
        item = page["items"][0]
        assert_room_object(item)
        assert item["id"] == public["id"]
        assert item["description"] == "Say hi"
        assert item["member_count"] == 1
        assert item["owner"] == alice.ref
    assert (await catalog(alice))["items"][0]["my_role"] == "owner"
    assert (await catalog(bob))["items"][0]["my_role"] is None


async def test_2_4_3_catalog_member_count_follows_joins_and_leaves(make_client: ClientFactory) -> None:
    """2.4.3: the catalog shows the current number of members."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    await joined(carol, room["id"])
    assert (await catalog(alice))["items"][0]["member_count"] == 3
    expect(await leave(bob, room["id"]), 204)
    assert (await catalog(alice))["items"][0]["member_count"] == 2


async def test_2_4_3_catalog_order_member_count_then_name(make_client: ClientFactory) -> None:
    """2.4.3 / contract: catalog order is member_count descending, then name."""
    alice, bob = await people(make_client, "alice", "bob")
    rooms = {name: await create_room(alice, name) for name in ("room-d", "room-c", "room-b", "room-a")}
    await joined(bob, rooms["room-b"]["id"])
    await joined(bob, rooms["room-c"]["id"])
    assert await catalog_names(bob) == ["room-b", "room-c", "room-a", "room-d"]


async def test_2_4_3_catalog_search_name_and_description_case_insensitive(make_client: ClientFactory) -> None:
    """2.4.3: simple search; case-insensitive substring of name or description; total counts matches."""
    alice = await person(make_client, "alice")
    await create_room(alice, "engineering", "backend talk")
    await create_room(alice, "random", "Engine noises")
    await create_room(alice, "music", "tunes")
    await create_room(alice, "engine-room", "secret", visibility="private")

    page = await catalog(alice, q="ENGINE")
    assert sorted(room["name"] for room in page["items"]) == ["engineering", "random"]
    assert page["total"] == 2
    assert await catalog_names(alice, q="Tune") == ["music"]
    assert await catalog_names(alice, q="nothing-like-this") == []
    assert (await catalog(alice, q="nothing-like-this"))["total"] == 0


async def test_2_4_3_catalog_search_percent_and_underscore_are_literal(make_client: ClientFactory) -> None:
    """2.4.3 / contract: `%` and `_` in q are matched literally, not as SQL wildcards."""
    alice = await person(make_client, "alice")
    await create_room(alice, "100% fun")
    await create_room(alice, "a_b room")
    await create_room(alice, "axb room")
    await create_room(alice, "plain", "with_underscore in description")

    assert await catalog_names(alice, q="%") == ["100% fun"]
    assert await catalog_names(alice, q="a_b") == ["a_b room"]
    assert sorted(await catalog_names(alice, q="_")) == ["a_b room", "plain"]
    assert await catalog_names(alice, q="0%") == ["100% fun"]


async def test_2_4_3_catalog_query_length_boundary(make_client: ClientFactory) -> None:
    """Contract: q is at most 100 characters."""
    alice = await person(make_client, "alice")
    await catalog(alice, q="q" * 100)
    expect(await alice.http.get("/api/rooms", params={"q": "q" * 101}), 422)


async def test_2_4_3_catalog_limit_offset_total(make_client: ClientFactory) -> None:
    """Contract: limit/offset page through the ordered catalog; total counts all matches."""
    alice = await person(make_client, "alice")
    for name in ("room-1", "room-2", "room-3", "room-4", "room-5"):
        await create_room(alice, name)

    first = await catalog(alice, limit=2)
    assert [r["name"] for r in first["items"]] == ["room-1", "room-2"]
    assert first["total"] == 5
    second = await catalog(alice, limit=2, offset=2)
    assert [r["name"] for r in second["items"]] == ["room-3", "room-4"]
    last = await catalog(alice, limit=2, offset=4)
    assert [r["name"] for r in last["items"]] == ["room-5"]
    assert last["total"] == 5
    beyond = await catalog(alice, offset=10)
    assert beyond == {"items": [], "total": 5}
    searched = await catalog(alice, q="room-", limit=1, offset=1)
    assert [r["name"] for r in searched["items"]] == ["room-2"]
    assert searched["total"] == 5


async def test_2_4_3_catalog_default_limit_is_50(make_client: ClientFactory) -> None:
    """Contract: limit defaults to 50 and may be at most 100."""
    alice = await person(make_client, "alice")
    # Room creation is limited to 10 per minute per user (M10), so six owners share the 51 rooms.
    owners = [alice] + [await person(make_client, f"owner{i}") for i in range(5)]
    for n in range(51):
        await create_room(owners[n // 10], f"room-{n:03d}")
    page = await catalog(alice)
    assert len(page["items"]) == 50
    assert page["total"] == 51
    assert len((await catalog(alice, limit=100))["items"]) == 51


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 101}, {"limit": -1}, {"offset": -1}, {"limit": "x"}], ids=str
)
async def test_2_4_3_catalog_invalid_paging_rejected(
    make_client: ClientFactory, params: dict[str, Any]
) -> None:
    """Contract boundaries: limit 1-100, offset >= 0; anything else -> 422."""
    alice = await person(make_client, "alice")
    expect(await alice.http.get("/api/rooms", params=params), 422)


# --- room view and my rooms ----------------------------------------------------------------------


async def test_2_4_3_public_room_visible_to_non_member(make_client: ClientFactory) -> None:
    """2.4.3: a public room can be viewed by any signed-in user; my_role is null for a non-member."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby", "hi")
    seen = expect(await get_room(bob, room["id"]), 200)
    assert_room_object(seen)
    assert seen["my_role"] is None
    assert seen["name"] == "lobby"
    assert seen["member_count"] == 1


async def test_2_4_2_unknown_room_is_404(make_client: ClientFactory) -> None:
    """Contract: a room that does not exist -> 404 room_not_found on view and join."""
    alice = await person(make_client, "alice")
    expect(await get_room(alice, 999999), 404, "room_not_found")
    expect(await join(alice, 999999), 404, "room_not_found")


async def test_2_4_5_my_rooms_lists_memberships_by_name_case_insensitive(make_client: ClientFactory) -> None:
    """Contract: /rooms/mine lists every room the caller is a member of, public and private, ordered by
    name case-insensitively; rooms the caller is not in are absent."""
    alice, bob = await people(make_client, "alice", "bob")
    beta = await create_room(alice, "beta")
    alpha = await create_room(bob, "Alpha", visibility="private")
    await create_room(bob, "gamma")  # alice is not a member
    delta = await create_room(bob, "Delta")
    await joined(alice, delta["id"])
    expect(await invite(bob, alpha["id"], "alice"), 204)
    await joined(alice, alpha["id"])

    mine = await my_rooms(alice)
    assert [room["name"] for room in mine] == ["Alpha", "beta", "Delta"]
    assert {room["id"]: room["my_role"] for room in mine} == {
        alpha["id"]: "member",
        beta["id"]: "owner",
        delta["id"]: "member",
    }
    for room in mine:
        assert_room_object(room)


# --- 2.4.5 joining and leaving -------------------------------------------------------------------


async def test_2_4_5_user_joins_public_room_freely(make_client: ClientFactory) -> None:
    """2.4.5 / 2.4.3: any authenticated user may join a public room."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")

    seen = await joined(bob, room["id"])
    assert_room_object(seen)
    assert seen["my_role"] == "member"
    assert seen["member_count"] == 2
    assert await my_room_ids(bob) == [room["id"]]
    assert await roles(alice, room["id"]) == {"alice": "owner", "bob": "member"}


async def test_2_4_5_joining_again_is_a_no_op(make_client: ClientFactory) -> None:
    """Contract: joining a room one is already in -> 200, nothing changes (owner included)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    again = await joined(bob, room["id"])
    assert again["member_count"] == 2
    assert again["my_role"] == "member"
    owner_again = await joined(alice, room["id"])
    assert owner_again["my_role"] == "owner"
    assert owner_again["member_count"] == 2


async def test_2_4_5_member_leaves_freely_and_may_rejoin(make_client: ClientFactory) -> None:
    """2.4.5: users may leave rooms freely; leaving is not a ban, so they can join again."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])

    expect(await leave(bob, room["id"]), 204)
    assert await my_room_ids(bob) == []
    after = expect(await get_room(bob, room["id"]), 200)
    assert after["my_role"] is None
    assert after["member_count"] == 1
    assert await roles(alice, room["id"]) == {"alice": "owner"}
    assert await ban_list(alice, room["id"]) == []

    assert (await joined(bob, room["id"]))["my_role"] == "member"


async def test_2_4_5_private_room_member_leaves_and_loses_access(make_client: ClientFactory) -> None:
    """2.4.5 / 2.4.4: leaving a private room makes it invisible again; rejoining needs a new invitation."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "core", visibility="private")
    expect(await invite(alice, room["id"], "bob"), 204)
    await joined(bob, room["id"])

    expect(await leave(bob, room["id"]), 204)
    expect(await get_room(bob, room["id"]), 404, "room_not_found")
    expect(await join(bob, room["id"]), 404, "room_not_found")


async def test_2_4_5_owner_cannot_leave_own_room(make_client: ClientFactory) -> None:
    """2.4.5: the owner cannot leave their own room (they may only delete it)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    expect(await leave(alice, room["id"]), 409, "owner_cannot_leave")
    seen = expect(await get_room(alice, room["id"]), 200)
    assert seen["my_role"] == "owner"
    assert seen["member_count"] == 2
    assert await my_room_ids(alice) == [room["id"]]


async def test_2_4_5_leave_when_not_a_member_is_403(make_client: ClientFactory) -> None:
    """Contract: leaving a public room one is not in -> 403 not_a_member; a private one -> 404."""
    alice, bob = await people(make_client, "alice", "bob")
    public = await create_room(alice, "lobby")
    private = await create_room(alice, "core", visibility="private")
    expect(await leave(bob, public["id"]), 403, "not_a_member")
    expect(await leave(bob, private["id"]), 404, "room_not_found")


# --- 2.4.7 owner-only: edit settings -------------------------------------------------------------


async def test_2_4_7_owner_edits_name_description_visibility(make_client: ClientFactory) -> None:
    """2.4.7 / 4.5 settings: the owner may edit name, description and visibility; fields left out keep
    their value; the change is visible to everyone."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby", "old")
    await joined(bob, room["id"])

    edited = expect(await alice.http.patch(f"/api/rooms/{room['id']}", json={"description": "  new  "}), 200)
    assert_room_object(edited)
    assert edited["name"] == "lobby"
    assert edited["description"] == "new"
    assert edited["my_role"] == "owner"

    edited = expect(await alice.http.patch(f"/api/rooms/{room['id']}", json={"name": "Lounge"}), 200)
    assert edited["name"] == "Lounge"
    assert edited["description"] == "new"
    seen = expect(await get_room(bob, room["id"]), 200)
    assert (seen["name"], seen["description"], seen["my_role"]) == ("Lounge", "new", "member")


async def test_2_4_7_rename_to_taken_name_is_409(make_client: ClientFactory) -> None:
    """2.4.2 / contract: renaming to another room's name (any case) -> 409 room_name_taken; changing the
    case of the room's own name is allowed."""
    alice = await person(make_client, "alice")
    room = await create_room(alice, "lobby")
    await create_room(alice, "General")
    expect(
        await alice.http.patch(f"/api/rooms/{room['id']}", json={"name": "general"}), 409, "room_name_taken"
    )
    assert expect(await get_room(alice, room["id"]), 200)["name"] == "lobby"

    renamed = expect(await alice.http.patch(f"/api/rooms/{room['id']}", json={"name": "LOBBY"}), 200)
    assert renamed["name"] == "LOBBY"


@pytest.mark.parametrize(
    "body",
    [
        {"name": "ab"},
        {"name": "x" * 65},
        {"name": "a\nb c"},
        {"description": "d" * 501},
        {"visibility": "hidden"},
    ],
    ids=["short-name", "long-name", "control-char", "long-description", "bad-visibility"],
)
async def test_2_4_2_edit_validates_fields(make_client: ClientFactory, body: Json) -> None:
    """2.4.2 field rules apply to edits too -> 422 and nothing changes."""
    alice = await person(make_client, "alice")
    room = await create_room(alice, "lobby", "desc")
    expect(await alice.http.patch(f"/api/rooms/{room['id']}", json=body), 422)
    after = expect(await get_room(alice, room["id"]), 200)
    assert (after["name"], after["description"], after["visibility"]) == ("lobby", "desc", "public")


async def test_2_4_7_only_owner_edits_room(make_client: ClientFactory) -> None:
    """2.4.7: editing is an owner action; an admin or member -> 403 not_owner."""
    alice, bob, dave = await people(make_client, "alice", "bob", "dave")
    room = await create_room(alice, "lobby", "desc")
    await joined(bob, room["id"])
    await joined(dave, room["id"])
    expect(await make_admin(alice, room["id"], dave.id), 204)

    for who in (dave, bob):
        expect(await who.http.patch(f"/api/rooms/{room['id']}", json={"name": "hijacked"}), 403, "not_owner")
    assert expect(await get_room(alice, room["id"]), 200)["name"] == "lobby"


async def test_2_4_7_non_member_cannot_edit(make_client: ClientFactory) -> None:
    """2.4.7 / 2.4.4: a non-member cannot edit; a private room does not exist for them (404)."""
    alice, eve = await people(make_client, "alice", "eve")
    public = await create_room(alice, "lobby")
    private = await create_room(alice, "core", visibility="private")
    response = await eve.http.patch(f"/api/rooms/{public['id']}", json={"name": "hijacked"})
    expect(response, 403)
    assert response.json()["detail"] in {"not_a_member", "not_owner"}
    expect(
        await eve.http.patch(f"/api/rooms/{private['id']}", json={"name": "hijacked"}), 404, "room_not_found"
    )


async def test_2_4_4_making_room_private_hides_it_and_keeps_members(make_client: ClientFactory) -> None:
    """2.4.4 / contract: public -> private keeps members; the room leaves the catalog and becomes
    invisible (404) to non-members, who can no longer join."""
    alice, bob, eve = await people(make_client, "alice", "bob", "eve")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])

    edited = expect(await alice.http.patch(f"/api/rooms/{room['id']}", json={"visibility": "private"}), 200)
    assert edited["visibility"] == "private"
    assert edited["member_count"] == 2
    assert await catalog_names(eve) == []
    expect(await get_room(eve, room["id"]), 404, "room_not_found")
    expect(await join(eve, room["id"]), 404, "room_not_found")
    assert expect(await get_room(bob, room["id"]), 200)["my_role"] == "member"
    assert await my_room_ids(bob) == [room["id"]]


async def test_2_4_3_making_room_public_lists_it_in_catalog(make_client: ClientFactory) -> None:
    """2.4.3 / contract: private -> public puts the room in the catalog and anyone may join."""
    alice, eve = await people(make_client, "alice", "eve")
    room = await create_room(alice, "core", visibility="private")
    expect(await alice.http.patch(f"/api/rooms/{room['id']}", json={"visibility": "public"}), 200)
    assert await catalog_names(eve) == ["core"]
    assert (await joined(eve, room["id"]))["my_role"] == "member"


# --- 2.4.6 / 2.4.7 room deletion -----------------------------------------------------------------


async def test_2_4_6_owner_deletes_room(make_client: ClientFactory) -> None:
    """2.4.6 / 2.4.7: the owner deletes the room; it is gone for everyone (view, catalog, my rooms,
    join, members)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])

    expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 204)
    for who in (alice, bob):
        expect(await get_room(who, room["id"]), 404, "room_not_found")
        expect(await who.http.get(f"/api/rooms/{room['id']}/members"), 404, "room_not_found")
        expect(await join(who, room["id"]), 404, "room_not_found")
        assert await my_room_ids(who) == []
        assert (await catalog(who)) == {"items": [], "total": 0}
    expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 404, "room_not_found")


async def test_2_4_6_deletion_removes_bans_and_invitations_and_frees_name(make_client: ClientFactory) -> None:
    """2.4.6 / contract: deleting a room deletes its memberships, bans and invitations; the name is free
    again and a new room with it starts with no bans."""
    alice, bob, carol = await people(make_client, "alice", "bob", "carol")
    room = await create_room(alice, "lobby")
    expect(await ban(alice, room["id"], bob.id), 204)
    private = await create_room(alice, "core", visibility="private")
    expect(await invite(alice, private["id"], "carol"), 204)
    assert len(await invitation_list(carol)) == 1

    expect(await alice.http.delete(f"/api/rooms/{room['id']}"), 204)
    expect(await alice.http.delete(f"/api/rooms/{private['id']}"), 204)
    assert await invitation_list(carol) == []
    expect(await join(carol, private["id"]), 404, "room_not_found")

    again = await create_room(alice, "lobby")
    assert again["id"] != room["id"]
    assert await ban_list(alice, again["id"]) == []
    assert (await joined(bob, again["id"]))["my_role"] == "member"


async def test_2_4_7_only_owner_deletes_room(make_client: ClientFactory) -> None:
    """2.4.7: delete room is an owner action; an admin or member -> 403 not_owner; the room survives."""
    alice, bob, dave = await people(make_client, "alice", "bob", "dave")
    room = await create_room(alice, "lobby")
    await joined(bob, room["id"])
    await joined(dave, room["id"])
    expect(await make_admin(alice, room["id"], dave.id), 204)

    for who in (dave, bob):
        expect(await who.http.delete(f"/api/rooms/{room['id']}"), 403, "not_owner")
    assert expect(await get_room(alice, room["id"]), 200)["member_count"] == 3


async def test_2_4_7_non_member_cannot_delete(make_client: ClientFactory) -> None:
    """2.4.7: a non-member cannot delete a public room (403) and cannot see a private one (404)."""
    alice, eve = await people(make_client, "alice", "eve")
    public = await create_room(alice, "lobby")
    private = await create_room(alice, "core", visibility="private")
    response = await eve.http.delete(f"/api/rooms/{public['id']}")
    expect(response, 403)
    assert response.json()["detail"] in {"not_a_member", "not_owner"}
    expect(await eve.http.delete(f"/api/rooms/{private['id']}"), 404, "room_not_found")
    assert len(await my_room_ids(alice)) == 2


# --- authentication and CSRF on every route ------------------------------------------------------

ROUTES: list[tuple[str, str, Json | None]] = [
    ("POST", "/api/rooms", {"name": "new-room"}),
    ("GET", "/api/rooms", None),
    ("GET", "/api/rooms/mine", None),
    ("GET", "/api/rooms/{room}", None),
    ("PATCH", "/api/rooms/{room}", {"description": "x"}),
    ("DELETE", "/api/rooms/{room}", None),
    ("POST", "/api/rooms/{room}/join", None),
    ("POST", "/api/rooms/{room}/leave", None),
    ("GET", "/api/rooms/{room}/members", None),
    ("DELETE", "/api/rooms/{room}/members/{user}", None),
    ("GET", "/api/rooms/{room}/bans", None),
    ("POST", "/api/rooms/{room}/bans", {"user_id": 0}),
    ("DELETE", "/api/rooms/{room}/bans/{user}", None),
    ("PUT", "/api/rooms/{room}/admins/{user}", None),
    ("DELETE", "/api/rooms/{room}/admins/{user}", None),
    ("POST", "/api/rooms/{room}/invitations", {"username": "alice"}),
    ("GET", "/api/invitations", None),
    ("DELETE", "/api/invitations/{room}", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
async def test_m03_every_route_requires_authentication(
    make_client: ClientFactory, method: str, path: str, body: Json | None
) -> None:
    """Quality bar / contract: every M03 route is *auth*: no session -> 401 not_authenticated, even for
    an existing public room."""
    alice = await person(make_client, "alice")
    room = await create_room(alice, "lobby")
    anonymous = make_client()
    if body is not None and "user_id" in body:
        body = {"user_id": alice.id}
    url = path.format(room=room["id"], user=alice.id)
    expect(await anonymous.request(method, url, json=body), 401, "not_authenticated")
    assert expect(await get_room(alice, room["id"]), 200)["description"] == ""


async def test_m03_mutations_require_csrf_header(app: FastAPI, make_client: ClientFactory) -> None:
    """Contract (CSRF): a signed-in request without X-CSRF-Protection -> 403 csrf_check_failed and has
    no effect (create, join, delete)."""
    alice, bob = await people(make_client, "alice", "bob")
    room = await create_room(alice, "lobby")

    async with bare_client(app) as cross_site:
        cross_site.cookies = alice.http.cookies
        expect(await cross_site.post("/api/rooms", json={"name": "forged"}), 403, "csrf_check_failed")
        expect(await cross_site.delete(f"/api/rooms/{room['id']}"), 403, "csrf_check_failed")
        cross_site.cookies = bob.http.cookies
        expect(await cross_site.post(f"/api/rooms/{room['id']}/join"), 403, "csrf_check_failed")

    assert await my_room_ids(alice) == [room["id"]]
    assert await my_room_ids(bob) == []
