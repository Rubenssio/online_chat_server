"""Account removal (requirement 2.1.5; docs/api.md M08).

Most of the work is done by the database: every row that belongs to the user cascades away with the user row
(sessions, memberships, owned rooms with their messages, contacts, dialogs), and rows that should outlive the
account point at it with `ON DELETE SET NULL` (messages in other rooms, bans and invitations the user made).
This module adds what the database cannot do: lock what concurrent requests may be changing, collect the
stored files and the people to notify before the rows are gone, and act on both after the commit.

Lock order: the account-deletion lock, then room rows (id order), then the user row, the same order as every
other request. Requests that insert
rows referring to another user hold that user's row first (`hold_users`), so they finish before the delete or
see the account gone; none of them fail on a foreign key.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.attachments import Files
from app.api.contacts import contacts_changed
from app.api.rooms import Db, Hub, member_ids, notify_invitations_changed, notify_room_removed
from app.auth import Auth, clear_cookie, verify_password
from app.models import (
    Attachment,
    Dialog,
    FriendRequest,
    Friendship,
    Message,
    Room,
    RoomBan,
    RoomInvitation,
    RoomMember,
    User,
    UserBan,
)
from app.ratelimit import rate_limit

router = APIRouter(prefix="/auth", tags=["auth"])


class AccountDeleteIn(BaseModel):
    password: Annotated[str, Field(max_length=128)]


@router.post(
    "/account/delete",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit("account_delete", 10, 60))],
)
async def delete_account(
    body: AccountDeleteIn, auth: Auth, request: Request, response: Response, db: Db, hub: Hub, files: Files
) -> None:
    me = auth.user.id
    username = auth.user.username  # read now: the row is gone (and expired) after the commit
    # Before any lock: hashing is slow on purpose.
    if not await verify_password(auth.user.password_hash, body.password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_password")

    rooms = await _lock_rooms_and_user(db, me)
    if rooms is None:
        # Deleted by a request from another tab that committed first.
        await db.commit()
        clear_cookie(response)
        return

    owned = [room.id for room in rooms if room.owner_id == me]
    others = [room.id for room in rooms if room.owner_id != me]
    owned_members = {room_id: await member_ids(db, room_id) for room_id in owned}
    invitees = list(await db.scalars(select(RoomInvitation.user_id).where(RoomInvitation.room_id.in_(owned))))
    dialog_ids = select(Dialog.id).where(or_(Dialog.user_a_id == me, Dialog.user_b_id == me))
    # Files of every message that goes: those in owned rooms (2.4.6) and in the user's dialogs.
    keys = list(
        await db.scalars(
            select(Attachment.storage_key)
            .join(Message, Message.id == Attachment.message_id)
            .where(or_(Message.room_id.in_(owned), Message.dialog_id.in_(dialog_ids)))
        )
    )
    contacts = await _counterparts(db, me)
    # Rooms whose ban list or invitations name the user (as the banned/invited one or as the admin who did
    # it): their Banned users and Invitations tabs change too.
    listed = set(
        await db.scalars(
            select(RoomBan.room_id)
            .where(or_(RoomBan.user_id == me, RoomBan.banned_by_id == me))
            .union(
                select(RoomInvitation.room_id).where(
                    or_(RoomInvitation.user_id == me, RoomInvitation.invited_by_id == me)
                )
            )
        )
    )
    changed = sorted((listed | set(others)) - set(owned))

    # Everything else follows through ON DELETE CASCADE / SET NULL (see the models).
    await db.execute(delete(User).where(User.id == me))
    await db.commit()

    clear_cookie(response)
    # The Jabber account goes too: its sessions and stored data (S01).
    request.app.state.xmpp_admin.end_user(username, purge=True)
    # A crash before this leaves orphans that the startup sweep removes.
    await files.delete(keys)
    # Closes every socket (4401); presence then shows the user offline to everyone.
    await hub.end_user(me)
    for room_id, members in owned_members.items():
        notify_room_removed(hub, [uid for uid in members if uid != me], room_id, "deleted")
    notify_invitations_changed(hub, invitees)
    for room_id in changed:
        hub.notify(await member_ids(db, room_id), {"type": "room_changed", "room_id": room_id})
    contacts_changed(hub, *contacts)


async def _member_room_ids(db: AsyncSession, me: int) -> set[int]:
    """Every room the user is in (owned rooms included: the owner is always a member)."""
    return set(await db.scalars(select(RoomMember.room_id).where(RoomMember.user_id == me)))


async def _lock_rooms_and_user(db: AsyncSession, me: int) -> list[Room] | None:
    """Lock the user's rooms (id order), then the user row; None if the user is already gone.

    With the room rows locked, no message can be added to an owned room (sends hold FOR SHARE) and no
    membership change can interleave. The room list is read before its locks, so a join or a room creation in
    another tab can commit in between; once the user row is locked no new membership can (its insert needs
    a key-share lock on that row), so the list is read again and, if it grew, everything is released and
    taken again. Locking the new rooms now would break the lock order (rooms before users) and could deadlock
    with a join that holds its room and waits for the user row. No cap is needed: each retry needs another
    join or creation by this user to commit in the short window between the list read and the user lock, and
    a join of a room already in the list adds nothing (each room can be joined once).
    """
    while True:
        # One deletion at a time: two deletions cascade through each other's rows (a mutual ban, a shared
        # dialog) in different orders and could deadlock. Deletions are rare, so serializing costs nothing.
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("account_delete", 0))))
        room_ids = await _member_room_ids(db, me)
        rooms = list(
            await db.scalars(select(Room).where(Room.id.in_(room_ids)).order_by(Room.id).with_for_update())
        )
        if await db.scalar(select(User.id).where(User.id == me).with_for_update()) is None:
            return None
        if await _member_room_ids(db, me) <= {room.id for room in rooms}:
            return rooms
        await db.rollback()


async def _counterparts(db: AsyncSession, me: int) -> set[int]:
    """Users whose contacts (friends, requests, bans or dialogs) change when `me` goes."""
    pairs = [
        select(Friendship.user_a_id + Friendship.user_b_id - me).where(
            or_(Friendship.user_a_id == me, Friendship.user_b_id == me)
        ),
        select(FriendRequest.from_id + FriendRequest.to_id - me).where(
            or_(FriendRequest.from_id == me, FriendRequest.to_id == me)
        ),
        select(UserBan.banner_id + UserBan.banned_id - me).where(
            or_(UserBan.banner_id == me, UserBan.banned_id == me)
        ),
        select(Dialog.user_a_id + Dialog.user_b_id - me).where(
            or_(Dialog.user_a_id == me, Dialog.user_b_id == me)
        ),
    ]
    found: set[int] = set()
    for stmt in pairs:
        found.update(await db.scalars(stmt))
    return found
