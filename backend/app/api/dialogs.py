"""Personal dialogs: a chat with a fixed participant list of two users (requirements 2.5.1, 2.3.5, 2.3.6).

A dialog is addressed by the other participant (the *peer*) and created by its first message. Both sides may
read the whole history at any time; writing needs the pair to be friends and not blocked, checked under the
shared pair lock (`app.api.contacts.lock_pair`), so a write never commits after a ban. Messages, paging,
replies and edits reuse `app.api.messages`; there are no admins, only authors change their messages.
Frames go to both participants, each with `peer_id` from their own point of view.
"""

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import ColumnElement, false, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import ratelimit
from app.api.attachments import (
    Comment,
    Files,
    FormText,
    ReplyTo,
    UploadPart,
    new_attachment,
    store_upload,
)
from app.api.contacts import PairState, lock_pair, ordered, pair_state
from app.api.messages import (
    Before,
    Limit,
    MessageCreate,
    MessageEdit,
    MessageOut,
    MessagePage,
    apply_edit,
    check_reply,
    commit_message,
    delete_message_row,
    get_message,
    insert_message,
    message_frame,
    message_out,
    page_of,
)
from app.api.rooms import Db, Hub, Id, UserRef
from app.api.unread import ReadMarker, ReadResult, advance, notify_unread, unread_count
from app.api.users import hold_users
from app.auth import Auth
from app.files import clean_filename
from app.models import Dialog, Friendship, Message, User, UserBan
from app.realtime import Frame, Realtime

router = APIRouter(tags=["dialogs"])


class DialogOut(BaseModel):
    peer: UserRef
    state: PairState
    last_message_id: int | None


def _error(code: int, detail: str) -> HTTPException:
    return HTTPException(code, detail)


async def _peer(db: AsyncSession, me: int, user_id: int) -> User:
    if user_id == me:
        raise _error(status.HTTP_409_CONFLICT, "cannot_target_self")
    peer = await db.get(User, user_id)
    if peer is None:
        raise _error(status.HTTP_404_NOT_FOUND, "user_not_found")
    return peer


async def _dialog_id(db: AsyncSession, x: int, y: int) -> int | None:
    a, b = ordered(x, y)
    return await db.scalar(select(Dialog.id).where(Dialog.user_a_id == a, Dialog.user_b_id == b))


async def _get_or_create_dialog(db: AsyncSession, x: int, y: int) -> int:
    """The pair's dialog id. Reads first, so later sends neither write the row nor wait on each other."""
    existing = await _dialog_id(db, x, y)
    if existing is not None:
        return existing
    a, b = ordered(x, y)
    created = await db.scalar(
        insert(Dialog).values(user_a_id=a, user_b_id=b).on_conflict_do_nothing().returning(Dialog.id)
    )
    if created is not None:
        return created
    # Another first message created it at the same moment; it is committed now (the insert waited for it).
    raced = await _dialog_id(db, x, y)
    if raced is None:
        raise RuntimeError("dialog vanished after a conflicting insert")
    return raced


def _chat(dialog_id: int | None) -> ColumnElement[bool]:
    """Messages of this dialog; none at all if the dialog does not exist yet."""
    return false() if dialog_id is None else Message.dialog_id == dialog_id


async def _writable(db: AsyncSession, me: int, peer_id: int, *, lock: bool = True) -> None:
    """Take the shared pair lock, then require friends and no ban (2.3.5, 2.3.6).

    `lock=False` is only for an early check before work that must not wait on the lock; repeat it locked.
    """
    if lock:
        await lock_pair(db, me, peer_id, shared=True)
        # The peer's account may have been deleted since `_peer` found it (3.6).
        if not await hold_users(db, me, peer_id):
            raise _error(status.HTTP_404_NOT_FOUND, "user_not_found")
    state = await pair_state(db, me, peer_id)
    if state == "blocked":
        raise _error(status.HTTP_403_FORBIDDEN, "blocked")
    if state == "not_friends":
        raise _error(status.HTTP_403_FORBIDDEN, "not_friends")


def _notify(hub: Realtime, me: int, peer_id: int, frame: Frame) -> None:
    """Both participants' sockets; each frame names the other side as `peer_id`."""
    hub.notify([me], {**frame, "peer_id": peer_id})
    hub.notify([peer_id], {**frame, "peer_id": me})


# ---- dialogs -----------------------------------------------------------------------------------------


@router.get("/dialogs")
async def list_dialogs(auth: Auth, db: Db) -> list[DialogOut]:
    me = auth.user.id
    last = (
        select(func.max(Message.id))
        .where(Message.dialog_id == Dialog.id)
        .correlate(Dialog)
        .scalar_subquery()
        .label("last")
    )
    # The other participant of a pair that contains `me`.
    peer_id = Dialog.user_a_id + Dialog.user_b_id - me
    rows = (
        await db.execute(
            select(User.id, User.username, last)
            .select_from(Dialog)
            .join(User, User.id == peer_id)
            .where(or_(Dialog.user_a_id == me, Dialog.user_b_id == me), last.is_not(None))
            .order_by(last.desc())
        )
    ).all()
    friends = set(
        await db.scalars(
            select(Friendship.user_a_id + Friendship.user_b_id - me).where(
                or_(Friendship.user_a_id == me, Friendship.user_b_id == me)
            )
        )
    )
    blocked = set(
        await db.scalars(
            select(UserBan.banner_id + UserBan.banned_id - me).where(
                or_(UserBan.banner_id == me, UserBan.banned_id == me)
            )
        )
    )

    def state(uid: int) -> PairState:
        if uid in blocked:
            return "blocked"
        return "active" if uid in friends else "not_friends"

    return [
        DialogOut(peer=UserRef(id=uid, username=name), state=state(uid), last_message_id=last_id)
        for uid, name, last_id in rows
    ]


@router.get("/dialogs/{user_id}")
async def get_dialog(user_id: Id, auth: Auth, db: Db) -> DialogOut:
    me = auth.user.id
    peer = await _peer(db, me, user_id)
    dialog_id = await _dialog_id(db, me, peer.id)
    last_id = (
        None
        if dialog_id is None
        else await db.scalar(select(func.max(Message.id)).where(Message.dialog_id == dialog_id))
    )
    return DialogOut(
        peer=UserRef(id=peer.id, username=peer.username),
        state=await pair_state(db, me, peer.id),
        last_message_id=last_id,
    )


@router.post("/dialogs/{user_id}/read")
async def read_dialog(user_id: Id, body: ReadMarker, auth: Auth, db: Db, hub: Hub) -> ReadResult:
    """Move the caller's read marker (2.7.1). Allowed in every state: a frozen history can be read too."""
    me = auth.user.id
    peer = await _peer(db, me, user_id)
    dialog_id = await _dialog_id(db, me, peer.id)
    count = 0
    if dialog_id is not None:
        chat = Message.dialog_id == dialog_id
        mine = Dialog.user_a_last_read_id if me < peer.id else Dialog.user_b_last_read_id
        marker = await db.scalar(
            update(Dialog)
            .where(Dialog.id == dialog_id)
            .values({mine: advance(mine, body.message_id, chat)})
            .returning(mine)
        )
        await db.commit()
        if marker is not None:
            count = await db.scalar(select(unread_count(chat, marker, me))) or 0
    notify_unread(hub, me, room_id=None, peer_id=peer.id, count=count)
    return ReadResult(count=count)


# ---- messages ----------------------------------------------------------------------------------------


@router.get("/dialogs/{user_id}/messages")
async def dialog_history(
    user_id: Id, auth: Auth, db: Db, before: Before = None, limit: Limit = 50
) -> MessagePage:
    me = auth.user.id
    peer = await _peer(db, me, user_id)
    # Readable in every state: frozen history stays visible (2.3.5).
    return await page_of(db, _chat(await _dialog_id(db, me, peer.id)), before, limit)


@router.post("/dialogs/{user_id}/messages", status_code=status.HTTP_201_CREATED)
async def send_dialog_message(
    user_id: Id, body: MessageCreate, auth: Auth, db: Db, hub: Hub, limiter: ratelimit.Limiter
) -> MessageOut:
    me = auth.user.id
    ratelimit.enforce(limiter, ratelimit.SEND, me)
    peer = await _peer(db, me, user_id)
    await _writable(db, me, peer.id)
    dialog_id = await _get_or_create_dialog(db, me, peer.id)
    await check_reply(db, Message.dialog_id == dialog_id, body.reply_to_id)
    out = await insert_message(
        db, Message(dialog_id=dialog_id, author_id=me, text=body.text, reply_to_id=body.reply_to_id)
    )
    _notify(hub, me, peer.id, message_frame("message_created", out))
    return out


@router.post("/dialogs/{user_id}/attachments", status_code=status.HTTP_201_CREATED)
async def send_dialog_attachment(
    user_id: Id,
    file: UploadPart,
    auth: Auth,
    db: Db,
    hub: Hub,
    files: Files,
    limiter: ratelimit.Limiter,
    text: FormText = "",
    comment: Comment = "",
    reply_to_id: ReplyTo = None,
) -> MessageOut:
    me = auth.user.id
    ratelimit.enforce(limiter, ratelimit.SEND, me)
    peer = await _peer(db, me, user_id)
    # Unlocked first, so nothing is written to disk for a pair that may not talk.
    await _writable(db, me, peer.id, lock=False)
    stored = await store_upload(files, file)
    try:
        await _writable(db, me, peer.id)
        dialog_id = await _get_or_create_dialog(db, me, peer.id)
        await check_reply(db, Message.dialog_id == dialog_id, reply_to_id)
        message_id = await commit_message(
            db,
            Message(dialog_id=dialog_id, author_id=me, text=text, reply_to_id=reply_to_id),
            new_attachment(stored, clean_filename(file.filename), comment),
        )
    except BaseException:
        # Only before the commit: afterwards the file belongs to a stored message.
        files.discard(stored.key)
        raise
    out = await message_out(db, message_id)
    _notify(hub, me, peer.id, message_frame("message_created", out))
    return out


async def _own_message(db: AsyncSession, me: int, peer_id: int, message_id: int) -> Message:
    await _writable(db, me, peer_id)
    message = await get_message(db, _chat(await _dialog_id(db, me, peer_id)), message_id)
    if message.author_id != me:
        raise _error(status.HTTP_403_FORBIDDEN, "not_author")
    return message


@router.patch("/dialogs/{user_id}/messages/{message_id}")
async def edit_dialog_message(
    user_id: Id, message_id: Id, body: MessageEdit, auth: Auth, db: Db, hub: Hub
) -> MessageOut:
    me = auth.user.id
    peer = await _peer(db, me, user_id)
    message = await _own_message(db, me, peer.id, message_id)
    out = await apply_edit(db, message, body.text)
    _notify(hub, me, peer.id, message_frame("message_updated", out))
    return out


@router.delete("/dialogs/{user_id}/messages/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dialog_message(
    user_id: Id, message_id: Id, auth: Auth, db: Db, hub: Hub, files: Files
) -> None:
    me = auth.user.id
    peer = await _peer(db, me, user_id)
    await _own_message(db, me, peer.id, message_id)
    await delete_message_row(db, files, message_id)
    frame: Frame = {"type": "message_deleted", "room_id": None, "message_id": message_id}
    _notify(hub, me, peer.id, frame)
