"""Shared test fixtures.

Tests run against a real PostgreSQL database named after the app database plus `_test`
(created on first use). Run them through Docker, see the Commands section in the root CLAUDE.md.
"""

import asyncio
import os
import tempfile
from collections.abc import AsyncIterator, Callable

import pytest
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command


def _test_database_url() -> str:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    from app.config import Settings

    url = make_url(Settings().database_url)
    return url.set(database=f"{url.database}_test").render_as_string(hide_password=False)


# Point the app at the test database before anything caches the settings.
TEST_DATABASE_URL = _test_database_url()
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
# Capture mail in memory (app.state.mailer.outbox) instead of sending it over SMTP.
os.environ["MAIL_BACKEND"] = "memory"
# Uploaded files go to a throwaway directory, never to a real volume.
os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="chat-uploads-")
# No XMPP server in tests: best-effort calls to it fail fast on a closed port.
os.environ["XMPP_ADMIN_URL"] = "http://127.0.0.1:9"

from email.message import EmailMessage  # noqa: E402

from fastapi import FastAPI  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from app.main import create_app  # noqa: E402

CSRF_HEADERS = {"X-CSRF-Protection": "1"}


async def _create_database_if_missing(url: str) -> None:
    target = make_url(url)
    admin = create_async_engine(target.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": target.database}
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    finally:
        await admin.dispose()


def _upgrade(url: str) -> None:
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session", autouse=True)
async def database() -> AsyncIterator[str]:
    await _create_database_if_missing(TEST_DATABASE_URL)
    # Alembic's env.py calls asyncio.run, so it needs a thread without a running loop.
    await asyncio.to_thread(_upgrade, TEST_DATABASE_URL)
    yield TEST_DATABASE_URL
    from app.db import get_engine

    await get_engine().dispose()


@pytest.fixture(autouse=True)
async def clean_tables(database: str) -> None:
    """Every test starts with empty tables."""
    import app.models  # noqa: F401  # pyright: ignore[reportUnusedImport]
    from app.db import Base, get_engine

    names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    if names:
        async with get_engine().begin() as conn:
            await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def app() -> FastAPI:
    """A fresh app per test, so in-memory state (rate limits, outbox) does not leak between tests."""
    return create_app()


@pytest.fixture
def outbox(app: FastAPI) -> list[EmailMessage]:
    """Mail the app sent during the test."""
    return app.state.mailer.outbox


@pytest.fixture
async def make_client(app: FastAPI) -> AsyncIterator[Callable[[], AsyncClient]]:
    """Factory for extra clients, each with its own cookie jar (a separate browser).

    Clients send the CSRF header by default. Closed at the end of the test.
    """
    created: list[AsyncClient] = []

    def factory() -> AsyncClient:
        http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=CSRF_HEADERS)
        created.append(http)
        return http

    yield factory
    for http in created:
        await http.aclose()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """A browser-like client with the CSRF header set."""
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers=CSRF_HEADERS
    ) as http:
        yield http
