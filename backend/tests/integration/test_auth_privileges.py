"""Migration 0002 privileges (DATABASE_SCHEMA §13, D-010), exercised as the real roles.

- forma_api logs in but can do nothing until it SET ROLEs (NOINHERIT).
- forma_auth reaches only what sign-in/refresh need: never health data.
- forma_app can list and revoke its own sessions, and nothing else on auth tables.
All data is synthetic.
"""

import hashlib
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

USER_A = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
USER_B = uuid.UUID("00000000-0000-4000-8000-0000000000b1")
INSTALL = uuid.UUID("00000000-0000-4000-8000-00000000c0de")
INSUFFICIENT_PRIVILEGE = "42501"
CHECK_VIOLATION = "23514"
FOREIGN_KEY_VIOLATION = "23503"

HEALTH_TABLES = [
    "memory_facts",
    "memory_events",
    "nutrition_targets",
    "safety_constraints",
    "consent_records",
    "user_profiles",
    "conversation_messages",
    "body_weight_logs",
]


def sha(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


async def as_role(conn: asyncpg.Connection, role: str, user_id: uuid.UUID | None = None) -> None:
    await conn.execute(f"SET LOCAL ROLE {role}")
    await conn.execute(
        "SELECT set_config('app.user_id', $1, true)", str(user_id) if user_id else ""
    )


async def expect_error(conn: asyncpg.Connection, sqlstate: str, sql: str, *args: Any) -> str:
    with pytest.raises(asyncpg.PostgresError) as caught:
        async with conn.transaction():
            await conn.execute(sql, *args)
    assert caught.value.sqlstate == sqlstate, caught.value
    return str(caught.value)


async def sign_up(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    """Create a user the way sign-up will: as forma_auth, with the 18+ declaration."""
    await as_role(conn, "forma_auth")
    await conn.execute(
        "INSERT INTO users (apple_sub, adult_declared_at) VALUES ($1, now())",
        f"synthetic-sub-{user_id}",
    )
    # Tests need stable ids; the owner fixes them up (setup only, not under test).
    await conn.execute("RESET ROLE")
    await conn.execute(
        "UPDATE users SET id = $1 WHERE apple_sub = $2", user_id, f"synthetic-sub-{user_id}"
    )


async def new_family(conn: asyncpg.Connection, user_id: uuid.UUID) -> uuid.UUID:
    await as_role(conn, "forma_auth")
    family_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO auth_session_families (id, user_id, install_id) VALUES ($1, $2, $3)",
        family_id,
        user_id,
        INSTALL,
    )
    await conn.execute(
        "INSERT INTO auth_refresh_tokens (family_id, user_id, generation, token_hash,"
        " idempotency_key_hash, expires_at) VALUES ($1, $2, 0, $3, $4, $5)",
        family_id,
        user_id,
        sha(f"token-{family_id}"),
        sha(f"key-{family_id}"),
        datetime.now(UTC) + timedelta(days=30),
    )
    return family_id


# ------------------------------------------------------------------ forma_api login


async def test_api_login_role_has_no_privileges_without_set_role(
    migrated_dsn: str, as_api_login: Callable[[str], str], api_login: Any, owner_role: str
) -> None:
    conn = await asyncpg.connect(as_api_login(migrated_dsn))
    try:
        assert await conn.fetchval("SELECT current_user") == api_login.role
        for sql in (
            "SELECT 1 FROM users LIMIT 1",
            "SELECT 1 FROM memory_facts LIMIT 1",
            "SELECT 1 FROM auth_session_families LIMIT 1",
            "INSERT INTO audit_events (actor_type, action) VALUES ('system', 'x')",
        ):
            await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql)
        # It may become forma_app / forma_auth, but never the owner.
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE forma_app")
            await conn.execute("SET LOCAL ROLE forma_auth")
        await expect_error(conn, INSUFFICIENT_PRIVILEGE, f'SET ROLE "{owner_role}"')
    finally:
        await conn.close()


# ------------------------------------------------------------------ forma_auth


async def test_forma_auth_reads_only_identity_columns(conn: asyncpg.Connection) -> None:
    await sign_up(conn, USER_A)
    await as_role(conn, "forma_auth")
    row = await conn.fetchrow(
        "SELECT id, apple_sub, status FROM users WHERE apple_sub = $1", f"synthetic-sub-{USER_A}"
    )
    assert row is not None and row["id"] == USER_A
    for sql in (
        "SELECT email_relay FROM users",
        "SELECT adult_declared_at FROM users",
        "SELECT * FROM users",
    ):
        await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql)


@pytest.mark.parametrize("table", HEALTH_TABLES)
async def test_forma_auth_cannot_reach_health_data(conn: asyncpg.Connection, table: str) -> None:
    await as_role(conn, "forma_auth")
    message = await expect_error(conn, INSUFFICIENT_PRIVILEGE, f"SELECT 1 FROM {table} LIMIT 1")
    assert f"permission denied for table {table}" in message


async def test_forma_auth_writes_only_what_auth_needs(conn: asyncpg.Connection) -> None:
    await sign_up(conn, USER_A)
    family = await new_family(conn, USER_A)
    await as_role(conn, "forma_auth")
    await conn.execute(
        "INSERT INTO auth_rate_limits (bucket, window_start, hits) VALUES ($1, now(), 1)",
        sha("bucket"),
    )
    await conn.execute(
        "INSERT INTO audit_events (user_id, actor_type, action) VALUES ($1, 'system', 'auth.test')",
        USER_A,
    )
    for sql in (
        "DELETE FROM users",
        "UPDATE users SET status = 'suspended'",
        "DELETE FROM auth_session_families",
        "DELETE FROM auth_refresh_tokens",
        f"UPDATE auth_session_families SET install_id = gen_random_uuid() WHERE id = '{family}'",
        "UPDATE auth_refresh_tokens SET token_hash = token_hash",
        "SELECT * FROM audit_events",
    ):
        await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql)
    # New families must start active at generation 0 (policy WITH CHECK).
    message = await expect_error(
        conn,
        INSUFFICIENT_PRIVILEGE,
        "INSERT INTO auth_session_families (user_id, install_id, status, revoked_at,"
        " revoked_reason) VALUES ($1, $2, 'revoked', now(), 'logout')",
        USER_A,
        INSTALL,
    )
    assert "row-level security policy" in message


async def test_forma_auth_cannot_reactivate_or_unrotate(conn: asyncpg.Connection) -> None:
    """Revocation and rotation are one-way, even for the pre-auth role."""
    await sign_up(conn, USER_A)
    family = await new_family(conn, USER_A)
    await as_role(conn, "forma_auth")
    # Only reuse detection may revoke as forma_auth.
    message = await expect_error(
        conn,
        INSUFFICIENT_PRIVILEGE,
        "UPDATE auth_session_families SET status = 'revoked', revoked_at = now(),"
        " revoked_reason = 'logout' WHERE id = $1",
        family,
    )
    assert "row-level security policy" in message
    assert (
        await conn.execute(
            "UPDATE auth_session_families SET status = 'revoked', revoked_at = now(),"
            " revoked_reason = 'reuse_detected' WHERE id = $1",
            family,
        )
        == "UPDATE 1"
    )
    # A revoked family is invisible to UPDATE: it cannot be brought back or changed.
    for sql in (
        "UPDATE auth_session_families SET status = 'active', revoked_at = NULL,"
        " revoked_reason = NULL WHERE id = $1",
        "UPDATE auth_session_families SET current_generation = 5 WHERE id = $1",
    ):
        assert await conn.execute(sql, family) == "UPDATE 0"
    assert (
        await conn.fetchval("SELECT status FROM auth_session_families WHERE id = $1", family)
        == "revoked"
    )

    # rotated_at is set once and never cleared.
    rotate = "UPDATE auth_refresh_tokens SET rotated_at = {} WHERE family_id = $1"
    message = await expect_error(conn, INSUFFICIENT_PRIVILEGE, rotate.format("NULL"), family)
    assert "row-level security policy" in message
    assert await conn.execute(rotate.format("now()"), family) == "UPDATE 1"
    assert await conn.execute(rotate.format("NULL"), family) == "UPDATE 0"
    assert await conn.execute(rotate.format("now()"), family) == "UPDATE 0"


# ------------------------------------------------------------------ forma_app


async def test_forma_app_lists_only_its_own_sessions_without_token_data(
    conn: asyncpg.Connection,
) -> None:
    await sign_up(conn, USER_A)
    await sign_up(conn, USER_B)
    mine = await new_family(conn, USER_A)
    await new_family(conn, USER_B)

    await as_role(conn, "forma_app", USER_A)
    rows = await conn.fetch("SELECT id, install_id, status FROM auth_session_families")
    assert [r["id"] for r in rows] == [mine]
    for sql in (
        "SELECT * FROM auth_session_families",
        "SELECT user_id FROM auth_session_families",
        "SELECT current_generation FROM auth_session_families",
        "SELECT 1 FROM auth_refresh_tokens",
        "SELECT 1 FROM auth_rate_limits",
    ):
        await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql)


async def test_forma_app_can_only_revoke_its_own_active_sessions(
    conn: asyncpg.Connection,
) -> None:
    await sign_up(conn, USER_A)
    await sign_up(conn, USER_B)
    mine = await new_family(conn, USER_A)
    theirs = await new_family(conn, USER_B)
    revoke = (
        "UPDATE auth_session_families SET status = 'revoked', revoked_at = now(),"
        " revoked_reason = $2 WHERE id = $1"
    )

    await as_role(conn, "forma_app", USER_A)
    # Another user's session: invisible, so nothing is updated.
    assert await conn.execute(revoke, theirs, "logout") == "UPDATE 0"
    # Only logout / revoke_all are allowed reasons for the user.
    message = await expect_error(conn, INSUFFICIENT_PRIVILEGE, revoke, mine, "reuse_detected")
    assert "row-level security policy" in message
    # Own active session: allowed.
    assert await conn.execute(revoke, mine, "logout") == "UPDATE 1"
    # Reactivation is impossible: revoked rows fail the UPDATE policy's USING clause.
    assert (
        await conn.execute(
            "UPDATE auth_session_families SET status = 'active', revoked_at = NULL,"
            " revoked_reason = NULL WHERE id = $1",
            mine,
        )
        == "UPDATE 0"
    )

    for sql, args in (
        (
            "INSERT INTO auth_session_families (user_id, install_id) VALUES ($1, $2)",
            (USER_A, INSTALL),
        ),
        ("UPDATE auth_session_families SET install_id = $2 WHERE id = $1", (mine, INSTALL)),
        ("UPDATE auth_session_families SET current_generation = 9 WHERE id = $1", (mine,)),
        ("DELETE FROM auth_session_families WHERE id = $1", (mine,)),
        ("UPDATE auth_refresh_tokens SET rotated_at = now()", ()),
    ):
        await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql, *args)


# ------------------------------------------------------------------ constraints


async def test_session_state_constraints(conn: asyncpg.Connection) -> None:
    await sign_up(conn, USER_A)
    await sign_up(conn, USER_B)
    family = await new_family(conn, USER_A)
    await as_role(conn, "forma_auth")
    # Revoked requires both a time and a reason (the policy already demands the reason).
    await expect_error(
        conn,
        CHECK_VIOLATION,
        "UPDATE auth_session_families SET status = 'revoked',"
        " revoked_reason = 'reuse_detected' WHERE id = $1",
        family,
    )
    # A token must belong to a family of the same user.
    await expect_error(
        conn,
        FOREIGN_KEY_VIOLATION,
        "INSERT INTO auth_refresh_tokens (family_id, user_id, generation, token_hash,"
        " idempotency_key_hash, expires_at) VALUES ($1, $2, 1, $3, $4, now() + interval '1 day')",
        family,
        USER_B,
        sha("other"),
        sha("other-key"),
    )
    # Only hashes are stored: wrong-length values are rejected.
    await expect_error(
        conn,
        CHECK_VIOLATION,
        "INSERT INTO auth_refresh_tokens (family_id, user_id, generation, token_hash,"
        " idempotency_key_hash, expires_at) VALUES ($1, $2, 1, $3, $4, now() + interval '1 day')",
        family,
        USER_A,
        b"raw-token-not-a-hash",
        sha("k"),
    )
