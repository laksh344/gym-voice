"""Shared fixtures: a synthetic Sign in with Apple provider and auth key material.

Everything here is generated per test session; no real Apple keys, accounts or tokens.
"""

import base64
import secrets
import time
import uuid
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr

from app.auth.apple import APPLE_ISSUER, StaticAppleKeys, nonce_digest

APPLE_AUDIENCE = "app.forma.synthetic"
APPLE_KID = "synthetic-kid-1"


class SyntheticApple:
    """Issues Apple-shaped identity tokens signed by a throwaway RSA key."""

    def __init__(self) -> None:
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.keys = StaticAppleKeys({APPLE_KID: self.private_key.public_key()})

    def token(
        self,
        sub: str,
        raw_nonce: str,
        /,
        *,
        now: float | None = None,
        drop: tuple[str, ...] = (),
        headers: dict[str, Any] | None = None,
        **overrides: Any,
    ) -> str:
        issued = int(now if now is not None else time.time())
        claims: dict[str, Any] = {
            "iss": APPLE_ISSUER,
            "aud": APPLE_AUDIENCE,
            "sub": sub,
            "iat": issued,
            "exp": issued + 600,
            "nonce": nonce_digest(raw_nonce),
        }
        claims.update(overrides)
        for name in drop:
            claims.pop(name, None)
        return jwt.encode(
            claims,
            self.private_key,
            algorithm="RS256",
            headers={"kid": APPLE_KID, **(headers or {})},
        )


@pytest.fixture(scope="session")
def apple() -> SyntheticApple:
    return SyntheticApple()


def new_nonce() -> str:
    return secrets.token_urlsafe(24)


def new_sub() -> str:
    return f"synthetic.{uuid.uuid4().hex}"


@pytest.fixture
def auth_key_settings() -> dict[str, Any]:
    """Explicit auth keys (as deployed environments must provide)."""
    pem = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    master = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    return {
        "jwt_private_key": SecretStr(pem.decode()),
        "refresh_token_key": SecretStr(master),
        "apple_audiences": (APPLE_AUDIENCE,),
    }


@pytest.fixture(scope="session")
def nonce_factory() -> Any:
    return new_nonce


@pytest.fixture(scope="session")
def sub_factory() -> Any:
    return new_sub
