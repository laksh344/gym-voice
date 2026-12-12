"""Consent service against the database: authorization, locking and the feature check (D-013).

Races hold a lock from another connection while work queues behind it in a known order,
then let go; ``pg_stat_activity`` shows which backends are waiting on a lock.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.consent import service
from app.consent.notices import NoticeRegistry, NoticeVersion, synthetic_registry, text_sha256
from app.consent.publish import publish_notices
from app.consent.service import Applied, Decided, Decision, Replayed, SessionInactive
from app.db import user_transaction

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

V1, V2 = "2026-12-11.1", "2026-12-20.1"
NOTICES = synthetic_registry(V1)  # what the fixtures publish


@dataclass(frozen=True)
class Account:
    user_id: uuid.UUID
    session_id: uuid.UUID


EngineFor = Callable[[str], AsyncEngine]


@pytest.fixture
async def engine_for(as_api_login: Callable[[str], str]) -> AsyncIterator[EngineFor]:
    engines: list[AsyncEngine] = []

    def make(dsn: str) -> AsyncEngine:
        url = as_api_login(dsn).replace("postgresql://", "postgresql+asyncpg://", 1)
        engines.append(create_async_engine(url))
        return engines[-1]

    try:
        yield make
    finally:
        for engine in engines:
            await engine.dispose()


@pytest.fixture
def engine(engine_for: EngineFor, consent_dsn: str) -> AsyncEngine:
    return engine_for(consent_dsn)


async def publish(dsn: str, registry: NoticeRegistry) -> None:
    """Publish as the owner (the sync conftest helper can't run inside an async test)."""
    engine = create_async_engine(dsn.replace("postgresql://", "postgresql+asyncpg://", 1))
    try:
        async with engine.begin() as conn:
            await publish_notices(conn, registry, "test")
    finally:
        await engine.dispose()


async def owner(dsn: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def new_account(dsn: str) -> Account:
    conn = await asyncpg.connect(dsn)
    try:
        user = await conn.fetchval(
            "INSERT INTO users (apple_sub, adult_declared_at) VALUES ($1, now()) RETURNING id",
            f"synthetic-sub-{uuid.uuid4()}",
        )
        family = await conn.fetchval(
            "INSERT INTO auth_session_families (user_id, install_id) VALUES ($1, $2) RETURNING id",
            user,
            uuid.uuid4(),
        )
        return Account(user, family)
    finally:
        await conn.close()


def render(outcome: Decided) -> tuple[int, dict[str, Any]]:
    return (200 if isinstance(outcome, Applied) else 422), {"outcome": type(outcome).__name__}


def idempotency(key: uuid.UUID | None = None, body: bytes = b"body") -> service.Idempotency:
    return service.Idempotency(key or uuid.uuid4(), body.ljust(32, b"\0"), timedelta(hours=48))


async def decide(
    engine: AsyncEngine, account: Account, *decisions: Decision, key: uuid.UUID | None = None
) -> service.ApplyOutcome:
    return await service.apply_decisions(
        engine,
        user_id=account.user_id,
        session_id=account.session_id,
        source="settings",
        decisions=list(decisions),
        idempotency=idempotency(key),
        render=render,
    )


async def allowed(engine: AsyncEngine, user: uuid.UUID, *purposes: Any) -> bool:
    async with user_transaction(engine, user) as conn:
        return await service.require_consent(conn, user, *purposes)


async def rows(dsn: str, user: uuid.UUID) -> list[asyncpg.Record]:
    return await owner(
        dsn,
        "SELECT purpose, granted, notice_version, granted_at, withdrawn_at FROM consent_records"
        " WHERE user_id = $1 ORDER BY granted_at, id",
        user,
    )


async def lock_waiters(monitor: asyncpg.Connection) -> int:
    count = await monitor.fetchval(
        "SELECT count(*) FROM pg_stat_activity"
        " WHERE wait_event_type = 'Lock' AND datname = current_database()"
    )
    return int(count)


async def until_waiting(monitor: asyncpg.Connection, expected: int) -> None:
    for _ in range(500):
        if await lock_waiters(monitor) >= expected:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"expected {expected} blocked transaction(s)")


async def started(
    monitor: asyncpg.Connection, expected: int, work: Awaitable[Any]
) -> asyncio.Task[Any]:
    async def run() -> Any:
        return await work

    task = asyncio.create_task(run())
    await until_waiting(monitor, expected)
    return task


# --------------------------------------------------------------- the feature check


async def test_require_consent_checks_purpose_parents_and_notices(
    engine_for: EngineFor,
    fresh_consent_dsn: str,
) -> None:
    engine = engine_for(fresh_consent_dsn)
    account = await new_account(fresh_consent_dsn)
    user = account.user_id
    assert not await allowed(engine, user, "transcript_retention")

    granted = await decide(
        engine,
        account,
        Decision("voice_processing", True, V1),
        Decision("transcript_retention", True, V1),
    )
    assert isinstance(granted, Applied)
    assert await allowed(engine, user, "transcript_retention")
    assert await allowed(engine, user, "voice_processing", "transcript_retention")
    assert not await allowed(engine, user, "transcript_retention", "memory")

    # Publishing a material change to the parent's notice stops the dependent too.
    text = "# Synthetic notice\n"
    entry = NoticeVersion.model_validate(
        {"version": V2, "status": "approved", "material": True, "sha256": {"en": text_sha256(text)}}
    )
    versions = dict(NOTICES.versions)
    versions["voice_processing"] = (*versions["voice_processing"], entry)
    await publish(fresh_consent_dsn, NoticeRegistry(versions=versions, texts={}))
    assert not await allowed(engine, user, "transcript_retention")
    assert isinstance(
        await decide(engine, account, Decision("voice_processing", True, V2)), Applied
    )
    assert await allowed(engine, user, "transcript_retention")

    await decide(engine, account, Decision("voice_processing", False))
    assert not await allowed(engine, user, "voice_processing")
    assert not await allowed(engine, user, "transcript_retention")


async def test_require_consent_is_per_user(engine: AsyncEngine, consent_dsn: str) -> None:
    alice, bob = await new_account(consent_dsn), await new_account(consent_dsn)
    await decide(engine, alice, Decision("memory", True, V1))
    assert await allowed(engine, alice.user_id, "memory")
    assert not await allowed(engine, bob.user_id, "memory")
    # Asking about another user from inside your own transaction sees nothing (RLS).
    async with user_transaction(engine, bob.user_id) as conn:
        assert not await service.require_consent(conn, alice.user_id, "memory")


# --------------------------------------------------------------- authorization (review P1)


@pytest.mark.parametrize(
    "revoke",
    [
        "UPDATE users SET status = 'suspended' WHERE id = $1",
        "UPDATE auth_session_families SET status = 'revoked', revoked_at = now(),"
        " revoked_reason = 'logout' WHERE user_id = $1",
    ],
    ids=["account suspended", "session revoked"],
)
async def test_authorization_ending_mid_request_refuses_the_change(
    engine: AsyncEngine, consent_dsn: str, revoke: str
) -> None:
    account = await new_account(consent_dsn)
    # The request authenticated earlier; the account or session ends while it is in flight.
    holder = await asyncpg.connect(consent_dsn)
    monitor = await asyncpg.connect(consent_dsn)
    try:
        tx = holder.transaction()
        await tx.start()
        await holder.execute(revoke, account.user_id)
        task = await started(monitor, 1, decide(engine, account, Decision("memory", True, V1)))
        await tx.commit()
        assert isinstance(await task, SessionInactive)
    finally:
        await holder.close()
        await monitor.close()
    assert await rows(consent_dsn, account.user_id) == []
    assert (
        await owner(
            consent_dsn, "SELECT 1 FROM idempotency_records WHERE user_id = $1", account.user_id
        )
        == []
    )


async def test_a_change_in_flight_holds_off_revocation(
    engine: AsyncEngine, consent_dsn: str
) -> None:
    account = await new_account(consent_dsn)
    monitor = await asyncpg.connect(consent_dsn)
    try:
        async with user_transaction(engine, account.user_id) as conn:
            outcome = await service.apply_decisions_in(
                conn,
                user_id=account.user_id,
                session_id=account.session_id,
                source="settings",
                decisions=[Decision("memory", True, V1)],
                idempotency=idempotency(),
                render=render,
            )
            assert isinstance(outcome, Applied)
            suspend = await started(
                monitor,
                1,
                owner(
                    consent_dsn,
                    "UPDATE users SET status = 'suspended' WHERE id = $1",
                    account.user_id,
                ),
            )
            assert not suspend.done()
        await suspend  # the suspension lands after the change, never under it
    finally:
        await monitor.close()
    assert [r["granted"] for r in await rows(consent_dsn, account.user_id)] == [True]


# --------------------------------------------------------------- locking contract (review P2)


async def test_withdrawal_waits_for_protected_work_in_flight(
    engine: AsyncEngine, consent_dsn: str
) -> None:
    account = await new_account(consent_dsn)
    await decide(engine, account, Decision("memory", True, V1))
    second = create_async_engine(engine.url)
    monitor = await asyncpg.connect(consent_dsn)
    try:
        async with user_transaction(engine, account.user_id) as conn:
            assert await service.require_consent(conn, account.user_id, "memory")
            withdraw = await started(monitor, 1, decide(second, account, Decision("memory", False)))
            # The protected write would happen here, still under the grant.
            assert [r["granted"] for r in await rows(consent_dsn, account.user_id)] == [True]
        assert isinstance(await withdraw, Applied)
    finally:
        await monitor.close()
        await second.dispose()
    assert not await allowed(engine, account.user_id, "memory")


async def test_protected_work_after_a_withdrawal_sees_it(
    engine: AsyncEngine, consent_dsn: str
) -> None:
    account = await new_account(consent_dsn)
    await decide(engine, account, Decision("memory", True, V1))
    second = create_async_engine(engine.url)
    monitor = await asyncpg.connect(consent_dsn)
    try:
        async with user_transaction(engine, account.user_id) as conn:
            outcome = await service.apply_decisions_in(
                conn,
                user_id=account.user_id,
                session_id=account.session_id,
                source="settings",
                decisions=[Decision("memory", False)],
                idempotency=idempotency(),
                render=render,
            )
            assert isinstance(outcome, Applied)
            check = await started(monitor, 1, allowed(second, account.user_id, "memory"))
        assert await check is False
    finally:
        await monitor.close()
        await second.dispose()


# --------------------------------------------------------------- timestamps (review P2)


async def test_a_transaction_that_started_earlier_can_still_withdraw(
    engine: AsyncEngine, consent_dsn: str
) -> None:
    account = await new_account(consent_dsn)
    second = create_async_engine(engine.url)
    try:
        async with user_transaction(engine, account.user_id) as conn:
            # This transaction's now() is fixed before the grant below commits.
            await conn.exec_driver_sql("SELECT now()")
            await asyncio.sleep(0.05)
            assert isinstance(await decide(second, account, Decision("memory", True, V1)), Applied)
            outcome = await service.apply_decisions_in(
                conn,
                user_id=account.user_id,
                session_id=account.session_id,
                source="settings",
                decisions=[Decision("memory", False)],
                idempotency=idempotency(),
                render=render,
            )
            assert isinstance(outcome, Applied), outcome
    finally:
        await second.dispose()
    [grant] = [r for r in await rows(consent_dsn, account.user_id) if r["granted"]]
    [withdrawal] = [r for r in await rows(consent_dsn, account.user_id) if not r["granted"]]
    assert grant["withdrawn_at"] == withdrawal["granted_at"]
    assert withdrawal["withdrawn_at"] is None
    # Stamped when it was actually decided (after the grant committed), not at this
    # transaction's start and not merely clamped up to the grant's time.
    assert withdrawal["granted_at"] > grant["granted_at"]
    # The audit trail uses the same times, so it never shows the withdrawal first.
    audit = await owner(
        consent_dsn,
        "SELECT action, occurred_at FROM audit_events"
        " WHERE user_id = $1 AND action LIKE 'consent.%' ORDER BY id",
        account.user_id,
    )
    assert [(e["action"], e["occurred_at"]) for e in audit] == [
        ("consent.granted", grant["granted_at"]),
        ("consent.withdrawn", withdrawal["granted_at"]),
    ]


# --------------------------------------------------------------- races


@pytest.mark.parametrize("order", ["grant-then-withdraw", "withdraw-then-grant"])
async def test_racing_changes_serialize_per_user(
    engine: AsyncEngine, consent_dsn: str, order: str
) -> None:
    account = await new_account(consent_dsn)
    grant = Decision("memory", True, V1)
    withdraw = Decision("memory", False)
    first, second = (grant, withdraw) if order == "grant-then-withdraw" else (withdraw, grant)
    other = create_async_engine(engine.url)

    holder = await asyncpg.connect(consent_dsn)
    monitor = await asyncpg.connect(consent_dsn)
    try:
        tx = holder.transaction()
        await tx.start()
        await holder.execute(
            "SELECT pg_advisory_xact_lock($1)", service.consent_lock_key(account.user_id)
        )
        tasks = [
            await started(monitor, 1, decide(engine, account, first)),
            await started(monitor, 2, decide(other, account, second)),
        ]
        await tx.commit()
        results = await asyncio.gather(*tasks)
    finally:
        await holder.close()
        await monitor.close()
        await other.dispose()

    assert all(isinstance(r, Applied) and len(r.changes) == 1 for r in results)
    history = await rows(consent_dsn, account.user_id)
    open_rows = [r for r in history if r["withdrawn_at"] is None]
    assert len(history) == 2 and len(open_rows) == 1
    assert open_rows[0]["granted"] is second.granted


async def test_concurrent_retries_apply_once(engine: AsyncEngine, consent_dsn: str) -> None:
    account = await new_account(consent_dsn)
    key = uuid.uuid4()
    other = create_async_engine(engine.url)
    holder = await asyncpg.connect(consent_dsn)
    monitor = await asyncpg.connect(consent_dsn)
    try:
        tx = holder.transaction()
        await tx.start()
        await holder.execute(
            "SELECT pg_advisory_xact_lock($1)", service.consent_lock_key(account.user_id)
        )
        grant = Decision("memory", True, V1)
        tasks = [
            await started(monitor, 1, decide(engine, account, grant, key=key)),
            await started(monitor, 2, decide(other, account, grant, key=key)),
        ]
        await tx.commit()
        first, retry = await asyncio.gather(*tasks)
    finally:
        await holder.close()
        await monitor.close()
        await other.dispose()
    assert isinstance(first, Applied)
    assert retry == Replayed(200, {"outcome": "Applied"})
    assert len(await rows(consent_dsn, account.user_id)) == 1
