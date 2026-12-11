"""FastAPI application entry point. All HTTP routes live under /api (nginx proxies it unchanged)."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import select

from app.api import (
    account,
    attachments,
    auth,
    contacts,
    dialogs,
    health,
    messages,
    rooms,
    sessions,
    unread,
    ws,
    xmpp,
)
from app.config import get_settings
from app.db import get_sessionmaker
from app.files import FileStore
from app.mail import make_mailer
from app.models import Attachment
from app.ratelimit import RateLimiter
from app.realtime import Realtime
from app.security import SecurityHeadersMiddleware
from app.xmpp import XmppAdmin

log = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncGenerator[None]:
    # Files left by a crash between storing and committing, or between a delete's commit and the file
    # removal. Safe only before requests are served (no upload in flight).
    files: FileStore = app.state.files
    async with get_sessionmaker()() as db:
        known = set(await db.scalars(select(Attachment.storage_key)))
    removed = files.sweep_orphans(known)
    if removed:
        log.info("removed %d orphaned upload file(s)", removed)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Online Chat Server",
        docs_url="/api/docs" if settings.api_docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.api_docs else None,
        lifespan=_lifespan,
    )
    # In-memory, per process (ADR 0004). A fresh app gets fresh state, which keeps tests independent.
    app.state.rate_limiter = RateLimiter()
    app.state.mailer = make_mailer(settings)
    app.state.realtime = Realtime(afk_seconds=settings.presence_afk_seconds)
    app.state.files = FileStore(settings.upload_dir)
    app.state.xmpp_admin = XmppAdmin(settings.xmpp_admin_url, settings.xmpp_internal_secret)
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(health.router, prefix="/api")
    app.include_router(auth.router, prefix="/api")
    app.include_router(account.router, prefix="/api")
    app.include_router(sessions.router, prefix="/api")
    app.include_router(rooms.router, prefix="/api")
    app.include_router(messages.router, prefix="/api")
    app.include_router(contacts.router, prefix="/api")
    app.include_router(dialogs.router, prefix="/api")
    app.include_router(attachments.router, prefix="/api")
    app.include_router(unread.router, prefix="/api")
    app.include_router(xmpp.router, prefix="/api")
    # Not under /api: nginx does not proxy it; only Prosody on the compose network calls it.
    app.include_router(xmpp.internal)
    app.include_router(ws.router)
    return app


app = create_app()
