"""0001_initial: the complete schema from docs/DATABASE_SCHEMA.md.

The SQL lives in ``migrations/sql/0001_initial.sql``, generated verbatim from the doc
by ``scripts/extract_schema_sql.py``; a test fails if the two drift.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-09
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from alembic import op
from sqlalchemy.util import await_only

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_FILE = Path(__file__).resolve().parents[1] / "sql" / "0001_initial.sql"


def _execute_script(sql: str) -> None:
    # asyncpg's simple-query protocol runs a multi-statement script (including DO
    # blocks) as written, inside Alembic's open transaction.
    driver_connection: Any = op.get_bind().connection.driver_connection
    await_only(driver_connection.execute(sql))


def upgrade() -> None:
    _execute_script(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    # Drop everything 0001 created in this database, keeping alembic_version.
    # The forma_app role is cluster-wide and created IF NOT EXISTS, so it is left in
    # place (other databases on the cluster may still hold grants to it).
    _execute_script(
        """
        DO $$
        DECLARE t text;
        BEGIN
          FOR t IN SELECT tablename FROM pg_tables
                   WHERE schemaname = 'public' AND tablename <> 'alembic_version'
          LOOP
            EXECUTE format('DROP TABLE IF EXISTS %I CASCADE', t);
          END LOOP;
        END $$;
        DROP FUNCTION IF EXISTS set_updated_at();
        DROP FUNCTION IF EXISTS app_current_user_id();
        DROP EXTENSION IF EXISTS btree_gist;
        DROP EXTENSION IF EXISTS vector;
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'forma_app') THEN
            REVOKE ALL ON SCHEMA public FROM forma_app;
          END IF;
        END $$;
        """
    )
