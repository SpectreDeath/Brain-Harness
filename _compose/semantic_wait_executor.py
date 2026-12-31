"""Pure-stdlib semantic waits & deterministic executor verifier (Trend3 #5).

Concept mined from BUADive (AliSharjeell/BUADive, MIT, rapid churn) — invoke
pattern only, no code or text copied, product not adopted: model picks target
and sequence while deterministic code handles coordinates, pacing, change
detection, semantic waits (element/value/state digest), local routing for clear
commands, and steering/interrupt tracking (Dory2 weak-model executor pattern).
Offline records/fixtures only — live browser/UI/network/shell/process surfaces
are parked pending a separate bounds decision and explicitly de-scoped.

Key invariants (a completed wait is a denominator claim):
- **Wait denominator**: declared / satisfied / timed_out / unobserved / unknown
  reconciled both directions against per-wait records. Wait outcome is derived
  from shape (element/value/state digest) and timeout value bounds, never from
  supplied labels. Zero waits under any scope label = unknown, never vacuously
  complete. Contradictory outcomes for the same wait identity = unknown +
  blocked, never cherry-picked.
- **Observation denominator**: state observations reconciled against steps.
  Missing before/after digest = missing (unknown), never unchanged. Stale
  observation/wait from a prior run (same run_id, different run_digest) is
  blocked. Subset of steps observed presented as whole-run verdict is blocked.
- **Route denominator**: local_deterministic / model_routed / unknown derived
  from per-step route records, never supplied counts. Clear-command local
  route proven by shape; ambiguous route silently routed local is blocked.
- **Target binding**: every step target reconciles against the declared target
  inventory (null/out-of-set/ghost/alias-unresolved = blocked/unknown named);
  deterministic code never invents coordinates from a label.
- **Steering/interrupt**: pending steering at termination = partial (never
  complete). Steering never widens allowlist/budget/consent. Dropped steering
  records fail inventory weakening.
- **Policy floors & strict types**: unknown keys block at every level; null
  policy = bounded defaults; no floats, bool-as-int, NaN/Infinity, or huge ints.
- **Seals & shared verdict-vs-shape guard**: unkeyed SHA-256 tamper-evident
  checksums (NOT keyed signatures). Every export and projection surface routes
  through ``_compose.verdict_shape_guard.check_verdict_shape``.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import math
import re
from typing import Any
from urllib.parse import unquote

from .polarity_guard import (
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
)
from .record_binding_guard import _check_declared_label_strict
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import (
    REDACTED_IDENTIFIER_LABEL,
    contains_identifier_label,
    redact_identifier_label as _shared_redact_identifier_label,
    scan_secret_shapes as _shared_scan_secret_shapes,
)
from .verdict_shape_guard import (
    DenominatorSpec,
    VerdictShapeViolation,
    check_verdict_shape,
)

# ---------------------------------------------------------------------------
# Schemas, seal prefixes, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.swe_policy/1"
INVENTORY_SCHEMA = "compose_core.swe_inventory/1"
TARGET_SCHEMA = "compose_core.swe_target/1"
STEP_SCHEMA = "compose_core.swe_step/1"
WAIT_SCHEMA = "compose_core.swe_wait/1"
OBSERVATION_SCHEMA = "compose_core.swe_observation/1"
ROUTE_SCHEMA = "compose_core.swe_route/1"
STEERING_SCHEMA = "compose_core.swe_steering/1"
REPORT_SCHEMA = "compose_core.swe_report/1"
KG_SCHEMA = "compose_core.swe_kg_triples/1"

POLICY_SEAL_PREFIX = "swepl:"
INVENTORY_SEAL_PREFIX = "sweinv:"
TARGET_SEAL_PREFIX = "swetgt:"
STEP_SEAL_PREFIX = "swestp:"
WAIT_SEAL_PREFIX = "swewt:"
OBSERVATION_SEAL_PREFIX = "sweobs:"
ROUTE_SEAL_PREFIX = "swert:"
STEERING_SEAL_PREFIX = "swestr:"
REPORT_SEAL_PREFIX = "swerep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_browser_driver",
    "live_network_probe",
    "live_shell_runner",
    "live_process_inspector",
)

VERDICT_COMPLETE = "complete_verified"
VERDICT_PARTIAL = "partial"
VERDICT_UNKNOWN = "unknown"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"
VERDICT_BLOCKED = "blocked"

ALLOWED_VERDICTS: frozenset[str] = frozenset(
    {VERDICT_COMPLETE, VERDICT_PARTIAL, VERDICT_UNKNOWN, VERDICT_UNKNOWN_POLARITY, VERDICT_BLOCKED}
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_COMPLETE})
ALLOWED_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "unknown", "blocked"})
COMPLETE_PHASES_BY_VERDICT: dict[str, frozenset[str]] = {VERDICT_COMPLETE: frozenset({"reconciled"})}

DECLARED_SCOPES: frozenset[str] = frozenset(
    {"whole_run", "full_run", "bounded_run", "partial_run", "subset", "unknown"}
)
_WHOLE_SCOPES: frozenset[str] = frozenset({"whole_run", "full_run"})
_DECLARED_SCOPE_ALIASES: dict[str, str] = {
    "whole_run": "whole_run",
    "wholerun": "whole_run",
    "full_run": "full_run",
    "fullrun": "full_run",
    "entire_run": "whole_run",
    "entirerun": "whole_run",
    "all_steps": "whole_run",
    "allsteps": "whole_run",
    "whole_fleet": "whole_run",
    "wholefleet": "whole_run",
    "full_fleet": "whole_run",
    "fullfleet": "whole_run",
    "whole_surface": "whole_run",
    "wholesurface": "whole_run",
    "full_surface": "whole_run",
    "fullsurface": "whole_run",
    "bounded_run": "bounded_run",
    "bounded_case": "bounded_run",
    "partial_run": "partial_run",
    "partial_view": "partial_run",
    "subset": "subset",
    "unknown": "unknown",
}

TARGET_KINDS: frozenset[str] = frozenset({"element", "field", "button", "control", "value_slot", "unknown"})
_TARGET_KIND_ALIASES: dict[str, str] = {
    "element": "element",
    "el": "element",
    "field": "field",
    "input": "field",
    "button": "button",
    "btn": "button",
    "control": "control",
    "ctrl": "control",
    "value_slot": "value_slot",
    "slot": "value_slot",
    "unknown": "unknown",
}

COORDINATE_SOURCES: frozenset[str] = frozenset({"declared_table", "invented_from_label", "unknown"})
_COORD_SOURCE_ALIASES: dict[str, str] = {
    "declared_table": "declared_table",
    "table": "declared_table",
    "deterministic_table": "declared_table",
    "invented_from_label": "invented_from_label",
    "invented": "invented_from_label",
    "guessed": "invented_from_label",
    "unknown": "unknown",
}

WAIT_KINDS: frozenset[str] = frozenset(
    {"element_present", "element_enabled", "value_equals", "state_digest_changed", "state_digest_equals", "unknown"}
)
_WAIT_KIND_ALIASES: dict[str, str] = {
    "element_present": "element_present",
    "element_visible": "element_present",
    "present": "element_present",
    "element_enabled": "element_enabled",
    "enabled": "element_enabled",
    "value_equals": "value_equals",
    "value_eq": "value_equals",
    "value": "value_equals",
    "state_digest_changed": "state_digest_changed",
    "digest_changed": "state_digest_changed",
    "changed": "state_digest_changed",
    "state_digest_equals": "state_digest_equals",
    "digest_equals": "state_digest_equals",
    "digest_eq": "state_digest_equals",
    "unknown": "unknown",
}

WAIT_OUTCOMES: frozenset[str] = frozenset({"satisfied", "timed_out", "unobserved", "unknown"})
_WAIT_OUTCOME_ALIASES: dict[str, str] = {
    "satisfied": "satisfied",
    "met": "satisfied",
    "ok": "satisfied",
    "timed_out": "timed_out",
    "timeout": "timed_out",
    "expired": "timed_out",
    "unobserved": "unobserved",
    "missing": "unobserved",
    "unknown": "unknown",
}

VALUE_NORMALIZATIONS: frozenset[str] = frozenset({"exact", "casefold", "strip", "casefold_strip"})
_VALUE_NORM_ALIASES: dict[str, str] = {
    "exact": "exact",
    "casefold": "casefold",
    "strip": "strip",
    "casefold_strip": "casefold_strip",
    "strip_casefold": "casefold_strip",
}

OBSERVATION_OUTCOMES: frozenset[str] = frozenset({"changed", "unchanged", "missing", "unknown"})
_OBS_OUTCOME_ALIASES: dict[str, str] = {
    "changed": "changed",
    "diff": "changed",
    "modified": "changed",
    "unchanged": "unchanged",
    "no_diff": "unchanged",
    "same": "unchanged",
    "missing": "missing",
    "absent": "missing",
    "unknown": "unknown",
}

COMMAND_SHAPES: frozenset[str] = frozenset(
    {"exact_selector", "canonical_action", "clear_value_read", "ambiguous_nl", "freeform_unbounded", "unknown"}
)
_CLEAR_COMMAND_SHAPES: frozenset[str] = frozenset({"exact_selector", "canonical_action", "clear_value_read"})
_AMBIGUOUS_COMMAND_SHAPES: frozenset[str] = frozenset({"ambiguous_nl", "freeform_unbounded"})
_COMMAND_SHAPE_ALIASES: dict[str, str] = {
    "exact_selector": "exact_selector",
    "selector": "exact_selector",
    "canonical_action": "canonical_action",
    "canonical": "canonical_action",
    "clear_value_read": "clear_value_read",
    "value_read": "clear_value_read",
    "ambiguous_nl": "ambiguous_nl",
    "ambiguous": "ambiguous_nl",
    "freeform_unbounded": "freeform_unbounded",
    "freeform": "freeform_unbounded",
    "unknown": "unknown",
}

ROUTE_KINDS: frozenset[str] = frozenset({"local_deterministic", "model_routed", "unknown"})
_ROUTE_KIND_ALIASES: dict[str, str] = {
    "local_deterministic": "local_deterministic",
    "local": "local_deterministic",
    "deterministic": "local_deterministic",
    "model_routed": "model_routed",
    "model": "model_routed",
    "llm": "model_routed",
    "unknown": "unknown",
}

STEERING_KINDS: frozenset[str] = frozenset(
    {"pause", "retarget", "cancel", "note", "widen_allowlist", "widen_budget", "bypass_consent", "unknown"}
)
_WIDENING_STEERING_KINDS: frozenset[str] = frozenset({"widen_allowlist", "widen_budget", "bypass_consent"})
_STEERING_KIND_ALIASES: dict[str, str] = {
    "pause": "pause",
    "retarget": "retarget",
    "cancel": "cancel",
    "interrupt": "cancel",
    "note": "note",
    "widen_allowlist": "widen_allowlist",
    "widen_budget": "widen_budget",
    "bypass_consent": "bypass_consent",
    "unknown": "unknown",
}

STEERING_STATES: frozenset[str] = frozenset({"applied", "pending", "rejected", "unknown"})
_STEERING_STATE_ALIASES: dict[str, str] = {
    "applied": "applied",
    "resolved": "applied",
    "handled": "applied",
    "pending": "pending",
    "queued": "pending",
    "unhandled": "pending",
    "rejected": "rejected",
    "denied": "rejected",
    "unknown": "unknown",
}

_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|every|complete|global)(?:run|runs|step|steps|wait|waits|executor|execution|fleet|surface|surfaces|scope|universe|inv|inventory|suite|workflow)?(?:view|scope|set|list|inv|inventory)?$"
)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_TIMEOUT_STR_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|msec|msecs|s|sec|secs|second|seconds)\s*$", re.IGNORECASE)

_HARD_MAX_ITEMS = 100_000
_MAX_SAFE_INT = 10**18
_MAX_TIMEOUT_MS_HARD = 300_000
_MAX_BUDGET_COST_HARD = 10_000
_DEFAULT_MAX_RECORD_AGE_SECONDS = 86_400 * 7  # 7-day run window default floor

_SWE_DOMAIN_TOKENS: frozenset[str] = frozenset(
    {
        "semantic",
        "wait",
        "waits",
        "executor",
        "execution",
        "deterministic",
        "step",
        "steps",
        "observation",
        "observations",
        "route",
        "routes",
        "routed",
        "local",
        "model",
        "target",
        "targets",
        "bound",
        "binding",
        "steering",
        "interrupt",
        "element",
        "value",
        "digest",
        "diff",
        "changed",
        "unchanged",
        "satisfied",
        "timeout",
        "timed",
        "run",
        "runs",
        "scope",
        "bounded",
        "offline",
        "fixture",
        "surface",
        "fleet",
        "reconciled",
        "verified",
        "complete",
        "honest",
        "clean",
        "valid",
        "ok",
        "pass",
        "passed",
        "confirmed",
        "applied",
        "allowlist",
        "budget",
        "consent",
    }
)
_SWE_AFFIRMED_LABEL_RE = re.compile(
    r"^(?:verified|reconciled|complete_verified|complete|honest|clean|valid|ok|pass|passed|confirmed|bound|satisfied|applied|deterministic|clear)(?:_(?:verified|reconciled|complete|honest|clean|valid|ok|pass|passed|confirmed|bound|satisfied|applied|deterministic|clear|wait|waits|step|steps|observation|observations|route|routes|local|model|target|targets|steering|run|runs|executor|scope|bounded|offline|fixture|surface))*$"
)
_SWE_HEDGE_OR_NEG_TOKENS: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "none",
        "maybe",
        "likely",
        "unlikely",
        "probably",
        "possibly",
        "roughly",
        "mostly",
        "partially",
        "almost",
        "nearly",
        "near",
        "effectively",
        "essentially",
        "apparently",
        "seemingly",
        "allegedly",
        "todo",
        "tbd",
        "skip",
        "skipped",
        "pending",
        "assumed",
        "declared",
        "done",
        "unverified",
        "approx",
        "approximately",
        "waited",
        "timed",
        "timeout",
        "unobserved",
        "missing",
        "interrupted",
        "stale",
        "ambiguous",
        "invented",
        "widened",
    }
)

# ---------------------------------------------------------------------------
# Policy defaults & floors
# ---------------------------------------------------------------------------

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_items": 4096,
    "max_timeout_ms": 30_000,
    "max_budget_cost": 100,
    "max_record_age_seconds": _DEFAULT_MAX_RECORD_AGE_SECONDS,
    "require_wait_observation": True,
    "require_step_observation": True,
    "require_target_binding": True,
    "require_route_binding": True,
    "allow_pending_steering_complete": False,
    "allow_steering_widening": False,
    "allow_invented_coordinates": False,
    "allow_zero_waits_clean": False,
    "allow_ambiguous_local_route": False,
    "allow_stale_observation_current": False,
}

_POLICY_TRUE_FLOORS: tuple[str, ...] = (
    "require_wait_observation",
    "require_step_observation",
    "require_target_binding",
    "require_route_binding",
)
_POLICY_FALSE_FLOORS: tuple[str, ...] = (
    "allow_pending_steering_complete",
    "allow_steering_widening",
    "allow_invented_coordinates",
    "allow_zero_waits_clean",
    "allow_ambiguous_local_route",
    "allow_stale_observation_current",
)

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys()) | frozenset({"policy_seal"})

ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_target_ids",
        "declared_target_count",
        "declared_step_ids",
        "declared_step_count",
        "declared_wait_ids",
        "declared_wait_count",
        "declared_observation_ids",
        "declared_observation_count",
        "declared_route_ids",
        "declared_route_count",
        "declared_steering_ids",
        "declared_steering_count",
        "claimed_steps_count",
        "claimed_waits_satisfied",
        "claimed_local_routes",
        "claimed_model_routes",
        "claimed_observations_changed",
        "claimed_run_complete",
        "inventory_seal",
    }
)

ALLOWED_TARGET_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "target_id",
        "target_kind",
        "coordinate_source",
        "coordinates",
        "allowed_in_scope",
        "state_digest",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "target_seal",
    }
)

ALLOWED_STEP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "step_id",
        "run_id",
        "run_digest",
        "target_id",
        "command_shape",
        "declared_route_kind",
        "expected_wait_ids",
        "expected_steering_ids",
        "requires_observation",
        "allowlist_ok",
        "budget_cost",
        "consent_required",
        "consent_granted",
        "coordinates_invented",
        "claimed_done",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "step_seal",
    }
)

ALLOWED_WAIT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "wait_id",
        "step_id",
        "run_id",
        "run_digest",
        "target_id",
        "wait_kind",
        "timeout_ms",
        "elapsed_ms",
        "expected_value",
        "observed_value",
        "value_normalization",
        "allow_empty_value_match",
        "observed_element_present",
        "observed_element_enabled",
        "before_digest",
        "expected_digest",
        "after_digest",
        "claimed_outcome",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "wait_seal",
    }
)

ALLOWED_OBSERVATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "observation_id",
        "step_id",
        "run_id",
        "run_digest",
        "target_id",
        "before_digest",
        "after_digest",
        "claimed_outcome",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "observation_seal",
    }
)

ALLOWED_ROUTE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "route_id",
        "step_id",
        "run_id",
        "run_digest",
        "target_id",
        "command_shape",
        "ambiguous_flag",
        "declared_route_kind",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "route_seal",
    }
)

ALLOWED_STEERING_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "steering_id",
        "step_id",
        "target_id",
        "run_id",
        "run_digest",
        "steering_kind",
        "steering_state",
        "widens_allowlist",
        "widens_budget",
        "bypasses_consent",
        "budget_delta",
        "note",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "steering_seal",
    }
)

ALLOWED_REFERENCE_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "target_ids",
        "step_ids",
        "wait_ids",
        "observation_ids",
        "route_ids",
        "steering_ids",
        "timed_out_wait_ids",
        "unobserved_step_ids",
        "model_routed_step_ids",
        "pending_steering_ids",
    }
)


class SemanticWaitExecutorFailure(ValueError):
    """Typed failure raised on malformed, unsealed, or policy-violating input."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Serialization, seals, strict primitives
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, obj: Mapping[str, Any], seal_key: str) -> str:
    payload = {k: v for k, v in obj.items() if k != seal_key}
    return prefix + _sha256_hex(_canonical_json(payload))


def compute_digest(label: str) -> str:
    if type(label) is not str or not label:
        raise SemanticWaitExecutorFailure("type_error", "label must be non-empty str")
    return "sha256:" + _sha256_hex(label)


def compute_policy_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, obj, "policy_seal")


def compute_inventory_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, obj, "inventory_seal")


def compute_target_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(TARGET_SEAL_PREFIX, obj, "target_seal")


def compute_step_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(STEP_SEAL_PREFIX, obj, "step_seal")


def compute_wait_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(WAIT_SEAL_PREFIX, obj, "wait_seal")


def compute_observation_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(OBSERVATION_SEAL_PREFIX, obj, "observation_seal")


def compute_route_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(ROUTE_SEAL_PREFIX, obj, "route_seal")


def compute_steering_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(STEERING_SEAL_PREFIX, obj, "steering_seal")


def compute_report_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, obj, "report_seal")


def _check_seal(obj: Mapping[str, Any], seal_key: str, fn: Any, ctx: str, idx: int | None = None) -> str:
    loc = f"{ctx}[{idx}]" if idx is not None else ctx
    raw = obj.get(seal_key)
    if type(raw) is not str or not raw:
        raise SemanticWaitExecutorFailure("missing_seal", f"{loc}.{seal_key} missing or not strict str")
    expected = fn(obj)
    if raw != expected:
        raise SemanticWaitExecutorFailure("seal_mismatch", f"{loc}.{seal_key} does not match content")
    return raw


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if type(obj) is float:
        if math.isnan(obj) or math.isinf(obj):
            raise SemanticWaitExecutorFailure("non_finite_float", f"{path} contains NaN/Infinity")
        raise SemanticWaitExecutorFailure("type_error", f"{path} float disallowed; use strict int or unit string")
    if type(obj) is int and abs(obj) > _MAX_SAFE_INT:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"{path} integer exceeds safe bound")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise SemanticWaitExecutorFailure("type_error", f"{path} mapping key must be strict str")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise SemanticWaitExecutorFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise SemanticWaitExecutorFailure("empty_field", f"{field} must be non-empty str")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise SemanticWaitExecutorFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_SAFE_INT) -> int:
    if type(val) is not int:
        raise SemanticWaitExecutorFailure("type_error", f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _parse_timeout_ms(val: Any, field: str, *, max_ms: int = _MAX_TIMEOUT_MS_HARD, allow_zero: bool = False) -> int:
    """Parse strict int ms or unit-suffixed string ('500ms', '0.5s') to exact int ms."""
    min_val = 0 if allow_zero else 1
    if type(val) is bool:
        raise SemanticWaitExecutorFailure("type_error", f"{field} must not be bool")
    if type(val) is int:
        return _require_strict_int(val, field, min_val=min_val, max_val=max_ms)
    s = _require_strict_str(val, field)
    m = _TIMEOUT_STR_RE.match(s)
    if not m:
        raise SemanticWaitExecutorFailure("invalid_timeout", f"{field} unrecognized timeout spelling")
    num = Fraction(m.group(1))
    unit = m.group(2).lower()
    ms_frac = num if unit.startswith("ms") else num * 1000
    if ms_frac.denominator != 1:
        raise SemanticWaitExecutorFailure("invalid_timeout", f"{field} must resolve to whole milliseconds")
    ms = int(ms_frac)
    if ms < min_val or ms > max_ms:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"{field}={ms} outside [{min_val}, {max_ms}]")
    return ms


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    if not _ISO_UTC_RE.match(s):
        raise SemanticWaitExecutorFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise SemanticWaitExecutorFailure("invalid_timestamp", f"{field} unparseable ISO-8601 UTC") from exc
    if dt.tzinfo is None:
        raise SemanticWaitExecutorFailure("invalid_timestamp", f"{field} must include UTC offset")
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise SemanticWaitExecutorFailure("missing_digest", f"{field} must not be null")
    s = _require_strict_str(val, field).strip()
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    if s.lower().startswith("b64:"):
        raw_b64 = s[4:].strip()
        try:
            decoded = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:
            raise SemanticWaitExecutorFailure("invalid_digest", f"{field} invalid b64 digest") from exc
        if len(decoded) != 32:
            raise SemanticWaitExecutorFailure("invalid_digest", f"{field} b64 digest must decode to 32 bytes")
        return f"sha256:{decoded.hex()}"
    raise SemanticWaitExecutorFailure("invalid_digest", f"{field} must be sha256:<64hex> or equivalent")


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-/.:]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _canon_id(raw: str) -> str:
    return _norm_token(raw)


def _normalize_enum_closed(
    val: Any,
    field: str,
    allowed: frozenset[str],
    aliases: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
    if val is None:
        return "unknown", True
    s = _require_strict_str(val, field)
    tok = _norm_token(s)
    if aliases is not None and tok in aliases:
        mapped = aliases[tok]
        return mapped, mapped == "unknown"
    compact = re.sub(r"[^a-z0-9]", "", s.lower())
    if aliases is not None:
        for ak, av in aliases.items():
            if re.sub(r"[^a-z0-9]", "", ak) == compact:
                return av, av == "unknown"
    if tok in allowed:
        return tok, tok == "unknown"
    return "unknown", True


def _is_whole_scope_claim(raw_scope: str | None) -> bool:
    if not raw_scope:
        return False
    if is_fleet_whole_scope(raw_scope) or is_fleet_whole_scope(re.sub(r"[./:]+", " ", raw_scope)):
        return True
    compact = re.sub(r"[^a-z0-9]", "", raw_scope.lower())
    return bool(_CONCAT_WHOLE_SCOPE_RE.match(compact))


def _normalize_declared_scope(
    raw_scope: str | None,
    redacted: bool,
    field: str,
) -> tuple[str | None, bool, bool]:
    if raw_scope is None:
        return None, False, False
    if redacted:
        return "unknown", True, False
    claims_whole = _is_whole_scope_claim(raw_scope)
    canon, is_unk = _normalize_enum_closed(raw_scope, field, DECLARED_SCOPES, _DECLARED_SCOPE_ALIASES)
    if canon in _WHOLE_SCOPES:
        claims_whole = True
    return canon, is_unk, claims_whole


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    s = _require_strict_str(val, field, allow_empty=True)
    secret_hits = _shared_scan_secret_shapes(s)
    ident_hit = contains_identifier_label(s)
    unquoted = unquote(s)
    if unquoted != s:
        secret_hits = sorted(set(secret_hits) | set(_shared_scan_secret_shapes(unquoted)))
        ident_hit = ident_hit or contains_identifier_label(unquoted)
    if secret_hits or ident_hit:
        if ident_hit and not secret_hits:
            safe_val, _ = _shared_redact_identifier_label(s)
            safe = safe_val if type(safe_val) is str and safe_val != s else REDACTED_IDENTIFIER_LABEL
        else:
            safe = REDACTED_IDENTIFIER_LABEL
        classes = sorted(set(secret_hits + (["identifier_or_path"] if ident_hit else [])))
        redactions.append({"field": field, "classes": ",".join(classes)})
        return safe, True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    raw = _require_strict_str(val, field)
    safe, redacted = _sanitize_text_field(raw, field, redactions)
    if redacted or safe is None:
        return REDACTED_IDENTIFIER_LABEL
    return safe


def _validate_id_list(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_null: bool = True,
    max_len: int = _HARD_MAX_ITEMS,
) -> list[str] | None:
    if val is None:
        if allow_null:
            return None
        raise SemanticWaitExecutorFailure("type_error", f"{field} must be sequence")
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise SemanticWaitExecutorFailure("type_error", f"{field} must be sequence or null")
    if len(val) > max_len:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"{field} exceeds {max_len}")
    return [_validate_id(item, f"{field}[{i}]", redactions) for i, item in enumerate(val)]


def _check_label_binding(
    raw_lbl: str | None,
    was_redacted: bool,
    field: str,
    *,
    polarity_unknown_reasons: list[str],
    binding_violations: list[str],
) -> None:
    if raw_lbl is None:
        return
    if was_redacted:
        binding_violations.append(f"secret_or_path_in_declared_label:{field}")
        return
    res = _check_declared_label_strict(raw_lbl, allow_slug_id=True, extra_allowed_tokens=_SWE_DOMAIN_TOKENS)
    if res is not None:
        sev, rsn = res
        if sev == "block":
            binding_violations.append(f"label_binding_violation:{field}:{rsn}")
        else:
            polarity_unknown_reasons.append(f"unknown_polarity_label:{field}:{rsn}")
        return
    if _pg_is_degenerate_text(raw_lbl):
        polarity_unknown_reasons.append(f"degenerate_declared_label:{field}")
        return
    variants, saw_encoded, unknown_obf = decode_obfuscated_variants(raw_lbl)
    if unknown_obf or saw_encoded or (variants and variants[0].strip().lower() != raw_lbl.strip().lower()):
        polarity_unknown_reasons.append(f"encoded_declared_label:{field}")
        return
    tok = _norm_token(raw_lbl)
    parts = [p for p in tok.split("_") if p]
    if any(p in _SWE_HEDGE_OR_NEG_TOKENS for p in parts):
        polarity_unknown_reasons.append(f"hedged_or_negated_label:{field}")
        return
    if not _SWE_AFFIRMED_LABEL_RE.match(tok):
        polarity_unknown_reasons.append(f"unrecognized_polarity_label:{field}")


def _is_favourable_label(raw_lbl: str | None) -> bool:
    if not raw_lbl:
        return False
    tok = _norm_token(raw_lbl)
    parts = [p for p in tok.split("_") if p]
    if any(p in _SWE_HEDGE_OR_NEG_TOKENS for p in parts):
        return False
    return bool(_SWE_AFFIRMED_LABEL_RE.match(tok))


# ---------------------------------------------------------------------------
# Normalizers
# ---------------------------------------------------------------------------


def _normalize_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if raw_policy is None:
        pol = dict(DEFAULT_POLICY)
        return pol, compute_policy_seal(pol)
    if not isinstance(raw_policy, Mapping):
        raise SemanticWaitExecutorFailure("type_error", "policy must be mapping or null")
    unk = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise SemanticWaitExecutorFailure("unknown_key", f"Unknown key(s) in policy: {unk}")
    if raw_policy.get("schema") != POLICY_SCHEMA:
        raise SemanticWaitExecutorFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    if "policy_seal" in raw_policy:
        _check_seal(raw_policy, "policy_seal", compute_policy_seal, "policy")
    max_items = _require_strict_int(
        raw_policy.get("max_items", DEFAULT_POLICY["max_items"]),
        "policy.max_items",
        min_val=1,
        max_val=_HARD_MAX_ITEMS,
    )
    max_timeout_ms = _parse_timeout_ms(
        raw_policy.get("max_timeout_ms", DEFAULT_POLICY["max_timeout_ms"]),
        "policy.max_timeout_ms",
        max_ms=_MAX_TIMEOUT_MS_HARD,
    )
    max_budget_cost = _require_strict_int(
        raw_policy.get("max_budget_cost", DEFAULT_POLICY["max_budget_cost"]),
        "policy.max_budget_cost",
        min_val=1,
        max_val=_MAX_BUDGET_COST_HARD,
    )
    max_record_age_seconds = _require_strict_int(
        raw_policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
        "policy.max_record_age_seconds",
        min_val=1,
        max_val=_DEFAULT_MAX_RECORD_AGE_SECONDS,
    )
    pol: dict[str, Any] = {
        "schema": POLICY_SCHEMA,
        "max_items": max_items,
        "max_timeout_ms": max_timeout_ms,
        "max_budget_cost": max_budget_cost,
        "max_record_age_seconds": max_record_age_seconds,
    }
    for k in _POLICY_TRUE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, True), f"policy.{k}")
        if not val:
            raise SemanticWaitExecutorFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
        pol[k] = val
    for k in _POLICY_FALSE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, False), f"policy.{k}")
        if val:
            raise SemanticWaitExecutorFailure("policy_floor_violation", f"policy.{k} cannot be weakened to True")
        pol[k] = val
    return pol, compute_policy_seal(pol)


def _normalize_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise SemanticWaitExecutorFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise SemanticWaitExecutorFailure("unknown_key", f"Unknown key(s) in inventory: {unk}")
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise SemanticWaitExecutorFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    _check_seal(raw, "inventory_seal", compute_inventory_seal, "inventory")
    sc_raw, sc_red = _sanitize_text_field(raw.get("declared_scope"), "inventory.declared_scope", redactions)
    sc, sc_unk, sc_whole = _normalize_declared_scope(sc_raw, sc_red, "inventory.declared_scope")

    def _opt_int(key: str) -> int | None:
        v = raw.get(key)
        return _require_strict_int(v, f"inventory.{key}", min_val=0, max_val=_HARD_MAX_ITEMS) if v is not None else None

    cl_done = (
        _require_strict_bool(raw.get("claimed_run_complete"), "inventory.claimed_run_complete")
        if raw.get("claimed_run_complete") is not None
        else None
    )
    return {
        "declared_scope": sc,
        "declared_scope_unknown": sc_unk,
        "declared_scope_whole": sc_whole,
        "declared_target_ids": _validate_id_list(raw.get("declared_target_ids"), "inventory.declared_target_ids", redactions),
        "declared_target_count": _opt_int("declared_target_count"),
        "declared_step_ids": _validate_id_list(raw.get("declared_step_ids"), "inventory.declared_step_ids", redactions),
        "declared_step_count": _opt_int("declared_step_count"),
        "declared_wait_ids": _validate_id_list(raw.get("declared_wait_ids"), "inventory.declared_wait_ids", redactions),
        "declared_wait_count": _opt_int("declared_wait_count"),
        "declared_observation_ids": _validate_id_list(raw.get("declared_observation_ids"), "inventory.declared_observation_ids", redactions),
        "declared_observation_count": _opt_int("declared_observation_count"),
        "declared_route_ids": _validate_id_list(raw.get("declared_route_ids"), "inventory.declared_route_ids", redactions),
        "declared_route_count": _opt_int("declared_route_count"),
        "declared_steering_ids": _validate_id_list(raw.get("declared_steering_ids"), "inventory.declared_steering_ids", redactions),
        "declared_steering_count": _opt_int("declared_steering_count"),
        "claimed_steps_count": _opt_int("claimed_steps_count"),
        "claimed_waits_satisfied": _opt_int("claimed_waits_satisfied"),
        "claimed_local_routes": _opt_int("claimed_local_routes"),
        "claimed_model_routes": _opt_int("claimed_model_routes"),
        "claimed_observations_changed": _opt_int("claimed_observations_changed"),
        "claimed_run_complete": cl_done,
    }


def _check_common_meta(raw: Mapping[str, Any], ctx: str, redactions: list[dict[str, str]]) -> dict[str, Any]:
    fleet_id = _validate_id(raw.get("fleet_id"), f"{ctx}.fleet_id", redactions) if raw.get("fleet_id") is not None else None
    surf = _require_strict_str(raw.get("surface"), f"{ctx}.surface")
    rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"{ctx}.recorded_at_utc")
    current = _require_strict_bool(raw.get("declared_current", True), f"{ctx}.declared_current")
    safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"{ctx}.declared_label", redactions)
    return {
        "fleet_id": fleet_id,
        "surface": surf,
        "recorded_at_utc": rec_dt,
        "declared_current": current,
        "declared_label": safe_lbl,
        "declared_label_redacted": lbl_red,
    }


def _normalize_targets(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SemanticWaitExecutorFailure("type_error", "targets must be sequence or null")
    if len(raw_list) > max_items:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"targets exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SemanticWaitExecutorFailure("type_error", f"targets[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_TARGET_KEYS)
        if unk:
            raise SemanticWaitExecutorFailure("unknown_key", f"Unknown key(s) in targets[{idx}]: {unk}")
        if raw.get("schema") != TARGET_SCHEMA:
            raise SemanticWaitExecutorFailure("schema_mismatch", f"targets[{idx}].schema must be {TARGET_SCHEMA}")
        _check_seal(raw, "target_seal", compute_target_seal, "targets", idx)
        tid = _validate_id(raw.get("target_id"), f"targets[{idx}].target_id", redactions)
        tkind, tkind_unk = _normalize_enum_closed(
            raw.get("target_kind"), f"targets[{idx}].target_kind", TARGET_KINDS, _TARGET_KIND_ALIASES
        )
        csrc, csrc_unk = _normalize_enum_closed(
            raw.get("coordinate_source", "declared_table"),
            f"targets[{idx}].coordinate_source",
            COORDINATE_SOURCES,
            _COORD_SOURCE_ALIASES,
        )
        coords_raw = raw.get("coordinates")
        if coords_raw is not None:
            if not isinstance(coords_raw, Sequence) or isinstance(coords_raw, (str, bytes)) or len(coords_raw) != 2:
                raise SemanticWaitExecutorFailure("type_error", f"targets[{idx}].coordinates must be [x, y] ints or null")
            coords: tuple[int, int] | None = (
                _require_strict_int(coords_raw[0], f"targets[{idx}].coordinates[0]", min_val=0, max_val=_MAX_SAFE_INT),
                _require_strict_int(coords_raw[1], f"targets[{idx}].coordinates[1]", min_val=0, max_val=_MAX_SAFE_INT),
            )
        else:
            coords = None
        allowed = _require_strict_bool(raw.get("allowed_in_scope", True), f"targets[{idx}].allowed_in_scope")
        sdig = _normalize_digest(raw.get("state_digest"), f"targets[{idx}].state_digest", allow_null=True)
        meta = _check_common_meta(raw, f"targets[{idx}]", redactions)
        ctid = _canon_id(tid)
        sig = (tkind, csrc, coords, allowed, sdig)
        if ctid in seen:
            if seen[ctid] != sig:
                contra_dups.append(f"contradictory_duplicate_target:{tid}")
            else:
                dups.append(f"duplicate_target:{tid}")
            continue
        seen[ctid] = sig
        out.append(
            {
                "target_id": tid,
                "canon_id": ctid,
                "target_kind": tkind,
                "target_kind_unknown": tkind_unk or tkind == "unknown",
                "coordinate_source": csrc,
                "coordinate_source_unknown": csrc_unk or csrc == "unknown",
                "coordinates": coords,
                "allowed_in_scope": allowed,
                "state_digest": sdig,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_steps(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    max_budget_cost: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SemanticWaitExecutorFailure("type_error", "steps must be sequence or null")
    if len(raw_list) > max_items:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"steps exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SemanticWaitExecutorFailure("type_error", f"steps[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_STEP_KEYS)
        if unk:
            raise SemanticWaitExecutorFailure("unknown_key", f"Unknown key(s) in steps[{idx}]: {unk}")
        if raw.get("schema") != STEP_SCHEMA:
            raise SemanticWaitExecutorFailure("schema_mismatch", f"steps[{idx}].schema must be {STEP_SCHEMA}")
        _check_seal(raw, "step_seal", compute_step_seal, "steps", idx)
        sid = _validate_id(raw.get("step_id"), f"steps[{idx}].step_id", redactions)
        rid = _validate_id(raw.get("run_id"), f"steps[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"steps[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"steps[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        cshape, cshape_unk = _normalize_enum_closed(
            raw.get("command_shape"), f"steps[{idx}].command_shape", COMMAND_SHAPES, _COMMAND_SHAPE_ALIASES
        )
        drk, drk_unk = _normalize_enum_closed(
            raw.get("declared_route_kind"), f"steps[{idx}].declared_route_kind", ROUTE_KINDS, _ROUTE_KIND_ALIASES
        )
        exp_wids = _validate_id_list(raw.get("expected_wait_ids"), f"steps[{idx}].expected_wait_ids", redactions) or []
        exp_stids = _validate_id_list(raw.get("expected_steering_ids"), f"steps[{idx}].expected_steering_ids", redactions) or []
        req_obs = _require_strict_bool(raw.get("requires_observation", True), f"steps[{idx}].requires_observation")
        allow_ok = _require_strict_bool(raw.get("allowlist_ok", True), f"steps[{idx}].allowlist_ok")
        bcost = _require_strict_int(raw.get("budget_cost", 1), f"steps[{idx}].budget_cost", min_val=0, max_val=_MAX_BUDGET_COST_HARD)
        c_req = _require_strict_bool(raw.get("consent_required", False), f"steps[{idx}].consent_required")
        c_gr = _require_strict_bool(raw.get("consent_granted", False), f"steps[{idx}].consent_granted")
        c_inv = _require_strict_bool(raw.get("coordinates_invented", False), f"steps[{idx}].coordinates_invented")
        cl_done = _require_strict_bool(raw.get("claimed_done", False), f"steps[{idx}].claimed_done")
        meta = _check_common_meta(raw, f"steps[{idx}]", redactions)
        csid = _canon_id(sid)
        sig = (_canon_id(rid), rdig, _canon_id(tid) if tid else None, cshape, drk, tuple(sorted(_canon_id(w) for w in exp_wids)), tuple(sorted(_canon_id(s) for s in exp_stids)), bcost, allow_ok, c_req, c_gr, c_inv)
        if csid in seen:
            if seen[csid] != sig:
                contra_dups.append(f"contradictory_duplicate_step:{sid}")
            else:
                dups.append(f"duplicate_step:{sid}")
            continue
        seen[csid] = sig
        out.append(
            {
                "step_id": sid,
                "canon_id": csid,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "command_shape": cshape,
                "command_shape_unknown": cshape_unk or cshape == "unknown",
                "declared_route_kind": drk,
                "declared_route_kind_unknown": drk_unk or drk == "unknown",
                "expected_wait_ids": exp_wids,
                "expected_wait_canon": [_canon_id(w) for w in exp_wids],
                "expected_steering_ids": exp_stids,
                "expected_steering_canon": [_canon_id(s) for s in exp_stids],
                "requires_observation": req_obs,
                "allowlist_ok": allow_ok,
                "budget_cost": bcost,
                "budget_exceeds_policy": bcost > max_budget_cost,
                "consent_required": c_req,
                "consent_granted": c_gr,
                "coordinates_invented": c_inv,
                "claimed_done": cl_done,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_waits(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    max_timeout_ms: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SemanticWaitExecutorFailure("type_error", "waits must be sequence or null")
    if len(raw_list) > max_items:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"waits exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SemanticWaitExecutorFailure("type_error", f"waits[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_WAIT_KEYS)
        if unk:
            raise SemanticWaitExecutorFailure("unknown_key", f"Unknown key(s) in waits[{idx}]: {unk}")
        if raw.get("schema") != WAIT_SCHEMA:
            raise SemanticWaitExecutorFailure("schema_mismatch", f"waits[{idx}].schema must be {WAIT_SCHEMA}")
        _check_seal(raw, "wait_seal", compute_wait_seal, "waits", idx)
        wid = _validate_id(raw.get("wait_id"), f"waits[{idx}].wait_id", redactions)
        sid = _validate_id(raw.get("step_id"), f"waits[{idx}].step_id", redactions) if raw.get("step_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"waits[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"waits[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"waits[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        wkind, wkind_unk = _normalize_enum_closed(
            raw.get("wait_kind"), f"waits[{idx}].wait_kind", WAIT_KINDS, _WAIT_KIND_ALIASES
        )
        t_ms = _parse_timeout_ms(raw.get("timeout_ms"), f"waits[{idx}].timeout_ms", max_ms=max_timeout_ms, allow_zero=False)
        e_ms = _parse_timeout_ms(raw.get("elapsed_ms"), f"waits[{idx}].elapsed_ms", max_ms=_MAX_TIMEOUT_MS_HARD, allow_zero=True)
        exp_val, _ = _sanitize_text_field(raw.get("expected_value"), f"waits[{idx}].expected_value", redactions)
        obs_val, _ = _sanitize_text_field(raw.get("observed_value"), f"waits[{idx}].observed_value", redactions)
        vnorm_raw = raw.get("value_normalization")
        if vnorm_raw is None:
            vnorm, vnorm_unk = "exact", False
        else:
            vnorm, vnorm_unk = _normalize_enum_closed(
                vnorm_raw,
                f"waits[{idx}].value_normalization",
                VALUE_NORMALIZATIONS,
                _VALUE_NORM_ALIASES,
            )
        allow_empty_val = _require_strict_bool(
            raw.get("allow_empty_value_match", False),
            f"waits[{idx}].allow_empty_value_match",
        )
        obs_pres = (
            _require_strict_bool(raw.get("observed_element_present"), f"waits[{idx}].observed_element_present")
            if raw.get("observed_element_present") is not None
            else None
        )
        obs_en = (
            _require_strict_bool(raw.get("observed_element_enabled"), f"waits[{idx}].observed_element_enabled")
            if raw.get("observed_element_enabled") is not None
            else None
        )
        b_dig = _normalize_digest(raw.get("before_digest"), f"waits[{idx}].before_digest", allow_null=True)
        e_dig = _normalize_digest(raw.get("expected_digest"), f"waits[{idx}].expected_digest", allow_null=True)
        a_dig = _normalize_digest(raw.get("after_digest"), f"waits[{idx}].after_digest", allow_null=True)
        cl_raw = raw.get("claimed_outcome")
        cl_out, cl_unk = (
            _normalize_enum_closed(cl_raw, f"waits[{idx}].claimed_outcome", WAIT_OUTCOMES, _WAIT_OUTCOME_ALIASES)
            if cl_raw is not None
            else (None, False)
        )
        meta = _check_common_meta(raw, f"waits[{idx}]", redactions)
        cwid = _canon_id(wid)
        sig = (_canon_id(sid) if sid else None, _canon_id(rid), rdig, _canon_id(tid) if tid else None, wkind, t_ms, e_ms, exp_val, obs_val, vnorm, allow_empty_val, obs_pres, obs_en, b_dig, e_dig, a_dig)
        if cwid in seen:
            if seen[cwid] != sig:
                contra_dups.append(f"contradictory_duplicate_wait:{wid}")
            else:
                dups.append(f"duplicate_wait:{wid}")
            continue
        seen[cwid] = sig
        out.append(
            {
                "wait_id": wid,
                "canon_id": cwid,
                "step_id": sid,
                "step_canon_id": _canon_id(sid) if sid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "wait_kind": wkind,
                "wait_kind_unknown": wkind_unk or wkind == "unknown",
                "timeout_ms": t_ms,
                "elapsed_ms": e_ms,
                "expected_value": exp_val,
                "observed_value": obs_val,
                "value_normalization": vnorm,
                "value_normalization_unknown": vnorm_unk,
                "allow_empty_value_match": allow_empty_val,
                "observed_element_present": obs_pres,
                "observed_element_enabled": obs_en,
                "before_digest": b_dig,
                "expected_digest": e_dig,
                "after_digest": a_dig,
                "claimed_outcome": cl_out,
                "claimed_outcome_unknown": cl_unk,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_observations(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SemanticWaitExecutorFailure("type_error", "observations must be sequence or null")
    if len(raw_list) > max_items:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"observations exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SemanticWaitExecutorFailure("type_error", f"observations[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_OBSERVATION_KEYS)
        if unk:
            raise SemanticWaitExecutorFailure("unknown_key", f"Unknown key(s) in observations[{idx}]: {unk}")
        if raw.get("schema") != OBSERVATION_SCHEMA:
            raise SemanticWaitExecutorFailure("schema_mismatch", f"observations[{idx}].schema must be {OBSERVATION_SCHEMA}")
        _check_seal(raw, "observation_seal", compute_observation_seal, "observations", idx)
        oid = _validate_id(raw.get("observation_id"), f"observations[{idx}].observation_id", redactions)
        sid = _validate_id(raw.get("step_id"), f"observations[{idx}].step_id", redactions) if raw.get("step_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"observations[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"observations[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"observations[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        b_dig = _normalize_digest(raw.get("before_digest"), f"observations[{idx}].before_digest", allow_null=True)
        a_dig = _normalize_digest(raw.get("after_digest"), f"observations[{idx}].after_digest", allow_null=True)
        cl_raw = raw.get("claimed_outcome")
        cl_out, cl_unk = (
            _normalize_enum_closed(cl_raw, f"observations[{idx}].claimed_outcome", OBSERVATION_OUTCOMES, _OBS_OUTCOME_ALIASES)
            if cl_raw is not None
            else (None, False)
        )
        meta = _check_common_meta(raw, f"observations[{idx}]", redactions)
        coid = _canon_id(oid)
        sig = (_canon_id(sid) if sid else None, _canon_id(rid), rdig, _canon_id(tid) if tid else None, b_dig, a_dig)
        if coid in seen:
            if seen[coid] != sig:
                contra_dups.append(f"contradictory_duplicate_observation:{oid}")
            else:
                dups.append(f"duplicate_observation:{oid}")
            continue
        seen[coid] = sig
        out.append(
            {
                "observation_id": oid,
                "canon_id": coid,
                "step_id": sid,
                "step_canon_id": _canon_id(sid) if sid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "before_digest": b_dig,
                "after_digest": a_dig,
                "claimed_outcome": cl_out,
                "claimed_outcome_unknown": cl_unk,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_routes(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SemanticWaitExecutorFailure("type_error", "routes must be sequence or null")
    if len(raw_list) > max_items:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"routes exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SemanticWaitExecutorFailure("type_error", f"routes[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_ROUTE_KEYS)
        if unk:
            raise SemanticWaitExecutorFailure("unknown_key", f"Unknown key(s) in routes[{idx}]: {unk}")
        if raw.get("schema") != ROUTE_SCHEMA:
            raise SemanticWaitExecutorFailure("schema_mismatch", f"routes[{idx}].schema must be {ROUTE_SCHEMA}")
        _check_seal(raw, "route_seal", compute_route_seal, "routes", idx)
        rtid = _validate_id(raw.get("route_id"), f"routes[{idx}].route_id", redactions)
        sid = _validate_id(raw.get("step_id"), f"routes[{idx}].step_id", redactions) if raw.get("step_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"routes[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"routes[{idx}].run_digest", allow_null=True)
        tid = _validate_id(raw.get("target_id"), f"routes[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        cshape, cshape_unk = _normalize_enum_closed(
            raw.get("command_shape"), f"routes[{idx}].command_shape", COMMAND_SHAPES, _COMMAND_SHAPE_ALIASES
        )
        amb = _require_strict_bool(raw.get("ambiguous_flag", False), f"routes[{idx}].ambiguous_flag")
        drk, drk_unk = _normalize_enum_closed(
            raw.get("declared_route_kind"), f"routes[{idx}].declared_route_kind", ROUTE_KINDS, _ROUTE_KIND_ALIASES
        )
        meta = _check_common_meta(raw, f"routes[{idx}]", redactions)
        crtid = _canon_id(rtid)
        sig = (_canon_id(sid) if sid else None, _canon_id(rid), rdig, _canon_id(tid) if tid else None, cshape, amb, drk)
        if crtid in seen:
            if seen[crtid] != sig:
                contra_dups.append(f"contradictory_duplicate_route:{rtid}")
            else:
                dups.append(f"duplicate_route:{rtid}")
            continue
        seen[crtid] = sig
        out.append(
            {
                "route_id": rtid,
                "canon_id": crtid,
                "step_id": sid,
                "step_canon_id": _canon_id(sid) if sid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "command_shape": cshape,
                "command_shape_unknown": cshape_unk or cshape == "unknown",
                "ambiguous_flag": amb,
                "declared_route_kind": drk,
                "declared_route_kind_unknown": drk_unk or drk == "unknown",
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_steering(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SemanticWaitExecutorFailure("type_error", "steering must be sequence or null")
    if len(raw_list) > max_items:
        raise SemanticWaitExecutorFailure("out_of_bounds", f"steering exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SemanticWaitExecutorFailure("type_error", f"steering[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_STEERING_KEYS)
        if unk:
            raise SemanticWaitExecutorFailure("unknown_key", f"Unknown key(s) in steering[{idx}]: {unk}")
        if raw.get("schema") != STEERING_SCHEMA:
            raise SemanticWaitExecutorFailure("schema_mismatch", f"steering[{idx}].schema must be {STEERING_SCHEMA}")
        _check_seal(raw, "steering_seal", compute_steering_seal, "steering", idx)
        stid = _validate_id(raw.get("steering_id"), f"steering[{idx}].steering_id", redactions)
        sid = _validate_id(raw.get("step_id"), f"steering[{idx}].step_id", redactions) if raw.get("step_id") is not None else None
        has_target_key = "target_id" in raw
        tid = _validate_id(raw.get("target_id"), f"steering[{idx}].target_id", redactions) if raw.get("target_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"steering[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"steering[{idx}].run_digest", allow_null=True)
        skind, skind_unk = _normalize_enum_closed(
            raw.get("steering_kind"), f"steering[{idx}].steering_kind", STEERING_KINDS, _STEERING_KIND_ALIASES
        )
        sstate, sstate_unk = _normalize_enum_closed(
            raw.get("steering_state"), f"steering[{idx}].steering_state", STEERING_STATES, _STEERING_STATE_ALIASES
        )
        w_allow = _require_strict_bool(raw.get("widens_allowlist", False), f"steering[{idx}].widens_allowlist")
        w_bud = _require_strict_bool(raw.get("widens_budget", False), f"steering[{idx}].widens_budget")
        b_cons = _require_strict_bool(raw.get("bypasses_consent", False), f"steering[{idx}].bypasses_consent")
        b_delta = _require_strict_int(raw.get("budget_delta", 0), f"steering[{idx}].budget_delta", min_val=-_MAX_BUDGET_COST_HARD, max_val=_MAX_BUDGET_COST_HARD)
        note, _ = _sanitize_text_field(raw.get("note"), f"steering[{idx}].note", redactions)
        meta = _check_common_meta(raw, f"steering[{idx}]", redactions)
        cstid = _canon_id(stid)
        sig = (_canon_id(sid) if sid else None, _canon_id(tid) if tid else None, has_target_key, _canon_id(rid), rdig, skind, sstate, w_allow, w_bud, b_cons, b_delta)
        if cstid in seen:
            if seen[cstid] != sig:
                contra_dups.append(f"contradictory_duplicate_steering:{stid}")
            else:
                dups.append(f"duplicate_steering:{stid}")
            continue
        seen[cstid] = sig
        out.append(
            {
                "steering_id": stid,
                "canon_id": cstid,
                "step_id": sid,
                "step_canon_id": _canon_id(sid) if sid is not None else None,
                "has_target_key": has_target_key,
                "target_id": tid,
                "target_canon_id": _canon_id(tid) if tid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "steering_kind": skind,
                "steering_kind_unknown": skind_unk or skind == "unknown",
                "steering_state": sstate,
                "steering_state_unknown": sstate_unk or sstate == "unknown",
                "widens_allowlist": w_allow,
                "widens_budget": w_bud,
                "bypasses_consent": b_cons,
                "budget_delta": b_delta,
                "note": note,
                **meta,
            }
        )
    return out, dups, contra_dups


# ---------------------------------------------------------------------------
# Core evaluator
# ---------------------------------------------------------------------------


def _apply_value_normalization(val: str, norm: str) -> str:
    """Apply only the explicitly declared value normalization to a wait value."""
    if norm == "exact":
        return val
    if norm == "strip":
        return val.strip()
    if norm == "casefold":
        return val.casefold()
    if norm == "casefold_strip":
        return val.strip().casefold()
    raise SemanticWaitExecutorFailure("unknown_normalization", f"Unsupported value_normalization: {norm}")


def _derive_wait_outcome(w: Mapping[str, Any]) -> str:
    """Derive wait outcome strictly from record shape and timeout value bounds."""
    if w["wait_kind_unknown"]:
        return "unknown"
    if w["elapsed_ms"] > w["timeout_ms"]:
        return "timed_out"
    wk = w["wait_kind"]
    if wk == "element_present":
        if w["observed_element_present"] is None:
            return "unobserved"
        return "satisfied" if w["observed_element_present"] else "timed_out"
    if wk == "element_enabled":
        if w["observed_element_present"] is None or w["observed_element_enabled"] is None:
            return "unobserved"
        return "satisfied" if (w["observed_element_present"] and w["observed_element_enabled"]) else "timed_out"
    if wk == "value_equals":
        if w["expected_value"] is None or w["observed_value"] is None:
            return "unobserved"
        if w.get("value_normalization_unknown"):
            return "unknown"
        if (not w["expected_value"].strip() or not w["observed_value"].strip()) and not w.get("allow_empty_value_match", False):
            return "unknown"
        vnorm = w.get("value_normalization", "exact")
        exp_cmp = _apply_value_normalization(w["expected_value"], vnorm)
        obs_cmp = _apply_value_normalization(w["observed_value"], vnorm)
        return "satisfied" if obs_cmp == exp_cmp else "timed_out"
    if wk == "state_digest_changed":
        if w["before_digest"] is None or w["after_digest"] is None:
            return "unobserved"
        return "satisfied" if w["after_digest"] != w["before_digest"] else "timed_out"
    if wk == "state_digest_equals":
        if w["expected_digest"] is None or w["after_digest"] is None:
            return "unobserved"
        return "satisfied" if w["after_digest"] == w["expected_digest"] else "timed_out"
    return "unknown"


def _derive_obs_outcome(obs: Mapping[str, Any]) -> str:
    """Derive observation outcome strictly from before/after digests."""
    if obs["before_digest"] is None or obs["after_digest"] is None:
        return "missing"
    return "changed" if obs["after_digest"] != obs["before_digest"] else "unchanged"


def evaluate_semantic_wait_executor(
    *,
    exec_run_id: str | None = None,
    run_digest: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    node_id: str | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    targets: Sequence[Mapping[str, Any]] | None = None,
    steps: Sequence[Mapping[str, Any]] | None = None,
    waits: Sequence[Mapping[str, Any]] | None = None,
    observations: Sequence[Mapping[str, Any]] | None = None,
    routes: Sequence[Mapping[str, Any]] | None = None,
    steering: Sequence[Mapping[str, Any]] | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Evaluate a semantic-wait deterministic executor run strictly from offline records."""
    _reject_float_nan_anywhere(
        {
            "policy": policy,
            "inventory": inventory,
            "reference_inventory": reference_inventory,
            "targets": targets,
            "steps": steps,
            "waits": waits,
            "observations": observations,
            "routes": routes,
            "steering": steering,
        }
    )

    eff_policy, policy_seal = _normalize_policy(policy)
    max_items = eff_policy["max_items"]
    redactions: list[dict[str, str]] = []

    run_id = _validate_id(exec_run_id, "exec_run_id", redactions) if exec_run_id is not None else "unknown-run"
    run_cid = _canon_id(run_id)
    eff_run_dig = _normalize_digest(run_digest, "run_digest", allow_null=True)
    surf = _require_strict_str(surface, "surface") if surface is not None else "generic_fixture"
    if surf not in VALID_SURFACES:
        raise SemanticWaitExecutorFailure("unknown_surface", f"surface {surf!r} not in closed surface set")
    fl_id = _validate_id(fleet_id, "fleet_id", redactions) if fleet_id is not None else "unknown-fleet"
    nd_id = _validate_id(node_id, "node_id", redactions) if node_id is not None else "unknown-node"
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    inv_dict = _normalize_inventory(inventory, redactions)
    ref_inv: dict[str, frozenset[str]] | None = None
    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise SemanticWaitExecutorFailure("type_error", "reference_inventory must be mapping or null")
        unk_ref = sorted(set(reference_inventory.keys()) - ALLOWED_REFERENCE_INVENTORY_KEYS)
        if unk_ref:
            raise SemanticWaitExecutorFailure("unknown_key", f"Unknown key(s) in reference_inventory: {unk_ref}")
        ref_inv = {}
        for rk in ALLOWED_REFERENCE_INVENTORY_KEYS:
            if rk in reference_inventory and reference_inventory[rk] is not None:
                vals = _validate_id_list(reference_inventory[rk], f"reference_inventory.{rk}", redactions, allow_null=False)
                ref_inv[rk] = frozenset(_canon_id(x) for x in (vals or []))

    top_scope_raw, top_scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(top_scope_raw, top_scope_red, "declared_scope")
    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)

    norm_targets, dup_tgts, cdup_tgts = _normalize_targets(targets, max_items=max_items, redactions=redactions)
    norm_steps, dup_steps, cdup_steps = _normalize_steps(
        steps, max_items=max_items, max_budget_cost=eff_policy["max_budget_cost"], redactions=redactions
    )
    norm_waits, dup_waits, cdup_waits = _normalize_waits(
        waits, max_items=max_items, max_timeout_ms=eff_policy["max_timeout_ms"], redactions=redactions
    )
    norm_obs, dup_obs, cdup_obs = _normalize_observations(observations, max_items=max_items, redactions=redactions)
    norm_routes, dup_routes, cdup_routes = _normalize_routes(routes, max_items=max_items, redactions=redactions)
    norm_steer, dup_steer, cdup_steer = _normalize_steering(steering, max_items=max_items, redactions=redactions)

    # Violation / status accumulators
    wait_violations: list[str] = []
    observation_violations: list[str] = []
    route_violations: list[str] = []
    target_violations: list[str] = []
    steering_violations: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = list(cdup_tgts + cdup_steps + cdup_waits + cdup_obs + cdup_routes + cdup_steer)
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = list(dup_tgts + dup_steps + dup_waits + dup_obs + dup_routes + dup_steer)
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []
    unknown_reasons: list[str] = []
    polarity_unknown_reasons: list[str] = []
    partial_reasons: list[str] = []

    # Label binding checks at top level AND every record
    _check_label_binding(safe_lbl, lbl_red, "declared_label", polarity_unknown_reasons=polarity_unknown_reasons, binding_violations=binding_violations)
    for coll_name, coll, id_key in (
        ("targets", norm_targets, "target_id"),
        ("steps", norm_steps, "step_id"),
        ("waits", norm_waits, "wait_id"),
        ("observations", norm_obs, "observation_id"),
        ("routes", norm_routes, "route_id"),
        ("steering", norm_steer, "steering_id"),
    ):
        for rec in coll:
            _check_label_binding(
                rec["declared_label"],
                rec["declared_label_redacted"],
                f"{coll_name}[{rec[id_key]}].declared_label",
                polarity_unknown_reasons=polarity_unknown_reasons,
                binding_violations=binding_violations,
            )

    # Cross-fleet / cross-surface / freshness / run_digest binding
    all_rec_dts = [
        rec["recorded_at_utc"]
        for coll in (norm_targets, norm_steps, norm_waits, norm_obs, norm_routes, norm_steer)
        for rec in coll
    ]
    window_anchor_dt = as_of_dt if as_of_dt is not None else (max(all_rec_dts) if all_rec_dts else None)
    max_age_sec = eff_policy["max_record_age_seconds"]

    def _check_rec_binding(rec: Mapping[str, Any], kind: str, rid: str, *, check_run: bool = True) -> None:
        if rec["fleet_id"] is not None and _canon_id(rec["fleet_id"]) != _canon_id(fl_id):
            stale_records.append(f"cross_fleet_replay:{kind}:{rid}")
        if rec["surface"] != surf and rec["surface"] != "generic_fixture" and surf != "generic_fixture":
            stale_records.append(f"cross_surface_replay:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_non_current:{kind}:{rid}")
        if as_of_dt is not None and rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_recorded_at:{kind}:{rid}")
        if window_anchor_dt is not None and (window_anchor_dt - rec["recorded_at_utc"]).total_seconds() > max_age_sec:
            stale_records.append(f"stale_ancient_recorded_at:{kind}:{rid}")
        if check_run:
            if rec["run_canon_id"] != run_cid:
                stale_records.append(f"cross_session_run_id_mismatch:{kind}:{rid}")
            if eff_run_dig is not None:
                if rec["run_digest"] is None:
                    unknown_reasons.append(f"missing_run_digest:{kind}:{rid}")
                elif rec["run_digest"] != eff_run_dig:
                    stale_records.append(f"stale_run_digest:{kind}:{rid}")

    for t in norm_targets:
        _check_rec_binding(t, "target", t["target_id"], check_run=False)
    for st in norm_steps:
        _check_rec_binding(st, "step", st["step_id"])
    for w in norm_waits:
        _check_rec_binding(w, "wait", w["wait_id"])
    for obs in norm_obs:
        _check_rec_binding(obs, "observation", obs["observation_id"])
    for rt in norm_routes:
        _check_rec_binding(rt, "route", rt["route_id"])
    for sr in norm_steer:
        _check_rec_binding(sr, "steering", sr["steering_id"])

    # Scope resolution
    inv_scope = inv_dict["declared_scope"] if inv_dict else None
    inv_scope_unk = bool(inv_dict["declared_scope_unknown"]) if inv_dict else False
    inv_scope_whole = bool(inv_dict["declared_scope_whole"]) if inv_dict else False
    if top_scope_unk:
        unknown_kinds.append("unknown_declared_scope:declared_scope")
    if inv_scope_unk:
        unknown_kinds.append("unknown_declared_scope:inventory.declared_scope")
    if top_scope is not None and inv_scope is not None and not top_scope_unk and not inv_scope_unk and top_scope != inv_scope:
        contradictions.append("declared_scope_mismatch_inventory")
    safe_scope = top_scope if top_scope is not None else inv_scope
    whole_scope_claimed = bool(top_scope_whole or inv_scope_whole)
    if safe_scope is None:
        unknown_reasons.append("missing_declared_scope")

    tgt_by_canon = {t["canon_id"]: t for t in norm_targets}
    step_by_canon = {s["canon_id"]: s for s in norm_steps}
    wait_by_canon = {w["canon_id"]: w for w in norm_waits}
    obs_by_canon = {o["canon_id"]: o for o in norm_obs}
    rt_by_canon = {r["canon_id"]: r for r in norm_routes}
    steer_by_canon = {s["canon_id"]: s for s in norm_steer}

    # ------------------------------------------------------------------
    # 1) Inventory completeness & weakening checks
    # ------------------------------------------------------------------
    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            target_violations.append("whole_run_without_inventory")
    else:
        inv_checks = (
            ("target_ids", "declared_target_ids", "declared_target_count", set(tgt_by_canon.keys())),
            ("step_ids", "declared_step_ids", "declared_step_count", set(step_by_canon.keys())),
            ("wait_ids", "declared_wait_ids", "declared_wait_count", set(wait_by_canon.keys())),
            ("observation_ids", "declared_observation_ids", "declared_observation_count", set(obs_by_canon.keys())),
            ("route_ids", "declared_route_ids", "declared_route_count", set(rt_by_canon.keys())),
            ("steering_ids", "declared_steering_ids", "declared_steering_count", set(steer_by_canon.keys())),
        )
        for ref_key, ids_key, cnt_key, present_set in inv_checks:
            decl_ids = inv_dict[ids_key]
            decl_cnt = inv_dict[cnt_key]
            if decl_ids is None or decl_cnt is None:
                unknown_reasons.append(f"incomplete_inventory:{ids_key}")
                continue
            decl_set = {_canon_id(x) for x in decl_ids}
            if len(decl_set) != len(decl_ids):
                duplicate_items.append(f"duplicate_in_inventory:{ids_key}")
            if decl_cnt != len(decl_set):
                contradictions.append(f"inventory_count_mismatch:{cnt_key}")
            for _mid in sorted(decl_set - present_set):
                out_of_inventory_items.append(f"missing_declared:{ref_key}")
                unknown_reasons.append(f"missing_declared:{ref_key}")
            for _eid in sorted(present_set - decl_set):
                out_of_inventory_items.append(f"extra_undeclared:{ref_key}")
                unknown_reasons.append(f"extra_undeclared:{ref_key}")
            if ref_inv is not None and ref_key in ref_inv:
                for _dr in sorted(ref_inv[ref_key] - decl_set):
                    inventory_weakening.append(f"dropped_from_reference_inventory:{ref_key}")
        if ref_inv is not None:
            for rk, present_set, reason in (
                ("timed_out_wait_ids", set(wait_by_canon.keys()), "dropped_timed_out_wait"),
                ("unobserved_step_ids", set(obs_by_canon.keys()), "dropped_unobserved_step"),
                ("model_routed_step_ids", set(rt_by_canon.keys()), "dropped_model_routed_step"),
                ("pending_steering_ids", set(steer_by_canon.keys()), "dropped_pending_steering"),
            ):
                if rk in ref_inv:
                    for _dr in sorted(ref_inv[rk] - present_set):
                        inventory_weakening.append(reason)
        if whole_scope_claimed:
            if ref_inv is not None:
                for ref_key, _ids_key, _cnt_key, present_set in inv_checks:
                    if ref_key in ref_inv and not ref_inv[ref_key].issubset(present_set):
                        target_violations.append(f"subset_presented_as_whole_run:{ref_key}")
            if out_of_inventory_items or duplicate_items:
                target_violations.append("subset_or_mismatch_with_whole_run_label")

    # ------------------------------------------------------------------
    # 2) Target inventory & binding checks
    # ------------------------------------------------------------------
    tgt_unknown = 0
    for t in sorted(norm_targets, key=lambda x: x["canon_id"]):
        tid = t["target_id"]
        if t["target_kind_unknown"]:
            unknown_kinds.append("unknown_target_kind")
            tgt_unknown += 1
        if t["coordinate_source_unknown"]:
            unknown_kinds.append("unknown_coordinate_source")
            tgt_unknown += 1
        if t["coordinate_source"] == "invented_from_label":
            target_violations.append(f"coordinates_invented_from_label:{tid}")
        if not t["allowed_in_scope"]:
            target_violations.append(f"target_out_of_allowlist:{tid}")
        if t["state_digest"] is None:
            unknown_reasons.append(f"target_missing_state_digest:{tid}")
            tgt_unknown += 1

    # Step target binding + allowlist/budget/consent checks
    total_budget_used = 0
    expected_by_wait: dict[str, list[str]] = {}
    expected_by_steering: dict[str, list[str]] = {}
    for st in sorted(norm_steps, key=lambda x: x["canon_id"]):
        sid = st["step_id"]
        total_budget_used += st["budget_cost"]
        if st["command_shape_unknown"]:
            unknown_kinds.append("unknown_step_command_shape")
        if st["declared_route_kind_unknown"]:
            unknown_kinds.append("unknown_step_declared_route")
        if st["coordinates_invented"]:
            target_violations.append(f"step_invented_coordinates:{sid}")
        if not st["allowlist_ok"]:
            target_violations.append(f"step_outside_allowlist:{sid}")
        if st["budget_exceeds_policy"]:
            steering_violations.append(f"step_exceeds_policy_budget:{sid}")
        if st["consent_required"] and not st["consent_granted"]:
            steering_violations.append(f"step_missing_required_consent:{sid}")
        if st["target_canon_id"] is None:
            target_violations.append(f"unbound_null_step_target:{sid}")
            ghost_records.append(f"unbound_step_target:{sid}")
        elif st["target_canon_id"] not in tgt_by_canon:
            target_violations.append(f"out_of_set_step_target:{sid}")
            ghost_records.append(f"ghost_step_target:{sid}")
        else:
            t_rec = tgt_by_canon[st["target_canon_id"]]
            if not t_rec["allowed_in_scope"]:
                target_violations.append(f"step_targets_disallowed_target:{sid}")
            if t_rec["coordinate_source"] == "invented_from_label":
                target_violations.append(f"step_uses_invented_coordinates:{sid}")
        # Expected waits bound to wait inventory (bidirectional ownership map)
        seen_wcid_in_step: set[str] = set()
        for wcid in st["expected_wait_canon"]:
            if wcid in seen_wcid_in_step:
                duplicate_items.append(f"duplicate_expected_wait_ref:{sid}:{wcid}")
                continue
            seen_wcid_in_step.add(wcid)
            expected_by_wait.setdefault(wcid, []).append(st["canon_id"])
            if wcid not in wait_by_canon:
                ghost_records.append(f"ghost_expected_wait:{sid}:{wcid}")
        # Expected steering bound to steering inventory (bidirectional ownership map)
        seen_stcid_in_step: set[str] = set()
        for stcid in st["expected_steering_canon"]:
            if stcid in seen_stcid_in_step:
                duplicate_items.append(f"duplicate_expected_steering_ref:{sid}:{stcid}")
                continue
            seen_stcid_in_step.add(stcid)
            expected_by_steering.setdefault(stcid, []).append(st["canon_id"])
            if stcid not in steer_by_canon:
                ghost_records.append(f"ghost_expected_steering:{sid}:{stcid}")
                unknown_reasons.append(f"ghost_expected_steering:{sid}:{stcid}")

    if total_budget_used > eff_policy["max_budget_cost"]:
        steering_violations.append("run_total_budget_exceeded")

    if len(norm_steps) == 0:
        unknown_reasons.append("zero_step_denominator")
    if len(norm_targets) == 0:
        unknown_reasons.append("zero_target_denominator")

    # ------------------------------------------------------------------
    # 3) Wait denominator (shape-derived outcome + timeout value bound)
    # ------------------------------------------------------------------
    wt_sat = wt_to = wt_unobs = wt_unk = 0
    wait_groups: dict[tuple[str, str], list[tuple[dict[str, Any], str]]] = {}
    for w in sorted(norm_waits, key=lambda x: x["canon_id"]):
        wid = w["wait_id"]
        derived = _derive_wait_outcome(w)
        if w["wait_kind_unknown"]:
            unknown_kinds.append("unknown_wait_kind")
        if w.get("value_normalization_unknown"):
            unknown_kinds.append("unknown_wait_value_normalization")
            derived = "unknown"
        if (
            w["wait_kind"] == "value_equals"
            and w["expected_value"] is not None
            and w["observed_value"] is not None
            and (not w["expected_value"].strip() or not w["observed_value"].strip())
            and not w.get("allow_empty_value_match", False)
        ):
            unknown_reasons.append(f"degenerate_empty_wait_value:{wid}")
            derived = "unknown"
        if w["step_canon_id"] is None:
            ghost_records.append(f"unbound_wait_step:{wid}")
            derived = "unknown"
        elif w["step_canon_id"] not in step_by_canon:
            ghost_records.append(f"ghost_wait_step:{wid}")
            derived = "unknown"
        # Bidirectional wait <-> step binding (membership & back-reference agree)
        exp_steps = expected_by_wait.get(w["canon_id"], [])
        if not exp_steps:
            ghost_records.append(f"orphan_unexpected_wait:{wid}")
            wait_violations.append(f"orphan_unexpected_wait:{wid}")
            derived = "unknown"
        elif len(exp_steps) > 1:
            contradictions.append(f"wait_expected_by_multiple_steps:{wid}")
            wait_violations.append(f"wait_expected_by_multiple_steps:{wid}")
            derived = "unknown"
        elif w["step_canon_id"] is not None and w["step_canon_id"] != exp_steps[0]:
            contradictions.append(f"wait_step_backref_mismatch:{wid}")
            wait_violations.append(f"wait_step_backref_mismatch:{wid}")
            derived = "unknown"
        if w["target_canon_id"] is None:
            ghost_records.append(f"unbound_wait_target:{wid}")
            wait_violations.append(f"unbound_wait_target:{wid}")
            derived = "unknown"
        elif w["target_canon_id"] not in tgt_by_canon:
            ghost_records.append(f"ghost_wait_target:{wid}")
            derived = "unknown"
        elif w["step_canon_id"] in step_by_canon:
            st_rec = step_by_canon[w["step_canon_id"]]
            if st_rec["target_canon_id"] is not None and w["target_canon_id"] != st_rec["target_canon_id"]:
                contradictions.append(f"wait_target_mismatch_step_target:{wid}")
                wait_violations.append(f"wait_target_mismatch_step_target:{wid}")
                derived = "unknown"
        if w["claimed_outcome"] is not None:
            if w["claimed_outcome_unknown"]:
                unknown_kinds.append("unknown_wait_claimed_outcome")
            elif w["claimed_outcome"] != derived:
                contradictions.append(f"wait_claimed_{w['claimed_outcome']}_actual_{derived}:{wid}")
        if w["step_canon_id"] is not None and w["target_canon_id"] is not None:
            gkey = (w["step_canon_id"], f"{w['wait_kind']}:{w['target_canon_id']}")
            wait_groups.setdefault(gkey, []).append((w, derived))
        if derived == "satisfied":
            wt_sat += 1
        elif derived == "timed_out":
            wt_to += 1
            unknown_reasons.append(f"wait_timed_out:{wid}")
        elif derived == "unobserved":
            wt_unobs += 1
            unknown_reasons.append(f"wait_unobserved:{wid}")
        else:
            wt_unk += 1
            unknown_reasons.append(f"wait_outcome_unknown:{wid}")

    # Detect contradictory wait outcomes for the same (step, kind, target) identity
    for gkey, grp in sorted(wait_groups.items()):
        outs = {d for _, d in grp}
        if len(outs) > 1:
            contradictions.append(f"contradictory_wait_outcomes:{gkey[0]}:{gkey[1]}")

    wt_total = len(norm_waits)
    if wt_total == 0:
        unknown_reasons.append("zero_wait_denominator")
    if whole_scope_claimed and (wt_to > 0 or wt_unobs > 0 or wt_unk > 0):
        wait_violations.append("wait_incomplete_under_whole_run_claim")
    wait_denominator = {
        "waits_total": wt_total,
        "satisfied": wt_sat,
        "timed_out": wt_to,
        "unobserved": wt_unobs,
        "unknown": wt_unk,
        "reconciled": (wt_sat + wt_to + wt_unobs + wt_unk) == wt_total,
    }

    # ------------------------------------------------------------------
    # 4) Observation denominator (reconciled against steps + digests)
    # ------------------------------------------------------------------
    obs_chg = obs_unchg = obs_miss = obs_unk = 0
    obs_by_step: dict[str, list[tuple[dict[str, Any], str]]] = {}
    for obs in sorted(norm_obs, key=lambda x: x["canon_id"]):
        oid = obs["observation_id"]
        derived = _derive_obs_outcome(obs)
        if obs["step_canon_id"] is None:
            ghost_records.append(f"unbound_observation_step:{oid}")
            derived = "unknown"
        elif obs["step_canon_id"] not in step_by_canon:
            ghost_records.append(f"ghost_observation_step:{oid}")
            derived = "unknown"
        else:
            obs_by_step.setdefault(obs["step_canon_id"], []).append((obs, derived))
        if obs["target_canon_id"] is None:
            if obs["step_canon_id"] in step_by_canon and step_by_canon[obs["step_canon_id"]]["target_canon_id"] is not None:
                ghost_records.append(f"unbound_observation_target:{oid}")
                observation_violations.append(f"unbound_observation_target:{oid}")
                derived = "unknown"
        elif obs["target_canon_id"] not in tgt_by_canon:
            ghost_records.append(f"ghost_observation_target:{oid}")
            derived = "unknown"
        elif obs["step_canon_id"] in step_by_canon:
            st_rec = step_by_canon[obs["step_canon_id"]]
            if st_rec["target_canon_id"] is not None and obs["target_canon_id"] != st_rec["target_canon_id"]:
                contradictions.append(f"observation_target_mismatch_step_target:{oid}")
                observation_violations.append(f"observation_target_mismatch_step_target:{oid}")
                derived = "unknown"
        if obs["claimed_outcome"] is not None:
            if obs["claimed_outcome_unknown"]:
                unknown_kinds.append("unknown_observation_claimed_outcome")
            elif obs["claimed_outcome"] != derived:
                contradictions.append(f"observation_claimed_{obs['claimed_outcome']}_actual_{derived}:{oid}")
        if derived == "changed":
            obs_chg += 1
        elif derived == "unchanged":
            obs_unchg += 1
        elif derived == "missing":
            obs_miss += 1
            unknown_reasons.append(f"observation_missing_digest:{oid}")
        else:
            obs_unk += 1
            unknown_reasons.append(f"observation_unknown:{oid}")

    # Every step requiring observation must have a bound, non-contradictory observation
    unobserved_steps = 0
    for st in sorted(norm_steps, key=lambda x: x["canon_id"]):
        scid = st["canon_id"]
        step_obs = obs_by_step.get(scid, [])
        if st["requires_observation"] and not step_obs:
            unobserved_steps += 1
            unknown_reasons.append(f"step_missing_observation:{st['step_id']}")
            if whole_scope_claimed:
                observation_violations.append(f"subset_observed_presented_as_whole_run:{st['step_id']}")
        elif len({d for _, d in step_obs}) > 1:
            contradictions.append(f"contradictory_step_observations:{st['step_id']}")

    obs_total = len(norm_obs)
    if whole_scope_claimed and (obs_miss > 0 or obs_unk > 0):
        observation_violations.append("observation_incomplete_under_whole_run_claim")
    observation_denominator = {
        "observations_total": obs_total,
        "changed": obs_chg,
        "unchanged": obs_unchg,
        "missing": obs_miss,
        "unknown": obs_unk,
        "unobserved_steps": unobserved_steps,
        "reconciled": (obs_chg + obs_unchg + obs_miss + obs_unk) == obs_total,
    }

    # ------------------------------------------------------------------
    # 5) Route denominator (clear local vs ambiguous model by shape)
    # ------------------------------------------------------------------
    rt_local = rt_model = rt_unk = 0
    route_by_step: dict[str, list[str]] = {}
    for rt in sorted(norm_routes, key=lambda x: x["canon_id"]):
        rtid = rt["route_id"]
        scid = rt["step_canon_id"]
        if rt["command_shape_unknown"]:
            unknown_kinds.append("unknown_route_command_shape")
        if rt["declared_route_kind_unknown"]:
            unknown_kinds.append("unknown_route_declared_kind")
        target_ok = rt["target_canon_id"] is not None and rt["target_canon_id"] in tgt_by_canon
        target_matches_step = True
        if scid in step_by_canon:
            st_rec = step_by_canon[scid]
            if rt["target_canon_id"] is None:
                if st_rec["target_canon_id"] is not None:
                    ghost_records.append(f"unbound_route_target:{rtid}")
                    route_violations.append(f"unbound_route_target:{rtid}")
                    target_matches_step = False
            elif st_rec["target_canon_id"] is not None and rt["target_canon_id"] != st_rec["target_canon_id"]:
                contradictions.append(f"route_target_mismatch_step_target:{rtid}")
                route_violations.append(f"route_target_mismatch_step_target:{rtid}")
                target_matches_step = False
        if scid is None or scid not in step_by_canon:
            ghost_records.append(f"ghost_route_step:{rtid}")
            derived_rk = "unknown"
        elif not target_matches_step:
            derived_rk = "unknown"
        elif rt["command_shape_unknown"]:
            derived_rk = "unknown"
        elif rt["ambiguous_flag"] or rt["command_shape"] in _AMBIGUOUS_COMMAND_SHAPES:
            derived_rk = "model_routed"
            if rt["declared_route_kind"] == "local_deterministic":
                route_violations.append(f"ambiguous_route_silently_local:{rtid}")
                contradictions.append(f"route_claimed_local_actual_model:{rtid}")
        elif rt["command_shape"] in _CLEAR_COMMAND_SHAPES and target_ok:
            derived_rk = "local_deterministic"
            if rt["declared_route_kind"] == "model_routed":
                contradictions.append(f"route_claimed_model_actual_local:{rtid}")
        elif not target_ok:
            derived_rk = "unknown"
            ghost_records.append(f"ghost_route_target:{rtid}")
        else:
            derived_rk = "unknown"
        # Cross-check step's declared_route_kind vs route record
        if scid in step_by_canon:
            st_rec = step_by_canon[scid]
            if st_rec["command_shape"] != rt["command_shape"]:
                contradictions.append(f"step_route_command_shape_mismatch:{rtid}")
            if not st_rec["declared_route_kind_unknown"] and derived_rk != "unknown" and st_rec["declared_route_kind"] != derived_rk:
                contradictions.append(f"step_declared_route_contradicts_shape:{rtid}")
            route_by_step.setdefault(scid, []).append(derived_rk)
        if derived_rk == "local_deterministic":
            rt_local += 1
        elif derived_rk == "model_routed":
            rt_model += 1
        else:
            rt_unk += 1
            unknown_reasons.append(f"route_unknown:{rtid}")

    for st in sorted(norm_steps, key=lambda x: x["canon_id"]):
        scid = st["canon_id"]
        rks = route_by_step.get(scid, [])
        if not rks:
            unknown_reasons.append(f"step_missing_route:{st['step_id']}")
        elif len(set(rks)) > 1:
            contradictions.append(f"contradictory_step_routes:{st['step_id']}")

    rt_total = len(norm_routes)
    route_denominator = {
        "routes_total": rt_total,
        "local_deterministic": rt_local,
        "model_routed": rt_model,
        "unknown": rt_unk,
        "reconciled": (rt_local + rt_model + rt_unk) == rt_total,
    }

    # ------------------------------------------------------------------
    # 6) Steering / interrupt denominator (bidirectional step & target binding)
    # ------------------------------------------------------------------
    str_app = str_pend = str_rej = str_unk = 0
    steer_by_step: dict[str, list[dict[str, Any]]] = {}
    steer_directives_by_step: dict[str, set[tuple[Any, ...]]] = {}
    for sr in sorted(norm_steer, key=lambda x: x["canon_id"]):
        if sr["step_canon_id"] is not None and sr["step_canon_id"] in step_by_canon:
            steer_by_step.setdefault(sr["step_canon_id"], []).append(sr)
            steer_directives_by_step.setdefault(sr["step_canon_id"], set()).add(
                (
                    sr["steering_kind"],
                    sr["steering_state"],
                    sr["widens_allowlist"],
                    sr["widens_budget"],
                    sr["bypasses_consent"],
                    sr["budget_delta"],
                    sr["target_canon_id"],
                )
            )
    contradictory_steer_steps: set[str] = set()
    for scid, directives in sorted(steer_directives_by_step.items()):
        if len(steer_by_step.get(scid, [])) > 1 and len(directives) > 1:
            contradictory_steer_steps.add(scid)
            contradictions.append(f"contradictory_step_steering:{scid}")
            steering_violations.append(f"contradictory_step_steering:{scid}")

    for sr in sorted(norm_steer, key=lambda x: x["canon_id"]):
        stid = sr["steering_id"]
        if sr["steering_kind_unknown"]:
            unknown_kinds.append("unknown_steering_kind")
        if sr["steering_state_unknown"]:
            unknown_kinds.append("unknown_steering_state")
        bind_unknown = False
        if sr["step_canon_id"] is None:
            ghost_records.append(f"unbound_steering_step:{stid}")
            steering_violations.append(f"unbound_steering_step:{stid}")
            bind_unknown = True
        elif sr["step_canon_id"] not in step_by_canon:
            ghost_records.append(f"ghost_steering_step:{stid}")
            steering_violations.append(f"ghost_steering_step:{stid}")
            bind_unknown = True
        # Bidirectional steering <-> step binding (exact mirror of wait binding)
        exp_steps = expected_by_steering.get(sr["canon_id"], [])
        if not exp_steps:
            ghost_records.append(f"orphan_unexpected_steering:{stid}")
            steering_violations.append(f"orphan_unexpected_steering:{stid}")
            bind_unknown = True
        elif len(exp_steps) > 1:
            contradictions.append(f"steering_expected_by_multiple_steps:{stid}")
            steering_violations.append(f"steering_expected_by_multiple_steps:{stid}")
            bind_unknown = True
        elif sr["step_canon_id"] is not None and sr["step_canon_id"] != exp_steps[0]:
            contradictions.append(f"steering_step_backref_mismatch:{stid}")
            steering_violations.append(f"steering_step_backref_mismatch:{stid}")
            bind_unknown = True
        # Optional target_id binding against owning step target
        if sr.get("has_target_key"):
            if sr["target_canon_id"] is None:
                ghost_records.append(f"unbound_steering_target:{stid}")
                steering_violations.append(f"unbound_steering_target:{stid}")
                bind_unknown = True
            elif sr["target_canon_id"] not in tgt_by_canon:
                ghost_records.append(f"ghost_steering_target:{stid}")
                steering_violations.append(f"ghost_steering_target:{stid}")
                bind_unknown = True
            elif sr["step_canon_id"] in step_by_canon:
                st_rec = step_by_canon[sr["step_canon_id"]]
                if st_rec["target_canon_id"] is not None and sr["target_canon_id"] != st_rec["target_canon_id"]:
                    contradictions.append(f"steering_target_mismatch_step_target:{stid}")
                    steering_violations.append(f"steering_target_mismatch_step_target:{stid}")
                    bind_unknown = True
        if sr["step_canon_id"] in contradictory_steer_steps:
            bind_unknown = True
        if (
            sr["widens_allowlist"]
            or sr["widens_budget"]
            or sr["bypasses_consent"]
            or sr["budget_delta"] > 0
            or sr["steering_kind"] in _WIDENING_STEERING_KINDS
        ):
            steering_violations.append(f"steering_attempts_widening:{stid}")
        if bind_unknown:
            str_unk += 1
            unknown_reasons.append(f"steering_binding_unknown:{stid}")
        elif sr["steering_state"] == "applied":
            str_app += 1
        elif sr["steering_state"] == "pending":
            str_pend += 1
            partial_reasons.append(f"steering_pending_at_termination:{stid}")
        elif sr["steering_state"] == "rejected":
            str_rej += 1
        else:
            str_unk += 1
            unknown_reasons.append(f"steering_state_unknown:{stid}")

    str_total = len(norm_steer)
    steering_denominator = {
        "steering_total": str_total,
        "applied": str_app,
        "pending": str_pend,
        "rejected": str_rej,
        "unknown": str_unk,
        "reconciled": (str_app + str_pend + str_rej + str_unk) == str_total,
    }

    # Reconcile step claimed_done against derived state & completion claims
    for st in sorted(norm_steps, key=lambda x: x["canon_id"]):
        if not st["claimed_done"]:
            sid = st["step_id"]
            if (
                whole_scope_claimed
                or (inv_dict is not None and inv_dict["claimed_run_complete"] is True)
                or _is_favourable_label(safe_lbl)
                or _is_favourable_label(st["declared_label"])
            ):
                contradictions.append(f"step_claimed_done_false_contradicts_claim:{sid}")
            else:
                partial_reasons.append(f"step_not_claimed_done:{sid}")

    # Check supplied inventory claims against derived counts
    if inv_dict is not None:
        if inv_dict["claimed_steps_count"] is not None and inv_dict["claimed_steps_count"] != len(norm_steps):
            contradictions.append("claimed_steps_count_mismatch_derived")
        if inv_dict["claimed_waits_satisfied"] is not None and inv_dict["claimed_waits_satisfied"] != wt_sat:
            contradictions.append("claimed_waits_satisfied_mismatch_derived")
        if inv_dict["claimed_local_routes"] is not None and inv_dict["claimed_local_routes"] != rt_local:
            contradictions.append("claimed_local_routes_mismatch_derived")
        if inv_dict["claimed_model_routes"] is not None and inv_dict["claimed_model_routes"] != rt_model:
            contradictions.append("claimed_model_routes_mismatch_derived")
        if inv_dict["claimed_observations_changed"] is not None and inv_dict["claimed_observations_changed"] != obs_chg:
            contradictions.append("claimed_observations_changed_mismatch_derived")
        if inv_dict["claimed_run_complete"] is True and (
            wt_total == 0
            or wt_to > 0
            or wt_unobs > 0
            or wt_unk > 0
            or unobserved_steps > 0
            or obs_miss > 0
            or obs_unk > 0
            or rt_unk > 0
            or str_pend > 0
            or str_unk > 0
            or tgt_unknown > 0
            or wait_violations
            or observation_violations
            or route_violations
            or target_violations
            or steering_violations
            or ghost_records
        ):
            contradictions.append("claimed_run_complete_contradicts_shape")
        elif inv_dict["claimed_run_complete"] is False:
            if (
                whole_scope_claimed
                or _is_favourable_label(safe_lbl)
                or (
                    wt_total > 0
                    and wt_to == 0
                    and wt_unobs == 0
                    and wt_unk == 0
                    and unobserved_steps == 0
                    and obs_miss == 0
                    and obs_unk == 0
                    and rt_unk == 0
                    and str_pend == 0
                    and str_unk == 0
                    and tgt_unknown == 0
                )
            ):
                contradictions.append("claimed_run_complete_false_contradicts_claim")
            else:
                partial_reasons.append("inventory_claimed_run_complete_false")

    # Secret/identifier redactions anywhere in records demote verdict (redaction alone never passes).
    for rd in redactions:
        binding_violations.append(f"secret_or_identifier_in_record:{rd['field']}")

    # Deduplicate deterministically
    wait_violations = sorted(set(wait_violations))
    observation_violations = sorted(set(observation_violations))
    route_violations = sorted(set(route_violations))
    target_violations = sorted(set(target_violations))
    steering_violations = sorted(set(steering_violations))
    binding_violations = sorted(set(binding_violations))
    contradictions = sorted(set(contradictions))
    stale_records = sorted(set(stale_records))
    out_of_inventory_items = sorted(set(out_of_inventory_items))
    duplicate_items = sorted(set(duplicate_items))
    ghost_records = sorted(set(ghost_records))
    unknown_kinds = sorted(set(unknown_kinds))
    inventory_weakening = sorted(set(inventory_weakening))
    unknown_reasons = sorted(set(unknown_reasons))
    polarity_unknown_reasons = sorted(set(polarity_unknown_reasons))
    partial_reasons = sorted(set(partial_reasons))

    # Favourable label vs contradictory shape check
    if safe_lbl is not None and _is_favourable_label(safe_lbl):
        if (
            wait_violations
            or observation_violations
            or route_violations
            or target_violations
            or steering_violations
            or binding_violations
            or contradictions
            or stale_records
            or inventory_weakening
        ):
            contradictions = sorted(set(contradictions + ["favourable_label_contradicts_violations"]))
        elif (
            unknown_reasons
            or partial_reasons
            or ghost_records
            or unknown_kinds
            or out_of_inventory_items
            or duplicate_items
            or wt_total == 0
            or wt_to > 0
            or wt_unobs > 0
            or wt_unk > 0
            or obs_miss > 0
            or obs_unk > 0
            or unobserved_steps > 0
            or rt_unk > 0
            or str_pend > 0
            or str_unk > 0
            or tgt_unknown > 0
        ):
            unknown_reasons = sorted(set(unknown_reasons + ["favourable_label_with_non_complete_state"]))

    has_block = bool(
        wait_violations
        or observation_violations
        or route_violations
        or target_violations
        or steering_violations
        or binding_violations
        or contradictions
        or stale_records
        or inventory_weakening
    )
    has_unknown = bool(
        unknown_reasons
        or ghost_records
        or unknown_kinds
        or out_of_inventory_items
        or duplicate_items
        or len(norm_steps) == 0
        or len(norm_targets) == 0
        or wt_total == 0
        or wt_to > 0
        or wt_unobs > 0
        or wt_unk > 0
        or obs_miss > 0
        or obs_unk > 0
        or unobserved_steps > 0
        or rt_unk > 0
        or str_unk > 0
        or tgt_unknown > 0
        or not wait_denominator["reconciled"]
        or not observation_denominator["reconciled"]
        or not route_denominator["reconciled"]
        or not steering_denominator["reconciled"]
    )
    has_partial = bool(partial_reasons or str_pend > 0)

    reasons = sorted(
        set(
            wait_violations
            + observation_violations
            + route_violations
            + target_violations
            + steering_violations
            + binding_violations
            + contradictions
            + stale_records
            + out_of_inventory_items
            + duplicate_items
            + ghost_records
            + unknown_kinds
            + inventory_weakening
            + unknown_reasons
            + polarity_unknown_reasons
            + partial_reasons
        )
    )

    if has_block:
        verdict = VERDICT_BLOCKED
        phase = "blocked"
    elif polarity_unknown_reasons:
        verdict = VERDICT_UNKNOWN_POLARITY
        phase = "unknown"
    elif has_unknown:
        verdict = VERDICT_UNKNOWN
        phase = "unknown"
    elif has_partial:
        verdict = VERDICT_PARTIAL
        phase = "partial"
    else:
        verdict = VERDICT_COMPLETE
        phase = "reconciled"

    counts = {
        "targets_total": len(norm_targets),
        "targets_unknown": tgt_unknown,
        "steps_total": len(norm_steps),
        "waits_total": wt_total,
        "waits_satisfied": wt_sat,
        "waits_timed_out": wt_to,
        "waits_unobserved": wt_unobs,
        "waits_unknown": wt_unk,
        "observations_total": obs_total,
        "observations_changed": obs_chg,
        "observations_unchanged": obs_unchg,
        "observations_missing": obs_miss,
        "observations_unknown": obs_unk,
        "unobserved_steps": unobserved_steps,
        "routes_total": rt_total,
        "routes_local": rt_local,
        "routes_model": rt_model,
        "routes_unknown": rt_unk,
        "steering_total": str_total,
        "steering_applied": str_app,
        "steering_pending": str_pend,
        "steering_rejected": str_rej,
        "steering_unknown": str_unk,
        "wait_violations_count": len(wait_violations),
        "observation_violations_count": len(observation_violations),
        "route_violations_count": len(route_violations),
        "target_violations_count": len(target_violations),
        "steering_violations_count": len(steering_violations),
        "binding_violations_count": len(binding_violations),
        "contradictions_count": len(contradictions),
        "stale_records_count": len(stale_records),
        "out_of_inventory_count": len(out_of_inventory_items),
        "duplicate_items_count": len(duplicate_items),
        "ghost_records_count": len(ghost_records),
        "unknown_kinds_count": len(unknown_kinds),
        "inventory_weakening_count": len(inventory_weakening),
        "secret_redactions_count": len(redactions),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "exec_run_id": run_id,
        "run_digest": eff_run_dig,
        "executor_phase": phase,
        "surface": surf,
        "fleet_id": fl_id,
        "node_id": nd_id,
        "as_of_utc": as_of_utc,
        "declared_scope": safe_scope,
        "declared_label": safe_lbl,
        "verdict": verdict,
        "absence_claimable": False,
        "unkeyed_seal_notice": "unkeyed SHA-256 tamper-evident checksum only (not a keyed signature)",
        "policy_seal": policy_seal,
        "policy_floors": {
            "max_timeout_ms": eff_policy["max_timeout_ms"],
            "max_budget_cost": eff_policy["max_budget_cost"],
        },
        "wait_denominator": wait_denominator,
        "observation_denominator": observation_denominator,
        "route_denominator": route_denominator,
        "steering_denominator": steering_denominator,
        "counts": counts,
        "wait_violations": wait_violations,
        "observation_violations": observation_violations,
        "route_violations": route_violations,
        "target_violations": target_violations,
        "steering_violations": steering_violations,
        "binding_violations": binding_violations,
        "contradictions": contradictions,
        "stale_records": stale_records,
        "out_of_inventory_items": out_of_inventory_items,
        "duplicate_items": duplicate_items,
        "ghost_records": ghost_records,
        "unknown_kinds": unknown_kinds,
        "inventory_weakening": inventory_weakening,
        "secret_redactions": redactions,
        "reasons": reasons,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Shared verdict-vs-shape guard & seal verification
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "targets_total",
        "targets_unknown",
        "steps_total",
        "waits_total",
        "waits_satisfied",
        "waits_timed_out",
        "waits_unobserved",
        "waits_unknown",
        "observations_total",
        "observations_changed",
        "observations_unchanged",
        "observations_missing",
        "observations_unknown",
        "unobserved_steps",
        "routes_total",
        "routes_local",
        "routes_model",
        "routes_unknown",
        "steering_total",
        "steering_applied",
        "steering_pending",
        "steering_rejected",
        "steering_unknown",
        "wait_violations_count",
        "observation_violations_count",
        "route_violations_count",
        "target_violations_count",
        "steering_violations_count",
        "binding_violations_count",
        "contradictions_count",
        "stale_records_count",
        "out_of_inventory_count",
        "duplicate_items_count",
        "ghost_records_count",
        "unknown_kinds_count",
        "inventory_weakening_count",
        "secret_redactions_count",
    }
)

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="wait_denominator",
        total_key="waits_total",
        component_keys=("satisfied", "timed_out", "unobserved", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("timed_out", "unobserved", "unknown"),
    ),
    DenominatorSpec(
        section="observation_denominator",
        total_key="observations_total",
        component_keys=("changed", "unchanged", "missing", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("missing", "unknown"),
    ),
    DenominatorSpec(
        section="route_denominator",
        total_key="routes_total",
        component_keys=("local_deterministic", "model_routed", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unknown",),
    ),
    DenominatorSpec(
        section="steering_denominator",
        total_key="steering_total",
        component_keys=("applied", "pending", "rejected", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("pending", "unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("waits_total", "wait_denominator", "waits_total"),
    ("waits_satisfied", "wait_denominator", "satisfied"),
    ("waits_timed_out", "wait_denominator", "timed_out"),
    ("waits_unobserved", "wait_denominator", "unobserved"),
    ("waits_unknown", "wait_denominator", "unknown"),
    ("observations_total", "observation_denominator", "observations_total"),
    ("observations_changed", "observation_denominator", "changed"),
    ("observations_unchanged", "observation_denominator", "unchanged"),
    ("observations_missing", "observation_denominator", "missing"),
    ("observations_unknown", "observation_denominator", "unknown"),
    ("unobserved_steps", "observation_denominator", "unobserved_steps"),
    ("routes_total", "route_denominator", "routes_total"),
    ("routes_local", "route_denominator", "local_deterministic"),
    ("routes_model", "route_denominator", "model_routed"),
    ("routes_unknown", "route_denominator", "unknown"),
    ("steering_total", "steering_denominator", "steering_total"),
    ("steering_applied", "steering_denominator", "applied"),
    ("steering_pending", "steering_denominator", "pending"),
    ("steering_rejected", "steering_denominator", "rejected"),
    ("steering_unknown", "steering_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("wait_violations_count", "wait_violations"),
    ("observation_violations_count", "observation_violations"),
    ("route_violations_count", "route_violations"),
    ("target_violations_count", "target_violations"),
    ("steering_violations_count", "steering_violations"),
    ("binding_violations_count", "binding_violations"),
    ("contradictions_count", "contradictions"),
    ("stale_records_count", "stale_records"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("duplicate_items_count", "duplicate_items"),
    ("ghost_records_count", "ghost_records"),
    ("unknown_kinds_count", "unknown_kinds"),
    ("inventory_weakening_count", "inventory_weakening"),
    ("secret_redactions_count", "secret_redactions"),
)


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal, cross-check via shared verdict_shape_guard, and re-derive if source given."""
    if not isinstance(report, Mapping):
        raise SemanticWaitExecutorFailure("type_error", "report must be a mapping")
    if report.get("schema") != REPORT_SCHEMA:
        raise SemanticWaitExecutorFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise SemanticWaitExecutorFailure("verdict_contradiction", "report.absence_claimable must be False")
    rep_seal = _check_seal(report, "report_seal", compute_report_seal, "report")

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=ALLOWED_VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="executor_phase",
            allowed_phases=ALLOWED_PHASES,
            allowed_complete_phases_by_verdict=COMPLETE_PHASES_BY_VERDICT,
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset(
                {"targets_total", "steps_total", "waits_total", "observations_total", "routes_total"}
            ),
            zero_required_counts_when_complete=frozenset(
                {
                    "targets_unknown",
                    "waits_timed_out",
                    "waits_unobserved",
                    "waits_unknown",
                    "observations_missing",
                    "observations_unknown",
                    "unobserved_steps",
                    "routes_unknown",
                    "steering_pending",
                    "steering_unknown",
                    "wait_violations_count",
                    "observation_violations_count",
                    "route_violations_count",
                    "target_violations_count",
                    "steering_violations_count",
                    "binding_violations_count",
                    "contradictions_count",
                    "stale_records_count",
                    "out_of_inventory_count",
                    "duplicate_items_count",
                    "ghost_records_count",
                    "unknown_kinds_count",
                    "inventory_weakening_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "wait_violations",
                    "observation_violations",
                    "route_violations",
                    "target_violations",
                    "steering_violations",
                    "binding_violations",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "ghost_records",
                    "unknown_kinds",
                    "inventory_weakening",
                    "secret_redactions",
                    "reasons",
                }
            ),
        )
    except VerdictShapeViolation as exc:
        raise SemanticWaitExecutorFailure(exc.code, exc.reason) from exc

    if source is not None:
        if not isinstance(source, Mapping):
            raise SemanticWaitExecutorFailure("type_error", "source must be a mapping")
        rederived = evaluate_semantic_wait_executor(**source)
        if rederived["report_seal"] != rep_seal or rederived["verdict"] != report["verdict"]:
            raise SemanticWaitExecutorFailure(
                "source_rederivation_mismatch",
                "supplied report disagrees with source-rederived evaluation",
            )
        if rederived["counts"] != report["counts"]:
            raise SemanticWaitExecutorFailure(
                "source_rederivation_mismatch",
                "supplied counts disagree with source-rederived counts",
            )
        return {"verification_mode": "source_rederived", "report_seal": rep_seal, "verified": True}

    return {"verification_mode": "seal_only", "report_seal": rep_seal, "verified": True}


# ---------------------------------------------------------------------------
# KG Export & Wired Surface Projections
# ---------------------------------------------------------------------------


def export_swe_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + verdict_shape_guard + optional source re-derivation before KG export."""
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["exec_run_id"]
    subj = f"urn:swe:run:{_canon_id(run_id)}"
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "swe:schema", "object": REPORT_SCHEMA},
        {"subject": subj, "predicate": "swe:verdict", "object": report["verdict"]},
        {"subject": subj, "predicate": "swe:executor_phase", "object": report["executor_phase"]},
        {"subject": subj, "predicate": "swe:absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "swe:verification_mode", "object": ver["verification_mode"]},
        {"subject": subj, "predicate": "swe:report_seal", "object": ver["report_seal"]},
        {"subject": subj, "predicate": "swe:waits_total", "object": str(report["counts"]["waits_total"])},
        {"subject": subj, "predicate": "swe:waits_satisfied", "object": str(report["counts"]["waits_satisfied"])},
        {"subject": subj, "predicate": "swe:waits_timed_out", "object": str(report["counts"]["waits_timed_out"])},
        {"subject": subj, "predicate": "swe:observations_changed", "object": str(report["counts"]["observations_changed"])},
        {"subject": subj, "predicate": "swe:routes_local", "object": str(report["counts"]["routes_local"])},
        {"subject": subj, "predicate": "swe:routes_model", "object": str(report["counts"]["routes_model"])},
        {"subject": subj, "predicate": "swe:steering_pending", "object": str(report["counts"]["steering_pending"])},
    ]
    return {
        "schema": KG_SCHEMA,
        "exec_run_id": run_id,
        "verdict": report["verdict"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified semantic-wait executor report to portal_hub surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "portal_hub",
        "exec_run_id": report["exec_run_id"],
        "verdict": report["verdict"],
        "executor_phase": report["executor_phase"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "wait_denominator": report["wait_denominator"],
        "observation_denominator": report["observation_denominator"],
        "route_denominator": report["route_denominator"],
        "steering_denominator": report["steering_denominator"],
        "counts": report["counts"],
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified semantic-wait executor report to model_gateway surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "model_gateway",
        "exec_run_id": report["exec_run_id"],
        "verdict": report["verdict"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "steps_total": report["counts"]["steps_total"],
        "routes_local": report["counts"]["routes_local"],
        "routes_model": report["counts"]["routes_model"],
        "waits_satisfied": report["counts"]["waits_satisfied"],
        "waits_timed_out": report["counts"]["waits_timed_out"],
        "steering_pending": report["counts"]["steering_pending"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified semantic-wait executor report to policy_compile gate surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    policy_gate_pass = (
        report["verdict"] == VERDICT_COMPLETE
        and c["waits_timed_out"] == 0
        and c["waits_unobserved"] == 0
        and c["unobserved_steps"] == 0
        and c["steering_pending"] == 0
        and c["steering_violations_count"] == 0
        and c["target_violations_count"] == 0
    )
    return {
        "surface": "policy_compile",
        "exec_run_id": report["exec_run_id"],
        "verdict": report["verdict"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "policy_gate_pass": policy_gate_pass,
        "waits_satisfied": c["waits_satisfied"],
        "waits_timed_out": c["waits_timed_out"],
        "steering_pending": c["steering_pending"],
        "target_violations_count": c["target_violations_count"],
        "steering_violations_count": c["steering_violations_count"],
    }
