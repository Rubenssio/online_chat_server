"""FastAPI application entry point. All HTTP routes live under /api (nginx proxies it unchanged)."""

from fastapi import FastAPI

from app.api import health
from app.security import SecurityHeadersMiddleware


def create_app() -> FastAPI:
    app = FastAPI(
        title="Online Chat Server",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(health.router, prefix="/api")
    return app


app = create_app()
