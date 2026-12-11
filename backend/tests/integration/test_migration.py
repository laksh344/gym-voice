"""Migrations apply, reverse and re-apply; shape matches the schema doc; downgrades are exact."""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import create_async_engine

from app.consent import service
from app.db import user_transaction

pytestmark = pytest.mark.integration

# 0001 shape recorded in MASTER_CONTEXT §11 when the DDL was reviewed; 0002 per §13;
# 0003 per §14 (replaces one audit policy with two role-scoped ones);
TABLES_0001, POLICIES_0001 = 63, 50
TABLES_0002, POLICIES_0002 = 3, 11
TABLES_0003, POLICIES_0003 = 0, 1
# 0004 per §15 (replaces consent's generic owner policy with select/insert/close; adds
# consent_notice_versions and idempotency_records with two owner policies).
TABLES_0004, POLICIES_0004 = 2, 4
EXPECTED_TABLES = TABLES_0001 + TABLES_0002 + TABLES_0003 + TABLES_0004
EXPECTED_POLICIES = POLICIES_0001 + POLICIES_0002 + POLICIES_0003 + POLICIES_0004
# (revision, previous revision, tables added, policies added), in order.
REVISIONS = [
    ("0002_auth", "0001_initial", TABLES_0002, POLICIES_0002),
    ("0003_audit", "0002_auth", TABLES_0003, POLICIES_0003),
    ("0004_consent", "0003_audit", TABLES_0004, POLICIES_0004),
]
# Tables with user_id that intentionally have custom (not owner-only, not forced) RLS.
CUSTOM_RLS_TABLES = {"audit_events", "deletion_requests"}


async def _fetch(dsn: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    conn = await asyncpg.connect(dsn)
    try:
        return await conn.fetch(sql, *args)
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
            " AND p.proname IN ('app_current_user_id', 'set_updated_at', 'forbid_mutation',"
            " 'consent_notice_versions_immutable')",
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
    assert _owned_functions(dsn) == {
        "app_current_user_id",
        "set_updated_at",
        "forbid_mutation",
        "consent_notice_versions_immutable",
    }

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

    # Each revision runs in its own transaction: later downgrades committed, then 0001's
    # was refused and rolled back. 0001's schema and the dependent view are intact.
    version = asyncio.run(_fetch(dsn, "SELECT version_num FROM alembic_version"))
    assert [r["version_num"] for r in version] == ["0001_initial"]
    assert _count_tables(dsn) == TABLES_0001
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


@pytest.mark.parametrize(
    ("role", "can_login", "inherits"),
    [("forma_app", False, True), ("forma_auth", False, True), ("<api login>", True, False)],
)
def test_roles_cannot_bypass_rls(
    migrated_dsn: str, api_login: Any, role: str, can_login: bool, inherits: bool
) -> None:
    role = api_login.role if role == "<api login>" else role
    rows = asyncio.run(
        _fetch(
            migrated_dsn,
            "SELECT rolbypassrls, rolsuper, rolcanlogin, rolinherit, rolcreaterole, rolcreatedb"
            " FROM pg_roles WHERE rolname = $1",
            role,
        )
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["rolbypassrls"] is False
    assert row["rolsuper"] is False
    assert row["rolcreaterole"] is False
    assert row["rolcreatedb"] is False
    assert row["rolcanlogin"] is can_login
    assert row["rolinherit"] is inherits


def test_api_role_memberships_do_not_inherit(migrated_dsn: str, api_login: Any) -> None:
    """PostgreSQL 16+: inheritance is per membership grant; NOINHERIT on the role is not enough."""
    rows = asyncio.run(
        _fetch(
            migrated_dsn,
            "SELECT r.rolname AS role, am.inherit_option, am.set_option, am.admin_option"
            " FROM pg_auth_members am JOIN pg_roles r ON r.oid = am.roleid"
            " JOIN pg_roles m ON m.oid = am.member WHERE m.rolname = $1 ORDER BY 1",
            api_login.role,
        )
    )
    assert [tuple(r) for r in rows] == [
        ("forma_app", False, True, False),
        ("forma_auth", False, True, False),
    ]


def _catalog_snapshot(dsn: str) -> dict[str, Any]:
    """Everything a migration can create or grant inside one database."""

    async def run() -> dict[str, Any]:
        conn = await asyncpg.connect(dsn)
        try:
            return {
                "tables": await conn.fetch(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                    " AND tablename <> 'alembic_version' ORDER BY 1"
                ),
                "policies": await conn.fetch(
                    "SELECT tablename, policyname, roles::text, cmd, qual, with_check"
                    " FROM pg_policies WHERE schemaname = 'public' ORDER BY 1, 2"
                ),
                "table_grants": await conn.fetch(
                    "SELECT grantee, table_name, privilege_type"
                    " FROM information_schema.role_table_grants WHERE table_schema = 'public'"
                    " AND grantee LIKE 'forma\\_%' ORDER BY 1, 2, 3"
                ),
                "column_grants": await conn.fetch(
                    "SELECT grantee, table_name, column_name, privilege_type"
                    " FROM information_schema.column_privileges WHERE table_schema = 'public'"
                    " AND grantee LIKE 'forma\\_%' ORDER BY 1, 2, 3, 4"
                ),
                "schema_acl": await conn.fetchval(
                    "SELECT nspacl::text FROM pg_namespace WHERE nspname = 'public'"
                ),
                "constraints": await conn.fetch(
                    "SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid)"
                    " FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace"
                    " WHERE n.nspname = 'public' ORDER BY 1, 2"
                ),
                "functions": await conn.fetch(
                    "SELECT p.oid::regprocedure::text FROM pg_proc p"
                    " JOIN pg_namespace n ON n.oid = p.pronamespace"
                    " WHERE n.nspname = 'public' ORDER BY 1"
                ),
            }
        finally:
            await conn.close()

    return {
        key: [tuple(r) for r in value] if isinstance(value, list) else value
        for key, value in asyncio.run(run()).items()
    }


@pytest.mark.parametrize(
    ("revision", "previous", "tables_added", "policies_added"),
    REVISIONS,
    ids=[r[0] for r in REVISIONS],
)
def test_downgrade_restores_the_previous_catalog_exactly(
    make_database: Callable[[], str],
    alembic_config_for: Callable[[str], Config],
    revision: str,
    previous: str,
    tables_added: int,
    policies_added: int,
) -> None:
    dsn = make_database()
    cfg = alembic_config_for(dsn)
    command.upgrade(cfg, previous)
    before = _catalog_snapshot(dsn)

    command.upgrade(cfg, revision)
    during = _catalog_snapshot(dsn)
    assert len(during["tables"]) == len(before["tables"]) + tables_added
    assert len(during["policies"]) == len(before["policies"]) + policies_added
    assert during != before

    command.downgrade(cfg, previous)
    assert _catalog_snapshot(dsn) == before


def test_downgrade_keeps_cluster_roles_and_other_databases_working(
    make_database: Callable[[], str],
    alembic_config_for: Callable[[str], Config],
    migrated_dsn: str,
    as_api_login: Callable[[str], str],
    api_login: Any,
    admin_dsn: str,
) -> None:
    membership_sql = (
        "SELECT r.rolname AS role, m.rolname AS member FROM pg_auth_members am"
        " JOIN pg_roles r ON r.oid = am.roleid JOIN pg_roles m ON m.oid = am.member"
        " WHERE m.rolname = $1 ORDER BY 1"
    )
    memberships_before = asyncio.run(_fetch(admin_dsn, membership_sql, api_login.role))
    assert {r["role"] for r in memberships_before} == {"forma_app", "forma_auth"}

    # A second database on the same server is migrated, then fully downgraded.
    other = make_database()
    cfg = alembic_config_for(other)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    # Roles and memberships are untouched ...
    assert asyncio.run(_fetch(admin_dsn, membership_sql, api_login.role)) == memberships_before
    roles = asyncio.run(
        _fetch(admin_dsn, "SELECT rolname FROM pg_roles WHERE rolname LIKE 'forma\\_%'")
    )
    assert {r["rolname"] for r in roles} >= {"forma_app", "forma_auth", api_login.role}

    # ... and the first database still works for the API login role.
    async def use_first_database() -> int:
        conn = await asyncpg.connect(as_api_login(migrated_dsn))
        try:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE forma_auth")
                return int(await conn.fetchval("SELECT count(*) FROM users"))
        finally:
            await conn.close()

    assert asyncio.run(use_first_database()) >= 0


LEGACY_AUDIT = [
    # (action, actor_id, entity_id, metadata): valid under 0001/0002, not under 0003's checks.
    ("legacy", None, None, "{}"),
    ("test.ran", "synthetic.person@example.invalid", None, "{}"),
    ("test.ran", None, "not-a-uuid", "{}"),
    ("test.ran", None, None, "[]"),
    ("test.ran", None, None, '{"k": "' + "x" * 2100 + '"}'),
]


def test_0003_upgrade_keeps_existing_audit_evidence(
    make_database: Callable[[], str], alembic_config_for: Callable[[str], Config]
) -> None:
    """Rows written before 0003 survive the upgrade unchanged; new rows must pass the checks."""
    dsn = make_database()
    cfg = alembic_config_for(dsn)
    command.upgrade(cfg, "0002_auth")
    for action, actor_id, entity_id, metadata in LEGACY_AUDIT:
        _execute(
            dsn,
            "INSERT INTO audit_events (actor_type, action, actor_id, entity_id, metadata)"
            f" VALUES ('system', '{action}', {_lit(actor_id)}, {_lit(entity_id)}, '{metadata}')",
        )
    sql = "SELECT action, actor_id, entity_id, metadata::text AS m FROM audit_events ORDER BY id"
    before = [tuple(r) for r in asyncio.run(_fetch(dsn, sql))]

    command.upgrade(cfg, "0003_audit")
    assert [tuple(r) for r in asyncio.run(_fetch(dsn, sql))] == before
    checks = asyncio.run(
        _fetch(
            dsn,
            "SELECT conname, convalidated FROM pg_constraint"
            " WHERE conrelid = 'audit_events'::regclass AND contype = 'c' ORDER BY 1",
        )
    )
    added = {
        "audit_events_action_format",
        "audit_events_actor_id_format",
        "audit_events_entity_id_format",
        "audit_events_metadata_object",
        "audit_events_metadata_size",
    }
    assert {r["conname"] for r in checks} >= added
    assert not any(r["convalidated"] for r in checks if r["conname"] in added)
    with pytest.raises(asyncpg.CheckViolationError):
        _execute(dsn, "INSERT INTO audit_events (actor_type, action) VALUES ('system', 'legacy')")

    # The round trip still works with the legacy rows in place.
    command.downgrade(cfg, "0002_auth")
    command.upgrade(cfg, "head")
    assert len(asyncio.run(_fetch(dsn, sql))) == len(LEGACY_AUDIT)


def _lit(value: str | None) -> str:
    return "NULL" if value is None else f"'{value}'"


LEGACY_CONSENT = [
    # (purpose, granted, notice_version, source, closed): valid under 0001, not under 0004.
    ("memory", True, "v1", "voice", False),  # open grant on an unversioned notice
    ("calendar", True, "v1", "settings", True),  # closed before it was decided (clock step)
    ("health_data", False, "", "onboarding", False),  # open refusal with an empty version
]


def test_0004_upgrade_keeps_existing_consent_evidence(
    make_database: Callable[[], str],
    alembic_config_for: Callable[[str], Config],
    publish_notices_to: Callable[..., Any],
    as_api_login: Callable[[str], str],
) -> None:
    """Consent rows from before 0004 survive unchanged, count as needing consent again, and
    can be superseded by new decisions."""
    dsn = make_database()
    cfg = alembic_config_for(dsn)
    command.upgrade(cfg, "0003_audit")
    users = asyncio.run(
        _fetch(
            dsn,
            "INSERT INTO users (apple_sub, adult_declared_at)"
            " VALUES ('synthetic-sub-legacy', now()) RETURNING id",
        )
    )
    user = users[0]["id"]
    family = asyncio.run(
        _fetch(
            dsn,
            "INSERT INTO auth_session_families (user_id, install_id)"
            " VALUES ($1, gen_random_uuid()) RETURNING id",
            user,
        )
    )[0]["id"]
    for purpose, granted, notice, source, closed in LEGACY_CONSENT:
        asyncio.run(
            _fetch(
                dsn,
                "INSERT INTO consent_records"
                " (user_id, purpose, granted, notice_version, source, granted_at, withdrawn_at)"
                " VALUES ($1, $2, $3, $4, $5, now(),"
                " CASE WHEN $6 THEN now() - interval '1 minute' END)",
                user,
                purpose,
                granted,
                notice,
                source,
                closed,
            )
        )
    sql = (
        "SELECT id, purpose, granted, notice_version, source, granted_at, withdrawn_at"
        " FROM consent_records ORDER BY purpose"
    )
    before = [tuple(r) for r in asyncio.run(_fetch(dsn, sql))]

    command.upgrade(cfg, "0004_consent")
    assert [tuple(r) for r in asyncio.run(_fetch(dsn, sql))] == before
    checks = asyncio.run(
        _fetch(
            dsn,
            "SELECT conname, convalidated FROM pg_constraint"
            " WHERE conrelid = 'consent_records'::regclass AND conname = ANY($1)",
            ["consent_records_closed_after_decided", "consent_records_notice_version_format"],
        )
    )
    assert len(checks) == 2 and not any(r["convalidated"] for r in checks)
    publish_notices_to(dsn)

    api = as_api_login(dsn).replace("postgresql://", "postgresql+asyncpg://", 1)
    closed_at = next(r[-1] for r in before if r[1] == "calendar")
    asyncio.run(_legacy_consent_is_superseded(api, user, family, closed_at))

    history = asyncio.run(
        _fetch(
            dsn,
            "SELECT purpose, granted, notice_version, withdrawn_at IS NULL AS open"
            " FROM consent_records WHERE purpose = 'memory' ORDER BY granted_at",
        )
    )
    assert [tuple(r) for r in history] == [
        ("memory", True, "v1", False),
        ("memory", True, "2026-12-11.1", True),
    ]
    command.downgrade(cfg, "0003_audit")
    command.upgrade(cfg, "head")
    assert len(asyncio.run(_fetch(dsn, sql))) == len(LEGACY_CONSENT) + 2


async def _legacy_consent_is_superseded(
    url: str, user: Any, family: Any, legacy_closed_at: Any
) -> None:
    def render(outcome: service.Decided) -> tuple[int, dict[str, Any]]:
        return (200 if isinstance(outcome, service.Applied) else 422), {}

    engine = create_async_engine(url)
    try:
        states = {s.purpose: s for s in await service.list_states(engine, user)}
        assert states["memory"].granted is True and states["memory"].reconsent_required
        # A recorded withdrawal with no later decision: withdrawn, never "never asked".
        calendar = states["calendar"]
        assert calendar.granted is False and not calendar.reconsent_required
        assert calendar.decided_at == legacy_closed_at
        assert calendar.source is None and calendar.notice_version is None
        assert states["health_data"].granted is False
        async with user_transaction(engine, user) as conn:
            assert not await service.require_consent(conn, user, "memory")
            assert not await service.require_consent(conn, user, "calendar")

        outcome = await service.apply_decisions(
            engine,
            user_id=user,
            session_id=family,
            source="settings",
            decisions=[
                service.Decision("memory", True, "2026-12-11.1"),
                service.Decision("health_data", True, "2026-12-11.1"),
                service.Decision("calendar", False),  # already withdrawn: no new row
            ],
            idempotency=service.Idempotency(uuid4(), bytes(32), timedelta(hours=48)),
            render=render,
        )
        assert isinstance(outcome, service.Applied), outcome
        assert {c.purpose for c in outcome.changes} == {"memory", "health_data"}
        async with user_transaction(engine, user) as conn:
            assert await service.require_consent(conn, user, "memory", "health_data")
            assert not await service.require_consent(conn, user, "calendar")
    finally:
        await engine.dispose()
