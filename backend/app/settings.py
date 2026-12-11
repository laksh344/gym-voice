"""Runtime settings, read from FORMA_* environment variables and an optional .env.

Precedence: process environment > .env > defaults. The database URL is built from
the same FORMA_DB_* values that docker-compose.yml reads from .env, so the local
container and every app/migration/test process agree on host, port and
credentials. FORMA_DATABASE_URL / FORMA_TEST_ADMIN_URL, when set, override that
(CI and deployed environments).
"""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

_DRIVER = "postgresql+asyncpg"
_ADMIN_DATABASE = "postgres"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FORMA_", env_file=".env", extra="ignore", frozen=True
    )

    env: Literal["local", "test", "ci", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Local Docker defaults; same variable names as docker-compose.yml.
    db_host: str = "127.0.0.1"
    db_port: int = 5432
    db_name: str = "forma"
    # Owner account: migrations, role provisioning, test database admin. Never the API.
    db_user: str = "forma"
    db_password: SecretStr = SecretStr("forma")
    # API login role (NOINHERIT; SET LOCAL ROLE forma_app / forma_auth per transaction).
    db_app_user: str = "forma_api"
    db_app_password: SecretStr = SecretStr("forma_api")
    db_connect_timeout_s: float = 3.0

    # Full SQLAlchemy URLs (postgresql+asyncpg://...). Override the parts above.
    database_url: SecretStr | None = None
    migration_database_url: SecretStr | None = None
    test_admin_url: SecretStr | None = None

    def _url_for(self, user: str, password: SecretStr, database: str) -> str:
        return URL.create(
            _DRIVER,
            username=user,
            password=password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=database,
        ).render_as_string(hide_password=False)

    def resolved_database_url(self) -> str:
        """Runtime URL for the API: logs in as the NOINHERIT app role."""
        if self.database_url is not None:
            return self.database_url.get_secret_value()
        return self._url_for(self.db_app_user, self.db_app_password, self.db_name)

    def resolved_migration_url(self) -> str:
        """Owner URL for Alembic and role provisioning."""
        if self.migration_database_url is not None:
            return self.migration_database_url.get_secret_value()
        return self._url_for(self.db_user, self.db_password, self.db_name)

    def resolved_test_admin_url(self) -> str:
        """Server-level owner URL used to create and drop throwaway test databases."""
        if self.test_admin_url is not None:
            return self.test_admin_url.get_secret_value()
        return self._url_for(self.db_user, self.db_password, _ADMIN_DATABASE)


@lru_cache
def get_settings() -> Settings:
    return Settings()
