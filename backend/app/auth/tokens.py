"""Backend access tokens (EdDSA JWT) and HMAC-derived refresh tokens (D-012).

Nothing here touches the database or the network. Time comes from the caller so the
same clock drives issuing, verifying and the database rows.
"""

import base64
import hashlib
import hmac
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from app.settings import EPHEMERAL_KEY_ENVS, Settings

logger = logging.getLogger("app.auth")

ACCESS_ALGORITHM = "EdDSA"
ACCESS_REQUIRED_CLAIMS = ("iss", "aud", "sub", "sid", "exp", "iat", "jti")
_MIN_REFRESH_KEY_BYTES = 32


class InvalidToken(Exception):
    """Any token that must be rejected. Carries no detail, so nothing leaks to clients."""


class AuthKeyError(RuntimeError):
    """Auth keys are missing or malformed where they are required."""


@dataclass(frozen=True)
class AuthKeys:
    signing_key: Ed25519PrivateKey
    master_key: bytes

    @property
    def verify_key(self) -> Ed25519PublicKey:
        return self.signing_key.public_key()

    def subkey(self, label: str) -> bytes:
        """Independent keys per purpose, derived from the one configured secret."""
        return hmac.new(self.master_key, b"forma:" + label.encode(), hashlib.sha256).digest()

    @property
    def refresh_key(self) -> bytes:
        return self.subkey("refresh-token")

    @property
    def rate_limit_key(self) -> bytes:
        return self.subkey("rate-limit")


def _decode_b64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def load_auth_keys(settings: Settings) -> AuthKeys:
    """Keys from settings; generated per process only in local/test/ci."""
    ephemeral_ok = settings.env in EPHEMERAL_KEY_ENVS
    generated: list[str] = []

    if settings.jwt_private_key is not None:
        try:
            loaded = serialization.load_pem_private_key(
                settings.jwt_private_key.get_secret_value().encode(), password=None
            )
        except ValueError:
            raise AuthKeyError("FORMA_JWT_PRIVATE_KEY is not a PEM private key") from None
        if not isinstance(loaded, Ed25519PrivateKey):
            raise AuthKeyError("FORMA_JWT_PRIVATE_KEY must be an Ed25519 key")
        signing_key = loaded
    elif ephemeral_ok:
        signing_key = Ed25519PrivateKey.generate()
        generated.append("jwt_private_key")
    else:
        raise AuthKeyError("FORMA_JWT_PRIVATE_KEY is required in this environment")

    if settings.refresh_token_key is not None:
        try:
            master_key = _decode_b64url(settings.refresh_token_key.get_secret_value())
        except ValueError:
            raise AuthKeyError("FORMA_REFRESH_TOKEN_KEY is not base64url") from None
        if len(master_key) < _MIN_REFRESH_KEY_BYTES:
            raise AuthKeyError("FORMA_REFRESH_TOKEN_KEY must be at least 32 bytes")
    elif ephemeral_ok:
        master_key = secrets.token_bytes(_MIN_REFRESH_KEY_BYTES)
        generated.append("refresh_token_key")
    else:
        raise AuthKeyError("FORMA_REFRESH_TOKEN_KEY is required in this environment")

    if generated:
        # Tokens will not survive a restart or work across processes.
        logger.warning("generated ephemeral auth keys", extra={"event": "auth.ephemeral_keys"})
    return AuthKeys(signing_key=signing_key, master_key=master_key)


def check_times(claims: dict[str, Any], now: datetime, leeway_s: int) -> None:
    """``exp``/``iat`` must be integers; not expired; not issued in the future."""
    exp, iat = claims.get("exp"), claims.get("iat")
    if type(exp) is not int or type(iat) is not int:
        raise InvalidToken
    now_ts = now.timestamp()
    if exp <= now_ts - leeway_s or iat > now_ts + leeway_s:
        raise InvalidToken


def _uuid_claim(value: object) -> uuid.UUID:
    if not isinstance(value, str):
        raise InvalidToken
    try:
        return uuid.UUID(value)
    except ValueError:
        raise InvalidToken from None


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID


class AccessTokenCodec:
    def __init__(
        self, keys: AuthKeys, *, issuer: str, audience: str, ttl_s: int, leeway_s: int = 30
    ) -> None:
        self._keys = keys
        self._issuer = issuer
        self._audience = audience
        self.ttl_s = ttl_s
        self._leeway_s = leeway_s

    def issue(self, user_id: uuid.UUID, session_id: uuid.UUID, now: datetime) -> str:
        iat = int(now.timestamp())
        payload: dict[str, Any] = {
            "iss": self._issuer,
            "aud": self._audience,
            "sub": str(user_id),
            "sid": str(session_id),
            "iat": iat,
            "exp": iat + self.ttl_s,
            "jti": uuid.uuid4().hex,
        }
        return jwt.encode(payload, self._keys.signing_key, algorithm=ACCESS_ALGORITHM)

    def verify(self, token: str, now: datetime) -> AccessClaims:
        try:
            claims = jwt.decode(
                token,
                self._keys.verify_key,
                algorithms=[ACCESS_ALGORITHM],
                audience=self._audience,
                issuer=self._issuer,
                options={
                    "require": list(ACCESS_REQUIRED_CLAIMS),
                    # Checked below against the injected clock, with type checks.
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                },
            )
        except jwt.PyJWTError:
            raise InvalidToken from None
        check_times(claims, now, self._leeway_s)
        jti = claims.get("jti")
        if not isinstance(jti, str) or not jti:
            raise InvalidToken
        return AccessClaims(
            user_id=_uuid_claim(claims.get("sub")), session_id=_uuid_claim(claims.get("sid"))
        )


def derive_refresh_token(
    refresh_key: bytes, family_id: uuid.UUID, generation: int, idempotency_key: uuid.UUID
) -> str:
    """Deterministic for (family, generation, Idempotency-Key): a retried request gets the
    same token back while the database stores only its hash (D-012)."""
    message = family_id.bytes + generation.to_bytes(4, "big") + idempotency_key.bytes
    digest = hmac.new(refresh_key, message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def idempotency_key_hash(key: uuid.UUID) -> bytes:
    return hashlib.sha256(key.bytes).digest()
