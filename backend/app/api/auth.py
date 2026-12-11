"""Auth endpoints (TRD ADR-007, SECURITY §3/§4).

Order of checks on the unauthenticated endpoints: Idempotency-Key, the explicit 18+
refusal (sign-in only, before anything else touches the database), the per-IP rate
limit, token verification, then the per-account/per-family rate limit. Tokens are never
logged; error bodies never say *why* a token was rejected.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated, Literal
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, field_validator
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.problems import ProblemError
from app.auth import service
from app.auth.apple import AppleKeysUnavailable
from app.auth.rate_limit import client_ip
from app.auth.runtime import AuthRuntime, auth_runtime
from app.auth.tokens import InvalidToken
from app.settings import RateLimit

router = APIRouter(prefix="/v1/auth", tags=["auth"])

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_BEARER_CHALLENGE = {"WWW-Authenticate": 'Bearer error="invalid_token"'}
_TIMEZONES = frozenset(available_timezones())

IdempotencyKeyHeader = Annotated[str | None, Header(alias="Idempotency-Key")]


class AppleSignInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identity_token: StrictStr = Field(min_length=1, max_length=8192)
    nonce: StrictStr = Field(min_length=16, max_length=256)
    install_id: uuid.UUID
    # Required (true) to create an account; false is always refused (FR-ONB-003).
    adult_declared: StrictBool | None = None
    locale: StrictStr | None = Field(default=None, pattern=r"^[a-z]{2,3}(-[A-Z]{2})?$")
    timezone: StrictStr | None = Field(default=None, max_length=64)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str | None) -> str | None:
        if value is not None and value not in _TIMEZONES:
            raise ValueError("unknown timezone")
        return value


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: StrictStr = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    install_id: uuid.UUID


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
    refresh_token: str
    refresh_expires_in: int


class SessionResponse(BaseModel):
    user_id: uuid.UUID
    session_id: uuid.UUID


@dataclass(frozen=True)
class AuthenticatedSession:
    user_id: uuid.UUID
    session_id: uuid.UUID


def _engine(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.engine
    return engine


def _idempotency_key(value: str | None) -> uuid.UUID:
    try:
        return uuid.UUID(value or "")
    except ValueError:
        raise ProblemError(
            400, "idempotency-key-required", "Send a UUID Idempotency-Key header."
        ) from None


async def _limit(
    request: Request, rt: AuthRuntime, scope: str, value: str | bytes, rule: RateLimit
) -> None:
    retry_after = await rt.limiter.hit(_engine(request), scope, value, rule, rt.clock())
    if retry_after is not None:
        raise ProblemError(
            429, "rate-limited", "Too many requests.", headers={"Retry-After": str(retry_after)}
        )


def _issue(
    response: Response, rt: AuthRuntime, outcome: service.Issued | service.Replayed
) -> TokenResponse:
    response.headers.update(_NO_STORE)
    now = rt.clock()
    # From the stored expiry: a replayed token keeps its original deadline.
    remaining = int((outcome.refresh_expires_at - now).total_seconds())
    return TokenResponse(
        access_token=rt.access.issue(outcome.user_id, outcome.family_id, now),
        expires_in=rt.settings.access_token_ttl_s,
        refresh_token=outcome.refresh_token,
        refresh_expires_in=max(remaining, 0),
    )


@router.post("/apple", response_model=TokenResponse)
async def sign_in_with_apple(
    body: AppleSignInRequest,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKeyHeader = None,
) -> TokenResponse:
    key = _idempotency_key(idempotency_key)
    if body.adult_declared is False:
        raise ProblemError(403, "adult-declaration-required", "Forma is for adults (18+).")
    rt = auth_runtime(request)
    limits = rt.settings.auth_rate_limits
    await _limit(request, rt, "apple:ip", _client_ip(request, rt), limits.ip)
    try:
        identity = await rt.apple.verify(body.identity_token, body.nonce, rt.clock())
    except InvalidToken:
        raise ProblemError(401, "invalid-identity-token", "Sign in again.") from None
    except AppleKeysUnavailable:
        raise ProblemError(503, "identity-provider-unavailable", "Try again shortly.") from None
    await _limit(request, rt, "apple:sub", identity.subject, limits.apple_sub)

    outcome = await service.sign_in(
        _engine(request),
        rt.policy,
        apple_sub=identity.subject,
        install_id=body.install_id,
        idempotency_key=key,
        adult_declared=body.adult_declared,
        locale=body.locale,
        timezone=body.timezone,
        now=rt.clock(),
    )
    # The transaction has committed; only now map the outcome to a response.
    match outcome:
        case service.Issued() | service.Replayed():
            return _issue(response, rt, outcome)
        case service.AdultDeclarationRequired():
            raise ProblemError(403, "adult-declaration-required", "Forma is for adults (18+).")
        case service.AccountInactive():
            raise ProblemError(403, "account-inactive", "This account is not active.")
        case service.Reused():
            raise ProblemError(401, "invalid-identity-token", "Sign in again.")


@router.post("/refresh", response_model=TokenResponse)
async def refresh_tokens(
    body: RefreshRequest,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKeyHeader = None,
) -> TokenResponse:
    key = _idempotency_key(idempotency_key)
    rt = auth_runtime(request)
    limits = rt.settings.auth_rate_limits
    engine = _engine(request)
    await _limit(request, rt, "refresh:ip", _client_ip(request, rt), limits.ip)
    family_id = await service.family_for_token(engine, body.refresh_token)
    if family_id is not None:
        await _limit(request, rt, "refresh:family", family_id.bytes, limits.refresh_family)

    outcome = await service.refresh(
        engine,
        rt.policy,
        refresh_token=body.refresh_token,
        install_id=body.install_id,
        idempotency_key=key,
        now=rt.clock(),
    )
    # Committed (including any reuse revocation and its audit row) before we answer.
    match outcome:
        case service.Issued() | service.Replayed():
            return _issue(response, rt, outcome)
        case service.Reused() | service.Invalid() | service.AccountInactive():
            raise ProblemError(401, "invalid-refresh-token", "Sign in again.")


def _client_ip(request: Request, rt: AuthRuntime) -> str:
    return client_ip(request, rt.settings.trusted_proxy_hops)


def _bearer_token(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ProblemError(401, "unauthenticated", "Bearer token required.", _BEARER_CHALLENGE)
    return token.strip()


async def _authenticate(request: Request, check: service.SessionCheck) -> AuthenticatedSession:
    rt = auth_runtime(request)
    try:
        claims = rt.access.verify(_bearer_token(request), rt.clock())
    except InvalidToken:
        raise ProblemError(401, "invalid-token", "Sign in again.", _BEARER_CHALLENGE) from None
    if not await service.session_is_valid(
        _engine(request), claims.user_id, claims.session_id, check
    ):
        raise ProblemError(401, "invalid-token", "Sign in again.", _BEARER_CHALLENGE)
    return AuthenticatedSession(user_id=claims.user_id, session_id=claims.session_id)


async def current_session(request: Request) -> AuthenticatedSession:
    """The authenticated user for every protected endpoint (AGENTS.md rule 3)."""
    return await _authenticate(request, "active")


async def _logout_session(request: Request) -> AuthenticatedSession:
    return await _authenticate(request, "logout")


async def _revoke_all_session(request: Request) -> AuthenticatedSession:
    return await _authenticate(request, "revoke_all")


CurrentSession = Annotated[AuthenticatedSession, Depends(current_session)]


@router.get("/session", response_model=SessionResponse)
async def get_session(session: CurrentSession) -> SessionResponse:
    return SessionResponse(user_id=session.user_id, session_id=session.session_id)


@router.post("/logout", status_code=204)
async def logout(
    request: Request, session: Annotated[AuthenticatedSession, Depends(_logout_session)]
) -> Response:
    rt = auth_runtime(request)
    outcome = await service.logout(
        _engine(request), session.user_id, session.session_id, rt.clock()
    )
    match outcome:
        case service.Revoked() | service.AlreadyRevoked():
            return Response(status_code=204)
        case service.SessionInactive():
            # The account stopped being active after the request's session check.
            raise ProblemError(401, "invalid-token", "Sign in again.", _BEARER_CHALLENGE)


@router.post("/revoke-all", status_code=204)
async def revoke_all(
    request: Request, session: Annotated[AuthenticatedSession, Depends(_revoke_all_session)]
) -> Response:
    rt = auth_runtime(request)
    outcome = await service.revoke_all(
        _engine(request), session.user_id, session.session_id, rt.clock()
    )
    match outcome:
        case service.Revoked() | service.AlreadyRevoked():
            return Response(status_code=204)
        case service.SessionInactive():
            # Revoked (other than by revoke-all) after the request's session check.
            raise ProblemError(401, "invalid-token", "Sign in again.", _BEARER_CHALLENGE)
