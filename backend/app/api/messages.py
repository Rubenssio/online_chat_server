"""Room messages: history, send, reply, edit, delete (requirements 2.5.2-2.5.6; docs/api.md M04).

Access uses the room rules of `app.api.rooms`: the room must be visible and the caller a member. Writes take
a shared lock on the room row, so they cannot interleave with a ban or removal of the writer (3.6).
After the commit, the message goes to every current member's sockets; frames carry the message itself,
so they are only ever sent to members.

The chat-independent parts (validation, output, paging, reply and message lookup) are shared with personal
dialogs (`app.api.dialogs`): one chat model for both (2.5.1). They take a `chat` condition such as
`Message.room_id == 5` that confines every query to one chat.
"""

import unicodedata
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AfterValidator, BaseModel
from sqlalchemy import ColumnElement, Select, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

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
from app.api.rooms import Db, Hub, Id, UserRef, load_room, member_ids, require_role
from app.auth import Auth
from app.db import constraint_name
from app.files import FileStore, clean_filename
from app.models import Attachment, Message, User
from app.realtime import Frame, Realtime

router = APIRouter(tags=["messages"])

MAX_TEXT_BYTES = 3072  # 3 KB of UTF-8 (2.5.2)
_BIGINT_MAX = 2**63 - 1
_ALLOWED_CONTROL = frozenset("\n\t")


# ---- input -------------------------------------------------------------------------------------------


def _clean_text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if not value.strip():
        raise ValueError("text must not be blank")
    # A lone surrogate cannot be encoded: UnicodeEncodeError is a ValueError, so it is a 422 too.
    if len(value.encode()) > MAX_TEXT_BYTES:
        raise ValueError(f"text must be at most {MAX_TEXT_BYTES} bytes in UTF-8")
    if any(unicodedata.category(ch) == "Cc" and ch not in _ALLOWED_CONTROL for ch in value):
        raise ValueError("text must not contain control characters other than newline and tab")
    return value


MessageText = Annotated[str, AfterValidator(_clean_text)]


class MessageCreate(BaseModel):
    text: MessageText
    reply_to_id: int | None = None


class MessageEdit(BaseModel):
    text: MessageText


# ---- output ------------------------------------------------------------------------------------------


class ReplyRef(BaseModel):
    id: int
    author: UserRef | None
    text: str
    attachment_name: str | None


class AttachmentOut(BaseModel):
    id: int
    filename: str
    size: int
    content_type: str
    is_image: bool
    comment: str


class MessageOut(BaseModel):
    id: int
    room_id: int | None
    author: UserRef | None
    text: str
    created_at: datetime
    edited_at: datetime | None
    reply_to: ReplyRef | None
    attachment: AttachmentOut | None


class MessagePage(BaseModel):
    items: list[MessageOut]
    has_more: bool


# (message, author name, reply id, reply text, reply author id, reply author name, reply attachment name,
# attachment); outer joins, so all but the first can be None, which the stubs cannot express.
MessageRows = Select[Message, str, int, str, int | None, str, str, Attachment]
_Row = tuple[
    Message, str | None, int | None, str | None, int | None, str | None, str | None, Attachment | None
]


def _messages_select() -> MessageRows:
    author = aliased(User)
    reply = aliased(Message)
    reply_author = aliased(User)
    reply_attachment = aliased(Attachment)
    return (
        select(
            Message,
            author.username,
            reply.id,
            reply.text,
            reply.author_id,
            reply_author.username,
            reply_attachment.filename,
            Attachment,
        )
        .outerjoin(author, author.id == Message.author_id)
        .outerjoin(reply, reply.id == Message.reply_to_id)
        .outerjoin(reply_author, reply_author.id == reply.author_id)
        .outerjoin(reply_attachment, reply_attachment.message_id == reply.id)
        .outerjoin(Attachment, Attachment.message_id == Message.id)
    )


def _attachment_out(a: Attachment | None) -> AttachmentOut | None:
    if a is None:
        return None
    return AttachmentOut(
        id=a.id,
        filename=a.filename,
        size=a.size,
        content_type=a.content_type,
        is_image=a.is_image,
        comment=a.comment,
    )


def _user_ref(user_id: int | None, username: str | None) -> UserRef | None:
    if user_id is None or username is None:
        return None
    return UserRef(id=user_id, username=username)


async def _messages_out(db: AsyncSession, stmt: MessageRows) -> list[MessageOut]:
    rows: list[_Row] = list((await db.execute(stmt)).all())
    return [
        MessageOut(
            id=m.id,
            room_id=m.room_id,
            author=_user_ref(m.author_id, author_name),
            text=m.text,
            created_at=m.created_at,
            edited_at=m.edited_at,
            reply_to=None
            if reply_id is None or reply_text is None
            else ReplyRef(
                id=reply_id,
                author=_user_ref(reply_author_id, reply_author_name),
                text=reply_text,
                attachment_name=reply_attachment_name,
            ),
            attachment=_attachment_out(attachment),
        )
        for (
            m,
            author_name,
            reply_id,
            reply_text,
            reply_author_id,
            reply_author_name,
            reply_attachment_name,
            attachment,
        ) in rows
    ]


async def message_out(db: AsyncSession, message_id: int) -> MessageOut:
    stmt = _messages_select().where(Message.id == message_id).execution_options(populate_existing=True)
    return (await _messages_out(db, stmt))[0]


def _error(code: int, detail: str) -> HTTPException:
    return HTTPException(code, detail)


async def get_message(db: AsyncSession, chat: ColumnElement[bool], message_id: int) -> Message:
    """A message of this chat, locked for the change, else 404."""
    message = await db.scalar(select(Message).where(Message.id == message_id, chat).with_for_update())
    if message is None:
        raise _error(status.HTTP_404_NOT_FOUND, "message_not_found")
    return message


async def check_reply(db: AsyncSession, chat: ColumnElement[bool], reply_to_id: int | None) -> None:
    """The replied-to message must exist in the same chat, else 404 reply_not_found."""
    if reply_to_id is None:
        return
    found = (
        None
        if not 1 <= reply_to_id <= _BIGINT_MAX
        else await db.scalar(select(Message.id).where(Message.id == reply_to_id, chat))
    )
    if found is None:
        raise _error(status.HTTP_404_NOT_FOUND, "reply_not_found")


async def insert_message(db: AsyncSession, message: Message) -> MessageOut:
    await commit_message(db, message)
    return await message_out(db, message.id)


async def commit_message(db: AsyncSession, message: Message, attachment: Attachment | None = None) -> int:
    """Add (with its attachment) and commit; a reply target deleted in between (foreign key) is reported as
    reply_not_found. Returns the new message id."""
    db.add(message)
    try:
        if attachment is not None:
            await db.flush()
            attachment.message_id = message.id
            db.add(attachment)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        name = constraint_name(exc)
        if name == "messages_reply_to_id_fkey":
            raise _error(status.HTTP_404_NOT_FOUND, "reply_not_found") from None
        if name == "messages_author_id_fkey":
            # The author deleted their account (another tab) while this request ran.
            raise _error(status.HTTP_401_UNAUTHORIZED, "not_authenticated") from None
        raise
    return message.id


async def apply_edit(db: AsyncSession, message: Message, text: str) -> MessageOut:
    message.text = text
    # The database clock, the same one `created_at` uses, so an edit can never look older than the message.
    # Read it after `get_message` took the row lock, not `now()` (the transaction start): of two concurrent
    # edits the one that commits last must carry the newer time, since clients keep the newer copy (S02d).
    message.edited_at = await db.scalar(select(func.clock_timestamp()))
    await db.commit()
    return await message_out(db, message.id)


async def page_of(db: AsyncSession, chat: ColumnElement[bool], before: int | None, limit: int) -> MessagePage:
    stmt = _messages_select().where(chat)
    if before is not None:
        stmt = stmt.where(Message.id < before)
    # Newest first through the (chat, id) index, one extra row to learn whether more exist.
    stmt = stmt.order_by(Message.id.desc()).limit(limit + 1)
    items = await _messages_out(db, stmt)
    has_more = len(items) > limit
    items = items[:limit]
    items.reverse()
    return MessagePage(items=items, has_more=has_more)


async def delete_message_row(db: AsyncSession, files: FileStore, message_id: int) -> None:
    """Delete a message and commit, then its stored file (2.5.5). Replies keep existing (SET NULL)."""
    keys = list(await db.scalars(select(Attachment.storage_key).where(Attachment.message_id == message_id)))
    await db.execute(delete(Message).where(Message.id == message_id))
    await db.commit()
    await files.delete(keys)


def message_frame(kind: str, out: MessageOut) -> Frame:
    return {"type": kind, "message": out.model_dump(mode="json")}


Before = Annotated[int | None, Query(ge=1, le=_BIGINT_MAX)]
Limit = Annotated[int, Query(ge=1, le=100)]


async def _notify_members(db: AsyncSession, hub: Realtime, room_id: int, frame: Frame) -> None:
    """Send `frame` to the members of the room as of now (after the commit)."""
    hub.notify(await member_ids(db, room_id), frame)


# ---- routes ------------------------------------------------------------------------------------------


@router.get("/rooms/{room_id}/messages")
async def history(room_id: Id, auth: Auth, db: Db, before: Before = None, limit: Limit = 50) -> MessagePage:
    access = await load_room(db, room_id, auth.user.id)
    require_role(access, "member")
    return await page_of(db, Message.room_id == room_id, before, limit)


@router.post("/rooms/{room_id}/messages", status_code=status.HTTP_201_CREATED)
async def send_message(
    room_id: Id, body: MessageCreate, auth: Auth, db: Db, hub: Hub, limiter: ratelimit.Limiter
) -> MessageOut:
    me = auth.user.id
    ratelimit.enforce(limiter, ratelimit.SEND, me)
    access = await load_room(db, room_id, me, shared_lock=True)
    require_role(access, "member")
    await check_reply(db, Message.room_id == room_id, body.reply_to_id)
    out = await insert_message(
        db, Message(room_id=room_id, author_id=me, text=body.text, reply_to_id=body.reply_to_id)
    )
    await _notify_members(db, hub, room_id, message_frame("message_created", out))
    return out


@router.post("/rooms/{room_id}/attachments", status_code=status.HTTP_201_CREATED)
async def send_attachment(
    room_id: Id,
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
    # Unlocked first, so a non-member's upload is refused before it is written to disk.
    require_role(await load_room(db, room_id, me), "member")
    stored = await store_upload(files, file)
    try:
        # Again under the shared room lock: a ban committed meanwhile wins (3.6).
        require_role(await load_room(db, room_id, me, shared_lock=True), "member")
        await check_reply(db, Message.room_id == room_id, reply_to_id)
        message_id = await commit_message(
            db,
            Message(room_id=room_id, author_id=me, text=text, reply_to_id=reply_to_id),
            new_attachment(stored, clean_filename(file.filename), comment),
        )
    except BaseException:
        # Only before the commit: afterwards the file belongs to a stored message.
        files.discard(stored.key)
        raise
    out = await message_out(db, message_id)
    await _notify_members(db, hub, room_id, message_frame("message_created", out))
    return out


@router.patch("/rooms/{room_id}/messages/{message_id}")
async def edit_message(
    room_id: Id, message_id: Id, body: MessageEdit, auth: Auth, db: Db, hub: Hub
) -> MessageOut:
    me = auth.user.id
    access = await load_room(db, room_id, me, shared_lock=True)
    require_role(access, "member")
    message = await get_message(db, Message.room_id == room_id, message_id)
    if message.author_id != me:
        raise _error(status.HTTP_403_FORBIDDEN, "not_author")
    out = await apply_edit(db, message, body.text)
    await _notify_members(db, hub, room_id, message_frame("message_updated", out))
    return out


@router.delete("/rooms/{room_id}/messages/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_message(room_id: Id, message_id: Id, auth: Auth, db: Db, hub: Hub, files: Files) -> None:
    me = auth.user.id
    access = await load_room(db, room_id, me, shared_lock=True)
    require_role(access, "member")
    message = await get_message(db, Message.room_id == room_id, message_id)
    if message.author_id != me and access.role not in ("owner", "admin"):
        raise _error(status.HTTP_403_FORBIDDEN, "not_author")
    await delete_message_row(db, files, message_id)
    await _notify_members(
        db, hub, room_id, {"type": "message_deleted", "room_id": room_id, "message_id": message_id}
    )
