"""Pure-stdlib Atomic CAS Runtime Settings & 4-Tier Precedence Registry (adapted from rea-main).

Precedence (highest to lowest):
1. Explicit caller argument (preserved omitted when absent)
2. Active runtime override (atomic CAS ``expected_revision`` updates)
3. Valid launch environment seed (invalid launch env fails closed)
4. Built-in default
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
import threading
from typing import Any, Mapping, Sequence

from .io_guard import Budgets, ComposeFailure

RUNTIME_SETTINGS_SCHEMA = "compose_core.runtime_settings/1"


@dataclass(frozen=True, slots=True)
class RuntimePolicy:
    """Resolved execution budgets and memory decay policy."""

    budgets: Budgets
    half_life_days: float


@dataclass(frozen=True, slots=True)
class SettingSpec:
    """Bounded runtime setting contract."""

    setting_id: str
    default_value: int | float | bool | str
    env_var: str | None = None
    min_val: float | None = None
    max_val: float | None = None
    allow_null: bool = False
    value_type: str = "int"  # int | float | bool | str
    description: str = ""

    def validate(self, raw: Any) -> int | float | bool | str | None:
        if raw is None:
            if self.allow_null:
                return None
            raise ComposeFailure("selection", f"Setting {self.setting_id!r} does not permit null", operation="validate_setting")
        if self.value_type == "int":
            if isinstance(raw, bool):
                raise ComposeFailure("malformed", f"Setting {self.setting_id!r} expects int, got bool", operation="validate_setting")
            try:
                val: Any = int(raw)
            except (TypeError, ValueError) as exc:
                raise ComposeFailure("malformed", f"Setting {self.setting_id!r} invalid int {raw!r}", operation="validate_setting") from exc
        elif self.value_type == "float":
            if isinstance(raw, bool):
                raise ComposeFailure("malformed", f"Setting {self.setting_id!r} expects float, got bool", operation="validate_setting")
            try:
                val = float(raw)
            except (TypeError, ValueError) as exc:
                raise ComposeFailure("malformed", f"Setting {self.setting_id!r} invalid float {raw!r}", operation="validate_setting") from exc
        elif self.value_type == "bool":
            if isinstance(raw, bool):
                val = raw
            elif isinstance(raw, str) and raw.strip().lower() in {"1", "true", "yes"}:
                val = True
            elif isinstance(raw, str) and raw.strip().lower() in {"0", "false", "no"}:
                val = False
            else:
                raise ComposeFailure("malformed", f"Setting {self.setting_id!r} expects bool", operation="validate_setting")
        else:
            val = str(raw)

        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
                raise ComposeFailure("malformed", f"Setting {self.setting_id!r} must be a finite number", operation="validate_setting")
            if self.min_val is not None and val < self.min_val:
                raise ComposeFailure("selection", f"Setting {self.setting_id!r} value {val} < min {self.min_val}", operation="validate_setting")
            if self.max_val is not None and val > self.max_val:
                raise ComposeFailure("selection", f"Setting {self.setting_id!r} value {val} > max {self.max_val}", operation="validate_setting")
        return val


_DEFAULT_BUDGETS = Budgets()
DEFAULT_SETTING_SPECS: tuple[SettingSpec, ...] = (
    SettingSpec("compose.max_bytes", _DEFAULT_BUDGETS.max_bytes, env_var="COMPOSE_MAX_BYTES", min_val=4096, max_val=512 * 1024 * 1024, value_type="int"),
    SettingSpec("compose.max_records", _DEFAULT_BUDGETS.max_records, env_var="COMPOSE_MAX_RECORDS", min_val=1, max_val=1_000_000, value_type="int"),
    SettingSpec("compose.max_steps", _DEFAULT_BUDGETS.max_steps, env_var="COMPOSE_MAX_STEPS", min_val=1, max_val=1024, value_type="int"),
    SettingSpec("compose.step_timeout_seconds", _DEFAULT_BUDGETS.step_timeout_seconds, env_var="COMPOSE_STEP_TIMEOUT_SECONDS", min_val=1, max_val=3600, allow_null=True, value_type="int"),
    SettingSpec("compose.half_life_days", 14.0, env_var="COMPOSE_MEMORY_HALF_LIFE_DAYS", min_val=0.5, max_val=365.0, value_type="float"),
)


class SettingsRegistry:
    """Transactional CAS runtime configuration registry with fail-closed launch parsing."""

    def __init__(
        self,
        specs: Sequence[SettingSpec] = DEFAULT_SETTING_SPECS,
        *,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._specs: dict[str, SettingSpec] = {s.setting_id: s for s in specs}
        self._launch_values: dict[str, Any] = {}
        self._runtime_overrides: dict[str, Any] = {}
        self._revision: int = 0
        self._lock = threading.RLock()

        env_map = env or {}
        for sid, spec in self._specs.items():
            if spec.env_var and spec.env_var in env_map:
                raw_env = env_map[spec.env_var]
                # Fail closed on invalid launch seed rather than falling through to built-in default
                self._launch_values[sid] = spec.validate(raw_env)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SettingsRegistry:
        """Instantiate a registry seeded from ``os.environ`` (or an explicit env mapping)."""
        return cls(env=os.environ if env is None else env)

    @property
    def revision(self) -> int:
        with self._lock:
            return self._revision

    def resolve_budgets(
        self,
        *,
        max_bytes: int | None = None,
        max_steps: int | None = None,
        step_timeout_seconds: int | None = None,
        max_records: int | None = None,
    ) -> Budgets:
        """Resolve an execution ``Budgets`` instance through the 4-tier settings precedence."""
        with self._lock:
            res_bytes = self.resolve("compose.max_bytes", caller_arg=max_bytes, has_caller_arg=max_bytes is not None)["value"]
            res_steps = self.resolve("compose.max_steps", caller_arg=max_steps, has_caller_arg=max_steps is not None)["value"]
            res_records = self.resolve("compose.max_records", caller_arg=max_records, has_caller_arg=max_records is not None)["value"]
            res_timeout = self.resolve(
                "compose.step_timeout_seconds",
                caller_arg=step_timeout_seconds,
                has_caller_arg=step_timeout_seconds is not None,
            )["value"]
            fallback_timeout = _DEFAULT_BUDGETS.step_timeout_seconds
            return Budgets(
                max_bytes=int(res_bytes),
                max_steps=int(res_steps),
                step_timeout_seconds=fallback_timeout if res_timeout is None else int(res_timeout),
                max_records=int(res_records),
            )

    def resolve_half_life_days(self, caller_arg: float | None = None) -> float:
        """Resolve memory decay half-life days through the 4-tier settings precedence."""
        res = self.resolve("compose.half_life_days", caller_arg=caller_arg, has_caller_arg=caller_arg is not None)
        return float(res["value"])

    def resolve_policy(
        self,
        *,
        max_bytes: int | None = None,
        max_steps: int | None = None,
        step_timeout_seconds: int | None = None,
        half_life_days: float | None = None,
    ) -> RuntimePolicy:
        """Resolve cohesive Budgets + half_life_days through 4-tier settings precedence."""
        return RuntimePolicy(
            budgets=self.resolve_budgets(
                max_bytes=max_bytes,
                max_steps=max_steps,
                step_timeout_seconds=step_timeout_seconds,
            ),
            half_life_days=self.resolve_half_life_days(half_life_days),
        )

    @classmethod
    def coerce_policy(
        cls,
        settings: SettingsRegistry | None = None,
        *,
        budgets: Budgets | None = None,
        half_life_days: float | None = None,
    ) -> RuntimePolicy:
        """Resolve an authoritative RuntimePolicy from optional SettingsRegistry and caller overrides."""
        if settings is not None:
            eff_budgets = budgets if budgets is not None else settings.resolve_budgets()
            eff_hl = settings.resolve_half_life_days(half_life_days)
            return RuntimePolicy(budgets=eff_budgets, half_life_days=eff_hl)
        eff_budgets = budgets if budgets is not None else Budgets()
        eff_hl = float(14.0 if half_life_days is None else half_life_days)
        return RuntimePolicy(budgets=eff_budgets, half_life_days=eff_hl)

    def resolve(self, setting_id: str, *, caller_arg: Any = None, has_caller_arg: bool = False) -> dict[str, Any]:
        """Resolve effective setting value + source across 4 strict precedence tiers."""
        with self._lock:
            spec = self._specs.get(setting_id)
            if spec is None:
                raise ComposeFailure("selection", f"Unknown setting {setting_id!r}", operation="resolve_setting")
            if has_caller_arg:
                return {"value": spec.validate(caller_arg), "source": "caller_argument"}
            if setting_id in self._runtime_overrides:
                return {"value": self._runtime_overrides[setting_id], "source": "runtime"}
            if setting_id in self._launch_values:
                return {"value": self._launch_values[setting_id], "source": "launch_env"}
            return {"value": spec.default_value, "source": "default"}

    def inspect_settings(self, *, setting_ids: Sequence[str] | None = None) -> dict[str, Any]:
        with self._lock:
            keys = list(setting_ids) if setting_ids is not None else sorted(self._specs)
            for k in keys:
                if k not in self._specs:
                    raise ComposeFailure("selection", f"Unknown setting {k!r}", operation="inspect_settings")
            items = []
            for k in keys:
                spec = self._specs[k]
                resolved = self.resolve(k)
                items.append({
                    "setting": k,
                    "effective_value": resolved["value"],
                    "source": resolved["source"],
                    "default_value": spec.default_value,
                    "launch_value": self._launch_values.get(k, spec.default_value),
                    "env_var": spec.env_var,
                    "min_val": spec.min_val,
                    "max_val": spec.max_val,
                    "allow_null": spec.allow_null,
                })
            return {"schema": RUNTIME_SETTINGS_SCHEMA, "revision": self._revision, "settings": items}

    def update_settings(
        self,
        changes: Sequence[dict[str, Any]],
        *,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """Atomically apply ``set`` / ``reset`` changes with compare-and-set revision validation."""
        with self._lock:
            if expected_revision is not None and int(expected_revision) != self._revision:
                raise ComposeFailure(
                    "conflict",
                    f"Revision mismatch: expected {expected_revision}, current {self._revision}",
                    operation="update_settings",
                )
            if not changes:
                return {"revision": self._revision, "applied": 0}

            seen: set[str] = set()
            staged_ops: list[tuple[str, str, Any]] = []
            for ch in changes:
                if not isinstance(ch, dict):
                    raise ComposeFailure("malformed", "Each change entry must be a JSON object", operation="update_settings")
                sid = str(ch.get("setting") or "").strip()
                action = str(ch.get("action") or "").strip().lower()
                spec = self._specs.get(sid)
                if spec is None:
                    raise ComposeFailure("selection", f"Unknown setting {sid!r}", operation="update_settings")
                if sid in seen:
                    raise ComposeFailure("conflict", f"Duplicate setting {sid!r} in atomic batch", operation="update_settings")
                seen.add(sid)
                if action == "set":
                    val = spec.validate(ch.get("value"))
                    staged_ops.append((sid, "set", val))
                elif action == "reset":
                    staged_ops.append((sid, "reset", None))
                else:
                    raise ComposeFailure("selection", f"Unsupported action {action!r}; use 'set' or 'reset'", operation="update_settings")

            # Validate entire batch above before mutating self._runtime_overrides
            changed_state = False
            for sid, action, val in staged_ops:
                if action == "set":
                    already_set = sid in self._runtime_overrides and self._runtime_overrides[sid] == val
                    if not already_set:
                        changed_state = True
                    self._runtime_overrides[sid] = val
                elif action == "reset":
                    if sid in self._runtime_overrides:
                        del self._runtime_overrides[sid]
                        changed_state = True

            if changed_state:
                self._revision += 1
            return {"schema": RUNTIME_SETTINGS_SCHEMA, "revision": self._revision, "applied": len(staged_ops)}


__all__ = ["DEFAULT_SETTING_SPECS", "RUNTIME_SETTINGS_SCHEMA", "RuntimePolicy", "SettingSpec", "SettingsRegistry"]
