"""Active sessions: list with browser/IP and revoke one by one (requirement 2.2.4)."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Auth, browser_label, clear_cookie, now_utc, session_expired
from app.config import get_settings
from app.db import get_session
from app.models import UserSession

router = APIRouter(prefix="/sessions", tags=["sessions"])

Db = Annotated[AsyncSession, Depends(get_session)]


class SessionOut(BaseModel):
    id: int
    browser: str
    user_agent: str
    ip: str | None
    created_at: datetime
    last_seen_at: datetime
    current: bool


@router.get("")
async def list_sessions(auth: Auth, db: Db) -> list[SessionOut]:
    settings = get_settings()
    now = now_utc()
    rows = await db.scalars(
        select(UserSession)
        .where(UserSession.user_id == auth.user.id)
        .order_by(UserSession.created_at.desc(), UserSession.id.desc())
    )
    return [
        SessionOut(
            id=s.id,
            browser=browser_label(s.user_agent),
            user_agent=s.user_agent,
            ip=s.ip,
            created_at=s.created_at,
            last_seen_at=s.last_seen_at,
            current=s.id == auth.session.id,
        )
        for s in rows
        if not session_expired(s, settings, now)
    ]


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    auth: Auth,
    request: Request,
    response: Response,
    db: Db,
) -> None:
    deleted = await db.scalar(
        delete(UserSession)
        .where(UserSession.id == session_id, UserSession.user_id == auth.user.id)
        .returning(UserSession.id)
    )
    if deleted is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "session_not_found")
    await db.commit()
    # Its open tabs end too (close code 4401), so a revoked browser notices without a reload.
    await request.app.state.realtime.end_sessions({session_id})
    if session_id == auth.session.id:
        clear_cookie(response)
