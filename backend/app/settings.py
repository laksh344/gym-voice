"""Runtime settings, read from FORMA_* environment variables (and an optional .env)."""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FORMA_", env_file=".env", extra="ignore", frozen=True
    )

    env: Literal["local", "test", "ci", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # SQLAlchemy URL using the asyncpg driver, e.g. postgresql+asyncpg://user:pw@host:5432/db
    database_url: SecretStr = SecretStr("postgresql+asyncpg://forma:forma@127.0.0.1:5432/forma")
    db_connect_timeout_s: float = 3.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
