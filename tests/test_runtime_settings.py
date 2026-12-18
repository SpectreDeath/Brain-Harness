"""Tests for Tier 3 atomic CAS runtime settings and 4-tier precedence."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose.io_guard import ComposeFailure  # noqa: E402
from _compose.runtime_settings import SettingsRegistry  # noqa: E402


def test_runtime_settings_4tier_precedence_fail_closed_env_and_cas_updates() -> None:
    # 1. Invalid launch env (including NaN/Inf) fails closed rather than falling through
    with pytest.raises(ComposeFailure) as bad_env:
        SettingsRegistry(env={"COMPOSE_MAX_RECORDS": "not_an_int"})
    assert bad_env.value.failure_kind == "malformed"
    with pytest.raises(ComposeFailure) as nan_env:
        SettingsRegistry(env={"COMPOSE_MEMORY_HALF_LIFE_DAYS": "nan"})
    assert nan_env.value.failure_kind == "malformed"

    reg = SettingsRegistry(env={"COMPOSE_MAX_RECORDS": "2500"})
    assert reg.revision == 0
    assert reg.resolve("compose.max_records") == {"value": 2500, "source": "launch_env"}
    assert reg.resolve("compose.max_bytes") == {"value": 64 * 1024 * 1024, "source": "default"}

    # 2. Explicit caller argument outranks runtime and launch env
    reg.update_settings([{"setting": "compose.max_records", "action": "set", "value": 5000}], expected_revision=0)
    assert reg.revision == 1
    assert reg.resolve("compose.max_records") == {"value": 5000, "source": "runtime"}
    assert reg.resolve("compose.max_records", caller_arg=99, has_caller_arg=True) == {"value": 99, "source": "caller_argument"}

    # Setting same override equal to launch value still keeps source='runtime' & advances rev only when state changed
    reg.update_settings([{"setting": "compose.max_records", "action": "set", "value": 2500}], expected_revision=1)
    assert reg.revision == 2
    assert reg.resolve("compose.max_records")["source"] == "runtime"

    # Stale expected_revision rejects without mutation
    with pytest.raises(ComposeFailure) as cas_exc:
        reg.update_settings([{"setting": "compose.max_bytes", "action": "set", "value": 8192}], expected_revision=1)
    assert cas_exc.value.failure_kind == "conflict"
    assert reg.resolve("compose.max_bytes")["source"] == "default"

    # Invalid sibling entry in atomic batch rolls back entire batch (zero partial application)
    with pytest.raises(ComposeFailure):
        reg.update_settings([
            {"setting": "compose.max_bytes", "action": "set", "value": 8192},
            {"setting": "compose.max_records", "action": "set", "value": -5},
        ], expected_revision=2)
    assert reg.revision == 2
    assert reg.resolve("compose.max_bytes")["source"] == "default"

    # Reset restores launch_env cleanly and bumps revision
    reg.update_settings([{"setting": "compose.max_records", "action": "reset"}], expected_revision=2)
    assert reg.revision == 3
    assert reg.resolve("compose.max_records") == {"value": 2500, "source": "launch_env"}
