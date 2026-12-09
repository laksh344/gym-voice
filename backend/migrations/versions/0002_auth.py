"""0002_auth: forma_auth role, session families, refresh tokens, auth rate limits.

The SQL lives in ``migrations/sql/0002_auth.sql``, generated from DATABASE_SCHEMA.md §13.

Revision ID: 0002_auth
Revises: 0001_initial
Create Date: 2026-12-09
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from alembic import op
from sqlalchemy.util import await_only

revision: str = "0002_auth"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_FILE = Path(__file__).resolve().parents[1] / "sql" / "0002_auth.sql"

# Everything 0002 creates inside the database, so downgrade can remove exactly that.
# test_migration.py compares catalog snapshots to prove this list is complete.
DOWNGRADE_SQL = """
DROP TABLE IF EXISTS auth_refresh_tokens, auth_session_families, auth_rate_limits RESTRICT;
DROP POLICY IF EXISTS users_auth_select ON users;
DROP POLICY IF EXISTS users_auth_insert ON users;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'forma_auth') THEN
    REVOKE SELECT (id, apple_sub, status) ON users FROM forma_auth;
    REVOKE INSERT (apple_sub, adult_declared_at, locale, timezone, country_code)
      ON users FROM forma_auth;
    REVOKE INSERT ON audit_events FROM forma_auth;
    REVOKE USAGE ON SCHEMA public FROM forma_auth;
  END IF;
END $$;
"""


def _execute_script(sql: str) -> None:
    driver_connection: Any = op.get_bind().connection.driver_connection
    await_only(driver_connection.execute(sql))


def upgrade() -> None:
    _execute_script(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    """Drop only database objects 0002 created.

    The forma_auth role is cluster-wide (created IF NOT EXISTS) and login roles and
    memberships are provisioned outside migrations, so roles and memberships are never
    touched here: other databases on the same server may depend on them.
    """
    _execute_script(DOWNGRADE_SQL)
