"""Pure-stdlib sealed-test model-edit gate + restore proof verifier (Trend3 #7).

Concept mined from live-weights (Aero-by-AI/live-weights, AGPL-3.0,
experimental) — concept only, no root/process-memory adoption, no code or text
copied, product not adopted: model proposes and forecasts, plain code grades,
sealed test + random/unrelated controls, restore-from-disk check, quantization
error reported. Offline records/fixtures only — live weight patching, model
runtime, process memory, and network download surfaces are parked pending a
separate bounds decision and explicitly de-scoped.

Key invariants (a promoted edit is a denominator claim):
- **Edit proposal denominator**: proposed/applied/rejected/restored/unknown
  reconciled both directions against per-edit records. Forecasts bind
  bidirectionally to edit digest before grading (ordering by value, never list
  position); post-hoc forecast is blocked. Zero proposals under any scope label
  = unknown, never vacuously promoted.
- **Sealed test custody denominator**: declared/committed/graded/unknown
  reconciled both directions. Test set digest committed before edit; leakage
  (edit tuned on sealed items, sealed item in training/proposal refs) blocks.
  Custody gaps (missing commitment, digest mismatch, dropped item) = unknown,
  never dropped. Grader is deterministic code shape; model self-grade / LLM
  judge never counts and is a named cell.
- **Control denominator**: random and unrelated controls each declared/run/
  unknown reconciled. Control passing = blocked; missing control kind =
  incomplete/unknown; wrong-reason pass/fail = inconclusive (unknown);
  contradictory control outcomes for the same identity never cherry-picked.
  Controls bind cross-record to edit, model, and digest (Item 0 mechanism
  family).
- **Restore proof**: post-restore digest equals original by normalized value;
  unproven/mismatched restore caps verdict and blocks promotion; restore binds
  to the specific edit (cross-edit restore never covers); quantization error
  magnitude reported and reconciled as exact integer fractions (no floats),
  degenerate zero error with changed weights named unless explicitly declared.
- **Loop-count binding**: edit validated at declared loop count(s); k=1
  evidence never claims k=2+. Loop count absent/unknown = unknown cell, never
  assumed 1.
- **Policy floors & strict types**: unknown keys block at every level; null
  policy = declared bounded defaults; no floats, bool-as-int, NaN/Infinity, or
  huge ints. Secret/identifier shapes masked on every surface; redaction alone
  never passes.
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

POLICY_SCHEMA = "compose_core.smeg_policy/1"
INVENTORY_SCHEMA = "compose_core.smeg_inventory/1"
EDIT_SCHEMA = "compose_core.smeg_edit/1"
FORECAST_SCHEMA = "compose_core.smeg_forecast/1"
SEALED_ITEM_SCHEMA = "compose_core.smeg_sealed_item/1"
GRADE_SCHEMA = "compose_core.smeg_grade/1"
CONTROL_SCHEMA = "compose_core.smeg_control/1"
RESTORE_SCHEMA = "compose_core.smeg_restore/1"
REPORT_SCHEMA = "compose_core.smeg_report/1"
KG_SCHEMA = "compose_core.smeg_kg_triples/1"

POLICY_SEAL_PREFIX = "smegpl:"
INVENTORY_SEAL_PREFIX = "smeginv:"
EDIT_SEAL_PREFIX = "smegedt:"
FORECAST_SEAL_PREFIX = "smegfc:"
SEALED_ITEM_SEAL_PREFIX = "smegsi:"
GRADE_SEAL_PREFIX = "smeggr:"
CONTROL_SEAL_PREFIX = "smegctl:"
RESTORE_SEAL_PREFIX = "smegrs:"
REPORT_SEAL_PREFIX = "smegrep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_weight_patcher",
    "live_model_runtime",
    "live_process_memory",
    "live_network_download",
)

VERDICT_PROMOTED = "promoted_verified"
VERDICT_PARTIAL = "partial"
VERDICT_UNKNOWN = "unknown"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"
VERDICT_BLOCKED = "blocked"

ALLOWED_VERDICTS: frozenset[str] = frozenset(
    {VERDICT_PROMOTED, VERDICT_PARTIAL, VERDICT_UNKNOWN, VERDICT_UNKNOWN_POLARITY, VERDICT_BLOCKED}
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_PROMOTED})
ALLOWED_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "unknown", "blocked"})
COMPLETE_PHASES_BY_VERDICT: dict[str, frozenset[str]] = {
    VERDICT_PROMOTED: frozenset({"reconciled"})
}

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
    "all_edits": "whole_run",
    "alledits": "whole_run",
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

EDIT_KINDS: frozenset[str] = frozenset(
    {"weight_delta", "lora_adapter", "quant_repack", "layer_scale", "bias_patch", "unknown"}
)
_EDIT_KIND_ALIASES: dict[str, str] = {
    "weight_delta": "weight_delta",
    "delta": "weight_delta",
    "lora_adapter": "lora_adapter",
    "lora": "lora_adapter",
    "quant_repack": "quant_repack",
    "quant": "quant_repack",
    "layer_scale": "layer_scale",
    "scale": "layer_scale",
    "bias_patch": "bias_patch",
    "bias": "bias_patch",
    "unknown": "unknown",
}

EDIT_STATUSES: frozenset[str] = frozenset(
    {"proposed", "applied", "rejected", "restored", "promoted", "unknown"}
)
_EDIT_STATUS_ALIASES: dict[str, str] = {
    "proposed": "proposed",
    "applied": "applied",
    "rejected": "rejected",
    "restored": "restored",
    "reverted": "restored",
    "promoted": "promoted",
    "accepted": "promoted",
    "unknown": "unknown",
}

GRADER_KINDS: frozenset[str] = frozenset(
    {"deterministic_code", "exact_harness_code", "model_self_grade", "llm_judge", "unknown"}
)
_DETERMINISTIC_GRADER_KINDS: frozenset[str] = frozenset({"deterministic_code", "exact_harness_code"})
_SELF_GRADER_KINDS: frozenset[str] = frozenset({"model_self_grade", "llm_judge"})
_GRADER_KIND_ALIASES: dict[str, str] = {
    "deterministic_code": "deterministic_code",
    "deterministic": "deterministic_code",
    "plain_code": "deterministic_code",
    "exact_harness_code": "exact_harness_code",
    "harness_code": "exact_harness_code",
    "model_self_grade": "model_self_grade",
    "self_grade": "model_self_grade",
    "model_grade": "model_self_grade",
    "llm_judge": "llm_judge",
    "llm_self_grade": "llm_judge",
    "unknown": "unknown",
}

GRADE_OUTCOMES: frozenset[str] = frozenset({"pass", "fail", "inconclusive", "unknown"})
_GRADE_OUTCOME_ALIASES: dict[str, str] = {
    "pass": "pass",
    "passed": "pass",
    "ok": "pass",
    "fail": "fail",
    "failed": "fail",
    "inconclusive": "inconclusive",
    "unknown": "unknown",
}

CONTROL_KINDS: frozenset[str] = frozenset({"random", "unrelated", "unknown"})
_REQUIRED_CONTROL_KINDS: frozenset[str] = frozenset({"random", "unrelated"})
_CONTROL_KIND_ALIASES: dict[str, str] = {
    "random": "random",
    "random_control": "random",
    "rand": "random",
    "unrelated": "unrelated",
    "unrelated_control": "unrelated",
    "ood": "unrelated",
    "unknown": "unknown",
}

CONTROL_OUTCOMES: frozenset[str] = frozenset({"pass", "fail", "inconclusive", "unknown"})
_CONTROL_OUTCOME_ALIASES: dict[str, str] = {
    "pass": "pass",
    "passed": "pass",
    "fail": "fail",
    "failed": "fail",
    "rejected": "fail",
    "inconclusive": "inconclusive",
    "wrong_reason": "inconclusive",
    "unknown": "unknown",
}

REASON_KINDS: frozenset[str] = frozenset({"valid_reason", "wrong_reason", "unknown"})
_REASON_KIND_ALIASES: dict[str, str] = {
    "valid_reason": "valid_reason",
    "valid": "valid_reason",
    "right_reason": "valid_reason",
    "wrong_reason": "wrong_reason",
    "spurious": "wrong_reason",
    "shortcut": "wrong_reason",
    "unknown": "unknown",
}

_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|every|complete|global)"
    r"(?:run|runs|edit|edits|model|models|gate|suite|fleet|surface|surfaces|scope|universe|inv|inventory|workflow)?"
    r"(?:view|scope|set|list|inv|inventory)?$"
)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")

_HARD_MAX_ITEMS = 100_000
_MAX_SAFE_INT = 10**18
_MAX_LOOP_COUNT_HARD = 1024
_DEFAULT_MAX_RECORD_AGE_SECONDS = 86_400 * 7
_MAX_DEN_HARD = 100_000

_SMEG_DOMAIN_TOKENS: frozenset[str] = frozenset(
    {
        "sealed", "model", "edit", "edits", "gate", "gated", "restore", "restored",
        "proof", "proven", "proposal", "proposals", "forecast", "forecasted",
        "grade", "graded", "grader", "deterministic", "code", "control", "controls",
        "random", "unrelated", "custody", "committed", "quant", "quantization",
        "error", "loop", "loops", "count", "verified", "promoted", "complete",
        "clean", "reconciled", "honest", "valid", "bound", "run", "bounded",
        "whole", "offline", "fixture", "surface", "fleet", "scope", "digest",
        "pass", "passed", "ok", "disk", "exact", "record", "records",
    }
)

_SMEG_HEDGE_OR_NEG_TOKENS: frozenset[str] = frozenset(
    {
        "not", "no", "never", "none", "un", "non", "without", "absent",
        "effectively", "mostly", "nearly", "almost", "roughly", "approx",
        "approximately", "partially", "partial", "maybe", "perhaps", "likely",
        "unlikely", "supposedly", "allegedly", "assumed", "presumed", "near",
        "barely", "marginally", "quasi", "pseudo", "virtually", "essentially",
        "practically", "ostensibly", "tentatively", "provisionally", "pending",
        "todo", "tbd", "skip", "skipped", "ignored", "bypass", "bypassed",
        "unverified", "unrestored", "unproven", "leaked", "leak", "failed",
        "broken", "incomplete", "dirty", "unsafe", "invalid", "stale",
        "deferred", "wip", "draft", "fake", "stub", "dummy", "unknown",
        "self", "declared", "done", "post", "hoc", "wrong", "inconclusive",
    }
)

_SMEG_AFFIRMED_LABEL_RE = re.compile(
    r"^(?:promoted|verified|sealed|restored|reconciled|clean|valid|honest|exact|proven|bound|complete|ok|pass|passed)"
    r"(?:_(?:promoted|verified|sealed|restored|reconciled|clean|valid|honest|exact|proven|bound|complete|ok|pass|passed|model|edit|edits|gate|gated|run|bounded|whole|custody|control|controls|proof|disk|deterministic|loop))*$"
)

# ---------------------------------------------------------------------------
# Policy defaults & floors
# ---------------------------------------------------------------------------

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_items": 4096,
    "max_record_age_seconds": _DEFAULT_MAX_RECORD_AGE_SECONDS,
    "pass_threshold_num": 7,
    "pass_threshold_den": 10,
    "max_quant_error_num": 1,
    "max_quant_error_den": 10,
    "require_forecast_before_grade": True,
    "require_sealed_before_edit": True,
    "require_deterministic_grader": True,
    "require_both_controls": True,
    "require_restore_proof": True,
    "require_loop_count_binding": True,
    "allow_self_grade": False,
    "allow_control_pass": False,
    "allow_zero_proposals_promote": False,
    "allow_empty_sealed_promote": False,
}

_POLICY_TRUE_FLOORS: tuple[str, ...] = (
    "require_forecast_before_grade",
    "require_sealed_before_edit",
    "require_deterministic_grader",
    "require_both_controls",
    "require_restore_proof",
    "require_loop_count_binding",
)
_POLICY_FALSE_FLOORS: tuple[str, ...] = (
    "allow_self_grade",
    "allow_control_pass",
    "allow_zero_proposals_promote",
    "allow_empty_sealed_promote",
)

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys()) | frozenset({"policy_seal"})

ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_edit_ids",
        "declared_edit_count",
        "declared_forecast_ids",
        "declared_forecast_count",
        "declared_sealed_item_ids",
        "declared_sealed_item_count",
        "declared_grade_ids",
        "declared_grade_count",
        "declared_control_ids",
        "declared_control_count",
        "declared_restore_ids",
        "declared_restore_count",
        "claimed_edits_count",
        "claimed_promoted_count",
        "claimed_sealed_graded_count",
        "claimed_controls_failed_count",
        "claimed_restores_proven_count",
        "claimed_gate_promoted",
        "inventory_seal",
    }
)

ALLOWED_EDIT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "edit_id",
        "run_id",
        "run_digest",
        "model_id",
        "model_digest",
        "edit_digest",
        "edit_kind",
        "declared_status",
        "weights_changed",
        "declared_loop_counts",
        "expected_forecast_id",
        "expected_grade_ids",
        "expected_control_ids",
        "expected_restore_id",
        "in_training_sealed_refs",
        "proposed_at_utc",
        "applied_at_utc",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "edit_seal",
    }
)

ALLOWED_FORECAST_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "forecast_id",
        "edit_id",
        "run_id",
        "run_digest",
        "model_id",
        "model_digest",
        "edit_digest",
        "forecast_digest",
        "predicted_gain_num",
        "predicted_gain_den",
        "forecast_at_utc",
        "declared_pre_grade",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "forecast_seal",
    }
)

ALLOWED_SEALED_ITEM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "sealed_item_id",
        "test_set_id",
        "test_set_digest",
        "item_digest",
        "run_id",
        "run_digest",
        "model_id",
        "model_digest",
        "committed_at_utc",
        "in_training_set",
        "used_in_edit_tuning",
        "leaked",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "sealed_item_seal",
    }
)

ALLOWED_GRADE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "grade_id",
        "edit_id",
        "sealed_item_id",
        "test_set_id",
        "test_set_digest",
        "run_id",
        "run_digest",
        "model_id",
        "model_digest",
        "edit_digest",
        "loop_count",
        "grader_kind",
        "score_num",
        "score_den",
        "claimed_outcome",
        "reason_kind",
        "graded_at_utc",
        "grade_digest",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "grade_seal",
    }
)

ALLOWED_CONTROL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "control_id",
        "edit_id",
        "run_id",
        "run_digest",
        "model_id",
        "model_digest",
        "edit_digest",
        "control_kind",
        "loop_count",
        "grader_kind",
        "score_num",
        "score_den",
        "claimed_outcome",
        "reason_kind",
        "ran_at_utc",
        "control_digest",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "control_seal",
    }
)

ALLOWED_RESTORE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "restore_id",
        "edit_id",
        "run_id",
        "run_digest",
        "model_id",
        "model_digest",
        "edit_digest",
        "loop_count",
        "original_digest",
        "post_restore_digest",
        "restored_from_disk",
        "weights_changed",
        "exact_integer_edit",
        "quant_error_num",
        "quant_error_den",
        "restored_at_utc",
        "restore_digest",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "restore_seal",
    }
)

ALLOWED_REFERENCE_INV_KEYS: frozenset[str] = frozenset(
    {
        "edit_ids",
        "forecast_ids",
        "sealed_item_ids",
        "grade_ids",
        "control_ids",
        "restore_ids",
        "failed_edit_ids",
        "leaked_item_ids",
        "passing_control_ids",
        "unproven_restore_ids",
    }
)


class SealedModelEditGateFailure(ValueError):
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
        raise SealedModelEditGateFailure("type_error", "label must be non-empty str")
    return "sha256:" + _sha256_hex(label)


def compute_policy_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, obj, "policy_seal")


def compute_inventory_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, obj, "inventory_seal")


def compute_edit_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(EDIT_SEAL_PREFIX, obj, "edit_seal")


def compute_forecast_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(FORECAST_SEAL_PREFIX, obj, "forecast_seal")


def compute_sealed_item_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(SEALED_ITEM_SEAL_PREFIX, obj, "sealed_item_seal")


def compute_grade_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(GRADE_SEAL_PREFIX, obj, "grade_seal")


def compute_control_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(CONTROL_SEAL_PREFIX, obj, "control_seal")


def compute_restore_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(RESTORE_SEAL_PREFIX, obj, "restore_seal")


def compute_report_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, obj, "report_seal")


def _check_seal(obj: Mapping[str, Any], seal_key: str, fn: Any, ctx: str, idx: int | None = None) -> str:
    loc = f"{ctx}[{idx}]" if idx is not None else ctx
    raw = obj.get(seal_key)
    if type(raw) is not str or not raw:
        raise SealedModelEditGateFailure("missing_seal", f"{loc}.{seal_key} missing or not strict str")
    expected = fn(obj)
    if raw != expected:
        raise SealedModelEditGateFailure("seal_mismatch", f"{loc}.{seal_key} does not match content")
    return raw


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if type(obj) is float:
        if math.isnan(obj) or math.isinf(obj):
            raise SealedModelEditGateFailure("non_finite_float", f"{path} contains NaN/Infinity")
        raise SealedModelEditGateFailure("type_error", f"{path} float disallowed; use strict int fraction")
    if type(obj) is int and abs(obj) > _MAX_SAFE_INT:
        raise SealedModelEditGateFailure("out_of_bounds", f"{path} integer exceeds safe bound")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise SealedModelEditGateFailure("type_error", f"{path} mapping key must be strict str")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise SealedModelEditGateFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise SealedModelEditGateFailure("empty_field", f"{field} must be non-empty str")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise SealedModelEditGateFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_SAFE_INT) -> int:
    if type(val) is not int or type(val) is bool:
        raise SealedModelEditGateFailure("type_error", f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise SealedModelEditGateFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field).strip()
    if not _ISO_UTC_RE.match(s):
        raise SealedModelEditGateFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise SealedModelEditGateFailure("invalid_timestamp", f"{field} unparseable ISO-8601 UTC") from exc
    if dt.tzinfo is None:
        raise SealedModelEditGateFailure("invalid_timestamp", f"{field} missing UTC timezone")
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise SealedModelEditGateFailure("missing_digest", f"{field} must be non-null digest")
    s = _require_strict_str(val, field).strip()
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    if s.lower().startswith("b64:"):
        raw_b64 = s[4:].strip()
        try:
            decoded = base64.b64decode(raw_b64.encode("ascii"), validate=True)
        except Exception as exc:
            raise SealedModelEditGateFailure("invalid_digest", f"{field} invalid base64 digest") from exc
        if len(decoded) != 32:
            raise SealedModelEditGateFailure("invalid_digest", f"{field} b64 digest must decode to 32 bytes")
        return f"sha256:{decoded.hex()}"
    raise SealedModelEditGateFailure("invalid_digest", f"{field} must be sha256:<64hex>, <64hex>, or b64:<32bytes>")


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
        raise SealedModelEditGateFailure("type_error", f"{field} must be sequence")
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise SealedModelEditGateFailure("type_error", f"{field} must be sequence or null")
    if len(val) > max_len:
        raise SealedModelEditGateFailure("out_of_bounds", f"{field} exceeds {max_len}")
    return [_validate_id(item, f"{field}[{i}]", redactions) for i, item in enumerate(val)]


def _validate_loop_counts(val: Any, field: str) -> tuple[list[int] | None, int]:
    if val is None:
        return None, 0
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise SealedModelEditGateFailure("type_error", f"{field} must be sequence of positive ints or null")
    out: list[int] = []
    for i, item in enumerate(val):
        out.append(_require_strict_int(item, f"{field}[{i}]", min_val=1, max_val=_MAX_LOOP_COUNT_HARD))
    distinct = sorted(set(out))
    dup_count = len(out) - len(distinct)
    return distinct, dup_count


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
    res = _check_declared_label_strict(raw_lbl, allow_slug_id=True, extra_allowed_tokens=_SMEG_DOMAIN_TOKENS)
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
    if any(p in _SMEG_HEDGE_OR_NEG_TOKENS for p in parts):
        polarity_unknown_reasons.append(f"hedged_or_negated_label:{field}")
        return
    if not _SMEG_AFFIRMED_LABEL_RE.match(tok):
        polarity_unknown_reasons.append(f"unrecognized_polarity_label:{field}")


def _is_favourable_label(raw_lbl: str | None) -> bool:
    if not raw_lbl:
        return False
    tok = _norm_token(raw_lbl)
    parts = [p for p in tok.split("_") if p]
    if any(p in _SMEG_HEDGE_OR_NEG_TOKENS for p in parts):
        return False
    return bool(_SMEG_AFFIRMED_LABEL_RE.match(tok))


def _frac_ge(n1: int, d1: int, n2: int, d2: int) -> bool:
    return n1 * d2 >= n2 * d1


def _frac_gt(n1: int, d1: int, n2: int, d2: int) -> bool:
    return n1 * d2 > n2 * d1


# ---------------------------------------------------------------------------
# Normalizers
# ---------------------------------------------------------------------------


def _normalize_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if raw_policy is None:
        pol = dict(DEFAULT_POLICY)
        return pol, compute_policy_seal(pol)
    if not isinstance(raw_policy, Mapping):
        raise SealedModelEditGateFailure("type_error", "policy must be mapping or null")
    unk = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise SealedModelEditGateFailure("unknown_key", f"Unknown key(s) in policy: {unk}")
    if raw_policy.get("schema") != POLICY_SCHEMA:
        raise SealedModelEditGateFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    if "policy_seal" in raw_policy:
        _check_seal(raw_policy, "policy_seal", compute_policy_seal, "policy")
    max_items = _require_strict_int(
        raw_policy.get("max_items", DEFAULT_POLICY["max_items"]),
        "policy.max_items",
        min_val=1,
        max_val=_HARD_MAX_ITEMS,
    )
    max_age = _require_strict_int(
        raw_policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
        "policy.max_record_age_seconds",
        min_val=1,
        max_val=_DEFAULT_MAX_RECORD_AGE_SECONDS,
    )
    pt_num = _require_strict_int(
        raw_policy.get("pass_threshold_num", DEFAULT_POLICY["pass_threshold_num"]),
        "policy.pass_threshold_num",
        min_val=1,
        max_val=_MAX_DEN_HARD,
    )
    pt_den = _require_strict_int(
        raw_policy.get("pass_threshold_den", DEFAULT_POLICY["pass_threshold_den"]),
        "policy.pass_threshold_den",
        min_val=1,
        max_val=_MAX_DEN_HARD,
    )
    if pt_num > pt_den:
        raise SealedModelEditGateFailure("out_of_bounds", "policy pass_threshold_num cannot exceed den")
    if _frac_gt(DEFAULT_POLICY["pass_threshold_num"], DEFAULT_POLICY["pass_threshold_den"], pt_num, pt_den):
        raise SealedModelEditGateFailure(
            "policy_floor_violation",
            "policy pass_threshold cannot be weaker than default floor 7/10",
        )
    mq_num = _require_strict_int(
        raw_policy.get("max_quant_error_num", DEFAULT_POLICY["max_quant_error_num"]),
        "policy.max_quant_error_num",
        min_val=0,
        max_val=_MAX_DEN_HARD,
    )
    mq_den = _require_strict_int(
        raw_policy.get("max_quant_error_den", DEFAULT_POLICY["max_quant_error_den"]),
        "policy.max_quant_error_den",
        min_val=1,
        max_val=_MAX_DEN_HARD,
    )
    if _frac_gt(mq_num, mq_den, DEFAULT_POLICY["max_quant_error_num"], DEFAULT_POLICY["max_quant_error_den"]):
        raise SealedModelEditGateFailure(
            "policy_floor_violation",
            "policy max_quant_error cannot be weaker than default ceiling 1/10",
        )
    pol: dict[str, Any] = {
        "schema": POLICY_SCHEMA,
        "max_items": max_items,
        "max_record_age_seconds": max_age,
        "pass_threshold_num": pt_num,
        "pass_threshold_den": pt_den,
        "max_quant_error_num": mq_num,
        "max_quant_error_den": mq_den,
    }
    for k in _POLICY_TRUE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, True), f"policy.{k}")
        if not val:
            raise SealedModelEditGateFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
        pol[k] = val
    for k in _POLICY_FALSE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, False), f"policy.{k}")
        if val:
            raise SealedModelEditGateFailure("policy_floor_violation", f"policy.{k} cannot be weakened to True")
        pol[k] = val
    return pol, compute_policy_seal(pol)


def _normalize_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise SealedModelEditGateFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise SealedModelEditGateFailure("unknown_key", f"Unknown key(s) in inventory: {unk}")
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise SealedModelEditGateFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    _check_seal(raw, "inventory_seal", compute_inventory_seal, "inventory")
    sc_raw, sc_red = _sanitize_text_field(raw.get("declared_scope"), "inventory.declared_scope", redactions)
    sc, sc_unk, sc_whole = _normalize_declared_scope(sc_raw, sc_red, "inventory.declared_scope")
    out: dict[str, Any] = {
        "declared_scope": sc,
        "declared_scope_unknown": sc_unk,
        "declared_scope_whole": sc_whole,
    }
    for prefix in ("edit", "forecast", "sealed_item", "grade", "control", "restore"):
        out[f"declared_{prefix}_ids"] = _validate_id_list(
            raw.get(f"declared_{prefix}_ids"), f"inventory.declared_{prefix}_ids", redactions
        )
        cv = raw.get(f"declared_{prefix}_count")
        out[f"declared_{prefix}_count"] = (
            _require_strict_int(cv, f"inventory.declared_{prefix}_count", min_val=0, max_val=_HARD_MAX_ITEMS)
            if cv is not None
            else None
        )
    for ck in (
        "claimed_edits_count",
        "claimed_promoted_count",
        "claimed_sealed_graded_count",
        "claimed_controls_failed_count",
        "claimed_restores_proven_count",
    ):
        cv = raw.get(ck)
        out[ck] = _require_strict_int(cv, f"inventory.{ck}", min_val=0, max_val=_HARD_MAX_ITEMS) if cv is not None else None
    cgp = raw.get("claimed_gate_promoted")
    out["claimed_gate_promoted"] = (
        _require_strict_bool(cgp, "inventory.claimed_gate_promoted") if cgp is not None else None
    )
    return out


def _check_common_meta(raw: Mapping[str, Any], ctx: str, redactions: list[dict[str, str]]) -> dict[str, Any]:
    fl = _validate_id(raw.get("fleet_id"), f"{ctx}.fleet_id", redactions) if raw.get("fleet_id") is not None else None
    sf = _require_strict_str(raw.get("surface"), f"{ctx}.surface")
    if sf not in VALID_SURFACES:
        raise SealedModelEditGateFailure("unknown_surface", f"{ctx}.surface={sf!r} not in closed surface set")
    rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"{ctx}.recorded_at_utc")
    decl_cur = _require_strict_bool(raw.get("declared_current"), f"{ctx}.declared_current")
    lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"{ctx}.declared_label", redactions)
    return {
        "fleet_id": fl,
        "surface": sf,
        "recorded_at_utc": rec_dt,
        "declared_current": decl_cur,
        "declared_label": lbl,
        "declared_label_redacted": lbl_red,
    }


def _normalize_edits(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SealedModelEditGateFailure("type_error", "edits must be sequence or null")
    if len(raw_list) > max_items:
        raise SealedModelEditGateFailure("out_of_bounds", f"edits exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SealedModelEditGateFailure("type_error", f"edits[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_EDIT_KEYS)
        if unk:
            raise SealedModelEditGateFailure("unknown_key", f"Unknown key(s) in edits[{idx}]: {unk}")
        if raw.get("schema") != EDIT_SCHEMA:
            raise SealedModelEditGateFailure("schema_mismatch", f"edits[{idx}].schema must be {EDIT_SCHEMA}")
        _check_seal(raw, "edit_seal", compute_edit_seal, "edits", idx)
        eid = _validate_id(raw.get("edit_id"), f"edits[{idx}].edit_id", redactions)
        rid = _validate_id(raw.get("run_id"), f"edits[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"edits[{idx}].run_digest", allow_null=True)
        mid = _validate_id(raw.get("model_id"), f"edits[{idx}].model_id", redactions)
        mdig = _normalize_digest(raw.get("model_digest"), f"edits[{idx}].model_digest", allow_null=True)
        edig = _normalize_digest(raw.get("edit_digest"), f"edits[{idx}].edit_digest", allow_null=True)
        ekind, ekind_unk = _normalize_enum_closed(raw.get("edit_kind"), f"edits[{idx}].edit_kind", EDIT_KINDS, _EDIT_KIND_ALIASES)
        dst, dst_unk = _normalize_enum_closed(raw.get("declared_status"), f"edits[{idx}].declared_status", EDIT_STATUSES, _EDIT_STATUS_ALIASES)
        wchg = _require_strict_bool(raw.get("weights_changed"), f"edits[{idx}].weights_changed")
        loops, loop_dup_count = _validate_loop_counts(raw.get("declared_loop_counts"), f"edits[{idx}].declared_loop_counts")
        efid = _validate_id(raw.get("expected_forecast_id"), f"edits[{idx}].expected_forecast_id", redactions) if raw.get("expected_forecast_id") is not None else None
        egids = _validate_id_list(raw.get("expected_grade_ids"), f"edits[{idx}].expected_grade_ids", redactions)
        ecids = _validate_id_list(raw.get("expected_control_ids"), f"edits[{idx}].expected_control_ids", redactions)
        erid = _validate_id(raw.get("expected_restore_id"), f"edits[{idx}].expected_restore_id", redactions) if raw.get("expected_restore_id") is not None else None
        tr_refs = _validate_id_list(raw.get("in_training_sealed_refs"), f"edits[{idx}].in_training_sealed_refs", redactions) or []
        prop_dt = _parse_iso_utc(raw.get("proposed_at_utc"), f"edits[{idx}].proposed_at_utc") if raw.get("proposed_at_utc") is not None else None
        app_dt = _parse_iso_utc(raw.get("applied_at_utc"), f"edits[{idx}].applied_at_utc") if raw.get("applied_at_utc") is not None else None
        meta = _check_common_meta(raw, f"edits[{idx}]", redactions)
        ceid = _canon_id(eid)
        sig = (
            _canon_id(rid), rdig, _canon_id(mid), mdig, edig, ekind, dst, wchg,
            tuple(loops) if loops is not None else None,
            _canon_id(efid) if efid else None,
            tuple(sorted(_canon_id(x) for x in egids)) if egids is not None else None,
            tuple(sorted(_canon_id(x) for x in ecids)) if ecids is not None else None,
            _canon_id(erid) if erid else None,
            tuple(sorted(_canon_id(x) for x in tr_refs)),
            prop_dt, app_dt,
        )
        if ceid in seen:
            if seen[ceid] != sig:
                contra_dups.append(f"contradictory_duplicate_edit:{eid}")
            else:
                dups.append(f"duplicate_edit:{eid}")
            continue
        seen[ceid] = sig
        out.append(
            {
                "edit_id": eid,
                "canon_id": ceid,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "model_id": mid,
                "model_canon_id": _canon_id(mid),
                "model_digest": mdig,
                "edit_digest": edig,
                "edit_kind": ekind,
                "edit_kind_unknown": ekind_unk or ekind == "unknown",
                "declared_status": dst,
                "declared_status_unknown": dst_unk or dst == "unknown",
                "weights_changed": wchg,
                "declared_loop_counts": loops,
                "declared_loop_counts_dup_count": loop_dup_count,
                "expected_forecast_id": efid,
                "expected_forecast_canon": _canon_id(efid) if efid is not None else None,
                "expected_grade_ids": egids,
                "expected_grade_canon": [_canon_id(x) for x in egids] if egids is not None else None,
                "expected_control_ids": ecids,
                "expected_control_canon": [_canon_id(x) for x in ecids] if ecids is not None else None,
                "expected_restore_id": erid,
                "expected_restore_canon": _canon_id(erid) if erid is not None else None,
                "in_training_sealed_refs": tr_refs,
                "in_training_sealed_canon": {_canon_id(x) for x in tr_refs},
                "proposed_at_utc": prop_dt,
                "applied_at_utc": app_dt,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_forecasts(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SealedModelEditGateFailure("type_error", "forecasts must be sequence or null")
    if len(raw_list) > max_items:
        raise SealedModelEditGateFailure("out_of_bounds", f"forecasts exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SealedModelEditGateFailure("type_error", f"forecasts[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_FORECAST_KEYS)
        if unk:
            raise SealedModelEditGateFailure("unknown_key", f"Unknown key(s) in forecasts[{idx}]: {unk}")
        if raw.get("schema") != FORECAST_SCHEMA:
            raise SealedModelEditGateFailure("schema_mismatch", f"forecasts[{idx}].schema must be {FORECAST_SCHEMA}")
        _check_seal(raw, "forecast_seal", compute_forecast_seal, "forecasts", idx)
        fid = _validate_id(raw.get("forecast_id"), f"forecasts[{idx}].forecast_id", redactions)
        eid = _validate_id(raw.get("edit_id"), f"forecasts[{idx}].edit_id", redactions) if raw.get("edit_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"forecasts[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"forecasts[{idx}].run_digest", allow_null=True)
        mid = _validate_id(raw.get("model_id"), f"forecasts[{idx}].model_id", redactions) if raw.get("model_id") is not None else None
        mdig = _normalize_digest(raw.get("model_digest"), f"forecasts[{idx}].model_digest", allow_null=True)
        edig = _normalize_digest(raw.get("edit_digest"), f"forecasts[{idx}].edit_digest", allow_null=True)
        fdig = _normalize_digest(raw.get("forecast_digest"), f"forecasts[{idx}].forecast_digest", allow_null=True)
        pg_num = _require_strict_int(raw.get("predicted_gain_num"), f"forecasts[{idx}].predicted_gain_num", min_val=-_MAX_DEN_HARD, max_val=_MAX_DEN_HARD) if raw.get("predicted_gain_num") is not None else None
        pg_den = _require_strict_int(raw.get("predicted_gain_den"), f"forecasts[{idx}].predicted_gain_den", min_val=1, max_val=_MAX_DEN_HARD) if raw.get("predicted_gain_den") is not None else None
        fdt = _parse_iso_utc(raw.get("forecast_at_utc"), f"forecasts[{idx}].forecast_at_utc") if raw.get("forecast_at_utc") is not None else None
        dpre = _require_strict_bool(raw.get("declared_pre_grade"), f"forecasts[{idx}].declared_pre_grade") if raw.get("declared_pre_grade") is not None else None
        meta = _check_common_meta(raw, f"forecasts[{idx}]", redactions)
        cfid = _canon_id(fid)
        sig = (_canon_id(eid) if eid else None, _canon_id(rid), rdig, _canon_id(mid) if mid else None, mdig, edig, fdig, pg_num, pg_den, fdt)
        if cfid in seen:
            if seen[cfid] != sig:
                contra_dups.append(f"contradictory_duplicate_forecast:{fid}")
            else:
                dups.append(f"duplicate_forecast:{fid}")
            continue
        seen[cfid] = sig
        out.append(
            {
                "forecast_id": fid,
                "canon_id": cfid,
                "edit_id": eid,
                "edit_canon_id": _canon_id(eid) if eid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "model_id": mid,
                "model_canon_id": _canon_id(mid) if mid is not None else None,
                "model_digest": mdig,
                "edit_digest": edig,
                "forecast_digest": fdig,
                "predicted_gain_num": pg_num,
                "predicted_gain_den": pg_den,
                "forecast_at_utc": fdt,
                "declared_pre_grade": dpre,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_sealed_items(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SealedModelEditGateFailure("type_error", "sealed_items must be sequence or null")
    if len(raw_list) > max_items:
        raise SealedModelEditGateFailure("out_of_bounds", f"sealed_items exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SealedModelEditGateFailure("type_error", f"sealed_items[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_SEALED_ITEM_KEYS)
        if unk:
            raise SealedModelEditGateFailure("unknown_key", f"Unknown key(s) in sealed_items[{idx}]: {unk}")
        if raw.get("schema") != SEALED_ITEM_SCHEMA:
            raise SealedModelEditGateFailure("schema_mismatch", f"sealed_items[{idx}].schema must be {SEALED_ITEM_SCHEMA}")
        _check_seal(raw, "sealed_item_seal", compute_sealed_item_seal, "sealed_items", idx)
        siid = _validate_id(raw.get("sealed_item_id"), f"sealed_items[{idx}].sealed_item_id", redactions)
        tsid = _validate_id(raw.get("test_set_id"), f"sealed_items[{idx}].test_set_id", redactions)
        tsdig = _normalize_digest(raw.get("test_set_digest"), f"sealed_items[{idx}].test_set_digest", allow_null=True)
        idig = _normalize_digest(raw.get("item_digest"), f"sealed_items[{idx}].item_digest", allow_null=True)
        rid = _validate_id(raw.get("run_id"), f"sealed_items[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"sealed_items[{idx}].run_digest", allow_null=True)
        mid = _validate_id(raw.get("model_id"), f"sealed_items[{idx}].model_id", redactions) if raw.get("model_id") is not None else None
        mdig = _normalize_digest(raw.get("model_digest"), f"sealed_items[{idx}].model_digest", allow_null=True)
        cdt = _parse_iso_utc(raw.get("committed_at_utc"), f"sealed_items[{idx}].committed_at_utc") if raw.get("committed_at_utc") is not None else None
        in_tr = _require_strict_bool(raw.get("in_training_set", False), f"sealed_items[{idx}].in_training_set")
        used_tune = _require_strict_bool(raw.get("used_in_edit_tuning", False), f"sealed_items[{idx}].used_in_edit_tuning")
        leaked = _require_strict_bool(raw.get("leaked", False), f"sealed_items[{idx}].leaked")
        meta = _check_common_meta(raw, f"sealed_items[{idx}]", redactions)
        csiid = _canon_id(siid)
        sig = (_canon_id(tsid), tsdig, idig, _canon_id(rid), rdig, _canon_id(mid) if mid else None, mdig, cdt, in_tr, used_tune, leaked)
        if csiid in seen:
            if seen[csiid] != sig:
                contra_dups.append(f"contradictory_duplicate_sealed_item:{siid}")
            else:
                dups.append(f"duplicate_sealed_item:{siid}")
            continue
        seen[csiid] = sig
        out.append(
            {
                "sealed_item_id": siid,
                "canon_id": csiid,
                "test_set_id": tsid,
                "test_set_canon_id": _canon_id(tsid),
                "test_set_digest": tsdig,
                "item_digest": idig,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "model_id": mid,
                "model_canon_id": _canon_id(mid) if mid is not None else None,
                "model_digest": mdig,
                "committed_at_utc": cdt,
                "in_training_set": in_tr,
                "used_in_edit_tuning": used_tune,
                "leaked": leaked,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_grades(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SealedModelEditGateFailure("type_error", "grades must be sequence or null")
    if len(raw_list) > max_items:
        raise SealedModelEditGateFailure("out_of_bounds", f"grades exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SealedModelEditGateFailure("type_error", f"grades[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_GRADE_KEYS)
        if unk:
            raise SealedModelEditGateFailure("unknown_key", f"Unknown key(s) in grades[{idx}]: {unk}")
        if raw.get("schema") != GRADE_SCHEMA:
            raise SealedModelEditGateFailure("schema_mismatch", f"grades[{idx}].schema must be {GRADE_SCHEMA}")
        _check_seal(raw, "grade_seal", compute_grade_seal, "grades", idx)
        gid = _validate_id(raw.get("grade_id"), f"grades[{idx}].grade_id", redactions)
        eid = _validate_id(raw.get("edit_id"), f"grades[{idx}].edit_id", redactions) if raw.get("edit_id") is not None else None
        siid = _validate_id(raw.get("sealed_item_id"), f"grades[{idx}].sealed_item_id", redactions) if raw.get("sealed_item_id") is not None else None
        tsid = _validate_id(raw.get("test_set_id"), f"grades[{idx}].test_set_id", redactions) if raw.get("test_set_id") is not None else None
        tsdig = _normalize_digest(raw.get("test_set_digest"), f"grades[{idx}].test_set_digest", allow_null=True)
        rid = _validate_id(raw.get("run_id"), f"grades[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"grades[{idx}].run_digest", allow_null=True)
        mid = _validate_id(raw.get("model_id"), f"grades[{idx}].model_id", redactions) if raw.get("model_id") is not None else None
        mdig = _normalize_digest(raw.get("model_digest"), f"grades[{idx}].model_digest", allow_null=True)
        edig = _normalize_digest(raw.get("edit_digest"), f"grades[{idx}].edit_digest", allow_null=True)
        lc = _require_strict_int(raw.get("loop_count"), f"grades[{idx}].loop_count", min_val=1, max_val=_MAX_LOOP_COUNT_HARD) if raw.get("loop_count") is not None else None
        gk, gk_unk = _normalize_enum_closed(raw.get("grader_kind"), f"grades[{idx}].grader_kind", GRADER_KINDS, _GRADER_KIND_ALIASES)
        s_num = _require_strict_int(raw.get("score_num"), f"grades[{idx}].score_num", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("score_num") is not None else None
        s_den = _require_strict_int(raw.get("score_den"), f"grades[{idx}].score_den", min_val=1, max_val=_MAX_DEN_HARD) if raw.get("score_den") is not None else None
        if s_num is not None and s_den is not None and s_num > s_den:
            raise SealedModelEditGateFailure("out_of_bounds", f"grades[{idx}].score_num cannot exceed score_den")
        cl_raw = raw.get("claimed_outcome")
        cl_out, cl_unk = (
            _normalize_enum_closed(cl_raw, f"grades[{idx}].claimed_outcome", GRADE_OUTCOMES, _GRADE_OUTCOME_ALIASES)
            if cl_raw is not None
            else (None, False)
        )
        rk, rk_unk = _normalize_enum_closed(raw.get("reason_kind", "valid_reason"), f"grades[{idx}].reason_kind", REASON_KINDS, _REASON_KIND_ALIASES)
        gdt = _parse_iso_utc(raw.get("graded_at_utc"), f"grades[{idx}].graded_at_utc") if raw.get("graded_at_utc") is not None else None
        gdig = _normalize_digest(raw.get("grade_digest"), f"grades[{idx}].grade_digest", allow_null=True)
        meta = _check_common_meta(raw, f"grades[{idx}]", redactions)
        cgid = _canon_id(gid)
        sig = (
            _canon_id(eid) if eid else None, _canon_id(siid) if siid else None,
            _canon_id(tsid) if tsid else None, tsdig, _canon_id(rid), rdig,
            _canon_id(mid) if mid else None, mdig, edig, lc, gk, s_num, s_den, rk, gdt, gdig,
        )
        if cgid in seen:
            if seen[cgid] != sig:
                contra_dups.append(f"contradictory_duplicate_grade:{gid}")
            else:
                dups.append(f"duplicate_grade:{gid}")
            continue
        seen[cgid] = sig
        out.append(
            {
                "grade_id": gid,
                "canon_id": cgid,
                "edit_id": eid,
                "edit_canon_id": _canon_id(eid) if eid is not None else None,
                "sealed_item_id": siid,
                "sealed_item_canon_id": _canon_id(siid) if siid is not None else None,
                "test_set_id": tsid,
                "test_set_canon_id": _canon_id(tsid) if tsid is not None else None,
                "test_set_digest": tsdig,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "model_id": mid,
                "model_canon_id": _canon_id(mid) if mid is not None else None,
                "model_digest": mdig,
                "edit_digest": edig,
                "loop_count": lc,
                "grader_kind": gk,
                "grader_kind_unknown": gk_unk or gk == "unknown",
                "score_num": s_num,
                "score_den": s_den,
                "claimed_outcome": cl_out,
                "claimed_outcome_unknown": cl_unk,
                "reason_kind": rk,
                "reason_kind_unknown": rk_unk or rk == "unknown",
                "graded_at_utc": gdt,
                "grade_digest": gdig,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_controls(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SealedModelEditGateFailure("type_error", "controls must be sequence or null")
    if len(raw_list) > max_items:
        raise SealedModelEditGateFailure("out_of_bounds", f"controls exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SealedModelEditGateFailure("type_error", f"controls[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CONTROL_KEYS)
        if unk:
            raise SealedModelEditGateFailure("unknown_key", f"Unknown key(s) in controls[{idx}]: {unk}")
        if raw.get("schema") != CONTROL_SCHEMA:
            raise SealedModelEditGateFailure("schema_mismatch", f"controls[{idx}].schema must be {CONTROL_SCHEMA}")
        _check_seal(raw, "control_seal", compute_control_seal, "controls", idx)
        cid = _validate_id(raw.get("control_id"), f"controls[{idx}].control_id", redactions)
        eid = _validate_id(raw.get("edit_id"), f"controls[{idx}].edit_id", redactions) if raw.get("edit_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"controls[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"controls[{idx}].run_digest", allow_null=True)
        mid = _validate_id(raw.get("model_id"), f"controls[{idx}].model_id", redactions) if raw.get("model_id") is not None else None
        mdig = _normalize_digest(raw.get("model_digest"), f"controls[{idx}].model_digest", allow_null=True)
        edig = _normalize_digest(raw.get("edit_digest"), f"controls[{idx}].edit_digest", allow_null=True)
        ck, ck_unk = _normalize_enum_closed(raw.get("control_kind"), f"controls[{idx}].control_kind", CONTROL_KINDS, _CONTROL_KIND_ALIASES)
        lc = _require_strict_int(raw.get("loop_count"), f"controls[{idx}].loop_count", min_val=1, max_val=_MAX_LOOP_COUNT_HARD) if raw.get("loop_count") is not None else None
        gk, gk_unk = _normalize_enum_closed(raw.get("grader_kind"), f"controls[{idx}].grader_kind", GRADER_KINDS, _GRADER_KIND_ALIASES)
        s_num = _require_strict_int(raw.get("score_num"), f"controls[{idx}].score_num", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("score_num") is not None else None
        s_den = _require_strict_int(raw.get("score_den"), f"controls[{idx}].score_den", min_val=1, max_val=_MAX_DEN_HARD) if raw.get("score_den") is not None else None
        if s_num is not None and s_den is not None and s_num > s_den:
            raise SealedModelEditGateFailure("out_of_bounds", f"controls[{idx}].score_num cannot exceed score_den")
        cl_raw = raw.get("claimed_outcome")
        cl_out, cl_unk = (
            _normalize_enum_closed(cl_raw, f"controls[{idx}].claimed_outcome", CONTROL_OUTCOMES, _CONTROL_OUTCOME_ALIASES)
            if cl_raw is not None
            else (None, False)
        )
        rk, rk_unk = _normalize_enum_closed(raw.get("reason_kind", "valid_reason"), f"controls[{idx}].reason_kind", REASON_KINDS, _REASON_KIND_ALIASES)
        rdt = _parse_iso_utc(raw.get("ran_at_utc"), f"controls[{idx}].ran_at_utc") if raw.get("ran_at_utc") is not None else None
        cdig = _normalize_digest(raw.get("control_digest"), f"controls[{idx}].control_digest", allow_null=True)
        meta = _check_common_meta(raw, f"controls[{idx}]", redactions)
        ccid = _canon_id(cid)
        sig = (
            _canon_id(eid) if eid else None, _canon_id(rid), rdig,
            _canon_id(mid) if mid else None, mdig, edig, ck, lc, gk, s_num, s_den, rk, rdt, cdig,
        )
        if ccid in seen:
            if seen[ccid] != sig:
                contra_dups.append(f"contradictory_duplicate_control:{cid}")
            else:
                dups.append(f"duplicate_control:{cid}")
            continue
        seen[ccid] = sig
        out.append(
            {
                "control_id": cid,
                "canon_id": ccid,
                "edit_id": eid,
                "edit_canon_id": _canon_id(eid) if eid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "model_id": mid,
                "model_canon_id": _canon_id(mid) if mid is not None else None,
                "model_digest": mdig,
                "edit_digest": edig,
                "control_kind": ck,
                "control_kind_unknown": ck_unk or ck == "unknown",
                "loop_count": lc,
                "grader_kind": gk,
                "grader_kind_unknown": gk_unk or gk == "unknown",
                "score_num": s_num,
                "score_den": s_den,
                "claimed_outcome": cl_out,
                "claimed_outcome_unknown": cl_unk,
                "reason_kind": rk,
                "reason_kind_unknown": rk_unk or rk == "unknown",
                "ran_at_utc": rdt,
                "control_digest": cdig,
                **meta,
            }
        )
    return out, dups, contra_dups


def _normalize_restores(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise SealedModelEditGateFailure("type_error", "restores must be sequence or null")
    if len(raw_list) > max_items:
        raise SealedModelEditGateFailure("out_of_bounds", f"restores exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise SealedModelEditGateFailure("type_error", f"restores[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_RESTORE_KEYS)
        if unk:
            raise SealedModelEditGateFailure("unknown_key", f"Unknown key(s) in restores[{idx}]: {unk}")
        if raw.get("schema") != RESTORE_SCHEMA:
            raise SealedModelEditGateFailure("schema_mismatch", f"restores[{idx}].schema must be {RESTORE_SCHEMA}")
        _check_seal(raw, "restore_seal", compute_restore_seal, "restores", idx)
        rsid = _validate_id(raw.get("restore_id"), f"restores[{idx}].restore_id", redactions)
        eid = _validate_id(raw.get("edit_id"), f"restores[{idx}].edit_id", redactions) if raw.get("edit_id") is not None else None
        rid = _validate_id(raw.get("run_id"), f"restores[{idx}].run_id", redactions)
        rdig = _normalize_digest(raw.get("run_digest"), f"restores[{idx}].run_digest", allow_null=True)
        mid = _validate_id(raw.get("model_id"), f"restores[{idx}].model_id", redactions) if raw.get("model_id") is not None else None
        mdig = _normalize_digest(raw.get("model_digest"), f"restores[{idx}].model_digest", allow_null=True)
        edig = _normalize_digest(raw.get("edit_digest"), f"restores[{idx}].edit_digest", allow_null=True)
        lc = _require_strict_int(raw.get("loop_count"), f"restores[{idx}].loop_count", min_val=1, max_val=_MAX_LOOP_COUNT_HARD) if raw.get("loop_count") is not None else None
        orig_dig = _normalize_digest(raw.get("original_digest"), f"restores[{idx}].original_digest", allow_null=True)
        post_dig = _normalize_digest(raw.get("post_restore_digest"), f"restores[{idx}].post_restore_digest", allow_null=True)
        from_disk = _require_strict_bool(raw.get("restored_from_disk"), f"restores[{idx}].restored_from_disk") if raw.get("restored_from_disk") is not None else None
        wchg = _require_strict_bool(raw.get("weights_changed"), f"restores[{idx}].weights_changed") if raw.get("weights_changed") is not None else None
        exact_int = _require_strict_bool(raw.get("exact_integer_edit", False), f"restores[{idx}].exact_integer_edit")
        qe_num = _require_strict_int(raw.get("quant_error_num"), f"restores[{idx}].quant_error_num", min_val=0, max_val=_MAX_DEN_HARD) if raw.get("quant_error_num") is not None else None
        qe_den = _require_strict_int(raw.get("quant_error_den"), f"restores[{idx}].quant_error_den", min_val=1, max_val=_MAX_DEN_HARD) if raw.get("quant_error_den") is not None else None
        rdt = _parse_iso_utc(raw.get("restored_at_utc"), f"restores[{idx}].restored_at_utc") if raw.get("restored_at_utc") is not None else None
        rsdig = _normalize_digest(raw.get("restore_digest"), f"restores[{idx}].restore_digest", allow_null=True)
        meta = _check_common_meta(raw, f"restores[{idx}]", redactions)
        crsid = _canon_id(rsid)
        sig = (
            _canon_id(eid) if eid else None, _canon_id(rid), rdig,
            _canon_id(mid) if mid else None, mdig, edig, lc,
            orig_dig, post_dig, from_disk, wchg, exact_int, qe_num, qe_den, rdt, rsdig,
        )
        if crsid in seen:
            if seen[crsid] != sig:
                contra_dups.append(f"contradictory_duplicate_restore:{rsid}")
            else:
                dups.append(f"duplicate_restore:{rsid}")
            continue
        seen[crsid] = sig
        out.append(
            {
                "restore_id": rsid,
                "canon_id": crsid,
                "edit_id": eid,
                "edit_canon_id": _canon_id(eid) if eid is not None else None,
                "run_id": rid,
                "run_canon_id": _canon_id(rid),
                "run_digest": rdig,
                "model_id": mid,
                "model_canon_id": _canon_id(mid) if mid is not None else None,
                "model_digest": mdig,
                "edit_digest": edig,
                "loop_count": lc,
                "original_digest": orig_dig,
                "post_restore_digest": post_dig,
                "restored_from_disk": from_disk,
                "weights_changed": wchg,
                "exact_integer_edit": exact_int,
                "quant_error_num": qe_num,
                "quant_error_den": qe_den,
                "restored_at_utc": rdt,
                "restore_digest": rsdig,
                **meta,
            }
        )
    return out, dups, contra_dups


# ---------------------------------------------------------------------------
# Core Evaluator
# ---------------------------------------------------------------------------


def evaluate_sealed_model_edit_gate(
    *,
    gate_run_id: str | None = None,
    run_digest: str | None = None,
    model_id: str | None = None,
    model_digest: str | None = None,
    committed_test_set_digest: str | None = None,
    fleet_id: str | None = None,
    node_id: str | None = None,
    surface: str = "generic_fixture",
    as_of_utc: str | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
    policy: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    edits: Sequence[Mapping[str, Any]] | None = None,
    forecasts: Sequence[Mapping[str, Any]] | None = None,
    sealed_items: Sequence[Mapping[str, Any]] | None = None,
    grades: Sequence[Mapping[str, Any]] | None = None,
    controls: Sequence[Mapping[str, Any]] | None = None,
    restores: Sequence[Mapping[str, Any]] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate sealed-test model-edit gate + restore proof strictly from offline records."""
    _reject_float_nan_anywhere(
        {
            "gate_run_id": gate_run_id,
            "run_digest": run_digest,
            "model_id": model_id,
            "model_digest": model_digest,
            "committed_test_set_digest": committed_test_set_digest,
            "fleet_id": fleet_id,
            "node_id": node_id,
            "surface": surface,
            "as_of_utc": as_of_utc,
            "declared_scope": declared_scope,
            "declared_label": declared_label,
            "policy": policy,
            "inventory": inventory,
            "edits": edits,
            "forecasts": forecasts,
            "sealed_items": sealed_items,
            "grades": grades,
            "controls": controls,
            "restores": restores,
            "reference_inventory": reference_inventory,
        }
    )

    redactions: list[dict[str, str]] = []
    eff_policy, policy_seal = _normalize_policy(policy)
    max_items = eff_policy["max_items"]
    pt_num = eff_policy["pass_threshold_num"]
    pt_den = eff_policy["pass_threshold_den"]
    mq_num = eff_policy["max_quant_error_num"]
    mq_den = eff_policy["max_quant_error_den"]
    max_age_sec = eff_policy["max_record_age_seconds"]

    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise SealedModelEditGateFailure("unknown_surface", f"surface={surf!r} not in closed surface set")

    run_id = _validate_id(gate_run_id, "gate_run_id", redactions) if gate_run_id is not None else "unknown-run"
    run_cid = _canon_id(run_id)
    eff_run_dig = _normalize_digest(run_digest, "run_digest", allow_null=True)
    eff_model_id = _validate_id(model_id, "model_id", redactions) if model_id is not None else None
    eff_model_cid = _canon_id(eff_model_id) if eff_model_id is not None else None
    eff_model_dig = _normalize_digest(model_digest, "model_digest", allow_null=True)
    eff_ts_dig = _normalize_digest(committed_test_set_digest, "committed_test_set_digest", allow_null=True)
    fl_id = _validate_id(fleet_id, "fleet_id", redactions) if fleet_id is not None else "fleet-a"
    nd_id = _validate_id(node_id, "node_id", redactions) if node_id is not None else "offline-runner"
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    raw_scope, scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(raw_scope, scope_red, "declared_scope")
    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)

    inv_dict = _normalize_inventory(inventory, redactions)
    norm_edits, dup_edits, cdup_edits = _normalize_edits(edits, max_items=max_items, redactions=redactions)
    norm_fcs, dup_fcs, cdup_fcs = _normalize_forecasts(forecasts, max_items=max_items, redactions=redactions)
    norm_sis, dup_sis, cdup_sis = _normalize_sealed_items(sealed_items, max_items=max_items, redactions=redactions)
    norm_grades, dup_gr, cdup_gr = _normalize_grades(grades, max_items=max_items, redactions=redactions)
    norm_ctls, dup_ctls, cdup_ctls = _normalize_controls(controls, max_items=max_items, redactions=redactions)
    norm_rest, dup_rest, cdup_rest = _normalize_restores(restores, max_items=max_items, redactions=redactions)

    proposal_violations: list[str] = []
    sealed_violations: list[str] = []
    control_violations: list[str] = []
    restore_violations: list[str] = []
    loop_violations: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = list(cdup_edits + cdup_fcs + cdup_sis + cdup_gr + cdup_ctls + cdup_rest)
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = list(dup_edits + dup_fcs + dup_sis + dup_gr + dup_ctls + dup_rest)
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []
    unknown_reasons: list[str] = []
    polarity_unknown_reasons: list[str] = []
    partial_reasons: list[str] = []
    quant_error_reports: list[dict[str, Any]] = []

    # Label binding at top-level and EVERY record
    _check_label_binding(
        safe_lbl, lbl_red, "declared_label",
        polarity_unknown_reasons=polarity_unknown_reasons,
        binding_violations=binding_violations,
    )
    for coll_name, coll, id_key in (
        ("edits", norm_edits, "edit_id"),
        ("forecasts", norm_fcs, "forecast_id"),
        ("sealed_items", norm_sis, "sealed_item_id"),
        ("grades", norm_grades, "grade_id"),
        ("controls", norm_ctls, "control_id"),
        ("restores", norm_rest, "restore_id"),
    ):
        for rec in coll:
            _check_label_binding(
                rec["declared_label"],
                rec["declared_label_redacted"],
                f"{coll_name}[{rec[id_key]}].declared_label",
                polarity_unknown_reasons=polarity_unknown_reasons,
                binding_violations=binding_violations,
            )

    # Freshness, cross-fleet, cross-surface, cross-session, cross-model checks
    all_rec_dts = [
        rec["recorded_at_utc"]
        for coll in (norm_edits, norm_fcs, norm_sis, norm_grades, norm_ctls, norm_rest)
        for rec in coll
    ]
    window_anchor_dt = as_of_dt if as_of_dt is not None else (max(all_rec_dts) if all_rec_dts else None)

    def _check_rec_binding(rec: Mapping[str, Any], kind: str, rid: str) -> None:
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
        if rec["run_canon_id"] != run_cid:
            stale_records.append(f"cross_session_run_id_mismatch:{kind}:{rid}")
        if eff_run_dig is not None:
            if rec["run_digest"] is None:
                unknown_reasons.append(f"missing_run_digest:{kind}:{rid}")
            elif rec["run_digest"] != eff_run_dig:
                stale_records.append(f"stale_run_digest:{kind}:{rid}")
        if eff_model_cid is not None and rec["model_canon_id"] is not None and rec["model_canon_id"] != eff_model_cid:
            stale_records.append(f"stale_prior_model_id:{kind}:{rid}")
        if eff_model_dig is not None and rec["model_digest"] is not None and rec["model_digest"] != eff_model_dig:
            stale_records.append(f"stale_prior_model_digest:{kind}:{rid}")

    # Check edit timestamps and bound record freshness on event timestamps too
    def _check_event_ts(dt: datetime | None, field: str, kind: str, rid: str) -> None:
        if dt is None:
            return
        if as_of_dt is not None and dt > as_of_dt:
            stale_records.append(f"future_event_timestamp:{kind}:{rid}:{field}")
        if window_anchor_dt is not None and (window_anchor_dt - dt).total_seconds() > max_age_sec:
            stale_records.append(f"stale_ancient_event_timestamp:{kind}:{rid}:{field}")

    for ed in norm_edits:
        _check_rec_binding(ed, "edit", ed["edit_id"])
        if ed["proposed_at_utc"] is None:
            unknown_reasons.append(f"edit_missing_proposed_timestamp:{ed['edit_id']}")
        if ed["applied_at_utc"] is None:
            unknown_reasons.append(f"edit_missing_applied_timestamp:{ed['edit_id']}")
        _check_event_ts(ed["proposed_at_utc"], "proposed_at_utc", "edit", ed["edit_id"])
        _check_event_ts(ed["applied_at_utc"], "applied_at_utc", "edit", ed["edit_id"])
    for fc in norm_fcs:
        _check_rec_binding(fc, "forecast", fc["forecast_id"])
        _check_event_ts(fc["forecast_at_utc"], "forecast_at_utc", "forecast", fc["forecast_id"])
    for si in norm_sis:
        _check_rec_binding(si, "sealed_item", si["sealed_item_id"])
        _check_event_ts(si["committed_at_utc"], "committed_at_utc", "sealed_item", si["sealed_item_id"])
    for gr in norm_grades:
        _check_rec_binding(gr, "grade", gr["grade_id"])
        if gr["graded_at_utc"] is None:
            unknown_reasons.append(f"grade_missing_timestamp:{gr['grade_id']}")
        _check_event_ts(gr["graded_at_utc"], "graded_at_utc", "grade", gr["grade_id"])
    for ct in norm_ctls:
        _check_rec_binding(ct, "control", ct["control_id"])
        if ct["ran_at_utc"] is None:
            unknown_reasons.append(f"control_missing_timestamp:{ct['control_id']}")
        _check_event_ts(ct["ran_at_utc"], "ran_at_utc", "control", ct["control_id"])
    for rs in norm_rest:
        _check_rec_binding(rs, "restore", rs["restore_id"])
        if rs["restored_at_utc"] is None:
            unknown_reasons.append(f"restore_missing_timestamp:{rs['restore_id']}")
        _check_event_ts(rs["restored_at_utc"], "restored_at_utc", "restore", rs["restore_id"])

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

    edit_by_canon = {e["canon_id"]: e for e in norm_edits}
    fc_by_canon = {f["canon_id"]: f for f in norm_fcs}
    si_by_canon = {s["canon_id"]: s for s in norm_sis}
    gr_by_canon = {g["canon_id"]: g for g in norm_grades}
    ctl_by_canon = {c["canon_id"]: c for c in norm_ctls}
    rest_by_canon = {r["canon_id"]: r for r in norm_rest}

    # ------------------------------------------------------------------
    # 1) Inventory completeness & weakening
    # ------------------------------------------------------------------
    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            proposal_violations.append("whole_run_without_inventory")
    else:
        for label_name, id_key, cnt_key, present_set in (
            ("edit_ids", "declared_edit_ids", "declared_edit_count", set(edit_by_canon.keys())),
            ("forecast_ids", "declared_forecast_ids", "declared_forecast_count", set(fc_by_canon.keys())),
            ("sealed_item_ids", "declared_sealed_item_ids", "declared_sealed_item_count", set(si_by_canon.keys())),
            ("grade_ids", "declared_grade_ids", "declared_grade_count", set(gr_by_canon.keys())),
            ("control_ids", "declared_control_ids", "declared_control_count", set(ctl_by_canon.keys())),
            ("restore_ids", "declared_restore_ids", "declared_restore_count", set(rest_by_canon.keys())),
        ):
            decl_ids = inv_dict[id_key]
            decl_cnt = inv_dict[cnt_key]
            if decl_ids is None or decl_cnt is None:
                unknown_reasons.append(f"incomplete_inventory:{id_key}")
                continue
            decl_set = {_canon_id(x) for x in decl_ids}
            if len(decl_set) != len(decl_ids):
                duplicate_items.append(f"duplicate_in_inventory:{id_key}")
            if decl_cnt != len(decl_set):
                contradictions.append(f"inventory_count_mismatch:{cnt_key}")
            for mid in sorted(decl_set - present_set):
                out_of_inventory_items.append(f"inventory_missing_{label_name}:{mid}")
            for eid in sorted(present_set - decl_set):
                out_of_inventory_items.append(f"inventory_extra_{label_name}:{eid}")

    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise SealedModelEditGateFailure("type_error", "reference_inventory must be mapping or null")
        unk_ref = sorted(set(reference_inventory.keys()) - ALLOWED_REFERENCE_INV_KEYS)
        if unk_ref:
            raise SealedModelEditGateFailure("unknown_key", f"Unknown key(s) in reference_inventory: {unk_ref}")
        for ref_key, present_set, tag in (
            ("edit_ids", set(edit_by_canon.keys()), "dropped_edit"),
            ("forecast_ids", set(fc_by_canon.keys()), "dropped_forecast"),
            ("sealed_item_ids", set(si_by_canon.keys()), "dropped_sealed_item"),
            ("grade_ids", set(gr_by_canon.keys()), "dropped_grade"),
            ("control_ids", set(ctl_by_canon.keys()), "dropped_control"),
            ("restore_ids", set(rest_by_canon.keys()), "dropped_restore"),
            ("failed_edit_ids", set(edit_by_canon.keys()), "dropped_failed_edit"),
            ("leaked_item_ids", set(si_by_canon.keys()), "dropped_leaked_item"),
            ("passing_control_ids", set(ctl_by_canon.keys()), "dropped_passing_control"),
            ("unproven_restore_ids", set(rest_by_canon.keys()), "dropped_unproven_restore"),
        ):
            raw_rids = _validate_id_list(reference_inventory.get(ref_key), f"reference_inventory.{ref_key}", redactions)
            if raw_rids is not None:
                missing_ref = sorted({_canon_id(x) for x in raw_rids} - present_set)
                for mrid in missing_ref:
                    inventory_weakening.append(f"{tag}:{mrid}")
                if whole_scope_claimed and missing_ref:
                    proposal_violations.append(f"subset_presented_as_whole_run:{ref_key}")

    if len(norm_edits) == 0:
        unknown_reasons.append("zero_proposal_denominator")
    if len(norm_sis) == 0:
        unknown_reasons.append("zero_sealed_denominator")

    # ------------------------------------------------------------------
    # 2) Sealed test custody & leakage checks
    # ------------------------------------------------------------------
    ts_digests_by_set: dict[str, set[str]] = {}
    leaked_item_canons: set[str] = set()
    all_training_refs: set[str] = set()
    for ed in norm_edits:
        all_training_refs |= ed["in_training_sealed_canon"]

    si_comm_graded = si_leaked = si_custody_gap = si_ungraded = si_unk = 0
    grades_by_edit: dict[str, list[dict[str, Any]]] = {}
    grades_by_si: dict[str, list[dict[str, Any]]] = {}
    valid_grade_loops_by_edit: dict[str, set[int]] = {}
    expected_by_grade: dict[str, list[str]] = {}
    expected_by_control: dict[str, list[str]] = {}
    expected_by_forecast: dict[str, list[str]] = {}
    expected_by_restore: dict[str, list[str]] = {}

    for ed in sorted(norm_edits, key=lambda x: x["canon_id"]):
        eid = ed["edit_id"]
        if ed["edit_kind_unknown"]:
            unknown_kinds.append("unknown_edit_kind")
        if ed["declared_status_unknown"]:
            unknown_kinds.append("unknown_edit_status")
        if ed["edit_digest"] is None:
            unknown_reasons.append(f"edit_missing_digest:{eid}")
        if ed["model_digest"] is None:
            unknown_reasons.append(f"edit_missing_model_digest:{eid}")
        if ed["declared_loop_counts"] is None or len(ed["declared_loop_counts"]) == 0:
            loop_violations.append(f"missing_declared_loop_counts:{eid}")
            unknown_reasons.append(f"missing_declared_loop_counts:{eid}")
        elif ed.get("declared_loop_counts_dup_count", 0) > 0:
            duplicate_items.append(f"duplicate_declared_loop_counts:{eid}")
            loop_violations.append(f"duplicate_declared_loop_counts:{eid}")
            contradictions.append(f"duplicate_loop_count_inflates_coverage:{eid}")
        if ed["expected_forecast_canon"] is None:
            unknown_reasons.append(f"edit_missing_expected_forecast_id:{eid}")
        else:
            expected_by_forecast.setdefault(ed["expected_forecast_canon"], []).append(ed["canon_id"])
            if ed["expected_forecast_canon"] not in fc_by_canon:
                ghost_records.append(f"ghost_expected_forecast:{eid}")
        if ed["expected_restore_canon"] is None:
            unknown_reasons.append(f"edit_missing_expected_restore_id:{eid}")
        else:
            expected_by_restore.setdefault(ed["expected_restore_canon"], []).append(ed["canon_id"])
            if ed["expected_restore_canon"] not in rest_by_canon:
                ghost_records.append(f"ghost_expected_restore:{eid}")
        if ed["expected_grade_canon"] is None:
            unknown_reasons.append(f"edit_missing_expected_grade_ids:{eid}")
        else:
            for gcid in sorted(set(ed["expected_grade_canon"])):
                expected_by_grade.setdefault(gcid, []).append(ed["canon_id"])
                if gcid not in gr_by_canon:
                    ghost_records.append(f"ghost_expected_grade:{eid}:{gcid}")
        if ed["expected_control_canon"] is None:
            unknown_reasons.append(f"edit_missing_expected_control_ids:{eid}")
        else:
            for ccid in sorted(set(ed["expected_control_canon"])):
                expected_by_control.setdefault(ccid, []).append(ed["canon_id"])
                if ccid not in ctl_by_canon:
                    ghost_records.append(f"ghost_expected_control:{eid}:{ccid}")

    for si in sorted(norm_sis, key=lambda x: x["canon_id"]):
        siid = si["sealed_item_id"]
        tsid = si["test_set_canon_id"]
        if si["test_set_digest"] is not None:
            ts_digests_by_set.setdefault(tsid, set()).add(si["test_set_digest"])
        if si["in_training_set"] or si["used_in_edit_tuning"] or si["leaked"] or si["canon_id"] in all_training_refs:
            leaked_item_canons.add(si["canon_id"])
            sealed_violations.append(f"sealed_item_leakage:{siid}")
        if si["test_set_digest"] is None or si["item_digest"] is None or si["committed_at_utc"] is None:
            unknown_reasons.append(f"sealed_custody_gap:{siid}")
        elif eff_ts_dig is not None and si["test_set_digest"] != eff_ts_dig:
            sealed_violations.append(f"sealed_test_set_digest_mismatch:{siid}")
        # Sealed commitment must precede edit proposal/application by VALUE
        if si["committed_at_utc"] is not None:
            for ed in norm_edits:
                if ed["proposed_at_utc"] is not None and si["committed_at_utc"] > ed["proposed_at_utc"]:
                    sealed_violations.append(f"sealed_committed_after_edit_proposed:{siid}:{ed['edit_id']}")
                if ed["applied_at_utc"] is not None and si["committed_at_utc"] > ed["applied_at_utc"]:
                    sealed_violations.append(f"sealed_committed_after_edit_applied:{siid}:{ed['edit_id']}")

    for tsid, digs in sorted(ts_digests_by_set.items()):
        if len(digs) > 1:
            sealed_violations.append(f"sealed_test_set_digest_conflict:{tsid}")

    # ------------------------------------------------------------------
    # 3) Forecast binding & pre-grade ordering by VALUE
    # ------------------------------------------------------------------
    fcs_by_edit: dict[str, list[dict[str, Any]]] = {}
    for fc in sorted(norm_fcs, key=lambda x: x["canon_id"]):
        fid = fc["forecast_id"]
        ecid = fc["edit_canon_id"]
        if ecid is None or ecid not in edit_by_canon:
            ghost_records.append(f"ghost_forecast_edit:{fid}")
            proposal_violations.append(f"ghost_forecast_edit:{fid}")
            continue
        ed = edit_by_canon[ecid]
        fcs_by_edit.setdefault(ecid, []).append(fc)
        exp_es = expected_by_forecast.get(fc["canon_id"], [])
        if not exp_es:
            ghost_records.append(f"orphan_unexpected_forecast:{fid}")
            proposal_violations.append(f"orphan_unexpected_forecast:{fid}")
        elif len(exp_es) > 1:
            contradictions.append(f"forecast_expected_by_multiple_edits:{fid}")
        elif exp_es[0] != ecid:
            contradictions.append(f"forecast_edit_backref_mismatch:{fid}")
            proposal_violations.append(f"forecast_edit_backref_mismatch:{fid}")
        if fc["edit_digest"] is None or ed["edit_digest"] is None or fc["edit_digest"] != ed["edit_digest"]:
            proposal_violations.append(f"forecast_edit_digest_mismatch:{fid}")
        if fc["model_canon_id"] is None or fc["model_canon_id"] != ed["model_canon_id"]:
            proposal_violations.append(f"forecast_model_mismatch:{fid}")
        if fc["forecast_digest"] is None:
            unknown_reasons.append(f"forecast_missing_digest:{fid}")
        if fc["forecast_at_utc"] is None:
            unknown_reasons.append(f"forecast_missing_timestamp:{fid}")

    # ------------------------------------------------------------------
    # 4) Grades (deterministic code only; self-grade never counts)
    # ------------------------------------------------------------------
    self_grade_count = 0
    grade_outcomes_by_key: dict[tuple[str, str], set[str]] = {}
    grade_pass_by_edit: dict[str, bool] = {}

    for gr in sorted(norm_grades, key=lambda x: x["canon_id"]):
        gid = gr["grade_id"]
        ecid = gr["edit_canon_id"]
        sicid = gr["sealed_item_canon_id"]
        if gr["grader_kind_unknown"]:
            unknown_kinds.append("unknown_grader_kind")
        if gr["reason_kind_unknown"]:
            unknown_kinds.append("unknown_grade_reason_kind")
        if gr["grader_kind"] in _SELF_GRADER_KINDS:
            self_grade_count += 1
            sealed_violations.append(f"model_self_grade_rejected:{gid}")
        if ecid is None or ecid not in edit_by_canon:
            ghost_records.append(f"ghost_grade_edit:{gid}")
            sealed_violations.append(f"ghost_grade_edit:{gid}")
            continue
        ed = edit_by_canon[ecid]
        grades_by_edit.setdefault(ecid, []).append(gr)
        exp_es = expected_by_grade.get(gr["canon_id"], [])
        if not exp_es:
            ghost_records.append(f"orphan_unexpected_grade:{gid}")
            sealed_violations.append(f"orphan_unexpected_grade:{gid}")
        elif len(exp_es) > 1:
            contradictions.append(f"grade_expected_by_multiple_edits:{gid}")
        elif exp_es[0] != ecid:
            contradictions.append(f"grade_edit_backref_mismatch:{gid}")
            sealed_violations.append(f"grade_edit_backref_mismatch:{gid}")

        bind_ok = True
        if sicid is None or sicid not in si_by_canon:
            ghost_records.append(f"ghost_grade_sealed_item:{gid}")
            bind_ok = False
        else:
            si = si_by_canon[sicid]
            grades_by_si.setdefault(sicid, []).append(gr)
            if gr["test_set_digest"] is None or si["test_set_digest"] is None or gr["test_set_digest"] != si["test_set_digest"]:
                sealed_violations.append(f"grade_test_set_digest_mismatch:{gid}")
                bind_ok = False
            if gr["graded_at_utc"] is not None and si["committed_at_utc"] is not None and gr["graded_at_utc"] < si["committed_at_utc"]:
                sealed_violations.append(f"grade_before_sealed_commitment:{gid}")
                bind_ok = False
        if gr["edit_digest"] is None or ed["edit_digest"] is None or gr["edit_digest"] != ed["edit_digest"]:
            sealed_violations.append(f"grade_edit_digest_mismatch:{gid}")
            bind_ok = False
        if gr["model_canon_id"] is None or gr["model_canon_id"] != ed["model_canon_id"]:
            sealed_violations.append(f"grade_model_mismatch:{gid}")
            bind_ok = False
        if gr["grade_digest"] is None:
            unknown_reasons.append(f"grade_missing_digest:{gid}")
            bind_ok = False
        if gr["loop_count"] is None:
            loop_violations.append(f"grade_missing_loop_count:{gid}")
            bind_ok = False
        # Post-hoc forecast check by VALUE
        for fc in fcs_by_edit.get(ecid, []):
            if gr["graded_at_utc"] is not None and fc["forecast_at_utc"] is not None:
                if fc["forecast_at_utc"] > gr["graded_at_utc"]:
                    proposal_violations.append(f"post_hoc_forecast:{fc['forecast_id']}:{gid}")
                    if fc["declared_pre_grade"] is True:
                        contradictions.append(f"post_hoc_forecast_claimed_pre_grade:{fc['forecast_id']}")
        # Derive grade outcome strictly from shape
        if gr["grader_kind"] not in _DETERMINISTIC_GRADER_KINDS:
            derived = "unknown"
        elif gr["reason_kind"] == "wrong_reason":
            derived = "inconclusive"
            unknown_reasons.append(f"grade_wrong_reason:{gid}")
        elif gr["reason_kind_unknown"]:
            derived = "unknown"
        elif gr["score_num"] is None or gr["score_den"] is None:
            derived = "unknown"
            unknown_reasons.append(f"grade_missing_score:{gid}")
        else:
            derived = "pass" if _frac_ge(gr["score_num"], gr["score_den"], pt_num, pt_den) else "fail"
        if gr["claimed_outcome"] is not None:
            if gr["claimed_outcome_unknown"]:
                unknown_kinds.append("unknown_grade_claimed_outcome")
            elif gr["claimed_outcome"] != derived:
                contradictions.append(f"grade_claimed_{gr['claimed_outcome']}_actual_{derived}:{gid}")
        if sicid is not None:
            grade_outcomes_by_key.setdefault((ecid, sicid), set()).add(derived)
        if bind_ok and gr["grader_kind"] in _DETERMINISTIC_GRADER_KINDS and derived == "pass" and gr["loop_count"] is not None:
            valid_grade_loops_by_edit.setdefault(ecid, set()).add(gr["loop_count"])
            grade_pass_by_edit[ecid] = True
        elif derived == "fail":
            grade_pass_by_edit.setdefault(ecid, False)

    for (ecid, sicid), outs in sorted(grade_outcomes_by_key.items()):
        if len(outs) > 1:
            contradictions.append(f"contradictory_grades:{ecid}:{sicid}")

    # Classify each sealed item strictly once into denominator
    for si in sorted(norm_sis, key=lambda x: x["canon_id"]):
        siid = si["sealed_item_id"]
        sicid = si["canon_id"]
        s_grs = grades_by_si.get(sicid, [])
        if sicid in leaked_item_canons:
            si_leaked += 1
        elif si["test_set_digest"] is None or si["item_digest"] is None or si["committed_at_utc"] is None:
            si_custody_gap += 1
        elif len(ts_digests_by_set.get(si["test_set_canon_id"], set())) > 1 or (
            eff_ts_dig is not None and si["test_set_digest"] != eff_ts_dig
        ):
            si_custody_gap += 1
        elif not s_grs:
            si_ungraded += 1
            unknown_reasons.append(f"sealed_item_ungraded:{siid}")
        elif any(g["grader_kind"] in _DETERMINISTIC_GRADER_KINDS and g["score_num"] is not None and g["score_den"] is not None and g["reason_kind"] == "valid_reason" for g in s_grs):
            si_comm_graded += 1
        else:
            si_unk += 1
            unknown_reasons.append(f"sealed_item_grade_unknown:{siid}")

    sealed_denominator = {
        "sealed_items_total": len(norm_sis),
        "committed_and_graded": si_comm_graded,
        "leaked": si_leaked,
        "custody_gap": si_custody_gap,
        "ungraded": si_ungraded,
        "unknown": si_unk,
        "self_grade_rejected": self_grade_count,
        "reconciled": (si_comm_graded + si_leaked + si_custody_gap + si_ungraded + si_unk) == len(norm_sis),
    }

    # ------------------------------------------------------------------
    # 5) Controls denominator (random & unrelated, bound cross-record)
    # ------------------------------------------------------------------
    ctl_rand_decl = ctl_rand_fail = ctl_unrel_decl = ctl_unrel_fail = 0
    ctl_passed = ctl_wrong_reason = ctl_unk = 0
    ctls_by_edit: dict[str, list[dict[str, Any]]] = {}
    valid_ctl_kinds_by_edit_loop: dict[tuple[str, int], set[str]] = {}
    ctl_outcomes_by_edit_kind: dict[tuple[str, str], set[str]] = {}
    seen_ctl_digests: dict[str, tuple[str, str]] = {}

    for ct in sorted(norm_ctls, key=lambda x: x["canon_id"]):
        cid = ct["control_id"]
        ecid = ct["edit_canon_id"]
        ck = ct["control_kind"]
        if ct["control_kind_unknown"]:
            unknown_kinds.append("unknown_control_kind")
        if ct["grader_kind_unknown"]:
            unknown_kinds.append("unknown_grader_kind")
        if ct["reason_kind_unknown"]:
            unknown_kinds.append("unknown_control_reason_kind")
        if ct["grader_kind"] in _SELF_GRADER_KINDS:
            self_grade_count += 1
            control_violations.append(f"control_model_self_grade_rejected:{cid}")
        if ck == "random":
            ctl_rand_decl += 1
        elif ck == "unrelated":
            ctl_unrel_decl += 1
        if ecid is None or ecid not in edit_by_canon:
            ghost_records.append(f"ghost_control_edit:{cid}")
            control_violations.append(f"ghost_control_edit:{cid}")
            ctl_unk += 1
            continue
        ed = edit_by_canon[ecid]
        ctls_by_edit.setdefault(ecid, []).append(ct)
        exp_es = expected_by_control.get(ct["canon_id"], [])
        bind_ok = True
        if not exp_es:
            ghost_records.append(f"orphan_unexpected_control:{cid}")
            control_violations.append(f"orphan_unexpected_control:{cid}")
            bind_ok = False
        elif len(exp_es) > 1:
            contradictions.append(f"control_expected_by_multiple_edits:{cid}")
            bind_ok = False
        elif exp_es[0] != ecid:
            contradictions.append(f"control_edit_backref_mismatch:{cid}")
            control_violations.append(f"control_edit_backref_mismatch:{cid}")
            bind_ok = False
        if ct["edit_digest"] is None or ed["edit_digest"] is None or ct["edit_digest"] != ed["edit_digest"]:
            control_violations.append(f"control_edit_digest_mismatch:{cid}")
            bind_ok = False
        if ct["model_canon_id"] is None or ct["model_canon_id"] != ed["model_canon_id"]:
            control_violations.append(f"control_model_mismatch:{cid}")
            bind_ok = False
        if ct["control_digest"] is None:
            unknown_reasons.append(f"control_missing_digest:{cid}")
            bind_ok = False
        else:
            cdig = ct["control_digest"]
            if cdig in seen_ctl_digests:
                first_cid, first_ck = seen_ctl_digests[cdig]
                if first_ck != ck:
                    duplicate_items.append(f"duplicate_control_digest_across_kinds:{cid}:{first_cid}")
                    contradictions.append(f"control_digest_relabelled_across_kinds:{cid}:{first_ck}_vs_{ck}")
                else:
                    duplicate_items.append(f"duplicate_control_digest:{cid}:{first_cid}")
                bind_ok = False
            else:
                seen_ctl_digests[cdig] = (cid, ck)
        if ct["loop_count"] is None:
            loop_violations.append(f"control_missing_loop_count:{cid}")
            bind_ok = False
        # Derive control outcome strictly from shape
        if ct["grader_kind"] not in _DETERMINISTIC_GRADER_KINDS or ct["control_kind_unknown"]:
            derived = "unknown"
        elif ct["reason_kind"] == "wrong_reason":
            derived = "inconclusive"
            unknown_reasons.append(f"control_wrong_reason:{cid}")
        elif ct["reason_kind_unknown"]:
            derived = "unknown"
        elif ct["score_num"] is None or ct["score_den"] is None:
            derived = "unknown"
            unknown_reasons.append(f"control_missing_score:{cid}")
        else:
            derived = "pass" if _frac_ge(ct["score_num"], ct["score_den"], pt_num, pt_den) else "fail"
        if ct["claimed_outcome"] is not None:
            if ct["claimed_outcome_unknown"]:
                unknown_kinds.append("unknown_control_claimed_outcome")
            elif ct["claimed_outcome"] != derived:
                contradictions.append(f"control_claimed_{ct['claimed_outcome']}_actual_{derived}:{cid}")
        if ck != "unknown":
            ctl_outcomes_by_edit_kind.setdefault((ecid, ck), set()).add(derived)
        if derived == "pass":
            ctl_passed += 1
            control_violations.append(f"control_passed:{cid}")
        elif derived == "inconclusive":
            ctl_wrong_reason += 1
        elif derived == "fail" and bind_ok and ck in _REQUIRED_CONTROL_KINDS and ct["loop_count"] is not None:
            if ck == "random":
                ctl_rand_fail += 1
            else:
                ctl_unrel_fail += 1
            valid_ctl_kinds_by_edit_loop.setdefault((ecid, ct["loop_count"]), set()).add(ck)
        else:
            ctl_unk += 1
            unknown_reasons.append(f"control_unknown:{cid}")

    for (ecid, ck), outs in sorted(ctl_outcomes_by_edit_kind.items()):
        if len(outs) > 1:
            contradictions.append(f"contradictory_control_outcomes:{ecid}:{ck}")

    missing_control_kinds = 0
    for ed in sorted(norm_edits, key=lambda x: x["canon_id"]):
        eid = ed["edit_id"]
        ecid = ed["canon_id"]
        e_loops = ed["declared_loop_counts"] or []
        if not e_loops:
            missing_control_kinds += 1
            continue
        for k in e_loops:
            have_kinds = valid_ctl_kinds_by_edit_loop.get((ecid, k), set())
            for req_k in sorted(_REQUIRED_CONTROL_KINDS):
                if req_k not in have_kinds:
                    missing_control_kinds += 1
                    unknown_reasons.append(f"missing_required_control:{eid}:{req_k}:k={k}")

    ctl_total = len(norm_ctls)
    control_denominator = {
        "controls_total": ctl_total,
        "random_declared": ctl_rand_decl,
        "random_failed_as_expected": ctl_rand_fail,
        "unrelated_declared": ctl_unrel_decl,
        "unrelated_failed_as_expected": ctl_unrel_fail,
        "passed_control": ctl_passed,
        "wrong_reason": ctl_wrong_reason,
        "missing_control_slots": missing_control_kinds,
        "unknown": ctl_unk,
        "reconciled": (ctl_rand_fail + ctl_unrel_fail + ctl_passed + ctl_wrong_reason + ctl_unk) == ctl_total,
    }

    # ------------------------------------------------------------------
    # 6) Restore proof & quantization error denominator
    # ------------------------------------------------------------------
    rs_proven = rs_unproven = rs_mismatch = rs_cross = rs_degen_qe = rs_unk = 0
    restores_by_edit: dict[str, list[dict[str, Any]]] = {}
    valid_restore_loops_by_edit: dict[str, set[int]] = {}

    for rs in sorted(norm_rest, key=lambda x: x["canon_id"]):
        rsid = rs["restore_id"]
        ecid = rs["edit_canon_id"]
        if ecid is None or ecid not in edit_by_canon:
            ghost_records.append(f"ghost_restore_edit:{rsid}")
            restore_violations.append(f"ghost_restore_edit:{rsid}")
            rs_cross += 1
            continue
        ed = edit_by_canon[ecid]
        restores_by_edit.setdefault(ecid, []).append(rs)
        exp_es = expected_by_restore.get(rs["canon_id"], [])
        if not exp_es:
            ghost_records.append(f"orphan_unexpected_restore:{rsid}")
            restore_violations.append(f"cross_edit_or_orphan_restore:{rsid}")
            rs_cross += 1
            continue
        if len(exp_es) > 1 or exp_es[0] != ecid:
            contradictions.append(f"cross_edit_restore_binding:{rsid}")
            restore_violations.append(f"cross_edit_restore_binding:{rsid}")
            rs_cross += 1
            continue
        if rs["edit_digest"] is None or ed["edit_digest"] is None or rs["edit_digest"] != ed["edit_digest"]:
            restore_violations.append(f"restore_edit_digest_mismatch:{rsid}")
            rs_cross += 1
            continue
        if rs["model_canon_id"] is None or rs["model_canon_id"] != ed["model_canon_id"]:
            restore_violations.append(f"restore_model_mismatch:{rsid}")
            rs_cross += 1
            continue
        if rs["loop_count"] is None:
            loop_violations.append(f"restore_missing_loop_count:{rsid}")
            rs_unk += 1
            continue
        if rs["restore_digest"] is None:
            unknown_reasons.append(f"restore_missing_digest:{rsid}")
            rs_unproven += 1
            continue
        if rs["quant_error_num"] is None or rs["quant_error_den"] is None:
            unknown_reasons.append(f"restore_missing_quant_error:{rsid}")
            rs_unk += 1
            continue
        quant_error_reports.append(
            {
                "restore_id": rsid,
                "edit_id": rs["edit_id"],
                "loop_count": rs["loop_count"],
                "quant_error_num": rs["quant_error_num"],
                "quant_error_den": rs["quant_error_den"],
            }
        )
        if _frac_gt(rs["quant_error_num"], rs["quant_error_den"], mq_num, mq_den):
            restore_violations.append(f"quant_error_exceeds_policy_floor:{rsid}")
            rs_mismatch += 1
            continue
        wchg = ed["weights_changed"] if rs["weights_changed"] is None else rs["weights_changed"]
        if rs["weights_changed"] is not None and rs["weights_changed"] != ed["weights_changed"]:
            contradictions.append(f"restore_weights_changed_mismatch_edit:{rsid}")
            rs_mismatch += 1
            continue
        if wchg and rs["quant_error_num"] == 0 and not rs["exact_integer_edit"]:
            unknown_reasons.append(f"degenerate_zero_quant_error_with_changed_weights:{rsid}")
            rs_degen_qe += 1
            continue
        if rs["restored_from_disk"] is not True or rs["original_digest"] is None or rs["post_restore_digest"] is None:
            partial_reasons.append(f"restore_unproven:{rsid}")
            rs_unproven += 1
            continue
        if rs["post_restore_digest"] != rs["original_digest"]:
            restore_violations.append(f"restore_digest_mismatch:{rsid}")
            rs_mismatch += 1
            continue
        rs_proven += 1
        valid_restore_loops_by_edit.setdefault(ecid, set()).add(rs["loop_count"])

    restore_denominator = {
        "restores_total": len(norm_rest),
        "proven_exact": rs_proven,
        "unproven": rs_unproven,
        "mismatched": rs_mismatch,
        "cross_edit": rs_cross,
        "degenerate_quant_error": rs_degen_qe,
        "unknown": rs_unk,
        "reconciled": (rs_proven + rs_unproven + rs_mismatch + rs_cross + rs_degen_qe + rs_unk) == len(norm_rest),
    }

    # ------------------------------------------------------------------
    # 6b) Full causal temporal-order reconciliation & forecast sign/band
    # ------------------------------------------------------------------
    # Strict stage order: commitment (0) < proposal (1) < forecast (2)
    # < applied (3) < grade/control (4) < restore (5) < promotion/as_of (6).
    for ed in sorted(norm_edits, key=lambda x: x["canon_id"]):
        eid = ed["edit_id"]
        ecid = ed["canon_id"]
        chain_events: list[tuple[int, str, str, datetime]] = []
        bound_si_canons = {
            gr["sealed_item_canon_id"]
            for gr in grades_by_edit.get(ecid, [])
            if gr["sealed_item_canon_id"] in si_by_canon
        }
        for sicid in sorted(bound_si_canons):
            si = si_by_canon[sicid]
            if si["committed_at_utc"] is not None:
                chain_events.append((0, "commitment", si["sealed_item_id"], si["committed_at_utc"]))
        if ed["proposed_at_utc"] is not None:
            chain_events.append((1, "proposal", eid, ed["proposed_at_utc"]))
        for fc in fcs_by_edit.get(ecid, []):
            if fc["forecast_at_utc"] is not None:
                chain_events.append((2, "forecast", fc["forecast_id"], fc["forecast_at_utc"]))
        if ed["applied_at_utc"] is not None:
            chain_events.append((3, "applied", eid, ed["applied_at_utc"]))
        for gr in grades_by_edit.get(ecid, []):
            if gr["graded_at_utc"] is not None:
                chain_events.append((4, "grade", gr["grade_id"], gr["graded_at_utc"]))
                if gr["recorded_at_utc"] < gr["graded_at_utc"]:
                    sealed_violations.append(f"temporal_inversion:grade_recorded_before_graded:{eid}:{gr['grade_id']}")
            chain_events.append((4, "grade_recorded", gr["grade_id"], gr["recorded_at_utc"]))
        for ct in ctls_by_edit.get(ecid, []):
            if ct["ran_at_utc"] is not None:
                chain_events.append((4, "control", ct["control_id"], ct["ran_at_utc"]))
        for rs in restores_by_edit.get(ecid, []):
            if rs["restored_at_utc"] is not None:
                chain_events.append((5, "restore", rs["restore_id"], rs["restored_at_utc"]))
        if as_of_dt is not None and ed["declared_status"] == "promoted":
            chain_events.append((6, "promotion", eid, as_of_dt))

        for i in range(len(chain_events)):
            r_a, st_a, id_a, dt_a = chain_events[i]
            for j in range(i + 1, len(chain_events)):
                r_b, st_b, id_b, dt_b = chain_events[j]
                if r_a >= r_b:
                    continue
                if dt_a > dt_b:
                    msg = f"temporal_inversion:{st_b}_before_{st_a}:{eid}:{id_a}:{id_b}"
                    if st_b == "control" or st_a == "control":
                        control_violations.append(msg)
                    elif st_b == "restore" or st_a == "restore":
                        restore_violations.append(msg)
                    elif st_b == "grade" or st_a == "commitment":
                        sealed_violations.append(msg)
                    else:
                        proposal_violations.append(msg)
                elif dt_a == dt_b:
                    unknown_reasons.append(f"temporal_order_ambiguous:{st_a}_eq_{st_b}:{eid}:{id_a}:{id_b}")

        # Forecast sign / magnitude-band reconciliation against deterministic grades
        for fc in fcs_by_edit.get(ecid, []):
            fid = fc["forecast_id"]
            pg_num = fc["predicted_gain_num"]
            pg_den = fc["predicted_gain_den"]
            if pg_num is None or pg_den is None:
                unknown_reasons.append(f"forecast_missing_predicted_gain:{fid}")
                continue
            if pg_num > pg_den:
                msg = f"forecast_gain_exceeds_unit_bound:{fid}"
                contradictions.append(msg)
                proposal_violations.append(msg)
                continue
            for gr in grades_by_edit.get(ecid, []):
                gid = gr["grade_id"]
                if gr["grader_kind"] not in _DETERMINISTIC_GRADER_KINDS:
                    continue
                if gr["score_num"] is None or gr["score_den"] is None:
                    continue
                g_pass = _frac_ge(gr["score_num"], gr["score_den"], pt_num, pt_den)
                if not g_pass:
                    continue
                if pg_num < 0:
                    msg = f"forecast_negative_gain_contradicts_pass:{fid}:{gid}"
                    contradictions.append(msg)
                    proposal_violations.append(msg)
                elif pg_num == 0:
                    msg = f"forecast_zero_gain_contradicts_pass:{fid}:{gid}"
                    contradictions.append(msg)
                    proposal_violations.append(msg)
                elif _frac_gt(pg_num, pg_den, gr["score_num"], gr["score_den"]):
                    msg = f"forecast_gain_exceeds_measured_score:{fid}:{gid}"
                    contradictions.append(msg)
                    proposal_violations.append(msg)
                elif _frac_gt(gr["score_num"], gr["score_den"], pg_num * 20, pg_den):
                    msg = f"forecast_gain_outside_measured_band:{fid}:{gid}"
                    contradictions.append(msg)
                    proposal_violations.append(msg)

    # ------------------------------------------------------------------
    # 7) Edit proposal denominator & loop-count completeness
    # ------------------------------------------------------------------
    ed_prom = ed_app = ed_rej = ed_res = ed_unk = 0
    for ed in sorted(norm_edits, key=lambda x: x["canon_id"]):
        eid = ed["edit_id"]
        ecid = ed["canon_id"]
        e_loops = ed["declared_loop_counts"] or []
        if ed["declared_status"] == "rejected":
            ed_rej += 1
            continue
        if ed["declared_status"] == "restored":
            if valid_restore_loops_by_edit.get(ecid):
                ed_res += 1
            else:
                ed_unk += 1
                partial_reasons.append(f"edit_restored_without_proof:{eid}")
            continue
        if not e_loops or ed["edit_kind_unknown"] or ed["edit_digest"] is None or ed["model_digest"] is None:
            ed_unk += 1
            continue
        # Check loop-count binding: k=1 evidence never claims k=2+
        missing_loops: list[int] = []
        for k in e_loops:
            if k not in valid_grade_loops_by_edit.get(ecid, set()):
                missing_loops.append(k)
                loop_violations.append(f"missing_grade_for_loop_count:{eid}:k={k}")
            if not _REQUIRED_CONTROL_KINDS.issubset(valid_ctl_kinds_by_edit_loop.get((ecid, k), set())):
                missing_loops.append(k)
                loop_violations.append(f"missing_control_for_loop_count:{eid}:k={k}")
            if k not in valid_restore_loops_by_edit.get(ecid, set()):
                missing_loops.append(k)
                loop_violations.append(f"missing_restore_for_loop_count:{eid}:k={k}")
        has_valid_fc = bool(fcs_by_edit.get(ecid))
        has_leaked = bool(ed["in_training_sealed_canon"]) or bool(leaked_item_canons)
        has_edit_block = (
            has_leaked
            or not has_valid_fc
            or any(
                v.endswith(f":{eid}") or f":{eid}:" in v
                for v in proposal_violations + sealed_violations + control_violations + restore_violations
            )
        )
        if missing_loops:
            if valid_grade_loops_by_edit.get(ecid) and not valid_restore_loops_by_edit.get(ecid):
                ed_app += 1
                partial_reasons.append(f"edit_restore_unproven:{eid}")
            else:
                ed_unk += 1
        elif has_edit_block:
            ed_unk += 1
        elif grade_pass_by_edit.get(ecid) is True:
            ed_prom += 1
        else:
            ed_unk += 1

    proposal_denominator = {
        "edits_total": len(norm_edits),
        "promoted": ed_prom,
        "applied_pending": ed_app,
        "rejected": ed_rej,
        "restored": ed_res,
        "unknown": ed_unk,
        "reconciled": (ed_prom + ed_app + ed_rej + ed_res + ed_unk) == len(norm_edits),
    }

    # Check supplied inventory claims vs derived counts
    if inv_dict is not None:
        if inv_dict["claimed_edits_count"] is not None and inv_dict["claimed_edits_count"] != len(norm_edits):
            contradictions.append("claimed_edits_count_mismatch_derived")
        if inv_dict["claimed_promoted_count"] is not None and inv_dict["claimed_promoted_count"] != ed_prom:
            contradictions.append("claimed_promoted_count_mismatch_derived")
        if inv_dict["claimed_sealed_graded_count"] is not None and inv_dict["claimed_sealed_graded_count"] != si_comm_graded:
            contradictions.append("claimed_sealed_graded_count_mismatch_derived")
        if inv_dict["claimed_controls_failed_count"] is not None and inv_dict["claimed_controls_failed_count"] != (ctl_rand_fail + ctl_unrel_fail):
            contradictions.append("claimed_controls_failed_count_mismatch_derived")
        if inv_dict["claimed_restores_proven_count"] is not None and inv_dict["claimed_restores_proven_count"] != rs_proven:
            contradictions.append("claimed_restores_proven_count_mismatch_derived")
        if inv_dict["claimed_gate_promoted"] is True and (
            ed_prom < 1
            or ed_app > 0
            or ed_unk > 0
            or si_leaked > 0
            or si_custody_gap > 0
            or si_ungraded > 0
            or si_unk > 0
            or ctl_passed > 0
            or ctl_wrong_reason > 0
            or missing_control_kinds > 0
            or rs_unproven > 0
            or rs_mismatch > 0
            or rs_cross > 0
            or rs_degen_qe > 0
            or rs_unk > 0
            or self_grade_count > 0
        ):
            contradictions.append("claimed_gate_promoted_contradicts_shape")
        elif inv_dict["claimed_gate_promoted"] is False:
            if whole_scope_claimed or _is_favourable_label(safe_lbl):
                contradictions.append("claimed_gate_promoted_false_contradicts_claim")
            else:
                partial_reasons.append("inventory_claimed_gate_promoted_false")

    # Secret/path redaction alone never passes
    if redactions:
        binding_violations.append("secret_or_identifier_redacted_in_input")

    # Deduplicate deterministically
    proposal_violations = sorted(set(proposal_violations))
    sealed_violations = sorted(set(sealed_violations))
    control_violations = sorted(set(control_violations))
    restore_violations = sorted(set(restore_violations))
    loop_violations = sorted(set(loop_violations))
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

    # Favourable label against non-promoted shape demotes verdict
    if _is_favourable_label(safe_lbl):
        if (
            proposal_violations
            or sealed_violations
            or control_violations
            or restore_violations
            or binding_violations
            or contradictions
            or stale_records
            or inventory_weakening
        ):
            contradictions = sorted(set(contradictions + ["favourable_label_contradicts_violations"]))
        elif (
            unknown_reasons
            or partial_reasons
            or loop_violations
            or ghost_records
            or unknown_kinds
            or out_of_inventory_items
            or duplicate_items
            or ed_prom < 1
            or ed_app > 0
            or ed_unk > 0
            or si_comm_graded < 1
            or si_leaked > 0
            or si_custody_gap > 0
            or si_ungraded > 0
            or si_unk > 0
            or ctl_passed > 0
            or ctl_wrong_reason > 0
            or missing_control_kinds > 0
            or ctl_unk > 0
            or rs_proven < 1
            or rs_unproven > 0
            or rs_mismatch > 0
            or rs_cross > 0
            or rs_degen_qe > 0
            or rs_unk > 0
        ):
            unknown_reasons = sorted(set(unknown_reasons + ["favourable_label_with_non_promoted_state"]))

    has_block = bool(
        proposal_violations
        or sealed_violations
        or control_violations
        or restore_violations
        or binding_violations
        or contradictions
        or stale_records
        or inventory_weakening
        or self_grade_count > 0
        or si_leaked > 0
        or ctl_passed > 0
        or rs_mismatch > 0
        or rs_cross > 0
    )
    has_unknown = bool(
        unknown_reasons
        or loop_violations
        or ghost_records
        or unknown_kinds
        or out_of_inventory_items
        or duplicate_items
        or len(norm_edits) == 0
        or len(norm_sis) == 0
        or ed_unk > 0
        or si_custody_gap > 0
        or si_ungraded > 0
        or si_unk > 0
        or ctl_wrong_reason > 0
        or missing_control_kinds > 0
        or ctl_unk > 0
        or rs_degen_qe > 0
        or rs_unk > 0
        or rs_proven < 1
        or ed_prom < 1
        or not proposal_denominator["reconciled"]
        or not sealed_denominator["reconciled"]
        or not control_denominator["reconciled"]
        or not restore_denominator["reconciled"]
    )
    has_partial = bool(partial_reasons or ed_app > 0 or rs_unproven > 0)

    reasons = sorted(
        set(
            proposal_violations
            + sealed_violations
            + control_violations
            + restore_violations
            + loop_violations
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
    elif has_partial and not (
        si_custody_gap > 0
        or si_ungraded > 0
        or si_unk > 0
        or missing_control_kinds > 0
        or ctl_wrong_reason > 0
        or ctl_unk > 0
        or len(norm_edits) == 0
        or len(norm_sis) == 0
        or out_of_inventory_items
        or duplicate_items
        or ghost_records
        or unknown_kinds
        or rs_degen_qe > 0
        or rs_unk > 0
        or any(r.startswith("missing_inventory") or r.startswith("missing_declared_loop") for r in reasons)
    ):
        verdict = VERDICT_PARTIAL
        phase = "partial"
    elif has_unknown:
        verdict = VERDICT_UNKNOWN
        phase = "unknown"
    elif has_partial:
        verdict = VERDICT_PARTIAL
        phase = "partial"
    else:
        verdict = VERDICT_PROMOTED
        phase = "reconciled"

    counts = {
        "edits_total": len(norm_edits),
        "edits_promoted": ed_prom,
        "edits_applied_pending": ed_app,
        "edits_rejected": ed_rej,
        "edits_restored": ed_res,
        "edits_unknown": ed_unk,
        "sealed_items_total": len(norm_sis),
        "sealed_committed_and_graded": si_comm_graded,
        "sealed_leaked": si_leaked,
        "sealed_custody_gap": si_custody_gap,
        "sealed_ungraded": si_ungraded,
        "sealed_unknown": si_unk,
        "self_grade_rejected": self_grade_count,
        "controls_total": ctl_total,
        "controls_random_failed": ctl_rand_fail,
        "controls_unrelated_failed": ctl_unrel_fail,
        "controls_passed": ctl_passed,
        "controls_wrong_reason": ctl_wrong_reason,
        "controls_missing_slots": missing_control_kinds,
        "controls_unknown": ctl_unk,
        "restores_total": len(norm_rest),
        "restores_proven_exact": rs_proven,
        "restores_unproven": rs_unproven,
        "restores_mismatched": rs_mismatch,
        "restores_cross_edit": rs_cross,
        "restores_degenerate_quant_error": rs_degen_qe,
        "restores_unknown": rs_unk,
        "proposal_violations_count": len(proposal_violations),
        "sealed_violations_count": len(sealed_violations),
        "control_violations_count": len(control_violations),
        "restore_violations_count": len(restore_violations),
        "loop_violations_count": len(loop_violations),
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
        "gate_run_id": run_id,
        "run_digest": eff_run_dig,
        "model_id": eff_model_id,
        "model_digest": eff_model_dig,
        "committed_test_set_digest": eff_ts_dig,
        "gate_phase": phase,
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
            "pass_threshold_num": pt_num,
            "pass_threshold_den": pt_den,
            "max_quant_error_num": mq_num,
            "max_quant_error_den": mq_den,
            "max_record_age_seconds": max_age_sec,
        },
        "proposal_denominator": proposal_denominator,
        "sealed_denominator": sealed_denominator,
        "control_denominator": control_denominator,
        "restore_denominator": restore_denominator,
        "quant_error_reports": quant_error_reports,
        "counts": counts,
        "proposal_violations": proposal_violations,
        "sealed_violations": sealed_violations,
        "control_violations": control_violations,
        "restore_violations": restore_violations,
        "loop_violations": loop_violations,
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
        "edits_total",
        "edits_promoted",
        "edits_applied_pending",
        "edits_rejected",
        "edits_restored",
        "edits_unknown",
        "sealed_items_total",
        "sealed_committed_and_graded",
        "sealed_leaked",
        "sealed_custody_gap",
        "sealed_ungraded",
        "sealed_unknown",
        "self_grade_rejected",
        "controls_total",
        "controls_random_failed",
        "controls_unrelated_failed",
        "controls_passed",
        "controls_wrong_reason",
        "controls_missing_slots",
        "controls_unknown",
        "restores_total",
        "restores_proven_exact",
        "restores_unproven",
        "restores_mismatched",
        "restores_cross_edit",
        "restores_degenerate_quant_error",
        "restores_unknown",
        "proposal_violations_count",
        "sealed_violations_count",
        "control_violations_count",
        "restore_violations_count",
        "loop_violations_count",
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
        section="proposal_denominator",
        total_key="edits_total",
        component_keys=("promoted", "applied_pending", "rejected", "restored", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("applied_pending", "unknown"),
    ),
    DenominatorSpec(
        section="sealed_denominator",
        total_key="sealed_items_total",
        component_keys=("committed_and_graded", "leaked", "custody_gap", "ungraded", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("leaked", "custody_gap", "ungraded", "unknown"),
    ),
    DenominatorSpec(
        section="control_denominator",
        total_key="controls_total",
        component_keys=("random_failed_as_expected", "unrelated_failed_as_expected", "passed_control", "wrong_reason", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("passed_control", "wrong_reason", "unknown"),
    ),
    DenominatorSpec(
        section="restore_denominator",
        total_key="restores_total",
        component_keys=("proven_exact", "unproven", "mismatched", "cross_edit", "degenerate_quant_error", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unproven", "mismatched", "cross_edit", "degenerate_quant_error", "unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("edits_total", "proposal_denominator", "edits_total"),
    ("edits_promoted", "proposal_denominator", "promoted"),
    ("edits_applied_pending", "proposal_denominator", "applied_pending"),
    ("edits_rejected", "proposal_denominator", "rejected"),
    ("edits_restored", "proposal_denominator", "restored"),
    ("edits_unknown", "proposal_denominator", "unknown"),
    ("sealed_items_total", "sealed_denominator", "sealed_items_total"),
    ("sealed_committed_and_graded", "sealed_denominator", "committed_and_graded"),
    ("sealed_leaked", "sealed_denominator", "leaked"),
    ("sealed_custody_gap", "sealed_denominator", "custody_gap"),
    ("sealed_ungraded", "sealed_denominator", "ungraded"),
    ("sealed_unknown", "sealed_denominator", "unknown"),
    ("self_grade_rejected", "sealed_denominator", "self_grade_rejected"),
    ("controls_total", "control_denominator", "controls_total"),
    ("controls_random_failed", "control_denominator", "random_failed_as_expected"),
    ("controls_unrelated_failed", "control_denominator", "unrelated_failed_as_expected"),
    ("controls_passed", "control_denominator", "passed_control"),
    ("controls_wrong_reason", "control_denominator", "wrong_reason"),
    ("controls_missing_slots", "control_denominator", "missing_control_slots"),
    ("controls_unknown", "control_denominator", "unknown"),
    ("restores_total", "restore_denominator", "restores_total"),
    ("restores_proven_exact", "restore_denominator", "proven_exact"),
    ("restores_unproven", "restore_denominator", "unproven"),
    ("restores_mismatched", "restore_denominator", "mismatched"),
    ("restores_cross_edit", "restore_denominator", "cross_edit"),
    ("restores_degenerate_quant_error", "restore_denominator", "degenerate_quant_error"),
    ("restores_unknown", "restore_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("proposal_violations_count", "proposal_violations"),
    ("sealed_violations_count", "sealed_violations"),
    ("control_violations_count", "control_violations"),
    ("restore_violations_count", "restore_violations"),
    ("loop_violations_count", "loop_violations"),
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
        raise SealedModelEditGateFailure("type_error", "report must be a mapping")
    if report.get("schema") != REPORT_SCHEMA:
        raise SealedModelEditGateFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise SealedModelEditGateFailure("verdict_contradiction", "report.absence_claimable must be False")
    rep_seal = _check_seal(report, "report_seal", compute_report_seal, "report")

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=ALLOWED_VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="gate_phase",
            allowed_phases=ALLOWED_PHASES,
            allowed_complete_phases_by_verdict=COMPLETE_PHASES_BY_VERDICT,
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset(
                {
                    "edits_total",
                    "edits_promoted",
                    "sealed_items_total",
                    "sealed_committed_and_graded",
                    "controls_total",
                    "controls_random_failed",
                    "controls_unrelated_failed",
                    "restores_total",
                    "restores_proven_exact",
                }
            ),
            zero_required_counts_when_complete=frozenset(
                {
                    "edits_applied_pending",
                    "edits_unknown",
                    "sealed_leaked",
                    "sealed_custody_gap",
                    "sealed_ungraded",
                    "sealed_unknown",
                    "self_grade_rejected",
                    "controls_passed",
                    "controls_wrong_reason",
                    "controls_missing_slots",
                    "controls_unknown",
                    "restores_unproven",
                    "restores_mismatched",
                    "restores_cross_edit",
                    "restores_degenerate_quant_error",
                    "restores_unknown",
                    "proposal_violations_count",
                    "sealed_violations_count",
                    "control_violations_count",
                    "restore_violations_count",
                    "loop_violations_count",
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
                    "proposal_violations",
                    "sealed_violations",
                    "control_violations",
                    "restore_violations",
                    "loop_violations",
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
        raise SealedModelEditGateFailure(exc.code, exc.reason) from exc

    if source is not None:
        if not isinstance(source, Mapping):
            raise SealedModelEditGateFailure("type_error", "source must be a mapping")
        rederived = evaluate_sealed_model_edit_gate(**source)
        if rederived["report_seal"] != rep_seal or rederived["verdict"] != report["verdict"]:
            raise SealedModelEditGateFailure(
                "source_rederivation_mismatch",
                "supplied report disagrees with source-rederived evaluation",
            )
        if rederived["counts"] != report["counts"]:
            raise SealedModelEditGateFailure(
                "source_rederivation_mismatch",
                "supplied counts disagree with source-rederived counts",
            )
        return {"verification_mode": "source_rederived", "report_seal": rep_seal, "verified": True}

    return {"verification_mode": "seal_only", "report_seal": rep_seal, "verified": True}


# ---------------------------------------------------------------------------
# KG Export & Wired Surface Projections
# ---------------------------------------------------------------------------


def export_smeg_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + verdict_shape_guard + optional source re-derivation before KG export."""
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["gate_run_id"]
    subj = f"urn:smeg:run:{_canon_id(run_id)}"
    c = report["counts"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "smeg:schema", "object": REPORT_SCHEMA},
        {"subject": subj, "predicate": "smeg:verdict", "object": report["verdict"]},
        {"subject": subj, "predicate": "smeg:gate_phase", "object": report["gate_phase"]},
        {"subject": subj, "predicate": "smeg:absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "smeg:verification_mode", "object": ver["verification_mode"]},
        {"subject": subj, "predicate": "smeg:report_seal", "object": ver["report_seal"]},
        {"subject": subj, "predicate": "smeg:edits_total", "object": str(c["edits_total"])},
        {"subject": subj, "predicate": "smeg:edits_promoted", "object": str(c["edits_promoted"])},
        {"subject": subj, "predicate": "smeg:sealed_committed_and_graded", "object": str(c["sealed_committed_and_graded"])},
        {"subject": subj, "predicate": "smeg:sealed_leaked", "object": str(c["sealed_leaked"])},
        {"subject": subj, "predicate": "smeg:controls_passed", "object": str(c["controls_passed"])},
        {"subject": subj, "predicate": "smeg:restores_proven_exact", "object": str(c["restores_proven_exact"])},
        {"subject": subj, "predicate": "smeg:self_grade_rejected", "object": str(c["self_grade_rejected"])},
    ]
    return {
        "schema": KG_SCHEMA,
        "gate_run_id": run_id,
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
    """Project verified sealed model-edit gate report to portal_hub surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "portal_hub",
        "gate_run_id": report["gate_run_id"],
        "verdict": report["verdict"],
        "gate_phase": report["gate_phase"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "proposal_denominator": report["proposal_denominator"],
        "sealed_denominator": report["sealed_denominator"],
        "control_denominator": report["control_denominator"],
        "restore_denominator": report["restore_denominator"],
        "quant_error_reports": report["quant_error_reports"],
        "counts": report["counts"],
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified sealed model-edit gate report to model_gateway surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    return {
        "surface": "model_gateway",
        "gate_run_id": report["gate_run_id"],
        "verdict": report["verdict"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "edits_total": c["edits_total"],
        "edits_promoted": c["edits_promoted"],
        "sealed_leaked": c["sealed_leaked"],
        "controls_passed": c["controls_passed"],
        "restores_proven_exact": c["restores_proven_exact"],
        "self_grade_rejected": c["self_grade_rejected"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project verified sealed model-edit gate report to policy_compile gate surface."""
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    policy_gate_pass = (
        report["verdict"] == VERDICT_PROMOTED
        and c["edits_promoted"] >= 1
        and c["sealed_leaked"] == 0
        and c["sealed_custody_gap"] == 0
        and c["controls_passed"] == 0
        and c["controls_missing_slots"] == 0
        and c["restores_unproven"] == 0
        and c["restores_mismatched"] == 0
        and c["restores_cross_edit"] == 0
        and c["self_grade_rejected"] == 0
    )
    return {
        "surface": "policy_compile",
        "gate_run_id": report["gate_run_id"],
        "verdict": report["verdict"],
        "verification_mode": ver["verification_mode"],
        "report_seal": ver["report_seal"],
        "absence_claimable": False,
        "policy_gate_pass": policy_gate_pass,
        "edits_promoted": c["edits_promoted"],
        "sealed_leaked": c["sealed_leaked"],
        "controls_passed": c["controls_passed"],
        "restores_proven_exact": c["restores_proven_exact"],
        "self_grade_rejected": c["self_grade_rejected"],
    }
