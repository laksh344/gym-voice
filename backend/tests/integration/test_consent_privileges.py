"""Migration 0004: consent history the app can append and close, never rewrite (§15, D-013).

Exercised as forma_app. All data is synthetic.
"""

import uuid
from typing import Any

import asyncpg
import pytest

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

INSUFFICIENT_PRIVILEGE = "42501"
CHECK_VIOLATION = "23514"
UNIQUE_VIOLATION = "23505"
NOTICE = "2026-12-11.1"

INSERT = (
    "INSERT INTO consent_records (user_id, purpose, granted, notice_version, source)"
    " VALUES ($1, $2, true, $3, 'settings') RETURNING id"
)


async def as_app(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    await conn.execute("SET LOCAL ROLE forma_app")
    await conn.execute("SELECT set_config('app.user_id', $1, true)", str(user_id))


async def expect_error(conn: asyncpg.Connection, sqlstate: str, sql: str, *args: Any) -> str:
    with pytest.raises(asyncpg.PostgresError) as caught:
        async with conn.transaction():
            await conn.execute(sql, *args)
    assert caught.value.sqlstate == sqlstate, caught.value
    return str(caught.value)


async def new_user(conn: asyncpg.Connection) -> uuid.UUID:
    await conn.execute("RESET ROLE")
    return await conn.fetchval(
        "INSERT INTO users (apple_sub, adult_declared_at) VALUES ($1, now()) RETURNING id",
        f"synthetic-sub-{uuid.uuid4()}",
    )


async def test_app_appends_and_closes_its_own_rows(conn: asyncpg.Connection) -> None:
    user = await new_user(conn)
    await as_app(conn, user)
    record = await conn.fetchval(INSERT, user, "memory", NOTICE)
    status = await conn.execute(
        "UPDATE consent_records SET withdrawn_at = now() WHERE id = $1", record
    )
    assert status == "UPDATE 1"
    await conn.fetchval(INSERT, user, "memory", NOTICE)  # the next open row


async def test_app_cannot_rewrite_consent_history(conn: asyncpg.Connection) -> None:
    user = await new_user(conn)
    await as_app(conn, user)
    record = await conn.fetchval(INSERT, user, "memory", NOTICE)
    for sql in (
        "UPDATE consent_records SET granted = false WHERE id = $1",
        "UPDATE consent_records SET purpose = 'calendar' WHERE id = $1",
        "UPDATE consent_records SET notice_version = '2026-12-12.1' WHERE id = $1",
        "UPDATE consent_records SET granted_at = now() WHERE id = $1",
        "DELETE FROM consent_records WHERE id = $1",
    ):
        message = await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql, record)
        assert "permission denied" in message

    # Once closed, a row can't be reopened (or re-closed with another time).
    await conn.execute("UPDATE consent_records SET withdrawn_at = now() WHERE id = $1", record)
    for sql in (
        "UPDATE consent_records SET withdrawn_at = NULL WHERE id = $1",
        "UPDATE consent_records SET withdrawn_at = now() + interval '1 day' WHERE id = $1",
    ):
        assert await conn.execute(sql, record) == "UPDATE 0"
    assert await conn.fetchval(
        "SELECT withdrawn_at IS NOT NULL FROM consent_records WHERE id = $1", record
    )


async def test_app_cannot_insert_closed_rows_or_for_others(conn: asyncpg.Connection) -> None:
    user, other = await new_user(conn), await new_user(conn)
    await as_app(conn, user)
    for sql, args in (
        (
            "INSERT INTO consent_records (user_id, purpose, granted, notice_version, source,"
            " withdrawn_at) VALUES ($1, 'memory', true, $2, 'settings', now())",
            (user, NOTICE),
        ),
        (INSERT, (other, "memory", NOTICE)),
    ):
        message = await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql, *args)
        assert "row-level security policy" in message


async def test_other_users_rows_are_invisible_and_untouchable(conn: asyncpg.Connection) -> None:
    user, other = await new_user(conn), await new_user(conn)
    await as_app(conn, other)
    theirs = await conn.fetchval(INSERT, other, "memory", NOTICE)
    await as_app(conn, user)
    assert await conn.fetchval("SELECT count(*) FROM consent_records") == 0
    assert (
        await conn.execute("UPDATE consent_records SET withdrawn_at = now() WHERE id = $1", theirs)
        == "UPDATE 0"
    )


async def test_one_open_row_per_purpose_and_shape_checks(conn: asyncpg.Connection) -> None:
    user = await new_user(conn)
    await as_app(conn, user)
    record = await conn.fetchval(INSERT, user, "memory", NOTICE)
    await expect_error(conn, UNIQUE_VIOLATION, INSERT, user, "memory", NOTICE)
    message = await expect_error(conn, CHECK_VIOLATION, INSERT, user, "calendar", "v1")
    assert "consent_records_notice_version_format" in message
    message = await expect_error(
        conn,
        CHECK_VIOLATION,
        "UPDATE consent_records SET withdrawn_at = granted_at - interval '1 second' WHERE id = $1",
        record,
    )
    assert "consent_records_closed_after_decided" in message


async def test_account_deletion_still_removes_consent_rows(conn: asyncpg.Connection) -> None:
    user = await new_user(conn)
    await as_app(conn, user)
    await conn.fetchval(INSERT, user, "memory", NOTICE)
    await conn.execute("RESET ROLE")
    await conn.execute("DELETE FROM users WHERE id = $1", user)
    assert await conn.fetchval("SELECT count(*) FROM consent_records WHERE user_id = $1", user) == 0


IDEMPOTENCY_INSERT = (
    "INSERT INTO idempotency_records (user_id, idempotency_key, operation, request_sha256,"
    " response_status, response_body, created_at)"
    " VALUES ($1, gen_random_uuid(), 'consent.change', $2, 200, '{}', now())"
)


async def test_app_reads_but_never_writes_published_notices(conn: asyncpg.Connection) -> None:
    user = await new_user(conn)
    await as_app(conn, user)
    await conn.fetch("SELECT purpose, version FROM consent_notice_versions")
    for sql in (
        "INSERT INTO consent_notice_versions (purpose, version, status, material, text_sha256)"
        " VALUES ('memory', '2030-01-01.1', 'approved', false, '{\"en\": \"x\"}')",
        "UPDATE consent_notice_versions SET material = true",
        "DELETE FROM consent_notice_versions",
    ):
        message = await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql)
        assert "permission denied" in message


async def test_idempotency_replies_are_private_and_append_only(conn: asyncpg.Connection) -> None:
    user, other = await new_user(conn), await new_user(conn)
    await as_app(conn, other)
    await conn.execute(IDEMPOTENCY_INSERT, other, bytes(32))
    await as_app(conn, user)
    await conn.execute(IDEMPOTENCY_INSERT, user, bytes(32))
    assert await conn.fetchval("SELECT count(*) FROM idempotency_records") == 1

    message = await expect_error(conn, INSUFFICIENT_PRIVILEGE, IDEMPOTENCY_INSERT, other, bytes(32))
    assert "row-level security policy" in message
    for sql in (
        "UPDATE idempotency_records SET response_status = 500",
        "DELETE FROM idempotency_records",
    ):
        message = await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql)
        assert "permission denied" in message
    await expect_error(conn, CHECK_VIOLATION, IDEMPOTENCY_INSERT, user, b"short")

    await conn.execute("RESET ROLE")
    await conn.execute("DELETE FROM users WHERE id = $1", user)
    assert (
        await conn.fetchval("SELECT count(*) FROM idempotency_records WHERE user_id = $1", user)
        == 0
    )
