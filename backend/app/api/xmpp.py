"""Jabber (XMPP) support, requirement 6 (ADR 0006).

Two routers:
- `internal`: sign-in checks for Prosody under `/internal/xmpp`. Not under `/api`, so nginx never proxies
  it; a shared secret is the second lock.
- `router`: connection details for users and the admin status screens, under `/api`.
"""

import hmac
import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.contacts import is_blocked
from app.auth import Auth, verify_password
from app.config import get_settings
from app.db import get_session
from app.models import User
from app.ratelimit import XMPP_FAILURES_PER_IP, XMPP_LOGIN, Limiter, count, enforce, refuse_if_blocked
from app.xmpp import XmppAdmin, XmppUnavailable

log = logging.getLogger(__name__)

Db = Annotated[AsyncSession, Depends(get_session)]


async def require_internal_secret(
    x_internal_secret: Annotated[str | None, Header()] = None,
) -> None:
    expected = get_settings().xmpp_internal_secret.encode()
    if x_internal_secret is None or not hmac.compare_digest(x_internal_secret.encode(), expected):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden")


# The secret dependency sits on the router, so it runs before body validation.
internal = APIRouter(
    prefix="/internal/xmpp", tags=["xmpp-internal"], dependencies=[Depends(require_internal_secret)]
)

Name = Annotated[str, Field(max_length=128)]


class AuthIn(BaseModel):
    username: Name
    password: Name
    # The Jabber client's address as Prosody sees it; failures are limited per IP.
    ip: Annotated[str | None, Field(max_length=64)] = None


class UserExistsIn(BaseModel):
    username: Name


class AuthOut(BaseModel):
    # Prosody remembers it per username: a different id means the name now belongs to a new account, and
    # the old account's Jabber data (contacts, offline messages) is wiped before it signs in.
    user_id: int


@internal.post("/auth")
async def xmpp_auth(body: AuthIn, db: Db, limiter: Limiter) -> AuthOut:
    name = body.username.lower()
    # Prosody always sends the client IP; without one there is nothing to key the per-IP limit on.
    ip = body.ip
    if ip:
        refuse_if_blocked(limiter, XMPP_FAILURES_PER_IP, ip)
    # A per-account brake like the web sign-in's (its own counter): guesses through Jabber are slowed down.
    enforce(limiter, XMPP_LOGIN, name)
    user = await db.scalar(select(User).where(func.lower(User.username) == name))
    if not await verify_password(user.password_hash if user else None, body.password) or user is None:
        if ip:
            count(limiter, XMPP_FAILURES_PER_IP, ip)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid_credentials")
    return AuthOut(user_id=user.id)


@internal.post("/user-exists")
async def xmpp_user_exists(body: UserExistsIn, db: Db) -> dict[str, Any]:
    found = await db.scalar(select(User.id).where(func.lower(User.username) == body.username.lower()))
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "user_not_found")
    return {}


class MayContactIn(BaseModel):
    sender: Name
    recipient: Name


class MayContactOut(BaseModel):
    allowed: bool


@internal.post("/may-contact")
async def xmpp_may_contact(body: MayContactIn, db: Db) -> MayContactOut:
    """May Prosody pass a stanza between two chat accounts? Not when either banned the other (2.3.5)."""
    names = {body.sender.lower(), body.recipient.lower()}
    if len(names) == 1:
        return MayContactOut(allowed=True)
    rows = await db.execute(select(User.id).where(func.lower(User.username).in_(names)))
    ids = list(rows.scalars())
    if len(ids) != 2:  # an unknown name: nobody to ban
        return MayContactOut(allowed=True)
    return MayContactOut(allowed=not await is_blocked(db, ids[0], ids[1]))


router = APIRouter(tags=["xmpp"])


def is_site_admin(user: User) -> bool:
    return user.username.lower() in get_settings().site_admin_names()


class XmppInfo(BaseModel):
    domain: str
    jid: str
    client_host: str
    client_port: int
    is_admin: bool


@router.get("/xmpp")
async def xmpp_info(auth: Auth) -> XmppInfo:
    settings = get_settings()
    return XmppInfo(
        domain=settings.xmpp_domain,
        jid=f"{auth.user.username.lower()}@{settings.xmpp_domain}",
        client_host=settings.xmpp_client_host,
        client_port=settings.xmpp_client_port,
        is_admin=is_site_admin(auth.user),
    )


class ClientConnection(BaseModel):
    jid: str
    ip: str | None = None
    secure: bool
    connected_at: str | None = None
    idle: bool = False


class ServerConnection(BaseModel):
    direction: Literal["in", "out"]
    remote: str
    secure: bool
    authenticated: bool
    connected_at: str | None = None


class Traffic(BaseModel):
    remote: str
    stanzas_in: int = 0
    stanzas_out: int = 0
    messages_in: int = 0
    messages_out: int = 0
    bytes_in: int = 0
    bytes_out: int = 0
    connections_in: int = 0
    connections_out: int = 0
    last_activity: str | None = None


class XmppStatus(BaseModel):
    domain: str
    started_at: str | None = None
    now: str | None = None
    clients: list[ClientConnection]
    servers: list[ServerConnection]
    traffic: list[Traffic]


def get_xmpp_admin(request: Request) -> XmppAdmin:
    return request.app.state.xmpp_admin


@router.get("/admin/xmpp/status")
async def xmpp_status(auth: Auth, admin: Annotated[XmppAdmin, Depends(get_xmpp_admin)]) -> XmppStatus:
    if not is_site_admin(auth.user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not_admin")
    try:
        data = await admin.status()
        return XmppStatus.model_validate(_empty_lists(data))
    except XmppUnavailable as exc:
        log.warning("XMPP status unavailable: %s", exc)
    except ValueError:
        log.warning("XMPP status had an unexpected shape")
    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "xmpp_unavailable")


def _empty_lists(data: dict[str, Any]) -> dict[str, Any]:
    # Prosody's JSON encoder writes an empty Lua table as `{}`; an empty list is meant.
    return {k: ([] if k in ("clients", "servers", "traffic") and v == {} else v) for k, v in data.items()}
