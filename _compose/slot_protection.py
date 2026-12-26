"""Side-request slot protection + shared-prefix batching core (Strata #3).

Concept mined from ``Niko1221/Strata`` (``strata-mining-2026-12-26.md`` #3):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no engine adopted. All slot specs, request records, initial residents,
  Patchbay graph inputs, and policies are parsed strictly as inert JSON data
  and are NEVER executed.
- Declares protected context slots with explicit ``slot_role`` (``"main"`` vs
  ``"side"``) and bounded integer ``capacity_tokens``. The primary ``main``
  slot (slot 0 analogue) protects large recent main working sets; small side
  requests (titles, summaries, triage, safety checks) are routed strictly to
  ``side`` slot(s) by shape and NEVER evict the main resident set.
- LRU slot assignment is recorded deterministically across all slots; side
  slot overflow evicts strictly within ``side`` slot(s) with an eviction
  receipt (never spilling into ``main``). Main-slot eviction occurs ONLY via
  main-tier policy (Strata #1 ``_compose.residency_planner`` decay/LRU policy
  when available, or ``lru_main_only``), triggered strictly by main-tier
  traffic and emitting a receipt recording policy, recency, hits, and decay.
- Shared-prefix batching: parallel steps sharing the same ``batch_id``,
  logical ``step``, ``prefix_id``, ``prefix_digest``, and positive
  ``shared_prefix_tokens`` (clearing ``min_shared_prefix_tokens``) pay the
  shared prefix cost ONCE; unbatched vs batched totals, savings, and exact
  per-step share are derived strictly from non-duplicate active steps (never
  double-counted, never zero-counted, never trusting caller-supplied counts).
- Shape over label: requests labelled ``side`` carrying main-sized payloads
  (``payload_tokens > side_max_payload_tokens`` or ``turn_count >
  side_max_turns``) are reclassified to ``main`` by shape; requests labelled
  ``main`` (or favourable labels) carrying side-shaped payloads are denied
  main-slot protection and routed to ``side``, with contradiction named.
- Slot occupancy/hit/miss accounting is strictly derived by replaying requests;
  every miss reads ``miss_status="unknown"`` and unresolved/lookup misses read
  ``verdict="partial"``. ``absence_claimable`` is strictly ``False`` on every
  verdict, record, slot stat, eviction receipt, batch record, and KG triple.
- Policy floors: unknown keys at every level block (including ``evict_main``,
  ``share_all``, ``ignore_slots``); ``policy=None`` applies bounded defaults
  (never weaker), and null policy fields block.
- Unkeyed SHA-256 seals (``slrq:``, ``slev:``) provide tamper-evidence against
  accidental edits and inconsistent re-seals, not keyed cryptographic
  signatures. ``verify_evaluation_receipt`` and
  ``export_slot_protection_kg_triples`` verify seals and internal invariants
  (and re-derive from source records when supplied) before accepting or
  projecting.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

try:
    from _compose import residency_planner as _strata1_rp
except ImportError:  # pragma: no cover - fallback when imported standalone
    _strata1_rp = None  # type: ignore[assignment]

POLICY_SCHEMA = "slot_protection.policy/1"
SLOT_SPEC_SCHEMA = "slot_protection.slot_spec/1"
RESIDENT_SCHEMA = "slot_protection.initial_resident/1"
REQUEST_SCHEMA = "slot_protection.request/1"
BATCH_SCHEMA = "slot_protection.batch/1"
EVICTION_SCHEMA = "slot_protection.eviction/1"
EVALUATION_SCHEMA = "slot_protection.evaluation/1"
KG_TRIPLES_SCHEMA = "slot_protection.kg_triples/1"

REQUEST_SEAL_PREFIX = "slrq:"
EVALUATION_SEAL_PREFIX = "slev:"

SLOT_ROLES: tuple[str, ...] = ("main", "side")
MAIN_CLASSES: frozenset[str] = frozenset({"main_chat", "main_work"})
SIDE_CLASSES: frozenset[str] = frozenset(
    {"side_title", "side_summary", "side_triage", "side_safety_check", "side_aux"}
)
REQUEST_CLASSES: tuple[str, ...] = (
    "main_chat",
    "main_work",
    "side_title",
    "side_summary",
    "side_triage",
    "side_safety_check",
    "side_aux",
)
ACCESS_MODES: tuple[str, ...] = ("admit_or_hit", "lookup_only")
MAIN_EVICTION_POLICIES: tuple[str, ...] = ("strata1_residency", "lru_main_only")
MISS_STATUS = "unknown"

VERDICTS: tuple[str, ...] = (
    "protected",
    "partial",
    "degraded",
    "stale",
    "incomplete",
    "unknown",
    "blocked",
)

WIRED_SURFACES: tuple[str, ...] = (
    "context_economizer",
    "patchbay_session_graph",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_model_gateway",
    "live_kv_cache_allocator",
    "live_streaming_scheduler",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "protected",
        "pinned",
        "authoritative",
        "optimal",
        "fresh",
        "current",
        "trusted",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "whole_fleet",
        "all_surfaces",
        "all_slots",
        "full",
        "fleet_wide",
    }
)

SLOT_PROTECTION_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (slrq:/slev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures.",
    "Recorded slot requests, prefix digests, and initial residents are provenance claims, not runtime KV-cache or gateway attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, slot stat, eviction receipt, batch record, and KG triple; unknown or missed slots never imply safe/absent/unrestricted.",
    "Offline/fixture scope only; live_model_gateway, live_kv_cache_allocator, and live_streaming_scheduler are de-scoped pending a live-runtime bounds decision.",
)

# Strict ASCII-safe identifier discipline blocks homoglyphs, BiDi, and zero-width chars.
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_REQ_SEAL_RX = re.compile(r"^slrq:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^slev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_SAFE_INT = 1_000_000_000
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_SLOT_CAPACITY = 10_000_000
MAX_TURN_COUNT = 100_000
MAX_SLOTS = 256
MAX_REQUESTS = 10_000
MAX_INITIAL_RESIDENT_HIT_COUNT = 64
MAX_INITIAL_RESIDENT_SEED_SCORE = 16.0

# Hard policy floors / ceilings / defaults (null policy never weaker than defaults).
SIDE_MAX_PAYLOAD_FLOOR = 1
SIDE_MAX_PAYLOAD_CEILING = 65_536
MAIN_MIN_PAYLOAD_FLOOR = 1
MAIN_MIN_PAYLOAD_CEILING = 65_536
SIDE_MAX_TURNS_FLOOR = 1
SIDE_MAX_TURNS_CEILING = 16
MAIN_DECAY_FLOOR = 0.05
MAIN_DECAY_CEILING = 0.99
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 30 * 86_400
MAX_STEP_GAP_FLOOR = 1
MAX_STEP_GAP_CEILING = 10_000
MIN_SHARED_PREFIX_FLOOR = 1
MIN_SHARED_PREFIX_CEILING = 1_000_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "side_max_payload_tokens": 2_048,
    "main_min_payload_tokens": 512,
    "side_max_turns": 2,
    "main_eviction_policy": "strata1_residency",
    "main_decay": 0.85,
    "max_record_age_seconds": 86_400,
    "max_step_gap": 10_000,
    "allow_shared_prefix_batching": True,
    "min_shared_prefix_tokens": 64,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY)
ALLOWED_SLOT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "slot_id",
        "slot_role",
        "capacity_tokens",
        "is_primary_main",
        "declared_label",
    }
)
ALLOWED_INITIAL_RESIDENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "slot_id",
        "payload_tokens",
        "last_use_step",
        "hit_count",
        "turn_count",
        "declared_class",
        "declared_label",
        "prefix_id",
        "prefix_digest",
        "shared_prefix_tokens",
    }
)
ALLOWED_REQUEST_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "request_id",
        "session_id",
        "step",
        "recorded_at_utc",
        "declared_role",
        "declared_class",
        "payload_tokens",
        "turn_count",
        "access_mode",
        "batch_id",
        "prefix_id",
        "prefix_digest",
        "shared_prefix_tokens",
        "step_content_digest",
        "declared_label",
        "source_surface",
        "fleet_id",
        "capability_id",
        "request_seal",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "case_id",
        "surface",
        "fleet_id",
        "capability_id",
        "as_of_utc",
        "policy",
        "verdict",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "slot_count",
        "main_slot_ids",
        "side_slot_ids",
        "primary_main_slot_id",
        "slots",
        "total_requests",
        "total_hits",
        "total_misses",
        "main_hits",
        "main_misses",
        "side_hits",
        "side_misses",
        "unresident_misses",
        "admit_rejected_count",
        "stale_record_count",
        "reclassified_count",
        "main_protection_denied_count",
        "oversize_side_reclassified_count",
        "miss_status",
        "main_protected",
        "main_evictions_by_side",
        "eviction_count",
        "main_eviction_count",
        "side_eviction_count",
        "evictions",
        "shared_prefix_batch_count",
        "shared_prefix_batches",
        "total_shared_prefix_saved_tokens",
        "lru_slot_assignments",
        "request_results",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class SlotProtectionFailure(ValueError):
    """Typed fail-closed exception raised on schema, policy, type, seal, or invariant abuse."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise SlotProtectionFailure("duplicate_json_key", f"Duplicate JSON key rejected: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise SlotProtectionFailure("non_finite_json", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    """Strictly parse inert JSON text rejecting duplicate keys, NaN/Infinity, and oversized payloads."""
    if not isinstance(raw_text, str):
        raise SlotProtectionFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise SlotProtectionFailure("oversized_json", f"JSON exceeds max_bytes={max_bytes}")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except SlotProtectionFailure:
        raise
    except (json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise SlotProtectionFailure("invalid_json", f"Invalid JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return type(val) is int


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if type(val) is not int:
        raise SlotProtectionFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo or val > hi:
        raise SlotProtectionFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise SlotProtectionFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_float(val: Any, field: str, *, lo: float, hi: float) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise SlotProtectionFailure("type_error", f"{field} must be finite number, got {type(val).__name__}")
    f = float(val)
    if not math.isfinite(f):
        raise SlotProtectionFailure("non_finite", f"{field} must be finite")
    if f < lo or f > hi:
        raise SlotProtectionFailure("out_of_bounds", f"{field}={f} outside [{lo}, {hi}]")
    return round(f, 6)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str):
        raise SlotProtectionFailure("type_error", f"{field} must be strict str")
    if not _SAFE_ID_RX.match(val):
        raise SlotProtectionFailure("invalid_id", f"{field} failed ASCII-safe ID check: {val!r}")
    return val


def _check_digest(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _DIGEST_RX.match(val):
        raise SlotProtectionFailure("invalid_digest", f"{field} must match sha256:<64hex>")
    return val


def _check_label_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > 128:
        raise SlotProtectionFailure("type_error", f"{field} must be non-empty str (<=128 chars) or null")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in val):
        raise SlotProtectionFailure("invalid_label", f"{field} contains control characters")
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise SlotProtectionFailure("invalid_timestamp", f"{field} must be strict UTC ISO-8601 YYYY-MM-DDTHH:MM:SSZ")
    try:
        dt = datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise SlotProtectionFailure("invalid_timestamp", f"{field} invalid calendar date/time: {val!r}") from exc
    return dt


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate slot-protection policy with strict floors; null policy returns bounded defaults."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise SlotProtectionFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise SlotProtectionFailure("unknown_key", f"Unknown policy key(s) blocked: {unknown}")

    eff = dict(DEFAULT_POLICY)
    for key, val in policy.items():
        if val is None:
            raise SlotProtectionFailure("null_policy_field", f"policy.{key} cannot be null (would weaken floor)")
        if key == "schema":
            if val != POLICY_SCHEMA:
                raise SlotProtectionFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            eff[key] = val
        elif key == "side_max_payload_tokens":
            eff[key] = _require_strict_int(
                val, "policy.side_max_payload_tokens", lo=SIDE_MAX_PAYLOAD_FLOOR, hi=SIDE_MAX_PAYLOAD_CEILING
            )
        elif key == "main_min_payload_tokens":
            eff[key] = _require_strict_int(
                val, "policy.main_min_payload_tokens", lo=MAIN_MIN_PAYLOAD_FLOOR, hi=MAIN_MIN_PAYLOAD_CEILING
            )
        elif key == "side_max_turns":
            eff[key] = _require_strict_int(
                val, "policy.side_max_turns", lo=SIDE_MAX_TURNS_FLOOR, hi=SIDE_MAX_TURNS_CEILING
            )
        elif key == "main_eviction_policy":
            if not isinstance(val, str) or val not in MAIN_EVICTION_POLICIES:
                raise SlotProtectionFailure(
                    "invalid_main_eviction_policy",
                    f"policy.main_eviction_policy must be one of {MAIN_EVICTION_POLICIES!r}",
                )
            eff[key] = val
        elif key == "main_decay":
            eff[key] = _require_strict_float(val, "policy.main_decay", lo=MAIN_DECAY_FLOOR, hi=MAIN_DECAY_CEILING)
        elif key == "max_record_age_seconds":
            eff[key] = _require_strict_int(
                val, "policy.max_record_age_seconds", lo=MAX_RECORD_AGE_FLOOR, hi=MAX_RECORD_AGE_CEILING
            )
        elif key == "max_step_gap":
            eff[key] = _require_strict_int(val, "policy.max_step_gap", lo=MAX_STEP_GAP_FLOOR, hi=MAX_STEP_GAP_CEILING)
        elif key == "allow_shared_prefix_batching":
            eff[key] = _require_strict_bool(val, "policy.allow_shared_prefix_batching")
        elif key == "min_shared_prefix_tokens":
            eff[key] = _require_strict_int(
                val, "policy.min_shared_prefix_tokens", lo=MIN_SHARED_PREFIX_FLOOR, hi=MIN_SHARED_PREFIX_CEILING
            )

    if eff["main_min_payload_tokens"] > eff["side_max_payload_tokens"]:
        raise SlotProtectionFailure(
            "contradictory_policy_bounds",
            f"main_min_payload_tokens ({eff['main_min_payload_tokens']}) cannot exceed side_max_payload_tokens ({eff['side_max_payload_tokens']})",
        )
    return eff


def compute_request_seal(record: Mapping[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "request_seal"}
    return REQUEST_SEAL_PREFIX + sha256_hex(canonical_json(body))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return EVALUATION_SEAL_PREFIX + sha256_hex(canonical_json(body))


def build_request_record(
    *,
    request_id: str,
    session_id: str,
    step: int,
    recorded_at_utc: str,
    declared_class: str,
    payload_tokens: int,
    declared_role: str | None = None,
    turn_count: int = 1,
    access_mode: str = "admit_or_hit",
    batch_id: str | None = None,
    prefix_id: str | None = None,
    prefix_digest: str | None = None,
    shared_prefix_tokens: int | None = None,
    step_content_digest: str | None = None,
    declared_label: str | None = None,
    source_surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
) -> dict[str, Any]:
    """Construct and seal (unkeyed ``slrq:``) a slot-protection request record."""
    rec: dict[str, Any] = {
        "schema": REQUEST_SCHEMA,
        "request_id": _check_clean_id(request_id, "request_id"),
        "session_id": _check_clean_id(session_id, "session_id"),
        "step": _require_strict_int(step, "step", lo=0, hi=MAX_SAFE_INT),
        "recorded_at_utc": recorded_at_utc,
        "declared_class": declared_class,
        "payload_tokens": _require_strict_int(payload_tokens, "payload_tokens", lo=1, hi=MAX_SLOT_CAPACITY),
        "turn_count": _require_strict_int(turn_count, "turn_count", lo=1, hi=MAX_TURN_COUNT),
        "access_mode": access_mode,
    }
    if declared_role is not None:
        rec["declared_role"] = declared_role
    if batch_id is not None:
        rec["batch_id"] = batch_id
    if prefix_id is not None:
        rec["prefix_id"] = prefix_id
    if prefix_digest is not None:
        rec["prefix_digest"] = prefix_digest
    if shared_prefix_tokens is not None:
        rec["shared_prefix_tokens"] = shared_prefix_tokens
    if step_content_digest is not None:
        rec["step_content_digest"] = step_content_digest
    if declared_label is not None:
        rec["declared_label"] = declared_label
    if source_surface is not None:
        rec["source_surface"] = source_surface
    if fleet_id is not None:
        rec["fleet_id"] = fleet_id
    if capability_id is not None:
        rec["capability_id"] = capability_id
    # Validate full record shape before sealing.
    _validate_request(rec, 0)
    rec["request_seal"] = compute_request_seal(rec)
    return rec


def _validate_slot(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SlotProtectionFailure("type_error", f"slots[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_SLOT_KEYS)
    if unknown:
        raise SlotProtectionFailure("unknown_key", f"Unknown key(s) in slots[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != SLOT_SPEC_SCHEMA:
        raise SlotProtectionFailure("invalid_schema", f"slots[{idx}].schema must be {SLOT_SPEC_SCHEMA!r}")
    if "slot_id" not in raw:
        raise SlotProtectionFailure("missing_field", f"slots[{idx}] missing slot_id")
    slot_id = _check_clean_id(raw["slot_id"], f"slots[{idx}].slot_id")
    if "slot_role" not in raw:
        raise SlotProtectionFailure("missing_field", f"slots[{idx}] missing slot_role")
    role = raw["slot_role"]
    if not isinstance(role, str) or role not in SLOT_ROLES:
        raise SlotProtectionFailure("invalid_slot_role", f"slots[{idx}].slot_role must be in {SLOT_ROLES!r}")
    if "capacity_tokens" not in raw:
        raise SlotProtectionFailure("missing_field", f"slots[{idx}] missing capacity_tokens")
    cap = _require_strict_int(raw["capacity_tokens"], f"slots[{idx}].capacity_tokens", lo=1, hi=MAX_SLOT_CAPACITY)
    is_primary = False
    if "is_primary_main" in raw:
        if raw["is_primary_main"] is None:
            raise SlotProtectionFailure("type_error", f"slots[{idx}].is_primary_main cannot be null")
        is_primary = _require_strict_bool(raw["is_primary_main"], f"slots[{idx}].is_primary_main")
    if is_primary and role != "main":
        raise SlotProtectionFailure(
            "side_slot_cannot_be_primary_main",
            f"slots[{idx}] ({slot_id!r}) has slot_role='side' and is_primary_main=True",
        )
    label = _check_label_opt(raw.get("declared_label"), f"slots[{idx}].declared_label")
    return {
        "schema": SLOT_SPEC_SCHEMA,
        "slot_id": slot_id,
        "slot_role": role,
        "capacity_tokens": cap,
        "is_primary_main": is_primary,
        "declared_label": label,
    }


def _validate_initial_resident(raw: Any, idx: int, slots_by_id: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SlotProtectionFailure("type_error", f"initial_residents[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_INITIAL_RESIDENT_KEYS)
    if unknown:
        raise SlotProtectionFailure("unknown_key", f"Unknown key(s) in initial_residents[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != RESIDENT_SCHEMA:
        raise SlotProtectionFailure("invalid_schema", f"initial_residents[{idx}].schema must be {RESIDENT_SCHEMA!r}")
    for req_k in ("session_id", "slot_id", "payload_tokens", "last_use_step"):
        if req_k not in raw:
            raise SlotProtectionFailure("missing_field", f"initial_residents[{idx}] missing {req_k}")
    session_id = _check_clean_id(raw["session_id"], f"initial_residents[{idx}].session_id")
    slot_id = _check_clean_id(raw["slot_id"], f"initial_residents[{idx}].slot_id")
    if slot_id not in slots_by_id:
        raise SlotProtectionFailure("unknown_slot_id", f"initial_residents[{idx}] references unknown slot_id {slot_id!r}")
    payload_tokens = _require_strict_int(
        raw["payload_tokens"], f"initial_residents[{idx}].payload_tokens", lo=1, hi=MAX_SLOT_CAPACITY
    )
    last_use_step = _require_strict_int(
        raw["last_use_step"], f"initial_residents[{idx}].last_use_step", lo=0, hi=MAX_SAFE_INT
    )
    hit_count = 1
    if "hit_count" in raw:
        if raw["hit_count"] is None:
            raise SlotProtectionFailure("type_error", f"initial_residents[{idx}].hit_count cannot be null")
        hit_count = _require_strict_int(raw["hit_count"], f"initial_residents[{idx}].hit_count", lo=1, hi=MAX_SAFE_INT)
        if hit_count > MAX_INITIAL_RESIDENT_HIT_COUNT:
            raise SlotProtectionFailure(
                "implausible_resident_hit_count",
                f"initial_residents[{idx}].hit_count={hit_count} exceeds MAX_INITIAL_RESIDENT_HIT_COUNT={MAX_INITIAL_RESIDENT_HIT_COUNT}",
            )
    turn_count = 1
    if "turn_count" in raw:
        if raw["turn_count"] is None:
            raise SlotProtectionFailure("type_error", f"initial_residents[{idx}].turn_count cannot be null")
        turn_count = _require_strict_int(
            raw["turn_count"], f"initial_residents[{idx}].turn_count", lo=1, hi=MAX_TURN_COUNT
        )
    declared_class = raw.get("declared_class", "main_chat" if slots_by_id[slot_id]["slot_role"] == "main" else "side_aux")
    if not isinstance(declared_class, str) or declared_class not in REQUEST_CLASSES:
        raise SlotProtectionFailure(
            "invalid_request_class", f"initial_residents[{idx}].declared_class must be in {REQUEST_CLASSES!r}"
        )
    label = _check_label_opt(raw.get("declared_label"), f"initial_residents[{idx}].declared_label")
    prefix_id = _check_clean_id(raw["prefix_id"], f"initial_residents[{idx}].prefix_id") if raw.get("prefix_id") is not None else None
    prefix_digest = _check_digest(raw["prefix_digest"], f"initial_residents[{idx}].prefix_digest") if raw.get("prefix_digest") is not None else None
    shared_prefix_tokens = None
    if raw.get("shared_prefix_tokens") is not None:
        shared_prefix_tokens = _require_strict_int(
            raw["shared_prefix_tokens"],
            f"initial_residents[{idx}].shared_prefix_tokens",
            lo=1,
            hi=payload_tokens,
        )
    if (prefix_id is not None) or (prefix_digest is not None) or (shared_prefix_tokens is not None):
        if not (prefix_id is not None and prefix_digest is not None and shared_prefix_tokens is not None):
            raise SlotProtectionFailure(
                "incomplete_prefix_declaration",
                f"initial_residents[{idx}] prefix_id, prefix_digest, and shared_prefix_tokens must all be set together",
            )
    return {
        "schema": RESIDENT_SCHEMA,
        "session_id": session_id,
        "slot_id": slot_id,
        "payload_tokens": payload_tokens,
        "last_use_step": last_use_step,
        "hit_count": hit_count,
        "turn_count": turn_count,
        "declared_class": declared_class,
        "declared_label": label,
        "prefix_id": prefix_id,
        "prefix_digest": prefix_digest,
        "shared_prefix_tokens": shared_prefix_tokens,
    }


def _validate_request(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise SlotProtectionFailure("type_error", f"requests[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_REQUEST_KEYS)
    if unknown:
        raise SlotProtectionFailure("unknown_key", f"Unknown key(s) in requests[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != REQUEST_SCHEMA:
        raise SlotProtectionFailure("invalid_schema", f"requests[{idx}].schema must be {REQUEST_SCHEMA!r}")

    for req_k in ("request_id", "session_id", "step", "recorded_at_utc", "declared_class", "payload_tokens"):
        if req_k not in raw:
            raise SlotProtectionFailure("missing_field", f"requests[{idx}] missing {req_k}")

    request_id = _check_clean_id(raw["request_id"], f"requests[{idx}].request_id")
    session_id = _check_clean_id(raw["session_id"], f"requests[{idx}].session_id")
    step = _require_strict_int(raw["step"], f"requests[{idx}].step", lo=0, hi=MAX_SAFE_INT)
    recorded_dt = parse_iso_utc(raw["recorded_at_utc"], f"requests[{idx}].recorded_at_utc")
    declared_class = raw["declared_class"]
    if not isinstance(declared_class, str) or declared_class not in REQUEST_CLASSES:
        raise SlotProtectionFailure(
            "invalid_request_class", f"requests[{idx}].declared_class must be in {REQUEST_CLASSES!r}"
        )
    payload_tokens = _require_strict_int(
        raw["payload_tokens"], f"requests[{idx}].payload_tokens", lo=1, hi=MAX_SLOT_CAPACITY
    )

    if "declared_role" in raw and raw["declared_role"] is not None:
        declared_role = raw["declared_role"]
        if not isinstance(declared_role, str) or declared_role not in SLOT_ROLES:
            raise SlotProtectionFailure(
                "invalid_slot_role", f"requests[{idx}].declared_role must be in {SLOT_ROLES!r}"
            )
    else:
        declared_role = "main" if declared_class in MAIN_CLASSES else "side"

    turn_count = 1
    if "turn_count" in raw:
        if raw["turn_count"] is None:
            raise SlotProtectionFailure("type_error", f"requests[{idx}].turn_count cannot be null")
        turn_count = _require_strict_int(raw["turn_count"], f"requests[{idx}].turn_count", lo=1, hi=MAX_TURN_COUNT)

    access_mode = "admit_or_hit"
    if "access_mode" in raw:
        if not isinstance(raw["access_mode"], str) or raw["access_mode"] not in ACCESS_MODES:
            raise SlotProtectionFailure("invalid_access_mode", f"requests[{idx}].access_mode must be in {ACCESS_MODES!r}")
        access_mode = raw["access_mode"]

    batch_id = _check_clean_id(raw["batch_id"], f"requests[{idx}].batch_id") if raw.get("batch_id") is not None else None
    prefix_id = _check_clean_id(raw["prefix_id"], f"requests[{idx}].prefix_id") if raw.get("prefix_id") is not None else None
    prefix_digest = (
        _check_digest(raw["prefix_digest"], f"requests[{idx}].prefix_digest")
        if raw.get("prefix_digest") is not None
        else None
    )
    shared_prefix_tokens: int | None = None
    if "shared_prefix_tokens" in raw and raw["shared_prefix_tokens"] is not None:
        shared_prefix_tokens = _require_strict_int(
            raw["shared_prefix_tokens"],
            f"requests[{idx}].shared_prefix_tokens",
            lo=1,
            hi=payload_tokens,
        )
    if (prefix_id is not None) or (prefix_digest is not None) or (shared_prefix_tokens is not None):
        if not (prefix_id is not None and prefix_digest is not None and shared_prefix_tokens is not None):
            raise SlotProtectionFailure(
                "incomplete_prefix_declaration",
                f"requests[{idx}] prefix_id, prefix_digest, and shared_prefix_tokens must all be set together",
            )
    if batch_id is not None and prefix_id is None:
        raise SlotProtectionFailure(
            "batch_missing_prefix",
            f"requests[{idx}] specifies batch_id={batch_id!r} without shared prefix declaration",
        )

    step_content_digest = (
        _check_digest(raw["step_content_digest"], f"requests[{idx}].step_content_digest")
        if raw.get("step_content_digest") is not None
        else None
    )
    declared_label = _check_label_opt(raw.get("declared_label"), f"requests[{idx}].declared_label")

    source_surface = None
    if "source_surface" in raw and raw["source_surface"] is not None:
        ss = raw["source_surface"]
        if not isinstance(ss, str) or ss not in VALID_SURFACES:
            raise SlotProtectionFailure("invalid_surface", f"requests[{idx}].source_surface must be in {VALID_SURFACES!r}")
        source_surface = ss
    req_fleet_id = _check_clean_id(raw["fleet_id"], f"requests[{idx}].fleet_id") if raw.get("fleet_id") is not None else None
    req_cap_id = (
        _check_clean_id(raw["capability_id"], f"requests[{idx}].capability_id")
        if raw.get("capability_id") is not None
        else None
    )

    req_seal = raw.get("request_seal")
    if req_seal is not None:
        if not isinstance(req_seal, str) or not _REQ_SEAL_RX.match(req_seal):
            raise SlotProtectionFailure("invalid_request_seal", f"requests[{idx}].request_seal malformed")
        if compute_request_seal(raw) != req_seal:
            raise SlotProtectionFailure(
                "forged_request_seal",
                f"requests[{idx}] ({request_id!r}) request_seal mismatch against canonical body",
            )

    return {
        "schema": REQUEST_SCHEMA,
        "request_id": request_id,
        "session_id": session_id,
        "step": step,
        "recorded_at_utc": raw["recorded_at_utc"],
        "_recorded_dt": recorded_dt,
        "declared_role": declared_role,
        "declared_class": declared_class,
        "payload_tokens": payload_tokens,
        "turn_count": turn_count,
        "access_mode": access_mode,
        "batch_id": batch_id,
        "prefix_id": prefix_id,
        "prefix_digest": prefix_digest,
        "shared_prefix_tokens": shared_prefix_tokens,
        "unique_tokens": (payload_tokens - shared_prefix_tokens) if shared_prefix_tokens is not None else payload_tokens,
        "step_content_digest": step_content_digest,
        "declared_label": declared_label,
        "source_surface": source_surface,
        "fleet_id": req_fleet_id,
        "capability_id": req_cap_id,
        "request_seal": req_seal,
    }


def _classify_request_by_shape(
    req: Mapping[str, Any],
    policy: Mapping[str, Any],
) -> tuple[str, bool, bool, bool, list[str]]:
    """Derive effective slot role strictly from shape over declared role/label.

    Returns ``(effective_role, reclassified, main_protection_denied, oversize_side, contradictions)``.
    """
    payload = req["payload_tokens"]
    turns = req["turn_count"]
    d_role = req["declared_role"]
    d_class = req["declared_class"]
    d_label = req["declared_label"]
    side_max = policy["side_max_payload_tokens"]
    main_min = policy["main_min_payload_tokens"]
    side_max_turns = policy["side_max_turns"]

    contradictions: list[str] = []
    reclassified = False
    main_protection_denied = False
    oversize_side = False

    # Shape rule 1: Oversize payload (> side_max_payload_tokens) or multi-turn (> side_max_turns) is MAIN by shape.
    is_main_sized_shape = (payload > side_max) or (turns > side_max_turns)
    # Shape rule 2: Small single/few-turn payload (< main_min_payload_tokens and <= side_max_turns)
    # OR side-class task within side payload bounds is SIDE by shape.
    is_side_shaped = (
        (not is_main_sized_shape)
        and ((d_class in SIDE_CLASSES) or (payload < main_min))
    )

    if is_main_sized_shape:
        effective_role = "main"
        if d_role == "side" or d_class in SIDE_CLASSES or (d_label is not None and d_label.lower() == "side"):
            reclassified = True
            oversize_side = True
            contradictions.append(
                f"request:{req['request_id']}:side_label_contradicts_main_shape:payload={payload}:turns={turns}"
            )
    elif is_side_shaped:
        effective_role = "side"
        if d_role == "main" or (d_label is not None and d_label.lower() in {"main", "protected", "pinned"}):
            reclassified = True
            main_protection_denied = True
            contradictions.append(
                f"request:{req['request_id']}:main_label_contradicts_side_shape:class={d_class}:payload={payload}"
            )
    else:
        # Middle band (main_min <= payload <= side_max, turns <= side_max_turns, main class):
        # Class + shape agree on main; if declared_role="side" on main_work/main_chat in this band, route by declared_role.
        effective_role = d_role

    return effective_role, reclassified, main_protection_denied, oversize_side, contradictions


def _select_main_victim_order_strata1(
    residents: Mapping[str, dict[str, Any]],
    *,
    slot_capacity: int,
    decay: float,
    current_step: int,
    as_of_utc: str,
    surface: str,
    fleet_id: str,
    slot_id: str,
) -> tuple[list[str], bool, str | None]:
    """Rank main-slot residents coldest-first using Strata #1 residency_planner when available."""
    if not residents:
        return [], False, None

    # Compute exact Strata #1 decay score at current_step for every resident.
    scored: list[tuple[float, int, int, str]] = []
    for sid, r in residents.items():
        delta = max(0, current_step - r["last_use_step"])
        eff_score = r["decay_score"] * (decay ** min(delta, 10_000))
        scored.append((round(eff_score, 9), r["last_use_step"], r["hit_count"], sid))
    scored.sort(key=lambda t: (t[0], t[1], t[2], t[3]))
    order = [t[3] for t in scored]

    plan_seal: str | None = None
    applied = False
    if _strata1_rp is not None:
        # Invoke Strata #1 residency_planner on a deterministic snapshot of the slot's residents
        # to bind the main-tier policy decision to a verified rspl: plan seal.
        items = [
            {
                "schema": _strata1_rp.ITEM_SCHEMA,
                "item_id": sid,
                "declared_tier": "hot",
                "size": min(r["occupied_tokens"], slot_capacity),
                "pinned": False,
                "source_surface": surface if surface in _strata1_rp.VALID_SURFACES else "generic_fixture",
            }
            for sid, r in sorted(residents.items())
        ]
        # Replay ordered recency events with contiguous relative steps (0..N-1) so Strata #1 decay aligns.
        ordered_by_recency = sorted(residents.items(), key=lambda kv: (kv[1]["last_use_step"], kv[0]))
        events = [
            {"schema": _strata1_rp.EVENT_SCHEMA, "step": idx, "item_id": sid}
            for idx, (sid, _) in enumerate(ordered_by_recency)
        ]
        total_used = sum(it["size"] for it in items)
        plan = _strata1_rp.plan_residency(
            case_id=f"strata1-main-evict-{slot_id}",
            surface=surface if surface in _strata1_rp.VALID_SURFACES else "generic_fixture",
            fleet_id=fleet_id,
            as_of_utc=as_of_utc,
            tier_budgets={
                "hot": max(slot_capacity, total_used),
                "warm": max(slot_capacity, total_used),
                "cold": max(slot_capacity, total_used),
            },
            items=items,
            access_events=events,
            policy={
                "schema": _strata1_rp.POLICY_SCHEMA,
                "adaptation_mode": "off",
                "decay": decay,
                "max_pinned_share": 0.0,
            },
        )
        plan_seal = str(plan["plan_seal"])
        applied = True

    return order, applied, plan_seal


def _build_empty_or_incomplete_report(
    *,
    case_id: str,
    surface: str,
    fleet_id: str,
    capability_id: str | None,
    as_of_utc: str | None,
    policy: dict[str, Any],
    verdict: str,
    reasons: list[str],
    contradictions: list[str],
    declared_label: str | None,
    declared_scope: str | None,
    slots: list[dict[str, Any]],
) -> dict[str, Any]:
    label_contradicts = bool(contradictions)
    if declared_label is not None and declared_label.lower() in FAVOURABLE_LABELS:
        label_contradicts = True
        contradictions.append(f"case:{case_id}:favourable_label_{declared_label}_contradicts_{verdict}")
    if declared_scope is not None and declared_scope.lower() in FLEET_WHOLE_SCOPES:
        label_contradicts = True
        contradictions.append("subset_presented_as_fleet_whole")

    main_ids = [s["slot_id"] for s in slots if s["slot_role"] == "main"]
    side_ids = [s["slot_id"] for s in slots if s["slot_role"] == "side"]
    primary_main = next((s["slot_id"] for s in slots if s["is_primary_main"]), main_ids[0] if main_ids else None)
    slot_stats = {
        s["slot_id"]: {
            "slot_id": s["slot_id"],
            "slot_role": s["slot_role"],
            "is_primary_main": s["slot_id"] == primary_main,
            "capacity_tokens": s["capacity_tokens"],
            "used_tokens": 0,
            "free_tokens": s["capacity_tokens"],
            "resident_count": 0,
            "residents": [],
            "mounted_prefixes": [],
            "hits": 0,
            "misses": 0,
            "miss_status": None,
            "evictions": 0,
            "last_use_step": None,
            "absence_claimable": False,
        }
        for s in slots
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "case_id": case_id,
        "surface": surface,
        "fleet_id": fleet_id,
        "capability_id": capability_id,
        "as_of_utc": as_of_utc,
        "policy": policy,
        "verdict": verdict,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": label_contradicts,
        "declared_label": declared_label,
        "declared_scope": declared_scope,
        "fleet_wide_verified": False,
        "slot_count": len(slots),
        "main_slot_ids": main_ids,
        "side_slot_ids": side_ids,
        "primary_main_slot_id": primary_main,
        "slots": slot_stats,
        "total_requests": 0,
        "total_hits": 0,
        "total_misses": 0,
        "main_hits": 0,
        "main_misses": 0,
        "side_hits": 0,
        "side_misses": 0,
        "unresident_misses": 0,
        "admit_rejected_count": 0,
        "stale_record_count": 0,
        "reclassified_count": 0,
        "main_protection_denied_count": 0,
        "oversize_side_reclassified_count": 0,
        "miss_status": MISS_STATUS,
        "main_protected": False,
        "main_evictions_by_side": 0,
        "eviction_count": 0,
        "main_eviction_count": 0,
        "side_eviction_count": 0,
        "evictions": [],
        "shared_prefix_batch_count": 0,
        "shared_prefix_batches": [],
        "total_shared_prefix_saved_tokens": 0,
        "lru_slot_assignments": [],
        "request_results": [],
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SLOT_PROTECTION_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def evaluate_slot_protection(
    *,
    case_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-default",
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    slots: Sequence[Mapping[str, Any]] | None = None,
    requests: Sequence[Mapping[str, Any]] | None = None,
    initial_residents: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate side-request slot protection, LRU assignment, and shared-prefix batching.

    Missing/empty/null top-level collections return honest ``unknown``/``incomplete``
    verdicts with ``absence_claimable=False``. Type coercion, unknown keys, policy
    flips, duplicate slot/request IDs, forged seals, and cross-surface/capability
    replays raise ``SlotProtectionFailure`` fail-closed.
    """
    eff_policy = validate_policy(policy)
    eff_label = _check_label_opt(declared_label, "declared_label")
    eff_scope = _check_label_opt(declared_scope, "declared_scope")
    eff_cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None

    if surface is None:
        eff_surface = "unknown"
    elif not isinstance(surface, str) or surface not in VALID_SURFACES:
        raise SlotProtectionFailure("invalid_surface", f"surface must be one of {VALID_SURFACES!r}")
    else:
        eff_surface = surface

    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else "unknown"
    eff_case = _check_clean_id(case_id, "case_id") if case_id is not None else "unnamed-case"
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    reasons: list[str] = []
    contradictions: list[str] = []

    if eff_surface == "unknown":
        reasons.append("missing_surface")
    if eff_fleet == "unknown":
        reasons.append("missing_fleet_id")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")

    # 1. Validate slots strictly before any early return.
    if slots is None:
        slots_list: list[dict[str, Any]] = []
        reasons.append("missing_slots")
    elif not isinstance(slots, Sequence) or isinstance(slots, (str, bytes)):
        raise SlotProtectionFailure("type_error", "slots must be a list or null")
    else:
        if len(slots) > MAX_SLOTS:
            raise SlotProtectionFailure("out_of_bounds", f"slots count exceeds MAX_SLOTS={MAX_SLOTS}")
        slots_list = [_validate_slot(s, idx) for idx, s in enumerate(slots)]
        if not slots_list:
            reasons.append("empty_slots")

    # Reject duplicate slot_ids and >1 primary main slot.
    slots_by_id: dict[str, dict[str, Any]] = {}
    primary_count = 0
    for s in slots_list:
        sid = s["slot_id"]
        if sid in slots_by_id:
            raise SlotProtectionFailure("duplicate_slot_id", f"Duplicate slot_id: {sid!r}")
        slots_by_id[sid] = s
        if s["is_primary_main"]:
            primary_count += 1
    if primary_count > 1:
        raise SlotProtectionFailure("multiple_primary_main_slots", "At most one slot may set is_primary_main=True")

    # Canonical deterministic slot ordering (order-independent under input shuffling).
    slots_sorted = sorted(
        slots_list,
        key=lambda s: (0 if s["is_primary_main"] else 1, 0 if s["slot_role"] == "main" else 1, s["slot_id"]),
    )

    # 2. Validate initial_residents strictly before any early return.
    if initial_residents is None:
        init_res_list: list[dict[str, Any]] = []
    elif not isinstance(initial_residents, Sequence) or isinstance(initial_residents, (str, bytes)):
        raise SlotProtectionFailure("type_error", "initial_residents must be a list or null")
    else:
        init_res_list = [_validate_initial_resident(r, idx, slots_by_id) for idx, r in enumerate(initial_residents)]

    # Reject duplicate session_id in initial_residents.
    seen_init_sessions: set[str] = set()
    for r in init_res_list:
        if r["session_id"] in seen_init_sessions:
            raise SlotProtectionFailure("duplicate_initial_resident", f"Duplicate initial resident session_id: {r['session_id']!r}")
        seen_init_sessions.add(r["session_id"])

    # 3. Validate requests strictly before any early return.
    if requests is None:
        req_list: list[dict[str, Any]] = []
        reasons.append("missing_requests")
    elif not isinstance(requests, Sequence) or isinstance(requests, (str, bytes)):
        raise SlotProtectionFailure("type_error", "requests must be a list or null")
    else:
        if len(requests) > MAX_REQUESTS:
            raise SlotProtectionFailure("out_of_bounds", f"requests count exceeds MAX_REQUESTS={MAX_REQUESTS}")
        req_list = [_validate_request(r, idx) for idx, r in enumerate(requests)]
        if not req_list:
            reasons.append("empty_requests")

    # Reject duplicate request_id and check cross-surface/fleet/capability replays on requests.
    seen_req_ids: set[str] = set()
    for req in req_list:
        rid = req["request_id"]
        if rid in seen_req_ids:
            raise SlotProtectionFailure("duplicate_request_id", f"Duplicate request_id: {rid!r}")
        seen_req_ids.add(rid)
        if eff_surface != "unknown" and req["source_surface"] is not None and req["source_surface"] != eff_surface:
            raise SlotProtectionFailure(
                "cross_surface_replay",
                f"request {rid!r} bound to surface {req['source_surface']!r}, cannot replay on {eff_surface!r}",
            )
        if eff_fleet != "unknown" and req["fleet_id"] is not None and req["fleet_id"] != eff_fleet:
            raise SlotProtectionFailure(
                "cross_fleet_replay",
                f"request {rid!r} bound to fleet {req['fleet_id']!r}, cannot replay on {eff_fleet!r}",
            )
        if eff_cap is not None and req["capability_id"] is not None and req["capability_id"] != eff_cap:
            raise SlotProtectionFailure(
                "cross_capability_replay",
                f"request {rid!r} bound to capability {req['capability_id']!r}, cannot replay on {eff_cap!r}",
            )

    # Early exit for missing/empty slots or requests (honest unknown/incomplete).
    if not slots_sorted or not req_list:
        return _build_empty_or_incomplete_report(
            case_id=eff_case,
            surface=eff_surface,
            fleet_id=eff_fleet,
            capability_id=eff_cap,
            as_of_utc=as_of_utc,
            policy=eff_policy,
            verdict="unknown",
            reasons=reasons,
            contradictions=contradictions,
            declared_label=eff_label,
            declared_scope=eff_scope,
            slots=slots_sorted,
        )

    main_slots = [s for s in slots_sorted if s["slot_role"] == "main"]
    side_slots = [s for s in slots_sorted if s["slot_role"] == "side"]
    if not main_slots or not side_slots:
        raise SlotProtectionFailure(
            "missing_required_slot_role",
            "Slot pool must declare at least one 'main' slot and at least one 'side' slot",
        )

    if as_of_dt is None or eff_surface == "unknown" or eff_fleet == "unknown":
        return _build_empty_or_incomplete_report(
            case_id=eff_case,
            surface=eff_surface,
            fleet_id=eff_fleet,
            capability_id=eff_cap,
            as_of_utc=as_of_utc,
            policy=eff_policy,
            verdict="incomplete",
            reasons=reasons,
            contradictions=contradictions,
            declared_label=eff_label,
            declared_scope=eff_scope,
            slots=slots_sorted,
        )

    # Canonical deterministic request ordering (order-independent under input shuffling).
    req_sorted = sorted(req_list, key=lambda r: (r["step"], r["batch_id"] or "", r["request_id"]))

    # Validate bounded step gaps and timestamps against as_of_utc.
    prev_step: int | None = None
    stale_req_ids: set[str] = set()
    for req in req_sorted:
        if prev_step is not None and req["step"] > prev_step:
            gap = req["step"] - prev_step
            if gap > eff_policy["max_step_gap"]:
                raise SlotProtectionFailure(
                    "excessive_step_gap",
                    f"Step gap {gap} exceeds policy.max_step_gap={eff_policy['max_step_gap']}",
                )
        prev_step = req["step"]

        age_s = (as_of_dt - req["_recorded_dt"]).total_seconds()
        if age_s < -MAX_FUTURE_SKEW_SECONDS:
            raise SlotProtectionFailure(
                "future_timestamp",
                f"request {req['request_id']!r} recorded_at_utc {req['recorded_at_utc']!r} exceeds as_of_utc {as_of_utc!r}",
            )
        if age_s > eff_policy["max_record_age_seconds"]:
            stale_req_ids.add(req["request_id"])
            if req["declared_label"] is not None and req["declared_label"].lower() in FAVOURABLE_LABELS:
                contradictions.append(
                    f"request:{req['request_id']}:stale_record_labelled_{req['declared_label']}"
                )

    # Validate shared-prefix batch coherence across requests before execution.
    batch_meta: dict[str, dict[str, Any]] = {}
    batch_digests: dict[str, set[str]] = {}
    batch_sessions: dict[str, set[str]] = {}
    for req in req_sorted:
        bid = req["batch_id"]
        if bid is None:
            continue
        if bid not in batch_meta:
            batch_meta[bid] = {
                "step": req["step"],
                "prefix_id": req["prefix_id"],
                "prefix_digest": req["prefix_digest"],
                "shared_prefix_tokens": req["shared_prefix_tokens"],
            }
            batch_digests[bid] = set()
            batch_sessions[bid] = set()
        else:
            bm = batch_meta[bid]
            if bm["step"] != req["step"]:
                raise SlotProtectionFailure(
                    "non_parallel_batch_steps",
                    f"batch_id {bid!r} mixes non-parallel steps {bm['step']} and {req['step']}",
                )
            if bm["prefix_id"] != req["prefix_id"] or bm["prefix_digest"] != req["prefix_digest"]:
                raise SlotProtectionFailure(
                    "conflicting_shared_prefix_claim",
                    f"batch_id {bid!r} has conflicting prefix_id/prefix_digest across steps",
                )
            if bm["shared_prefix_tokens"] != req["shared_prefix_tokens"]:
                raise SlotProtectionFailure(
                    "conflicting_shared_prefix_tokens",
                    f"batch_id {bid!r} has conflicting shared_prefix_tokens across steps",
                )
        if req["session_id"] in batch_sessions[bid]:
            raise SlotProtectionFailure(
                "duplicate_batch_session_id",
                f"batch_id {bid!r} contains duplicate session_id {req['session_id']!r}",
            )
        batch_sessions[bid].add(req["session_id"])
        if req["step_content_digest"] is not None:
            if req["step_content_digest"] in batch_digests[bid]:
                raise SlotProtectionFailure(
                    "duplicate_batch_step_digest",
                    f"batch_id {bid!r} contains duplicate step_content_digest {req['step_content_digest']!r}",
                )
            batch_digests[bid].add(req["step_content_digest"])

    # Initialize slot runtime state.
    primary_main_id = next((s["slot_id"] for s in main_slots if s["is_primary_main"]), main_slots[0]["slot_id"])
    slot_state: dict[str, dict[str, Any]] = {}
    for s in slots_sorted:
        slot_state[s["slot_id"]] = {
            "spec": s,
            "is_primary_main": s["slot_id"] == primary_main_id,
            "residents": {},  # session_id -> resident dict
            "mounted_prefixes": {},  # prefix_id -> {"prefix_digest": ..., "tokens": ..., "ref_sessions": set[str]}
            "hits": 0,
            "misses": 0,
            "evictions": 0,
            "last_use_step": None,
        }

    def _slot_used(sid: str) -> int:
        st = slot_state[sid]
        res_sum = sum(r["occupied_tokens"] for r in st["residents"].values())
        pfx_sum = sum(p["tokens"] for p in st["mounted_prefixes"].values())
        return res_sum + pfx_sum

    def _slot_free(sid: str) -> int:
        return slot_state[sid]["spec"]["capacity_tokens"] - _slot_used(sid)

    # Seed initial residents deterministically (order-independent).
    min_req_step = req_sorted[0]["step"]
    side_resident_in_main_slot = False
    main_resident_in_side_slot = False
    for r in sorted(init_res_list, key=lambda x: (x["slot_id"], x["session_id"])):
        sid = r["slot_id"]
        st = slot_state[sid]
        if r["last_use_step"] > min_req_step:
            raise SlotProtectionFailure(
                "future_resident_step",
                f"initial resident {r['session_id']!r} last_use_step={r['last_use_step']} exceeds earliest request step {min_req_step}",
            )
        if st["spec"]["slot_role"] == "main" and r["declared_class"] in SIDE_CLASSES:
            side_resident_in_main_slot = True
            contradictions.append(
                f"initial_resident:{r['session_id']}:side_class_{r['declared_class']}_in_main_slot_{sid}"
            )
        elif st["spec"]["slot_role"] == "side" and r["declared_class"] in MAIN_CLASSES:
            main_resident_in_side_slot = True
            contradictions.append(
                f"initial_resident:{r['session_id']}:main_class_{r['declared_class']}_in_side_slot_{sid}"
            )
        if r["prefix_id"] is not None:
            pfx_id = r["prefix_id"]
            if pfx_id in st["mounted_prefixes"]:
                if st["mounted_prefixes"][pfx_id]["prefix_digest"] != r["prefix_digest"]:
                    raise SlotProtectionFailure(
                        "conflicting_shared_prefix_claim",
                        f"initial resident {r['session_id']!r} conflicts with mounted prefix {pfx_id!r}",
                    )
                need = r["payload_tokens"] - r["shared_prefix_tokens"]
            else:
                need = r["payload_tokens"]
        else:
            need = r["payload_tokens"]
        if need > _slot_free(sid):
            raise SlotProtectionFailure(
                "initial_resident_exceeds_slot_capacity",
                f"initial resident {r['session_id']!r} ({need} tokens) exceeds free capacity of slot {sid!r}",
            )
        if r["prefix_id"] is not None:
            pfx_id = r["prefix_id"]
            if pfx_id not in st["mounted_prefixes"]:
                st["mounted_prefixes"][pfx_id] = {
                    "prefix_digest": r["prefix_digest"],
                    "tokens": r["shared_prefix_tokens"],
                    "ref_sessions": set(),
                }
            st["mounted_prefixes"][pfx_id]["ref_sessions"].add(r["session_id"])
            occ = r["payload_tokens"] - r["shared_prefix_tokens"]
        else:
            occ = r["payload_tokens"]
        st["residents"][r["session_id"]] = {
            "session_id": r["session_id"],
            "payload_tokens": r["payload_tokens"],
            "occupied_tokens": occ,
            "last_use_step": r["last_use_step"],
            "hit_count": r["hit_count"],
            "decay_score": min(float(r["hit_count"]), MAX_INITIAL_RESIDENT_SEED_SCORE),
            "prefix_id": r["prefix_id"],
        }
        if st["last_use_step"] is None or r["last_use_step"] > st["last_use_step"]:
            st["last_use_step"] = r["last_use_step"]

    # Helper to remove a resident and reclaim its unreferenced shared prefix if any.
    def _evict_resident(sid: str, sess_id: str) -> int:
        st = slot_state[sid]
        res = st["residents"].pop(sess_id)
        freed = res["occupied_tokens"]
        pfx_id = res.get("prefix_id")
        if pfx_id is not None and pfx_id in st["mounted_prefixes"]:
            st["mounted_prefixes"][pfx_id]["ref_sessions"].discard(sess_id)
            if not st["mounted_prefixes"][pfx_id]["ref_sessions"]:
                freed += st["mounted_prefixes"].pop(pfx_id)["tokens"]
        return freed

    # Helper to find which slot (of role) currently holds session_id.
    def _find_resident_slot(sess_id: str, role: str) -> str | None:
        for sid, st in slot_state.items():
            if st["spec"]["slot_role"] == role and sess_id in st["residents"]:
                return sid
        return None

    # Helper to compute effective tokens needed on a given slot (accounting for already-mounted shared prefix).
    def _tokens_needed_on_slot(sid: str, req_obj: Mapping[str, Any], shared_enabled: bool) -> int:
        if not shared_enabled:
            return req_obj["payload_tokens"]
        st = slot_state[sid]
        pfx_id = req_obj["prefix_id"]
        if pfx_id in st["mounted_prefixes"] and st["mounted_prefixes"][pfx_id]["prefix_digest"] == req_obj["prefix_digest"]:
            return req_obj["unique_tokens"]
        return req_obj["payload_tokens"]

    def _slot_lru_key(s: Mapping[str, Any], role: str) -> tuple[int, int, int, str]:
        st = slot_state[s["slot_id"]]
        max_res_step = max((r["last_use_step"] for r in st["residents"].values()), default=-1)
        primary_guard = 1 if (role == "main" and st["is_primary_main"]) else 0
        return (max_res_step, primary_guard, st["spec"]["capacity_tokens"], s["slot_id"])

    # Replay requests in deterministic order, grouping shared-prefix batches at the same step.
    evictions: list[dict[str, Any]] = []
    lru_assignments: list[dict[str, Any]] = []
    request_results: list[dict[str, Any]] = []
    batch_accum: dict[str, dict[str, Any]] = {}

    total_hits = 0
    total_misses = 0
    main_hits = 0
    main_misses = 0
    side_hits = 0
    side_misses = 0
    unresident_misses = 0
    admit_rejected_count = 0
    reclassified_count = 0
    main_protection_denied_count = 0
    oversize_side_reclassified_count = 0
    eviction_seq = 0

    for req in req_sorted:
        rid = req["request_id"]
        sess_id = req["session_id"]
        step = req["step"]
        payload = req["payload_tokens"]
        eff_role, reclassified, main_denied, oversize_side, req_contras = _classify_request_by_shape(req, eff_policy)
        contradictions.extend(req_contras)
        if reclassified:
            reclassified_count += 1
        if main_denied:
            main_protection_denied_count += 1
        if oversize_side:
            oversize_side_reclassified_count += 1

        # Determine if shared-prefix batching applies for this request.
        bid = req["batch_id"]
        use_shared_prefix = (
            bid is not None
            and req["prefix_id"] is not None
            and eff_policy["allow_shared_prefix_batching"] is True
            and req["shared_prefix_tokens"] >= eff_policy["min_shared_prefix_tokens"]
        )

        # Track batch accumulator entry (even if below floor or batching disabled).
        if bid is not None and bid not in batch_accum:
            batch_accum[bid] = {
                "batch_id": bid,
                "step": step,
                "effective_role": eff_role,
                "prefix_id": req["prefix_id"],
                "prefix_digest": req["prefix_digest"],
                "shared_prefix_tokens": req["shared_prefix_tokens"],
                "batching_applied": use_shared_prefix,
                "batching_reason": (
                    "shared_prefix_batched_once"
                    if use_shared_prefix
                    else (
                        "policy_batching_disabled"
                        if not eff_policy["allow_shared_prefix_batching"]
                        else "below_min_shared_prefix_floor"
                    )
                ),
                "target_slot_id": None,
                "steps": [],
            }
        elif bid is not None and batch_accum[bid]["effective_role"] != eff_role:
            raise SlotProtectionFailure(
                "mixed_role_shared_prefix_batch",
                f"batch_id {bid!r} mixes effective roles {batch_accum[bid]['effective_role']!r} and {eff_role!r}",
            )

        # Check slot hit in eligible role slots ONLY.
        hit_slot_id = _find_resident_slot(sess_id, eff_role)
        if hit_slot_id is not None:
            st = slot_state[hit_slot_id]
            res = st["residents"][sess_id]
            delta = max(0, step - res["last_use_step"])
            res["decay_score"] = round(res["decay_score"] * (eff_policy["main_decay"] ** min(delta, 10_000)) + 1.0, 6)
            res["last_use_step"] = step
            res["hit_count"] += 1
            st["hits"] += 1
            st["last_use_step"] = step
            total_hits += 1
            if eff_role == "main":
                main_hits += 1
            else:
                side_hits += 1
            lru_assignments.append(
                {
                    "step": step,
                    "request_id": rid,
                    "session_id": sess_id,
                    "effective_role": eff_role,
                    "assigned_slot_id": hit_slot_id,
                    "assignment_reason": "resident_hit",
                    "absence_claimable": False,
                }
            )
            request_results.append(
                {
                    "request_id": rid,
                    "session_id": sess_id,
                    "step": step,
                    "declared_role": req["declared_role"],
                    "declared_class": req["declared_class"],
                    "effective_role": eff_role,
                    "reclassified": reclassified,
                    "main_protection_denied": main_denied,
                    "oversize_side_reclassified": oversize_side,
                    "payload_tokens": payload,
                    "unique_tokens": req["unique_tokens"],
                    "shared_prefix_tokens": req["shared_prefix_tokens"],
                    "batch_id": bid,
                    "assigned_slot_id": hit_slot_id,
                    "outcome": "hit",
                    "miss_status": None,
                    "stale": rid in stale_req_ids,
                    "absence_claimable": False,
                }
            )
            if bid is not None:
                batch_accum[bid]["steps"].append(
                    {
                        "request_id": rid,
                        "session_id": sess_id,
                        "unique_tokens": req["unique_tokens"],
                        "payload_tokens": payload,
                        "included_in_share": True,
                        "outcome": "hit",
                    }
                )
            continue

        # SLOT MISS — strictly recorded as miss_status="unknown", absence_claimable=False.
        total_misses += 1
        if eff_role == "main":
            main_misses += 1
        else:
            side_misses += 1

        if req["access_mode"] == "lookup_only":
            unresident_misses += 1
            if req["declared_label"] is not None and req["declared_label"].lower() in FAVOURABLE_LABELS:
                contradictions.append(f"request:{rid}:favourable_label_{req['declared_label']}_contradicts_slot_miss")
            request_results.append(
                {
                    "request_id": rid,
                    "session_id": sess_id,
                    "step": step,
                    "declared_role": req["declared_role"],
                    "declared_class": req["declared_class"],
                    "effective_role": eff_role,
                    "reclassified": reclassified,
                    "main_protection_denied": main_denied,
                    "oversize_side_reclassified": oversize_side,
                    "payload_tokens": payload,
                    "unique_tokens": req["unique_tokens"],
                    "shared_prefix_tokens": req["shared_prefix_tokens"],
                    "batch_id": bid,
                    "assigned_slot_id": None,
                    "outcome": "miss_unresident",
                    "miss_status": MISS_STATUS,
                    "stale": rid in stale_req_ids,
                    "absence_claimable": False,
                }
            )
            if bid is not None:
                batch_accum[bid]["steps"].append(
                    {
                        "request_id": rid,
                        "session_id": sess_id,
                        "unique_tokens": req["unique_tokens"],
                        "payload_tokens": payload,
                        "included_in_share": False,
                        "outcome": "miss_unresident",
                    }
                )
            continue

        # Admission into eligible slots of eff_role ONLY (hard isolation: side NEVER sees main slots!).
        eligible_slots = [s for s in slots_sorted if s["slot_role"] == eff_role]

        # If this request is part of a shared-prefix batch that already selected a slot, prefer that slot if it can fit.
        preferred_batch_slot: str | None = batch_accum[bid]["target_slot_id"] if (bid is not None and use_shared_prefix) else None

        fitting_cap_slots = [s for s in eligible_slots if _tokens_needed_on_slot(s["slot_id"], req, use_shared_prefix) <= s["capacity_tokens"]]
        if not fitting_cap_slots:
            # Payload exceeds maximum capacity of every slot in eff_role: reject admission (NEVER spill side into main!).
            admit_rejected_count += 1
            if req["declared_label"] is not None and req["declared_label"].lower() in FAVOURABLE_LABELS:
                contradictions.append(
                    f"request:{rid}:favourable_label_{req['declared_label']}_contradicts_capacity_rejection"
                )
            request_results.append(
                {
                    "request_id": rid,
                    "session_id": sess_id,
                    "step": step,
                    "declared_role": req["declared_role"],
                    "declared_class": req["declared_class"],
                    "effective_role": eff_role,
                    "reclassified": reclassified,
                    "main_protection_denied": main_denied,
                    "oversize_side_reclassified": oversize_side,
                    "payload_tokens": payload,
                    "unique_tokens": req["unique_tokens"],
                    "shared_prefix_tokens": req["shared_prefix_tokens"],
                    "batch_id": bid,
                    "assigned_slot_id": None,
                    "outcome": "rejected_exceeds_slot_capacity",
                    "miss_status": MISS_STATUS,
                    "stale": rid in stale_req_ids,
                    "absence_claimable": False,
                }
            )
            if bid is not None:
                batch_accum[bid]["steps"].append(
                    {
                        "request_id": rid,
                        "session_id": sess_id,
                        "unique_tokens": req["unique_tokens"],
                        "payload_tokens": payload,
                        "included_in_share": False,
                        "outcome": "rejected_exceeds_slot_capacity",
                    }
                )
            continue

        # Choose target slot:
        # 1. Preferred batch slot if it has enough free space (or can fit without evicting its own batch members).
        # 2. Eligible slot with enough free space (no eviction needed), preferring primary main for main or LRU free slot.
        # 3. Otherwise LRU victim slot strictly within eff_role (protecting recent large main chat in primary slot 0!).
        chosen_slot_id: str | None = None
        assign_reason = "lru_free_slot"

        if preferred_batch_slot is not None and any(s["slot_id"] == preferred_batch_slot for s in fitting_cap_slots):
            if _tokens_needed_on_slot(preferred_batch_slot, req, use_shared_prefix) <= _slot_free(preferred_batch_slot):
                chosen_slot_id = preferred_batch_slot
                assign_reason = "shared_prefix_batch_colocation"

        if chosen_slot_id is None:
            free_candidates = [
                s for s in fitting_cap_slots if _tokens_needed_on_slot(s["slot_id"], req, use_shared_prefix) <= _slot_free(s["slot_id"])
            ]
            if free_candidates:
                # Prefer empty/least-recently-used free slot (for main, prefer primary if empty else LRU free).
                free_candidates.sort(
                    key=lambda s: (
                        0 if (eff_role == "main" and s["slot_id"] == primary_main_id and not slot_state[s["slot_id"]]["residents"]) else 1,
                        -1 if slot_state[s["slot_id"]]["last_use_step"] is None else slot_state[s["slot_id"]]["last_use_step"],
                        s["slot_id"],
                    )
                )
                chosen_slot_id = free_candidates[0]["slot_id"]
                assign_reason = "lru_free_slot"
            else:
                # Eviction required — pick LRU slot within eff_role ONLY.
                # For main: protect primary main slot (slot 0 analogue) whenever any non-primary main slot is older/colder.
                ordered_victims = sorted(fitting_cap_slots, key=lambda s: _slot_lru_key(s, eff_role))
                chosen_slot_id = ordered_victims[0]["slot_id"]
                assign_reason = (
                    "main_tier_policy_eviction_slot"
                    if eff_role == "main"
                    else "side_lru_eviction_slot"
                )

        st = slot_state[chosen_slot_id]
        st["misses"] += 1
        needed = _tokens_needed_on_slot(chosen_slot_id, req, use_shared_prefix)

        # Perform eviction strictly within chosen_slot_id if needed.
        if needed > _slot_free(chosen_slot_id):
            if eff_role == "main":
                if eff_policy["main_eviction_policy"] == "strata1_residency":
                    victim_order, s1_applied, s1_seal = _select_main_victim_order_strata1(
                        st["residents"],
                        slot_capacity=st["spec"]["capacity_tokens"],
                        decay=eff_policy["main_decay"],
                        current_step=step,
                        as_of_utc=as_of_utc,
                        surface=eff_surface,
                        fleet_id=eff_fleet,
                        slot_id=chosen_slot_id,
                    )
                else:
                    victim_order = [
                        k
                        for k, _ in sorted(
                            st["residents"].items(),
                            key=lambda kv: (kv[1]["last_use_step"], kv[1]["hit_count"], kv[0]),
                        )
                    ]
                    s1_applied = False
                    s1_seal = None
                ev_policy_name = eff_policy["main_eviction_policy"]
                ev_reason = "main_tier_policy_eviction"
            else:
                # Side slot LRU eviction — strictly within side slot!
                victim_order = [
                    k
                    for k, _ in sorted(
                        st["residents"].items(),
                        key=lambda kv: (kv[1]["last_use_step"], kv[1]["hit_count"], kv[0]),
                    )
                ]
                s1_applied = False
                s1_seal = None
                ev_policy_name = "side_lru"
                ev_reason = "side_slot_lru_eviction"

            for v_sess in victim_order:
                if _tokens_needed_on_slot(chosen_slot_id, req, use_shared_prefix) <= _slot_free(chosen_slot_id):
                    break
                vres = st["residents"][v_sess]
                delta = max(0, step - vres["last_use_step"])
                v_decay = round(vres["decay_score"] * (eff_policy["main_decay"] ** min(delta, 10_000)), 6)
                freed = _evict_resident(chosen_slot_id, v_sess)
                st["evictions"] += 1
                eviction_seq += 1
                evictions.append(
                    {
                        "schema": EVICTION_SCHEMA,
                        "eviction_id": f"evict-{eviction_seq:04d}",
                        "eviction_tier": eff_role,
                        "slot_id": chosen_slot_id,
                        "evicted_session_id": v_sess,
                        "triggered_by_request_id": rid,
                        "triggered_by_effective_role": eff_role,
                        "eviction_policy": ev_policy_name,
                        "strata1_residency_applied": s1_applied,
                        "strata1_plan_seal": s1_seal,
                        "reason": ev_reason,
                        "step": step,
                        "measured_last_use_step": vres["last_use_step"],
                        "measured_hit_count": vres["hit_count"],
                        "measured_decay_score": v_decay,
                        "freed_tokens": freed,
                        "absence_claimable": False,
                    }
                )

        # Admit resident into chosen_slot_id (updating shared prefix mount if applicable).
        if use_shared_prefix:
            pfx_id = req["prefix_id"]
            if pfx_id not in st["mounted_prefixes"]:
                st["mounted_prefixes"][pfx_id] = {
                    "prefix_digest": req["prefix_digest"],
                    "tokens": req["shared_prefix_tokens"],
                    "ref_sessions": set(),
                }
            st["mounted_prefixes"][pfx_id]["ref_sessions"].add(sess_id)
            occ_tokens = req["unique_tokens"]
            if batch_accum[bid]["target_slot_id"] is None:
                batch_accum[bid]["target_slot_id"] = chosen_slot_id
        else:
            occ_tokens = payload

        st["residents"][sess_id] = {
            "session_id": sess_id,
            "payload_tokens": payload,
            "occupied_tokens": occ_tokens,
            "last_use_step": step,
            "hit_count": 1,
            "decay_score": 1.0,
            "prefix_id": req["prefix_id"] if use_shared_prefix else None,
        }
        st["last_use_step"] = step

        lru_assignments.append(
            {
                "step": step,
                "request_id": rid,
                "session_id": sess_id,
                "effective_role": eff_role,
                "assigned_slot_id": chosen_slot_id,
                "assignment_reason": assign_reason,
                "absence_claimable": False,
            }
        )
        request_results.append(
            {
                "request_id": rid,
                "session_id": sess_id,
                "step": step,
                "declared_role": req["declared_role"],
                "declared_class": req["declared_class"],
                "effective_role": eff_role,
                "reclassified": reclassified,
                "main_protection_denied": main_denied,
                "oversize_side_reclassified": oversize_side,
                "payload_tokens": payload,
                "unique_tokens": req["unique_tokens"],
                "shared_prefix_tokens": req["shared_prefix_tokens"],
                "batch_id": bid,
                "assigned_slot_id": chosen_slot_id,
                "outcome": "miss_and_admit",
                "miss_status": MISS_STATUS,
                "stale": rid in stale_req_ids,
                "absence_claimable": False,
            }
        )
        if bid is not None:
            batch_accum[bid]["steps"].append(
                {
                    "request_id": rid,
                    "session_id": sess_id,
                    "unique_tokens": req["unique_tokens"],
                    "payload_tokens": payload,
                    "included_in_share": True,
                    "outcome": "miss_and_admit",
                }
            )

    # Finalize shared-prefix batch accounting (strictly derived, never double-counted or zero-counted).
    shared_prefix_batches: list[dict[str, Any]] = []
    total_saved_tokens = 0
    for bid in sorted(batch_accum):
        ba = batch_accum[bid]
        active = [s for s in ba["steps"] if s["included_in_share"]]
        rejected = [s for s in ba["steps"] if not s["included_in_share"]]
        k = len(active)
        pfx_tok = ba["shared_prefix_tokens"]
        total_unique = sum(s["unique_tokens"] for s in active)
        unbatched_total = k * pfx_tok + total_unique

        if k == 0:
            batching_applied = False
            paid_once = 0
            batched_total = 0
            saved = 0
            per_step_share: float | None = None
            charge_count = 0
        elif ba["batching_applied"]:
            batching_applied = True
            paid_once = pfx_tok
            batched_total = paid_once + total_unique
            saved = unbatched_total - batched_total
            per_step_share = round(paid_once / k, 6)
            charge_count = 1
        else:
            batching_applied = False
            paid_once = k * pfx_tok
            batched_total = unbatched_total
            saved = 0
            per_step_share = float(pfx_tok)
            charge_count = k

        total_saved_tokens += saved
        per_step_rows: list[dict[str, Any]] = []
        for s in ba["steps"]:
            if s["included_in_share"] and per_step_share is not None:
                per_step_rows.append(
                    {
                        "request_id": s["request_id"],
                        "session_id": s["session_id"],
                        "unique_tokens": s["unique_tokens"],
                        "shared_prefix_share": per_step_share,
                        "effective_step_tokens": round(s["unique_tokens"] + per_step_share, 6),
                        "included_in_share": True,
                        "outcome": s["outcome"],
                        "absence_claimable": False,
                    }
                )
            else:
                per_step_rows.append(
                    {
                        "request_id": s["request_id"],
                        "session_id": s["session_id"],
                        "unique_tokens": s["unique_tokens"],
                        "shared_prefix_share": None,
                        "effective_step_tokens": None,
                        "included_in_share": False,
                        "outcome": s["outcome"],
                        "absence_claimable": False,
                    }
                )

        shared_prefix_batches.append(
            {
                "schema": BATCH_SCHEMA,
                "batch_id": bid,
                "step": ba["step"],
                "effective_role": ba["effective_role"],
                "prefix_id": ba["prefix_id"],
                "prefix_digest": ba["prefix_digest"],
                "shared_prefix_tokens": pfx_tok,
                "batching_applied": batching_applied,
                "batching_reason": ba["batching_reason"],
                "shared_prefix_charge_count": charge_count,
                "shared_prefix_paid_once": paid_once,
                "total_step_count": len(ba["steps"]),
                "active_step_count": k,
                "rejected_step_count": len(rejected),
                "total_unique_tokens": total_unique,
                "unbatched_total_tokens": unbatched_total,
                "batched_total_tokens": batched_total,
                "saved_tokens": saved,
                "per_step_shared_share": per_step_share,
                "per_step_shares": per_step_rows,
                "absence_claimable": False,
            }
        )

    # Finalize slot stats.
    slot_stats_out: dict[str, dict[str, Any]] = {}
    for s in slots_sorted:
        sid = s["slot_id"]
        st = slot_state[sid]
        used = _slot_used(sid)
        cap = s["capacity_tokens"]
        slot_stats_out[sid] = {
            "slot_id": sid,
            "slot_role": s["slot_role"],
            "is_primary_main": st["is_primary_main"],
            "capacity_tokens": cap,
            "used_tokens": used,
            "free_tokens": cap - used,
            "resident_count": len(st["residents"]),
            "residents": sorted(st["residents"].keys()),
            "mounted_prefixes": sorted(st["mounted_prefixes"].keys()),
            "hits": st["hits"],
            "misses": st["misses"],
            "miss_status": MISS_STATUS if st["misses"] > 0 else None,
            "evictions": st["evictions"],
            "last_use_step": st["last_use_step"],
            "absence_claimable": False,
        }

    main_eviction_count = sum(1 for e in evictions if e["eviction_tier"] == "main")
    side_eviction_count = sum(1 for e in evictions if e["eviction_tier"] == "side")
    main_evictions_by_side = sum(
        1 for e in evictions if e["eviction_tier"] == "main" and e["triggered_by_effective_role"] == "side"
    )
    main_protected = main_evictions_by_side == 0

    # Derive verdict strictly from observed shape.
    stale_count = len(stale_req_ids)
    if stale_count > 0:
        verdict = "stale"
        reasons.append("stale_request_records")
    elif unresident_misses > 0 or admit_rejected_count > 0:
        verdict = "partial"
        if unresident_misses > 0:
            reasons.append("slot_miss_unknown")
        if admit_rejected_count > 0:
            reasons.append("slot_capacity_admission_rejected")
    elif main_misses > 0 and main_hits == 0 and not shared_prefix_batches:
        verdict = "partial"
        reasons.append("main_slot_miss_unknown")
    elif side_resident_in_main_slot or main_resident_in_side_slot:
        verdict = "partial"
    else:
        verdict = "protected"
        reasons.append("main_slot_protected_from_side_requests")

    if side_resident_in_main_slot:
        reasons.append("side_resident_occupying_main_slot")
    if main_resident_in_side_slot:
        reasons.append("main_resident_occupying_side_slot")

    if total_misses > 0:
        eff_miss_status: str | None = MISS_STATUS
    else:
        eff_miss_status = None

    if eff_scope is not None and eff_scope.lower() in FLEET_WHOLE_SCOPES:
        contradictions.append("subset_presented_as_fleet_whole")

    if eff_label is not None and eff_label.lower() in FAVOURABLE_LABELS:
        if verdict != "protected" or reclassified_count > 0 or unresident_misses > 0 or admit_rejected_count > 0 or stale_count > 0:
            contradictions.append(f"case:{eff_case}:favourable_label_{eff_label}_contradicts_shape")

    label_contradicts = bool(contradictions)

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "case_id": eff_case,
        "surface": eff_surface,
        "fleet_id": eff_fleet,
        "capability_id": eff_cap,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "verdict": verdict,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": label_contradicts,
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "slot_count": len(slots_sorted),
        "main_slot_ids": [s["slot_id"] for s in main_slots],
        "side_slot_ids": [s["slot_id"] for s in side_slots],
        "primary_main_slot_id": primary_main_id,
        "slots": slot_stats_out,
        "total_requests": len(req_sorted),
        "total_hits": total_hits,
        "total_misses": total_misses,
        "main_hits": main_hits,
        "main_misses": main_misses,
        "side_hits": side_hits,
        "side_misses": side_misses,
        "unresident_misses": unresident_misses,
        "admit_rejected_count": admit_rejected_count,
        "stale_record_count": stale_count,
        "reclassified_count": reclassified_count,
        "main_protection_denied_count": main_protection_denied_count,
        "oversize_side_reclassified_count": oversize_side_reclassified_count,
        "miss_status": eff_miss_status,
        "main_protected": main_protected,
        "main_evictions_by_side": main_evictions_by_side,
        "eviction_count": len(evictions),
        "main_eviction_count": main_eviction_count,
        "side_eviction_count": side_eviction_count,
        "evictions": evictions,
        "shared_prefix_batch_count": len(shared_prefix_batches),
        "shared_prefix_batches": shared_prefix_batches,
        "total_shared_prefix_saved_tokens": total_saved_tokens,
        "lru_slot_assignments": lru_assignments,
        "request_results": request_results,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(SLOT_PROTECTION_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Verify seal, schema, strict types, counts, batch math, and verdict invariants fail-closed."""
    if not isinstance(report, Mapping):
        raise SlotProtectionFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise SlotProtectionFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise SlotProtectionFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise SlotProtectionFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise SlotProtectionFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise SlotProtectionFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise SlotProtectionFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise SlotProtectionFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise SlotProtectionFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    slots = report["slots"]
    if not isinstance(slots, Mapping) or len(slots) != report["slot_count"]:
        raise SlotProtectionFailure("rederivation_mismatch", "slot_count != len(slots)")

    slot_hits_sum = 0
    slot_misses_sum = 0
    slot_evictions_sum = 0
    for sid, st in slots.items():
        if not isinstance(st, Mapping):
            raise SlotProtectionFailure("type_error", f"slots[{sid}] must be an object")
        if st.get("absence_claimable") is not False:
            raise SlotProtectionFailure("absence_claim_violation", f"slots[{sid}].absence_claimable must be false")
        cap = st.get("capacity_tokens")
        used = st.get("used_tokens")
        free = st.get("free_tokens")
        s_hits = st.get("hits")
        s_misses = st.get("misses")
        s_ev = st.get("evictions")
        if not all(_is_strict_int(x) for x in (cap, used, free, s_hits, s_misses, s_ev)):
            raise SlotProtectionFailure("type_error", f"slots[{sid}] numeric counters must be strict ints")
        if cap < 1 or used < 0 or free < 0 or used + free != cap:
            raise SlotProtectionFailure("rederivation_mismatch", f"slots[{sid}] capacity invariant violated")
        if s_misses > 0 and st.get("miss_status") != MISS_STATUS:
            raise SlotProtectionFailure("rederivation_mismatch", f"slots[{sid}] misses > 0 requires miss_status='unknown'")
        slot_hits_sum += s_hits
        slot_misses_sum += s_misses
        slot_evictions_sum += s_ev

    reqs = report["request_results"]
    if not isinstance(reqs, list) or len(reqs) != report["total_requests"]:
        raise SlotProtectionFailure("rederivation_mismatch", "total_requests != len(request_results)")

    r_hits = r_misses = r_mhits = r_mmiss = r_shits = r_smiss = 0
    r_admit_misses = 0
    r_unres = r_rej = r_stale = r_reclass = r_mdenied = r_ovside = 0
    for r in reqs:
        if not isinstance(r, Mapping):
            raise SlotProtectionFailure("type_error", "request_results entry must be an object")
        if r.get("absence_claimable") is not False:
            raise SlotProtectionFailure("absence_claim_violation", "request_results entry absence_claimable must be false")
        erole = r.get("effective_role")
        outcome = r.get("outcome")
        if erole not in SLOT_ROLES:
            raise SlotProtectionFailure("rederivation_mismatch", f"Invalid effective_role {erole!r}")
        if outcome == "hit":
            r_hits += 1
            if erole == "main":
                r_mhits += 1
            else:
                r_shits += 1
        elif outcome in ("miss_and_admit", "miss_unresident", "rejected_exceeds_slot_capacity"):
            if r.get("miss_status") != MISS_STATUS:
                raise SlotProtectionFailure("rederivation_mismatch", "Miss request must set miss_status='unknown'")
            r_misses += 1
            if erole == "main":
                r_mmiss += 1
            else:
                r_smiss += 1
            if outcome == "miss_and_admit":
                r_admit_misses += 1
            if outcome == "miss_unresident":
                r_unres += 1
            if outcome == "rejected_exceeds_slot_capacity":
                r_rej += 1
        else:
            raise SlotProtectionFailure("rederivation_mismatch", f"Unknown request outcome {outcome!r}")
        if r.get("stale") is True:
            r_stale += 1
        if r.get("reclassified") is True:
            r_reclass += 1
        if r.get("main_protection_denied") is True:
            r_mdenied += 1
        if r.get("oversize_side_reclassified") is True:
            r_ovside += 1

    if (
        r_hits != report["total_hits"]
        or r_misses != report["total_misses"]
        or r_hits + r_misses != report["total_requests"]
        or r_hits != slot_hits_sum
        or r_admit_misses != slot_misses_sum
        or r_mhits != report["main_hits"]
        or r_mmiss != report["main_misses"]
        or r_shits != report["side_hits"]
        or r_smiss != report["side_misses"]
        or r_unres != report["unresident_misses"]
        or r_rej != report["admit_rejected_count"]
        or r_stale != report["stale_record_count"]
        or r_reclass != report["reclassified_count"]
        or r_mdenied != report["main_protection_denied_count"]
        or r_ovside != report["oversize_side_reclassified_count"]
    ):
        raise SlotProtectionFailure("rederivation_mismatch", "Top-level request/hit/miss counts disagree with request_results")

    evs = report["evictions"]
    if not isinstance(evs, list) or len(evs) != report["eviction_count"] or len(evs) != slot_evictions_sum:
        raise SlotProtectionFailure("rederivation_mismatch", "eviction_count disagrees with evictions / slot sums")
    m_ev = s_ev = m_by_s = 0
    for e in evs:
        if not isinstance(e, Mapping):
            raise SlotProtectionFailure("type_error", "eviction entry must be an object")
        if e.get("absence_claimable") is not False:
            raise SlotProtectionFailure("absence_claim_violation", "eviction.absence_claimable must be false")
        et = e.get("eviction_tier")
        tr = e.get("triggered_by_effective_role")
        if et not in SLOT_ROLES or tr not in SLOT_ROLES:
            raise SlotProtectionFailure("rederivation_mismatch", "Invalid eviction role fields")
        if et == "main":
            m_ev += 1
            if tr == "side":
                m_by_s += 1
        else:
            s_ev += 1
    if (
        m_ev != report["main_eviction_count"]
        or s_ev != report["side_eviction_count"]
        or m_by_s != report["main_evictions_by_side"]
    ):
        raise SlotProtectionFailure("rederivation_mismatch", "Eviction counts disagree with evictions list")
    if m_by_s > 0:
        raise SlotProtectionFailure("side_evicted_main_violation", "Main slot eviction triggered by side traffic is forbidden")

    batches = report["shared_prefix_batches"]
    if not isinstance(batches, list) or len(batches) != report["shared_prefix_batch_count"]:
        raise SlotProtectionFailure("rederivation_mismatch", "shared_prefix_batch_count disagrees with batches list")
    saved_sum = 0
    for b in batches:
        if not isinstance(b, Mapping):
            raise SlotProtectionFailure("type_error", "shared_prefix_batches entry must be an object")
        if b.get("absence_claimable") is not False:
            raise SlotProtectionFailure("absence_claim_violation", "batch.absence_claimable must be false")
        k = b.get("active_step_count")
        rej_k = b.get("rejected_step_count")
        tot_k = b.get("total_step_count")
        pfx_tok = b.get("shared_prefix_tokens")
        paid = b.get("shared_prefix_paid_once")
        uniq = b.get("total_unique_tokens")
        unb = b.get("unbatched_total_tokens")
        bat = b.get("batched_total_tokens")
        sav = b.get("saved_tokens")
        if not all(_is_strict_int(x) and x >= 0 for x in (k, rej_k, tot_k, pfx_tok, paid, uniq, unb, bat, sav)):
            raise SlotProtectionFailure("type_error", "batch numeric counters must be non-negative strict ints")
        if k + rej_k != tot_k or pfx_tok < 1:
            raise SlotProtectionFailure("rederivation_mismatch", "batch denominator or prefix_tokens mismatch")
        if unb != k * pfx_tok + uniq:
            raise SlotProtectionFailure("rederivation_mismatch", "batch unbatched_total_tokens mismatch")
        if b.get("batching_applied") is True:
            if k < 1 or paid != pfx_tok or b.get("shared_prefix_charge_count") != 1:
                raise SlotProtectionFailure("rederivation_mismatch", "batched shared prefix must be paid strictly once (>0)")
            if bat != paid + uniq or sav != unb - bat:
                raise SlotProtectionFailure("rederivation_mismatch", "batch totals/savings arithmetic mismatch")
            expected_share: float | None = round(paid / k, 6)
            if b.get("per_step_shared_share") != expected_share:
                raise SlotProtectionFailure("rederivation_mismatch", "batch per_step_shared_share mismatch")
        else:
            if sav != 0 or bat != unb:
                raise SlotProtectionFailure("rederivation_mismatch", "unbatched group cannot claim savings")
            expected_share = float(pfx_tok) if k > 0 else None
        per_step_rows = b.get("per_step_shares")
        if not isinstance(per_step_rows, list) or len(per_step_rows) != tot_k:
            raise SlotProtectionFailure("rederivation_mismatch", "batch per_step_shares length mismatch")
        active_rows = 0
        for row in per_step_rows:
            if not isinstance(row, Mapping) or row.get("absence_claimable") is not False:
                raise SlotProtectionFailure("absence_claim_violation", "batch per_step_shares row invalid or absence_claimable!=false")
            if row.get("included_in_share") is True:
                active_rows += 1
                if row.get("shared_prefix_share") != expected_share:
                    raise SlotProtectionFailure("rederivation_mismatch", "per_step_shares row shared_prefix_share mismatch")
                if not _is_strict_int(row.get("unique_tokens")) or row.get("effective_step_tokens") != round(
                    row["unique_tokens"] + (expected_share or 0.0), 6
                ):
                    raise SlotProtectionFailure("rederivation_mismatch", "per_step_shares row effective_step_tokens mismatch")
            else:
                if row.get("shared_prefix_share") is not None or row.get("effective_step_tokens") is not None:
                    raise SlotProtectionFailure("rederivation_mismatch", "excluded step cannot carry shared_prefix_share")
        if active_rows != k:
            raise SlotProtectionFailure("rederivation_mismatch", "batch active_step_count disagrees with per_step_shares")
        saved_sum += sav
    if saved_sum != report["total_shared_prefix_saved_tokens"]:
        raise SlotProtectionFailure("rederivation_mismatch", "total_shared_prefix_saved_tokens disagrees with batch sum")

    # Eviction provenance bounds (reject forged/re-sealed future-step or implausible hit_count claims).
    max_plausible_hits = MAX_INITIAL_RESIDENT_HIT_COUNT + report["total_requests"]
    for e in evs:
        ev_step = e.get("step")
        ev_last = e.get("measured_last_use_step")
        ev_hits = e.get("measured_hit_count")
        if not all(_is_strict_int(x) for x in (ev_step, ev_last, ev_hits)):
            raise SlotProtectionFailure("type_error", "eviction step/measured counters must be strict ints")
        if ev_last > ev_step:
            raise SlotProtectionFailure(
                "future_resident_step",
                f"eviction {e.get('eviction_id')!r} measured_last_use_step={ev_last} exceeds eviction step {ev_step}",
            )
        if ev_hits < 1 or ev_hits > max_plausible_hits:
            raise SlotProtectionFailure(
                "implausible_resident_hit_count",
                f"eviction {e.get('eviction_id')!r} measured_hit_count={ev_hits} exceeds plausible bound {max_plausible_hits}",
            )

    # Slot last_use_step bound (reject forged/re-sealed future-step resident claims on slots).
    req_steps = [r.get("step") for r in reqs if _is_strict_int(r.get("step"))]
    if req_steps:
        max_req_step = max(req_steps)
        for sid, st in slots.items():
            sl_step = st.get("last_use_step")
            if sl_step is not None:
                if not _is_strict_int(sl_step):
                    raise SlotProtectionFailure("type_error", f"slots[{sid}].last_use_step must be strict int or null")
                if sl_step > max_req_step:
                    raise SlotProtectionFailure(
                        "future_resident_step",
                        f"slots[{sid}].last_use_step={sl_step} exceeds max request step {max_req_step}",
                    )

    # Verdict invariants (never fabricated protected).
    contras = report.get("contradictions")
    if not isinstance(contras, list):
        raise SlotProtectionFailure("type_error", "report.contradictions must be a list")
    has_resident_role_contra = any(
        isinstance(c, str)
        and c.startswith("initial_resident:")
        and ("_in_main_slot_" in c or "_in_side_slot_" in c)
        for c in contras
    )
    if has_resident_role_contra and verdict == "protected":
        raise SlotProtectionFailure(
            "rederivation_mismatch",
            "Side/main role-mismatched initial resident cannot read verdict='protected'",
        )
    if (report["slot_count"] == 0 or report["total_requests"] == 0) and verdict == "protected":
        raise SlotProtectionFailure("rederivation_mismatch", "Empty slots or requests cannot read verdict='protected'")
    if report["stale_record_count"] > 0 and verdict == "protected":
        raise SlotProtectionFailure("rederivation_mismatch", "Stale records cannot read verdict='protected'")
    if (report["unresident_misses"] > 0 or report["admit_rejected_count"] > 0) and verdict == "protected":
        raise SlotProtectionFailure("rederivation_mismatch", "Unresident misses or capacity rejections cannot read verdict='protected'")
    if report["main_protected"] is not True and verdict == "protected":
        raise SlotProtectionFailure("rederivation_mismatch", "verdict='protected' requires main_protected=True")


def verify_evaluation_receipt(
    report: Mapping[str, Any],
    *,
    case_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    slots: Sequence[Mapping[str, Any]] | None = None,
    requests: Sequence[Mapping[str, Any]] | None = None,
    initial_residents: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal consistency, anti-replay bindings, and source re-derivation.

    When no source records (``slots``, ``requests``, ``initial_residents``) are
    supplied, verifies seal + internal invariants + any explicit anti-replay
    bindings and returns ``verified=False, verdict="unknown"`` rather than
    raising on honest reports.
    """
    _verify_report_internal_consistency(report)
    source_supplied = any(x is not None for x in (slots, requests, initial_residents))

    if not source_supplied:
        if case_id is not None and report["case_id"] != case_id:
            raise SlotProtectionFailure("replay_mismatch", f"case_id mismatch: {report['case_id']!r} != {case_id!r}")
        if surface is not None and report["surface"] != surface:
            raise SlotProtectionFailure("replay_mismatch", f"surface mismatch: {report['surface']!r} != {surface!r}")
        if fleet_id is not None and report["fleet_id"] != fleet_id:
            raise SlotProtectionFailure("replay_mismatch", f"fleet_id mismatch: {report['fleet_id']!r} != {fleet_id!r}")
        if capability_id is not None and report["capability_id"] != capability_id:
            raise SlotProtectionFailure(
                "replay_mismatch", f"capability_id mismatch: {report['capability_id']!r} != {capability_id!r}"
            )
        if as_of_utc is not None and report["as_of_utc"] != as_of_utc:
            raise SlotProtectionFailure("replay_mismatch", f"as_of_utc mismatch: {report['as_of_utc']!r} != {as_of_utc!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": "unknown",
            "reported_verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "source_records_not_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    eff_surface = surface if surface is not None else "generic_fixture"
    eff_fleet = fleet_id if fleet_id is not None else "fleet-default"
    exp_case = case_id if case_id is not None else "unnamed-case"

    if report["case_id"] != exp_case:
        raise SlotProtectionFailure("replay_mismatch", f"case_id mismatch: {report['case_id']!r} != {exp_case!r}")
    if report["surface"] != eff_surface:
        raise SlotProtectionFailure("replay_mismatch", f"surface mismatch: {report['surface']!r} != {eff_surface!r}")
    if report["fleet_id"] != eff_fleet:
        raise SlotProtectionFailure("replay_mismatch", f"fleet_id mismatch: {report['fleet_id']!r} != {eff_fleet!r}")
    if report["capability_id"] != capability_id:
        raise SlotProtectionFailure(
            "replay_mismatch", f"capability_id mismatch: {report['capability_id']!r} != {capability_id!r}"
        )
    if report["as_of_utc"] != as_of_utc:
        raise SlotProtectionFailure("replay_mismatch", f"as_of_utc mismatch: {report['as_of_utc']!r} != {as_of_utc!r}")

    rederived = evaluate_slot_protection(
        case_id=case_id,
        surface=eff_surface,
        fleet_id=eff_fleet,
        capability_id=capability_id,
        as_of_utc=as_of_utc,
        slots=slots,
        requests=requests,
        initial_residents=initial_residents,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise SlotProtectionFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed evaluation report disagrees with re-derived verdicts/counts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def export_slot_protection_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal invariants (and source re-derivation when supplied) before KG export.

    Never raises raw ``KeyError`` on missing seal or malformed report; raises
    ``SlotProtectionFailure`` on forged, missing-seal, or inconsistent records.
    """
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise SlotProtectionFailure("type_error", "verify_source must be a mapping or null")
        verify_evaluation_receipt(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"slot_protection:{report['case_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append(
            {
                "subject": subject,
                "predicate": predicate,
                "object": obj,
                "provenance": prov,
                "inferred": False,
            }
        )

    _add(subj, "slot_protection_case_id", str(report["case_id"]))
    _add(subj, "slot_protection_surface", str(report["surface"]))
    _add(subj, "slot_protection_verdict", str(report["verdict"]))
    _add(subj, "slot_protection_export_verification", export_verification)
    _add(subj, "slot_protection_main_protected", str(bool(report["main_protected"])).lower())
    _add(subj, "slot_protection_main_evictions_by_side", str(report["main_evictions_by_side"]))
    _add(subj, "slot_protection_total_requests", str(report["total_requests"]))
    _add(subj, "slot_protection_total_hits", str(report["total_hits"]))
    _add(subj, "slot_protection_total_misses", str(report["total_misses"]))
    _add(subj, "slot_protection_main_hits", str(report["main_hits"]))
    _add(subj, "slot_protection_main_misses", str(report["main_misses"]))
    _add(subj, "slot_protection_side_hits", str(report["side_hits"]))
    _add(subj, "slot_protection_side_misses", str(report["side_misses"]))
    _add(subj, "slot_protection_unresident_misses", str(report["unresident_misses"]))
    _add(subj, "slot_protection_reclassified_count", str(report["reclassified_count"]))
    _add(subj, "slot_protection_eviction_count", str(report["eviction_count"]))
    _add(subj, "slot_protection_main_eviction_count", str(report["main_eviction_count"]))
    _add(subj, "slot_protection_side_eviction_count", str(report["side_eviction_count"]))
    _add(subj, "slot_protection_shared_prefix_saved_tokens", str(report["total_shared_prefix_saved_tokens"]))
    _add(subj, "slot_protection_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "slot_protection_contradiction_count", str(len(report["contradictions"])))
    for contra in report["contradictions"]:
        _add(subj, "slot_protection_contradiction", str(contra))
    _add(subj, "slot_protection_absence_claimable", "false")

    for sid, st in sorted(report["slots"].items()):
        ssubj = f"{subj}:slot:{sid}"
        _add(ssubj, "slot_role", str(st["slot_role"]))
        _add(ssubj, "slot_capacity_tokens", str(st["capacity_tokens"]))
        _add(ssubj, "slot_used_tokens", str(st["used_tokens"]))
        _add(ssubj, "slot_hits", str(st["hits"]))
        _add(ssubj, "slot_misses", str(st["misses"]))
        _add(ssubj, "slot_miss_status", "none" if st["miss_status"] is None else str(st["miss_status"]))
        _add(ssubj, "slot_evictions", str(st["evictions"]))
        _add(ssubj, "slot_absence_claimable", "false")

    for b in report["shared_prefix_batches"]:
        bsubj = f"{subj}:batch:{b['batch_id']}"
        _add(bsubj, "shared_prefix_batching_applied", str(bool(b["batching_applied"])).lower())
        _add(bsubj, "shared_prefix_paid_once", str(b["shared_prefix_paid_once"]))
        _add(bsubj, "shared_prefix_saved_tokens", str(b["saved_tokens"]))
        _add(bsubj, "shared_prefix_active_steps", str(b["active_step_count"]))
        _add(
            bsubj,
            "shared_prefix_per_step_share",
            "unknown" if b["per_step_shared_share"] is None else str(b["per_step_shared_share"]),
        )
        _add(bsubj, "shared_prefix_absence_claimable", "false")

    for ev in report["evictions"]:
        esubj = f"{subj}:eviction:{ev['eviction_id']}"
        _add(esubj, "eviction_tier", str(ev["eviction_tier"]))
        _add(esubj, "eviction_slot_id", str(ev["slot_id"]))
        _add(esubj, "eviction_policy", str(ev["eviction_policy"]))
        _add(esubj, "eviction_reason", str(ev["reason"]))
        _add(esubj, "eviction_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def build_requests_from_patchbay_graph(
    graph: Mapping[str, Any],
    *,
    as_of_utc: str,
    surface: str = "patchbay_session_graph",
    fleet_id: str = "fleet-ctx-1",
) -> list[dict[str, Any]]:
    """Ingest a Patchbay session graph (``gov_core.patchbay_graph/1``) as inert data into slot requests.

    Maps ``step``/``agent``/``approval`` nodes deterministically:
    - Nodes declaring ``prefix_id``/``prefix_digest``/``shared_prefix_tokens`` and ``batch_id``
      become parallel shared-prefix batch requests.
    - ``approval`` nodes or nodes carrying side task classes route as side requests.
    - Never executes any command, label, or payload text.
    """
    if not isinstance(graph, Mapping):
        raise SlotProtectionFailure("type_error", "patchbay graph must be a mapping")
    if graph.get("schema") != "gov_core.patchbay_graph/1":
        raise SlotProtectionFailure("invalid_schema", "graph.schema must be 'gov_core.patchbay_graph/1'")
    nodes = graph.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise SlotProtectionFailure("invalid_patchbay_graph", "graph.nodes must be a non-empty list")
    parse_iso_utc(as_of_utc, "as_of_utc")

    allowed_node_meta_keys = frozenset(
        {
            "node_id",
            "node_type",
            "label",
            "step_key",
            "inputs_hash",
            "session_id",
            "step",
            "recorded_at_utc",
            "declared_role",
            "declared_class",
            "payload_tokens",
            "turn_count",
            "access_mode",
            "batch_id",
            "prefix_id",
            "prefix_digest",
            "shared_prefix_tokens",
            "declared_label",
        }
    )

    out: list[dict[str, Any]] = []
    seen_nids: set[str] = set()
    for idx, node in enumerate(nodes):
        if not isinstance(node, Mapping):
            raise SlotProtectionFailure("type_error", f"graph.nodes[{idx}] must be an object")
        unknown = sorted(set(node.keys()) - allowed_node_meta_keys)
        if unknown:
            raise SlotProtectionFailure("unknown_key", f"Unknown key(s) in graph.nodes[{idx}]: {unknown}")
        nid = _check_clean_id(node.get("node_id"), f"graph.nodes[{idx}].node_id")
        if nid in seen_nids:
            raise SlotProtectionFailure("duplicate_node_id", f"Duplicate node_id in patchbay graph: {nid!r}")
        seen_nids.add(nid)
        ntype = node.get("node_type")
        if ntype not in ("step", "agent", "approval"):
            raise SlotProtectionFailure("invalid_node_type", f"graph.nodes[{idx}].node_type invalid: {ntype!r}")

        sess_id = _check_clean_id(node.get("session_id") or nid, f"graph.nodes[{idx}].session_id")
        step = _require_strict_int(node.get("step", idx), f"graph.nodes[{idx}].step", lo=0, hi=MAX_SAFE_INT)
        rec_ts = node.get("recorded_at_utc", as_of_utc)
        parse_iso_utc(rec_ts, f"graph.nodes[{idx}].recorded_at_utc")

        default_class = "side_triage" if ntype == "approval" else "main_work"
        d_class = node.get("declared_class", default_class)
        default_payload = 256 if d_class in SIDE_CLASSES else 1_024
        payload_tok = _require_strict_int(
            node.get("payload_tokens", default_payload),
            f"graph.nodes[{idx}].payload_tokens",
            lo=1,
            hi=MAX_SLOT_CAPACITY,
        )
        turns = _require_strict_int(node.get("turn_count", 1), f"graph.nodes[{idx}].turn_count", lo=1, hi=MAX_TURN_COUNT)
        rec = build_request_record(
            request_id=f"pb-{nid}",
            session_id=sess_id,
            step=step,
            recorded_at_utc=rec_ts,
            declared_class=d_class,
            declared_role=node.get("declared_role"),
            payload_tokens=payload_tok,
            turn_count=turns,
            access_mode=node.get("access_mode", "admit_or_hit"),
            batch_id=node.get("batch_id"),
            prefix_id=node.get("prefix_id"),
            prefix_digest=node.get("prefix_digest"),
            shared_prefix_tokens=node.get("shared_prefix_tokens"),
            declared_label=node.get("declared_label"),
            source_surface=surface,
            fleet_id=fleet_id,
        )
        out.append(rec)
    return out


def project_to_context_economizer_budget(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified slot-protection report to ``context_economizer`` budget accounting."""
    _verify_report_internal_consistency(report)
    total_cap = sum(st["capacity_tokens"] for st in report["slots"].values())
    total_used = sum(st["used_tokens"] for st in report["slots"].values())
    main_cap = sum(st["capacity_tokens"] for st in report["slots"].values() if st["slot_role"] == "main")
    main_used = sum(st["used_tokens"] for st in report["slots"].values() if st["slot_role"] == "main")
    side_cap = sum(st["capacity_tokens"] for st in report["slots"].values() if st["slot_role"] == "side")
    side_used = sum(st["used_tokens"] for st in report["slots"].values() if st["slot_role"] == "side")
    return {
        "schema": "slot_protection.context_economizer_budget/1",
        "case_id": report["case_id"],
        "verdict": report["verdict"],
        "contradictions": list(report["contradictions"]),
        "main_protected": report["main_protected"],
        "total_capacity_tokens": total_cap,
        "total_used_tokens": total_used,
        "main_capacity_tokens": main_cap,
        "main_used_tokens": main_used,
        "side_capacity_tokens": side_cap,
        "side_used_tokens": side_used,
        "shared_prefix_saved_tokens": report["total_shared_prefix_saved_tokens"],
        "shared_prefix_batches": [
            {
                "batch_id": b["batch_id"],
                "shared_prefix_paid_once": b["shared_prefix_paid_once"],
                "saved_tokens": b["saved_tokens"],
                "per_step_shared_share": b["per_step_shared_share"],
                "active_step_count": b["active_step_count"],
                "absence_claimable": False,
            }
            for b in report["shared_prefix_batches"]
        ],
        "absence_claimable": False,
    }


def project_to_patchbay_session_annotations(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified slot assignments and shared-prefix batches to ``patchbay_session_graph`` annotations."""
    _verify_report_internal_consistency(report)
    return {
        "schema": "slot_protection.patchbay_annotations/1",
        "case_id": report["case_id"],
        "verdict": report["verdict"],
        "contradictions": list(report["contradictions"]),
        "primary_main_slot_id": report["primary_main_slot_id"],
        "main_protected": report["main_protected"],
        "main_evictions_by_side": report["main_evictions_by_side"],
        "node_slot_assignments": [
            {
                "request_id": r["request_id"],
                "session_id": r["session_id"],
                "effective_role": r["effective_role"],
                "assigned_slot_id": r["assigned_slot_id"],
                "outcome": r["outcome"],
                "batch_id": r["batch_id"],
                "reclassified": r["reclassified"],
                "absence_claimable": False,
            }
            for r in report["request_results"]
        ],
        "shared_prefix_groups": [
            {
                "batch_id": b["batch_id"],
                "prefix_id": b["prefix_id"],
                "prefix_digest": b["prefix_digest"],
                "active_step_count": b["active_step_count"],
                "per_step_shared_share": b["per_step_shared_share"],
                "saved_tokens": b["saved_tokens"],
                "absence_claimable": False,
            }
            for b in report["shared_prefix_batches"]
        ],
        "absence_claimable": False,
    }
