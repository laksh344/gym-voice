"""Disposable-database fixtures for migration, constraint and RLS tests.

Each test session creates fresh databases on the server from
``Settings.resolved_test_admin_url()`` (FORMA_TEST_ADMIN_URL, else the FORMA_DB_*
values shared with docker-compose), runs Alembic to head, and drops them afterwards.
Every test runs inside a transaction that is rolled back. Tests fail (they do not
skip) when the server is unreachable, so a missing database can never look like a pass.
"""

import asyncio
import importlib.util
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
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
def migrated_dsn(make_database: Callable[[], str], admin_dsn: str) -> str:
    """A database at head, with the API login role provisioned exactly as `make db-roles`."""
    dsn = make_database()
    command.upgrade(alembic_config(dsn), "head")
    settings = Settings()
    asyncio.run(
        _load_provisioner().provision(
            admin_dsn, settings.db_app_user, settings.db_app_password.get_secret_value()
        )
    )
    return dsn


@pytest.fixture(scope="session")
def as_api_login() -> Callable[[str], str]:
    """DSN for the same database, logged in as the API role (forma_api)."""
    settings = Settings()

    def build(dsn: str) -> str:
        parts = urlsplit(dsn)
        netloc = (
            f"{quote(settings.db_app_user)}:"
            f"{quote(settings.db_app_password.get_secret_value(), safe='')}"
            f"@{parts.hostname}:{parts.port}"
        )
        return urlunsplit(parts._replace(netloc=netloc))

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
