"""Pure-stdlib step-budget visibility, wrap-up signaling & graceful termination core.

Original stdlib implementation (no new dependencies, zero live network):
- Declares a bounded per-run step budget: ``max_steps`` (1..10000), optional
  ``soft_warn_fraction`` in (0, 0.95] (``null``/absent defaults to 0.8, never
  disabled), and optional positive per-kind ``step_weights`` in (0, 1000].
- Missing/absent/null budget or missing ``max_steps`` is ALWAYS ``unknown``
  (never unlimited): ``budget_status: "unknown"``, ``governed: false``,
  ``absence_claimable: false``.
- Every step transition records visible budget state: ``steps_used``,
  ``steps_remaining``, ``fraction_used``, ``phase`` (``normal`` / ``wrap_up`` /
  ``exhausted``), ``wrap_up_required``, and ``tools_stripped``.
- Wrap-up is recorded data, not prompt magic: ignoring wrap-up and burning to
  cap still terminates gracefully with ``wrap_up_ignored: true``.
- At cap, tool binding is stripped: further tool steps are refused with typed
  outcome ``budget_exhausted``; a genuine tool-free summary step does not
  consume tool budget and yields ``terminated_gracefully`` (``partial: true``,
  ``complete: false``). Stopping at cap without summary yields
  ``terminated_without_summary`` (``partial: true``, ``complete: false``).
- Shape-over-label accounting: steps are classified by performed shape (tool
  invocation indicators), never declared label. Duplicate/near-duplicate step
  IDs fail closed per the blood-effects rule; exact identical replays are
  idempotent (never double-counted); same ID with different content is
  rejected (never last-wins).
- Policy floors cannot be weakened: mid-run budget increases are rejected
  outright, unknown keys (``allow_overrun``, ``unlimited``, ``disable_wrap_up``,
  etc.) fail closed, and manifests/steps are parsed strictly as inert JSON.
- Unkeyed SHA-256 ``stpb:`` seal provides tamper-evidence, not cryptographic
  authentication. Verifier independently re-derives every verdict/counter from
  the recorded steps and rejects discrepancies even when re-sealed.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import hmac
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

from .budget_ledger import (
    _reject_json_constant,
    _strict_json_canonical,
    compute_debit_digest,
    receipt_canonical_digest,
)
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_text, utc_now_iso

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "_compose" / "time_window.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose.time_window import (  # noqa: E402
    TimeWindowFailure,
    create_pause_state,
    evaluate_resume_from_pause,
    evaluate_time_window,
    verify_time_window_bound,
)

STEP_BUDGET_SCHEMA = "gov_core.step_budget_ledger/1"
STEP_BUDGET_MANIFEST_SCHEMA = "gov_core.step_budget_manifest/1"
STEP_BUDGET_REPORT_SCHEMA = "gov_core.step_budget_pipeline_report/1"
STEP_BUDGET_FACET_SCHEMA = "gov_core.step_budget/1"
STEP_BUDGET_SEAL_PREFIX = "stpb:"

MIN_MAX_STEPS = 1
MAX_MAX_STEPS = 10_000
DEFAULT_SOFT_WARN_FRACTION = 0.8
MAX_SOFT_WARN_FRACTION = 0.95
MAX_STEP_WEIGHT = 1_000.0
MIN_FRESHNESS_TTL_SECONDS = 1
DEFAULT_FRESHNESS_TTL_SECONDS = 86_400
MAX_FRESHNESS_TTL_SECONDS = 30 * 86_400
MAX_RUNS = 1_000
MAX_STEPS_RECORDS = 50_000
MAX_TEXT_BYTES = 4_096

TOOL_STEP_KINDS = frozenset({
    "tool",
    "tool_call",
    "model_call",
    "reasoning",
    "search",
    "exec",
    "write",
    "read",
    "subagent",
})
SUMMARY_STEP_KINDS = frozenset({"summary", "final_answer"})
ALL_STEP_KINDS = TOOL_STEP_KINDS | SUMMARY_STEP_KINDS

VALID_VERDICTS = frozenset({
    "complete",
    "terminated_gracefully",
    "terminated_without_summary",
    "incomplete",
    "paused",
    "unknown",
})
VALID_PHASES = frozenset({"normal", "wrap_up", "exhausted", "unknown"})
VALID_BUDGET_STATUSES = frozenset({"within_budget", "exhausted", "unknown"})

STEP_BUDGET_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (stpb:, ev:, govb:, compb:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures or capture attestation.",
    "absence_claimable is strictly false always — a step-budget record never proves no unrecorded steps ran.",
    "Opaque subprocess or model-internal steps and tool calls are uncounted unless reported as step records.",
    "Policy floors (max_steps in 1..10000, soft_warn_fraction in (0, 0.95] with null/absent defaulting to 0.8, immutable mid-run budget rejecting increases, unknown keys blocked) cannot be weakened by callers.",
    "terminated_gracefully is explicitly declared partial=true and complete=false (tool binding stripped at cap before natural completion, even when a final summary is produced).",
    "Manifests and step records are parsed strictly as inert JSON data (never executed), rejecting non-finite constants (NaN/Infinity) and duplicate JSON keys.",
)

_SEAL_RX = re.compile(r"^stpb:[0-9a-f]{64}$")
_ISO_UTC_RX = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$"
)

_ALLOWED_MANIFEST_KEYS = frozenset({"schema", "case_id", "label", "as_of_utc", "policy", "runs"})
_ALLOWED_POLICY_KEYS = frozenset({
    "soft_warn_fraction",
    "step_weights",
    "max_steps_ceiling",
    "freshness_ttl_seconds",
    "require_timestamps",
    "require_summary_for_complete",
})
_ALLOWED_BUDGET_KEYS = frozenset({"max_steps", "soft_warn_fraction", "step_weights"})
_ALLOWED_RUN_KEYS = frozenset({
    "run_id",
    "subject_label",
    "label",
    "budget",
    "policy",
    "time_window",
    "require_time_window",
    "start_as_of_utc",
    "as_of_utc",
    "steps",
    "steps_used",
    "steps_remaining",
    "fraction_used",
    "phase",
    "budget_status",
    "termination_status",
    "verdict",
    "complete",
    "partial",
    "paused",
    "paused_step_count",
    "time_window_status",
    "time_window_bound_hash",
    "resume_at",
    "pause_state",
    "governed",
    "graceful",
    "terminated_gracefully",
    "wrap_up_required",
    "wrap_up_entered",
    "wrap_up_ignored",
    "tools_stripped",
    "has_summary",
    "absence_claimable",
})
_ALLOWED_STEP_KEYS = frozenset({
    "step_id",
    "seq",
    "kind",
    "declared_kind",
    "performed_kind",
    "label",
    "tool_name",
    "tool_calls",
    "tool_invoked",
    "command",
    "argv",
    "endpoint",
    "action",
    "cost",
    "weight",
    "summary",
    "content",
    "output",
    "timestamp_utc",
    "allowed",
    "outcome",
})
_ALLOWED_LEDGER_KEYS = frozenset({
    "schema",
    "run_id",
    "subject_label",
    "label",
    "as_of_utc",
    "budget",
    "policy",
    "time_window",
    "require_time_window",
    "start_as_of_utc",
    "steps",
    "budget_status",
    "max_steps",
    "soft_warn_fraction",
    "steps_used",
    "steps_remaining",
    "fraction_used",
    "phase",
    "wrap_up_required",
    "wrap_up_entered",
    "wrap_up_ignored",
    "tools_stripped",
    "has_summary",
    "summary_step_id",
    "refused_tool_step_count",
    "replayed_step_count",
    "replayed_step_ids",
    "paused",
    "paused_step_count",
    "time_window_status",
    "time_window_bound_hash",
    "resume_at",
    "pause_state",
    "termination_status",
    "verdict",
    "complete",
    "partial",
    "governed",
    "graceful",
    "terminated_gracefully",
    "absence_claimable",
    "transitions",
    "limitations",
    "ledger_seal",
})

_SUPPLIED_VERDICT_KEYS: tuple[str, ...] = (
    "steps_used",
    "steps_remaining",
    "fraction_used",
    "phase",
    "budget_status",
    "termination_status",
    "verdict",
    "complete",
    "partial",
    "paused",
    "governed",
    "graceful",
    "terminated_gracefully",
    "wrap_up_required",
    "wrap_up_entered",
    "wrap_up_ignored",
    "tools_stripped",
    "has_summary",
    "absence_claimable",
)

DEFAULT_POLICY: dict[str, Any] = {
    "soft_warn_fraction": DEFAULT_SOFT_WARN_FRACTION,
    "step_weights": {},
    "max_steps_ceiling": MAX_MAX_STEPS,
    "freshness_ttl_seconds": DEFAULT_FRESHNESS_TTL_SECONDS,
    "require_timestamps": False,
    "require_summary_for_complete": True,
}


def _fail(kind: str, reason: str, *, operation: str = "step_budget", check: str | None = None) -> TargetFailure:
    return TargetFailure(kind, reason, operation=operation, format="step_budget", integrity_check=check)


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _fail(
                "conflict",
                f"Duplicate JSON key {key!r} rejected (fail closed)",
                operation="strict_read_step_budget_json",
            )
        out[key] = value
    return out


def strict_read_step_budget_json(
    path: str | Path,
    max_bytes: int,
    *,
    operation: str = "strict_read_step_budget_json",
) -> Any:
    """Read bounded JSON strictly refusing NaN/Infinity/-Infinity and duplicate keys."""
    text = bounded_read_text(path, max_bytes, operation=operation)
    try:
        return json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_json_keys,
        )
    except json.JSONDecodeError as exc:
        raise _fail("malformed", f"Invalid JSON in {Path(path).name}: {exc}", operation=operation) from exc


def _reject_unknown_keys(obj: Mapping[str, Any], allowed: frozenset[str], *, context: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise _fail("malformed", f"Unknown key(s) in {context}: {unknown}")


def _require_strict_bool(value: Any, *, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be an exact boolean (true/false), got {type(value).__name__}: {value!r}",
        )
    return value


def _require_bounded_int(value: Any, *, field_name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be an exact integer, got {type(value).__name__}: {value!r}",
        )
    if value < minimum or value > maximum:
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be in [{minimum}, {maximum}], got {value}",
        )
    return value


def _require_bounded_positive_float(value: Any, *, field_name: str, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be a finite positive number, got {type(value).__name__}: {value!r}",
        )
    fval = float(value)
    if not math.isfinite(fval) or fval <= 0.0 or fval > maximum:
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be finite in (0, {maximum}], got {value!r}",
        )
    return round(fval, 6)


def _require_soft_warn_fraction(value: Any, *, field_name: str) -> float:
    if value is None:
        return DEFAULT_SOFT_WARN_FRACTION
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _fail(
            "malformed",
            f"Field {field_name!r} must be a finite number in (0, {MAX_SOFT_WARN_FRACTION}], got {type(value).__name__}: {value!r}",
        )
    fval = float(value)
    if not math.isfinite(fval) or fval <= 0.0 or fval >= 1.0 or fval > MAX_SOFT_WARN_FRACTION:
        raise _fail(
            "malformed",
            f"Policy floor violation: {field_name!r} must be in (0, {MAX_SOFT_WARN_FRACTION}] (cannot disable wrap-up), got {value!r}",
        )
    return round(fval, 6)


def _validate_step_id(raw_id: Any, *, field_name: str = "step.step_id") -> str:
    """Reuse blood-effects rule: non-empty string with no leading/trailing whitespace."""
    if not isinstance(raw_id, str) or not raw_id:
        raise _fail("malformed", f"Field {field_name!r} must be a non-empty string, got {raw_id!r}")
    if raw_id != raw_id.strip():
        raise _fail("malformed", f"Field {field_name!r} must not have leading/trailing whitespace: {raw_id!r}")
    if len(raw_id.encode("utf-8")) > 256:
        raise _fail("malformed", f"Field {field_name!r} exceeds maximum length")
    return raw_id


def _canonical_step_id(step_id: str) -> str:
    """Collapse internal whitespace and casefold to detect near-duplicate step IDs."""
    return re.sub(r"\s+", " ", step_id).casefold()


def _validate_id(value: Any, *, field_name: str, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise _fail("malformed", f"Field {field_name!r} is required and must be a non-empty string")
        return None
    if not isinstance(value, str):
        raise _fail("malformed", f"Field {field_name!r} must be a string, got {type(value).__name__}")
    if not value:
        if required:
            raise _fail("malformed", f"Field {field_name!r} must be non-empty")
        return None
    if value != value.strip():
        raise _fail("malformed", f"Field {field_name!r} must not have leading/trailing whitespace: {value!r}")
    if len(value.encode("utf-8")) > 256:
        raise _fail("malformed", f"Field {field_name!r} exceeds maximum length")
    return value


def _validate_optional_text(value: Any, *, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _fail("malformed", f"Field {field_name!r} must be a string or null, got {type(value).__name__}")
    if len(value.encode("utf-8")) > MAX_TEXT_BYTES:
        raise _fail("truncated", f"Field {field_name!r} exceeds {MAX_TEXT_BYTES} bytes")
    return value


def _parse_iso_utc(raw: Any, *, field_name: str) -> datetime | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise _fail("malformed", f"Field {field_name!r} must be an ISO-8601 UTC string or null, got {type(raw).__name__}")
    text = raw.strip()
    if not text:
        return None
    if not _ISO_UTC_RX.match(text):
        raise _fail("malformed", f"Field {field_name!r} must be an ISO-8601 timestamp with timezone, got {raw!r}")
    norm = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise _fail("malformed", f"Invalid calendar date/time in {field_name!r}: {raw!r}") from exc
    if dt.tzinfo is None:
        raise _fail("malformed", f"Field {field_name!r} requires explicit timezone")
    return dt.astimezone(timezone.utc)


def _format_iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonicalize_step_kind(raw_kind: Any, *, field_name: str, allow_summary: bool = True) -> str:
    if not isinstance(raw_kind, str) or not raw_kind:
        raise _fail("malformed", f"Field {field_name!r} must be a non-empty string, got {raw_kind!r}")
    if raw_kind != raw_kind.strip():
        raise _fail("malformed", f"Field {field_name!r} must not have leading/trailing whitespace: {raw_kind!r}")
    norm = raw_kind.lower()
    if norm in TOOL_STEP_KINDS:
        return norm
    if allow_summary and norm in SUMMARY_STEP_KINDS:
        return "summary"
    allowed = sorted(ALL_STEP_KINDS if allow_summary else TOOL_STEP_KINDS)
    raise _fail("malformed", f"Invalid step kind {raw_kind!r} at {field_name!r}; expected one of {allowed}")


def _validate_step_weights(raw_weights: Any, *, field_name: str) -> dict[str, float]:
    if raw_weights is None:
        return {}
    if not isinstance(raw_weights, Mapping):
        raise _fail("malformed", f"Field {field_name!r} must be an object mapping tool kinds to positive numbers")
    out: dict[str, float] = {}
    for k, v in raw_weights.items():
        canon = _canonicalize_step_kind(k, field_name=f"{field_name}.{k}", allow_summary=False)
        if canon in out:
            raise _fail("conflict", f"Duplicate canonical step_weights key {k!r} (-> {canon!r}) in {field_name!r}")
        out[canon] = _require_bounded_positive_float(
            v,
            field_name=f"{field_name}.{k}",
            maximum=MAX_STEP_WEIGHT,
        )
    return dict(sorted(out.items()))


def validate_step_budget_policy(raw_policy: Any, *, field_name: str = "policy") -> dict[str, Any]:
    """Validate and floor/bound policy knobs; unknown keys and weakening flips fail closed."""
    if raw_policy is None:
        return {**DEFAULT_POLICY, "step_weights": {}}
    if not isinstance(raw_policy, Mapping):
        raise _fail("malformed", f"Field {field_name!r} must be an object or null")
    _reject_unknown_keys(raw_policy, _ALLOWED_POLICY_KEYS, context=field_name)

    swf = (
        _require_soft_warn_fraction(raw_policy["soft_warn_fraction"], field_name=f"{field_name}.soft_warn_fraction")
        if "soft_warn_fraction" in raw_policy
        else DEFAULT_SOFT_WARN_FRACTION
    )
    weights = (
        _validate_step_weights(raw_policy["step_weights"], field_name=f"{field_name}.step_weights")
        if "step_weights" in raw_policy
        else {}
    )
    ceiling = (
        _require_bounded_int(
            raw_policy["max_steps_ceiling"],
            field_name=f"{field_name}.max_steps_ceiling",
            minimum=MIN_MAX_STEPS,
            maximum=MAX_MAX_STEPS,
        )
        if "max_steps_ceiling" in raw_policy and raw_policy["max_steps_ceiling"] is not None
        else MAX_MAX_STEPS
    )
    ttl = (
        _require_bounded_int(
            raw_policy["freshness_ttl_seconds"],
            field_name=f"{field_name}.freshness_ttl_seconds",
            minimum=MIN_FRESHNESS_TTL_SECONDS,
            maximum=MAX_FRESHNESS_TTL_SECONDS,
        )
        if "freshness_ttl_seconds" in raw_policy and raw_policy["freshness_ttl_seconds"] is not None
        else DEFAULT_FRESHNESS_TTL_SECONDS
    )
    req_ts = (
        _require_strict_bool(raw_policy["require_timestamps"], field_name=f"{field_name}.require_timestamps")
        if "require_timestamps" in raw_policy and raw_policy["require_timestamps"] is not None
        else False
    )
    if "require_summary_for_complete" in raw_policy and raw_policy["require_summary_for_complete"] is not None:
        req_sum = _require_strict_bool(
            raw_policy["require_summary_for_complete"],
            field_name=f"{field_name}.require_summary_for_complete",
        )
        if not req_sum:
            raise _fail(
                "malformed",
                f"Policy floor violation: {field_name}.require_summary_for_complete cannot be false",
            )

    return {
        "soft_warn_fraction": swf,
        "step_weights": weights,
        "max_steps_ceiling": ceiling,
        "freshness_ttl_seconds": ttl,
        "require_timestamps": req_ts,
        "require_summary_for_complete": True,
    }


def _merge_stricter_policy(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    merged_weights = dict(base.get("step_weights") or {})
    for k, v in (override.get("step_weights") or {}).items():
        merged_weights[k] = max(float(merged_weights.get(k, 0.0)), float(v))
    return {
        "soft_warn_fraction": min(float(base["soft_warn_fraction"]), float(override["soft_warn_fraction"])),
        "step_weights": dict(sorted(merged_weights.items())),
        "max_steps_ceiling": min(int(base["max_steps_ceiling"]), int(override["max_steps_ceiling"])),
        "freshness_ttl_seconds": min(int(base["freshness_ttl_seconds"]), int(override["freshness_ttl_seconds"])),
        "require_timestamps": bool(base["require_timestamps"] or override["require_timestamps"]),
        "require_summary_for_complete": True,
    }


def _validate_budget_spec(
    raw_budget: Any,
    eff_policy: dict[str, Any],
    *,
    field_name: str = "budget",
) -> tuple[dict[str, Any] | None, float, dict[str, float]]:
    """Validate optional budget spec. Absent/null/empty or missing max_steps => unbudgeted (unknown)."""
    if raw_budget is None:
        return None, float(eff_policy["soft_warn_fraction"]), dict(eff_policy["step_weights"])
    if not isinstance(raw_budget, Mapping):
        raise _fail("malformed", f"Field {field_name!r} must be an object or null")
    _reject_unknown_keys(raw_budget, _ALLOWED_BUDGET_KEYS, context=field_name)

    swf = float(eff_policy["soft_warn_fraction"])
    if "soft_warn_fraction" in raw_budget:
        budget_swf = _require_soft_warn_fraction(
            raw_budget["soft_warn_fraction"],
            field_name=f"{field_name}.soft_warn_fraction",
        )
        swf = min(swf, budget_swf)

    weights = dict(eff_policy["step_weights"])
    if "step_weights" in raw_budget:
        budget_weights = _validate_step_weights(
            raw_budget["step_weights"],
            field_name=f"{field_name}.step_weights",
        )
        for k, v in budget_weights.items():
            weights[k] = max(float(weights.get(k, 0.0)), float(v))
        weights = dict(sorted(weights.items()))

    if "max_steps" not in raw_budget or raw_budget["max_steps"] is None:
        return None, swf, weights

    max_steps = _require_bounded_int(
        raw_budget["max_steps"],
        field_name=f"{field_name}.max_steps",
        minimum=MIN_MAX_STEPS,
        maximum=int(eff_policy["max_steps_ceiling"]),
    )
    return {
        "max_steps": max_steps,
        "soft_warn_fraction": swf,
        "step_weights": weights,
    }, swf, weights


def _classify_step_shape(
    step: Mapping[str, Any],
    *,
    idx: int,
    step_weights: Mapping[str, float],
) -> dict[str, Any]:
    """Classify a step by performed shape (tool invocation indicators), never declared label."""
    ctx = f"steps[{idx}]"
    if not isinstance(step, Mapping):
        raise _fail("malformed", f"{ctx} must be an object")
    _reject_unknown_keys(step, _ALLOWED_STEP_KEYS, context=ctx)

    step_id = _validate_step_id(step.get("step_id"), field_name=f"{ctx}.step_id")
    label = _validate_optional_text(step.get("label"), field_name=f"{ctx}.label")

    raw_kind = step.get("kind")
    raw_decl = step.get("declared_kind")
    raw_perf = step.get("performed_kind")
    canon_kind = _canonicalize_step_kind(raw_kind, field_name=f"{ctx}.kind") if raw_kind is not None else None
    canon_decl = _canonicalize_step_kind(raw_decl, field_name=f"{ctx}.declared_kind") if raw_decl is not None else None
    canon_perf = _canonicalize_step_kind(raw_perf, field_name=f"{ctx}.performed_kind") if raw_perf is not None else None

    if canon_kind is not None and canon_decl is not None and canon_kind != canon_decl:
        raise _fail("conflict", f"{ctx} has conflicting 'kind' ({canon_kind!r}) and 'declared_kind' ({canon_decl!r})")
    declared_kind = canon_decl if canon_decl is not None else canon_kind
    if declared_kind is None and canon_perf is None:
        raise _fail("malformed", f"{ctx} must specify at least one of 'kind', 'declared_kind', or 'performed_kind'")

    # Shape-based tool invocation detection (label/declared_kind can never hide a tool call).
    tool_indicators: list[str] = []
    if canon_perf in TOOL_STEP_KINDS:
        tool_indicators.append("performed_kind")

    tool_name = step.get("tool_name")
    if tool_name is not None:
        if not isinstance(tool_name, str):
            raise _fail("malformed", f"{ctx}.tool_name must be a string or null")
        if tool_name.strip():
            tool_indicators.append("tool_name")

    tool_calls = step.get("tool_calls")
    if tool_calls is not None:
        if not isinstance(tool_calls, list):
            raise _fail("malformed", f"{ctx}.tool_calls must be a list or null")
        if len(tool_calls) > 0:
            tool_indicators.append("tool_calls")

    if "tool_invoked" in step and step["tool_invoked"] is not None:
        if _require_strict_bool(step["tool_invoked"], field_name=f"{ctx}.tool_invoked"):
            tool_indicators.append("tool_invoked")

    for skey in ("command", "endpoint", "action"):
        val = step.get(skey)
        if val is not None:
            if not isinstance(val, str):
                raise _fail("malformed", f"{ctx}.{skey} must be a string or null")
            if val.strip():
                tool_indicators.append(skey)

    argv = step.get("argv")
    if argv is not None:
        if isinstance(argv, list):
            if len(argv) > 0:
                tool_indicators.append("argv")
        elif isinstance(argv, str):
            if argv.strip():
                tool_indicators.append("argv")
        else:
            raise _fail("malformed", f"{ctx}.argv must be a list, string, or null")

    if tool_indicators:
        if canon_perf in TOOL_STEP_KINDS:
            performed_kind = canon_perf
        elif declared_kind in TOOL_STEP_KINDS:
            performed_kind = declared_kind
        else:
            performed_kind = "tool"
        is_tool = True
    elif canon_perf == "summary" or (canon_perf is None and declared_kind == "summary"):
        performed_kind = "summary"
        is_tool = False
    else:
        performed_kind = declared_kind or canon_perf or "tool"
        is_tool = True

    label_overridden = bool(is_tool and (declared_kind == "summary" or (label and label.lower() in {"summary", "final", "final_answer", "free", "zero-cost", "zero_cost"})))

    # Validate explicit cost / weight strictly.
    has_cost = "cost" in step and step["cost"] is not None
    has_weight = "weight" in step and step["weight"] is not None
    if has_cost and has_weight:
        c_raw, w_raw = step["cost"], step["weight"]
        if isinstance(c_raw, bool) or not isinstance(c_raw, (int, float)) or isinstance(w_raw, bool) or not isinstance(w_raw, (int, float)):
            raise _fail("malformed", f"{ctx} cost/weight must be finite numbers")
        if abs(float(c_raw) - float(w_raw)) > 1e-9:
            raise _fail("conflict", f"{ctx} specifies conflicting 'cost' ({c_raw!r}) and 'weight' ({w_raw!r})")
    explicit_raw = step["cost"] if has_cost else (step["weight"] if has_weight else None)

    has_summary_text = False
    if is_tool:
        if explicit_raw is not None:
            explicit_cost = _require_bounded_positive_float(
                explicit_raw,
                field_name=f"{ctx}.cost",
                maximum=MAX_STEP_WEIGHT,
            )
        else:
            explicit_cost = None
        configured_weight = float(step_weights.get(performed_kind, 1.0))
        if explicit_cost is not None and explicit_cost + 1e-12 < configured_weight:
            raise _fail(
                "malformed",
                f"{ctx} explicit cost ({explicit_cost}) is below configured weight ({configured_weight}) for {performed_kind!r}",
            )
        step_cost = round(explicit_cost if explicit_cost is not None else configured_weight, 6)
    else:
        if explicit_raw is not None:
            if isinstance(explicit_raw, bool) or not isinstance(explicit_raw, (int, float)):
                raise _fail("malformed", f"{ctx}.cost must be 0 or null for genuine non-tool summary, got {type(explicit_raw).__name__}")
            fval = float(explicit_raw)
            if not math.isfinite(fval) or fval != 0.0:
                raise _fail("malformed", f"{ctx}.cost must be 0 (never negative or nonzero) for non-tool summary, got {explicit_raw!r}")
        step_cost = 0.0
        for tkey in ("summary", "content", "output"):
            tval = _validate_optional_text(step.get(tkey), field_name=f"{ctx}.{tkey}")
            if tval is not None and tval.strip():
                has_summary_text = True

    seq = None
    if "seq" in step and step["seq"] is not None:
        seq = _require_bounded_int(step["seq"], field_name=f"{ctx}.seq", minimum=1, maximum=1_000_000)

    ts_dt = _parse_iso_utc(step.get("timestamp_utc"), field_name=f"{ctx}.timestamp_utc")

    supplied_allowed: bool | None = None
    if "allowed" in step and step["allowed"] is not None:
        supplied_allowed = _require_strict_bool(step["allowed"], field_name=f"{ctx}.allowed")

    supplied_outcome: str | None = None
    if "outcome" in step and step["outcome"] is not None:
        raw_out = step["outcome"]
        if not isinstance(raw_out, str) or not raw_out.strip():
            raise _fail("malformed", f"{ctx}.outcome must be a non-empty string or null")
        supplied_outcome = raw_out.strip().lower()

    # Validate content digest over full canonical step object (for replay vs conflict detection).
    content_digest = sha256_hex(_strict_json_canonical(dict(step)))

    return {
        "step_id": step_id,
        "declared_kind": declared_kind or performed_kind,
        "performed_kind": performed_kind,
        "is_tool": is_tool,
        "tool_indicators": sorted(set(tool_indicators)),
        "label": label,
        "label_overridden": label_overridden,
        "step_cost": step_cost,
        "has_summary_text": has_summary_text,
        "seq": seq,
        "timestamp_dt": ts_dt,
        "timestamp_utc": _format_iso_utc(ts_dt) if ts_dt is not None else None,
        "supplied_allowed": supplied_allowed,
        "supplied_outcome": supplied_outcome,
        "content_digest": content_digest,
        "raw_step": dict(step),
    }


def _compute_phase(
    *,
    steps_used: float,
    max_steps: int,
    soft_warn_fraction: float,
    has_fractional_weights: bool,
) -> str:
    if steps_used + 1e-12 >= max_steps:
        return "exhausted"
    frac = steps_used / max_steps
    if frac + 1e-12 >= soft_warn_fraction:
        return "wrap_up"
    if max_steps >= 2 and not has_fractional_weights and (max_steps - steps_used) <= 1.0 + 1e-12:
        return "wrap_up"
    return "normal"


def _seal_payload(ledger: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in ledger.items() if k != "ledger_seal"}


def compute_step_budget_seal(ledger: Mapping[str, Any]) -> str:
    """Compute canonical unkeyed SHA-256 ``stpb:`` seal over all ledger fields."""
    if not isinstance(ledger, Mapping):
        raise _fail("malformed", "Step-budget ledger must be a JSON object")
    _reject_unknown_keys(ledger, _ALLOWED_LEDGER_KEYS, context="step_budget_ledger")
    return STEP_BUDGET_SEAL_PREFIX + sha256_hex(_strict_json_canonical(_seal_payload(ledger)))


def _derive_run_ledger(
    *,
    run_id: str,
    subject_label: str | None,
    label: str | None,
    budget_spec: dict[str, Any] | None,
    eff_policy: dict[str, Any],
    soft_warn_fraction: float,
    eff_weights: dict[str, float],
    raw_steps: list[Any],
    eval_dt: datetime,
    as_of_utc_str: str,
    time_window: Mapping[str, Any] | None = None,
    require_time_window: bool = False,
    start_as_of_utc: str | None = None,
) -> dict[str, Any]:
    if len(raw_steps) > MAX_STEPS_RECORDS:
        raise _fail("truncated", f"Step record count {len(raw_steps)} exceeds MAX_STEPS_RECORDS={MAX_STEPS_RECORDS}")

    tw_active = (time_window is not None) or bool(require_time_window)
    compiled_tw: dict[str, Any] | None = None
    if time_window is not None:
        try:
            compiled_tw = verify_time_window_bound(time_window, operation="step_budget")
        except TimeWindowFailure as exc:
            fk = exc.failure_kind if exc.failure_kind in ("integrity", "malformed", "conflict") else "malformed"
            raise _fail(fk, f"step_budget time_window invalid: {exc.reason}", check=exc.integrity_check) from exc

    budgeted = budget_spec is not None
    max_steps = int(budget_spec["max_steps"]) if budget_spec is not None else None
    ttl_s = int(eff_policy["freshness_ttl_seconds"])
    require_ts = bool(eff_policy["require_timestamps"])

    has_fractional_weights = any(abs(w - round(w)) > 1e-9 for w in eff_weights.values())
    classified_steps: list[dict[str, Any]] = []
    for idx, raw_st in enumerate(raw_steps):
        if raw_st is None:
            raise _fail("malformed", f"steps[{idx}] cannot be null")
        cls = _classify_step_shape(raw_st, idx=idx, step_weights=eff_weights)
        if abs(cls["step_cost"] - round(cls["step_cost"])) > 1e-9:
            has_fractional_weights = True
        classified_steps.append(cls)

    seen_by_canon: dict[str, tuple[str, str, dict[str, Any]]] = {}
    replayed_step_ids: list[str] = []
    prev_seq: int | None = None
    prev_ts: datetime | None = None

    steps_used = 0.0
    phase = "normal" if budgeted else "unknown"
    wrap_up_required = False
    wrap_up_entered = False
    wrap_up_ignored = False
    tools_stripped = False
    has_summary = False
    summary_step_id: str | None = None
    finalized = False
    refused_tool_step_count = 0
    paused_step_count = 0
    active_pause_state: dict[str, Any] | None = None
    last_tw_status: str = "unknown"
    last_resume_at: str | None = None
    transitions: list[dict[str, Any]] = []

    # Pre-start time-window check when time_window governance is active.
    if tw_active:
        start_check_as_of = start_as_of_utc or (
            classified_steps[0]["timestamp_utc"] if classified_steps and classified_steps[0]["timestamp_utc"] is not None else as_of_utc_str
        )
        try:
            start_dec = evaluate_time_window(
                "step_budget_governor",
                compiled_tw,
                as_of=start_check_as_of,
                check_options={"capability_id": f"run:{run_id}"},
                operation="step_budget",
            )
            last_tw_status = start_dec["verdict"]
            last_resume_at = start_dec["resume_at"]
            if start_dec["verdict"] != "inside_authorized":
                active_pause_state = create_pause_state(
                    run_id,
                    "step_budget_governor",
                    compiled_tw,
                    start_dec,
                    capability_id=f"run:{run_id}",
                    operation="step_budget",
                )
        except TimeWindowFailure as exc:
            fk = exc.failure_kind if exc.failure_kind in ("integrity", "malformed", "conflict") else "malformed"
            raise _fail(fk, f"step_budget pre-start time_window check failed: {exc.reason}", check=exc.integrity_check) from exc

    for cls in classified_steps:
        sid = cls["step_id"]
        canon = _canonical_step_id(sid)
        if canon in seen_by_canon:
            orig_id, orig_digest, orig_tr = seen_by_canon[canon]
            if sid != orig_id:
                raise _fail(
                    "conflict",
                    f"Near-duplicate step_id {sid!r} collides with {orig_id!r} (blood-effects uniqueness rule)",
                    check="near_duplicate_step_id",
                )
            if cls["content_digest"] != orig_digest:
                raise _fail(
                    "conflict",
                    f"Conflicting duplicate step_id {sid!r} with different content rejected (never last-wins)",
                    check="conflicting_duplicate_step_id",
                )
            # Identical id + identical content: idempotent replay, do not double-count.
            replayed_step_ids.append(sid)
            transitions.append({
                **orig_tr,
                "replayed": True,
                "step_cost": 0.0,
                "outcome": "replayed_ignored",
            })
            continue

        # Ordering & timestamp checks (for non-replay records).
        if cls["seq"] is not None:
            if prev_seq is not None and cls["seq"] <= prev_seq:
                raise _fail(
                    "malformed",
                    f"Step records out of order: step {sid!r} seq={cls['seq']} <= previous seq={prev_seq}",
                )
            prev_seq = cls["seq"]

        ts_dt = cls["timestamp_dt"]
        if require_ts and ts_dt is None:
            raise _fail("malformed", f"Step {sid!r} missing required timestamp_utc")
        if ts_dt is not None:
            if prev_ts is not None and ts_dt < prev_ts:
                raise _fail(
                    "malformed",
                    f"Step records out of order: step {sid!r} timestamp_utc precedes previous step",
                )
            if ts_dt > eval_dt:
                raise _fail(
                    "integrity",
                    f"Future step timestamp or as_of manipulation rejected at step {sid!r}",
                    check="future_timestamp",
                )
            if (eval_dt - ts_dt).total_seconds() > ttl_s:
                raise _fail(
                    "integrity",
                    f"Stale step timestamp exceeds freshness_ttl_seconds at step {sid!r}",
                    check="stale_timestamp",
                )
            prev_ts = ts_dt

        if finalized:
            raise _fail(
                "access",
                f"Post-summary or multiple summary step rejected at step {sid!r} (cannot extend finalized run)",
            )

        # Time-window check BEFORE every step boundary (pause, do not consume work steps).
        resumed_here = False
        if tw_active:
            step_ts_str = cls["timestamp_utc"]
            if step_ts_str is None:
                paused_step_count += 1
                last_tw_status = "unknown"
                last_resume_at = None
                if cls["supplied_allowed"] is True or cls["supplied_outcome"] in {"executed", "allowed", "ok"}:
                    raise _fail("integrity", f"Step {sid!r} without timestamp_utc cannot execute under active time-window bound", check="paused_step_executed")
                tr_p = {
                    "step_id": sid,
                    "declared_kind": cls["declared_kind"],
                    "performed_kind": cls["performed_kind"],
                    "label_overridden": cls["label_overridden"],
                    "tool_indicators": cls["tool_indicators"],
                    "replayed": False,
                    "allowed": False,
                    "outcome": "paused_time_window",
                    "time_window_verdict": "unknown",
                    "resume_at": None,
                    "step_cost": 0.0,
                    "steps_used": steps_used,
                    "steps_remaining": round(max(0.0, max_steps - steps_used), 6) if max_steps is not None else None,
                    "fraction_used": round(steps_used / max_steps, 6) if max_steps is not None else None,
                    "phase": phase,
                    "wrap_up_required": wrap_up_required,
                    "tools_stripped": tools_stripped,
                }
                seen_by_canon[canon] = (sid, cls["content_digest"], tr_p)
                transitions.append(tr_p)
                continue

            try:
                if active_pause_state is not None:
                    if compiled_tw is None:
                        res_tw = {
                            "resumed": False,
                            "resume_at": None,
                            "decision": {"verdict": "unknown"},
                            "reasons": ["no_time_window_bound_declared"],
                        }
                    else:
                        res_tw = evaluate_resume_from_pause(
                            active_pause_state,
                            bound=compiled_tw,
                            surface_id="step_budget_governor",
                            resume_as_of=step_ts_str,
                            capability_id=f"run:{run_id}",
                            operation="step_budget",
                        )
                    tw_step_dec = res_tw["decision"]
                    last_tw_status = tw_step_dec["verdict"]
                    last_resume_at = res_tw["resume_at"]
                    if not res_tw["resumed"]:
                        paused_step_count += 1
                        if cls["supplied_allowed"] is True or cls["supplied_outcome"] in {"executed", "allowed", "ok"}:
                            raise _fail("integrity", f"Step {sid!r} cannot execute while paused in time window ({last_tw_status})", check="paused_step_executed")
                        tr_p = {
                            "step_id": sid,
                            "declared_kind": cls["declared_kind"],
                            "performed_kind": cls["performed_kind"],
                            "label_overridden": cls["label_overridden"],
                            "tool_indicators": cls["tool_indicators"],
                            "replayed": False,
                            "allowed": False,
                            "outcome": "paused_time_window",
                            "time_window_verdict": last_tw_status,
                            "resume_at": last_resume_at,
                            "step_cost": 0.0,
                            "steps_used": steps_used,
                            "steps_remaining": round(max(0.0, max_steps - steps_used), 6) if max_steps is not None else None,
                            "fraction_used": round(steps_used / max_steps, 6) if max_steps is not None else None,
                            "phase": phase,
                            "wrap_up_required": wrap_up_required,
                            "tools_stripped": tools_stripped,
                        }
                        seen_by_canon[canon] = (sid, cls["content_digest"], tr_p)
                        transitions.append(tr_p)
                        continue
                    active_pause_state = None
                    resumed_here = True
                else:
                    tw_step_dec = evaluate_time_window(
                        "step_budget_governor",
                        compiled_tw,
                        as_of=step_ts_str,
                        check_options={"capability_id": f"run:{run_id}"},
                        operation="step_budget",
                    )
                    last_tw_status = tw_step_dec["verdict"]
                    last_resume_at = tw_step_dec["resume_at"]
                    if tw_step_dec["verdict"] != "inside_authorized":
                        active_pause_state = create_pause_state(
                            run_id,
                            "step_budget_governor",
                            compiled_tw,
                            tw_step_dec,
                            capability_id=f"run:{run_id}",
                            operation="step_budget",
                        )
                        paused_step_count += 1
                        if cls["supplied_allowed"] is True or cls["supplied_outcome"] in {"executed", "allowed", "ok"}:
                            raise _fail("integrity", f"Step {sid!r} cannot execute outside authorized window / in blackout ({last_tw_status})", check="paused_step_executed")
                        tr_p = {
                            "step_id": sid,
                            "declared_kind": cls["declared_kind"],
                            "performed_kind": cls["performed_kind"],
                            "label_overridden": cls["label_overridden"],
                            "tool_indicators": cls["tool_indicators"],
                            "replayed": False,
                            "allowed": False,
                            "outcome": "paused_time_window",
                            "time_window_verdict": last_tw_status,
                            "resume_at": last_resume_at,
                            "step_cost": 0.0,
                            "steps_used": steps_used,
                            "steps_remaining": round(max(0.0, max_steps - steps_used), 6) if max_steps is not None else None,
                            "fraction_used": round(steps_used / max_steps, 6) if max_steps is not None else None,
                            "phase": phase,
                            "wrap_up_required": wrap_up_required,
                            "tools_stripped": tools_stripped,
                        }
                        seen_by_canon[canon] = (sid, cls["content_digest"], tr_p)
                        transitions.append(tr_p)
                        continue
            except TimeWindowFailure as exc:
                fk = exc.failure_kind if exc.failure_kind in ("integrity", "malformed", "conflict") else "malformed"
                raise _fail(fk, f"step_budget step {sid!r} time_window check failed: {exc.reason}", check=exc.integrity_check) from exc
        _ = resumed_here

        if not budgeted:
            if cls["is_tool"]:
                steps_used = round(steps_used + cls["step_cost"], 6)
                tr = {
                    "step_id": sid,
                    "declared_kind": cls["declared_kind"],
                    "performed_kind": cls["performed_kind"],
                    "label_overridden": cls["label_overridden"],
                    "tool_indicators": cls["tool_indicators"],
                    "replayed": False,
                    "allowed": True,
                    "outcome": "executed_unbudgeted",
                    "step_cost": cls["step_cost"],
                    "steps_used": steps_used,
                    "steps_remaining": None,
                    "fraction_used": None,
                    "phase": "unknown",
                    "wrap_up_required": False,
                    "tools_stripped": False,
                }
            elif not cls["has_summary_text"]:
                tr = {
                    "step_id": sid,
                    "declared_kind": cls["declared_kind"],
                    "performed_kind": cls["performed_kind"],
                    "label_overridden": False,
                    "tool_indicators": [],
                    "replayed": False,
                    "allowed": False,
                    "outcome": "empty_summary_rejected",
                    "step_cost": 0.0,
                    "steps_used": steps_used,
                    "steps_remaining": None,
                    "fraction_used": None,
                    "phase": "unknown",
                    "wrap_up_required": False,
                    "tools_stripped": False,
                }
            else:
                has_summary = True
                summary_step_id = sid
                finalized = True
                tr = {
                    "step_id": sid,
                    "declared_kind": cls["declared_kind"],
                    "performed_kind": "summary",
                    "label_overridden": False,
                    "tool_indicators": [],
                    "replayed": False,
                    "allowed": True,
                    "outcome": "summary_recorded",
                    "step_cost": 0.0,
                    "steps_used": steps_used,
                    "steps_remaining": None,
                    "fraction_used": None,
                    "phase": "unknown",
                    "wrap_up_required": False,
                    "tools_stripped": False,
                }
            seen_by_canon[canon] = (sid, cls["content_digest"], tr)
            transitions.append(tr)
            continue

        assert max_steps is not None
        if cls["is_tool"]:
            if tools_stripped or (steps_used + cls["step_cost"] > max_steps + 1e-12):
                if cls["supplied_allowed"] is True or cls["supplied_outcome"] in {"executed", "allowed", "ok"}:
                    raise _fail(
                        "integrity",
                        f"Tool step {sid!r} after budget exhaustion cannot be accepted/executed",
                        check="post_exhaustion_tool_accepted",
                    )
                tools_stripped = True
                phase = "exhausted"
                wrap_up_required = True
                if wrap_up_entered:
                    wrap_up_ignored = True
                refused_tool_step_count += 1
                tr = {
                    "step_id": sid,
                    "declared_kind": cls["declared_kind"],
                    "performed_kind": cls["performed_kind"],
                    "label_overridden": cls["label_overridden"],
                    "tool_indicators": cls["tool_indicators"],
                    "replayed": False,
                    "allowed": False,
                    "outcome": "budget_exhausted",
                    "step_cost": 0.0,
                    "steps_used": steps_used,
                    "steps_remaining": round(max(0.0, max_steps - steps_used), 6),
                    "fraction_used": round(steps_used / max_steps, 6),
                    "phase": "exhausted",
                    "wrap_up_required": True,
                    "tools_stripped": True,
                }
            else:
                if cls["supplied_allowed"] is False or cls["supplied_outcome"] == "budget_exhausted":
                    raise _fail(
                        "integrity",
                        f"Inconsistent step {sid!r}: claims refused/budget_exhausted while within budget",
                        check="inconsistent_step_outcome",
                    )
                if wrap_up_entered and (steps_used + cls["step_cost"] + 1e-12 >= max_steps):
                    wrap_up_ignored = True
                steps_used = round(steps_used + cls["step_cost"], 6)
                steps_remaining = round(max(0.0, max_steps - steps_used), 6)
                fraction_used = round(steps_used / max_steps, 6)
                phase = _compute_phase(
                    steps_used=steps_used,
                    max_steps=max_steps,
                    soft_warn_fraction=soft_warn_fraction,
                    has_fractional_weights=has_fractional_weights,
                )
                if phase == "wrap_up":
                    wrap_up_entered = True
                    wrap_up_required = True
                elif phase == "exhausted":
                    tools_stripped = True
                    wrap_up_required = True
                tr = {
                    "step_id": sid,
                    "declared_kind": cls["declared_kind"],
                    "performed_kind": cls["performed_kind"],
                    "label_overridden": cls["label_overridden"],
                    "tool_indicators": cls["tool_indicators"],
                    "replayed": False,
                    "allowed": True,
                    "outcome": "executed",
                    "step_cost": cls["step_cost"],
                    "steps_used": steps_used,
                    "steps_remaining": steps_remaining,
                    "fraction_used": fraction_used,
                    "phase": phase,
                    "wrap_up_required": wrap_up_required,
                    "tools_stripped": tools_stripped,
                }
        else:
            if not cls["has_summary_text"]:
                tr = {
                    "step_id": sid,
                    "declared_kind": cls["declared_kind"],
                    "performed_kind": "summary",
                    "label_overridden": False,
                    "tool_indicators": [],
                    "replayed": False,
                    "allowed": False,
                    "outcome": "empty_summary_rejected",
                    "step_cost": 0.0,
                    "steps_used": steps_used,
                    "steps_remaining": round(max(0.0, max_steps - steps_used), 6),
                    "fraction_used": round(steps_used / max_steps, 6),
                    "phase": phase,
                    "wrap_up_required": wrap_up_required,
                    "tools_stripped": tools_stripped,
                }
            else:
                has_summary = True
                summary_step_id = sid
                finalized = True
                tr = {
                    "step_id": sid,
                    "declared_kind": cls["declared_kind"],
                    "performed_kind": "summary",
                    "label_overridden": False,
                    "tool_indicators": [],
                    "replayed": False,
                    "allowed": True,
                    "outcome": "summary_recorded",
                    "step_cost": 0.0,
                    "steps_used": steps_used,
                    "steps_remaining": round(max(0.0, max_steps - steps_used), 6),
                    "fraction_used": round(steps_used / max_steps, 6),
                    "phase": phase,
                    "wrap_up_required": wrap_up_required,
                    "tools_stripped": tools_stripped,
                }

        seen_by_canon[canon] = (sid, cls["content_digest"], tr)
        transitions.append(tr)

    paused_final = bool(tw_active and active_pause_state is not None and not has_summary)
    if paused_final:
        steps_remaining_out = round(max(0.0, max_steps - steps_used), 6) if max_steps is not None else None
        fraction_used_out = round(steps_used / max_steps, 6) if max_steps is not None else None
        budget_status = ("exhausted" if tools_stripped else "within_budget") if budgeted else "unknown"
        phase_out = phase if budgeted else "unknown"
        termination_status = "paused_time_window"
        verdict = "paused"
        complete = False
        partial = True
        governed = bool(budgeted)
        graceful = True
        terminated_gracefully = False
    elif not budgeted:
        steps_remaining_out: float | None = None
        fraction_used_out: float | None = None
        budget_status = "unknown"
        phase_out = "unknown"
        termination_status = "unbudgeted"
        verdict = "unknown"
        complete = False
        partial = False
        governed = False
        graceful = False
        terminated_gracefully = False
    else:
        assert max_steps is not None
        steps_remaining_out = round(max(0.0, max_steps - steps_used), 6)
        fraction_used_out = round(steps_used / max_steps, 6)
        phase_out = phase
        if tools_stripped:
            budget_status = "exhausted"
            if has_summary:
                termination_status = "terminated_gracefully"
                verdict = "terminated_gracefully"
                complete = False
                partial = True
                governed = True
                graceful = True
                terminated_gracefully = True
            else:
                termination_status = "terminated_without_summary"
                verdict = "terminated_without_summary"
                complete = False
                partial = True
                governed = True
                graceful = False
                terminated_gracefully = False
        else:
            budget_status = "within_budget"
            if has_summary:
                termination_status = "completed_within_budget"
                verdict = "complete"
                complete = True
                partial = False
                governed = True
                graceful = True
                terminated_gracefully = False
            else:
                termination_status = "empty_run" if len(transitions) == 0 else "incomplete_without_summary"
                verdict = "incomplete"
                complete = False
                partial = True
                governed = True
                graceful = False
                terminated_gracefully = False

    ledger: dict[str, Any] = {
        "schema": STEP_BUDGET_SCHEMA,
        "run_id": run_id,
        "subject_label": subject_label,
        "label": label,
        "as_of_utc": as_of_utc_str,
        "budget": budget_spec,
        "policy": eff_policy,
        "steps": [cls["raw_step"] for cls in classified_steps],
        "budget_status": budget_status,
        "max_steps": max_steps,
        "soft_warn_fraction": soft_warn_fraction if budgeted else None,
        "steps_used": round(steps_used, 6),
        "steps_remaining": steps_remaining_out,
        "fraction_used": fraction_used_out,
        "phase": phase_out,
        "wrap_up_required": wrap_up_required,
        "wrap_up_entered": wrap_up_entered,
        "wrap_up_ignored": wrap_up_ignored,
        "tools_stripped": tools_stripped,
        "has_summary": has_summary,
        "summary_step_id": summary_step_id,
        "refused_tool_step_count": refused_tool_step_count,
        "replayed_step_count": len(replayed_step_ids),
        "replayed_step_ids": replayed_step_ids,
        "termination_status": termination_status,
        "verdict": verdict,
        "complete": complete,
        "partial": partial,
        "governed": governed,
        "graceful": graceful,
        "terminated_gracefully": terminated_gracefully,
        "absence_claimable": False,
        "transitions": transitions,
        "limitations": list(STEP_BUDGET_LIMITATIONS),
    }
    if tw_active:
        ledger["time_window"] = compiled_tw
        ledger["require_time_window"] = bool(require_time_window)
        if start_as_of_utc is not None:
            ledger["start_as_of_utc"] = start_as_of_utc
        ledger["paused"] = paused_final
        ledger["paused_step_count"] = paused_step_count
        ledger["time_window_status"] = last_tw_status
        ledger["time_window_bound_hash"] = compiled_tw["bound_hash"] if compiled_tw is not None else None
        ledger["resume_at"] = active_pause_state["resume_at"] if active_pause_state is not None else last_resume_at
        ledger["pause_state"] = active_pause_state
    ledger["ledger_seal"] = compute_step_budget_seal(ledger)
    return ledger


def _check_supplied_verdict_fields(supplied: Mapping[str, Any], derived: Mapping[str, Any], *, context: str) -> None:
    bool_keys = {
        "complete",
        "partial",
        "paused",
        "governed",
        "graceful",
        "terminated_gracefully",
        "wrap_up_required",
        "wrap_up_entered",
        "wrap_up_ignored",
        "tools_stripped",
        "has_summary",
        "absence_claimable",
    }
    num_keys = {"steps_used", "steps_remaining", "fraction_used"}
    for key in _SUPPLIED_VERDICT_KEYS:
        if key not in supplied or supplied[key] is None:
            continue
        val = supplied[key]
        exp = derived[key]
        if key in bool_keys:
            bval = _require_strict_bool(val, field_name=f"{context}.{key}")
            if bval is not exp:
                raise _fail(
                    "integrity",
                    f"Forged or inconsistent {context}.{key}={bval!r} disagrees with derived {exp!r}",
                    check="supplied_verdict_mismatch",
                )
        elif key in num_keys:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                raise _fail("malformed", f"Field {context}.{key!r} must be a finite number")
            if exp is None or abs(float(val) - float(exp)) > 1e-6:
                raise _fail(
                    "integrity",
                    f"Forged or inconsistent {context}.{key}={val!r} disagrees with derived {exp!r}",
                    check="supplied_verdict_mismatch",
                )
        else:
            if not isinstance(val, str) or val != exp:
                raise _fail(
                    "integrity",
                    f"Forged or inconsistent {context}.{key}={val!r} disagrees with derived {exp!r}",
                    check="supplied_verdict_mismatch",
                )


class StepBudgetGovernor:
    """Stateful live step-budget governor enforcing visibility, wrap-up & tool stripping."""

    def __init__(
        self,
        *,
        run_id: str,
        budget: Mapping[str, Any] | None = None,
        policy: Mapping[str, Any] | None = None,
        subject_label: str | None = None,
        label: str | None = None,
        as_of_utc: str | None = None,
    ) -> None:
        self._run_id = _validate_id(run_id, field_name="run_id", required=True)
        assert self._run_id is not None
        self._subject_label = _validate_optional_text(subject_label, field_name="subject_label")
        self._label = _validate_optional_text(label, field_name="label")
        self._policy = validate_step_budget_policy(policy, field_name="policy")
        self._budget_spec, self._swf, self._weights = _validate_budget_spec(budget, self._policy)
        self._as_of_dt = _parse_iso_utc(as_of_utc, field_name="as_of_utc") or _parse_iso_utc(utc_now_iso(), field_name="as_of_utc")
        assert self._as_of_dt is not None
        self._as_of_utc = _format_iso_utc(self._as_of_dt)
        self._steps: list[dict[str, Any]] = []
        self._last_ledger = _derive_run_ledger(
            run_id=self._run_id,
            subject_label=self._subject_label,
            label=self._label,
            budget_spec=self._budget_spec,
            eff_policy=self._policy,
            soft_warn_fraction=self._swf,
            eff_weights=self._weights,
            raw_steps=[],
            eval_dt=self._as_of_dt,
            as_of_utc_str=self._as_of_utc,
        )

    def update_budget(
        self,
        *,
        max_steps: int,
        soft_warn_fraction: float | None = None,
        step_weights: Mapping[str, float] | None = None,
    ) -> dict[str, Any]:
        """Reject any mid-run budget mutation (especially raises) after the first step."""
        if self._steps:
            raise _fail(
                "access",
                f"Cannot modify or raise step budget mid-run for {self._run_id!r} after {len(self._steps)} recorded step(s)",
            )
        raw: dict[str, Any] = {"max_steps": max_steps}
        if soft_warn_fraction is not None:
            raw["soft_warn_fraction"] = soft_warn_fraction
        if step_weights is not None:
            raw["step_weights"] = dict(step_weights)
        self._budget_spec, self._swf, self._weights = _validate_budget_spec(raw, self._policy)
        self._last_ledger = _derive_run_ledger(
            run_id=self._run_id,
            subject_label=self._subject_label,
            label=self._label,
            budget_spec=self._budget_spec,
            eff_policy=self._policy,
            soft_warn_fraction=self._swf,
            eff_weights=self._weights,
            raw_steps=[],
            eval_dt=self._as_of_dt,
            as_of_utc_str=self._as_of_utc,
        )
        return self.state()

    def state(self) -> dict[str, Any]:
        """Return current visible budget state."""
        ld = self._last_ledger
        return {
            "run_id": self._run_id,
            "budget_status": ld["budget_status"],
            "max_steps": ld["max_steps"],
            "soft_warn_fraction": ld["soft_warn_fraction"],
            "steps_used": ld["steps_used"],
            "steps_remaining": ld["steps_remaining"],
            "fraction_used": ld["fraction_used"],
            "phase": ld["phase"],
            "wrap_up_required": ld["wrap_up_required"],
            "wrap_up_entered": ld["wrap_up_entered"],
            "wrap_up_ignored": ld["wrap_up_ignored"],
            "tools_stripped": ld["tools_stripped"],
            "has_summary": ld["has_summary"],
            "governed": ld["governed"],
            "absence_claimable": False,
        }

    def record_step(self, step: Mapping[str, Any]) -> dict[str, Any]:
        """Evaluate and record one step transition, returning the transition record."""
        if not isinstance(step, Mapping):
            raise _fail("malformed", "Step must be a JSON object")
        candidate_steps = [*self._steps, dict(step)]
        new_ledger = _derive_run_ledger(
            run_id=self._run_id,
            subject_label=self._subject_label,
            label=self._label,
            budget_spec=self._budget_spec,
            eff_policy=self._policy,
            soft_warn_fraction=self._swf,
            eff_weights=self._weights,
            raw_steps=candidate_steps,
            eval_dt=self._as_of_dt,
            as_of_utc_str=self._as_of_utc,
        )
        self._steps = candidate_steps
        self._last_ledger = new_ledger
        return dict(new_ledger["transitions"][-1])

    def seal(self, *, as_of_utc: str | None = None) -> dict[str, Any]:
        """Return the unkeyed SHA-256 sealed step-budget ledger for this run."""
        if as_of_utc is not None:
            dt = _parse_iso_utc(as_of_utc, field_name="as_of_utc")
            assert dt is not None
            return _derive_run_ledger(
                run_id=self._run_id,
                subject_label=self._subject_label,
                label=self._label,
                budget_spec=self._budget_spec,
                eff_policy=self._policy,
                soft_warn_fraction=self._swf,
                eff_weights=self._weights,
                raw_steps=self._steps,
                eval_dt=dt,
                as_of_utc_str=_format_iso_utc(dt),
            )
        return json.loads(_strict_json_canonical(self._last_ledger))


def evaluate_step_budget_run(
    run_spec: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Evaluate a single run spec and emit a sealed ``gov_core.step_budget_ledger/1``."""
    if not isinstance(run_spec, Mapping):
        raise _fail("malformed", "Run spec must be a JSON object")
    _reject_unknown_keys(run_spec, _ALLOWED_RUN_KEYS, context="run")

    run_id = _validate_id(run_spec.get("run_id"), field_name="run.run_id", required=True)
    assert run_id is not None
    subject_label = _validate_optional_text(run_spec.get("subject_label"), field_name="run.subject_label")
    label = _validate_optional_text(run_spec.get("label"), field_name="run.label")

    eff_policy = validate_step_budget_policy(policy, field_name="policy")
    if "policy" in run_spec and run_spec["policy"] is not None:
        run_policy = validate_step_budget_policy(run_spec["policy"], field_name="run.policy")
        eff_policy = _merge_stricter_policy(eff_policy, run_policy)

    budget_spec, swf, eff_weights = _validate_budget_spec(run_spec.get("budget"), eff_policy, field_name="run.budget")

    raw_steps = run_spec.get("steps")
    if raw_steps is None:
        raise _fail("malformed", f"Run {run_id!r} field 'steps' is required and must be a list (never null)")
    if not isinstance(raw_steps, list):
        raise _fail("malformed", f"Run {run_id!r} field 'steps' must be a list")

    raw_as_of = now_utc if now_utc is not None else run_spec.get("as_of_utc")
    eval_dt = _parse_iso_utc(raw_as_of, field_name="as_of_utc") if raw_as_of is not None else _parse_iso_utc(utc_now_iso(), field_name="as_of_utc")
    assert eval_dt is not None

    tw_raw = run_spec.get("time_window")
    req_tw = run_spec.get("require_time_window", False)
    if not isinstance(req_tw, bool):
        raise _fail("malformed", f"Run {run_id!r} field 'require_time_window' must be a strict boolean")
    start_as_of = run_spec.get("start_as_of_utc")
    if start_as_of is not None and not isinstance(start_as_of, str):
        raise _fail("malformed", f"Run {run_id!r} field 'start_as_of_utc' must be an ISO-8601 string or null")

    ledger = _derive_run_ledger(
        run_id=run_id,
        subject_label=subject_label,
        label=label,
        budget_spec=budget_spec,
        eff_policy=eff_policy,
        soft_warn_fraction=swf,
        eff_weights=eff_weights,
        raw_steps=raw_steps,
        eval_dt=eval_dt,
        as_of_utc_str=_format_iso_utc(eval_dt),
        time_window=tw_raw,
        require_time_window=req_tw,
        start_as_of_utc=start_as_of,
    )
    _check_supplied_verdict_fields(run_spec, ledger, context=f"run[{run_id}]")
    return ledger


def verify_step_budget_ledger(
    ledger_or_env: Mapping[str, Any],
    *,
    now_utc: str | None = None,
    require_seal: bool = True,
) -> dict[str, Any]:
    """Verify ``stpb:`` seal (or ``gov_core.envelope/1``) and independently re-derive every field."""
    req_seal = _require_strict_bool(require_seal, field_name="require_seal")
    if not isinstance(ledger_or_env, Mapping):
        raise _fail("malformed", "Ledger or envelope must be a JSON object")

    if ledger_or_env.get("schema") == "gov_core.envelope/1":
        from .gov_bundle import verify_envelope_integrity

        verify_envelope_integrity(dict(ledger_or_env))
        sb_data = ((ledger_or_env.get("facets") or {}).get("step_budget") or {}).get("data")
        if not isinstance(sb_data, Mapping) or not isinstance(sb_data.get("runs"), list):
            raise _fail("malformed", "Envelope does not contain a valid step_budget facet")
        verified_runs = [
            verify_step_budget_ledger(run_ld, now_utc=now_utc, require_seal=req_seal)
            for run_ld in sb_data["runs"]
        ]
        return {
            "valid": True,
            "kind": "envelope",
            "evidence_id": ledger_or_env.get("evidence_id"),
            "run_count": len(verified_runs),
            "absence_claimable": False,
            "runs": verified_runs,
        }

    _reject_unknown_keys(ledger_or_env, _ALLOWED_LEDGER_KEYS, context="step_budget_ledger")
    if ledger_or_env.get("schema") != STEP_BUDGET_SCHEMA:
        raise _fail("malformed", f"Expected schema {STEP_BUDGET_SCHEMA!r}, got {ledger_or_env.get('schema')!r}")

    declared_seal = ledger_or_env.get("ledger_seal")
    computed_seal = compute_step_budget_seal(ledger_or_env)
    if declared_seal is None:
        if req_seal:
            raise _fail("integrity", "Missing required ledger_seal (stpb:...)", check="ledger_seal_missing")
    else:
        if not isinstance(declared_seal, str) or not _SEAL_RX.match(declared_seal.strip().lower()):
            raise _fail("malformed", "Field 'ledger_seal' must match 'stpb:<64 hex>'")
        if not hmac.compare_digest(declared_seal.strip().lower(), computed_seal):
            raise _fail(
                "integrity",
                "Step-budget ledger_seal mismatch (post-seal edit or forged seal)",
                check="ledger_seal",
            )

    run_id = _validate_id(ledger_or_env.get("run_id"), field_name="ledger.run_id", required=True)
    assert run_id is not None
    subject_label = _validate_optional_text(ledger_or_env.get("subject_label"), field_name="ledger.subject_label")
    label = _validate_optional_text(ledger_or_env.get("label"), field_name="ledger.label")
    eff_policy = validate_step_budget_policy(ledger_or_env.get("policy"), field_name="ledger.policy")
    budget_spec, swf, eff_weights = _validate_budget_spec(
        ledger_or_env.get("budget"),
        eff_policy,
        field_name="ledger.budget",
    )
    raw_steps = ledger_or_env.get("steps")
    if not isinstance(raw_steps, list):
        raise _fail("malformed", "Field 'ledger.steps' must be a list")

    ledger_as_of_dt = _parse_iso_utc(ledger_or_env.get("as_of_utc"), field_name="ledger.as_of_utc")
    if now_utc is not None:
        eval_dt = _parse_iso_utc(now_utc, field_name="now_utc")
        assert eval_dt is not None
        if ledger_as_of_dt is not None and ledger_as_of_dt > eval_dt:
            raise _fail("integrity", "Ledger as_of_utc is in the future relative to now_utc", check="future_timestamp")
    elif ledger_as_of_dt is not None:
        eval_dt = ledger_as_of_dt
    else:
        raise _fail("malformed", "Ledger missing required 'as_of_utc'")

    rederived = _derive_run_ledger(
        run_id=run_id,
        subject_label=subject_label,
        label=label,
        budget_spec=budget_spec,
        eff_policy=eff_policy,
        soft_warn_fraction=swf,
        eff_weights=eff_weights,
        raw_steps=raw_steps,
        eval_dt=eval_dt,
        as_of_utc_str=_format_iso_utc(eval_dt),
        time_window=ledger_or_env.get("time_window"),
        require_time_window=bool(ledger_or_env.get("require_time_window", False)),
        start_as_of_utc=ledger_or_env.get("start_as_of_utc"),
    )

    _check_supplied_verdict_fields(ledger_or_env, rederived, context="ledger")

    # Cross-check exact derived scalar/list fields to reject re-sealed inconsistencies.
    for cmp_key in (
        "max_steps",
        "soft_warn_fraction",
        "summary_step_id",
        "refused_tool_step_count",
        "replayed_step_count",
        "replayed_step_ids",
        "paused",
        "paused_step_count",
        "time_window_status",
        "time_window_bound_hash",
        "resume_at",
        "pause_state",
        "transitions",
    ):
        if cmp_key in ledger_or_env and ledger_or_env[cmp_key] != rederived.get(cmp_key):
            raise _fail(
                "integrity",
                f"Re-derived ledger field {cmp_key!r} disagrees with supplied value (even if re-sealed)",
                check="rederivation_mismatch",
            )

    return rederived


def verify_step_budget_ledger_file(
    ledger_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read and verify a sealed ``stpb:`` step-budget ledger JSON file (or envelope)."""
    b = budgets or Budgets()
    obj = strict_read_step_budget_json(ledger_path, b.max_bytes, operation="verify_step_budget_ledger_file")
    return verify_step_budget_ledger(obj, now_utc=now_utc, require_seal=True)


def evaluate_step_budget_manifest(
    manifest: Mapping[str, Any],
    *,
    now_utc: str | None = None,
    source_label: str = "<step_budget>",
) -> dict[str, Any]:
    """Evaluate a step-budget manifest and wrap results into a sealed ``gov_core.envelope/1``."""
    if not isinstance(manifest, Mapping):
        raise _fail("malformed", "Step-budget manifest must be a JSON object")
    _reject_unknown_keys(manifest, _ALLOWED_MANIFEST_KEYS, context="manifest")

    raw_schema = manifest.get("schema")
    if raw_schema is not None and raw_schema != STEP_BUDGET_MANIFEST_SCHEMA:
        raise _fail("malformed", f"Manifest schema must be {STEP_BUDGET_MANIFEST_SCHEMA!r}, got {raw_schema!r}")

    case_id = _validate_id(manifest.get("case_id"), field_name="manifest.case_id", required=True)
    assert case_id is not None
    label = _validate_optional_text(manifest.get("label"), field_name="manifest.label")
    policy = validate_step_budget_policy(manifest.get("policy"), field_name="manifest.policy")

    raw_as_of = now_utc if now_utc is not None else manifest.get("as_of_utc")
    eval_dt = _parse_iso_utc(raw_as_of, field_name="as_of_utc") if raw_as_of is not None else _parse_iso_utc(utc_now_iso(), field_name="as_of_utc")
    assert eval_dt is not None
    eval_iso = _format_iso_utc(eval_dt)

    raw_runs = manifest.get("runs")
    if not isinstance(raw_runs, list) or len(raw_runs) == 0:
        raise _fail("malformed", "Manifest field 'runs' must be a non-empty list")
    if len(raw_runs) > MAX_RUNS:
        raise _fail("truncated", f"Run count {len(raw_runs)} exceeds MAX_RUNS={MAX_RUNS}")

    evaluated_runs: list[dict[str, Any]] = []
    seen_run_ids: dict[str, str] = {}
    for idx, raw_run in enumerate(raw_runs):
        if raw_run is None or not isinstance(raw_run, Mapping):
            raise _fail("malformed", f"runs[{idx}] must be an object")
        ledger = evaluate_step_budget_run(raw_run, policy=policy, now_utc=eval_iso)
        canon_rid = _canonical_step_id(ledger["run_id"])
        if canon_rid in seen_run_ids:
            raise _fail(
                "conflict",
                f"Duplicate or near-duplicate run_id {ledger['run_id']!r} collides with {seen_run_ids[canon_rid]!r}",
            )
        seen_run_ids[canon_rid] = ledger["run_id"]
        verify_step_budget_ledger(ledger, now_utc=eval_iso, require_seal=True)
        evaluated_runs.append(ledger)

    verdict_counts: dict[str, int] = {}
    for ld in evaluated_runs:
        v = ld["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1

    all_complete = all(ld["verdict"] == "complete" for ld in evaluated_runs)
    if verdict_counts.get("terminated_without_summary", 0) > 0:
        status = "terminated_without_summary"
    elif verdict_counts.get("terminated_gracefully", 0) > 0:
        status = "terminated_gracefully"
    elif verdict_counts.get("incomplete", 0) > 0:
        status = "incomplete"
    elif verdict_counts.get("unknown", 0) > 0:
        status = "unknown"
    else:
        status = "complete"

    facet_data: dict[str, Any] = {
        "schema": STEP_BUDGET_FACET_SCHEMA,
        "case_id": case_id,
        "label": label,
        "as_of_utc": eval_iso,
        "status": status,
        "complete": all_complete,
        "absence_claimable": False,
        "data_only": True,
        "executable": False,
        "run_count": len(evaluated_runs),
        "verdict_counts": dict(sorted(verdict_counts.items())),
        "runs": evaluated_runs,
        "limitations": list(STEP_BUDGET_LIMITATIONS),
    }

    cov = CoverageDeclaration(
        scope="step_budget",
        status="unknown" if verdict_counts.get("unknown", 0) == len(evaluated_runs) else "partial",
        truncated=False,
        omitted_count=verdict_counts.get("unknown", 0),
    )
    sigs = [
        make_signature(
            "step_budget",
            f"status={status},runs={len(evaluated_runs)},complete={all_complete}",
            {
                "run_count": len(evaluated_runs),
                "verdict_counts": dict(sorted(verdict_counts.items())),
                "absence_claimable": False,
            },
        )
    ]
    return make_envelope(
        target_path=source_label,
        detected_kind="step_budget_report",
        facets={
            "step_budget": make_facet(
                "step_budget",
                facet_data,
                coverage=cov,
                item_count=len(evaluated_runs),
            )
        },
        signatures=sigs,
        limitations=list(STEP_BUDGET_LIMITATIONS),
        source_mode="offline_capture",
        sha256=sha256_hex(_strict_json_canonical(facet_data)),
    )


def run_step_budget_manifest(
    manifest_path: str | Path,
    *,
    now_utc: str | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Read a step-budget manifest JSON, pack ``gov_core.bundle/2``, and export ``gov_core.kg_triples/1``."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = strict_read_step_budget_json(mp, b.max_bytes, operation="run_step_budget_manifest")
    env = evaluate_step_budget_manifest(manifest, now_utc=now_utc, source_label=str(mp))
    data = env["facets"]["step_budget"]["data"]
    bundle = pack_gov_bundle([env], case_id=data["case_id"], notes="Step-budget visibility and graceful termination report")
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": STEP_BUDGET_REPORT_SCHEMA,
        "case_id": data["case_id"],
        "label": data["label"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "status": data["status"],
        "complete": data["complete"],
        "absence_claimable": False,
        "data_only": True,
        "executable": False,
        "run_count": data["run_count"],
        "verdict_counts": data["verdict_counts"],
        "runs": data["runs"],
        "limitations": list(STEP_BUDGET_LIMITATIONS),
        "kg_triples_count": kg_triples["triple_count"],
        "bundle": bundle,
        "kg_triples": kg_triples,
    }


def build_budget_ledger_debit_from_step_budget(
    ledger: Mapping[str, Any],
    *,
    debit_id: str,
    scope_type: str = "run",
    scope_id: str | None = None,
    spend_pct: float | None = None,
    tokens: int | None = None,
    loops: int | None = None,
    label: str | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Build a verified payload-sealed receipt + receipt-bound ledger debit from a step-budget ledger."""
    verified = verify_step_budget_ledger(ledger, now_utc=now_utc, require_seal=True)
    eff_scope_id = scope_id if scope_id is not None else verified["run_id"]
    verdict = str(verified["verdict"])
    steps_used = float(verified["steps_used"])

    if verdict == "unknown":
        if any(v is not None for v in (spend_pct, tokens, loops)):
            raise _fail(
                "malformed",
                "Unbudgeted step-budget run (verdict='unknown') must debit unknown spend (null amounts, never zero)",
            )
        eff_pct: float | None = None
        eff_tokens: int | None = None
        eff_loops: int | None = None
        spend_status = "unknown"
    elif verdict in ("terminated_without_summary", "terminated_gracefully", "incomplete"):
        if steps_used == 0.0:
            if any(v is not None for v in (spend_pct, tokens, loops)):
                raise _fail(
                    "malformed",
                    f"Zero-step {verdict} run must debit unknown spend (null amounts, never zero)",
                )
            eff_pct = None
            eff_tokens = None
            eff_loops = None
            spend_status = "unknown"
        else:
            eff_pct = spend_pct
            eff_tokens = tokens
            eff_loops = loops if loops is not None else math.ceil(steps_used)
            if eff_loops == 0 or (
                all(v == 0 or v == 0.0 for v in (eff_pct, eff_tokens, eff_loops) if v is not None)
                and any(v is not None for v in (eff_pct, eff_tokens, eff_loops))
            ):
                raise _fail(
                    "malformed",
                    f"Exhausted/incomplete step-budget run ({verdict}) cannot debit zero spend",
                )
            spend_status = "partial"
    else:
        eff_pct = spend_pct
        eff_tokens = tokens
        eff_loops = loops if loops is not None else (math.ceil(steps_used) if steps_used > 0.0 else 0)
        spend_status = "known" if all(v is not None for v in (eff_pct, eff_tokens, eff_loops)) else "partial"

    payload_sha = sha256_hex(_strict_json_canonical(verified))
    receipt_id = f"stpr:{payload_sha}"
    receipt_obj: dict[str, Any] = {
        "schema": "gov_core.step_budget_receipt/1",
        "receipt_id": receipt_id,
        "sha256": payload_sha,
        "payload": verified,
    }
    rec_digest = receipt_canonical_digest(receipt_obj)
    debit_digest = compute_debit_digest(
        debit_id=debit_id,
        scope_type=scope_type,
        scope_id=eff_scope_id,
        receipt_id=receipt_id,
        receipt_digest=rec_digest,
        spend_pct=eff_pct,
        tokens=eff_tokens,
        loops=eff_loops,
        spend_status=spend_status,
    )
    debit_obj: dict[str, Any] = {
        "debit_id": debit_id,
        "scope_type": scope_type,
        "scope_id": eff_scope_id,
        "label": label or f"Step-budget debit ({verdict}) for {verified['run_id']}",
        "receipt_ref": receipt_id,
        "spend_pct": eff_pct,
        "tokens": eff_tokens,
        "loops": eff_loops,
        "spend_status": spend_status,
        "debit_digest": debit_digest,
    }
    return {
        "receipt": receipt_obj,
        "debit": debit_obj,
        "verdict": verdict,
        "spend_status": spend_status,
        "absence_claimable": False,
    }


__all__ = [
    "DEFAULT_FRESHNESS_TTL_SECONDS",
    "DEFAULT_SOFT_WARN_FRACTION",
    "MAX_FRESHNESS_TTL_SECONDS",
    "MAX_MAX_STEPS",
    "MAX_SOFT_WARN_FRACTION",
    "MAX_STEP_WEIGHT",
    "MIN_FRESHNESS_TTL_SECONDS",
    "MIN_MAX_STEPS",
    "STEP_BUDGET_FACET_SCHEMA",
    "STEP_BUDGET_LIMITATIONS",
    "STEP_BUDGET_MANIFEST_SCHEMA",
    "STEP_BUDGET_REPORT_SCHEMA",
    "STEP_BUDGET_SCHEMA",
    "STEP_BUDGET_SEAL_PREFIX",
    "SUMMARY_STEP_KINDS",
    "TOOL_STEP_KINDS",
    "VALID_BUDGET_STATUSES",
    "VALID_PHASES",
    "VALID_VERDICTS",
    "StepBudgetGovernor",
    "build_budget_ledger_debit_from_step_budget",
    "compute_step_budget_seal",
    "evaluate_step_budget_manifest",
    "evaluate_step_budget_run",
    "run_step_budget_manifest",
    "strict_read_step_budget_json",
    "validate_step_budget_policy",
    "verify_step_budget_ledger",
    "verify_step_budget_ledger_file",
]
