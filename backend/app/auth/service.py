"""Session state changes: sign-in, refresh rotation, reuse detection, logout, revoke-all.

Locking (one strategy): every state change first locks the session-family row(s) with
``SELECT … FOR UPDATE``; revoke-all locks a user's families in ``id`` order. Token rows
change only while their family is locked, so racing refreshes, reuse and revocation
serialize per family without deadlocks.

These functions never raise for an auth outcome. They return one, and the transaction
commits, so a reuse revocation and its audit row are durable before the caller sends
401 (plan R1). Refresh tokens are re-derivable (``derive_refresh_token``), which makes
lost-response retries safe with hash-only storage (D-012).
"""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app import audit
from app.auth.tokens import derive_refresh_token, idempotency_key_hash, token_hash
from app.db import auth_transaction, user_transaction

FAMILY_ENTITY = "auth_session_family"
_SYSTEM_ACTOR = "auth"


@dataclass(frozen=True)
class Issued:
    user_id: UUID
    family_id: UUID
    refresh_token: str
    refresh_expires_at: datetime
    new_user: bool = False


@dataclass(frozen=True)
class Replayed:
    """A retry of a request whose response was lost: same refresh token, no state change.
    ``refresh_expires_at`` is the stored expiry, not a fresh lifetime."""

    user_id: UUID
    family_id: UUID
    refresh_token: str
    refresh_expires_at: datetime


@dataclass(frozen=True)
class Reused:
    """An already-used token presented outside the retry contract: family revoked."""


@dataclass(frozen=True)
class Invalid:
    pass


@dataclass(frozen=True)
class AccountInactive:
    pass


@dataclass(frozen=True)
class AdultDeclarationRequired:
    pass


@dataclass(frozen=True)
class Revoked:
    sessions: int


@dataclass(frozen=True)
class AlreadyRevoked:
    """A retry: logout's session was already revoked, or revoke-all's caller was revoked
    by revoke-all. No-op."""


@dataclass(frozen=True)
class SessionInactive:
    """The caller's session is no longer active (and not because of revoke-all)."""


SignInOutcome = Issued | Replayed | Reused | AccountInactive | AdultDeclarationRequired
RefreshOutcome = Issued | Replayed | Reused | Invalid | AccountInactive
RevokeAllOutcome = Revoked | AlreadyRevoked | SessionInactive
LogoutOutcome = Revoked | AlreadyRevoked | SessionInactive


@dataclass(frozen=True)
class SessionPolicy:
    refresh_key: bytes
    refresh_ttl: timedelta
    replay_window: timedelta


async def _first(conn: AsyncConnection, sql: str, **params: Any) -> RowMapping | None:
    return (await conn.execute(text(sql), params)).mappings().first()


def _uuid(value: Any) -> UUID:
    return value if type(value) is UUID else UUID(str(value))


def _advisory_key(*parts: bytes) -> int:
    digest = hashlib.sha256(b"forma:signin:" + b"".join(parts)).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def _insert_token(
    conn: AsyncConnection,
    policy: SessionPolicy,
    *,
    family_id: UUID,
    user_id: UUID,
    generation: int,
    idempotency_key: UUID,
    now: datetime,
) -> str:
    token = derive_refresh_token(policy.refresh_key, family_id, generation, idempotency_key)
    await conn.execute(
        text(
            "INSERT INTO auth_refresh_tokens (family_id, user_id, generation, token_hash,"
            " idempotency_key_hash, issued_at, expires_at)"
            " VALUES (:fid, :uid, :gen, :th, :kh, :now, :exp)"
        ),
        {
            "fid": family_id,
            "uid": user_id,
            "gen": generation,
            "th": token_hash(token),
            "kh": idempotency_key_hash(idempotency_key),
            "now": now,
            "exp": now + policy.refresh_ttl,
        },
    )
    return token


def _replayable(
    policy: SessionPolicy,
    family_id: UUID,
    generation: int,
    idempotency_key: UUID,
    stored: RowMapping,
    now: datetime,
) -> str | None:
    """The stored token, re-derived, if it can be handed out again: unexpired, and the
    derivation reproduces the stored hash. A different hash means it was issued under an
    earlier refresh key; returning the re-derived value would be a 200 with a dead token."""
    if stored["expires_at"] <= now:
        return None
    token = derive_refresh_token(policy.refresh_key, family_id, generation, idempotency_key)
    if not hmac.compare_digest(token_hash(token), bytes(stored["token_hash"])):
        return None
    return token


async def _revoke_for_reuse(
    conn: AsyncConnection, *, family_id: UUID, user_id: UUID, now: datetime, presented: int
) -> Reused:
    await conn.execute(
        text(
            "UPDATE auth_session_families SET status = 'revoked', revoked_at = :now,"
            " revoked_reason = 'reuse_detected' WHERE id = :fid AND status = 'active'"
        ),
        {"fid": family_id, "now": now},
    )
    await audit.record(
        conn,
        action="auth.refresh_reuse_detected",
        actor_type="system",
        actor_id=_SYSTEM_ACTOR,
        user_id=user_id,
        entity_type=FAMILY_ENTITY,
        entity_id=str(family_id),
        metadata={"generation_presented": presented},
    )
    return Reused()


async def sign_in(
    engine: AsyncEngine,
    policy: SessionPolicy,
    *,
    apple_sub: str,
    install_id: UUID,
    idempotency_key: UUID,
    adult_declared: bool | None,
    locale: str | None,
    timezone: str | None,
    now: datetime,
) -> SignInOutcome:
    if adult_declared is False:  # R7: before any lookup, new or existing account
        return AdultDeclarationRequired()
    async with auth_transaction(engine) as conn:
        user = await _first(
            conn, "SELECT id, status FROM users WHERE apple_sub = :sub", sub=apple_sub
        )
        new_user = False
        if user is None:
            if adult_declared is not True:
                return AdultDeclarationRequired()
            columns = {"apple_sub": apple_sub, "adult_declared_at": now}
            if locale is not None:
                columns["locale"] = locale
            if timezone is not None:
                columns["timezone"] = timezone
            names = ", ".join(columns)  # fixed identifiers above, never client input
            values = ", ".join(f":{name}" for name in columns)
            user = await _first(
                conn,
                f"INSERT INTO users ({names}) VALUES ({values})"
                " ON CONFLICT (apple_sub) DO NOTHING RETURNING id, status",
                **columns,
            )
            if user is None:  # lost a concurrent sign-up race for the same account
                user = await _first(
                    conn, "SELECT id, status FROM users WHERE apple_sub = :sub", sub=apple_sub
                )
                assert user is not None
            else:
                new_user = True
                await audit.record(
                    conn,
                    action="auth.user_created",
                    actor_type="system",
                    actor_id=_SYSTEM_ACTOR,
                    user_id=_uuid(user["id"]),
                )
        user_id = _uuid(user["id"])
        if user["status"] != "active":
            return AccountInactive()

        # Serialize sign-ins for this account and device, so concurrent retries with the
        # same Idempotency-Key cannot both create a family.
        await conn.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": _advisory_key(user_id.bytes, install_id.bytes)},
        )
        prior = await _first(
            conn,
            "SELECT f.id FROM auth_session_families f"
            " JOIN auth_refresh_tokens t ON t.family_id = f.id AND t.generation = 0"
            " WHERE f.user_id = :uid AND f.install_id = :install"
            " AND t.idempotency_key_hash = :kh AND t.issued_at > :since"
            " ORDER BY t.issued_at DESC LIMIT 1",
            uid=user_id,
            install=install_id,
            kh=idempotency_key_hash(idempotency_key),
            since=now - policy.replay_window,
        )
        if prior is not None:
            family_id = _uuid(prior["id"])
            # forma_auth can lock only active families; a revoked one comes back as None.
            family = await _first(
                conn,
                "SELECT current_generation FROM auth_session_families WHERE id = :fid FOR UPDATE",
                fid=family_id,
            )
            if family is None:
                return Reused()  # already revoked: nothing left to change or audit
            first = await _first(
                conn,
                "SELECT token_hash, expires_at, rotated_at FROM auth_refresh_tokens"
                " WHERE family_id = :fid AND generation = 0",
                fid=family_id,
            )
            if (
                first is None
                or family["current_generation"] != 0
                or first["rotated_at"] is not None
            ):
                # The session this request created has been used since: not a retry.
                return await _revoke_for_reuse(
                    conn, family_id=family_id, user_id=user_id, now=now, presented=0
                )
            replay = _replayable(policy, family_id, 0, idempotency_key, first, now)
            if replay is not None:
                return Replayed(
                    user_id=user_id,
                    family_id=family_id,
                    refresh_token=replay,
                    refresh_expires_at=first["expires_at"],
                )
            # Unused but not reproducible (expired, or issued under an earlier refresh
            # key): the Apple token was just verified, so this is a fresh sign-in.

        family_id = uuid4()
        await conn.execute(
            text(
                "INSERT INTO auth_session_families (id, user_id, install_id, created_at)"
                " VALUES (:fid, :uid, :install, :now)"
            ),
            {"fid": family_id, "uid": user_id, "install": install_id, "now": now},
        )
        token = await _insert_token(
            conn,
            policy,
            family_id=family_id,
            user_id=user_id,
            generation=0,
            idempotency_key=idempotency_key,
            now=now,
        )
        await audit.record(
            conn,
            action="auth.signed_in",
            actor_type="user",
            actor_id=str(user_id),
            user_id=user_id,
            entity_type=FAMILY_ENTITY,
            entity_id=str(family_id),
            metadata={"new_user": new_user},
        )
        return Issued(
            user_id=user_id,
            family_id=family_id,
            refresh_token=token,
            refresh_expires_at=now + policy.refresh_ttl,
            new_user=new_user,
        )


async def family_for_token(engine: AsyncEngine, refresh_token: str) -> UUID | None:
    """Read-only lookup used to key the per-family rate limit."""
    async with auth_transaction(engine) as conn:
        row = await _first(
            conn,
            "SELECT family_id FROM auth_refresh_tokens WHERE token_hash = :th",
            th=token_hash(refresh_token),
        )
    return None if row is None else _uuid(row["family_id"])


async def refresh(
    engine: AsyncEngine,
    policy: SessionPolicy,
    *,
    refresh_token: str,
    install_id: UUID,
    idempotency_key: UUID,
    now: datetime,
) -> RefreshOutcome:
    presented_hash = token_hash(refresh_token)
    async with auth_transaction(engine) as conn:
        found = await _first(
            conn,
            "SELECT family_id FROM auth_refresh_tokens WHERE token_hash = :th",
            th=presented_hash,
        )
        if found is None:
            return Invalid()
        family_id = _uuid(found["family_id"])
        # forma_auth can lock only active families: a revoked one comes back as None.
        family = await _first(
            conn,
            "SELECT user_id, install_id, status, current_generation"
            " FROM auth_session_families WHERE id = :fid FOR UPDATE",
            fid=family_id,
        )
        # Re-read under the family lock: a racing request may have rotated it.
        presented = await _first(
            conn,
            "SELECT generation, expires_at, rotated_at FROM auth_refresh_tokens"
            " WHERE token_hash = :th",
            th=presented_hash,
        )
        if family is None or presented is None:
            return Invalid()
        user_id = _uuid(family["user_id"])
        if _uuid(family["install_id"]) != install_id or family["status"] != "active":
            return Invalid()
        account = await _first(conn, "SELECT status FROM users WHERE id = :uid", uid=user_id)
        if account is None or account["status"] != "active":
            return AccountInactive()

        generation = int(presented["generation"])
        current = int(family["current_generation"])
        if generation == current:
            # The current token: rotate it, unless it has expired. Expiry applies only
            # here; a rotated predecessor is judged by the retry contract below.
            if presented["rotated_at"] is not None or presented["expires_at"] <= now:
                return Invalid()
            token = await _insert_token(
                conn,
                policy,
                family_id=family_id,
                user_id=user_id,
                generation=current + 1,
                idempotency_key=idempotency_key,
                now=now,
            )
            await conn.execute(
                text(
                    # Instances' clocks differ slightly: never record a rotation before
                    # the issue time another instance stored (CHECK rotated_at >= issued_at).
                    "UPDATE auth_refresh_tokens SET rotated_at = GREATEST(:now, issued_at)"
                    " WHERE family_id = :fid AND generation = :gen"
                ),
                {"now": now, "fid": family_id, "gen": current},
            )
            await conn.execute(
                text("UPDATE auth_session_families SET current_generation = :gen WHERE id = :fid"),
                {"gen": current + 1, "fid": family_id},
            )
            return Issued(
                user_id=user_id,
                family_id=family_id,
                refresh_token=token,
                refresh_expires_at=now + policy.refresh_ttl,
            )

        if generation == current - 1:
            successor = await _first(
                conn,
                "SELECT token_hash, idempotency_key_hash, issued_at, expires_at, rotated_at"
                " FROM auth_refresh_tokens WHERE family_id = :fid AND generation = :gen",
                fid=family_id,
                gen=current,
            )
            if (
                successor is not None
                and successor["rotated_at"] is None
                and now - successor["issued_at"] <= policy.replay_window
                and hmac.compare_digest(
                    bytes(successor["idempotency_key_hash"]),
                    idempotency_key_hash(idempotency_key),
                )
            ):
                # The original client retrying (it knows the key), whatever the
                # predecessor's own expiry.
                replay = _replayable(policy, family_id, current, idempotency_key, successor, now)
                if replay is not None:
                    return Replayed(
                        user_id=user_id,
                        family_id=family_id,
                        refresh_token=replay,
                        refresh_expires_at=successor["expires_at"],
                    )
                if successor["expires_at"] > now:
                    # Issued under an earlier refresh key: cannot be reproduced. Fail
                    # closed without revoking (this is the legitimate client).
                    return Invalid()

        # Any other presentation of a rotated token, expired or not, is reuse.
        return await _revoke_for_reuse(
            conn, family_id=family_id, user_id=user_id, now=now, presented=generation
        )


SessionCheck = Literal["active", "logout", "revoke_all"]


async def session_is_valid(
    engine: AsyncEngine, user_id: UUID, session_id: UUID, check: SessionCheck = "active"
) -> bool:
    """Access tokens are only as good as their session (plan R2).

    ``active``: the family is active and the account is active.
    ``logout``: the family exists for this user (revoking again is a no-op).
    ``revoke_all``: active, or already revoked by revoke-all (a retry).
    """
    async with auth_transaction(engine) as conn:
        row = await _first(
            conn,
            "SELECT f.status, f.revoked_reason, u.status AS account_status"
            " FROM auth_session_families f JOIN users u ON u.id = f.user_id"
            " WHERE f.id = :sid AND f.user_id = :uid",
            sid=session_id,
            uid=user_id,
        )
    # The account must be active for every authenticated request, including logout and
    # revoke-all: this is checked before the retry exceptions below.
    if row is None or row["account_status"] != "active":
        return False
    if check == "logout":
        return True
    if check == "revoke_all":
        return row["status"] == "active" or row["revoked_reason"] == "revoke_all"
    return row["status"] == "active"


async def _account_is_active(conn: AsyncConnection, user_id: UUID) -> bool:
    """As forma_app (own row only). FOR SHARE holds off a concurrent status change."""
    account = await _first(conn, "SELECT status FROM users WHERE id = :uid FOR SHARE", uid=user_id)
    return account is not None and account["status"] == "active"


async def logout(
    engine: AsyncEngine, user_id: UUID, session_id: UUID, now: datetime
) -> LogoutOutcome:
    """Revoke one session as forma_app. Already revoked: a no-op retry."""
    async with user_transaction(engine, user_id) as conn:
        if not await _account_is_active(conn, user_id):
            return SessionInactive()
        locked = await _first(
            conn,
            "SELECT id FROM auth_session_families WHERE id = :sid AND status = 'active' FOR UPDATE",
            sid=session_id,
        )
        if locked is None:
            return AlreadyRevoked()
        await conn.execute(
            text(
                "UPDATE auth_session_families SET status = 'revoked', revoked_at = :now,"
                " revoked_reason = 'logout' WHERE id = :sid"
            ),
            {"sid": session_id, "now": now},
        )
        await audit.record(
            conn,
            action="auth.logout",
            actor_type="user",
            actor_id=str(user_id),
            user_id=user_id,
            entity_type=FAMILY_ENTITY,
            entity_id=str(session_id),
        )
        return Revoked(sessions=1)


async def revoke_all(
    engine: AsyncEngine, user_id: UUID, session_id: UUID, now: datetime
) -> RevokeAllOutcome:
    """Revoke every active session of the user as forma_app, locking in ``id`` order.

    Authorization is decided here, under the locks, not only by the request's earlier
    session check: the calling session must still be active. If revoke-all already
    revoked it, this is a retry and does nothing, so sessions created since survive.
    The account itself must be active, as for every authenticated request.
    """
    async with user_transaction(engine, user_id) as conn:
        if not await _account_is_active(conn, user_id):
            return SessionInactive()
        rows = (
            await conn.execute(
                text(
                    "SELECT id FROM auth_session_families WHERE status = 'active'"
                    " ORDER BY id FOR UPDATE"
                )
            )
        ).all()
        ids = [_uuid(row[0]) for row in rows]
        if session_id not in ids:
            caller = await _first(
                conn,
                "SELECT revoked_reason FROM auth_session_families WHERE id = :sid",
                sid=session_id,
            )
            if caller is not None and caller["revoked_reason"] == "revoke_all":
                return AlreadyRevoked()
            return SessionInactive()
        await conn.execute(
            text(
                "UPDATE auth_session_families SET status = 'revoked', revoked_at = :now,"
                " revoked_reason = 'revoke_all' WHERE id = ANY(:ids)"
            ),
            {"ids": ids, "now": now},
        )
        await audit.record(
            conn,
            action="auth.revoke_all",
            actor_type="user",
            actor_id=str(user_id),
            user_id=user_id,
            metadata={"sessions_revoked": len(ids)},
        )
        return Revoked(sessions=len(ids))
