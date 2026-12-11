"""Publish consent notice versions into the database (``make db-notices``; a deploy step).

Runs as the owner. Inserts file versions that are not yet published; a version already
published must match exactly (status, material flag and text hashes), because published
versions are immutable. Drafts are published only in local/test/ci; elsewhere every current
version must be approved and older drafts are skipped. Publishing a version
makes it current for every API instance at once, whatever code each is running.

Deploy order for a new notice: ship code containing the new version's text, then publish.
Instances that don't have the text yet answer the notice request with 503 until they do,
but all of them already enforce the new version.
"""

import asyncio
import json
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.consent.notices import (
    DRAFTS_ALLOWED_IN,
    NoticeCatalog,
    NoticeError,
    NoticeRegistry,
    catalog_from_rows,
    load_notices,
)
from app.consent.purposes import Purpose

_SELECT = "SELECT purpose, version, status, material, text_sha256 FROM consent_notice_versions"


async def published_catalog(conn: AsyncConnection) -> NoticeCatalog:
    """The live notice versions (readable by forma_app and the owner)."""
    rows = (await conn.execute(text(_SELECT))).all()
    return catalog_from_rows([(r[0], r[1], r[2], r[3], r[4]) for r in rows])


async def publish_notices(
    conn: AsyncConnection, registry: NoticeRegistry, env: str
) -> list[tuple[Purpose, str]]:
    """Insert unpublished file versions; return what was published.

    Outside local/test/ci every purpose's current version must be approved, and older drafts
    are skipped: they were never live there, and an approved successor replaces them.
    """
    drafts_allowed = env in DRAFTS_ALLOWED_IN
    current_drafts = registry.drafts()
    if current_drafts and not drafts_allowed:
        raise NoticeError(
            f"current consent notices are drafts for: {', '.join(current_drafts)};"
            f" refusing to publish in {env}"
        )
    live = await published_catalog(conn)
    published: list[tuple[Purpose, str]] = []
    for purpose, entries in registry.versions.items():
        for entry in entries:
            existing = live.find(purpose, entry.version)
            if existing is not None:
                if existing != entry:
                    raise NoticeError(
                        f"{purpose} {entry.version} is already published with different"
                        " text or flags; published versions are immutable, add a new version"
                    )
                continue
            if entry.status == "draft" and not drafts_allowed:
                continue  # a historical draft (the current version is approved, checked above)
            await conn.execute(
                text(
                    "INSERT INTO consent_notice_versions"
                    " (purpose, version, status, material, text_sha256)"
                    " VALUES (:purpose, :version, :status, :material, CAST(:hashes AS jsonb))"
                ),
                {
                    "purpose": purpose,
                    "version": entry.version,
                    "status": entry.status,
                    "material": entry.material,
                    "hashes": json.dumps(entry.sha256, sort_keys=True),
                },
            )
            published.append((purpose, entry.version))
    return published


async def _main() -> int:
    from app.settings import get_settings

    settings = get_settings()
    engine = create_async_engine(settings.resolved_migration_url())
    try:
        async with engine.begin() as conn:
            published = await publish_notices(conn, load_notices(), settings.env)
    except NoticeError as exc:
        print(f"consent notices not published: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    print(f"published {len(published)} consent notice version(s)")
    for purpose, version in published:
        print(f"  {purpose} {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
