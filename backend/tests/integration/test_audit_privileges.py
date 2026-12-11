"""Migration 0003 audit scoping and shape checks (DATABASE_SCHEMA §14, D-014).

Exercised as the real roles. All data is synthetic.
"""

import json
import uuid
from typing import Any

import asyncpg
import pytest

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

USER_A = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
USER_B = uuid.UUID("00000000-0000-4000-8000-0000000000b1")
INSUFFICIENT_PRIVILEGE = "42501"
CHECK_VIOLATION = "23514"

# The actor id is derived the way app.audit.record derives it: the user's id for user events.
INSERT = (
    "INSERT INTO audit_events (user_id, actor_type, actor_id, action, metadata)"
    " VALUES ($1::uuid, $2::text,"
    " CASE $2::text WHEN 'user' THEN $1::uuid::text WHEN 'system' THEN 'test' END, $3, $4)"
)
INSERT_IDS = (
    "INSERT INTO audit_events (user_id, actor_type, actor_id, action, entity_type, entity_id)"
    " VALUES ($1, $2, $3, 'test.ran', $4, $5)"
)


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


async def count_audit(conn: asyncpg.Connection) -> int:
    await conn.execute("RESET ROLE")
    return int(await conn.fetchval("SELECT count(*) FROM audit_events"))


async def test_forma_app_audits_only_the_sessions_user(conn: asyncpg.Connection) -> None:
    before = await count_audit(conn)
    await as_role(conn, "forma_app", USER_A)
    for actor in ("user", "agent", "system"):
        await conn.execute(INSERT, USER_A, actor, "test.ran", "{}")

    for user_id, actor in ((USER_B, "user"), (None, "system"), (USER_A, "admin")):
        message = await expect_error(
            conn, INSUFFICIENT_PRIVILEGE, INSERT, user_id, actor, "test.ran", "{}"
        )
        assert "row-level security policy" in message
    assert await count_audit(conn) == before + 3


async def test_forma_app_without_a_session_user_cannot_audit(conn: asyncpg.Connection) -> None:
    await as_role(conn, "forma_app")
    await expect_error(conn, INSUFFICIENT_PRIVILEGE, INSERT, USER_A, "user", "test.ran", "{}")


async def test_forma_auth_audits_only_auth_actions(conn: asyncpg.Connection) -> None:
    before = await count_audit(conn)
    await as_role(conn, "forma_auth")
    await conn.execute(INSERT, USER_A, "system", "auth.user_created", "{}")
    await conn.execute(INSERT, USER_B, "user", "auth.signed_in", '{"new_user":false}')

    for user_id, actor, action in (
        (USER_A, "user", "consent.granted"),
        (USER_A, "system", "memory.deleted"),
        (None, "system", "auth.user_created"),
        (USER_A, "agent", "auth.signed_in"),
        (USER_A, "admin", "auth.signed_in"),
    ):
        message = await expect_error(
            conn, INSUFFICIENT_PRIVILEGE, INSERT, user_id, actor, action, "{}"
        )
        assert "row-level security policy" in message
    assert await count_audit(conn) == before + 2


@pytest.mark.parametrize(
    "action", ["ran", "Test.ran", "test.", ".ran", "test.ran!", "test ran", "test.r-an", ""]
)
async def test_malformed_actions_are_rejected(conn: asyncpg.Connection, action: str) -> None:
    await as_role(conn, "forma_app", USER_A)
    message = await expect_error(conn, CHECK_VIOLATION, INSERT, USER_A, "user", action, "{}")
    assert "audit_events_action_format" in message


@pytest.mark.parametrize("metadata", ["[]", '"text"', "1", "null"])
async def test_metadata_must_be_an_object(conn: asyncpg.Connection, metadata: str) -> None:
    await as_role(conn, "forma_app", USER_A)
    message = await expect_error(
        conn, CHECK_VIOLATION, INSERT, USER_A, "user", "test.ran", metadata
    )
    assert "audit_events_metadata_object" in message


async def test_metadata_size_is_capped(conn: asyncpg.Connection) -> None:
    await as_role(conn, "forma_app", USER_A)
    fits = json.dumps({"k": "x" * 2000})
    too_big = json.dumps({"k": "x" * 2100})
    await conn.execute(INSERT, USER_A, "user", "test.ran", fits)
    message = await expect_error(conn, CHECK_VIOLATION, INSERT, USER_A, "user", "test.ran", too_big)
    assert "audit_events_metadata_size" in message


async def test_audit_rows_stay_append_only_for_both_roles(conn: asyncpg.Connection) -> None:
    for role, user_id in (("forma_app", USER_A), ("forma_auth", None)):
        await as_role(conn, role, user_id)
        for sql in (
            "UPDATE audit_events SET action = 'tampered.row'",
            "DELETE FROM audit_events",
            "SELECT * FROM audit_events",
        ):
            message = await expect_error(conn, INSUFFICIENT_PRIVILEGE, sql)
            assert "permission denied for table audit_events" in message


async def test_user_actor_must_be_the_rows_user(conn: asyncpg.Connection) -> None:
    for role, session_user in (("forma_app", USER_A), ("forma_auth", None)):
        await as_role(conn, role, session_user)
        action_ok = role == "forma_app"
        sql = INSERT_IDS if action_ok else INSERT_IDS.replace("'test.ran'", "'auth.signed_in'")
        for actor_id in (str(USER_B), None, "synthetic.person@example.invalid"):
            message = await expect_error(
                conn, INSUFFICIENT_PRIVILEGE, sql, USER_A, "user", actor_id, None, None
            )
            assert "row-level security policy" in message
        await conn.execute(sql, USER_A, "user", str(USER_A), None, None)


@pytest.mark.parametrize(
    ("actor_id", "entity_id", "constraint"),
    [
        ("synthetic.person@example.invalid", None, "audit_events_actor_id_format"),
        ("Auth", None, "audit_events_actor_id_format"),
        ("x" * 33, None, "audit_events_actor_id_format"),
        ("auth", "synthetic.person@example.invalid", "audit_events_entity_id_format"),
        ("auth", "12345", "audit_events_entity_id_format"),
    ],
)
async def test_identifiers_are_not_free_text(
    conn: asyncpg.Connection, actor_id: str, entity_id: str | None, constraint: str
) -> None:
    await as_role(conn, "forma_app", USER_A)
    message = await expect_error(
        conn, CHECK_VIOLATION, INSERT_IDS, USER_A, "system", actor_id, "thing", entity_id
    )
    assert constraint in message
    await conn.execute(INSERT_IDS, USER_A, "system", "auth", "thing", str(uuid.uuid4()))
