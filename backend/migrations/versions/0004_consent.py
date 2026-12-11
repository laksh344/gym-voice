"""0004_consent: append/close-only consent records, published notices, idempotency.

The SQL lives in ``migrations/sql/0004_consent.sql``, generated from DATABASE_SCHEMA.md §15.

Revision ID: 0004_consent
Revises: 0003_audit
Create Date: 2026-12-11
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from alembic import op
from sqlalchemy.util import await_only

revision: str = "0004_consent"
down_revision: str | None = "0003_audit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_FILE = Path(__file__).resolve().parents[1] / "sql" / "0004_consent.sql"

# Restores 0003's catalog exactly (0001's generic consent policy and grants);
# test_migration.py compares catalog snapshots.
DOWNGRADE_SQL = """
DROP TABLE IF EXISTS idempotency_records, consent_notice_versions RESTRICT;
DROP FUNCTION IF EXISTS consent_notice_versions_immutable();
ALTER TABLE consent_records
  DROP CONSTRAINT IF EXISTS consent_records_closed_after_decided,
  DROP CONSTRAINT IF EXISTS consent_records_notice_version_format;
DROP POLICY IF EXISTS consent_owner_select ON consent_records;
DROP POLICY IF EXISTS consent_owner_insert ON consent_records;
DROP POLICY IF EXISTS consent_owner_close ON consent_records;
REVOKE UPDATE (withdrawn_at) ON consent_records FROM forma_app;
GRANT UPDATE, DELETE ON consent_records TO forma_app;
CREATE POLICY consent_records_owner ON consent_records
  USING (user_id = app_current_user_id()) WITH CHECK (user_id = app_current_user_id());
"""


def _execute_script(sql: str) -> None:
    driver_connection: Any = op.get_bind().connection.driver_connection
    await_only(driver_connection.execute(sql))


def upgrade() -> None:
    _execute_script(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    _execute_script(DOWNGRADE_SQL)
