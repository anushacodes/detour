"""Behavior regressions for bootstrap configuration, telemetry and test isolation."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Protocol

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from uvicorn.logging import AccessFormatter, DefaultFormatter

from detour.config import Settings
from detour.observability.logging import JsonRedactingFormatter, RedactingLogFilter, redact_text

REPO_ROOT = Path(__file__).resolve().parents[2]


def _production_kwargs() -> dict[str, Any]:
    return {
        "_env_file": None,
        "environment": "production",
        "database_url": "postgresql+psycopg://app:synthetic-db-pw@db.prod.internal/detour",
        "supabase_url": "https://realref.supabase.co",
        "supabase_anon_key": "synthetic-public-key",
        "rabbitmq_url": "amqps://app:synthetic-mq-pw@mq.prod.internal/detour",
        "cors_allowed_origins": ["https://app.detour.travel"],
    }


def test_startup_validation_never_prints_secret_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing environment must not leak supplied credentials in startup tracebacks."""
    secret = "live_secret_12345"
    monkeypatch.setenv("DETOUR_GROQ_API_KEY", secret)
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)  # type: ignore[call-arg]
    assert secret not in str(error.value)
    assert "environment" in str(error.value)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_url", "not-a-url"),
        ("database_url", "https://app:pw@db.prod.internal/detour"),
        ("database_url", "postgresql+psycopg://db.prod.internal/detour"),
        ("database_url", "postgresql+psycopg://app:@db.prod.internal/detour"),
        ("database_url", "postgresql+psycopg://app:pw@[::1]/detour"),
        ("rabbitmq_url", "not-a-url"),
        ("rabbitmq_url", "https://app:pw@mq.prod.internal/detour"),
        ("rabbitmq_url", "amqps://mq.prod.internal/detour"),
        ("rabbitmq_url", "amqps://app:pw@mq.prod.internal:bad/detour"),
        ("supabase_url", "https://user:pw@realref.supabase.co"),
        ("cors_allowed_origins", ["https:invalid"]),
        ("cors_allowed_origins", ["https://app.detour.travel/private"]),
        ("cors_allowed_origins", ["https://user:pw@app.detour.travel"]),
        ("cors_allowed_origins", ["https://app.detour.travel?token=private"]),
        ("cors_allowed_origins", ["https://[::1]"]),
    ],
)
def test_production_rejects_malformed_connection_boundaries(field: str, value: object) -> None:
    """Service URLs require their actual protocol/credentials, and CORS requires origins."""
    with pytest.raises(ValidationError):
        Settings(**(_production_kwargs() | {field: value}))


def test_valid_production_connection_boundaries_remain_supported() -> None:
    settings = Settings(**_production_kwargs())
    assert settings.environment == "production"


def test_access_filter_preserves_uvicorn_formatter_contract() -> None:
    """Filtering a real access record must retain status and remove query credentials."""
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:7000", "GET", "/health/live?token=private-signed-value", "1.1", 200),
        None,
    )
    assert RedactingLogFilter().filter(record)
    rendered = AccessFormatter(
        '%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False
    ).format(record)
    assert "200 OK" in rendered
    assert "GET " in rendered
    assert "/health/live" not in rendered
    assert "private-signed-value" not in rendered


def test_telemetry_drops_unapproved_payloads_and_keeps_operational_metrics() -> None:
    """Unknown private payloads must not be serialized beside approved job metrics."""
    record = logging.LogRecord("detour.test", logging.INFO, __file__, 1, "job completed", (), None)
    extras = {
        "prompt": "PRIVATE_PROMPT",
        "requestBody": {"messages": ["PRIVATE_CHAT"]},
        "arbitrary": "PRIVATE_NOTE",
        "signedUrl": "https://storage.invalid/x?token=PRIVATE_URL",
        "job_id": "synthetic-job",
        "run_id": "synthetic-run",
        "input_tokens": 150,
        "output_tokens": 42,
        "duration_ms": 15.5,
        "status_code": 200,
    }
    for key, value in extras.items():
        setattr(record, key, value)
    rendered = JsonRedactingFormatter().format(record)
    payload = json.loads(rendered)
    assert "PRIVATE_" not in rendered
    assert payload["job_id"] == "synthetic-job"
    assert payload["input_tokens"] == 150
    assert payload["output_tokens"] == 42
    assert payload["duration_ms"] == 15.5


def test_telemetry_does_not_serialize_arbitrary_exception_messages() -> None:
    """Provider errors may contain private prompts even without recognizable token syntax."""
    try:
        raise RuntimeError("PRIVATE_PROVIDER_PROMPT")
    except RuntimeError:
        record = logging.LogRecord(
            "detour.test", logging.ERROR, __file__, 1, "provider failed", (), sys.exc_info()
        )
    rendered = JsonRedactingFormatter().format(record)
    assert "PRIVATE_PROVIDER_PROMPT" not in rendered
    assert json.loads(rendered)["exception_type"] == "RuntimeError"


@pytest.mark.parametrize("opt_in", [False, True])
def test_live_checks_require_an_explicit_option(tmp_path: Path, opt_in: bool) -> None:
    """Exercise actual pytest selection without ever contacting an external provider."""
    (tmp_path / "conftest.py").write_text(
        (REPO_ROOT / "backend/tests/conftest.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "test_selection.py").write_text(
        "import pytest\n"
        "def test_offline(): assert True\n"
        "@pytest.mark.live\n"
        "def test_live(): pytest.fail('LIVE_CHECK_EXECUTED')\n",
        encoding="utf-8",
    )
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-c",
        str(REPO_ROOT / "backend/pyproject.toml"),
        "--confcutdir",
        str(tmp_path),
        "-p",
        "no:cacheprovider",
        "-q",
        str(tmp_path),
    ]
    if opt_in:
        command.append("--run-live")
    environment = os.environ.copy()
    environment.pop("PYTEST_ADDOPTS", None)
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
        env=environment,
    )
    if opt_in:
        assert result.returncode == 1, result.stdout + result.stderr
        assert "LIVE_CHECK_EXECUTED" in result.stdout
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert "1 passed, 1 skipped" in result.stdout


@pytest.mark.parametrize("parameter", ["X-Amz-Signature", "X-Goog-Signature", "token"])
def test_signed_url_values_are_removed_from_message_text(parameter: str) -> None:
    url = f"https://storage.invalid/x?{parameter}=PRIVATE_SIGNATURE&download=true"
    assert "PRIVATE_SIGNATURE" not in redact_text(url)


class _LogCapture(Protocol):
    @property
    def raw(self) -> str: ...


def test_unmatched_request_logs_never_include_private_path_or_query(
    client: TestClient,
    log_capture: _LogCapture,
) -> None:
    response = client.get("/invite/PRIVATE_INVITE_TOKEN?token=PRIVATE_QUERY")
    assert response.status_code == 404
    assert "PRIVATE_" not in log_capture.raw
    assert '"route": "unmatched"' in log_capture.raw


@pytest.mark.parametrize("cached_exception", [False, True])
@pytest.mark.parametrize("use_colors", [False, True])
def test_server_error_filter_removes_original_exception_payloads(
    cached_exception: bool,
    use_colors: bool,
) -> None:
    """Uvicorn's installed formatter must not append raw or cached private errors."""
    try:
        raise RuntimeError("PRIVATE_PROVIDER_BODY")
    except RuntimeError:
        record = logging.LogRecord(
            "uvicorn.error",
            logging.ERROR,
            __file__,
            1,
            "request failed: %s",
            ("PRIVATE_LOG_ARGUMENT",),
            sys.exc_info(),
            sinfo="PRIVATE_STACK_CONTEXT",
        )
    record.__dict__["color_message"] = "PRIVATE_COLOR_MESSAGE"
    if cached_exception:
        logging.Formatter().format(record)
    assert RedactingLogFilter().filter(record)
    rendered = DefaultFormatter("%(levelprefix)s %(message)s", use_colors=use_colors).format(record)
    assert "PRIVATE_" not in rendered
    assert "RuntimeError" in rendered


def test_server_filter_removes_cached_only_exception_text() -> None:
    record = logging.LogRecord(
        "uvicorn.error",
        logging.ERROR,
        __file__,
        1,
        "server error",
        (),
        None,
    )
    record.exc_text = "RuntimeError: PRIVATE_CACHED_EXCEPTION"
    assert RedactingLogFilter().filter(record)
    rendered = DefaultFormatter("%(levelprefix)s %(message)s", use_colors=False).format(record)
    assert "PRIVATE_" not in rendered
    assert "server" in rendered


def test_access_filter_omits_dynamic_request_targets() -> None:
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:7000", "GET", "/invite/PRIVATE_INVITE_TOKEN?note=PRIVATE_NOTE", "1.1", 404),
        None,
    )
    assert RedactingLogFilter().filter(record)
    rendered = AccessFormatter(
        '%(client_addr)s - "%(request_line)s" %(status_code)s',
        use_colors=False,
    ).format(record)
    assert "PRIVATE_" not in rendered
    assert "404 Not Found" in rendered
    assert "GET " in rendered
