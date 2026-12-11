"""Consent records as a supersede chain (D-013, DATABASE_SCHEMA §15).

A purpose's current decision is its open row (``withdrawn_at IS NULL``); no row means it was
never asked, which counts as not granted. A change closes the open row and inserts the new
decision, so history is never edited or deleted. A closed row with no open successor is a
withdrawal recorded before 0004: it is listed as withdrawn (``granted`` false) and never
grants permission.

One consent change is one transaction, in this order:

1. Re-authorize: lock the user row and the calling session ``FOR SHARE`` and require both
   active, so a suspension, logout or revocation either commits first (the change is
   refused) or waits until the change commits.
2. Take the user's consent advisory lock exclusively.
3. Look up the ``Idempotency-Key``: same body within the window -> replay the stored reply;
   different body or expired -> refuse. A delayed retry never re-applies an old decision.
4. Read the published notice catalog and the open rows, then take one database timestamp.
5. Plan (pure), write, audit, and store the reply under the key.

Locking contract for features (``require_consent``): call it inside the same transaction as
the protected write. It takes the same advisory lock *shared* and holds it to commit, so a
withdrawal waits for protected writes in flight, and protected writes that start after a
withdrawal see it. External side effects (push, calls, data sent to a provider) cannot be
rolled back: check consent in a short transaction immediately before dispatching, at every
dispatch (never cache it). A withdrawal that commits after that check cannot recall an
action already dispatched.
"""

import hashlib
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app import audit
from app.consent.notices import NoticeCatalog
from app.consent.publish import published_catalog
from app.consent.purposes import PURPOSES, Purpose, Source, ancestors
from app.db import user_transaction

OPERATION = "consent.change"


@dataclass(frozen=True)
class Decision:
    purpose: Purpose
    granted: bool
    notice_version: str | None = None


@dataclass(frozen=True)
class ConsentState:
    purpose: Purpose
    granted: bool | None
    notice_version: str | None
    current_notice_version: str | None
    decided_at: datetime | None
    source: str | None
    reconsent_required: bool


@dataclass(frozen=True)
class Change:
    purpose: Purpose
    kind: Literal["granted", "declined", "withdrawn"]
    notice_version: str
    cascaded_from: Purpose | None = None


@dataclass(frozen=True)
class Current:
    """The open row's decision for one purpose."""

    granted: bool
    notice_version: str


# --- outcomes ---


@dataclass(frozen=True)
class Applied:
    states: list[ConsentState]
    changes: list[Change]


@dataclass(frozen=True)
class DuplicatePurpose:
    purpose: Purpose


@dataclass(frozen=True)
class NoticeOutdated:
    purpose: Purpose
    current_version: str


@dataclass(frozen=True)
class NoticeUnpublished:
    """No notice version is published for this purpose yet (a deploy step is missing)."""

    purpose: Purpose


@dataclass(frozen=True)
class DependencyMissing:
    purpose: Purpose
    requires: Purpose


@dataclass(frozen=True)
class SessionInactive:
    """The session or account stopped being active before the change could commit."""


@dataclass(frozen=True)
class Replayed:
    status: int
    body: dict[str, Any]


@dataclass(frozen=True)
class IdempotencyKeyReused:
    """The key was used for a different request."""


@dataclass(frozen=True)
class IdempotencyKeyExpired:
    """The key's replay window has passed; it is never re-executed."""


PlanError = DuplicatePurpose | NoticeOutdated | NoticeUnpublished | DependencyMissing
Decided = Applied | PlanError
ApplyOutcome = Decided | SessionInactive | Replayed | IdempotencyKeyReused | IdempotencyKeyExpired
# Turns a decided outcome into the HTTP reply (status, JSON body) to return and store.
Render = Callable[[Decided], tuple[int, dict[str, Any]]]


@dataclass(frozen=True)
class Idempotency:
    key: UUID
    request_sha256: bytes
    window: timedelta


# --- planning (pure) ---


def plan_changes(
    catalog: NoticeCatalog, current: dict[Purpose, Current], decisions: Sequence[Decision]
) -> list[Change] | PlanError:
    """Decide which rows to write. Re-sending the current state yields no change."""
    requested: dict[Purpose, bool] = {}
    for decision in decisions:
        if decision.purpose in requested:
            return DuplicatePurpose(decision.purpose)
        requested[decision.purpose] = decision.granted
        notice = catalog.current(decision.purpose)
        if notice is None:
            return NoticeUnpublished(decision.purpose)
        if decision.granted and decision.notice_version != notice.version:
            return NoticeOutdated(decision.purpose, notice.version)

    final: dict[Purpose, bool] = {p: c.granted for p, c in current.items()}
    final.update(requested)

    def effective(purpose: Purpose) -> bool:
        """Granted after this batch, with a notice that still counts."""
        if not final.get(purpose):
            return False
        if requested.get(purpose):
            return True  # granted now, on the current notice
        before = current.get(purpose)
        return before is not None and not catalog.reconsent_required(purpose, before.notice_version)

    cascaded: dict[Purpose, Purpose] = {}
    for purpose in PURPOSES:
        if requested.get(purpose):
            missing: Purpose | None = next(
                (a for a in ancestors(purpose) if not effective(a)), None
            )
            if missing is not None:
                return DependencyMissing(purpose, missing)
        elif final.get(purpose):
            # A parent switched off takes its granted dependents with it.
            gone: Purpose | None = next((a for a in ancestors(purpose) if not final.get(a)), None)
            if gone is not None:
                final[purpose] = False
                cascaded[purpose] = gone

    changes: list[Change] = []
    for purpose in PURPOSES:
        if purpose not in requested and purpose not in cascaded:
            continue
        granted = final[purpose]
        notice = catalog.current(purpose)
        before = current.get(purpose)
        if notice is None:  # only reachable for a cascaded purpose
            return NoticeUnpublished(purpose)
        if before is not None and before.granted == granted:
            if not granted or before.notice_version == notice.version:
                continue
        if granted:
            kind: Literal["granted", "declined", "withdrawn"] = "granted"
        elif before is not None and before.granted:
            kind = "withdrawn"
        else:
            kind = "declined"
        changes.append(Change(purpose, kind, notice.version, cascaded.get(purpose)))
    return changes


# --- database ---


def consent_lock_key(user_id: UUID) -> int:
    digest = hashlib.sha256(b"forma:consent:" + user_id.bytes).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def _open_rows(
    conn: AsyncConnection, user_id: UUID, purposes: Iterable[Purpose] | None = None
) -> dict[Purpose, RowMapping]:
    params: dict[str, Any] = {"uid": user_id}
    sql = (
        "SELECT purpose, granted, notice_version, source, granted_at FROM consent_records"
        " WHERE user_id = :uid AND withdrawn_at IS NULL"
    )
    if purposes is not None:
        sql += " AND purpose = ANY(:purposes)"
        params["purposes"] = list(purposes)
    rows = (await conn.execute(text(sql), params)).mappings().all()
    return {row["purpose"]: row for row in rows}


async def _latest_rows(conn: AsyncConnection, user_id: UUID) -> dict[Purpose, RowMapping]:
    """Each purpose's open row or, if it has none, its most recently closed row.

    A closed row without an open successor is a withdrawal recorded before 0004 (closing a
    row was how a withdrawal was stored). It is reported as withdrawn, never as never-asked,
    and it never grants permission (``require_consent`` reads open rows only).
    """
    rows = (
        (
            await conn.execute(
                text(
                    "SELECT DISTINCT ON (purpose)"
                    " purpose, granted, notice_version, source, granted_at, withdrawn_at"
                    " FROM consent_records WHERE user_id = :uid"
                    " ORDER BY purpose, withdrawn_at IS NULL DESC, withdrawn_at DESC,"
                    " granted_at DESC"
                ),
                {"uid": user_id},
            )
        )
        .mappings()
        .all()
    )
    return {row["purpose"]: row for row in rows}


def _states(catalog: NoticeCatalog, rows: dict[Purpose, RowMapping]) -> list[ConsentState]:
    states: list[ConsentState] = []
    for purpose in PURPOSES:
        notice = catalog.current(purpose)
        current_version = notice.version if notice else None
        row = rows.get(purpose)
        if row is None:
            states.append(ConsentState(purpose, None, None, current_version, None, None, False))
            continue
        if row["withdrawn_at"] is not None:
            # A legacy withdrawal: when it happened is recorded; its source and notice aren't.
            states.append(
                ConsentState(
                    purpose, False, None, current_version, row["withdrawn_at"], None, False
                )
            )
            continue
        granted = bool(row["granted"])
        states.append(
            ConsentState(
                purpose=purpose,
                granted=granted,
                notice_version=row["notice_version"],
                current_notice_version=current_version,
                decided_at=row["granted_at"],
                source=row["source"],
                reconsent_required=granted
                and catalog.reconsent_required(purpose, row["notice_version"]),
            )
        )
    return states


async def list_states(engine: AsyncEngine, user_id: UUID) -> list[ConsentState]:
    async with user_transaction(engine, user_id) as conn:
        return _states(await published_catalog(conn), await _latest_rows(conn, user_id))


async def _authorized(conn: AsyncConnection, user_id: UUID, session_id: UUID) -> bool:
    """Lock the account and the calling session for the rest of the transaction."""
    account = (
        await conn.execute(
            text("SELECT status FROM users WHERE id = :uid FOR SHARE"), {"uid": user_id}
        )
    ).scalar_one_or_none()
    if account != "active":
        return False
    # RLS shows forma_app only its own active sessions under FOR SHARE.
    session = (
        await conn.execute(
            text("SELECT status FROM auth_session_families WHERE id = :sid FOR SHARE"),
            {"sid": session_id},
        )
    ).scalar_one_or_none()
    return session == "active"


async def apply_decisions(
    engine: AsyncEngine,
    *,
    user_id: UUID,
    session_id: UUID,
    source: Source,
    decisions: Sequence[Decision],
    idempotency: Idempotency,
    render: Render,
) -> ApplyOutcome:
    """Apply a batch atomically: every decision is written, or none."""
    async with user_transaction(engine, user_id) as conn:
        return await apply_decisions_in(
            conn,
            user_id=user_id,
            session_id=session_id,
            source=source,
            decisions=decisions,
            idempotency=idempotency,
            render=render,
        )


async def apply_decisions_in(
    conn: AsyncConnection,
    *,
    user_id: UUID,
    session_id: UUID,
    source: Source,
    decisions: Sequence[Decision],
    idempotency: Idempotency,
    render: Render,
) -> ApplyOutcome:
    """``apply_decisions`` inside the caller's user transaction (see the module docstring)."""
    if not await _authorized(conn, user_id, session_id):
        return SessionInactive()
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": consent_lock_key(user_id)}
    )
    stored = (
        (
            await conn.execute(
                text(
                    "SELECT operation, request_sha256, response_status, response_body,"
                    " created_at FROM idempotency_records"
                    " WHERE user_id = :uid AND idempotency_key = :key"
                ),
                {"uid": user_id, "key": idempotency.key},
            )
        )
        .mappings()
        .first()
    )
    catalog = await published_catalog(conn)
    rows = await _latest_rows(conn, user_id)
    now: datetime = (await conn.execute(text("SELECT clock_timestamp()"))).scalar_one()

    if stored is not None:
        if stored["operation"] != OPERATION or bytes(stored["request_sha256"]) != (
            idempotency.request_sha256
        ):
            return IdempotencyKeyReused()
        if now - stored["created_at"] > idempotency.window:
            return IdempotencyKeyExpired()
        body = stored["response_body"]
        return Replayed(int(stored["response_status"]), _json_object(body))

    current: dict[Purpose, Current] = {
        p: Current(bool(r["granted"]) and r["withdrawn_at"] is None, str(r["notice_version"]))
        for p, r in rows.items()
    }
    planned = plan_changes(catalog, current, decisions)
    outcome: Decided
    if isinstance(planned, list):
        for change in planned:
            await _write(conn, user_id, source, change, now)
        outcome = Applied(_states(catalog, await _latest_rows(conn, user_id)), planned)
    else:
        outcome = planned

    status, reply = render(outcome)
    if status < 500:  # a server-side gap (e.g. unpublished notice) may be retried later
        await conn.execute(
            text(
                "INSERT INTO idempotency_records (user_id, idempotency_key, operation,"
                " request_sha256, response_status, response_body, created_at)"
                " VALUES (:uid, :key, :operation, :sha, :status, CAST(:body AS jsonb), :now)"
            ),
            {
                "uid": user_id,
                "key": idempotency.key,
                "operation": OPERATION,
                "sha": idempotency.request_sha256,
                "status": status,
                "body": _dumps(reply),
                "now": now,
            },
        )
    return outcome


def _dumps(value: dict[str, Any]) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def _json_object(value: Any) -> dict[str, Any]:
    loaded: Any = json.loads(value) if isinstance(value, str) else value
    if not isinstance(loaded, dict):
        raise ValueError("stored idempotent reply is not an object")
    return dict(loaded)  # pyright: ignore[reportUnknownArgumentType]


async def _write(
    conn: AsyncConnection, user_id: UUID, source: Source, change: Change, now: datetime
) -> None:
    # One timestamp, taken under the lock after reading state. If the database clock stepped
    # back behind the open row's decision, the change happens at that decision's time instead:
    # the close never predates the row, and the replacement starts exactly when it closes,
    # so each purpose's history stays one ordered chain.
    closed_at: datetime | None = (
        await conn.execute(
            text(
                "UPDATE consent_records SET withdrawn_at = GREATEST(:now, granted_at)"
                " WHERE user_id = :uid AND purpose = :purpose AND withdrawn_at IS NULL"
                " RETURNING withdrawn_at"
            ),
            {"uid": user_id, "purpose": change.purpose, "now": now},
        )
    ).scalar_one_or_none()
    if closed_at is not None:
        decided_at = closed_at
    else:
        # No open row; a legacy withdrawal may still be the latest entry in this history.
        last: datetime | None = (
            await conn.execute(
                text(
                    "SELECT max(GREATEST(granted_at, withdrawn_at)) FROM consent_records"
                    " WHERE user_id = :uid AND purpose = :purpose"
                ),
                {"uid": user_id, "purpose": change.purpose},
            )
        ).scalar_one()
        decided_at = now if last is None else max(now, last)
    record_id: UUID = (
        await conn.execute(
            text(
                "INSERT INTO consent_records"
                " (user_id, purpose, granted, notice_version, source, granted_at)"
                " VALUES (:uid, :purpose, :granted, :notice, :source, :now) RETURNING id"
            ),
            {
                "uid": user_id,
                "purpose": change.purpose,
                "granted": change.kind == "granted",
                "notice": change.notice_version,
                "source": source,
                "now": decided_at,
            },
        )
    ).scalar_one()
    event: audit.AuditEvent
    if change.kind == "granted":
        event = audit.events.ConsentGranted(
            purpose=change.purpose, notice_version=change.notice_version, source=source
        )
    elif change.kind == "declined":
        event = audit.events.ConsentDeclined(
            purpose=change.purpose, notice_version=change.notice_version, source=source
        )
    else:
        event = audit.events.ConsentWithdrawn(
            purpose=change.purpose,
            notice_version=change.notice_version,
            source=source,
            cascaded_from=change.cascaded_from,
        )
    await audit.record(
        conn,
        event,
        user_id=user_id,
        actor_type="user",
        entity_id=record_id,
        occurred_at=decided_at,
    )


async def require_consent(conn: AsyncConnection, user_id: UUID, *purposes: Purpose) -> bool:
    """The single exact-match consent check for features (no embeddings, no LLM).

    True only if every purpose, and every purpose it depends on, has a current grant on a
    published notice that still counts. Call it inside the transaction that does the
    protected write: it holds the user's consent lock shared until commit (module docstring).
    """
    await conn.execute(
        text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": consent_lock_key(user_id)}
    )
    needed: set[Purpose] = set(purposes)
    for purpose in purposes:
        needed.update(ancestors(purpose))
    catalog = await published_catalog(conn)
    rows = await _open_rows(conn, user_id, sorted(needed))
    for purpose in needed:
        row = rows.get(purpose)
        if row is None or not row["granted"]:
            return False
        if catalog.reconsent_required(purpose, row["notice_version"]):
            return False
    return True
