"""Attachments: upload form fields, storing an upload, the authorized download (2.6.x, 3.4; api.md M06).

The upload routes live with their chat (`app.api.messages` for rooms, `app.api.dialogs` for dialogs) and share
the helpers here. An upload first checks access without locks (so non-members cannot fill the disk), then
stores the file, then repeats the checks under the chat's lock and inserts message and attachment in one
transaction. If anything fails after the file was stored, the file is removed again.

Downloads are allowed to whoever can read the chat *now* (current room members, either dialog participant);
anyone else gets the same 404 as for a missing id. Files are never rendered as active content: non-images are
`attachment` downloads, and every response carries a sandboxing CSP.
"""

import logging
import unicodedata
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import AfterValidator
from sqlalchemy import select

from app.api.rooms import Db, Id
from app.auth import Auth
from app.files import MAX_FILE_BYTES, EmptyFile, FileStore, Stored, TooLarge
from app.models import Attachment, Dialog, Message, RoomMember

log = logging.getLogger(__name__)

router = APIRouter(tags=["attachments"])

MAX_COMMENT_CHARS = 500
_TEXT_LIMIT = 3072  # the M04 message limit (2.5.2)
_ALLOWED_TEXT_CONTROL = frozenset("\n\t")


def _clean_optional_text(value: str) -> str:
    """M04 text rules, except that empty or blank text is allowed and stored as ""."""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if not value.strip():
        return ""
    if len(value.encode()) > _TEXT_LIMIT:
        raise ValueError(f"text must be at most {_TEXT_LIMIT} bytes in UTF-8")
    if any(unicodedata.category(ch) == "Cc" and ch not in _ALLOWED_TEXT_CONTROL for ch in value):
        raise ValueError("text must not contain control characters other than newline and tab")
    return value


def _clean_comment(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(value) > MAX_COMMENT_CHARS:
        raise ValueError(f"comment must be at most {MAX_COMMENT_CHARS} characters")
    if any(unicodedata.category(ch) == "Cc" and ch != "\n" for ch in value):
        raise ValueError("comment must not contain control characters other than newline")
    return value


def get_files(request: Request) -> FileStore:
    files: FileStore = request.app.state.files
    return files


Files = Annotated[FileStore, Depends(get_files)]
UploadPart = Annotated[UploadFile, File()]
FormText = Annotated[str, Form(), AfterValidator(_clean_optional_text)]
Comment = Annotated[str, Form(), AfterValidator(_clean_comment)]
ReplyTo = Annotated[int | None, Form(ge=1, le=2**63 - 1)]


async def store_upload(files: FileStore, upload: UploadFile) -> Stored:
    """Store the uploaded bytes, mapping the limits to the contract's errors (422 empty, 413 too large)."""
    # A cheap early answer when the spooled size is already known to be over every limit.
    if upload.size is not None and upload.size > MAX_FILE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "file_too_large")
    try:
        return await files.save(upload.file)
    except EmptyFile:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "empty_file") from None
    except TooLarge as exc:
        detail = "image_too_large" if exc.image else "file_too_large"
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail) from None


def new_attachment(stored: Stored, filename: str, comment: str) -> Attachment:
    return Attachment(
        storage_key=stored.key,
        filename=filename,
        content_type=stored.content_type,
        size=stored.size,
        is_image=stored.is_image,
        comment=comment,
    )


async def _can_read(db: Db, me: int, message: Message) -> bool:
    if message.room_id is not None:
        # Membership is required in public rooms too; private rooms are invisible to non-members.
        member = await db.scalar(
            select(RoomMember.user_id).where(RoomMember.room_id == message.room_id, RoomMember.user_id == me)
        )
        return member is not None
    if message.dialog_id is not None:
        dialog = await db.get(Dialog, message.dialog_id)
        # Either participant, in every pair state: frozen history stays visible (2.3.5).
        return dialog is not None and me in (dialog.user_a_id, dialog.user_b_id)
    return False


def _content_disposition(kind: str, filename: str) -> str:
    if filename.isascii() and filename.isprintable() and '"' not in filename and "\\" not in filename:
        return f'{kind}; filename="{filename}"'
    return f"{kind}; filename*=UTF-8''{quote(filename, safe='')}"


@router.get("/attachments/{attachment_id}")
async def download(attachment_id: Id, auth: Auth, db: Db, files: Files) -> FileResponse:
    not_found = HTTPException(status.HTTP_404_NOT_FOUND, "attachment_not_found")
    row = (
        await db.execute(
            select(Attachment, Message)
            .join(Message, Message.id == Attachment.message_id)
            .where(Attachment.id == attachment_id)
        )
    ).first()
    if row is None:
        raise not_found
    attachment, message = row
    if not await _can_read(db, auth.user.id, message):
        raise not_found
    path = files.path(attachment.storage_key)
    if not path.is_file():
        log.error("attachment %s has no stored file", attachment.id)
        raise not_found
    kind = "inline" if attachment.is_image else "attachment"
    return FileResponse(
        path,
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": _content_disposition(kind, attachment.filename),
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-cache",
        },
    )
