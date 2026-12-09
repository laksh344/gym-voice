"""Async database access.

Every user-scoped transaction runs as role ``forma_app`` (no BYPASSRLS) with
``app.user_id`` set for that transaction only (DATABASE_SCHEMA §9, SECURITY §3).
The ``user_id`` must come from the authenticated session, never from request bodies
or model output (AGENTS.md rule 3).
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.settings import Settings

APP_ROLE = "forma_app"
# Pre-auth role (D-010): users' identity columns, auth tables, audit inserts only.
AUTH_ROLE = "forma_auth"


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.resolved_database_url(),
        pool_pre_ping=True,
        connect_args={"timeout": settings.db_connect_timeout_s},
    )


async def ping(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def begin_user_scope(conn: AsyncConnection, user_id: UUID) -> None:
    """Switch the current transaction to forma_app acting for ``user_id``."""
    await conn.execute(text(f"SET LOCAL ROLE {APP_ROLE}"))
    await conn.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)})


async def begin_auth_scope(conn: AsyncConnection) -> None:
    """Switch the current transaction to forma_auth (no user known yet)."""
    await conn.execute(text(f"SET LOCAL ROLE {AUTH_ROLE}"))


@asynccontextmanager
async def auth_transaction(engine: AsyncEngine) -> AsyncGenerator[AsyncConnection]:
    async with engine.begin() as conn:
        await begin_auth_scope(conn)
        yield conn


@asynccontextmanager
async def user_transaction(engine: AsyncEngine, user_id: UUID) -> AsyncGenerator[AsyncConnection]:
    async with engine.begin() as conn:
        await begin_user_scope(conn, user_id)
        yield conn
