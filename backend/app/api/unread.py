"""Unread indicators (requirement 2.7.1, 4.4; docs/api.md M07).

Each user has a read marker per chat: `room_members.last_read_id` for rooms, `dialogs.user_a_last_read_id` /
`user_b_last_read_id` for dialogs. Unread = messages of the chat above the marker that someone else wrote.
Counts come from the database, so messages sent while a user was offline are counted when they come back
(2.5.6). Counting stops at `UNREAD_CAP`, so a never-opened room with 10,000 messages costs at most that many
index entries (3.2).

Marking read is one atomic `UPDATE` that only moves the marker forward and never past the chat's newest
message; it needs no lock. The new count goes to all of the caller's tabs as an `unread` frame.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, ScalarSelect, SQLColumnExpression, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.rooms import Db, Hub, Id, load_room, require_role
from app.auth import Auth
from app.models import Dialog, Message, RoomMember
from app.realtime import Realtime

router = APIRouter(tags=["unread"])

UNREAD_CAP = 100
# A column, or a SQL expression of one, holding a message id.
Col = SQLColumnExpression[int]


class ReadMarker(BaseModel):
    message_id: Annotated[int, Field(ge=1, le=2**63 - 1)]


class ReadResult(BaseModel):
    count: int


class RoomUnread(BaseModel):
    room_id: int
    count: int


class DialogUnread(BaseModel):
    peer_id: int
    count: int


class UnreadCounts(BaseModel):
    rooms: list[RoomUnread]
    dialogs: list[DialogUnread]


def unread_count(chat: ColumnElement[bool], marker: Col | int, me: int) -> ScalarSelect[int]:
    """Number of messages in `chat` above `marker` written by someone else, at most `UNREAD_CAP`.

    `chat` and `marker` may refer to columns of the outer query (correlated).
    """
    unread = (
        select(Message.id)
        .where(chat, Message.id > marker, Message.author_id.is_distinct_from(me))
        .limit(UNREAD_CAP)
        # Every other table (room_members, dialogs) belongs to the outer query.
        .correlate_except(Message)
        .subquery()
    )
    return select(func.count()).select_from(unread).scalar_subquery()


def newest_id(chat: ColumnElement[bool]) -> ScalarSelect[int]:
    """Id of the chat's newest message, 0 if it has none."""
    return select(func.coalesce(func.max(Message.id), 0)).where(chat).scalar_subquery()


def advance(column: Col, message_id: int, chat: ColumnElement[bool]) -> Col:
    """The marker moved to `message_id`: never backwards, never past the newest message."""
    return func.greatest(column, func.least(message_id, newest_id(chat)))


def notify_unread(hub: Realtime, me: int, *, room_id: int | None, peer_id: int | None, count: int) -> None:
    hub.notify([me], {"type": "unread", "room_id": room_id, "peer_id": peer_id, "count": count})


@router.get("/unread")
async def get_unread(auth: Auth, db: Db) -> UnreadCounts:
    me = auth.user.id
    room_count = unread_count(Message.room_id == RoomMember.room_id, RoomMember.last_read_id, me).label("n")
    rooms = (await db.execute(select(RoomMember.room_id, room_count).where(RoomMember.user_id == me))).all()

    peer = Dialog.user_a_id + Dialog.user_b_id - me
    marker = case((Dialog.user_a_id == me, Dialog.user_a_last_read_id), else_=Dialog.user_b_last_read_id)
    dialog_count = unread_count(Message.dialog_id == Dialog.id, marker, me).label("n")
    mine = or_(Dialog.user_a_id == me, Dialog.user_b_id == me)
    dialogs = (await db.execute(select(peer.label("peer"), dialog_count).where(mine))).all()
    return UnreadCounts(
        rooms=[RoomUnread(room_id=r, count=n) for r, n in rooms if n > 0],
        dialogs=[DialogUnread(peer_id=p, count=n) for p, n in dialogs if n > 0],
    )


async def _room_marker(db: AsyncSession, room_id: int, me: int, message_id: int) -> int | None:
    chat = Message.room_id == room_id
    return await db.scalar(
        update(RoomMember)
        .where(RoomMember.room_id == room_id, RoomMember.user_id == me)
        .values(last_read_id=advance(RoomMember.last_read_id, message_id, chat))
        .returning(RoomMember.last_read_id)
    )


@router.post("/rooms/{room_id}/read")
async def read_room(room_id: Id, body: ReadMarker, auth: Auth, db: Db, hub: Hub) -> ReadResult:
    me = auth.user.id
    require_role(await load_room(db, room_id, me), "member")
    marker = await _room_marker(db, room_id, me, body.message_id)
    if marker is None:  # removed between the check and the update
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not_a_member")
    await db.commit()
    count = await db.scalar(select(unread_count(Message.room_id == room_id, marker, me)))
    result = ReadResult(count=count or 0)
    notify_unread(hub, me, room_id=room_id, peer_id=None, count=result.count)
    return result
