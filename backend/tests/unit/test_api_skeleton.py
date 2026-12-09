"""API skeleton behaviour that needs no database: health, problem+json, log hygiene."""

import io
import json
import logging
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr

from app.api.problems import PROBLEM_JSON
from app.log_config import JsonFormatter
from app.main import create_app
from app.settings import Settings

# Nothing listens on port 1, so readiness must fail fast.
UNREACHABLE_DB = "postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none"
SYNTHETIC_SECRET = "synthetic-health-note-do-not-log"


class _Body(BaseModel):
    weight_kg: float


def _app() -> FastAPI:
    app = create_app(
        Settings(env="test", database_url=SecretStr(UNREACHABLE_DB), db_connect_timeout_s=0.5)
    )

    @app.post("/test/echo")
    async def echo(body: _Body) -> dict[str, float]:  # pyright: ignore[reportUnusedFunction]
        return {"weight_kg": body.weight_kg}

    @app.get("/test/boom")
    async def boom() -> None:  # pyright: ignore[reportUnusedFunction]
        raise RuntimeError(SYNTHETIC_SECRET)

    return app


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(_app(), raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def captured_logs() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield stream
    finally:
        root.removeHandler(handler)


def test_liveness_does_not_need_database(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"]


def test_readiness_reports_unreachable_database_as_problem(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["type"] == "urn:forma:problem:database-unavailable"
    assert body["status"] == 503
    assert body["instance"] == "/health/ready"
    assert body["request_id"] == response.headers["x-request-id"]


def test_not_found_is_problem_json(client: TestClient) -> None:
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.json()["type"] == "urn:forma:problem:not-found"


def test_validation_error_never_echoes_input(client: TestClient) -> None:
    response = client.post("/test/echo", json={"weight_kg": SYNTHETIC_SECRET})
    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert body["type"] == "urn:forma:problem:validation-error"
    assert body["errors"][0]["loc"] == ["body", "weight_kg"]
    assert SYNTHETIC_SECRET not in response.text


def test_unhandled_error_hides_details(client: TestClient, captured_logs: io.StringIO) -> None:
    response = client.get("/test/boom")
    assert response.status_code == 500
    assert response.json()["type"] == "urn:forma:problem:internal-error"
    assert SYNTHETIC_SECRET not in response.text
    assert SYNTHETIC_SECRET not in captured_logs.getvalue()
    assert '"error_type":"RuntimeError"' in captured_logs.getvalue()


def test_access_log_has_route_template_not_raw_input(
    client: TestClient, captured_logs: io.StringIO
) -> None:
    client.get("/health?note=" + SYNTHETIC_SECRET, headers={"authorization": "Bearer x"})
    lines = [json.loads(line) for line in captured_logs.getvalue().splitlines()]
    access = [line for line in lines if line["logger"] == "app.access"]
    assert access[-1]["route"] == "/health"
    assert access[-1]["status"] == 200
    assert SYNTHETIC_SECRET not in captured_logs.getvalue()
    assert "Bearer" not in captured_logs.getvalue()


def test_formatter_drops_fields_outside_allowlist() -> None:
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "msg", None, None)
    record.__dict__.update({"email": "someone@example.invalid", "route": "/x"})
    payload = json.loads(JsonFormatter().format(record))
    assert payload["route"] == "/x"
    assert "email" not in payload


def test_untrusted_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/health", headers={"x-request-id": "bad id\nwith newline"})
    assert response.headers["x-request-id"] != "bad id\nwith newline"
