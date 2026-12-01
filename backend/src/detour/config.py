"""Centralized, fail-closed environment configuration for Detour."""

from __future__ import annotations

from ipaddress import ip_address
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

_FIXTURE_MARKERS: tuple[str, ...] = (
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "example.supabase.co",
    "example.com",
    "fixture",
    "changeme",
    "placeholder",
    "replace-me",
    "test-anon-key",
    "detour_local",
    "postgres:postgres@",
    "guest:guest@",
)


def _contains_fixture_marker(value: str) -> bool:
    lowered = value.strip().lower()
    if not lowered:
        return True
    return any(marker in lowered for marker in _FIXTURE_MARKERS)


def _require_non_fixture_secret(
    secret: SecretStr | None, field_name: str, *, reject_fixture: bool
) -> None:
    if secret is None or not secret.get_secret_value().strip():
        raise ValueError(f"{field_name} must be configured.")
    if reject_fixture and _contains_fixture_marker(secret.get_secret_value()):
        raise ValueError(f"{field_name} cannot use local or fixture credentials.")


def _validate_url(
    value: str,
    field_name: str,
    *,
    schemes: frozenset[str],
    require_credentials: bool = False,
    origin_only: bool = False,
    reject_local: bool = False,
) -> None:
    """Validate URL shape without connecting or echoing credentials on failure."""
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port  # Access validates numeric range, including malformed ports.
        if (
            parsed.scheme not in schemes
            or not host
            or any(character.isspace() for character in value)
            or parsed.fragment
            or (port is not None and port == 0)
        ):
            raise ValueError("invalid URL")
        if require_credentials and (not parsed.username or not parsed.password):
            raise ValueError("missing credentials")
        if origin_only and (
            parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
        ):
            raise ValueError("invalid origin")
        if reject_local:
            if host == "localhost" or host.endswith(".localhost"):
                raise ValueError("local host")
            try:
                address = ip_address(host)
            except ValueError:
                address = None
            if address is not None and (address.is_loopback or address.is_unspecified):
                raise ValueError("local address")
    except ValueError:
        raise ValueError(f"{field_name} must be a valid configured URL/origin.") from None


class Settings(BaseSettings):
    """Application settings loaded once at process startup.

    `environment` is required so missing configuration fails closed rather than
    silently defaulting to local mode. Production and staging modes also reject
    missing credentials, local/fixture markers, wildcard CORS, and enabled
    integrations without provider keys.
    """

    model_config = SettingsConfigDict(
        env_prefix="DETOUR_",
        env_file=".env",
        env_file_encoding="utf-8",
        dotenv_filtering="match_prefix",
        extra="forbid",
        hide_input_in_errors=True,
    )

    environment: Environment
    service_name: str = "detour-api"
    app_version: str = "0.1.0"
    log_level: LogLevel = "INFO"

    database_url: SecretStr | None = None
    supabase_url: str | None = None
    supabase_anon_key: SecretStr | None = None
    supabase_service_role_key: SecretStr | None = None
    rabbitmq_url: SecretStr | None = None

    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:3000", "http://localhost:3000"]
    )

    ai_enabled: bool = False
    search_enabled: bool = False
    maps_enabled: bool = False
    email_enabled: bool = False

    groq_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    tavily_api_key: SecretStr | None = None
    google_maps_api_key: SecretStr | None = None
    resend_api_key: SecretStr | None = None

    @model_validator(mode="after")
    def _validate_boundaries(self) -> Settings:
        if any(origin.strip() == "*" for origin in self.cors_allowed_origins):
            raise ValueError(
                "cors_allowed_origins must list explicit origins; wildcard '*' is forbidden."
            )

        strict_env = self.environment in ("staging", "production")
        for origin in self.cors_allowed_origins:
            _validate_url(
                origin,
                "cors_allowed_origins",
                schemes=frozenset({"https"}) if strict_env else frozenset({"http", "https"}),
                origin_only=True,
                reject_local=strict_env,
            )
        if strict_env:
            _require_non_fixture_secret(self.database_url, "database_url", reject_fixture=True)
            _require_non_fixture_secret(
                self.supabase_anon_key, "supabase_anon_key", reject_fixture=True
            )
            _require_non_fixture_secret(self.rabbitmq_url, "rabbitmq_url", reject_fixture=True)

            assert self.database_url is not None
            assert self.rabbitmq_url is not None
            _validate_url(
                self.database_url.get_secret_value(),
                "database_url",
                schemes=frozenset({"postgresql", "postgresql+psycopg"}),
                require_credentials=True,
                reject_local=True,
            )
            _validate_url(
                self.rabbitmq_url.get_secret_value(),
                "rabbitmq_url",
                schemes=frozenset({"amqp", "amqps"}),
                require_credentials=True,
                reject_local=True,
            )

            if self.supabase_url is None or _contains_fixture_marker(self.supabase_url):
                raise ValueError("supabase_url must be a non-fixture URL in staging/production.")
            _validate_url(
                self.supabase_url,
                "supabase_url",
                schemes=frozenset({"https"}),
                origin_only=True,
                reject_local=True,
            )

            if not self.cors_allowed_origins:
                raise ValueError("cors_allowed_origins must be non-empty in staging/production.")
            for origin in self.cors_allowed_origins:
                if _contains_fixture_marker(origin):
                    raise ValueError(
                        "cors_allowed_origins cannot use local/fixture origins in "
                        "staging/production."
                    )

            if self.supabase_service_role_key is not None:
                _require_non_fixture_secret(
                    self.supabase_service_role_key,
                    "supabase_service_role_key",
                    reject_fixture=True,
                )

        if self.ai_enabled:
            has_groq = self.groq_api_key is not None and bool(
                self.groq_api_key.get_secret_value().strip()
            )
            has_openrouter = self.openrouter_api_key is not None and bool(
                self.openrouter_api_key.get_secret_value().strip()
            )
            if not (has_groq or has_openrouter):
                raise ValueError("ai_enabled requires groq_api_key or openrouter_api_key.")
            if strict_env:
                if has_groq:
                    _require_non_fixture_secret(
                        self.groq_api_key, "groq_api_key", reject_fixture=True
                    )
                if has_openrouter:
                    _require_non_fixture_secret(
                        self.openrouter_api_key, "openrouter_api_key", reject_fixture=True
                    )

        if self.search_enabled:
            _require_non_fixture_secret(
                self.tavily_api_key, "tavily_api_key", reject_fixture=strict_env
            )

        if self.maps_enabled:
            _require_non_fixture_secret(
                self.google_maps_api_key, "google_maps_api_key", reject_fixture=strict_env
            )

        if self.email_enabled:
            _require_non_fixture_secret(
                self.resend_api_key, "resend_api_key", reject_fixture=strict_env
            )

        return self


def load_settings() -> Settings:
    """Load and validate application settings from environment."""
    return Settings()  # type: ignore[call-arg]
