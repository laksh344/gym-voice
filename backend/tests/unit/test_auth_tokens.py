"""Token, key and request-shape tests that need no database (plan R7, R8; D-012)."""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.requests import Request

from app.auth.apple import (
    APPLE_REQUIRED_CLAIMS,
    AppleIdentityVerifier,
    AppleKeysUnavailable,
    JwksAppleKeys,
)
from app.auth.rate_limit import client_ip
from app.auth.tokens import (
    ACCESS_REQUIRED_CLAIMS,
    AccessTokenCodec,
    AuthKeyError,
    AuthKeys,
    InvalidToken,
    derive_refresh_token,
    load_auth_keys,
)
from app.main import create_app
from app.settings import Settings

pytestmark = pytest.mark.anyio

USER = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
SESSION = uuid.UUID("00000000-0000-4000-8000-0000000005e5")
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
ISS, AUD = "urn:forma:api", "urn:forma:app"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def keys() -> AuthKeys:
    return AuthKeys(signing_key=Ed25519PrivateKey.generate(), master_key=b"k" * 32)


@pytest.fixture
def codec(keys: AuthKeys) -> AccessTokenCodec:
    return AccessTokenCodec(keys, issuer=ISS, audience=AUD, ttl_s=900)


def _claims(**overrides: Any) -> dict[str, Any]:
    iat = int(NOW.timestamp())
    claims: dict[str, Any] = {
        "iss": ISS,
        "aud": AUD,
        "sub": str(USER),
        "sid": str(SESSION),
        "iat": iat,
        "exp": iat + 900,
        "jti": "abc",
    }
    claims.update(overrides)
    return claims


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _signed(keys: AuthKeys, claims: dict[str, Any]) -> str:
    return jwt.encode(claims, keys.signing_key, algorithm="EdDSA")


# --- backend access tokens (R8) ---


def test_access_token_round_trip(codec: AccessTokenCodec) -> None:
    token = codec.issue(USER, SESSION, NOW)
    claims = codec.verify(token, NOW + timedelta(minutes=14))
    assert (claims.user_id, claims.session_id) == (USER, SESSION)


@pytest.mark.parametrize("claim", ACCESS_REQUIRED_CLAIMS)
def test_access_token_missing_claim_is_rejected(
    keys: AuthKeys, codec: AccessTokenCodec, claim: str
) -> None:
    claims = _claims()
    del claims[claim]
    with pytest.raises(InvalidToken):
        codec.verify(_signed(keys, claims), NOW)


@pytest.mark.parametrize(
    "overrides",
    [
        {"sub": 123},
        {"sub": "not-a-uuid"},
        {"sid": "not-a-uuid"},
        {"sid": 5},
        {"exp": "9999999999"},
        {"exp": float(int(NOW.timestamp()) + 900)},
        {"iat": "1"},
        {"iat": True},
        {"jti": 7},
        {"jti": ""},
        {"aud": "urn:forma:other"},
        {"iss": "urn:forma:other"},
    ],
    ids=lambda o: "-".join(f"{k}={v!r}" for k, v in o.items()),
)
def test_access_token_wrong_type_or_value_is_rejected(
    keys: AuthKeys, codec: AccessTokenCodec, overrides: dict[str, Any]
) -> None:
    with pytest.raises(InvalidToken):
        codec.verify(_signed(keys, _claims(**overrides)), NOW)


def test_access_token_expiry_and_future_iat(keys: AuthKeys, codec: AccessTokenCodec) -> None:
    token = codec.issue(USER, SESSION, NOW)
    with pytest.raises(InvalidToken):
        codec.verify(token, NOW + timedelta(minutes=16))
    with pytest.raises(InvalidToken):
        codec.verify(token, NOW - timedelta(minutes=5))


def test_access_token_from_another_key_is_rejected(codec: AccessTokenCodec) -> None:
    other = AuthKeys(signing_key=Ed25519PrivateKey.generate(), master_key=b"k" * 32)
    with pytest.raises(InvalidToken):
        codec.verify(_signed(other, _claims()), NOW)


def test_alg_none_and_hs256_key_confusion_are_rejected(
    keys: AuthKeys, codec: AccessTokenCodec
) -> None:
    payload = _b64(json.dumps(_claims()).encode())
    none_header = _b64(b'{"alg":"none","typ":"JWT"}')
    unsigned = f"{none_header}.{payload}."
    with pytest.raises(InvalidToken):
        codec.verify(unsigned, NOW)
    # HS256 "signed" with the public key bytes as the HMAC secret.
    public_pem = keys.verify_key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    head = _b64(b'{"alg":"HS256","typ":"JWT"}')
    signature = hmac.new(public_pem, f"{head}.{payload}".encode(), hashlib.sha256).digest()
    with pytest.raises(InvalidToken):
        codec.verify(f"{head}.{payload}.{_b64(signature)}", NOW)


# --- Sign in with Apple identity tokens (R8) ---


def _verifier(apple: Any, audiences: tuple[str, ...] = ("app.forma.synthetic",)) -> Any:
    return AppleIdentityVerifier(apple.keys, audiences)


async def test_apple_token_round_trip(apple: Any) -> None:
    token = apple.token("synthetic.sub", "raw-nonce-0123456789")
    identity = await _verifier(apple).verify(token, "raw-nonce-0123456789", datetime.now(UTC))
    assert identity.subject == "synthetic.sub"


@pytest.mark.parametrize("claim", APPLE_REQUIRED_CLAIMS)
async def test_apple_token_missing_claim_is_rejected(apple: Any, claim: str) -> None:
    token = apple.token("synthetic.sub", "raw-nonce-0123456789", drop=(claim,))
    with pytest.raises(InvalidToken):
        await _verifier(apple).verify(token, "raw-nonce-0123456789", datetime.now(UTC))


@pytest.mark.parametrize(
    "overrides",
    [
        {"sub": 42},
        {"sub": ""},
        {"nonce": 42},
        {"exp": "soon"},
        {"iat": 1.5},
        {"iss": "https://appleid.example.invalid"},
        {"aud": "com.other.app"},
    ],
    ids=lambda o: "-".join(f"{k}={v!r}" for k, v in o.items()),
)
async def test_apple_token_wrong_type_or_value_is_rejected(
    apple: Any, overrides: dict[str, Any]
) -> None:
    token = apple.token("synthetic.sub", "raw-nonce-0123456789", **overrides)
    with pytest.raises(InvalidToken):
        await _verifier(apple).verify(token, "raw-nonce-0123456789", datetime.now(UTC))


async def test_apple_token_nonce_must_match_client_nonce(apple: Any) -> None:
    token = apple.token("synthetic.sub", "raw-nonce-0123456789")
    with pytest.raises(InvalidToken):
        await _verifier(apple).verify(token, "another-nonce-012345", datetime.now(UTC))


async def test_apple_token_expired_unknown_kid_or_unconfigured_is_rejected(apple: Any) -> None:
    now = datetime.now(UTC)
    old = apple.token("s", "raw-nonce-0123456789", now=now.timestamp() - 3600)
    with pytest.raises(InvalidToken):
        await _verifier(apple).verify(old, "raw-nonce-0123456789", now)
    unknown = apple.token("s", "raw-nonce-0123456789", headers={"kid": "nope"})
    with pytest.raises(InvalidToken):
        await _verifier(apple).verify(unknown, "raw-nonce-0123456789", now)
    good = apple.token("s", "raw-nonce-0123456789")
    with pytest.raises(InvalidToken):
        await _verifier(apple, audiences=()).verify(good, "raw-nonce-0123456789", now)


async def test_apple_token_must_be_rs256(apple: Any) -> None:
    claims = {"iss": "https://appleid.apple.com", "aud": "app.forma.synthetic", "sub": "s"}
    hs = jwt.encode(claims, "secret-secret-secret-secret-32by", algorithm="HS256")
    with pytest.raises(InvalidToken):
        await _verifier(apple).verify(hs, "raw-nonce-0123456789", datetime.now(UTC))


# --- Apple JWKS cache ---


def _jwks(*kids: str) -> dict[str, Any]:
    keys: list[dict[str, Any]] = []
    for kid in kids:
        public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(public))
        keys.append({**jwk, "kid": kid, "alg": "RS256", "use": "sig"})
    return {"keys": keys}


async def test_jwks_is_cached_and_refetched_once_per_gap_for_unknown_kid() -> None:
    calls: list[int] = []
    document = _jwks("k1")

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json=document)

    now = [0.0]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = JwksAppleKeys(
            "https://keys.invalid/jwks", client, ttl_s=3600, min_refetch_s=60, clock=lambda: now[0]
        )
        assert await source.get_key("k1") is not None
        assert await source.get_key("k1") is not None
        assert len(calls) == 1  # cached
        assert await source.get_key("k2") is None
        assert len(calls) == 1  # within the minimum gap: no refetch
        now[0] = 61
        document = _jwks("k1", "k2")
        assert await source.get_key("k2") is not None
        assert len(calls) == 2  # refetched once for the unknown kid
        now[0] = 61 + 3600
        await source.get_key("k1")
        assert len(calls) == 3  # TTL expiry


async def test_jwks_unavailable_without_cached_keys() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        source = JwksAppleKeys("https://keys.invalid/jwks", client)
        with pytest.raises(AppleKeysUnavailable):
            await source.get_key("k1")


# --- refresh token derivation (D-012) ---


def test_refresh_token_is_deterministic_per_family_generation_and_key() -> None:
    family, key = uuid.uuid4(), uuid.uuid4()
    token = derive_refresh_token(b"r" * 32, family, 3, key)
    assert token == derive_refresh_token(b"r" * 32, family, 3, key)
    assert len(token) == 43
    variants = {
        derive_refresh_token(b"s" * 32, family, 3, key),
        derive_refresh_token(b"r" * 32, uuid.uuid4(), 3, key),
        derive_refresh_token(b"r" * 32, family, 4, key),
        derive_refresh_token(b"r" * 32, family, 3, uuid.uuid4()),
    }
    assert token not in variants and len(variants) == 4


# --- key loading ---


def test_keys_are_required_outside_local_test_ci(auth_key_settings: dict[str, Any]) -> None:
    for env in ("staging", "production"):
        with pytest.raises(AuthKeyError):
            load_auth_keys(Settings(_env_file=None, env=env))
        with pytest.raises(AuthKeyError):
            create_app(Settings(_env_file=None, env=env))
        load_auth_keys(Settings(_env_file=None, env=env, **auth_key_settings))


def test_keys_are_validated(auth_key_settings: dict[str, Any]) -> None:
    short = Settings(
        _env_file=None,
        env="production",
        **{**auth_key_settings, "refresh_token_key": SecretStr("c2hvcnQ")},
    )
    with pytest.raises(AuthKeyError):
        load_auth_keys(short)
    rsa_pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    wrong_type = Settings(
        _env_file=None,
        env="production",
        **{**auth_key_settings, "jwt_private_key": SecretStr(rsa_pem.decode())},
    )
    with pytest.raises(AuthKeyError):
        load_auth_keys(wrong_type)


def test_local_generates_ephemeral_keys_with_a_warning(capsys: pytest.CaptureFixture[str]) -> None:
    create_app(Settings(_env_file=None, env="local"))
    assert '"event":"auth.ephemeral_keys"' in capsys.readouterr().out


# --- client IP ---


def _request(peer: str, forwarded: list[str]) -> Request:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


@pytest.mark.parametrize(
    ("hops", "forwarded", "expected"),
    [
        (0, ["203.0.113.9"], "10.0.0.1"),  # untrusted header ignored
        (1, ["198.51.100.1, 203.0.113.9"], "203.0.113.9"),  # leftmost entries are spoofable
        (2, ["198.51.100.1, 203.0.113.9, 10.0.0.7"], "203.0.113.9"),
        (1, ["198.51.100.1", "203.0.113.9"], "203.0.113.9"),  # repeated headers
        (1, [], "10.0.0.1"),
    ],
)
def test_client_ip_trusts_only_configured_proxy_hops(
    hops: int, forwarded: list[str], expected: str
) -> None:
    assert client_ip(_request("10.0.0.1", forwarded), hops) == expected


# --- request handling that must not touch the database ---


@pytest.fixture
def offline_client(auth_key_settings: dict[str, Any], apple: Any) -> Any:
    """An app whose database is unreachable: any DB access would surface as a 500."""
    settings = Settings(
        _env_file=None,
        env="test",
        database_url=SecretStr("postgresql+asyncpg://nobody:x@127.0.0.1:1/none"),
        db_connect_timeout_s=0.5,
        **auth_key_settings,
    )
    with TestClient(
        create_app(settings, apple_keys=apple.keys), raise_server_exceptions=False
    ) as client:
        yield client


def _sign_in_body(apple: Any, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "identity_token": apple.token("synthetic.sub", "raw-nonce-0123456789"),
        "nonce": "raw-nonce-0123456789",
        "install_id": str(uuid.uuid4()),
    }
    body.update(overrides)
    return body


def test_idempotency_key_is_required(offline_client: Any, apple: Any) -> None:
    for headers in ({}, {"Idempotency-Key": "not-a-uuid"}):
        response = offline_client.post("/v1/auth/apple", json=_sign_in_body(apple), headers=headers)
        assert response.status_code == 400
        assert response.json()["type"] == "urn:forma:problem:idempotency-key-required"
        response = offline_client.post(
            "/v1/auth/refresh",
            json={"refresh_token": "a" * 43, "install_id": str(uuid.uuid4())},
            headers=headers,
        )
        assert response.status_code == 400


def test_explicit_under_18_is_refused_before_any_lookup(offline_client: Any, apple: Any) -> None:
    """R7: refused without touching the database (which is unreachable here)."""
    response = offline_client.post(
        "/v1/auth/apple",
        json=_sign_in_body(apple, adult_declared=False),
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert response.status_code == 403
    assert response.json()["type"] == "urn:forma:problem:adult-declaration-required"
    assert "access_token" not in response.text


@pytest.mark.parametrize(
    "overrides",
    [
        {"extra": "x"},
        {"adult_declared": "true"},
        {"install_id": "device-1"},
        {"locale": "english"},
        {"timezone": "Mars/Olympus"},
        {"nonce": "short"},
    ],
)
def test_sign_in_body_is_validated(
    offline_client: Any, apple: Any, overrides: dict[str, Any]
) -> None:
    response = offline_client.post(
        "/v1/auth/apple",
        json=_sign_in_body(apple, **overrides),
        headers={"Idempotency-Key": str(uuid.uuid4())},
    )
    assert response.status_code == 422
    assert "Mars" not in response.text and "device-1" not in response.text


def test_protected_endpoints_need_a_bearer_token(offline_client: Any) -> None:
    for method, path in (
        ("GET", "/v1/auth/session"),
        ("POST", "/v1/auth/logout"),
        ("POST", "/v1/auth/revoke-all"),
    ):
        response = offline_client.request(method, path)
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Bearer")
        response = offline_client.request(method, path, headers={"Authorization": "Bearer junk"})
        assert response.status_code == 401
        assert response.json()["type"] == "urn:forma:problem:invalid-token"
