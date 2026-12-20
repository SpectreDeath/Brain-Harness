"""Global pytest configuration for hermetic test runs."""

from __future__ import annotations

import pytest

_PROXY_ENV_VARS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)


@pytest.fixture(autouse=True)
def _scrub_ambient_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure ambient proxy environment variables do not leak into tests.

    Tests that specifically exercise proxy behavior can still call
    ``monkeypatch.setenv(...)`` inside the test body.
    """
    for var in _PROXY_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
