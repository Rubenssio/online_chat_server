"""Contacts: friends, friend requests, user-to-user bans (requirements 2.3.1-2.3.6; docs/api.md M05).

Everything that changes the relation of two users (request, accept, decline, unfriend, ban, unban) first takes
an exclusive transaction-level advisory lock for that pair, so such requests run one at a time per pair.
Dialog writes take the same lock in shared mode (`lock_pair(..., shared=True)`): they run in parallel with
each other, but never across a ban, so no message lands after a ban has committed (3.6).
"""

import unicodedata
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import ColumnElement, and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app import ratelimit
from app.api.rooms import Db, Hub, Id, UserRef
from app.api.users import hold_users, lock_pair, ordered
from app.auth import Auth
from app.models import FriendRequest, Friendship, User, UserBan
from app.realtime import Realtime

router = APIRouter(tags=["contacts"])

PairState = Literal["active", "not_friends", "blocked"]


# ---- pairs -------------------------------------------------------------------------------------------


def _friendship_where(x: int, y: int) -> ColumnElement[bool]:
    a, b = ordered(x, y)
    return and_(Friendship.user_a_id == a, Friendship.user_b_id == b)


def _ban_between(x: int, y: int) -> ColumnElement[bool]:
    return or_(
        and_(UserBan.banner_id == x, UserBan.banned_id == y),
        and_(UserBan.banner_id == y, UserBan.banned_id == x),
    )


async def is_blocked(db: AsyncSession, x: int, y: int) -> bool:
    """Either side has banned the other."""
    return await db.scalar(select(UserBan.banner_id).where(_ban_between(x, y)).limit(1)) is not None


async def are_friends(db: AsyncSession, x: int, y: int) -> bool:
    return await db.scalar(select(Friendship.user_a_id).where(_friendship_where(x, y))) is not None


async def pair_state(db: AsyncSession, x: int, y: int) -> PairState:
    if await is_blocked(db, x, y):
        return "blocked"
    return "active" if await are_friends(db, x, y) else "not_friends"


def contacts_changed(hub: Realtime, *user_ids: int) -> None:
    """Refetch hint (no data) for the users whose contacts changed; send after the commit."""
    hub.notify(user_ids, {"type": "contacts_changed"})


def _error(code: int, detail: str) -> HTTPException:
    return HTTPException(code, detail)


# ---- input / output ----------------------------------------------------------------------------------


def _clean_request_text(value: str) -> str:
    value = value.strip()
    if len(value) > 500:
        raise ValueError("text must be at most 500 characters")
    if any(unicodedata.category(ch) == "Cc" and ch != "\n" for ch in value):
        raise ValueError("text must not contain control characters other than newline")
    return value


class FriendRequestCreate(BaseModel):
    username: Annotated[str, Field(max_length=64)]
    text: Annotated[str, AfterValidator(_clean_request_text)] = ""


class UserBanCreate(BaseModel):
    user_id: Annotated[int, Field(ge=1, le=2**63 - 1)]


class FriendOut(BaseModel):
    user: UserRef
    since: datetime


class FriendRequestOut(BaseModel):
    user: UserRef
    text: str
    created_at: datetime


class FriendRequests(BaseModel):
    incoming: list[FriendRequestOut]
    outgoing: list[FriendRequestOut]


class RequestResult(BaseModel):
    status: Literal["pending", "friends"]


class UserBanOut(BaseModel):
    user: UserRef
    created_at: datetime


async def _make_friends(db: AsyncSession, x: int, y: int) -> None:
    """Friendship for the pair, and no request left either way. The caller holds the pair lock."""
    a, b = ordered(x, y)
    await db.execute(insert(Friendship).values(user_a_id=a, user_b_id=b).on_conflict_do_nothing())
    await _delete_requests(db, x, y)


async def _delete_requests(db: AsyncSession, x: int, y: int) -> None:
    await db.execute(
        delete(FriendRequest).where(
            or_(
                and_(FriendRequest.from_id == x, FriendRequest.to_id == y),
                and_(FriendRequest.from_id == y, FriendRequest.to_id == x),
            )
        )
    )


# ---- friends -----------------------------------------------------------------------------------------


@router.get("/friends")
async def list_friends(auth: Auth, db: Db) -> list[FriendOut]:
    me = auth.user.id
    other = aliased(User)
    rows = await db.execute(
        select(other.id, other.username, Friendship.created_at)
        .select_from(Friendship)
        .join(
            other,
            or_(
                and_(Friendship.user_a_id == me, other.id == Friendship.user_b_id),
                and_(Friendship.user_b_id == me, other.id == Friendship.user_a_id),
            ),
        )
        .order_by(func.lower(other.username), other.id)
    )
    return [FriendOut(user=UserRef(id=uid, username=name), since=since) for uid, name, since in rows.all()]


@router.delete("/friends/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_friend(user_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    me = auth.user.id
    await lock_pair(db, me, user_id)
    deleted = await db.scalar(
        delete(Friendship).where(_friendship_where(me, user_id)).returning(Friendship.user_a_id)
    )
    if deleted is None:
        raise _error(status.HTTP_404_NOT_FOUND, "friend_not_found")
    await db.commit()
    contacts_changed(hub, me, user_id)


# ---- requests ----------------------------------------------------------------------------------------


@router.get("/friend-requests")
async def list_requests(auth: Auth, db: Db) -> FriendRequests:
    me = auth.user.id

    async def side(mine: ColumnElement[bool], other_id: InstrumentedAttribute[int]) -> list[FriendRequestOut]:
        rows = await db.execute(
            select(User.id, User.username, FriendRequest.text, FriendRequest.created_at)
            .select_from(FriendRequest)
            .join(User, User.id == other_id)
            .where(mine)
            .order_by(FriendRequest.created_at.desc(), User.id.desc())
        )
        return [
            FriendRequestOut(user=UserRef(id=uid, username=name), text=text, created_at=at)
            for uid, name, text, at in rows.all()
        ]

    return FriendRequests(
        incoming=await side(FriendRequest.to_id == me, FriendRequest.from_id),
        outgoing=await side(FriendRequest.from_id == me, FriendRequest.to_id),
    )


@router.post("/friend-requests", status_code=status.HTTP_201_CREATED)
async def send_request(
    body: FriendRequestCreate, auth: Auth, db: Db, hub: Hub, limiter: ratelimit.Limiter
) -> RequestResult:
    me = auth.user.id
    ratelimit.enforce(limiter, ratelimit.FRIEND_REQUEST, me)
    name = body.username.strip().lower()
    target = await db.scalar(select(User).where(func.lower(User.username) == name))
    if target is None:
        raise _error(status.HTTP_404_NOT_FOUND, "user_not_found")
    if target.id == me:
        raise _error(status.HTTP_409_CONFLICT, "cannot_target_self")
    await lock_pair(db, me, target.id)
    if not await hold_users(db, me, target.id):
        raise _error(status.HTTP_404_NOT_FOUND, "user_not_found")
    if await is_blocked(db, me, target.id):
        raise _error(status.HTTP_403_FORBIDDEN, "blocked")
    if await are_friends(db, me, target.id):
        raise _error(status.HTTP_409_CONFLICT, "already_friends")
    reverse = await db.scalar(
        select(FriendRequest.from_id).where(FriendRequest.from_id == target.id, FriendRequest.to_id == me)
    )
    if reverse is not None:
        # Both asked: that is a confirmation from each side (2.3.3).
        await _make_friends(db, me, target.id)
        result = RequestResult(status="friends")
    else:
        await db.execute(
            insert(FriendRequest).values(from_id=me, to_id=target.id, text=body.text).on_conflict_do_nothing()
        )
        result = RequestResult(status="pending")
    await db.commit()
    contacts_changed(hub, me, target.id)
    return result


@router.post("/friend-requests/{user_id}/accept", status_code=status.HTTP_204_NO_CONTENT)
async def accept_request(user_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    me = auth.user.id
    await lock_pair(db, me, user_id)
    # A deleted sender's request went with the account (cascade): then it is simply not found.
    await hold_users(db, me, user_id)
    found = await db.scalar(
        select(FriendRequest.from_id).where(FriendRequest.from_id == user_id, FriendRequest.to_id == me)
    )
    if found is None:
        raise _error(status.HTTP_404_NOT_FOUND, "request_not_found")
    # A ban deletes requests under the same lock, so a request that still exists means nobody is blocked.
    await _make_friends(db, me, user_id)
    await db.commit()
    contacts_changed(hub, me, user_id)


@router.delete("/friend-requests/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_request(user_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    """Decline an incoming request, or cancel an outgoing one (at most one exists per pair)."""
    me = auth.user.id
    await lock_pair(db, me, user_id)
    deleted = await db.scalar(
        delete(FriendRequest)
        .where(
            or_(
                and_(FriendRequest.from_id == user_id, FriendRequest.to_id == me),
                and_(FriendRequest.from_id == me, FriendRequest.to_id == user_id),
            )
        )
        .returning(FriendRequest.from_id)
    )
    if deleted is None:
        raise _error(status.HTTP_404_NOT_FOUND, "request_not_found")
    await db.commit()
    contacts_changed(hub, me, user_id)


# ---- user bans ---------------------------------------------------------------------------------------


@router.get("/user-bans")
async def list_bans(auth: Auth, db: Db) -> list[UserBanOut]:
    rows = await db.execute(
        select(User.id, User.username, UserBan.created_at)
        .join(User, User.id == UserBan.banned_id)
        .where(UserBan.banner_id == auth.user.id)
        .order_by(UserBan.created_at.desc(), User.id.desc())
    )
    return [UserBanOut(user=UserRef(id=uid, username=name), created_at=at) for uid, name, at in rows.all()]


@router.post("/user-bans", status_code=status.HTTP_204_NO_CONTENT)
async def ban_user(body: UserBanCreate, request: Request, auth: Auth, db: Db, hub: Hub) -> None:
    me = auth.user.id
    target_id = body.user_id
    if target_id == me:
        raise _error(status.HTTP_409_CONFLICT, "cannot_target_self")
    await lock_pair(db, me, target_id)
    if not await hold_users(db, me, target_id):
        raise _error(status.HTTP_404_NOT_FOUND, "user_not_found")
    await db.execute(insert(UserBan).values(banner_id=me, banned_id=target_id).on_conflict_do_nothing())
    # The friendship ends and nothing is pending either way (2.3.5). The dialog stays, frozen.
    await db.execute(delete(Friendship).where(_friendship_where(me, target_id)))
    await _delete_requests(db, me, target_id)
    target_name = await db.scalar(select(User.username).where(User.id == target_id))
    await db.commit()
    contacts_changed(hub, me, target_id)
    # The friendship ends over Jabber too (S02a); Prosody refuses their stanzas from now on in any case.
    if target_name is not None:
        request.app.state.xmpp_admin.ban(auth.user.username, target_name)


@router.delete("/user-bans/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unban_user(user_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    me = auth.user.id
    await lock_pair(db, me, user_id)
    deleted = await db.scalar(
        delete(UserBan)
        .where(UserBan.banner_id == me, UserBan.banned_id == user_id)
        .returning(UserBan.banner_id)
    )
    if deleted is None:
        raise _error(status.HTTP_404_NOT_FOUND, "ban_not_found")
    await db.commit()
    contacts_changed(hub, me, user_id)
