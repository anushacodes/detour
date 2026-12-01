"""Shared pytest fixtures and outbound network egress guard for Detour."""

from __future__ import annotations

import io
import json
import logging
import os
import socket
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from detour.api.app import create_app
from detour.config import Settings
from detour.observability.logging import build_json_handler

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


@dataclass
class FakeClock:
    """Controllable UTC clock for deterministic tests."""

    current: datetime = field(default_factory=lambda: datetime(2026, 12, 1, 12, 0, tzinfo=UTC))

    def now(self) -> datetime:
        """Return the current simulated UTC timestamp."""
        return self.current

    def advance(self, *, seconds: float = 0.0, minutes: float = 0.0) -> datetime:
        """Advance the simulated clock and return the updated timestamp."""
        self.current = self.current + timedelta(seconds=seconds, minutes=minutes)
        return self.current


@dataclass
class FakeProviderPorts:
    """Deterministic fake provider stubs for offline tests."""

    inference_calls: list[dict[str, Any]] = field(default_factory=list)
    search_calls: list[dict[str, Any]] = field(default_factory=list)
    email_calls: list[dict[str, Any]] = field(default_factory=list)
    maps_calls: list[dict[str, Any]] = field(default_factory=list)


class LogCapture:
    """Captures structured JSON log records emitted under the detour logger."""

    def __init__(self, stream: io.StringIO) -> None:
        self._stream = stream

    @property
    def raw(self) -> str:
        """Return raw captured log output."""
        return self._stream.getvalue()

    def records(self) -> list[dict[str, Any]]:
        """Parse non-empty JSON lines from captured logs."""
        parsed: list[dict[str, Any]] = []
        for line in self.raw.splitlines():
            stripped = line.strip()
            if stripped:
                parsed.append(json.loads(stripped))
        return parsed


def _is_loopback_address(address: object) -> bool:
    if not isinstance(address, tuple) or not address:
        return True
    host = address[0]
    if not isinstance(host, str):
        return True
    return host in _LOOPBACK_HOSTS


def pytest_addoption(parser: pytest.Parser) -> None:
    """Require deliberate operator selection before real-provider tests can execute."""
    parser.addoption(
        "--run-live",
        action="store_true",
        default=False,
        help="Explicitly allow tests marked live; requires separate provider/cost authorization.",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip live-provider checks by default, including when selected by test node ID."""
    if config.getoption("--run-live"):
        return
    skip_live = pytest.mark.skip(reason="live checks require explicit --run-live")
    for item in items:
        if item.get_closest_marker("live") is not None:
            item.add_marker(skip_live)


@pytest.fixture(autouse=True)
def isolate_detour_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear ambient DETOUR_* environment variables so tests remain deterministic."""
    for key in list(os.environ):
        if key.startswith("DETOUR_"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def block_outbound_network(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Allow external sockets only for a live-marked test with explicit opt-in."""
    if request.node.get_closest_marker("live") is not None and request.config.getoption(
        "--run-live"
    ):
        return

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def guarded_connect(self: socket.socket, address: Any) -> Any:
        if not _is_loopback_address(address):
            raise RuntimeError(
                f"Outbound network egress blocked in offline test suite: {address!r}"
            )
        return original_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        if not _is_loopback_address(address):
            raise RuntimeError(
                f"Outbound network egress blocked in offline test suite: {address!r}"
            )
        return original_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)


@pytest.fixture
def clock() -> FakeClock:
    """Provide a deterministic controllable UTC clock."""
    return FakeClock()


@pytest.fixture
def fake_providers() -> FakeProviderPorts:
    """Provide deterministic fake provider stubs."""
    return FakeProviderPorts()


@pytest.fixture
def log_capture() -> Iterator[LogCapture]:
    """Capture structured logs from the `detour` logger hierarchy."""
    stream = io.StringIO()
    handler = build_json_handler(stream)
    logger = logging.getLogger("detour")
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        yield LogCapture(stream)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)


@pytest.fixture
def test_settings() -> Settings:
    """Provide isolated test settings independent of any `.env` file."""
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="test",
        database_url=None,
        supabase_url="http://127.0.0.1:54321",
        supabase_anon_key=SecretStr("test-anon-key"),
        rabbitmq_url=SecretStr("amqp://detour:detour_local@127.0.0.1:5672/detour_local"),
        ai_enabled=False,
        search_enabled=False,
        maps_enabled=False,
        email_enabled=False,
    )


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    """Provide a FastAPI TestClient wired to `test_settings`."""
    app = create_app(test_settings)
    with TestClient(app) as test_client:
        yield test_client
