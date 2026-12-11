"""Consent service against the database: the feature check and racing changes (D-013).

The race holds the per-user consent lock from an owner connection while two changes queue
behind it in a known order, then lets go; Postgres grants the waiters in queue order.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.consent import service
from app.consent.notices import NoticeRegistry, NoticeVersion, load_notices, text_sha256
from app.consent.service import Applied, Decision
from app.db import user_transaction

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

V1, V2 = "2026-12-11.1", "2026-12-20.1"
NOTICES = load_notices()


@pytest.fixture
async def engine(
    migrated_dsn: str, as_api_login: Callable[[str], str]
) -> AsyncIterator[AsyncEngine]:
    url = as_api_login(migrated_dsn).replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(url)
    try:
        yield engine
    finally:
        await engine.dispose()


async def new_user(dsn: str) -> uuid.UUID:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetchval(
            "INSERT INTO users (apple_sub, adult_declared_at) VALUES ($1, now()) RETURNING id",
            f"synthetic-sub-{uuid.uuid4()}",
        )
    finally:
        await conn.close()


async def decide(
    engine: AsyncEngine, user: uuid.UUID, *decisions: Decision, registry: NoticeRegistry = NOTICES
) -> service.ApplyOutcome:
    return await service.apply_decisions(
        engine, user, registry, source="settings", decisions=list(decisions)
    )


async def allowed(
    engine: AsyncEngine, user: uuid.UUID, *purposes: Any, registry: NoticeRegistry = NOTICES
) -> bool:
    async with user_transaction(engine, user) as conn:
        return await service.require_consent(conn, user, registry, *purposes)


def material_bump(purpose: str) -> NoticeRegistry:
    text = "Synthetic notice"
    entry = NoticeVersion.model_validate(
        {"version": V2, "status": "draft", "material": True, "sha256": {"en": text_sha256(text)}}
    )
    key: Any = purpose
    versions = dict(NOTICES.versions)
    versions[key] = (*versions[key], entry)
    return NoticeRegistry(versions=versions, texts={**NOTICES.texts, (key, V2, "en"): text})


async def test_require_consent_checks_purpose_parents_and_notices(
    engine: AsyncEngine, migrated_dsn: str
) -> None:
    user = await new_user(migrated_dsn)
    assert not await allowed(engine, user, "transcript_retention")

    granted = await decide(
        engine,
        user,
        Decision("voice_processing", True, V1),
        Decision("transcript_retention", True, V1),
    )
    assert isinstance(granted, Applied)
    assert await allowed(engine, user, "transcript_retention")
    assert await allowed(engine, user, "voice_processing", "transcript_retention")
    assert not await allowed(engine, user, "transcript_retention", "memory")

    # A material change to the parent's notice stops the dependent too.
    bumped = material_bump("voice_processing")
    assert not await allowed(engine, user, "transcript_retention", registry=bumped)

    await decide(engine, user, Decision("voice_processing", False))
    assert not await allowed(engine, user, "voice_processing")
    assert not await allowed(engine, user, "transcript_retention")


async def test_require_consent_is_per_user(engine: AsyncEngine, migrated_dsn: str) -> None:
    alice, bob = await new_user(migrated_dsn), await new_user(migrated_dsn)
    await decide(engine, alice, Decision("memory", True, V1))
    assert await allowed(engine, alice, "memory")
    assert not await allowed(engine, bob, "memory")
    # Asking about another user from inside your own transaction sees nothing (RLS).
    async with user_transaction(engine, bob) as conn:
        assert not await service.require_consent(conn, alice, NOTICES, "memory")


async def _waiters(monitor: asyncpg.Connection) -> int:
    count = await monitor.fetchval(
        "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid"
        " WHERE NOT l.granted AND l.locktype = 'advisory' AND a.datname = current_database()"
    )
    return int(count)


@pytest.mark.parametrize("order", ["grant-then-withdraw", "withdraw-then-grant"])
async def test_racing_changes_serialize_per_user(
    engine: AsyncEngine, migrated_dsn: str, order: str
) -> None:
    user = await new_user(migrated_dsn)
    grant = Decision("memory", True, V1)
    withdraw = Decision("memory", False)
    first, second = (grant, withdraw) if order == "grant-then-withdraw" else (withdraw, grant)
    second_engine = create_async_engine(engine.url)

    holder = await asyncpg.connect(migrated_dsn)
    monitor = await asyncpg.connect(migrated_dsn)
    try:
        tx = holder.transaction()
        await tx.start()
        key = service._consent_lock_key(user)  # pyright: ignore[reportPrivateUsage]
        await holder.execute("SELECT pg_advisory_xact_lock($1)", key)
        tasks: list[asyncio.Task[service.ApplyOutcome]] = []
        for index, (eng, decision) in enumerate(((engine, first), (second_engine, second)), 1):
            tasks.append(asyncio.create_task(decide(eng, user, decision)))
            for _ in range(500):
                if await _waiters(monitor) >= index:
                    break
                await asyncio.sleep(0.01)
            else:
                raise AssertionError(f"expected {index} blocked consent changes")
        await tx.commit()
        results = await asyncio.gather(*tasks)
    finally:
        await holder.close()
        await monitor.close()
        await second_engine.dispose()

    assert all(isinstance(r, Applied) and len(r.changes) == 1 for r in results)
    rows = await _rows(migrated_dsn, user)
    open_rows = [r for r in rows if r["withdrawn_at"] is None]
    assert len(rows) == 2 and len(open_rows) == 1
    assert open_rows[0]["granted"] is second.granted


async def _rows(dsn: str, user: uuid.UUID) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetch(
            "SELECT granted, withdrawn_at FROM consent_records WHERE user_id = $1", user
        )
    finally:
        await conn.close()
