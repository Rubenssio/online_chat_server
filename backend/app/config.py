"""Application settings, read from environment variables.

Every value has a development default so `docker compose up` works on a clean clone without `.env`.
A hosted deployment overrides them through the environment only.
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://chat:chat@localhost:5432/chat"
    log_level: str = "info"
    # Generated OpenAPI pages at /api/docs. Off unless asked for: docs/api.md is the contract (M10).
    api_docs: bool = False

    # Public address of the app, used in links sent by mail.
    public_url: str = "http://localhost:3080"

    # Sessions (ADR 0002).
    session_ttl_days: int = 30
    cookie_secure: bool = False

    # Mail. `smtp` sends through the SMTP server below; `memory` keeps mail in a list (tests).
    mail_backend: Literal["smtp", "memory"] = "smtp"
    smtp_host: str = "mailpit"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = False
    mail_from: str = "Online Chat <no-reply@chat.local>"
    # Shown by the reset screen as "where to find the mail" in development. Empty in production.
    dev_mailbox_url: str = "http://localhost:8025"

    password_reset_ttl_minutes: int = 60

    # Uploaded files (3.4): a directory on the local file system, a named volume in Compose (ADR 0005).
    upload_dir: str = "/data/uploads"

    # A tab with no user activity for this long is idle; a user whose tabs are all idle is AFK (2.2.2).
    presence_afk_seconds: float = 60

    # Jabber / XMPP (ADR 0006). Prosody signs users in through /internal/xmpp with this shared secret and
    # serves the admin status on its internal HTTP port.
    xmpp_domain: str = "chat-a.test"
    # Dev default; a hosted deployment sets its own. Only containers on the compose network can use it.
    xmpp_internal_secret: str = "dev-xmpp-secret"  # noqa: S105
    xmpp_admin_url: str = "http://xmpp:5280"
    # Shown to users as "where to point your Jabber client".
    xmpp_client_host: str = "localhost"
    xmpp_client_port: int = 5222
    # Usernames (comma separated, case-insensitive) that may open the admin screens.
    site_admins: str = "admin"

    def site_admin_names(self) -> frozenset[str]:
        return frozenset(name.strip().lower() for name in self.site_admins.split(",") if name.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
