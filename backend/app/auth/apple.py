"""Sign in with Apple identity-token verification.

The client generates a random nonce, sends ``sha256(nonce)`` (hex) to Apple, and sends
the raw nonce to us; Apple echoes the hash in the token's ``nonce`` claim.
"""

import asyncio
import hashlib
import hmac
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import httpx
import jwt

from app.auth.tokens import InvalidToken, check_times

APPLE_ISSUER = "https://appleid.apple.com"
APPLE_ALGORITHM = "RS256"
APPLE_REQUIRED_CLAIMS = ("iss", "aud", "sub", "exp", "iat", "nonce")
_MAX_SUB_LENGTH = 255


class AppleKeysUnavailable(Exception):
    """Apple's key set could not be fetched (a 503, not the client's fault)."""


class AppleKeySource(Protocol):
    async def get_key(self, kid: str) -> Any | None:
        """Public key for ``kid``, or None if Apple does not publish it."""
        ...


class StaticAppleKeys:
    """Fixed keys: tests and local runs with a synthetic identity provider."""

    def __init__(self, keys: Mapping[str, Any]) -> None:
        self._keys = dict(keys)

    async def get_key(self, kid: str) -> Any | None:
        return self._keys.get(kid)


class JwksAppleKeys:
    """Apple's JWKS, cached for ``ttl_s`` and re-fetched once on an unknown ``kid``,
    never more often than every ``min_refetch_s``."""

    def __init__(
        self,
        url: str,
        client: httpx.AsyncClient,
        *,
        ttl_s: float = 3600,
        min_refetch_s: float = 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = url
        self._client = client
        self._ttl_s = ttl_s
        self._min_refetch_s = min_refetch_s
        self._clock = clock
        self._keys: dict[str, Any] | None = None
        self._fetched_at = 0.0
        self._attempted_at: float | None = None
        self._lock = asyncio.Lock()

    async def get_key(self, kid: str) -> Any | None:
        async with self._lock:
            now = self._clock()
            stale = self._keys is None or now - self._fetched_at >= self._ttl_s
            unknown = self._keys is not None and kid not in self._keys
            may_fetch = (
                self._attempted_at is None or now - self._attempted_at >= self._min_refetch_s
            )
            if (stale or unknown) and may_fetch:
                await self._fetch(now)
            if self._keys is None:
                raise AppleKeysUnavailable
            return self._keys.get(kid)

    async def _fetch(self, now: float) -> None:
        self._attempted_at = now
        try:
            response = await self._client.get(self._url, timeout=5.0)
            response.raise_for_status()
            key_set = jwt.PyJWKSet.from_dict(response.json())
        except (httpx.HTTPError, ValueError, jwt.PyJWTError):
            return  # keep any cached keys; callers see AppleKeysUnavailable if none
        self._keys = {k.key_id: k.key for k in key_set.keys if k.key_id and k.key_type == "RSA"}
        self._fetched_at = now


@dataclass(frozen=True)
class AppleIdentity:
    subject: str


def nonce_digest(raw_nonce: str) -> str:
    return hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest()


class AppleIdentityVerifier:
    def __init__(
        self, keys: AppleKeySource, audiences: Sequence[str], *, leeway_s: int = 60
    ) -> None:
        self._keys = keys
        self._audiences = list(audiences)
        self._leeway_s = leeway_s

    async def verify(self, identity_token: str, raw_nonce: str, now: datetime) -> AppleIdentity:
        if not self._audiences:
            raise InvalidToken  # not configured: accept nobody
        try:
            header = jwt.get_unverified_header(identity_token)
        except jwt.PyJWTError:
            raise InvalidToken from None
        kid = header.get("kid")
        if header.get("alg") != APPLE_ALGORITHM or not isinstance(kid, str) or not kid:
            raise InvalidToken
        key = await self._keys.get_key(kid)
        if key is None:
            raise InvalidToken
        try:
            claims = jwt.decode(
                identity_token,
                key,
                algorithms=[APPLE_ALGORITHM],
                audience=self._audiences,
                issuer=APPLE_ISSUER,
                options={
                    "require": list(APPLE_REQUIRED_CLAIMS),
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
        except jwt.PyJWTError:
            raise InvalidToken from None
        check_times(claims, now, self._leeway_s)
        subject, nonce = claims.get("sub"), claims.get("nonce")
        if not isinstance(subject, str) or not subject or len(subject) > _MAX_SUB_LENGTH:
            raise InvalidToken
        if not isinstance(nonce, str) or not hmac.compare_digest(
            nonce.encode(), nonce_digest(raw_nonce).encode()
        ):
            raise InvalidToken
        return AppleIdentity(subject=subject)
