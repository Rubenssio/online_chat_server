"""Chat messages (requirements 2.5.x). Chronological order is id order.

A message belongs to exactly one chat: a room (`room_id`) or a personal dialog (`dialog_id`). Dialogs use the
same table and the same features as rooms (2.5.1).
"""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Deleting a room deletes its messages (2.4.6).
    room_id: Mapped[int | None] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"))
    dialog_id: Mapped[int | None] = mapped_column(ForeignKey("dialogs.id", ondelete="CASCADE"))
    # Messages outlive their author's account in rooms the author did not own (2.1.5): a deleted user.
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    # Length (3 KB in UTF-8) is checked by the API; Text avoids a second, character-based limit here.
    text: Mapped[str] = mapped_column(Text)
    # A reply keeps working when the original goes; it just loses the quote.
    reply_to_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Keyset paging: newest messages of a chat, and older ones before a given id.
    __table_args__ = (
        Index("ix_messages_room_id_id", "room_id", "id"),
        Index("ix_messages_dialog_id_id", "dialog_id", "id"),
        CheckConstraint("(room_id IS NULL) <> (dialog_id IS NULL)", name="ck_messages_one_chat"),
    )
