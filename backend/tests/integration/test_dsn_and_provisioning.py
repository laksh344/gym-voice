"""Test-infrastructure safety: login DSNs and role provisioning on a shared server.

The DSN tests need no database. The provisioning tests create throwaway roles with
random names and always drop them.
"""

import asyncio
import secrets
import uuid
from collections.abc import Callable
from typing import Any

import asyncpg
import pytest


@pytest.mark.parametrize(
    ("dsn", "expected"),
    [
        (
            "postgresql://owner:pw@db.example.invalid:6543/forma_test",
            "postgresql://api:s3cret@db.example.invalid:6543/forma_test",
        ),
        (  # port omitted: must stay omitted, not become "None"
            "postgresql://owner:pw@db.example.invalid/forma_test",
            "postgresql://api:s3cret@db.example.invalid/forma_test",
        ),
        (  # IPv6 literal keeps its brackets
            "postgresql://owner:pw@[::1]:5432/forma_test",
            "postgresql://api:s3cret@[::1]:5432/forma_test",
        ),
        (
            "postgresql://[2001:db8::7]/forma_test?sslmode=require",
            "postgresql://api:s3cret@[2001:db8::7]/forma_test?sslmode=require",
        ),
    ],
)
def test_login_dsn_keeps_host_and_port_verbatim(
    dsn_with_login: Callable[[str, str, str], str], dsn: str, expected: str
) -> None:
    assert dsn_with_login(dsn, "api", "s3cret") == expected


def test_login_dsn_quotes_credentials(dsn_with_login: Callable[[str, str, str], str]) -> None:
    built = dsn_with_login("postgresql://o:p@h:1/d", "api", "p@ss:w/rd%")
    assert built == "postgresql://api:p%40ss%3Aw%2Frd%25@h:1/d"


# ------------------------------------------------------------------ provisioning


async def _admin(admin_dsn: str, sql: str, *args: Any) -> Any:
    conn = await asyncpg.connect(admin_dsn)
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def _memberships(admin_dsn: str, role: str) -> list[str]:
    rows = asyncio.run(
        _admin(
            admin_dsn,
            "SELECT r.rolname FROM pg_auth_members am JOIN pg_roles r ON r.oid = am.roleid"
            " JOIN pg_roles m ON m.oid = am.member WHERE m.rolname = $1 ORDER BY 1",
            role,
        )
    )
    return [r["rolname"] for r in rows]


@pytest.mark.integration
@pytest.mark.parametrize("depth", ["direct", "transitive"])
def test_provisioning_refuses_a_login_with_other_memberships(
    migrated_dsn: str, admin_dsn: str, provisioner: Any, depth: str
) -> None:
    """An existing login that can reach another role (a stand-in for the owner or a
    superuser) is refused before anything is changed."""
    suffix = uuid.uuid4().hex[:10]
    login = f"forma_test_login_{suffix}"
    top, middle = f"forma_test_top_{suffix}", f"forma_test_mid_{suffix}"
    setup = [f'CREATE ROLE "{login}" LOGIN', f'CREATE ROLE "{top}" NOLOGIN']
    if depth == "direct":
        setup.append(f'GRANT "{top}" TO "{login}"')
    else:
        setup += [
            f'CREATE ROLE "{middle}" NOLOGIN',
            f'GRANT "{top}" TO "{middle}"',
            f'GRANT "{middle}" TO "{login}"',
        ]
    try:
        for statement in setup:
            asyncio.run(_admin(admin_dsn, statement))
        before = _memberships(admin_dsn, login)
        with pytest.raises(asyncpg.RaiseError, match="member of other roles"):
            asyncio.run(provisioner.provision(admin_dsn, login, secrets.token_urlsafe(16)))
        # Nothing changed: no forma_app / forma_auth grants were added.
        assert _memberships(admin_dsn, login) == before
    finally:
        for role in (login, middle, top):
            asyncio.run(_admin(admin_dsn, f'DROP ROLE IF EXISTS "{role}"'))


@pytest.mark.integration
def test_provisioning_refuses_a_login_that_is_a_member_of_the_owner(
    migrated_dsn: str, admin_dsn: str, owner_role: str, provisioner: Any
) -> None:
    """The review's reproduction: a plain login already granted the owner role."""
    login = f"forma_test_login_{uuid.uuid4().hex[:10]}"
    try:
        asyncio.run(_admin(admin_dsn, f'CREATE ROLE "{login}" LOGIN'))
        asyncio.run(_admin(admin_dsn, f'GRANT "{owner_role}" TO "{login}"'))
        with pytest.raises(asyncpg.RaiseError, match="member of other roles"):
            asyncio.run(provisioner.provision(admin_dsn, login, secrets.token_urlsafe(16)))
        assert _memberships(admin_dsn, login) == [owner_role]
    finally:
        asyncio.run(_admin(admin_dsn, f'DROP ROLE IF EXISTS "{login}"'))


@pytest.mark.integration
def test_provisioned_login_reaches_only_the_two_scoped_roles(
    admin_dsn: str, api_login: Any
) -> None:
    assert _memberships(admin_dsn, api_login.role) == ["forma_app", "forma_auth"]
