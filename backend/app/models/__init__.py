"""ORM models. Import every model module here so Alembic sees it."""

from app.models.attachment import Attachment
from app.models.contact import Dialog, FriendRequest, Friendship, UserBan
from app.models.message import Message
from app.models.room import Room, RoomBan, RoomInvitation, RoomMember
from app.models.user import PasswordResetToken, User, UserSession

__all__ = [
    "Attachment",
    "Dialog",
    "FriendRequest",
    "Friendship",
    "Message",
    "PasswordResetToken",
    "Room",
    "RoomBan",
    "RoomInvitation",
    "RoomMember",
    "User",
    "UserBan",
    "UserSession",
]
