"""Bootstrap tests for T01: health endpoints, log redaction, fail-closed settings, and egress."""

from __future__ import annotations

import logging
import socket
from pathlib import Path
from typing import Any, Protocol

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from detour.api.app import create_app
from detour.config import Settings
from detour.observability.logging import REDACTED, RedactingLogFilter, get_logger, redact_text

REPO_ROOT = Path(__file__).resolve().parents[2]


class LogCapture(Protocol):
    """Protocol matching the `log_capture` fixture in `conftest.py`."""

    @property
    def raw(self) -> str: ...

    def records(self) -> list[dict[str, Any]]: ...


def _valid_prod_kwargs() -> dict[str, Any]:
    return {
        "_env_file": None,
        "environment": "production",
        "database_url": SecretStr(
            "postgresql+psycopg://app_user:real-strong-pw@db.prod.internal:5432/detour"
        ),
        "supabase_url": "https://proj123.supabase.co",
        "supabase_anon_key": SecretStr("sb-prod-anon-real-value-987654"),
        "rabbitmq_url": SecretStr("amqps://detour_prod:real-mq-pw@mq.prod.internal:5671/detour"),
        "cors_allowed_origins": ["https://app.detour.travel"],
    }


def test_live_health_and_secret_redaction(client: TestClient, log_capture: LogCapture) -> None:
    """Live health returns 200 with a request ID and redacts secrets without hiding metrics."""
    synthetic_token = "super-secret-bearer-token-998877"
    synthetic_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig1234567890"
    logger = get_logger("detour.test")

    response = client.get(
        "/health/live",
        headers={"Authorization": f"Bearer {synthetic_token}"},
    )

    assert response.status_code == 200
    request_id = response.headers.get("X-Request-Id")
    assert request_id is not None and len(request_id) > 0

    body = response.json()
    assert body["data"]["status"] == "ok"
    assert body["meta"]["requestId"] == request_id
    assert synthetic_token not in response.text

    logger.info(
        "auth and metrics check",
        extra={
            "authorization": f"Bearer {synthetic_token}",
            "signed_url": "https://storage.local/object?token=secret-signed-123",
            "raw_jwt": synthetic_jwt,
            "inline_kv": f"token={synthetic_jwt}",
            "input_tokens": 150,
            "output_tokens": 42,
        },
    )

    assert synthetic_token not in log_capture.raw
    assert "secret-signed-123" not in log_capture.raw
    assert synthetic_jwt not in log_capture.raw
    assert "Bearer [REDACTED]" in redact_text(f"Bearer {synthetic_token}")
    assert redact_text(synthetic_jwt) == REDACTED
    assert redact_text(f"token={synthetic_jwt}") == f"token={REDACTED}"

    records = log_capture.records()
    assert any(record.get("request_id") == request_id for record in records)
    metrics_record = next(r for r in records if r.get("message") == "auth and metrics check")
    assert metrics_record["input_tokens"] == 150
    assert metrics_record["output_tokens"] == 42

    # Verify Uvicorn access logger filter scrubs query secrets when active.
    uvicorn_access = logging.getLogger("uvicorn.access")
    assert any(isinstance(f, RedactingLogFilter) for f in uvicorn_access.filters)
    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1", "GET", "/health/live?token=uvicorn-query-secret-99", "1.1", 200),
        exc_info=None,
    )
    for log_filter in uvicorn_access.filters:
        if isinstance(log_filter, RedactingLogFilter):
            log_filter.filter(record)
    assert "uvicorn-query-secret-99" not in record.getMessage()
    assert "/health/live" not in record.getMessage()
    assert "GET " in record.getMessage()


def test_ready_health_reports_not_ready_without_database(client: TestClient) -> None:
    """Readiness reports 503 honestly before database/migrations exist and leaks no secrets."""
    response = client.get("/health/ready")

    assert response.status_code == 503
    request_id = response.headers.get("X-Request-Id")
    assert request_id is not None

    body = response.json()
    assert body["error"]["code"] == "database_not_ready"
    assert body["error"]["requestId"] == request_id
    assert "postgresql://" not in response.text


def test_production_settings_fail_closed() -> None:
    """Missing environment or invalid/fixture production settings fail closed individually."""
    # Missing DETOUR_ENVIRONMENT fails closed rather than defaulting to local.
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]

    # Production with missing credentials fails closed.
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production")  # type: ignore[call-arg]

    # Each fixture/local check fails independently when all other production fields are valid.
    fixture_overrides: list[dict[str, Any]] = [
        {
            "database_url": SecretStr(
                "postgresql+psycopg://postgres:postgres@127.0.0.1:54322/postgres"
            )
        },
        {"supabase_url": "https://example.supabase.co"},
        {"supabase_anon_key": SecretStr("fixture-anon-key")},
        {"rabbitmq_url": SecretStr("amqp://guest:guest@localhost:5672//")},
        {"cors_allowed_origins": ["*"]},
        {"cors_allowed_origins": ["http://app.detour.travel"]},
        {"ai_enabled": True},
        {"search_enabled": True},
        {"maps_enabled": True},
        {"email_enabled": True},
    ]
    for override in fixture_overrides:
        kwargs = _valid_prod_kwargs() | override
        with pytest.raises(ValidationError):
            Settings(**kwargs)

    # Valid production configuration succeeds and disables docs/OpenAPI endpoints.
    valid = Settings(**_valid_prod_kwargs())
    assert valid.environment == "production"
    assert valid.ai_enabled is False

    prod_app = create_app(valid)
    with TestClient(prod_app) as prod_client:
        assert prod_client.get("/openapi.json").status_code == 404
        assert prod_client.get("/docs").status_code == 404


def test_env_example_loads_cleanly_and_rejects_unknown_detour_keys(tmp_path: Path) -> None:
    """`.env.example` loads cleanly via `Settings` while unknown `DETOUR_*` keys fail."""
    env_copy = tmp_path / ".env"
    env_copy.write_text((REPO_ROOT / ".env.example").read_text(encoding="utf-8"), encoding="utf-8")

    settings = Settings(_env_file=env_copy)  # type: ignore[call-arg]
    assert settings.environment == "local"
    assert settings.ai_enabled is False
    assert settings.search_enabled is False
    assert settings.maps_enabled is False
    assert settings.email_enabled is False

    bad_env = tmp_path / ".env.bad"
    bad_env.write_text(
        env_copy.read_text(encoding="utf-8") + "\nDETOUR_UNKNOWN_OPTION=invalid\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError):
        Settings(_env_file=bad_env)  # type: ignore[call-arg]


def test_outbound_network_egress_is_blocked() -> None:
    """Offline tests fail fast if code attempts outbound network connections."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(RuntimeError, match="Outbound network egress blocked"):
            sock.connect(("93.184.216.34", 443))
