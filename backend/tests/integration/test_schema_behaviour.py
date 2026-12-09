"""The 13 schema behaviour checks recorded in MASTER_CONTEXT §11.

Every check runs as role ``forma_app`` (no BYPASSRLS) with ``app.user_id`` set for
the transaction, exactly as the API will (DATABASE_SCHEMA §9, SECURITY §3).
Rejections assert the SQLSTATE and the specific constraint or policy, not just
"some error". All data is synthetic.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

USER_A = uuid.UUID("00000000-0000-4000-8000-00000000000a")
USER_B = uuid.UUID("00000000-0000-4000-8000-00000000000b")
CHECK_VIOLATION = "23514"
INSUFFICIENT_PRIVILEGE = "42501"


# ---------------------------------------------------------------- helpers


async def act_as(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    await conn.execute("SET LOCAL ROLE forma_app")
    await conn.execute("SELECT set_config('app.user_id', $1, true)", str(user_id))


async def create_user(conn: asyncpg.Connection, user_id: uuid.UUID) -> None:
    """Users create their own row under RLS (users_self policy)."""
    await act_as(conn, user_id)
    await conn.execute(
        "INSERT INTO users (id, apple_sub, adult_declared_at) VALUES ($1, $2, now())",
        user_id,
        f"synthetic-{user_id}",
    )


async def insert_fact(conn: asyncpg.Connection, user_id: uuid.UUID, **overrides: Any) -> None:
    row: dict[str, Any] = {
        "user_id": user_id,
        "category": "training",
        "memory_type": "preference",
        "predicate": "prefers_session_length_min",
        "value": '{"minutes": 45}',
        "source": "user_statement",
        "confidence": 0.9,
    }
    row.update(overrides)
    cols = ", ".join(row)
    params = ", ".join(f"${i}" for i in range(1, len(row) + 1))
    await conn.execute(f"INSERT INTO memory_facts ({cols}) VALUES ({params})", *row.values())


async def expect_rejection(
    conn: asyncpg.Connection, sqlstate: str, sql: str, *args: Any
) -> asyncpg.PostgresError:
    """Run ``sql`` in a savepoint and return the error it must raise."""
    with pytest.raises(asyncpg.PostgresError) as caught:
        async with conn.transaction():
            await conn.execute(sql, *args)
    assert caught.value.sqlstate == sqlstate, caught.value
    return caught.value


async def assert_check_constraint(
    conn: asyncpg.Connection, error: asyncpg.PostgresError, table: str, *fragments: str
) -> None:
    """The violated constraint belongs to ``table`` and its definition has ``fragments``."""
    name = getattr(error, "constraint_name", None)
    assert name, error
    definition = await conn.fetchval(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = $1 AND conrelid = $2::regclass",
        name,
        table,
    )
    assert definition is not None, f"{name} is not a constraint on {table}"
    for fragment in fragments:
        assert fragment in definition, f"{fragment!r} not in {name}: {definition}"


def vector_literal(hot_index: int, dims: int = 1536) -> str:
    values = ["0"] * dims
    values[hot_index] = "1"
    return "[" + ",".join(values) + "]"


# ------------------------------------------------------------- RLS checks


async def test_01_cross_user_read_isolation(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    await insert_fact(conn, USER_A)
    await create_user(conn, USER_B)

    await act_as(conn, USER_B)
    assert await conn.fetchval("SELECT count(*) FROM memory_facts") == 0
    assert await conn.fetchval("SELECT count(*) FROM users WHERE id = $1", USER_A) == 0
    assert await conn.fetchval("SELECT count(*) FROM users") == 1

    await act_as(conn, USER_A)
    assert await conn.fetchval("SELECT count(*) FROM memory_facts") == 1


async def test_02_cross_user_insert_blocked_by_rls(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    await create_user(conn, USER_B)

    await act_as(conn, USER_B)
    error = await expect_rejection(
        conn,
        INSUFFICIENT_PRIVILEGE,
        "INSERT INTO memory_facts (user_id, category, memory_type, predicate, source, confidence)"
        " VALUES ($1, 'training', 'preference', 'x', 'user_statement', 0.5)",
        USER_A,
    )
    assert 'row-level security policy for table "memory_facts"' in str(error)


# ------------------------------------------------------ memory constraints


async def test_03_temporal_fact_without_expiry_rejected(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    error = await expect_rejection(
        conn,
        CHECK_VIOLATION,
        "INSERT INTO memory_facts (user_id, category, memory_type, predicate, source, confidence)"
        " VALUES ($1, 'recovery', 'temporal', 'travelling', 'user_statement', 0.8)",
        USER_A,
    )
    await assert_check_constraint(
        conn, error, "memory_facts", "'temporal'", "valid_until IS NOT NULL"
    )
    # The same fact with an expiry is accepted.
    await insert_fact(
        conn,
        USER_A,
        memory_type="temporal",
        predicate="travelling",
        valid_until=datetime.now(UTC) + timedelta(days=7),
    )


async def test_08_deleted_fact_with_content_rejected(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    error = await expect_rejection(
        conn,
        CHECK_VIOLATION,
        "INSERT INTO memory_facts (user_id, category, memory_type, predicate, value_text, source,"
        " confidence, status) VALUES ($1, 'nutrition', 'preference', 'dislikes', 'karela',"
        " 'user_statement', 0.9, 'deleted')",
        USER_A,
    )
    await assert_check_constraint(conn, error, "memory_facts", "'deleted'", "value_text IS NULL")

    await insert_fact(conn, USER_A, status="deleted", value=None)


# ------------------------------------------------------ safety constraints

_ALLERGY_SQL = (
    "INSERT INTO safety_constraints (user_id, constraint_type, code, severity, confirmed,"
    " confirmed_at) VALUES ($1, 'food_allergy', 'allergen:peanut', 'avoid_strict', $2, $3)"
)


async def test_04_unconfirmed_allergy_rejected(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    error = await expect_rejection(conn, CHECK_VIOLATION, _ALLERGY_SQL, USER_A, False, None)
    await assert_check_constraint(
        conn, error, "safety_constraints", "'active'", "confirmed", "'movement_caution'"
    )


async def test_05_confirmed_allergy_accepted(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    await conn.execute(
        _ALLERGY_SQL.replace("$3", "now()"),
        USER_A,
        True,
    )
    assert await conn.fetchval("SELECT count(*) FROM safety_constraints WHERE confirmed") == 1
    # confirmed=true still needs a confirmation time
    error = await expect_rejection(conn, CHECK_VIOLATION, _ALLERGY_SQL, USER_A, True, None)
    await assert_check_constraint(conn, error, "safety_constraints", "confirmed_at IS NOT NULL")


# ------------------------------------------------------ agent and contacts


async def test_06_t2_success_without_approval_rejected(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    sql = (
        "INSERT INTO tool_executions (user_id, tool_name, tool_version, tier, idempotency_key,"
        " input, status) VALUES ($1, 'update_nutrition_targets', '1', $2, $3, '{}', 'succeeded')"
    )
    error = await expect_rejection(conn, CHECK_VIOLATION, sql, USER_A, "T2", "idem-t2")
    await assert_check_constraint(
        conn, error, "tool_executions", "'T2'", "'succeeded'", "approval_id IS NOT NULL"
    )
    # A T1 tool may succeed without approval.
    await conn.execute(sql, USER_A, "T1", "idem-t1")


async def test_07_pstn_contact_rejected(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    sql = (
        "INSERT INTO scheduled_contacts (user_id, kind, scheduled_for, timezone, dedupe_key)"
        " VALUES ($1, $2, now() + interval '1 day', 'Asia/Kolkata', $3)"
    )
    error = await expect_rejection(conn, CHECK_VIOLATION, sql, USER_A, "pstn", "contact-pstn")
    await assert_check_constraint(conn, error, "scheduled_contacts", "'voip_call'")
    await conn.execute(sql, USER_A, "voip_call", "contact-voip")


async def test_12_approval_status_and_decision_time_consistent(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    sql = (
        "INSERT INTO action_approvals (user_id, tool_name, payload, payload_sha256, summary,"
        " status, requested_via, expires_at, decided_at)"
        " VALUES ($1, 'schedule_contact', '{}', repeat('a', 64), 'Synthetic approval',"
        " $2, 'chat', now() + interval '1 hour', $3)"
    )
    decided = datetime(2026, 12, 9, tzinfo=UTC)
    for status, decided_at in (("approved", None), ("pending", decided)):
        error = await expect_rejection(conn, CHECK_VIOLATION, sql, USER_A, status, decided_at)
        await assert_check_constraint(conn, error, "action_approvals", "decided_at IS NOT NULL")
    await conn.execute(sql, USER_A, "approved", decided)
    await conn.execute(sql, USER_A, "pending", None)


# --------------------------------------------------------------- governance


async def test_09_audit_log_is_append_only(conn: asyncpg.Connection) -> None:
    await act_as(conn, USER_A)
    await conn.execute(
        "INSERT INTO audit_events (user_id, actor_type, action) VALUES ($1, 'system', 'test.ran')",
        USER_A,
    )
    for sql in (
        "UPDATE audit_events SET action = 'tampered'",
        "DELETE FROM audit_events",
        "SELECT * FROM audit_events",
    ):
        error = await expect_rejection(conn, INSUFFICIENT_PRIVILEGE, sql)
        assert "permission denied for table audit_events" in str(error)


async def test_13_nutrition_target_below_1200_kcal_rejected(conn: asyncpg.Connection) -> None:
    # Catalogue rows are owned by migrations/ops; seed one as the owner first.
    ruleset_id = await conn.fetchval(
        "INSERT INTO ruleset_versions (domain, version, rules)"
        " VALUES ('nutrition', 'test-1', '{}') RETURNING id"
    )
    await create_user(conn, USER_A)
    sql = (
        "INSERT INTO nutrition_targets (user_id, effective_from, energy_kcal, energy_range_low,"
        " energy_range_high, protein_g, carb_g, fat_g, basis, ruleset_version_id)"
        " VALUES ($1, current_date, $2, $2, $2, 60, 150, 40, 'initial_equation', $3)"
    )
    error = await expect_rejection(conn, CHECK_VIOLATION, sql, USER_A, 1199, ruleset_id)
    await assert_check_constraint(conn, error, "nutrition_targets", "energy_kcal >= 1200")
    await conn.execute(sql, USER_A, 1200, ruleset_id)


# ------------------------------------------------------- extensions/triggers


async def test_10_pgvector_knn_returns_nearest_own_rows(conn: asyncpg.Connection) -> None:
    for user in (USER_A, USER_B):
        await create_user(conn, user)
        for hot in (1, 2, 3):
            fact_id = uuid.uuid4()
            await insert_fact(conn, user, id=fact_id, predicate=f"fact_{hot}")
            await conn.execute(
                "INSERT INTO memory_embeddings (user_id, fact_id, model, embedding)"
                " VALUES ($1, $2, 'synthetic', $3::vector)",
                user,
                fact_id,
                vector_literal(hot),
            )

    await act_as(conn, USER_A)
    rows = await conn.fetch(
        "SELECT e.user_id, f.predicate FROM memory_embeddings e"
        " JOIN memory_facts f ON f.id = e.fact_id"
        " ORDER BY e.embedding <=> $1::vector LIMIT 3",
        vector_literal(2),
    )
    assert [r["predicate"] for r in rows][0] == "fact_2"
    assert {r["user_id"] for r in rows} == {USER_A}


async def test_11_updated_at_trigger_advances_timestamp(conn: asyncpg.Connection) -> None:
    await create_user(conn, USER_A)
    await insert_fact(conn, USER_A, updated_at=datetime(2020, 1, 1, tzinfo=UTC))
    before = await conn.fetchval("SELECT updated_at FROM memory_facts")
    await conn.execute("UPDATE memory_facts SET confidence = 0.95")
    after = await conn.fetchval("SELECT updated_at FROM memory_facts")
    assert after > before
    assert after == await conn.fetchval("SELECT now()")
