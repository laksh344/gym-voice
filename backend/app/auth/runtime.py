"""Per-app auth wiring: keys, codecs, verifier, limiter and clock, on ``app.state.auth``."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

from starlette.requests import Request

from app.auth.apple import AppleIdentityVerifier, AppleKeySource
from app.auth.rate_limit import RateLimiter
from app.auth.service import SessionPolicy
from app.auth.tokens import AccessTokenCodec, AuthKeys
from app.settings import Settings

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class AuthRuntime:
    settings: Settings
    keys: AuthKeys
    access: AccessTokenCodec
    apple: AppleIdentityVerifier
    limiter: RateLimiter
    policy: SessionPolicy
    clock: Clock


def build_auth_runtime(
    settings: Settings, keys: AuthKeys, apple_keys: AppleKeySource, clock: Clock
) -> AuthRuntime:
    return AuthRuntime(
        settings=settings,
        keys=keys,
        access=AccessTokenCodec(
            keys,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            ttl_s=settings.access_token_ttl_s,
        ),
        apple=AppleIdentityVerifier(apple_keys, settings.apple_audiences),
        limiter=RateLimiter(keys.rate_limit_key),
        policy=SessionPolicy(
            refresh_key=keys.refresh_key,
            refresh_ttl=timedelta(seconds=settings.refresh_token_ttl_s),
            replay_window=timedelta(seconds=settings.idempotency_window_s),
        ),
        clock=clock,
    )


def auth_runtime(request: Request) -> AuthRuntime:
    return cast(AuthRuntime, request.app.state.auth)
