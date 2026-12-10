"""Contacts: friend requests, friendships, user-to-user bans, personal dialogs (requirements 2.3.x, 2.5.1).

Pairs are stored once, with the smaller user id first (`user_a_id < user_b_id`), so "are A and B friends" is
one primary-key lookup whichever side asks.
"""

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class FriendRequest(Base):
    __tablename__ = "friend_requests"

    from_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    to_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    text: Mapped[str] = mapped_column(String(500), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Friendship(Base):
    __tablename__ = "friendships"

    user_a_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    user_b_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (CheckConstraint("user_a_id < user_b_id", name="ck_friendships_ordered_pair"),)


class UserBan(Base):
    """`banner_id` has banned `banned_id` (one direction; 2.3.5)."""

    __tablename__ = "user_bans"

    banner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    banned_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Dialog(Base):
    """A personal chat with the fixed participant list of two users (2.5.1). Made by its first message."""

    __tablename__ = "dialogs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_a_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    user_b_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Read markers (2.7.1): newest message id each side has read; 0 = nothing read yet.
    user_a_last_read_id: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    user_b_last_read_id: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("user_a_id < user_b_id", name="ck_dialogs_ordered_pair"),
        UniqueConstraint("user_a_id", "user_b_id", name="uq_dialogs_pair"),
    )
