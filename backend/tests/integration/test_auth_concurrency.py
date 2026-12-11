"""Racing session changes on separate connections (plan R1).

A third (owner) connection holds the family row lock while the racing operations queue
up behind it, in a known order; then it lets go. Postgres grants the waiters in queue
order, so each interleaving is exercised deterministically rather than by luck.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.auth import service
from app.auth.service import Invalid, Issued, Replayed, Reused, SessionPolicy

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

POLICY = SessionPolicy(
    refresh_key=b"r" * 32, refresh_ttl=timedelta(days=30), replay_window=timedelta(hours=48)
)
INSTALL = uuid.UUID("00000000-0000-4000-8000-00000000c0de")


def now() -> datetime:
    return datetime.now(UTC)


@pytest.fixture
async def engines(
    migrated_dsn: str, as_api_login: Callable[[str], str]
) -> AsyncIterator[tuple[AsyncEngine, AsyncEngine]]:
    """Two independent engines (pools), like two API instances."""
    url = as_api_login(migrated_dsn).replace("postgresql://", "postgresql+asyncpg://", 1)
    first, second = create_async_engine(url), create_async_engine(url)
    try:
        yield first, second
    finally:
        await first.dispose()
        await second.dispose()


async def _sign_in(engine: AsyncEngine, sub: str) -> Issued:
    outcome = await service.sign_in(
        engine,
        POLICY,
        apple_sub=sub,
        install_id=INSTALL,
        idempotency_key=uuid.uuid4(),
        adult_declared=True,
        locale=None,
        timezone=None,
        now=now(),
    )
    assert isinstance(outcome, Issued)
    return outcome


async def _refresh(engine: AsyncEngine, token: str, key: uuid.UUID) -> service.RefreshOutcome:
    return await service.refresh(
        engine, POLICY, refresh_token=token, install_id=INSTALL, idempotency_key=key, now=now()
    )


async def _waiters(monitor: asyncpg.Connection) -> int:
    # Polled outside any transaction: inside one, pg_stat_activity is a snapshot taken
    # at first access and would miss backends that connect later.
    count = await monitor.fetchval(
        "SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid"
        " WHERE NOT l.granted AND a.datname = current_database()"
    )
    return int(count)


async def _wait_for_waiters(monitor: asyncpg.Connection, n: int) -> None:
    for _ in range(500):
        if await _waiters(monitor) >= n:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"expected {n} blocked operations")


async def race(
    migrated_dsn: str, family_id: uuid.UUID, *operations: Callable[[], Awaitable[Any]]
) -> list[Any]:
    """Run ``operations`` so they queue on the family lock in the given order."""
    holder = await asyncpg.connect(migrated_dsn)
    monitor = await asyncpg.connect(migrated_dsn)
    try:
        tx = holder.transaction()
        await tx.start()
        await holder.execute(
            "SELECT 1 FROM auth_session_families WHERE id = $1 FOR UPDATE", family_id
        )
        tasks: list[asyncio.Task[Any]] = []
        for index, operation in enumerate(operations, start=1):
            tasks.append(asyncio.create_task(operation()))
            await _wait_for_waiters(monitor, index)
        await tx.commit()
        return list(await asyncio.gather(*tasks))
    finally:
        await holder.close()
        await monitor.close()


async def _family(migrated_dsn: str, family_id: uuid.UUID) -> asyncpg.Record:
    conn = await asyncpg.connect(migrated_dsn)
    try:
        row = await conn.fetchrow(
            "SELECT status, revoked_reason, current_generation FROM auth_session_families"
            " WHERE id = $1",
            family_id,
        )
        assert row is not None
        return row
    finally:
        await conn.close()


async def test_concurrent_refresh_with_the_same_key_issues_once_and_replays(
    engines: tuple[AsyncEngine, AsyncEngine], migrated_dsn: str
) -> None:
    one, two = engines
    session = await _sign_in(one, f"synthetic.{uuid.uuid4().hex}")
    key = uuid.uuid4()
    results = await race(
        migrated_dsn,
        session.family_id,
        lambda: _refresh(one, session.refresh_token, key),
        lambda: _refresh(two, session.refresh_token, key),
    )
    assert [type(r) for r in results] == [Issued, Replayed]
    assert results[0].refresh_token == results[1].refresh_token
    family = await _family(migrated_dsn, session.family_id)
    assert (family["status"], family["current_generation"]) == ("active", 1)


async def test_concurrent_refresh_with_different_keys_is_reuse(
    engines: tuple[AsyncEngine, AsyncEngine], migrated_dsn: str
) -> None:
    one, two = engines
    session = await _sign_in(one, f"synthetic.{uuid.uuid4().hex}")
    results = await race(
        migrated_dsn,
        session.family_id,
        lambda: _refresh(one, session.refresh_token, uuid.uuid4()),
        lambda: _refresh(two, session.refresh_token, uuid.uuid4()),
    )
    assert [type(r) for r in results] == [Issued, Reused]
    issued = results[0]
    assert (await _family(migrated_dsn, session.family_id))["status"] == "revoked"
    assert isinstance(await _refresh(one, issued.refresh_token, uuid.uuid4()), Invalid)


@pytest.mark.parametrize("reuse_first", [True, False])
async def test_old_token_reuse_racing_new_token_refresh_always_revokes(
    engines: tuple[AsyncEngine, AsyncEngine], migrated_dsn: str, reuse_first: bool
) -> None:
    one, two = engines
    session = await _sign_in(one, f"synthetic.{uuid.uuid4().hex}")
    current = await _refresh(one, session.refresh_token, uuid.uuid4())
    assert isinstance(current, Issued)

    def reuse() -> Awaitable[Any]:  # attacker replays generation 0 with their own key
        return _refresh(two, session.refresh_token, uuid.uuid4())

    def legit() -> Awaitable[Any]:
        return _refresh(one, current.refresh_token, uuid.uuid4())

    order = (reuse, legit) if reuse_first else (legit, reuse)
    results = await race(migrated_dsn, session.family_id, *order)
    assert (await _family(migrated_dsn, session.family_id))["status"] == "revoked"
    assert any(isinstance(r, Reused) for r in results)
    # No token from either path can be used afterwards.
    for result in results:
        if isinstance(result, Issued):
            assert isinstance(await _refresh(one, result.refresh_token, uuid.uuid4()), Invalid)
    assert isinstance(await _refresh(one, current.refresh_token, uuid.uuid4()), Invalid)


@pytest.mark.parametrize("revoke_first", [True, False])
async def test_revoke_all_racing_refresh_leaves_no_usable_token(
    engines: tuple[AsyncEngine, AsyncEngine], migrated_dsn: str, revoke_first: bool
) -> None:
    one, two = engines
    session = await _sign_in(one, f"synthetic.{uuid.uuid4().hex}")

    def revoke() -> Awaitable[Any]:
        return service.revoke_all(two, session.user_id, session.family_id, now())

    def rotate() -> Awaitable[Any]:
        return _refresh(one, session.refresh_token, uuid.uuid4())

    order = (revoke, rotate) if revoke_first else (rotate, revoke)
    results = await race(migrated_dsn, session.family_id, *order)
    family = await _family(migrated_dsn, session.family_id)
    assert (family["status"], family["revoked_reason"]) == ("revoked", "revoke_all")
    for result in results:
        if isinstance(result, Issued):
            assert isinstance(await _refresh(one, result.refresh_token, uuid.uuid4()), Invalid)
    assert isinstance(await _refresh(one, session.refresh_token, uuid.uuid4()), Invalid)


async def test_concurrent_sign_in_retries_create_one_session(
    engines: tuple[AsyncEngine, AsyncEngine], migrated_dsn: str
) -> None:
    one, two = engines
    sub = f"synthetic.{uuid.uuid4().hex}"
    first = await _sign_in(one, sub)  # the account exists; the retry is on a new device
    device, key = uuid.uuid4(), uuid.uuid4()

    def attempt(engine: AsyncEngine) -> Callable[[], Awaitable[Any]]:
        return lambda: service.sign_in(
            engine,
            POLICY,
            apple_sub=sub,
            install_id=device,
            idempotency_key=key,
            adult_declared=None,
            locale=None,
            timezone=None,
            now=now(),
        )

    holder = await asyncpg.connect(migrated_dsn)
    try:
        lock_key = service._advisory_key(first.user_id.bytes, device.bytes)  # pyright: ignore[reportPrivateUsage]
        await holder.execute("SELECT pg_advisory_lock($1)", lock_key)
        tasks: list[asyncio.Task[Any]] = []
        for index, engine in enumerate((one, two), start=1):
            tasks.append(asyncio.create_task(attempt(engine)()))
            await _wait_for_waiters(holder, index)  # holder is not in a transaction
        await holder.execute("SELECT pg_advisory_unlock($1)", lock_key)
        results = list(await asyncio.gather(*tasks))
    finally:
        await holder.close()
    assert [type(r) for r in results] == [Issued, Replayed]
    assert results[0].refresh_token == results[1].refresh_token


async def _second_session(engine: AsyncEngine, user_sub: str) -> Issued:
    outcome = await service.sign_in(
        engine,
        POLICY,
        apple_sub=user_sub,
        install_id=uuid.uuid4(),
        idempotency_key=uuid.uuid4(),
        adult_declared=None,
        locale=None,
        timezone=None,
        now=now(),
    )
    assert isinstance(outcome, Issued)
    return outcome


async def test_revoke_all_rechecks_the_caller_under_its_locks(
    engines: tuple[AsyncEngine, AsyncEngine], migrated_dsn: str
) -> None:
    """The caller passed the request's session check, then its session was logged out
    before revoke-all got the locks: revoke-all must not run on that authority."""
    one, two = engines
    sub = f"synthetic.{uuid.uuid4().hex}"
    caller = await _sign_in(one, sub)
    other = await _second_session(one, sub)

    results = await race(
        migrated_dsn,
        caller.family_id,
        lambda: service.logout(one, caller.user_id, caller.family_id, now()),
        lambda: service.revoke_all(two, caller.user_id, caller.family_id, now()),
    )
    assert results[0] == service.Revoked(sessions=1)
    assert isinstance(results[1], service.SessionInactive)
    assert (await _family(migrated_dsn, other.family_id))["status"] == "active"


async def test_revoke_all_retry_is_a_no_op(
    engines: tuple[AsyncEngine, AsyncEngine], migrated_dsn: str
) -> None:
    one, _ = engines
    sub = f"synthetic.{uuid.uuid4().hex}"
    caller = await _sign_in(one, sub)
    first = await service.revoke_all(one, caller.user_id, caller.family_id, now())
    assert first == service.Revoked(sessions=1)
    newer = await _second_session(one, sub)
    retry = await service.revoke_all(one, caller.user_id, caller.family_id, now())
    assert isinstance(retry, service.AlreadyRevoked)
    assert (await _family(migrated_dsn, newer.family_id))["status"] == "active"


async def test_logout_and_revoke_all_recheck_the_account_in_their_transaction(
    engines: tuple[AsyncEngine, AsyncEngine], migrated_dsn: str
) -> None:
    """The request's session check passed, then the account was suspended."""
    one, _ = engines
    session = await _sign_in(one, f"synthetic.{uuid.uuid4().hex}")
    owner = await asyncpg.connect(migrated_dsn)
    try:
        await owner.execute("UPDATE users SET status = 'suspended' WHERE id = $1", session.user_id)
    finally:
        await owner.close()
    assert isinstance(
        await service.logout(one, session.user_id, session.family_id, now()),
        service.SessionInactive,
    )
    assert isinstance(
        await service.revoke_all(one, session.user_id, session.family_id, now()),
        service.SessionInactive,
    )
    assert (await _family(migrated_dsn, session.family_id))["status"] == "active"
