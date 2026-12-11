"""RFC 9457 problem+json error responses with stable ``type`` URIs (TRD §4.3)."""

import logging
from collections.abc import Iterator, Mapping
from http import HTTPStatus
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"
_TYPE_PREFIX = "urn:forma:problem:"
_STATUS_SLUGS: dict[int, str] = {
    400: "bad-request",
    401: "unauthenticated",
    403: "forbidden",
    404: "not-found",
    405: "method-not-allowed",
    409: "conflict",
    422: "validation-error",
    429: "rate-limited",
    500: "internal-error",
    503: "service-unavailable",
}

# Validation messages are ours, keyed by Pydantic's error ``type``. Pydantic's own
# ``msg`` is never returned: custom validators can put submitted values in it.
_VALIDATION_MESSAGES: dict[str, str] = {
    "missing": "Field required.",
    "extra_forbidden": "Field not allowed.",
    "json_invalid": "Body is not valid JSON.",
    "model_attributes_type": "Must be an object.",
    "dict_type": "Must be an object.",
    "list_type": "Must be a list.",
    "string_type": "Must be a string.",
    "int_type": "Must be an integer.",
    "int_parsing": "Must be an integer.",
    "float_type": "Must be a number.",
    "float_parsing": "Must be a number.",
    "bool_type": "Must be a boolean.",
    "bool_parsing": "Must be a boolean.",
    "uuid_type": "Must be a UUID.",
    "uuid_parsing": "Must be a UUID.",
    "datetime_type": "Must be a date-time.",
    "datetime_parsing": "Must be a date-time.",
    "date_type": "Must be a date.",
    "date_parsing": "Must be a date.",
    "enum": "Not an allowed value.",
    "literal_error": "Not an allowed value.",
    "string_too_short": "Too short.",
    "string_too_long": "Too long.",
    "too_short": "Too few items.",
    "too_long": "Too many items.",
    "greater_than": "Out of range.",
    "greater_than_equal": "Out of range.",
    "less_than": "Out of range.",
    "less_than_equal": "Out of range.",
    "string_pattern_mismatch": "Invalid format.",
}
_DEFAULT_VALIDATION_MESSAGE = "Invalid value."
_LOC_SOURCES = frozenset({"body", "query", "path", "header", "cookie"})
_REDACTED_LOC = "*"

logger = logging.getLogger("app.errors")


class ProblemError(Exception):
    """Raise from handlers to return a specific problem type."""

    def __init__(
        self,
        status: int,
        slug: str,
        detail: str | None = None,
        headers: Mapping[str, str] | None = None,
        extensions: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(slug)
        self.status = status
        self.slug = slug
        self.detail = detail
        self.headers = headers
        self.extensions = dict(extensions or {})


def problem_body(status: int, slug: str | None = None, detail: str | None = None) -> dict[str, Any]:
    """The request-independent part of a problem document (type, title, status, detail)."""
    slug = slug or _STATUS_SLUGS.get(status, "error")
    body: dict[str, Any] = {
        "type": _TYPE_PREFIX + slug,
        "title": HTTPStatus(status).phrase,
        "status": status,
    }
    if detail:
        body["detail"] = detail
    return body


def problem_response(
    status: int,
    slug: str | None = None,
    detail: str | None = None,
    request: Request | None = None,
    headers: Mapping[str, str] | None = None,
    **extensions: Any,
) -> JSONResponse:
    body = problem_body(status, slug, detail)
    if request is not None:
        body["instance"] = request.url.path
        request_id = getattr(request.state, "request_id", None)
        if request_id:
            body["request_id"] = request_id
    body.update(extensions)
    return JSONResponse(
        body, status_code=status, media_type=PROBLEM_JSON, headers=dict(headers or {})
    )


async def _problem_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ProblemError)
    return problem_response(
        exc.status, exc.slug, exc.detail, request, exc.headers, **exc.extensions
    )


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    # Keep Allow, WWW-Authenticate, Retry-After and similar headers.
    return problem_response(
        exc.status_code, detail=exc.detail, request=request, headers=exc.headers
    )


def _walk_schema_names(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        mapping = cast(dict[str, object], node)
        for key, value in mapping.items():
            if key == "properties" and isinstance(value, dict):
                yield from cast(dict[str, object], value)
            elif key == "parameters" and isinstance(value, list):
                for param in cast(list[object], value):
                    if isinstance(param, dict):
                        name = cast(dict[str, object], param).get("name")
                        if isinstance(name, str):
                            yield name
            yield from _walk_schema_names(cast(object, value))
    elif isinstance(node, list):
        for item in cast(list[object], node):
            yield from _walk_schema_names(item)


def declared_names(app: FastAPI) -> frozenset[str]:
    """Field and parameter names the API itself declares (from its OpenAPI schema)."""
    cached: frozenset[str] | None = getattr(app.state, "declared_names", None)
    if cached is None:
        cached = frozenset(_walk_schema_names(app.openapi()))
        app.state.declared_names = cached
    return cached


def safe_loc(loc: tuple[Any, ...], allowed: frozenset[str]) -> list[str | int]:
    """Keep list indexes and names we declared; redact anything a client supplied
    (for example, keys of a free-form dict or tagged-union discriminators)."""
    safe: list[str | int] = []
    for index, part in enumerate(loc):
        if isinstance(part, int) and not isinstance(part, bool):
            safe.append(part)
        elif index == 0 and part in _LOC_SOURCES:
            safe.append(str(part))
        elif isinstance(part, str) and part in allowed:
            safe.append(part)
        else:
            safe.append(_REDACTED_LOC)
    return safe


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    allowed = declared_names(request.app)
    errors: list[dict[str, Any]] = []
    for err in exc.errors():
        error_type = str(err.get("type", ""))
        known = error_type in _VALIDATION_MESSAGES
        errors.append(
            {
                "loc": safe_loc(tuple(err.get("loc", ())), allowed),
                "type": error_type if known else "invalid_value",
                "msg": _VALIDATION_MESSAGES[error_type] if known else _DEFAULT_VALIDATION_MESSAGE,
            }
        )
    return problem_response(422, request=request, errors=errors)


async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        "unhandled exception",
        exc_info=exc,
        extra={"request_id": getattr(request.state, "request_id", None)},
    )
    return problem_response(500, request=request)


def install_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ProblemError, _problem_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unhandled_error)
