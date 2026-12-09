"""0001_initial: the complete schema from docs/DATABASE_SCHEMA.md.

The SQL lives in ``migrations/sql/0001_initial.sql``, generated verbatim from the doc
by ``scripts/extract_schema_sql.py``; a test fails if the two drift.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-09
"""

import re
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
_TABLE = re.compile(r"^CREATE TABLE (\w+) \(", re.MULTILINE)
_FUNCTION = re.compile(r"^CREATE OR REPLACE FUNCTION (\w+)\(([^)]*)\)", re.MULTILINE)


def _execute_script(sql: str) -> None:
    # asyncpg's simple-query protocol runs a multi-statement script (including DO
    # blocks) as written, inside Alembic's open transaction.
    driver_connection: Any = op.get_bind().connection.driver_connection
    await_only(driver_connection.execute(sql))


def owned_objects(sql: str) -> tuple[list[str], list[str]]:
    """Tables and function signatures this migration creates, in creation order."""
    tables = _TABLE.findall(sql)
    functions = [f"{name}({args})" for name, args in _FUNCTION.findall(sql)]
    return tables, functions


def upgrade() -> None:
    _execute_script(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    """Drop only what 0001 created.

    - Tables and functions are named explicitly (parsed from the migration SQL) and
      dropped without CASCADE: if an unrelated object depends on one of them, the
      downgrade fails loudly instead of deleting it. Indexes, policies, triggers and
      grants on these tables go with them.
    - Extensions (vector, btree_gist) are kept: 0001 creates them IF NOT EXISTS, so
      they may predate it, and other objects may use them.
    - The forma_app role is cluster-wide and created IF NOT EXISTS, so it is kept;
      only the schema privilege 0001 granted is revoked.
    """
    tables, functions = owned_objects(SQL_FILE.read_text(encoding="utf-8"))
    statements = [
        # One statement, so foreign keys between these tables need no CASCADE.
        "DROP TABLE IF EXISTS " + ", ".join(tables) + " RESTRICT;",
        *(f"DROP FUNCTION IF EXISTS {signature} RESTRICT;" for signature in functions),
        "DO $$ BEGIN"
        " IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'forma_app') THEN"
        " REVOKE USAGE ON SCHEMA public FROM forma_app;"
        " END IF; END $$;",
    ]
    _execute_script("\n".join(statements))
