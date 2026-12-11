"""Chat rooms: create, catalog, join/leave, roles, bans, invitations (requirements 2.4.x; docs/api.md M03).

Authorization lives here, next to each route: `load_room` decides whether the room is visible to the caller
(private rooms do not exist for non-members), then `require_role` checks the role. Every request that changes
membership, roles, bans or invitations locks the room row first, so such requests on one room run one at a
time and cannot interleave (for example a join racing a ban).
"""

import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import ColumnElement, Select, and_, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import ratelimit
from app.api.users import hold_users, lock_pair
from app.auth import Auth
from app.db import get_session
from app.files import FileStore
from app.models import Attachment, Message, Room, RoomBan, RoomInvitation, RoomMember, User, UserBan
from app.realtime import Realtime

router = APIRouter(tags=["rooms"])

Db = Annotated[AsyncSession, Depends(get_session)]
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]
Role = Literal["owner", "admin", "member"]
Visibility = Literal["public", "private"]
# Rows of (room, owner name, member count, caller is_admin); is_admin is None for non-members
# (outer join), which the stubs cannot express.
RoomRows = Select[Room, str, int, bool]
_RANK: dict[Role, int] = {"member": 0, "admin": 1, "owner": 2}


def get_hub(request: Request) -> Realtime:
    hub: Realtime = request.app.state.realtime
    return hub


Hub = Annotated[Realtime, Depends(get_hub)]


# ---- input -------------------------------------------------------------------------------------------


def _clean_name(value: str) -> str:
    value = value.strip()
    if not 3 <= len(value) <= 64:
        raise ValueError("name must be 3 to 64 characters")
    # Cc: control characters. Cf: invisible format characters (zero-width, direction overrides), which
    # would let two different names look the same.
    if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in value):
        raise ValueError("name must not contain control or invisible characters")
    return value


def _clean_description(value: str) -> str:
    value = value.strip()
    if len(value) > 500:
        raise ValueError("description must be at most 500 characters")
    return value


Name = Annotated[str, AfterValidator(_clean_name)]
Description = Annotated[str, AfterValidator(_clean_description)]


class RoomCreate(BaseModel):
    name: Name
    description: Description = ""
    visibility: Visibility = "public"


class RoomPatch(BaseModel):
    name: Name | None = None
    description: Description | None = None
    visibility: Visibility | None = None


class BanCreate(BaseModel):
    user_id: Annotated[int, Field(ge=1, le=2**63 - 1)]


class InvitationCreate(BaseModel):
    username: Annotated[str, Field(max_length=64)]


# ---- output ------------------------------------------------------------------------------------------


class UserRef(BaseModel):
    id: int
    username: str


class RoomOut(BaseModel):
    id: int
    name: str
    description: str
    visibility: Visibility
    owner: UserRef
    member_count: int
    created_at: datetime
    my_role: Role | None


class RoomPage(BaseModel):
    items: list[RoomOut]
    total: int


class MemberOut(BaseModel):
    id: int
    username: str
    role: Role
    joined_at: datetime


class BanOut(BaseModel):
    user: UserRef
    banned_by: UserRef | None
    created_at: datetime


class InvitationRoom(BaseModel):
    id: int
    name: str
    description: str


class InvitationOut(BaseModel):
    room: InvitationRoom
    invited_by: UserRef | None
    created_at: datetime


def _error(code: int, detail: str) -> HTTPException:
    return HTTPException(code, detail)


_MEMBER_COUNT = (
    select(func.count()).where(RoomMember.room_id == Room.id).correlate(Room).scalar_subquery().label("n")
)


def _rooms_select(me: int) -> RoomRows:
    mine = aliased(RoomMember)
    return (
        select(Room, User.username, _MEMBER_COUNT, mine.is_admin)
        .join(User, User.id == Room.owner_id)
        .outerjoin(mine, and_(mine.room_id == Room.id, mine.user_id == me))
    )


def _role(room: Room, me: int, is_admin: bool | None) -> Role | None:
    if room.owner_id == me:
        return "owner"
    if is_admin is None:
        return None
    return "admin" if is_admin else "member"


async def _rooms_out(db: AsyncSession, stmt: RoomRows, me: int) -> list[RoomOut]:
    rows = (await db.execute(stmt)).all()
    return [
        RoomOut(
            id=room.id,
            name=room.name,
            description=room.description,
            visibility="public" if room.is_public else "private",
            owner=UserRef(id=room.owner_id, username=owner_name),
            member_count=count,
            created_at=room.created_at,
            my_role=_role(room, me, is_admin),
        )
        for room, owner_name, count, is_admin in rows
    ]


async def _room_out(db: AsyncSession, room_id: int, me: int) -> RoomOut:
    rooms = await _rooms_out(db, _rooms_select(me).where(Room.id == room_id), me)
    return rooms[0]


# ---- access ------------------------------------------------------------------------------------------


@dataclass
class Access:
    room: Room
    member: RoomMember | None
    me: int

    @property
    def role(self) -> Role | None:
        if self.member is None:
            return None
        return _role(self.room, self.me, self.member.is_admin)


async def load_room(
    db: AsyncSession,
    room_id: int,
    me: int,
    *,
    lock: bool = False,
    shared_lock: bool = False,
    allow_invited: bool = False,
) -> Access:
    """The room if the caller may see it, else 404.

    `lock` takes the room row lock for a membership/role/ban change. `shared_lock` (FOR SHARE) is for
    message writes: they run in parallel with each other but wait for, and block, membership changes, so
    nobody posts in a room after their ban has committed.
    """
    if lock or shared_lock:
        stmt = select(Room).where(Room.id == room_id).with_for_update(read=shared_lock and not lock)
        room = await db.scalar(stmt)
        if room is None:
            raise _error(status.HTTP_404_NOT_FOUND, "room_not_found")
        # Safe as a second statement: membership changes and deletion need the room lock we now hold.
        member = await db.scalar(
            select(RoomMember).where(RoomMember.room_id == room_id, RoomMember.user_id == me)
        )
    else:
        # Unlocked: one statement, so both come from one snapshot. Two statements could see the room before
        # a concurrent deletion commits and the (cascaded) membership after it: not_a_member instead of 404.
        row = (
            await db.execute(
                select(Room, RoomMember)
                .outerjoin(RoomMember, (RoomMember.room_id == Room.id) & (RoomMember.user_id == me))
                .where(Room.id == room_id)
            )
        ).one_or_none()
        if row is None:
            raise _error(status.HTTP_404_NOT_FOUND, "room_not_found")
        room = row[0]
        member: RoomMember | None = row[1]
    if not room.is_public and member is None:
        invited = allow_invited and await _invitation_exists(db, room_id, me)
        if not invited:
            raise _error(status.HTTP_404_NOT_FOUND, "room_not_found")
    return Access(room=room, member=member, me=me)


def require_role(access: Access, needed: Role) -> None:
    role = access.role
    if role is None:
        raise _error(status.HTTP_403_FORBIDDEN, "not_a_member")
    if _RANK[role] < _RANK[needed]:
        raise _error(status.HTTP_403_FORBIDDEN, "not_owner" if needed == "owner" else "not_admin")


async def _invitation_exists(db: AsyncSession, room_id: int, user_id: int) -> bool:
    found = await db.scalar(
        select(RoomInvitation.user_id).where(
            RoomInvitation.room_id == room_id, RoomInvitation.user_id == user_id
        )
    )
    return found is not None


async def _get_member(db: AsyncSession, room_id: int, user_id: int) -> RoomMember | None:
    return await db.scalar(
        select(RoomMember).where(RoomMember.room_id == room_id, RoomMember.user_id == user_id)
    )


async def member_ids(db: AsyncSession, room_id: int) -> list[int]:
    return list(await db.scalars(select(RoomMember.user_id).where(RoomMember.room_id == room_id)))


async def _room_changed(db: AsyncSession, hub: Realtime, room_id: int) -> None:
    """Tell every current member to refetch the room (after the change is committed)."""
    hub.notify(await member_ids(db, room_id), {"type": "room_changed", "room_id": room_id})


def notify_room_removed(hub: Realtime, user_ids: list[int], room_id: int, reason: str) -> None:
    hub.notify(user_ids, {"type": "room_removed", "room_id": room_id, "reason": reason})


def notify_invitations_changed(hub: Realtime, user_ids: list[int]) -> None:
    hub.notify(user_ids, {"type": "invitations_changed"})


# ---- rooms -------------------------------------------------------------------------------------------


@router.post("/rooms", status_code=status.HTTP_201_CREATED)
async def create_room(body: RoomCreate, auth: Auth, db: Db, limiter: ratelimit.Limiter) -> RoomOut:
    me = auth.user.id
    ratelimit.enforce(limiter, ratelimit.CREATE_ROOM, me)
    # The room and the membership refer to us: an account deletion in another tab may win (see join_room).
    if not await hold_users(db, me):
        raise _error(status.HTTP_401_UNAUTHORIZED, "not_authenticated")
    room = Room(
        name=body.name, description=body.description, is_public=body.visibility == "public", owner_id=me
    )
    db.add(room)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise _error(status.HTTP_409_CONFLICT, "room_name_taken") from None
    db.add(RoomMember(room_id=room.id, user_id=me, is_admin=True))
    await db.commit()
    return await _room_out(db, room.id, me)


@router.get("/rooms")
async def catalog(
    auth: Auth,
    db: Db,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2**31)] = 0,
) -> RoomPage:
    me = auth.user.id
    conditions: list[ColumnElement[bool]] = [Room.is_public.is_(True)]
    if q:
        pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        conditions.append(
            Room.name.ilike(pattern, escape="\\") | Room.description.ilike(pattern, escape="\\")
        )
    total = await db.scalar(select(func.count()).select_from(Room).where(*conditions)) or 0
    stmt = (
        _rooms_select(me)
        .where(*conditions)
        .order_by(_MEMBER_COUNT.desc(), func.lower(Room.name), Room.id)
        .limit(limit)
        .offset(offset)
    )
    return RoomPage(items=await _rooms_out(db, stmt, me), total=total)


@router.get("/rooms/mine")
async def my_rooms(auth: Auth, db: Db) -> list[RoomOut]:
    me = auth.user.id
    stmt = (
        _rooms_select(me)
        .where(Room.id.in_(select(RoomMember.room_id).where(RoomMember.user_id == me)))
        .order_by(func.lower(Room.name), Room.id)
    )
    return await _rooms_out(db, stmt, me)


@router.get("/rooms/{room_id}")
async def get_room(room_id: Id, auth: Auth, db: Db) -> RoomOut:
    await load_room(db, room_id, auth.user.id)
    return await _room_out(db, room_id, auth.user.id)


@router.patch("/rooms/{room_id}")
async def update_room(room_id: Id, body: RoomPatch, auth: Auth, db: Db, hub: Hub) -> RoomOut:
    access = await load_room(db, room_id, auth.user.id, lock=True)
    require_role(access, "owner")
    room = access.room
    if body.name is not None:
        room.name = body.name
    if body.description is not None:
        room.description = body.description
    if body.visibility is not None:
        room.is_public = body.visibility == "public"
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise _error(status.HTTP_409_CONFLICT, "room_name_taken") from None
    await _room_changed(db, hub, room_id)
    return await _room_out(db, room_id, auth.user.id)


@router.delete("/rooms/{room_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_room(room_id: Id, auth: Auth, db: Db, hub: Hub, request: Request) -> None:
    access = await load_room(db, room_id, auth.user.id, lock=True)
    require_role(access, "owner")
    members = await member_ids(db, room_id)
    invitees = list(await db.scalars(select(RoomInvitation.user_id).where(RoomInvitation.room_id == room_id)))
    # No new message can be added now (sends take FOR SHARE on the room row, we hold FOR UPDATE).
    keys = list(
        await db.scalars(
            select(Attachment.storage_key)
            .join(Message, Message.id == Attachment.message_id)
            .where(Message.room_id == room_id)
        )
    )
    # Memberships, bans, invitations, messages and attachment rows go with it (ON DELETE CASCADE).
    await db.execute(delete(Room).where(Room.id == room_id))
    await db.commit()
    # Then the stored files (2.4.6). A crash here leaves orphans that the startup sweep removes.
    files: FileStore = request.app.state.files
    await files.delete(keys)
    notify_room_removed(hub, members, room_id, "deleted")
    notify_invitations_changed(hub, invitees)


# ---- membership --------------------------------------------------------------------------------------


@router.post("/rooms/{room_id}/join")
async def join_room(room_id: Id, auth: Auth, db: Db, hub: Hub) -> RoomOut:
    me = auth.user.id
    access = await load_room(db, room_id, me, lock=True, allow_invited=True)
    if access.member is None:
        banned = await db.scalar(
            select(RoomBan.user_id).where(RoomBan.room_id == room_id, RoomBan.user_id == me)
        )
        if banned is not None:
            raise _error(status.HTTP_403_FORBIDDEN, "banned_from_room")
        # Our own account may be going in another tab. If its deletion holds our row, wait for it and answer
        # as signed out instead of failing on the foreign key; if we hold it first, the deletion waits for us
        # and then sees the new membership (account.py).
        if not await hold_users(db, me):
            raise _error(status.HTTP_401_UNAUTHORIZED, "not_authenticated")
        used = await db.scalar(
            delete(RoomInvitation)
            .where(RoomInvitation.room_id == room_id, RoomInvitation.user_id == me)
            .returning(RoomInvitation.user_id)
        )
        # History from before joining is not unread (2.7.1). The room lock keeps sends out until the commit.
        newest = await db.scalar(select(func.max(Message.id)).where(Message.room_id == room_id))
        db.add(RoomMember(room_id=room_id, user_id=me, is_admin=False, last_read_id=newest or 0))
        await db.commit()
        await _room_changed(db, hub, room_id)
        if used is not None:
            notify_invitations_changed(hub, [me])
    return await _room_out(db, room_id, me)


@router.post("/rooms/{room_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave_room(room_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    me = auth.user.id
    access = await load_room(db, room_id, me, lock=True)
    require_role(access, "member")
    if access.room.owner_id == me:
        raise _error(status.HTTP_409_CONFLICT, "owner_cannot_leave")
    await db.execute(delete(RoomMember).where(RoomMember.room_id == room_id, RoomMember.user_id == me))
    await db.commit()
    notify_room_removed(hub, [me], room_id, "left")
    await _room_changed(db, hub, room_id)


@router.get("/rooms/{room_id}/members")
async def list_members(room_id: Id, auth: Auth, db: Db) -> list[MemberOut]:
    access = await load_room(db, room_id, auth.user.id)
    require_role(access, "member")
    rows = (
        await db.execute(
            select(RoomMember, User.username)
            .join(User, User.id == RoomMember.user_id)
            .where(RoomMember.room_id == room_id)
        )
    ).all()
    owner_id = access.room.owner_id
    members = [
        MemberOut(
            id=m.user_id,
            username=username,
            role="owner" if m.user_id == owner_id else "admin" if m.is_admin else "member",
            joined_at=m.joined_at,
        )
        for m, username in rows
    ]
    members.sort(key=lambda m: (-_RANK[m.role], m.username.lower()))
    return members


# ---- moderation --------------------------------------------------------------------------------------


async def _check_target(db: AsyncSession, access: Access, target_id: int) -> RoomMember | None:
    """Rules shared by remove and ban: not oneself, not the owner, an admin only by the owner."""
    if target_id == access.me:
        raise _error(status.HTTP_409_CONFLICT, "cannot_target_self")
    if target_id == access.room.owner_id:
        raise _error(status.HTTP_403_FORBIDDEN, "cannot_target_owner")
    target = await _get_member(db, access.room.id, target_id)
    if target is not None and target.is_admin and access.role != "owner":
        raise _error(status.HTTP_403_FORBIDDEN, "not_owner")
    return target


async def _ban(db: AsyncSession, hub: Hub, room_id: int, target_id: int, actor_id: int) -> None:
    """Remove from the room, drop any invitation, record the ban (2.4.8); commit and notify."""
    was_member = await db.scalar(
        delete(RoomMember)
        .where(RoomMember.room_id == room_id, RoomMember.user_id == target_id)
        .returning(RoomMember.user_id)
    )
    was_invited = await db.scalar(
        delete(RoomInvitation)
        .where(RoomInvitation.room_id == room_id, RoomInvitation.user_id == target_id)
        .returning(RoomInvitation.user_id)
    )
    await db.execute(
        insert(RoomBan)
        .values(room_id=room_id, user_id=target_id, banned_by_id=actor_id)
        .on_conflict_do_nothing(index_elements=[RoomBan.room_id, RoomBan.user_id])
    )
    await db.commit()
    if was_member is not None:
        notify_room_removed(hub, [target_id], room_id, "banned")
    if was_invited is not None:
        notify_invitations_changed(hub, [target_id])
    await _room_changed(db, hub, room_id)


@router.delete("/rooms/{room_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(room_id: Id, user_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    access = await load_room(db, room_id, auth.user.id, lock=True)
    require_role(access, "admin")
    target = await _check_target(db, access, user_id)
    if target is None:
        raise _error(status.HTTP_404_NOT_FOUND, "member_not_found")
    await _ban(db, hub, room_id, user_id, auth.user.id)


@router.get("/rooms/{room_id}/bans")
async def list_bans(room_id: Id, auth: Auth, db: Db) -> list[BanOut]:
    access = await load_room(db, room_id, auth.user.id)
    require_role(access, "admin")
    banned = aliased(User)
    by = aliased(User)
    rows = (
        await db.execute(
            select(RoomBan, banned.username, by.username)
            .join(banned, banned.id == RoomBan.user_id)
            .outerjoin(by, by.id == RoomBan.banned_by_id)
            .where(RoomBan.room_id == room_id)
            .order_by(RoomBan.created_at.desc(), RoomBan.user_id.desc())
        )
    ).all()
    return [
        BanOut(
            user=UserRef(id=ban.user_id, username=name),
            banned_by=UserRef(id=ban.banned_by_id, username=by_name)
            if ban.banned_by_id is not None
            else None,
            created_at=ban.created_at,
        )
        for ban, name, by_name in rows
    ]


@router.post("/rooms/{room_id}/bans", status_code=status.HTTP_204_NO_CONTENT)
async def ban_user(room_id: Id, body: BanCreate, auth: Auth, db: Db, hub: Hub) -> None:
    access = await load_room(db, room_id, auth.user.id, lock=True)
    require_role(access, "admin")
    await _check_target(db, access, body.user_id)
    if not await hold_users(db, auth.user.id, body.user_id):
        raise _error(status.HTTP_404_NOT_FOUND, "user_not_found")
    await _ban(db, hub, room_id, body.user_id, auth.user.id)


@router.delete("/rooms/{room_id}/bans/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unban_user(room_id: Id, user_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    access = await load_room(db, room_id, auth.user.id, lock=True)
    require_role(access, "admin")
    removed = await db.scalar(
        delete(RoomBan)
        .where(RoomBan.room_id == room_id, RoomBan.user_id == user_id)
        .returning(RoomBan.user_id)
    )
    if removed is None:
        raise _error(status.HTTP_404_NOT_FOUND, "ban_not_found")
    await db.commit()
    await _room_changed(db, hub, room_id)


@router.put("/rooms/{room_id}/admins/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def make_admin(room_id: Id, user_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    await _set_admin(room_id, user_id, auth, db, hub, is_admin=True)


@router.delete("/rooms/{room_id}/admins/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_admin(room_id: Id, user_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    await _set_admin(room_id, user_id, auth, db, hub, is_admin=False)


async def _set_admin(
    room_id: int, user_id: int, auth: Auth, db: AsyncSession, hub: Realtime, *, is_admin: bool
) -> None:
    access = await load_room(db, room_id, auth.user.id, lock=True)
    require_role(access, "admin")
    if not is_admin and user_id == access.room.owner_id:
        raise _error(status.HTTP_403_FORBIDDEN, "cannot_target_owner")
    target = await _get_member(db, room_id, user_id)
    if target is None:
        raise _error(status.HTTP_404_NOT_FOUND, "member_not_found")
    if target.is_admin == is_admin:
        return
    target.is_admin = is_admin
    await db.commit()
    await _room_changed(db, hub, room_id)


# ---- invitations -------------------------------------------------------------------------------------


@router.post("/rooms/{room_id}/invitations", status_code=status.HTTP_204_NO_CONTENT)
async def invite(
    room_id: Id, body: InvitationCreate, auth: Auth, db: Db, hub: Hub, limiter: ratelimit.Limiter
) -> None:
    ratelimit.enforce(limiter, ratelimit.INVITE, auth.user.id)
    access = await load_room(db, room_id, auth.user.id, lock=True)
    require_role(access, "member")
    if access.room.is_public:
        raise _error(status.HTTP_409_CONFLICT, "room_not_private")
    target = await db.scalar(select(User).where(func.lower(User.username) == body.username.strip().lower()))
    if target is None:
        raise _error(status.HTTP_404_NOT_FOUND, "user_not_found")
    # Under the shared pair lock a user ban between the two cannot commit in between (3.6); the row lock
    # keeps an account deletion from removing the invitee under us.
    await lock_pair(db, auth.user.id, target.id, shared=True)
    if not await hold_users(db, auth.user.id, target.id):
        raise _error(status.HTTP_404_NOT_FOUND, "user_not_found")
    # A user who banned the caller cannot be contacted by them in any way (2.3.5).
    banned_me = await db.scalar(
        select(UserBan.banner_id).where(UserBan.banner_id == target.id, UserBan.banned_id == auth.user.id)
    )
    if banned_me is not None:
        raise _error(status.HTTP_403_FORBIDDEN, "blocked")
    if await _get_member(db, room_id, target.id) is not None:
        raise _error(status.HTTP_409_CONFLICT, "already_member")
    banned = await db.scalar(
        select(RoomBan.user_id).where(RoomBan.room_id == room_id, RoomBan.user_id == target.id)
    )
    if banned is not None:
        raise _error(status.HTTP_409_CONFLICT, "user_banned")
    created = await db.scalar(
        insert(RoomInvitation)
        .values(room_id=room_id, user_id=target.id, invited_by_id=auth.user.id)
        .on_conflict_do_nothing(index_elements=[RoomInvitation.room_id, RoomInvitation.user_id])
        .returning(RoomInvitation.user_id)
    )
    await db.commit()
    if created is not None:
        notify_invitations_changed(hub, [target.id])


@router.get("/invitations")
async def my_invitations(auth: Auth, db: Db) -> list[InvitationOut]:
    rows = (
        await db.execute(
            select(RoomInvitation, Room, User.username)
            .join(Room, Room.id == RoomInvitation.room_id)
            .outerjoin(User, User.id == RoomInvitation.invited_by_id)
            .where(RoomInvitation.user_id == auth.user.id)
            .order_by(RoomInvitation.created_at.desc(), RoomInvitation.room_id.desc())
        )
    ).all()
    return [
        InvitationOut(
            room=InvitationRoom(id=room.id, name=room.name, description=room.description),
            invited_by=UserRef(id=inv.invited_by_id, username=by_name)
            if inv.invited_by_id is not None
            else None,
            created_at=inv.created_at,
        )
        for inv, room, by_name in rows
    ]


@router.delete("/invitations/{room_id}", status_code=status.HTTP_204_NO_CONTENT)
async def decline_invitation(room_id: Id, auth: Auth, db: Db, hub: Hub) -> None:
    # Same room lock as every other membership change, so a decline and a join run one after the other.
    await db.execute(select(Room.id).where(Room.id == room_id).with_for_update())
    removed = await db.scalar(
        delete(RoomInvitation)
        .where(RoomInvitation.room_id == room_id, RoomInvitation.user_id == auth.user.id)
        .returning(RoomInvitation.user_id)
    )
    if removed is None:
        raise _error(status.HTTP_404_NOT_FOUND, "invitation_not_found")
    await db.commit()
    notify_invitations_changed(hub, [auth.user.id])
