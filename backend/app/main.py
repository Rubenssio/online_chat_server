"""FastAPI application entry point. All HTTP routes live under /api (nginx proxies it unchanged)."""

from fastapi import FastAPI

from app.api import auth, health, sessions
from app.config import get_settings
from app.mail import make_mailer
from app.ratelimit import RateLimiter
from app.security import SecurityHeadersMiddleware


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Online Chat Server",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    # In-memory, per process (ADR 0004). A fresh app gets fresh state, which keeps tests independent.
    app.state.rate_limiter = RateLimiter()
    app.state.mailer = make_mailer(settings)
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(health.router, prefix="/api")
    app.include_router(auth.router, prefix="/api")
    app.include_router(sessions.router, prefix="/api")
    return app


app = create_app()
