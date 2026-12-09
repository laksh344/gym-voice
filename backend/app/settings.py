"""Runtime settings, read from FORMA_* environment variables and an optional .env.

Precedence: process environment > .env > defaults. The database URL is built from
the same FORMA_DB_* values that docker-compose.yml reads from .env, so the local
container and every app/migration/test process agree on host, port and
credentials. FORMA_DATABASE_URL / FORMA_TEST_ADMIN_URL, when set, override that
(CI and deployed environments).
"""

from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

_DRIVER = "postgresql+asyncpg"
_ADMIN_DATABASE = "postgres"

# Environments where missing auth keys may be generated per process (with a warning).
EPHEMERAL_KEY_ENVS: frozenset[str] = frozenset({"local", "test", "ci"})


class RateLimit(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    limit: int = Field(ge=1)
    window_s: int = Field(ge=1, le=86_400)


class AuthRateLimits(BaseModel):
    """Fixed-window auth limits (SECURITY §4, D-011). Override with FORMA_AUTH_RATE_LIMITS
    as JSON, e.g. ``{"ip": {"limit": 60, "window_s": 60}}``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Per client IP, separately for sign-in and refresh.
    ip: RateLimit = RateLimit(limit=30, window_s=60)
    # Per Apple account (sign-in) and per session family (refresh).
    apple_sub: RateLimit = RateLimit(limit=10, window_s=300)
    refresh_family: RateLimit = RateLimit(limit=10, window_s=60)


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

    # Auth (TRD ADR-007, SECURITY §3/§4). Keys are required outside EPHEMERAL_KEY_ENVS.
    # Ed25519 private key, PKCS#8 PEM, signing backend access tokens.
    jwt_private_key: SecretStr | None = None
    # base64url, at least 32 bytes: derives refresh tokens and rate-limit buckets.
    refresh_token_key: SecretStr | None = None
    jwt_issuer: str = "urn:forma:api"
    jwt_audience: str = "urn:forma:app"
    access_token_ttl_s: int = Field(default=900, ge=60, le=3600)
    refresh_token_ttl_s: int = Field(default=30 * 86_400, ge=3600)
    # Idempotency replay window for sign-in and refresh retries (TRD §4.3).
    idempotency_window_s: int = Field(default=48 * 3600, ge=60)
    # Sign in with Apple: accepted `aud` values (bundle / Services IDs). Empty rejects all.
    apple_audiences: tuple[str, ...] = ()
    apple_jwks_url: str = "https://appleid.apple.com/auth/keys"
    auth_rate_limits: AuthRateLimits = AuthRateLimits()
    # Reverse proxies whose X-Forwarded-For entries are trusted; 0 = use the socket peer.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)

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
