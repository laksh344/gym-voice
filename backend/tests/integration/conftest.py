"""Disposable-database fixtures for migration, constraint and RLS tests.

Each test session creates fresh databases on the server from
``Settings.resolved_test_admin_url()`` (FORMA_TEST_ADMIN_URL, else the FORMA_DB_*
values shared with docker-compose), runs Alembic to head, and drops them afterwards.
Every test runs inside a transaction that is rolled back. Tests fail (they do not
skip) when the server is unreachable, so a missing database can never look like a pass.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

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


@pytest.fixture(scope="session")
def migrated_dsn(make_database: Callable[[], str]) -> str:
    dsn = make_database()
    command.upgrade(alembic_config(dsn), "head")
    return dsn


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
