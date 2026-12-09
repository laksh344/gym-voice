"""Migration 0001: applies, reverses, re-applies, and matches the reviewed schema shape."""

import asyncio
from collections.abc import Callable

import asyncpg
import pytest
from alembic import command
from alembic.config import Config

pytestmark = pytest.mark.integration

# Shape recorded in MASTER_CONTEXT §11 when the DDL was reviewed.
EXPECTED_TABLES = 63
EXPECTED_POLICIES = 50
# Tables with user_id that intentionally have custom (not owner-only, not forced) RLS.
CUSTOM_RLS_TABLES = {"audit_events", "deletion_requests"}


async def _fetch(dsn: str, sql: str) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetch(sql)
    finally:
        await conn.close()


def _count_tables(dsn: str) -> int:
    rows = asyncio.run(
        _fetch(
            dsn,
            "SELECT count(*) AS n FROM pg_tables"
            " WHERE schemaname = 'public' AND tablename <> 'alembic_version'",
        )
    )
    return int(rows[0]["n"])


def _execute(dsn: str, sql: str) -> None:
    async def run() -> None:
        conn = await asyncpg.connect(dsn)
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(run())


def _owned_functions(dsn: str) -> set[str]:
    rows = asyncio.run(
        _fetch(
            dsn,
            "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            " WHERE n.nspname = 'public'"
            " AND p.proname IN ('app_current_user_id', 'set_updated_at', 'forbid_mutation')",
        )
    )
    return {row["proname"] for row in rows}


def test_upgrade_downgrade_upgrade_round_trip(
    make_database: Callable[[], str], alembic_config_for: Callable[[str], Config]
) -> None:
    dsn = make_database()
    cfg = alembic_config_for(dsn)

    command.upgrade(cfg, "head")
    assert _count_tables(dsn) == EXPECTED_TABLES
    assert _owned_functions(dsn) == {"app_current_user_id", "set_updated_at", "forbid_mutation"}

    command.downgrade(cfg, "base")
    assert _count_tables(dsn) == 0
    assert _owned_functions(dsn) == set()

    command.upgrade(cfg, "head")
    assert _count_tables(dsn) == EXPECTED_TABLES


def test_downgrade_preserves_unrelated_objects(
    make_database: Callable[[], str], alembic_config_for: Callable[[str], Config]
) -> None:
    dsn = make_database()
    cfg = alembic_config_for(dsn)
    _execute(
        dsn,
        "CREATE TABLE unrelated_notes (id int PRIMARY KEY, body text NOT NULL);"
        " INSERT INTO unrelated_notes VALUES (1, 'keep me');"
        " CREATE FUNCTION unrelated_answer() RETURNS int LANGUAGE sql AS 'SELECT 42';",
    )

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    rows = asyncio.run(_fetch(dsn, "SELECT id, body FROM unrelated_notes"))
    assert [(r["id"], r["body"]) for r in rows] == [(1, "keep me")]
    assert asyncio.run(_fetch(dsn, "SELECT unrelated_answer() AS a"))[0]["a"] == 42
    assert _count_tables(dsn) == 1  # only unrelated_notes is left
    assert _owned_functions(dsn) == set()


def test_downgrade_refuses_to_cascade_into_unrelated_objects(
    make_database: Callable[[], str], alembic_config_for: Callable[[str], Config]
) -> None:
    dsn = make_database()
    cfg = alembic_config_for(dsn)
    command.upgrade(cfg, "head")
    # An object outside 0001 that depends on a 0001 table.
    _execute(dsn, "CREATE VIEW unrelated_user_ids AS SELECT id FROM users;")

    with pytest.raises(asyncpg.DependentObjectsStillExistError):
        command.downgrade(cfg, "base")

    # The failed downgrade rolled back: schema and the dependent view are intact.
    assert _count_tables(dsn) == EXPECTED_TABLES
    assert asyncio.run(_fetch(dsn, "SELECT count(*) AS n FROM unrelated_user_ids"))[0]["n"] == 0


def test_schema_shape_matches_review(migrated_dsn: str) -> None:
    assert _count_tables(migrated_dsn) == EXPECTED_TABLES
    policies = asyncio.run(
        _fetch(migrated_dsn, "SELECT count(*) AS n FROM pg_policies WHERE schemaname = 'public'")
    )
    assert int(policies[0]["n"]) == EXPECTED_POLICIES


def test_every_user_owned_table_has_rls(migrated_dsn: str) -> None:
    rows = asyncio.run(
        _fetch(
            migrated_dsn,
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND c.relkind = 'r'"
            " AND (c.relname = 'users' OR EXISTS (SELECT 1 FROM pg_attribute a"
            "      WHERE a.attrelid = c.oid AND a.attname = 'user_id' AND NOT a.attisdropped))",
        )
    )
    assert len(rows) > 40
    for row in rows:
        assert row["relrowsecurity"], f"{row['relname']} has RLS disabled"
        if row["relname"] not in CUSTOM_RLS_TABLES:
            assert row["relforcerowsecurity"], f"{row['relname']} does not FORCE RLS"


def test_app_role_cannot_bypass_rls(migrated_dsn: str) -> None:
    rows = asyncio.run(
        _fetch(
            migrated_dsn,
            "SELECT rolbypassrls, rolsuper, rolcanlogin FROM pg_roles WHERE rolname = 'forma_app'",
        )
    )
    assert len(rows) == 1
    assert rows[0]["rolbypassrls"] is False
    assert rows[0]["rolsuper"] is False
    assert rows[0]["rolcanlogin"] is False
