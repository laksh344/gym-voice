"""API skeleton behaviour that needs no database: health, problem+json, log hygiene."""

import io
import json
import logging
import os
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr, field_validator

from app.api.problems import PROBLEM_JSON
from app.log_config import JsonFormatter
from app.main import create_app
from app.settings import Settings

# Nothing listens on port 1, so readiness must fail fast.
ROOT = Path(__file__).resolve().parents[3]
UNREACHABLE_DB = "postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none"
SYNTHETIC_SECRET = "synthetic-health-note-do-not-log"


class _Body(BaseModel):
    weight_kg: float


class _Validated(BaseModel):
    note: str

    @field_validator("note")
    @classmethod
    def reject(cls, value: str) -> str:
        # A careless validator that puts the submitted value in its message.
        raise ValueError(f"cannot accept {value}")


def _app() -> FastAPI:
    app = create_app(
        Settings(
            env="test",
            database_url=SecretStr(UNREACHABLE_DB),
            db_connect_timeout_s=0.5,
            _env_file=None,  # pyright: ignore[reportCallIssue]
        )
    )

    @app.post("/test/echo")
    async def echo(body: _Body) -> dict[str, float]:  # pyright: ignore[reportUnusedFunction]
        return {"weight_kg": body.weight_kg}

    @app.post("/test/scores")
    async def scores(body: dict[str, int]) -> int:  # pyright: ignore[reportUnusedFunction]
        return len(body)

    @app.post("/test/validated")
    async def validated(body: _Validated) -> str:  # pyright: ignore[reportUnusedFunction]
        return body.note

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
    assert body["errors"][0]["msg"] == "Must be a number."
    assert SYNTHETIC_SECRET not in response.text


def test_validation_error_redacts_client_supplied_dict_keys(client: TestClient) -> None:
    response = client.post("/test/scores", json={SYNTHETIC_SECRET: "not-an-int"})
    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == ["body", "*"]
    assert SYNTHETIC_SECRET not in response.text


def test_validation_error_never_returns_validator_messages(client: TestClient) -> None:
    response = client.post("/test/validated", json={"note": SYNTHETIC_SECRET})
    assert response.status_code == 422
    error = response.json()["errors"][0]
    assert error["loc"] == ["body", "note"]
    assert error["msg"] == "Invalid value."
    assert error["type"] == "invalid_value"
    assert SYNTHETIC_SECRET not in response.text


def test_http_exception_headers_are_preserved(client: TestClient) -> None:
    response = client.post("/health")
    assert response.status_code == 405
    assert response.headers["content-type"] == PROBLEM_JSON
    assert response.headers["allow"] == "GET"
    assert response.json()["type"] == "urn:forma:problem:method-not-allowed"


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


def test_client_request_id_is_never_used(client: TestClient, captured_logs: io.StringIO) -> None:
    # Charset-valid but sensitive: must not reach logs or be echoed back.
    response = client.get("/health", headers={"x-request-id": SYNTHETIC_SECRET})
    assert response.headers["x-request-id"] != SYNTHETIC_SECRET
    assert str(uuid.UUID(response.headers["x-request-id"])) == response.headers["x-request-id"]
    assert SYNTHETIC_SECRET not in captured_logs.getvalue()


# ------------------------------------------------------------------ settings


def _clear_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("FORMA_"):
            monkeypatch.delenv(name)


def test_settings_build_database_url_from_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("FORMA_DB_PORT=65432\nFORMA_DB_NAME=other\n", encoding="utf-8")
    settings = Settings()
    assert settings.resolved_database_url().endswith("@127.0.0.1:65432/other")
    assert settings.resolved_test_admin_url().endswith("@127.0.0.1:65432/postgres")


def test_runtime_url_uses_api_login_role_and_migrations_use_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "FORMA_DB_USER=owner\nFORMA_DB_PASSWORD=ownerpw\n"
        "FORMA_DB_APP_USER=api\nFORMA_DB_APP_PASSWORD=apipw\n",
        encoding="utf-8",
    )
    settings = Settings()
    assert settings.resolved_database_url() == "postgresql+asyncpg://api:apipw@127.0.0.1:5432/forma"
    assert (
        settings.resolved_migration_url()
        == "postgresql+asyncpg://owner:ownerpw@127.0.0.1:5432/forma"
    )
    assert (
        settings.resolved_test_admin_url()
        == "postgresql+asyncpg://owner:ownerpw@127.0.0.1:5432/postgres"
    )
    monkeypatch.setenv("FORMA_MIGRATION_DATABASE_URL", "postgresql+asyncpg://m:p@db.invalid/x")
    assert Settings().resolved_migration_url() == "postgresql+asyncpg://m:p@db.invalid/x"
    assert Settings().resolved_database_url().startswith("postgresql+asyncpg://api:")


def test_shell_environment_overrides_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("FORMA_DB_PORT=65432\n", encoding="utf-8")
    monkeypatch.setenv("FORMA_DB_PORT", "55555")
    assert ":55555/" in Settings().resolved_database_url()
    monkeypatch.setenv("FORMA_DATABASE_URL", "postgresql+asyncpg://u:p@db.example.invalid/x")
    assert Settings().resolved_database_url() == "postgresql+asyncpg://u:p@db.example.invalid/x"


def test_make_does_not_inject_database_settings() -> None:
    """Make must leave DB settings to .env/shell so compose and Python agree."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORMA_")}
    probe = (
        "probe: ; @printf '%s|%s|%s' "
        '"$$FORMA_DATABASE_URL" "$$FORMA_TEST_ADMIN_URL" "$$FORMA_DB_PORT"'
    )
    result = subprocess.run(
        ["make", "--no-print-directory", "--eval", probe, "probe"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == "||"
