"""Auth rate limits: fixed-window counters in the shared Postgres database (D-011).

One atomic upsert per hit, so every API instance sees the same count without Redis.
Buckets are HMACs of scope and key: raw IPs and Apple ``sub`` values are never stored.
"""

import hashlib
import hmac
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.requests import Request

from app.db import auth_transaction
from app.settings import RateLimit


class RateLimiter:
    def __init__(self, key: bytes) -> None:
        self._key = key

    def bucket(self, scope: str, value: str | bytes) -> bytes:
        raw = value.encode("utf-8") if isinstance(value, str) else value
        return hmac.new(self._key, scope.encode() + b"\x00" + raw, hashlib.sha256).digest()

    async def hit(
        self,
        engine: AsyncEngine,
        scope: str,
        value: str | bytes,
        rule: RateLimit,
        now: datetime,
    ) -> int | None:
        """Count one request. Returns seconds until the window resets if over the limit.

        Runs in its own committed transaction, so a rejected request still counts.
        """
        epoch = int(now.timestamp())
        start = epoch - epoch % rule.window_s
        window_start = datetime.fromtimestamp(start, UTC)
        bucket = self.bucket(scope, value)
        async with auth_transaction(engine) as conn:
            hits = (
                await conn.execute(
                    text(
                        "INSERT INTO auth_rate_limits (bucket, window_start, hits)"
                        " VALUES (:bucket, :window_start, 1)"
                        " ON CONFLICT (bucket, window_start)"
                        " DO UPDATE SET hits = auth_rate_limits.hits + 1 RETURNING hits"
                    ),
                    {"bucket": bucket, "window_start": window_start},
                )
            ).scalar_one()
            # Opportunistic cleanup of this bucket's finished windows (PK-indexed).
            await conn.execute(
                text("DELETE FROM auth_rate_limits WHERE bucket = :bucket AND window_start < :ws"),
                {"bucket": bucket, "ws": window_start},
            )
        if int(hits) > rule.limit:
            return max(1, start + rule.window_s - epoch)
        return None


def client_ip(request: Request, trusted_proxy_hops: int) -> str:
    """The socket peer, unless we sit behind ``trusted_proxy_hops`` proxies that each
    append to X-Forwarded-For; entries left of those are client-controlled."""
    peer = request.client.host if request.client else "unknown"
    if trusted_proxy_hops == 0:
        return peer
    forwarded = [
        part.strip()
        for header in request.headers.getlist("x-forwarded-for")
        for part in header.split(",")
        if part.strip()
    ]
    if len(forwarded) >= trusted_proxy_hops:
        return forwarded[-trusted_proxy_hops]
    return forwarded[0] if forwarded else peer
