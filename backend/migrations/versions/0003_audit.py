"""0003_audit: role-scoped audit inserts and audit shape checks.

The SQL lives in ``migrations/sql/0003_audit.sql``, generated from DATABASE_SCHEMA.md §14.

Revision ID: 0003_audit
Revises: 0002_auth
Create Date: 2026-12-11
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from alembic import op
from sqlalchemy.util import await_only

revision: str = "0003_audit"
down_revision: str | None = "0002_auth"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_FILE = Path(__file__).resolve().parents[1] / "sql" / "0003_audit.sql"

# Restores 0002's catalog exactly; test_migration.py compares catalog snapshots.
DOWNGRADE_SQL = """
ALTER TABLE audit_events
  DROP CONSTRAINT IF EXISTS audit_events_action_format,
  DROP CONSTRAINT IF EXISTS audit_events_metadata_object,
  DROP CONSTRAINT IF EXISTS audit_events_metadata_size,
  DROP CONSTRAINT IF EXISTS audit_events_actor_id_format,
  DROP CONSTRAINT IF EXISTS audit_events_entity_id_format;
DROP POLICY IF EXISTS audit_app_insert ON audit_events;
DROP POLICY IF EXISTS audit_auth_insert ON audit_events;
CREATE POLICY audit_insert_only ON audit_events FOR INSERT WITH CHECK (true);
"""


def _execute_script(sql: str) -> None:
    driver_connection: Any = op.get_bind().connection.driver_connection
    await_only(driver_connection.execute(sql))


def upgrade() -> None:
    _execute_script(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    _execute_script(DOWNGRADE_SQL)
