"""Structured JSON logging with mandatory secret and token redaction."""

from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any, TextIO

request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "detour_request_id", default=None
)

REDACTED = "[REDACTED]"

_SENSITIVE_KEY_EXACT: frozenset[str] = frozenset(
    {
        "token",
        "jwt",
        "authorization",
        "password",
        "passwd",
        "secret",
        "cookie",
        "set_cookie",
        "api_key",
        "apikey",
        "signed_url",
        "invite_link",
        "credential",
        "credentials",
        "private_key",
        "database_url",
        "rabbitmq_url",
    }
)

_SENSITIVE_KEY_FRAGMENTS: tuple[str, ...] = (
    "authorization",
    "access_token",
    "refresh_token",
    "id_token",
    "invite_token",
    "session_token",
    "auth_token",
    "bearer_token",
    "csrf_token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "cookie",
    "signed_url",
    "invite_link",
    "credential",
    "private_key",
    "database_url",
    "rabbitmq_url",
)

_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_URL_CREDENTIALS_RE = re.compile(
    r"(https?|postgres(?:ql)?(?:\+psycopg)?|amqps?)://[^:@/\s]+:[^@/\s]+@"
)
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(^|[\s?&;,])("
    r"(?:access_token|refresh_token|id_token|invite_token|session_token|auth_token|"
    r"bearer_token|csrf_token|token|api_key|apikey|secret|password|passwd|signature|sig|"
    r"x-amz-signature|x-goog-signature)="
    r")([^\s&;,\"']+)"
)

# Add fields deliberately; arbitrary SDK payloads and private content are never telemetry.
_TELEMETRY_FIELDS: frozenset[str] = frozenset(
    {
        "route",
        "method",
        "status_code",
        "duration_ms",
        "trace_id",
        "span_id",
        "scope_kind",
        "scope_id",
        "run_id",
        "job_id",
        "intent_id",
        "operation_id",
        "provider",
        "model",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "credits_used",
        "attempt",
        "retry_count",
        "queue_age_ms",
        "lease_generation",
        "event_code",
        "error_code",
        "status",
        "count",
    }
)


def _is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower().replace("-", "_")
    if normalized in _SENSITIVE_KEY_EXACT:
        return True
    return any(fragment in normalized for fragment in _SENSITIVE_KEY_FRAGMENTS)


def redact_text(value: str) -> str:
    """Redact bearer tokens, bare JWTs, URL credentials, and key=value secrets."""
    sanitized = _BEARER_RE.sub(lambda m: f"{m.group(1)} {REDACTED}", value)
    sanitized = _JWT_RE.sub(REDACTED, sanitized)
    sanitized = _URL_CREDENTIALS_RE.sub(
        lambda m: f"{m.group(1)}://{REDACTED}:{REDACTED}@", sanitized
    )
    sanitized = _KEY_VALUE_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", sanitized)
    return sanitized


def redact_value(value: Any, *, key: str | None = None) -> Any:
    """Recursively redact sensitive keys and string secrets in structured log payloads."""
    if key is not None and _is_sensitive_key(key):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): redact_value(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value]
    return value


class RedactingLogFilter(logging.Filter):
    """Scrubs formatted log messages on third-party loggers such as Uvicorn."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn can substitute this original message again when colors are enabled.
        record.__dict__.pop("color_message", None)
        # DefaultFormatter appends these payloads after formatting the message.
        # Clear cached text as well as exc_info, including records reused by handlers.
        if record.exc_info or record.exc_text or record.stack_info:
            exception_type = (
                record.exc_info[0].__name__
                if record.exc_info and record.exc_info[0] is not None
                else "unknown"
            )
            record.msg = f"server exception ({exception_type})"
            record.args = ()
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None
            return True

        # Uvicorn's AccessFormatter unpacks these five values after filters run.
        if (
            record.name == "uvicorn.access"
            and isinstance(record.args, tuple)
            and len(record.args) == 5
        ):
            client, method, _path, version, status = record.args
            record.msg = '%s - "%s %s HTTP/%s" %d'
            record.args = (
                redact_text(str(client)),
                redact_text(str(method)),
                "[request target omitted]",
                redact_text(str(version)),
                status,
            )
        else:
            # Third-party messages/arguments can include arbitrary request or SDK bodies.
            # Detailed operational diagnostics use Detour's allowlisted structured logger.
            record.msg = "server event"
            record.args = ()
        return True


class JsonRedactingFormatter(logging.Formatter):
    """Formats log records as single-line JSON with sensitive values redacted."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }

        request_id = getattr(record, "request_id", None) or request_id_var.get()
        if request_id is not None:
            payload["request_id"] = redact_text(str(request_id))

        for attr_name in _TELEMETRY_FIELDS:
            attr_value = record.__dict__.get(attr_name)
            if attr_value is None:
                continue
            # Even approved keys cannot smuggle nested request/response objects.
            if isinstance(attr_value, (str, int, float, bool)):
                payload[attr_name] = redact_value(attr_value, key=attr_name)

        if record.exc_info and record.exc_info[0] is not None:
            # Provider exception strings/tracebacks can contain complete private prompts.
            payload["exception_type"] = record.exc_info[0].__name__

        return json.dumps(payload, default=str, ensure_ascii=True)


def build_json_handler(stream: TextIO | None = None) -> logging.Handler:
    """Create a stream handler using the JSON redacting formatter."""
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonRedactingFormatter())
    return handler


def configure_logging(level: str = "INFO") -> None:
    """Configure the `detour` logger and attach redaction filters to Uvicorn loggers."""
    logger = logging.getLogger("detour")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    if not logger.handlers:
        logger.addHandler(build_json_handler())

    redacting_filter = RedactingLogFilter()
    for uvicorn_logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(uvicorn_logger_name)
        if not any(isinstance(f, RedactingLogFilter) for f in uvicorn_logger.filters):
            uvicorn_logger.addFilter(redacting_filter)


def get_logger(name: str = "detour") -> logging.Logger:
    """Return a logger under the `detour` hierarchy."""
    if not name.startswith("detour"):
        name = f"detour.{name}"
    return logging.getLogger(name)
