"""Accounts: register, sign in/out, current user, password change and reset (requirements 2.1.1-2.1.4)."""

import logging
import re
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Annotated, Self

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    Auth,
    clear_cookie,
    hash_password,
    hash_token,
    new_token,
    now_utc,
    start_session,
    verify_password,
)
from app.config import get_settings
from app.db import constraint_name, get_session
from app.mail import Mailer, build_message
from app.models import PasswordResetToken, User, UserSession
from app.ratelimit import LOGIN_PER_EMAIL, Limiter, enforce, rate_limit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

Db = Annotated[AsyncSession, Depends(get_session)]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
Password = Annotated[str, Field(min_length=8, max_length=128)]


def _normalize_email(value: str) -> str:
    value = value.strip().lower()
    if len(value) > 254 or not _EMAIL_RE.match(value):
        raise ValueError("invalid email address")
    return value


class UserOut(BaseModel):
    id: int
    email: str
    username: str
    created_at: datetime

    @classmethod
    def of(cls, user: User) -> Self:
        return cls(id=user.id, email=user.email, username=user.username, created_at=user.created_at)


class RegisterIn(BaseModel):
    email: str
    username: str
    password: Password

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return _normalize_email(value)

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        if not _USERNAME_RE.match(value):
            raise ValueError("username must be 3-32 characters: letters, digits, _ . -")
        return value


class LoginIn(BaseModel):
    # Bounded: the email is also a rate-limit key kept in memory (M10).
    email: str = Field(max_length=320)
    password: str = Field(max_length=128)
    remember: bool = True

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return value.strip().lower()


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: Password


class ForgotIn(BaseModel):
    email: str = Field(max_length=320)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        return value.strip().lower()


class ForgotOut(BaseModel):
    dev_mailbox_url: str | None


class ResetIn(BaseModel):
    token: str = Field(max_length=200)
    new_password: Password


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("register", 10, 60))],
)
async def register(body: RegisterIn, request: Request, response: Response, db: Db) -> UserOut:
    if await db.scalar(select(User.id).where(User.email == body.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "email_taken")
    if await db.scalar(select(User.id).where(func.lower(User.username) == body.username.lower())):
        raise HTTPException(status.HTTP_409_CONFLICT, "username_taken")
    user = User(email=body.email, username=body.username, password_hash=await hash_password(body.password))
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        # A concurrent registration won the race between the checks above and the insert.
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _conflict_code(exc)) from None
    await db.refresh(user)
    await start_session(db, request, response, user, remember=True)
    await db.commit()
    return UserOut.of(user)


def _conflict_code(exc: IntegrityError) -> str:
    return "username_taken" if constraint_name(exc) == "uq_users_username_lower" else "email_taken"


@router.post("/login", dependencies=[Depends(rate_limit("login", 10, 60))])
async def login(body: LoginIn, request: Request, response: Response, db: Db, limiter: Limiter) -> UserOut:
    # Per account too, so guesses spread over many IPs are slowed down as well.
    enforce(limiter, LOGIN_PER_EMAIL, body.email)
    user = await db.scalar(select(User).where(User.email == body.email))
    if not await verify_password(user.password_hash if user else None, body.password) or user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid_credentials")
    await start_session(db, request, response, user, remember=body.remember)
    await db.commit()
    return UserOut.of(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(auth: Auth, request: Request, response: Response, db: Db) -> None:
    await db.execute(delete(UserSession).where(UserSession.id == auth.session.id))
    await db.commit()
    await request.app.state.realtime.end_sessions({auth.session.id})
    clear_cookie(response)


@router.get("/me")
async def me(auth: Auth) -> UserOut:
    return UserOut.of(auth.user)


@router.post(
    "/password/change",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit("password_change", 10, 60))],
)
async def change_password(body: PasswordChangeIn, auth: Auth, db: Db) -> None:
    if not await verify_password(auth.user.password_hash, body.current_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_current_password")
    auth.user.password_hash = await hash_password(body.new_password)
    await _void_reset_tokens(db, auth.user.id)
    await db.commit()


async def _void_reset_tokens(db: AsyncSession, user_id: int) -> None:
    """An older reset mail must not work once the password has been set again."""
    await db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user_id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now_utc())
    )


@router.post(
    "/password/forgot",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit("password_forgot", 5, 15 * 60))],
)
async def forgot_password(body: ForgotIn, request: Request, background: BackgroundTasks, db: Db) -> ForgotOut:
    settings = get_settings()
    user = await db.scalar(select(User).where(User.email == body.email))
    if user is not None:
        token = new_token()
        db.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=now_utc() + timedelta(minutes=settings.password_reset_ttl_minutes),
            )
        )
        await db.commit()
        link = f"{settings.public_url.rstrip('/')}/reset-password?token={token}"
        message = build_message(
            settings,
            to=user.email,
            subject="Reset your Online Chat password",
            body=(
                f"Hello {user.username},\n\n"
                f"Someone asked to reset the password of your Online Chat account.\n"
                f"Open this link to choose a new password (valid for "
                f"{settings.password_reset_ttl_minutes} minutes, one use):\n\n{link}\n\n"
                "If it was not you, ignore this mail; your password stays the same.\n"
            ),
        )
        # Send after responding: a slow SMTP server must not reveal, by timing, that the email exists.
        background.add_task(_send_quietly, request.app.state.mailer, message)
    return ForgotOut(dev_mailbox_url=settings.dev_mailbox_url or None)


async def _send_quietly(mailer: Mailer, message: EmailMessage) -> None:
    try:
        await mailer.send(message)
    except Exception:
        # The log does not contain the token.
        logger.exception("sending password reset mail failed")


@router.post(
    "/password/reset",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit("password_reset", 10, 60))],
)
async def reset_password(body: ResetIn, request: Request, db: Db) -> None:
    now = now_utc()
    # Mark used atomically, so two concurrent requests cannot both use one token.
    user_id = await db.scalar(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.token_hash == hash_token(body.token),
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > now,
        )
        .values(used_at=now)
        .returning(PasswordResetToken.user_id)
    )
    if user_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid_or_expired_token")
    await db.execute(
        update(User).where(User.id == user_id).values(password_hash=await hash_password(body.new_password))
    )
    await _void_reset_tokens(db, user_id)
    # Recovery assumes the account may be compromised: sign out every browser.
    await db.execute(delete(UserSession).where(UserSession.user_id == user_id))
    await db.commit()
    await request.app.state.realtime.end_user(user_id)
    username = await db.scalar(select(User.username).where(User.id == user_id))
    if username is not None:
        request.app.state.xmpp_admin.end_user(username, purge=False)
