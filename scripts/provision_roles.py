"""Provision the API login role (forma_api) on the database server.

Runs scripts/sql/provision_roles.sql as the owner/admin account. Login roles, passwords
and memberships are cluster-wide, so they live here rather than in migrations. Run after
`make db-migrate` (it needs the forma_app and forma_auth roles those migrations create).
"""

import asyncio
import sys
from pathlib import Path

import asyncpg

from app.settings import Settings

SQL_FILE = Path(__file__).resolve().parent / "sql" / "provision_roles.sql"


def plain_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def provision(admin_dsn: str, role: str, password: str) -> None:
    conn = await asyncpg.connect(admin_dsn)
    try:
        async with conn.transaction():
            await conn.execute("SELECT set_config('forma.app_role', $1, true)", role)
            await conn.execute("SELECT set_config('forma.app_password', $1, true)", password)
            await conn.execute(SQL_FILE.read_text(encoding="utf-8"))
    finally:
        await conn.close()


def main() -> int:
    settings = Settings()
    try:
        asyncio.run(
            provision(
                plain_dsn(settings.resolved_migration_url()),
                settings.db_app_user,
                settings.db_app_password.get_secret_value(),
            )
        )
    except (OSError, asyncpg.PostgresError) as exc:
        print(f"Role provisioning failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"Provisioned login role {settings.db_app_user} (NOINHERIT; forma_app, forma_auth).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
