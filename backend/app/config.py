"""Application settings, read from environment variables.

Every value has a development default so `docker compose up` works on a clean clone without `.env`.
A hosted deployment overrides them through the environment only.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://chat:chat@localhost:5432/chat"
    log_level: str = "info"


@lru_cache
def get_settings() -> Settings:
    return Settings()
