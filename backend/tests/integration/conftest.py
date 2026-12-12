"""Disposable-database fixtures for migration, constraint and RLS tests.

Each test session creates fresh databases on the server from
``Settings.resolved_test_admin_url()`` (FORMA_TEST_ADMIN_URL, else the FORMA_DB_*
values shared with docker-compose), runs Alembic to head, and drops them afterwards.
Every test runs inside a transaction that is rolled back. Tests fail (they do not
skip) when the server is unreachable, so a missing database can never look like a pass.
"""

import asyncio
import importlib.util
import secrets
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import asyncpg
import pytest
from alembic import command
from alembic.config import Config

from app.settings import Settings

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


def _admin_dsn() -> str:
    url = Settings().resolved_test_admin_url()
    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    try:
        asyncio.run(_admin_execute(dsn, "SELECT 1"))
    except (OSError, asyncpg.PostgresError) as exc:
        pytest.fail(
            f"Test database server unreachable ({type(exc).__name__}). Start it with "
            "`make db-up`, check FORMA_DB_* in .env, then run `make db-test-migrations` "
            "(see docs/DEVELOPMENT.md)."
        )
    return dsn


def _with_database(dsn: str, database: str) -> str:
    parts = urlsplit(dsn)
    return urlunsplit(parts._replace(path=f"/{database}"))


async def _admin_execute(dsn: str, sql: str) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


def alembic_config(dsn: str) -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.attributes["database_url"] = dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
    return cfg


@pytest.fixture(scope="session")
def alembic_config_for() -> Callable[[str], Config]:
    return alembic_config


@pytest.fixture(scope="session")
def admin_dsn() -> str:
    return _admin_dsn()


@pytest.fixture(scope="session")
def make_database(admin_dsn: str) -> Iterator[Callable[[], str]]:
    """Factory for empty throwaway databases; all are dropped at session end."""
    created: list[str] = []

    def make() -> str:
        name = f"forma_test_{uuid.uuid4().hex[:12]}"
        asyncio.run(_admin_execute(admin_dsn, f'CREATE DATABASE "{name}"'))
        created.append(name)
        return _with_database(admin_dsn, name)

    yield make
    for name in created:
        asyncio.run(_admin_execute(admin_dsn, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def _load_provisioner() -> Any:
    spec = importlib.util.spec_from_file_location(
        "provision_roles", BACKEND.parent / "scripts" / "provision_roles.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def provisioner() -> Any:
    """scripts/provision_roles.py, the code `make db-roles` runs."""
    return _load_provisioner()


@pytest.fixture(scope="session")
def migrated_dsn(make_database: Callable[[], str]) -> str:
    """A database at head (migrations create the NOLOGIN roles forma_app/forma_auth)."""
    dsn = make_database()
    command.upgrade(alembic_config(dsn), "head")
    return dsn


TEST_NOTICE_VERSION = "2026-12-11.1"


def publish_notices_sync(dsn: str, registry: Any = None, env: str = "test") -> list[Any]:
    """Publish consent notice versions as the owner, the way `make db-notices` does.

    Defaults to a synthetic registry (every purpose at one version) so tests don't depend
    on the shipped notice text; pass `load_notices()` to publish the shipped files.
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.consent.notices import synthetic_registry
    from app.consent.publish import publish_notices

    async def run() -> list[Any]:
        engine = create_async_engine(dsn.replace("postgresql://", "postgresql+asyncpg://", 1))
        try:
            async with engine.begin() as conn:
                notices = registry or synthetic_registry(TEST_NOTICE_VERSION)
                return await publish_notices(conn, notices, env)
        finally:
            await engine.dispose()

    return asyncio.run(run())


@pytest.fixture(scope="session")
def publish_notices_to() -> Callable[..., list[Any]]:
    return publish_notices_sync


@pytest.fixture(scope="session")
def consent_dsn(migrated_dsn: str) -> str:
    """The shared database with the shipped consent notices published (idempotent)."""
    publish_notices_sync(migrated_dsn)
    return migrated_dsn


@pytest.fixture
def unpublished_consent_dsn(make_database: Callable[[], str]) -> str:
    """A migrated database of its own where no consent notice is published yet."""
    dsn = make_database()
    command.upgrade(alembic_config(dsn), "head")
    return dsn


@pytest.fixture
def fresh_consent_dsn(unpublished_consent_dsn: str) -> str:
    """A database of its own, for tests that publish synthetic notice versions."""
    publish_notices_sync(unpublished_consent_dsn)
    return unpublished_consent_dsn


@pytest.fixture(scope="session")
def owner_role(admin_dsn: str) -> str:
    """The account tests administer with, read from the server rather than assumed."""

    async def current_user() -> str:
        conn = await asyncpg.connect(admin_dsn)
        try:
            return str(await conn.fetchval("SELECT current_user"))
        finally:
            await conn.close()

    return asyncio.run(current_user())


@dataclass(frozen=True)
class ApiLogin:
    role: str
    password: str


@pytest.fixture(scope="session")
def api_login(migrated_dsn: str, admin_dsn: str) -> Iterator[ApiLogin]:
    """A disposable API login role, provisioned exactly as `make db-roles` provisions
    forma_api, and dropped afterwards. Roles are server-wide: tests must never reset the
    real forma_api's password or memberships, which other databases may be using."""
    login = ApiLogin(
        role=f"forma_api_test_{uuid.uuid4().hex[:12]}", password=secrets.token_urlsafe(24)
    )
    asyncio.run(_load_provisioner().provision(admin_dsn, login.role, login.password))
    yield login
    asyncio.run(
        _admin_execute(
            admin_dsn,
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            f" WHERE usename = '{login.role}'; DROP ROLE IF EXISTS \"{login.role}\"",
        )
    )


def with_login(dsn: str, user: str, password: str) -> str:
    """Replace only the credentials. The host/port text is kept verbatim, so an omitted
    port stays omitted and an IPv6 literal keeps its brackets."""
    parts = urlsplit(dsn)
    host_port = parts.netloc.rpartition("@")[2]
    netloc = f"{quote(user, safe='')}:{quote(password, safe='')}@{host_port}"
    return urlunsplit(parts._replace(netloc=netloc))


@pytest.fixture(scope="session")
def dsn_with_login() -> Callable[[str, str, str], str]:
    return with_login


@pytest.fixture(scope="session")
def as_api_login(api_login: ApiLogin) -> Callable[[str], str]:
    """DSN for the same database, logged in as the disposable API login role."""

    def build(dsn: str) -> str:
        return with_login(dsn, api_login.role, api_login.password)

    return build


@pytest.fixture
async def conn(migrated_dsn: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection inside a transaction that is always rolled back."""
    connection = await asyncpg.connect(migrated_dsn)
    tx = connection.transaction()
    await tx.start()
    try:
        yield connection
    finally:
        await tx.rollback()
        await connection.close()
