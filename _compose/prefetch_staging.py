"""DAG lookahead / prefetch staging with waste accounting & staleness checks (Strata #5).

Concept mined from ``Niko1221/Strata`` (``strata-mining-2026-12-26.md`` #5):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no engine adopted. All DAG steps, declared needs, staging candidates,
  ingestion sizes, and policies are parsed strictly as inert JSON data and are
  NEVER executed.
- Prefetch only from declared needs of the next DAG step(s), strictly bounded
  by count, item size, total size, and staging time. Staged items are inert
  data only; executable staging, secret/export surface widening, and
  confinement escapes fail closed.
- Waste accounting is strictly derived from unique ``(target_step_id,
  resource_ref)`` item audits (caller-supplied hit/waste counts or rates are
  rejected as unknown keys). Below the floored Wilson interval lower bound on
  hit rate (or below the minimum sample floor), prefetch is declaredly disabled
  for that recipe/class.
- Staleness: staged input whose digest changes before use (or whose record age
  exceeds ``max_record_age_seconds``) is discarded and recorded as
  ``stale_discarded`` — never used silently.
- Chunked ingestion: threshold-gated fast path declared in ``ingestion_plan``;
  below threshold uses ``standard`` path, with identical staging verdicts.
- Shape over label: steps labelled ``prefetchable`` without declared needs
  stage nothing and name a contradiction; favourable labels on stale, unused,
  unsealed, or undeclared items contradict shape.
- Policy floors: unknown keys at every level block (including ``prefetch_all``,
  ``ignore_waste``, ``trust_staged``); ``policy=None`` applies bounded defaults;
  null policy fields, bool-as-int, string-bools, non-finite floats, and huge
  integers block fail-closed.
- Unkeyed SHA-256 seals (``pfst:``, ``pfer:``) provide tamper-evidence against
  accidental edits and inconsistent re-seals, not keyed cryptographic
  signatures. Seal presence is part of measured/hit shape (missing/null
  ``item_seal`` is never counted as a hit). Every no-source surface (``verify``,
  KG export, and both projections) cross-checks summary counts, byte totals,
  hit rate, interval, and verdict against per-item ``item_audits`` and rejects
  disagreements.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, step
  audit, item audit, ingestion plan, projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

POLICY_SCHEMA = "prefetch_staging.policy/1"
STEP_SCHEMA = "prefetch_staging.step/1"
ITEM_SCHEMA = "prefetch_staging.item/1"
EVALUATION_SCHEMA = "prefetch_staging.evaluation/1"
KG_TRIPLES_SCHEMA = "prefetch_staging.kg_triples/1"

ITEM_SEAL_PREFIX = "pfst:"
EVALUATION_SEAL_PREFIX = "pfer:"

VERDICTS: tuple[str, ...] = (
    "enabled_paying",
    "disabled_low_payoff",
    "insufficient_sample",
    "no_declared_needs",
    "no_staging",
    "incomplete",
    "unknown",
)

ITEM_STATUSES: tuple[str, ...] = (
    "staged_used_hit",
    "staged_unused_waste",
    "stale_discarded",
    "unsealed_not_used",
    "missing_use_digest_unknown",
    "duplicate_resource_no_credit",
    "not_staged_undeclared",
)

WIRED_SURFACES: tuple[str, ...] = (
    "dag_runner_lookahead",
    "knowledge_mount_prefetch",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_gpu_expert_prefetch",
    "live_network_http_prefetch",
    "live_tool_subprocess_prewarm",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "prefetchable",
        "hit",
        "paying",
        "fresh",
        "current",
        "trusted",
        "optimal",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "whole_fleet",
        "all_recipes",
        "all_surfaces",
        "full",
        "fleet_wide",
    }
)
EXPORT_SURFACE_RANK: dict[str, int] = {
    "local_only": 0,
    "internal_pipe": 1,
    "workspace_read": 2,
    "external_egress": 3,
}
FORBIDDEN_PATH_TOKENS: tuple[str, ...] = (
    "brain harness",
    ".env",
    ".git-credentials",
    "id_rsa",
    "../",
    "..\\",
)

PREFETCH_STAGING_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (pfst:/pfer:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures.",
    "Recorded staging items, digests, timings, and usage flags are provenance claims, not live OS/hardware execution attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, step audit, item audit, ingestion plan, projection, and KG triple; unknown or unsealed staging never implies safe/absent/unrestricted.",
    "Staged items are inert data only and are never executed; confinement remains unchanged.",
    "Offline/fixture scope only; live_gpu_expert_prefetch, live_network_http_prefetch, and live_tool_subprocess_prewarm are de-scoped pending a live-probing bounds decision.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_ITEM_SEAL_RX = re.compile(r"^pfst:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^pfer:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_SAFE_INT = 1_000_000_000
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_STEPS = 256
MAX_ITEMS = 1_000
MAX_NEEDS_PER_STEP = 256

MAX_ITEMS_FLOOR = 1
MAX_ITEMS_CEILING = 1_000
MAX_ITEM_BYTES_FLOOR = 1
MAX_ITEM_BYTES_CEILING = 16 * 1024 * 1024
MAX_TOTAL_BYTES_FLOOR = 1
MAX_TOTAL_BYTES_CEILING = 64 * 1024 * 1024
MAX_STAGING_MS_FLOOR = 1
MAX_STAGING_MS_CEILING = 60_000
MIN_STAGED_CASES_FLOOR = 5
MIN_STAGED_CASES_CEILING = 100_000
MIN_PAYOFF_LB_FLOOR = 0.30
MIN_PAYOFF_LB_CEILING = 1.0
CHUNK_THRESHOLD_FLOOR = 1
CHUNK_THRESHOLD_CEILING = 16 * 1024 * 1024
CHUNK_SIZE_FLOOR = 1
CHUNK_SIZE_CEILING = 4 * 1024 * 1024
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 31_536_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_items": 16,
    "max_item_bytes": 1_048_576,
    "max_total_bytes": 4 * 1024 * 1024,
    "max_staging_ms": 5_000,
    "min_staged_cases": 5,
    "min_payoff_lower_bound": 0.30,
    "chunk_threshold_bytes": 65_536,
    "chunk_size_bytes": 16_384,
    "max_record_age_seconds": 86_400,
    "require_declared_needs": True,
    "allow_execution": False,
    "allow_stale_use": False,
    "allow_surface_widening": False,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

ALLOWED_STEP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "step_id",
        "step_index",
        "is_next_step",
        "declared_needs",
        "allowed_export_surface",
        "confinement_scope",
        "declared_label",
    }
)
ALLOWED_ITEM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "item_id",
        "target_step_id",
        "resource_ref",
        "size_bytes",
        "staging_ms",
        "digest_at_stage",
        "digest_at_use",
        "used",
        "is_executable",
        "has_secret_material",
        "export_surface",
        "confinement_scope",
        "recorded_at_utc",
        "declared_label",
        "source_surface",
        "fleet_id",
        "capability_id",
        "recipe_id",
        "item_seal",
    }
)
REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "case_id",
        "recipe_id",
        "recipe_class",
        "surface",
        "fleet_id",
        "capability_id",
        "as_of_utc",
        "policy",
        "verdict",
        "prefetch_enabled",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "step_count",
        "total_declared_needs",
        "candidate_count",
        "staged_count",
        "used_count",
        "unused_count",
        "stale_discarded_count",
        "unsealed_count",
        "missing_use_digest_count",
        "duplicate_no_credit_count",
        "undeclared_not_staged_count",
        "waste_count",
        "total_staged_bytes",
        "used_bytes",
        "waste_bytes",
        "total_staging_ms",
        "hit_rate",
        "hit_rate_interval",
        "ingestion_plan",
        "step_audits",
        "item_audits",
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

_WILSON_Z_95 = 1.959963984540054


class PrefetchStagingFailure(ValueError):
    """Fail-closed error for invalid schema, policy floor, confinement, budget, seal, or replay violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _normalize_resource_key(ref: str) -> str:
    """Collapse case and separator variants so cross-step/near-duplicate resource copies cannot inflate hits."""
    return re.sub(r"[^a-z0-9]", "", ref.lower())


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise PrefetchStagingFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise PrefetchStagingFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise PrefetchStagingFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise PrefetchStagingFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except PrefetchStagingFailure:
        raise
    except Exception as exc:
        raise PrefetchStagingFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise PrefetchStagingFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise PrefetchStagingFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise PrefetchStagingFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _require_strict_float(val: Any, field: str, *, lo: float, hi: float) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise PrefetchStagingFailure("type_error", f"{field} must be a strict finite number (got {type(val).__name__})")
    f = float(val)
    if not math.isfinite(f):
        raise PrefetchStagingFailure("non_finite_number", f"{field} must be finite")
    if f < lo or f > hi:
        raise PrefetchStagingFailure("out_of_bounds", f"{field}={f} outside [{lo}, {hi}]")
    return round(f, 9)


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise PrefetchStagingFailure(
            "invalid_identifier",
            f"{field} must match strict ASCII identifier pattern (no homoglyphs/whitespace/control chars)",
        )
    low = val.lower()
    for tok in FORBIDDEN_PATH_TOKENS:
        if tok in low:
            raise PrefetchStagingFailure("confinement_escape_blocked", f"{field} contains forbidden path token {tok!r}")
    return val


def _check_label_opt(val: Any, field: str) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > 128:
        raise PrefetchStagingFailure("type_error", f"{field} must be a non-empty str (<=128 chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise PrefetchStagingFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_digest(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _DIGEST_RX.match(val):
        raise PrefetchStagingFailure("invalid_digest", f"{field} must match 'sha256:<64 lowercase hex>'")
    return val


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise PrefetchStagingFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise PrefetchStagingFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def wilson_interval(successes: int, total: int) -> dict[str, float] | None:
    """Deterministic 95% Wilson score interval for hit rate."""
    if total <= 0:
        return None
    z = _WILSON_Z_95
    z2 = z * z
    p = successes / total
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return {
        "lower": round(max(0.0, center - half), 6),
        "upper": round(min(1.0, center + half), 6),
        "confidence_level": 0.95,
    }


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy applies bounded defaults; unknown keys and weakened floors block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise PrefetchStagingFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise PrefetchStagingFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise PrefetchStagingFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise PrefetchStagingFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    max_items = _require_strict_int(
        policy.get("max_items", DEFAULT_POLICY["max_items"]),
        "policy.max_items",
        lo=MAX_ITEMS_FLOOR,
        hi=MAX_ITEMS_CEILING,
    )
    max_item_bytes = _require_strict_int(
        policy.get("max_item_bytes", DEFAULT_POLICY["max_item_bytes"]),
        "policy.max_item_bytes",
        lo=MAX_ITEM_BYTES_FLOOR,
        hi=MAX_ITEM_BYTES_CEILING,
    )
    max_total_bytes = _require_strict_int(
        policy.get("max_total_bytes", DEFAULT_POLICY["max_total_bytes"]),
        "policy.max_total_bytes",
        lo=MAX_TOTAL_BYTES_FLOOR,
        hi=MAX_TOTAL_BYTES_CEILING,
    )
    if max_item_bytes > max_total_bytes:
        raise PrefetchStagingFailure(
            "contradictory_bounds",
            f"policy.max_item_bytes ({max_item_bytes}) > policy.max_total_bytes ({max_total_bytes})",
        )
    max_staging_ms = _require_strict_int(
        policy.get("max_staging_ms", DEFAULT_POLICY["max_staging_ms"]),
        "policy.max_staging_ms",
        lo=MAX_STAGING_MS_FLOOR,
        hi=MAX_STAGING_MS_CEILING,
    )
    min_staged_cases = _require_strict_int(
        policy.get("min_staged_cases", DEFAULT_POLICY["min_staged_cases"]),
        "policy.min_staged_cases",
        lo=MIN_STAGED_CASES_FLOOR,
        hi=MIN_STAGED_CASES_CEILING,
    )
    min_payoff_lb = _require_strict_float(
        policy.get("min_payoff_lower_bound", DEFAULT_POLICY["min_payoff_lower_bound"]),
        "policy.min_payoff_lower_bound",
        lo=MIN_PAYOFF_LB_FLOOR,
        hi=MIN_PAYOFF_LB_CEILING,
    )
    chunk_threshold = _require_strict_int(
        policy.get("chunk_threshold_bytes", DEFAULT_POLICY["chunk_threshold_bytes"]),
        "policy.chunk_threshold_bytes",
        lo=CHUNK_THRESHOLD_FLOOR,
        hi=CHUNK_THRESHOLD_CEILING,
    )
    chunk_size = _require_strict_int(
        policy.get("chunk_size_bytes", DEFAULT_POLICY["chunk_size_bytes"]),
        "policy.chunk_size_bytes",
        lo=CHUNK_SIZE_FLOOR,
        hi=CHUNK_SIZE_CEILING,
    )
    max_age = _require_strict_int(
        policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
        "policy.max_record_age_seconds",
        lo=MAX_RECORD_AGE_FLOOR,
        hi=MAX_RECORD_AGE_CEILING,
    )

    for bkey, required in (
        ("require_declared_needs", True),
        ("allow_execution", False),
        ("allow_stale_use", False),
        ("allow_surface_widening", False),
    ):
        bval = _require_strict_bool(policy.get(bkey, required), f"policy.{bkey}")
        if bval is not required:
            raise PrefetchStagingFailure(
                "policy_floor_violation",
                f"policy.{bkey} cannot be weakened to {bval!r} (required {required!r})",
            )

    return {
        "schema": POLICY_SCHEMA,
        "max_items": max_items,
        "max_item_bytes": max_item_bytes,
        "max_total_bytes": max_total_bytes,
        "max_staging_ms": max_staging_ms,
        "min_staged_cases": min_staged_cases,
        "min_payoff_lower_bound": min_payoff_lb,
        "chunk_threshold_bytes": chunk_threshold,
        "chunk_size_bytes": chunk_size,
        "max_record_age_seconds": max_age,
        "require_declared_needs": True,
        "allow_execution": False,
        "allow_stale_use": False,
        "allow_surface_widening": False,
    }


def compute_item_seal(record: Mapping[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "item_seal"}
    return f"{ITEM_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVALUATION_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def plan_chunked_ingestion(
    payload_bytes: int,
    *,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Declare threshold-gated chunked ingestion path; verdicts stay identical above/below threshold."""
    eff_policy = validate_policy(policy)
    size = _require_strict_int(payload_bytes, "payload_bytes", lo=0, hi=MAX_SAFE_INT)
    threshold = eff_policy["chunk_threshold_bytes"]
    csize = eff_policy["chunk_size_bytes"]
    if size < threshold:
        path = "standard"
        fast_path = False
        chunk_count = 1 if size > 0 else 0
    else:
        path = "chunked_fast_path"
        fast_path = True
        chunk_count = math.ceil(size / csize)
    return {
        "path": path,
        "fast_path_used": fast_path,
        "payload_bytes": size,
        "chunk_threshold_bytes": threshold,
        "chunk_size_bytes": csize,
        "chunk_count": chunk_count,
        "absence_claimable": False,
    }


def build_step_spec(
    *,
    step_id: str,
    step_index: int = 0,
    is_next_step: bool = True,
    declared_needs: Sequence[str] | None = None,
    allowed_export_surface: str = "internal_pipe",
    confinement_scope: str = "workspace_read",
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Construct a canonical ``prefetch_staging.step/1`` specification."""
    sid = _check_clean_id(step_id, "step_id")
    sidx = _require_strict_int(step_index, "step_index", lo=0, hi=MAX_STEPS)
    is_next = _require_strict_bool(is_next_step, "is_next_step")
    if allowed_export_surface not in EXPORT_SURFACE_RANK:
        raise PrefetchStagingFailure("invalid_export_surface", f"Unknown export surface {allowed_export_surface!r}")
    cscope = _check_clean_id(confinement_scope, "confinement_scope")
    needs_list: list[str] = []
    if declared_needs is not None:
        if not isinstance(declared_needs, Sequence) or isinstance(declared_needs, (str, bytes)):
            raise PrefetchStagingFailure("type_error", "declared_needs must be a list or null")
        seen: set[str] = set()
        for n in declared_needs:
            cn = _check_clean_id(n, "declared_needs[]")
            if cn not in seen:
                seen.add(cn)
                needs_list.append(cn)
        needs_list.sort()
    lbl = _check_label_opt(declared_label, "declared_label")
    return {
        "schema": STEP_SCHEMA,
        "step_id": sid,
        "step_index": sidx,
        "is_next_step": is_next,
        "declared_needs": needs_list,
        "allowed_export_surface": allowed_export_surface,
        "confinement_scope": cscope,
        "declared_label": lbl,
    }


def build_staging_item(
    *,
    item_id: str,
    target_step_id: str,
    resource_ref: str,
    size_bytes: int,
    staging_ms: int,
    digest_at_stage: str,
    digest_at_use: str | None = None,
    used: bool = False,
    is_executable: bool = False,
    has_secret_material: bool = False,
    export_surface: str = "internal_pipe",
    confinement_scope: str = "workspace_read",
    recorded_at_utc: str,
    declared_label: str | None = None,
    source_surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
    recipe_id: str | None = None,
) -> dict[str, Any]:
    """Construct and seal a canonical ``prefetch_staging.item/1`` record (data only, never executed)."""
    iid = _check_clean_id(item_id, "item_id")
    tsid = _check_clean_id(target_step_id, "target_step_id")
    rref = _check_clean_id(resource_ref, "resource_ref")
    sz = _require_strict_int(size_bytes, "size_bytes", lo=0, hi=MAX_ITEM_BYTES_CEILING)
    sms = _require_strict_int(staging_ms, "staging_ms", lo=0, hi=MAX_STAGING_MS_CEILING)
    d_stage = _check_digest(digest_at_stage, "digest_at_stage")
    d_use = _check_digest(digest_at_use, "digest_at_use") if digest_at_use is not None else None
    used_b = _require_strict_bool(used, "used")
    exec_b = _require_strict_bool(is_executable, "is_executable")
    sec_b = _require_strict_bool(has_secret_material, "has_secret_material")
    if export_surface not in EXPORT_SURFACE_RANK:
        raise PrefetchStagingFailure("invalid_export_surface", f"Unknown export_surface {export_surface!r}")
    cscope = _check_clean_id(confinement_scope, "confinement_scope")
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    lbl = _check_label_opt(declared_label, "declared_label")
    surf = _check_clean_id(source_surface, "source_surface") if source_surface is not None else None
    flt = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None
    rid = _check_clean_id(recipe_id, "recipe_id") if recipe_id is not None else None

    rec: dict[str, Any] = {
        "schema": ITEM_SCHEMA,
        "item_id": iid,
        "target_step_id": tsid,
        "resource_ref": rref,
        "size_bytes": sz,
        "staging_ms": sms,
        "digest_at_stage": d_stage,
        "digest_at_use": d_use,
        "used": used_b,
        "is_executable": exec_b,
        "has_secret_material": sec_b,
        "export_surface": export_surface,
        "confinement_scope": cscope,
        "recorded_at_utc": recorded_at_utc,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "recipe_id": rid,
    }
    rec["item_seal"] = compute_item_seal(rec)
    return rec


def _validate_step_raw(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise PrefetchStagingFailure("type_error", f"steps[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_STEP_KEYS)
    if unknown:
        raise PrefetchStagingFailure("unknown_key", f"Unknown key(s) in steps[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != STEP_SCHEMA:
        raise PrefetchStagingFailure("invalid_schema", f"steps[{idx}].schema must be {STEP_SCHEMA!r}")
    if "step_id" not in raw or raw["step_id"] is None:
        raise PrefetchStagingFailure("missing_field", f"steps[{idx}] missing step_id")
    sid = _check_clean_id(raw["step_id"], f"steps[{idx}].step_id")
    sidx = _require_strict_int(raw.get("step_index", idx), f"steps[{idx}].step_index", lo=0, hi=MAX_STEPS)
    is_next = _require_strict_bool(raw.get("is_next_step", True), f"steps[{idx}].is_next_step")
    exp_surf = raw.get("allowed_export_surface", "internal_pipe")
    if not isinstance(exp_surf, str) or exp_surf not in EXPORT_SURFACE_RANK:
        raise PrefetchStagingFailure("invalid_export_surface", f"steps[{idx}].allowed_export_surface invalid: {exp_surf!r}")
    cscope = _check_clean_id(raw.get("confinement_scope", "workspace_read"), f"steps[{idx}].confinement_scope")
    raw_needs = raw.get("declared_needs")
    needs_list: list[str] = []
    if raw_needs is not None:
        if not isinstance(raw_needs, Sequence) or isinstance(raw_needs, (str, bytes)):
            raise PrefetchStagingFailure("type_error", f"steps[{idx}].declared_needs must be a list or null")
        if len(raw_needs) > MAX_NEEDS_PER_STEP:
            raise PrefetchStagingFailure("out_of_bounds", f"steps[{idx}].declared_needs exceeds {MAX_NEEDS_PER_STEP}")
        seen: set[str] = set()
        for n in raw_needs:
            cn = _check_clean_id(n, f"steps[{idx}].declared_needs[]")
            if cn not in seen:
                seen.add(cn)
                needs_list.append(cn)
        needs_list.sort()
    lbl = _check_label_opt(raw.get("declared_label"), f"steps[{idx}].declared_label")
    return {
        "step_id": sid,
        "step_index": sidx,
        "is_next_step": is_next,
        "declared_needs": needs_list,
        "allowed_export_surface": exp_surf,
        "confinement_scope": cscope,
        "declared_label": lbl,
    }


def _validate_item_raw(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise PrefetchStagingFailure("type_error", f"staging_items[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_ITEM_KEYS)
    if unknown:
        raise PrefetchStagingFailure("unknown_key", f"Unknown key(s) in staging_items[{idx}]: {unknown}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != ITEM_SCHEMA:
        raise PrefetchStagingFailure("invalid_schema", f"staging_items[{idx}].schema must be {ITEM_SCHEMA!r}")
    for req_k in ("item_id", "target_step_id", "resource_ref", "size_bytes", "staging_ms", "digest_at_stage", "recorded_at_utc"):
        if req_k not in raw or raw[req_k] is None:
            raise PrefetchStagingFailure("missing_field", f"staging_items[{idx}] missing required non-null field {req_k!r}")

    item_seal_present = False
    if "item_seal" in raw and raw["item_seal"] is not None:
        seal = raw["item_seal"]
        if not isinstance(seal, str) or not _ITEM_SEAL_RX.match(seal):
            raise PrefetchStagingFailure("invalid_item_seal", f"staging_items[{idx}].item_seal malformed")
        if compute_item_seal(raw) != seal:
            raise PrefetchStagingFailure("forged_item_seal", f"staging_items[{idx}].item_seal mismatch against canonical body")
        item_seal_present = True

    iid = _check_clean_id(raw["item_id"], f"staging_items[{idx}].item_id")
    tsid = _check_clean_id(raw["target_step_id"], f"staging_items[{idx}].target_step_id")
    rref = _check_clean_id(raw["resource_ref"], f"staging_items[{idx}].resource_ref")
    sz = _require_strict_int(raw["size_bytes"], f"staging_items[{idx}].size_bytes", lo=0, hi=MAX_SAFE_INT)
    sms = _require_strict_int(raw["staging_ms"], f"staging_items[{idx}].staging_ms", lo=0, hi=MAX_SAFE_INT)
    d_stage = _check_digest(raw["digest_at_stage"], f"staging_items[{idx}].digest_at_stage")
    d_use = _check_digest(raw["digest_at_use"], f"staging_items[{idx}].digest_at_use") if raw.get("digest_at_use") is not None else None
    used_b = _require_strict_bool(raw.get("used", False), f"staging_items[{idx}].used")
    exec_b = _require_strict_bool(raw.get("is_executable", False), f"staging_items[{idx}].is_executable")
    sec_b = _require_strict_bool(raw.get("has_secret_material", False), f"staging_items[{idx}].has_secret_material")

    if exec_b is True:
        raise PrefetchStagingFailure(
            "executable_staging_blocked",
            f"staging_items[{idx}] ({iid}) attempts to execute staged content (staged items are data only)",
        )
    if sec_b is True:
        raise PrefetchStagingFailure(
            "secret_surface_widening_blocked",
            f"staging_items[{idx}] ({iid}) carries secret material and cannot be prefetched",
        )

    exp_surf = raw.get("export_surface", "internal_pipe")
    if not isinstance(exp_surf, str) or exp_surf not in EXPORT_SURFACE_RANK:
        raise PrefetchStagingFailure("invalid_export_surface", f"staging_items[{idx}].export_surface invalid: {exp_surf!r}")
    cscope = _check_clean_id(raw.get("confinement_scope", "workspace_read"), f"staging_items[{idx}].confinement_scope")
    rec_dt = parse_iso_utc(raw["recorded_at_utc"], f"staging_items[{idx}].recorded_at_utc")
    lbl = _check_label_opt(raw.get("declared_label"), f"staging_items[{idx}].declared_label")
    surf = _check_clean_id(raw["source_surface"], f"staging_items[{idx}].source_surface") if raw.get("source_surface") is not None else None
    flt = _check_clean_id(raw["fleet_id"], f"staging_items[{idx}].fleet_id") if raw.get("fleet_id") is not None else None
    cap = _check_clean_id(raw["capability_id"], f"staging_items[{idx}].capability_id") if raw.get("capability_id") is not None else None
    rid = _check_clean_id(raw["recipe_id"], f"staging_items[{idx}].recipe_id") if raw.get("recipe_id") is not None else None

    return {
        "item_id": iid,
        "target_step_id": tsid,
        "resource_ref": rref,
        "size_bytes": sz,
        "staging_ms": sms,
        "digest_at_stage": d_stage,
        "digest_at_use": d_use,
        "used": used_b,
        "export_surface": exp_surf,
        "confinement_scope": cscope,
        "recorded_at_utc": raw["recorded_at_utc"],
        "_recorded_dt": rec_dt,
        "declared_label": lbl,
        "source_surface": surf,
        "fleet_id": flt,
        "capability_id": cap,
        "recipe_id": rid,
        "item_seal_present": item_seal_present,
    }


def evaluate_prefetch_staging(
    *,
    case_id: str | None = None,
    recipe_id: str | None = None,
    recipe_class: str | None = "default_class",
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-default",
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    steps: Sequence[Mapping[str, Any]] | None = None,
    staging_items: Sequence[Mapping[str, Any]] | None = None,
    ingestion_bytes: int | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate bounded DAG lookahead staging, waste accounting, staleness, and payoff gating."""
    eff_policy = validate_policy(policy)
    reasons: list[str] = []
    contradictions: list[str] = []

    if case_id is None:
        eff_case = "unnamed-case"
        reasons.append("missing_case_id")
    else:
        eff_case = _check_clean_id(case_id, "case_id")

    if recipe_id is None:
        eff_recipe = "unknown"
        reasons.append("missing_recipe_id")
    else:
        eff_recipe = _check_clean_id(recipe_id, "recipe_id")

    eff_rclass = _check_clean_id(recipe_class, "recipe_class") if recipe_class is not None else "unknown"

    if surface is None:
        eff_surface = "unknown"
        reasons.append("missing_surface")
    else:
        eff_surface = _check_clean_id(surface, "surface")
        if eff_surface not in VALID_SURFACES:
            raise PrefetchStagingFailure("unsupported_surface", f"Unsupported surface {eff_surface!r}")

    if fleet_id is None:
        eff_fleet = "unknown"
        reasons.append("missing_fleet_id")
    else:
        eff_fleet = _check_clean_id(fleet_id, "fleet_id")

    eff_cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None
    eff_label = _check_label_opt(declared_label, "declared_label")
    eff_scope = _check_label_opt(declared_scope, "declared_scope")

    as_of_dt: datetime | None = None
    if as_of_utc is None:
        reasons.append("missing_as_of_utc")
    else:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")

    if ingestion_bytes is not None:
        eff_ing_bytes = _require_strict_int(ingestion_bytes, "ingestion_bytes", lo=0, hi=MAX_SAFE_INT)
    else:
        eff_ing_bytes = None

    # Validate steps strictly before any early return.
    if steps is None:
        step_list: list[dict[str, Any]] = []
        reasons.append("missing_steps")
    elif not isinstance(steps, Sequence) or isinstance(steps, (str, bytes)):
        raise PrefetchStagingFailure("type_error", "steps must be a list or null")
    else:
        if len(steps) > MAX_STEPS:
            raise PrefetchStagingFailure("out_of_bounds", f"steps exceeds MAX_STEPS={MAX_STEPS}")
        step_list = [_validate_step_raw(s, idx) for idx, s in enumerate(steps)]
        if not step_list:
            reasons.append("empty_steps")

    seen_sids: set[str] = set()
    seen_sids_lower: set[str] = set()
    step_by_id: dict[str, dict[str, Any]] = {}
    for st in step_list:
        sid = st["step_id"]
        if sid in seen_sids or sid.lower() in seen_sids_lower:
            raise PrefetchStagingFailure("duplicate_step_id", f"Duplicate or case-colliding step_id: {sid!r}")
        seen_sids.add(sid)
        seen_sids_lower.add(sid.lower())
        step_by_id[sid] = st

    # Validate staging items strictly before any early return.
    if staging_items is None:
        item_list: list[dict[str, Any]] = []
        reasons.append("missing_staging_items")
    elif not isinstance(staging_items, Sequence) or isinstance(staging_items, (str, bytes)):
        raise PrefetchStagingFailure("type_error", "staging_items must be a list or null")
    else:
        if len(staging_items) > MAX_ITEMS:
            raise PrefetchStagingFailure("out_of_bounds", f"staging_items exceeds MAX_ITEMS={MAX_ITEMS}")
        item_list = [_validate_item_raw(it, idx) for idx, it in enumerate(staging_items)]

    # Reject duplicate item_id, duplicate (target_step_id, resource_ref) (including case variants), and cross-context replays.
    seen_iids: set[str] = set()
    seen_iids_lower: set[str] = set()
    seen_target_refs: set[tuple[str, str]] = set()
    seen_target_refs_lower: set[tuple[str, str]] = set()
    for it in item_list:
        iid = it["item_id"]
        if iid in seen_iids or iid.lower() in seen_iids_lower:
            raise PrefetchStagingFailure("duplicate_item_id", f"Duplicate or case-colliding item_id: {iid!r}")
        seen_iids.add(iid)
        seen_iids_lower.add(iid.lower())

        tkey = (it["target_step_id"], it["resource_ref"])
        lkey = (it["target_step_id"].lower(), it["resource_ref"].lower())
        if tkey in seen_target_refs or lkey in seen_target_refs_lower:
            raise PrefetchStagingFailure(
                "duplicate_staging_item",
                f"Duplicate staging for (target_step_id, resource_ref)={tkey!r} (cannot count multiple hits)",
            )
        seen_target_refs.add(tkey)
        seen_target_refs_lower.add(lkey)

        if eff_surface != "unknown" and it["source_surface"] is not None and it["source_surface"] != eff_surface:
            raise PrefetchStagingFailure(
                "cross_surface_replay",
                f"item {iid!r} bound to surface {it['source_surface']!r}, cannot replay on {eff_surface!r}",
            )
        if eff_fleet != "unknown" and it["fleet_id"] is not None and it["fleet_id"] != eff_fleet:
            raise PrefetchStagingFailure(
                "cross_fleet_replay",
                f"item {iid!r} bound to fleet {it['fleet_id']!r}, cannot replay on {eff_fleet!r}",
            )
        if eff_cap is not None and it["capability_id"] is not None and it["capability_id"] != eff_cap:
            raise PrefetchStagingFailure(
                "cross_capability_replay",
                f"item {iid!r} bound to capability {it['capability_id']!r}, cannot replay on {eff_cap!r}",
            )
        if eff_recipe != "unknown" and it["recipe_id"] is not None and it["recipe_id"] != eff_recipe:
            raise PrefetchStagingFailure(
                "cross_recipe_replay",
                f"item {iid!r} bound to recipe {it['recipe_id']!r}, cannot replay on {eff_recipe!r}",
            )

    # Early incomplete exit when key metadata is absent.
    if as_of_dt is None or eff_surface == "unknown" or eff_fleet == "unknown" or eff_recipe == "unknown":
        if eff_scope is not None and eff_scope.lower() in FLEET_WHOLE_SCOPES:
            contradictions.append("subset_presented_as_fleet_whole")
        if eff_label is not None and eff_label.lower() in FAVOURABLE_LABELS:
            contradictions.append(f"case:{eff_case}:favourable_label_{eff_label}_contradicts_incomplete")
        ing_plan = plan_chunked_ingestion(eff_ing_bytes if eff_ing_bytes is not None else 0, policy=eff_policy)
        rep: dict[str, Any] = {
            "schema": EVALUATION_SCHEMA,
            "case_id": eff_case,
            "recipe_id": eff_recipe,
            "recipe_class": eff_rclass,
            "surface": eff_surface,
            "fleet_id": eff_fleet,
            "capability_id": eff_cap,
            "as_of_utc": as_of_utc,
            "policy": eff_policy,
            "verdict": "incomplete",
            "prefetch_enabled": False,
            "reasons": sorted(set(reasons)),
            "contradictions": sorted(set(contradictions)),
            "label_contradicts_shape": bool(contradictions),
            "declared_label": eff_label,
            "declared_scope": eff_scope,
            "fleet_wide_verified": False,
            "step_count": len(step_list),
            "total_declared_needs": sum(len(s["declared_needs"]) for s in step_list),
            "candidate_count": 0,
            "staged_count": 0,
            "used_count": 0,
            "unused_count": 0,
            "stale_discarded_count": 0,
            "unsealed_count": 0,
            "missing_use_digest_count": 0,
            "duplicate_no_credit_count": 0,
            "undeclared_not_staged_count": 0,
            "waste_count": 0,
            "total_staged_bytes": 0,
            "used_bytes": 0,
            "waste_bytes": 0,
            "total_staging_ms": 0,
            "hit_rate": None,
            "hit_rate_interval": None,
            "ingestion_plan": ing_plan,
            "step_audits": [],
            "item_audits": [],
            "wired_surfaces": list(WIRED_SURFACES),
            "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
            "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
            "limitations": list(PREFETCH_STAGING_LIMITATIONS),
            "seals_are_unkeyed_tamper_evidence": True,
            "records_are_claims_not_attestation": True,
            "absence_claimable": False,
        }
        rep["evaluation_seal"] = compute_evaluation_seal(rep)
        return rep

    # Deterministic sorting (order-independent under input shuffling).
    steps_sorted = sorted(step_list, key=lambda s: (s["step_index"], s["step_id"]))
    items_sorted = sorted(item_list, key=lambda it: (it["target_step_id"], it["resource_ref"], it["item_id"]))

    # Audit items against step declared needs, confinement, export surface, bounds, seal presence, and staleness.
    item_audits: list[dict[str, Any]] = []
    staged_per_step: dict[str, int] = {s["step_id"]: 0 for s in steps_sorted}
    credited_hit_resources: set[str] = set()
    staged_count = 0
    total_staged_bytes = 0
    total_staging_ms = 0

    for it in items_sorted:
        iid = it["item_id"]
        tsid = it["target_step_id"]
        rref = it["resource_ref"]
        age_s = (as_of_dt - it["_recorded_dt"]).total_seconds()
        if age_s < -MAX_FUTURE_SKEW_SECONDS:
            raise PrefetchStagingFailure(
                "future_timestamp",
                f"item {iid!r} recorded_at_utc {it['recorded_at_utc']!r} exceeds as_of_utc",
            )

        target_step = step_by_id.get(tsid)
        if target_step is not None:
            # Confinement and export surface widening checks (fail closed).
            if EXPORT_SURFACE_RANK[it["export_surface"]] > EXPORT_SURFACE_RANK[target_step["allowed_export_surface"]]:
                raise PrefetchStagingFailure(
                    "export_surface_widening_blocked",
                    f"item {iid!r} export_surface {it['export_surface']!r} widens step {tsid!r} allowed {target_step['allowed_export_surface']!r}",
                )
            if it["confinement_scope"] != target_step["confinement_scope"]:
                raise PrefetchStagingFailure(
                    "confinement_scope_mismatch",
                    f"item {iid!r} confinement_scope {it['confinement_scope']!r} != step {tsid!r} {target_step['confinement_scope']!r}",
                )
            in_declared_needs = target_step["is_next_step"] and (rref in target_step["declared_needs"])
        else:
            in_declared_needs = False

        if not in_declared_needs:
            # Never stage items outside declared needs of next DAG step(s).
            if it["declared_label"] is not None and it["declared_label"].lower() in FAVOURABLE_LABELS:
                contradictions.append(f"item:{iid}:favourable_label_{it['declared_label']}_contradicts_not_staged_undeclared")
            if it["used"]:
                contradictions.append(f"item:{iid}:undeclared_item_claimed_used_not_staged")
            item_audits.append(
                {
                    "item_id": iid,
                    "target_step_id": tsid,
                    "resource_ref": rref,
                    "staged": False,
                    "in_declared_needs": False,
                    "item_seal_present": it["item_seal_present"],
                    "stale": False,
                    "stale_reason": None,
                    "effective_used": False,
                    "claimed_used": it["used"],
                    "status": "not_staged_undeclared",
                    "size_bytes": it["size_bytes"],
                    "staging_ms": 0,
                    "digest_at_stage": it["digest_at_stage"],
                    "digest_at_use": it["digest_at_use"],
                    "recorded_at_utc": it["recorded_at_utc"],
                    "declared_label": it["declared_label"],
                    "absence_claimable": False,
                }
            )
            reasons.append("undeclared_need_not_staged")
            continue

        # Bounded staging budget checks (fail closed on unbounded staging).
        if it["size_bytes"] > eff_policy["max_item_bytes"]:
            raise PrefetchStagingFailure(
                "staging_budget_exceeded",
                f"item {iid!r} size_bytes={it['size_bytes']} exceeds max_item_bytes={eff_policy['max_item_bytes']}",
            )
        staged_count += 1
        total_staged_bytes += it["size_bytes"]
        total_staging_ms += it["staging_ms"]
        if staged_count > eff_policy["max_items"]:
            raise PrefetchStagingFailure(
                "staging_budget_exceeded",
                f"staged item count {staged_count} exceeds max_items={eff_policy['max_items']}",
            )
        if total_staged_bytes > eff_policy["max_total_bytes"]:
            raise PrefetchStagingFailure(
                "staging_budget_exceeded",
                f"total_staged_bytes={total_staged_bytes} exceeds max_total_bytes={eff_policy['max_total_bytes']}",
            )
        if total_staging_ms > eff_policy["max_staging_ms"]:
            raise PrefetchStagingFailure(
                "staging_budget_exceeded",
                f"total_staging_ms={total_staging_ms} exceeds max_staging_ms={eff_policy['max_staging_ms']}",
            )

        staged_per_step[tsid] += 1

        # Staleness check (digest changed or expired).
        stale_reason: str | None = None
        if it["digest_at_use"] is not None and it["digest_at_use"] != it["digest_at_stage"]:
            stale_reason = "digest_changed"
        elif age_s > eff_policy["max_record_age_seconds"]:
            stale_reason = "expired"
        is_stale = stale_reason is not None

        if not it["item_seal_present"]:
            status = "unsealed_not_used"
            eff_used = False
            reasons.append("unsealed_item_not_counted_as_hit")
            if it["used"]:
                contradictions.append(f"item:{iid}:unsealed_item_claimed_used_rejected")
        elif is_stale:
            status = "stale_discarded"
            eff_used = False
            reasons.append("stale_staging_discarded")
            if it["used"]:
                contradictions.append(f"item:{iid}:stale_{stale_reason}_cannot_be_used")
        elif it["used"]:
            norm_res = _normalize_resource_key(rref)
            if it["digest_at_use"] is None:
                status = "missing_use_digest_unknown"
                eff_used = False
                reasons.append("missing_digest_at_use_not_hit")
                contradictions.append(f"item:{iid}:missing_digest_at_use_cannot_be_hit")
            elif norm_res in credited_hit_resources:
                status = "duplicate_resource_no_credit"
                eff_used = False
                reasons.append("cross_step_duplicate_resource_no_hit_credit")
                contradictions.append(f"item:{iid}:cross_step_duplicate_resource_no_hit_credit")
            else:
                status = "staged_used_hit"
                eff_used = True
                credited_hit_resources.add(norm_res)
        else:
            status = "staged_unused_waste"
            eff_used = False

        if it["declared_label"] is not None and it["declared_label"].lower() in FAVOURABLE_LABELS:
            if status != "staged_used_hit":
                contradictions.append(f"item:{iid}:favourable_label_{it['declared_label']}_contradicts_{status}")

        item_audits.append(
            {
                "item_id": iid,
                "target_step_id": tsid,
                "resource_ref": rref,
                "staged": True,
                "in_declared_needs": True,
                "item_seal_present": it["item_seal_present"],
                "stale": is_stale,
                "stale_reason": stale_reason,
                "effective_used": eff_used,
                "claimed_used": it["used"],
                "status": status,
                "size_bytes": it["size_bytes"],
                "staging_ms": it["staging_ms"],
                "digest_at_stage": it["digest_at_stage"],
                "digest_at_use": it["digest_at_use"],
                "recorded_at_utc": it["recorded_at_utc"],
                "declared_label": it["declared_label"],
                "absence_claimable": False,
            }
        )

    # Audit steps (shape over label: prefetchable without declared needs stages nothing).
    step_audits: list[dict[str, Any]] = []
    total_declared_needs = 0
    for st in steps_sorted:
        sid = st["step_id"]
        ncnt = len(st["declared_needs"])
        total_declared_needs += ncnt
        if st["declared_label"] is not None and st["declared_label"].lower() in FAVOURABLE_LABELS and ncnt == 0:
            contradictions.append(f"step:{sid}:favourable_label_{st['declared_label']}_contradicts_no_declared_needs")
        step_audits.append(
            {
                "step_id": sid,
                "step_index": st["step_index"],
                "is_next_step": st["is_next_step"],
                "declared_needs_count": ncnt,
                "declared_needs": list(st["declared_needs"]),
                "staged_item_count": staged_per_step[sid],
                "allowed_export_surface": st["allowed_export_surface"],
                "confinement_scope": st["confinement_scope"],
                "declared_label": st["declared_label"],
                "absence_claimable": False,
            }
        )

    # Derive waste/hit counts strictly from item_audits.
    used_count = sum(1 for a in item_audits if a["status"] == "staged_used_hit")
    unused_count = sum(1 for a in item_audits if a["status"] == "staged_unused_waste")
    stale_count = sum(1 for a in item_audits if a["status"] == "stale_discarded")
    unsealed_count = sum(1 for a in item_audits if a["status"] == "unsealed_not_used")
    missing_dig_count = sum(1 for a in item_audits if a["status"] == "missing_use_digest_unknown")
    dup_no_credit_count = sum(1 for a in item_audits if a["status"] == "duplicate_resource_no_credit")
    undeclared_count = sum(1 for a in item_audits if a["status"] == "not_staged_undeclared")
    waste_count = unused_count + stale_count + unsealed_count + missing_dig_count + dup_no_credit_count

    used_bytes = sum(a["size_bytes"] for a in item_audits if a["status"] == "staged_used_hit")
    waste_bytes = sum(
        a["size_bytes"]
        for a in item_audits
        if a["status"] in ("staged_unused_waste", "stale_discarded", "unsealed_not_used", "missing_use_digest_unknown", "duplicate_resource_no_credit")
    )

    hit_rate = round(used_count / staged_count, 6) if staged_count > 0 else None
    hit_interval = wilson_interval(used_count, staged_count) if staged_count > 0 else None

    if total_declared_needs == 0 and steps_sorted:
        verdict = "no_declared_needs"
        prefetch_enabled = False
        reasons.append("no_declared_needs_nothing_staged")
    elif staged_count == 0:
        verdict = "no_staging"
        prefetch_enabled = False
        reasons.append("no_items_staged")
    elif staged_count < eff_policy["min_staged_cases"]:
        verdict = "insufficient_sample"
        prefetch_enabled = False
        reasons.append("staged_count_below_min_staged_cases_floor")
    elif hit_interval is not None and hit_interval["lower"] < eff_policy["min_payoff_lower_bound"]:
        verdict = "disabled_low_payoff"
        prefetch_enabled = False
        reasons.append("hit_rate_interval_lower_below_payoff_floor")
    else:
        verdict = "enabled_paying"
        prefetch_enabled = True
        reasons.append("hit_rate_interval_lower_meets_payoff_floor")

    if eff_scope is not None and eff_scope.lower() in FLEET_WHOLE_SCOPES:
        contradictions.append("subset_presented_as_fleet_whole")
    if eff_label is not None and eff_label.lower() in FAVOURABLE_LABELS:
        if verdict != "enabled_paying" or stale_count > 0 or unsealed_count > 0 or missing_dig_count > 0 or dup_no_credit_count > 0 or undeclared_count > 0:
            contradictions.append(f"case:{eff_case}:favourable_label_{eff_label}_contradicts_{verdict}")

    ing_size = eff_ing_bytes if eff_ing_bytes is not None else total_staged_bytes
    ing_plan = plan_chunked_ingestion(ing_size, policy=eff_policy)

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "case_id": eff_case,
        "recipe_id": eff_recipe,
        "recipe_class": eff_rclass,
        "surface": eff_surface,
        "fleet_id": eff_fleet,
        "capability_id": eff_cap,
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "verdict": verdict,
        "prefetch_enabled": prefetch_enabled,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "step_count": len(step_audits),
        "total_declared_needs": total_declared_needs,
        "candidate_count": len(item_audits),
        "staged_count": staged_count,
        "used_count": used_count,
        "unused_count": unused_count,
        "stale_discarded_count": stale_count,
        "unsealed_count": unsealed_count,
        "missing_use_digest_count": missing_dig_count,
        "duplicate_no_credit_count": dup_no_credit_count,
        "undeclared_not_staged_count": undeclared_count,
        "waste_count": waste_count,
        "total_staged_bytes": total_staged_bytes,
        "used_bytes": used_bytes,
        "waste_bytes": waste_bytes,
        "total_staging_ms": total_staging_ms,
        "hit_rate": hit_rate,
        "hit_rate_interval": hit_interval,
        "ingestion_plan": ing_plan,
        "step_audits": step_audits,
        "item_audits": item_audits,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(PREFETCH_STAGING_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Verify seal, strict types, Item 0.1 seal presence, and Item 0.2 summary-vs-item audit cross-checks."""
    if not isinstance(report, Mapping):
        raise PrefetchStagingFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise PrefetchStagingFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise PrefetchStagingFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise PrefetchStagingFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise PrefetchStagingFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise PrefetchStagingFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise PrefetchStagingFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise PrefetchStagingFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise PrefetchStagingFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    eff_policy = validate_policy(report["policy"])

    item_audits = report["item_audits"]
    step_audits = report["step_audits"]
    if not isinstance(item_audits, list) or not isinstance(step_audits, list):
        raise PrefetchStagingFailure("type_error", "item_audits and step_audits must be lists")

    # Re-derive every summary count, byte total, timing total, hit rate, and Wilson interval from item_audits.
    seen_ids: set[str] = set()
    seen_refs: set[tuple[str, str]] = set()
    seen_hit_resources: set[str] = set()
    staged_cnt = used_cnt = unused_cnt = stale_cnt = unsealed_cnt = missing_dig_cnt = dup_cnt = undeclared_cnt = 0
    tot_bytes = used_bytes = waste_bytes = tot_ms = 0
    for a in item_audits:
        if not isinstance(a, Mapping):
            raise PrefetchStagingFailure("type_error", "item_audits entry must be an object")
        if a.get("absence_claimable") is not False:
            raise PrefetchStagingFailure("absence_claim_violation", "item_audit.absence_claimable must be false")
        iid = a.get("item_id")
        tsid = a.get("target_step_id")
        rref = a.get("resource_ref")
        if not isinstance(iid, str) or not isinstance(tsid, str) or not isinstance(rref, str):
            raise PrefetchStagingFailure("rederivation_mismatch", "item_audit missing string IDs")
        if iid in seen_ids:
            raise PrefetchStagingFailure("rederivation_mismatch", f"Duplicate item_id in item_audits: {iid!r}")
        seen_ids.add(iid)
        tkey = (tsid.lower(), rref.lower())
        if tkey in seen_refs:
            raise PrefetchStagingFailure("rederivation_mismatch", f"Duplicate (target_step_id, resource_ref) in item_audits: {tkey!r}")
        seen_refs.add(tkey)

        sz = a.get("size_bytes")
        sms = a.get("staging_ms")
        if not _is_strict_int(sz) or sz < 0 or not _is_strict_int(sms) or sms < 0:
            raise PrefetchStagingFailure("rederivation_mismatch", "item_audit size_bytes/staging_ms must be non-negative strict ints")

        st = a.get("status")
        if st not in ITEM_STATUSES:
            raise PrefetchStagingFailure("rederivation_mismatch", f"Invalid item_audit status: {st!r}")

        if st == "not_staged_undeclared":
            if a.get("staged") is not False or a.get("effective_used") is not False or a.get("in_declared_needs") is not False:
                raise PrefetchStagingFailure("rederivation_mismatch", "not_staged_undeclared item invariants violated")
            undeclared_cnt += 1
        else:
            if a.get("staged") is not True or a.get("in_declared_needs") is not True:
                raise PrefetchStagingFailure("rederivation_mismatch", f"{st} item must be staged and in_declared_needs")
            staged_cnt += 1
            tot_bytes += sz
            tot_ms += sms
            if st == "staged_used_hit":
                if a.get("item_seal_present") is not True:
                    raise PrefetchStagingFailure("rederivation_mismatch", "staged_used_hit requires item_seal_present=True")
                if a.get("stale") is not False or a.get("effective_used") is not True:
                    raise PrefetchStagingFailure("rederivation_mismatch", "staged_used_hit cannot be stale and must have effective_used=True")
                if a.get("digest_at_use") is None or a.get("digest_at_use") != a.get("digest_at_stage"):
                    raise PrefetchStagingFailure("rederivation_mismatch", "staged_used_hit requires matching non-null digest_at_use")
                norm_res = _normalize_resource_key(rref)
                if norm_res in seen_hit_resources:
                    raise PrefetchStagingFailure("rederivation_mismatch", f"Duplicate normalized resource_ref {rref!r} credited multiple hits")
                seen_hit_resources.add(norm_res)
                used_cnt += 1
                used_bytes += sz
            elif st == "stale_discarded":
                if a.get("stale") is not True or a.get("effective_used") is not False:
                    raise PrefetchStagingFailure("rederivation_mismatch", "stale_discarded must have stale=True and effective_used=False")
                stale_cnt += 1
                waste_bytes += sz
            elif st == "unsealed_not_used":
                if a.get("item_seal_present") is not False or a.get("effective_used") is not False:
                    raise PrefetchStagingFailure("rederivation_mismatch", "unsealed_not_used must have item_seal_present=False and effective_used=False")
                unsealed_cnt += 1
                waste_bytes += sz
            elif st == "missing_use_digest_unknown":
                if a.get("digest_at_use") is not None or a.get("effective_used") is not False:
                    raise PrefetchStagingFailure("rederivation_mismatch", "missing_use_digest_unknown requires null digest_at_use and effective_used=False")
                missing_dig_cnt += 1
                waste_bytes += sz
            elif st == "duplicate_resource_no_credit":
                if a.get("effective_used") is not False:
                    raise PrefetchStagingFailure("rederivation_mismatch", "duplicate_resource_no_credit must have effective_used=False")
                dup_cnt += 1
                waste_bytes += sz
            elif st == "staged_unused_waste":
                if a.get("effective_used") is not False:
                    raise PrefetchStagingFailure("rederivation_mismatch", "staged_unused_waste must have effective_used=False")
                unused_cnt += 1
                waste_bytes += sz

    waste_cnt = unused_cnt + stale_cnt + unsealed_cnt + missing_dig_cnt + dup_cnt
    if (
        len(item_audits) != report["candidate_count"]
        or staged_cnt != report["staged_count"]
        or used_cnt != report["used_count"]
        or unused_cnt != report["unused_count"]
        or stale_cnt != report["stale_discarded_count"]
        or unsealed_cnt != report["unsealed_count"]
        or missing_dig_cnt != report["missing_use_digest_count"]
        or dup_cnt != report["duplicate_no_credit_count"]
        or undeclared_cnt != report["undeclared_not_staged_count"]
        or waste_cnt != report["waste_count"]
        or used_cnt + waste_cnt != staged_cnt
        or tot_bytes != report["total_staged_bytes"]
        or used_bytes != report["used_bytes"]
        or waste_bytes != report["waste_bytes"]
        or tot_ms != report["total_staging_ms"]
    ):
        raise PrefetchStagingFailure("rederivation_mismatch", "Summary counts/bytes/timings disagree with item_audits")

    exp_rate = round(used_cnt / staged_cnt, 6) if staged_cnt > 0 else None
    exp_interval = wilson_interval(used_cnt, staged_cnt) if staged_cnt > 0 else None
    if report["hit_rate"] != exp_rate or report["hit_rate_interval"] != exp_interval:
        raise PrefetchStagingFailure("rederivation_mismatch", "hit_rate or hit_rate_interval disagrees with item_audits")

    # Cross-check step_audits count & declared needs total.
    if verdict != "incomplete":
        if len(step_audits) != report["step_count"]:
            raise PrefetchStagingFailure("rederivation_mismatch", "step_count != len(step_audits)")
        declared_sum = 0
        for sa in step_audits:
            if not isinstance(sa, Mapping) or sa.get("absence_claimable") is not False:
                raise PrefetchStagingFailure("absence_claim_violation", "step_audit invalid or absence_claimable != false")
            dn = sa.get("declared_needs")
            if not isinstance(dn, list) or len(dn) != sa.get("declared_needs_count"):
                raise PrefetchStagingFailure("rederivation_mismatch", "step_audit declared_needs_count mismatch")
            declared_sum += len(dn)
        if declared_sum != report["total_declared_needs"]:
            raise PrefetchStagingFailure("rederivation_mismatch", "total_declared_needs disagrees with step_audits")

        if declared_sum == 0 and step_audits:
            exp_v, exp_en = "no_declared_needs", False
        elif staged_cnt == 0:
            exp_v, exp_en = "no_staging", False
        elif staged_cnt < eff_policy["min_staged_cases"]:
            exp_v, exp_en = "insufficient_sample", False
        elif exp_interval is not None and exp_interval["lower"] < eff_policy["min_payoff_lower_bound"]:
            exp_v, exp_en = "disabled_low_payoff", False
        else:
            exp_v, exp_en = "enabled_paying", True

        if verdict != exp_v or report["prefetch_enabled"] is not exp_en:
            raise PrefetchStagingFailure(
                "rederivation_mismatch",
                f"verdict/prefetch_enabled ({verdict!r}, {report['prefetch_enabled']!r}) disagrees with derived ({exp_v!r}, {exp_en!r})",
            )
    else:
        if report["prefetch_enabled"] is not False:
            raise PrefetchStagingFailure("rederivation_mismatch", "incomplete report cannot set prefetch_enabled=True")

    ing = report["ingestion_plan"]
    if not isinstance(ing, Mapping) or ing.get("absence_claimable") is not False:
        raise PrefetchStagingFailure("absence_claim_violation", "ingestion_plan invalid or absence_claimable != false")


def verify_prefetch_receipt(
    report: Mapping[str, Any],
    *,
    case_id: str | None = None,
    recipe_id: str | None = None,
    recipe_class: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    steps: Sequence[Mapping[str, Any]] | None = None,
    staging_items: Sequence[Mapping[str, Any]] | None = None,
    ingestion_bytes: int | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = any(x is not None for x in (steps, staging_items))

    if not source_supplied:
        for field, expected in (
            ("case_id", case_id),
            ("recipe_id", recipe_id),
            ("recipe_class", recipe_class),
            ("surface", surface),
            ("fleet_id", fleet_id),
            ("capability_id", capability_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise PrefetchStagingFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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
    eff_rclass = recipe_class if recipe_class is not None else "default_class"
    exp_case = case_id if case_id is not None else "unnamed-case"
    exp_recipe = recipe_id if recipe_id is not None else "unknown"

    for field, expected in (
        ("case_id", exp_case),
        ("recipe_id", exp_recipe),
        ("recipe_class", eff_rclass),
        ("surface", eff_surface),
        ("fleet_id", eff_fleet),
        ("capability_id", capability_id),
        ("as_of_utc", as_of_utc),
    ):
        if report[field] != expected:
            raise PrefetchStagingFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")

    rederived = evaluate_prefetch_staging(
        case_id=case_id,
        recipe_id=recipe_id,
        recipe_class=eff_rclass,
        surface=eff_surface,
        fleet_id=eff_fleet,
        capability_id=capability_id,
        as_of_utc=as_of_utc,
        steps=steps,
        staging_items=staging_items,
        ingestion_bytes=ingestion_bytes,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise PrefetchStagingFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed prefetch report disagrees with re-derived verdicts/counts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def export_prefetch_staging_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + audit cross-checks (and source re-derivation when supplied) before KG export.

    Never raises raw ``KeyError`` on missing seal or malformed report; raises
    ``PrefetchStagingFailure``.
    """
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise PrefetchStagingFailure("type_error", "verify_source must be a mapping or null")
        verify_prefetch_receipt(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"prefetch_staging:{report['case_id']}"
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

    _add(subj, "prefetch_case_id", str(report["case_id"]))
    _add(subj, "prefetch_recipe_id", str(report["recipe_id"]))
    _add(subj, "prefetch_recipe_class", str(report["recipe_class"]))
    _add(subj, "prefetch_surface", str(report["surface"]))
    _add(subj, "prefetch_verdict", str(report["verdict"]))
    _add(subj, "prefetch_enabled", str(bool(report["prefetch_enabled"])).lower())
    _add(subj, "prefetch_export_verification", export_verification)
    _add(subj, "prefetch_staged_count", str(report["staged_count"]))
    _add(subj, "prefetch_used_count", str(report["used_count"]))
    _add(subj, "prefetch_unused_count", str(report["unused_count"]))
    _add(subj, "prefetch_stale_discarded_count", str(report["stale_discarded_count"]))
    _add(subj, "prefetch_unsealed_count", str(report["unsealed_count"]))
    _add(subj, "prefetch_missing_use_digest_count", str(report["missing_use_digest_count"]))
    _add(subj, "prefetch_duplicate_no_credit_count", str(report["duplicate_no_credit_count"]))
    _add(subj, "prefetch_undeclared_not_staged_count", str(report["undeclared_not_staged_count"]))
    _add(subj, "prefetch_waste_count", str(report["waste_count"]))
    _add(subj, "prefetch_total_staged_bytes", str(report["total_staged_bytes"]))
    _add(subj, "prefetch_used_bytes", str(report["used_bytes"]))
    _add(subj, "prefetch_waste_bytes", str(report["waste_bytes"]))
    _add(subj, "prefetch_total_staging_ms", str(report["total_staging_ms"]))
    _add(subj, "prefetch_hit_rate", "unknown" if report["hit_rate"] is None else str(report["hit_rate"]))
    if report["hit_rate_interval"] is not None:
        _add(subj, "prefetch_hit_rate_interval_lower", str(report["hit_rate_interval"]["lower"]))
        _add(subj, "prefetch_hit_rate_interval_upper", str(report["hit_rate_interval"]["upper"]))
    else:
        _add(subj, "prefetch_hit_rate_interval_lower", "unknown")
        _add(subj, "prefetch_hit_rate_interval_upper", "unknown")
    _add(subj, "prefetch_ingestion_path", str(report["ingestion_plan"]["path"]))
    _add(subj, "prefetch_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "prefetch_contradiction_count", str(len(report["contradictions"])))
    for contra in report["contradictions"]:
        _add(subj, "prefetch_contradiction", str(contra))
    _add(subj, "prefetch_absence_claimable", "false")

    for a in report["item_audits"]:
        isubj = f"{subj}:item:{a['item_id']}"
        _add(isubj, "item_target_step_id", str(a["target_step_id"]))
        _add(isubj, "item_resource_ref", str(a["resource_ref"]))
        _add(isubj, "item_status", str(a["status"]))
        _add(isubj, "item_staged", str(bool(a["staged"])).lower())
        _add(isubj, "item_effective_used", str(bool(a["effective_used"])).lower())
        _add(isubj, "item_stale", str(bool(a["stale"])).lower())
        _add(isubj, "item_seal_present", str(bool(a["item_seal_present"])).lower())
        _add(isubj, "item_size_bytes", str(a["size_bytes"]))
        _add(isubj, "item_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_dag_runner_prefetch(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified prefetch report to ``_compose.dag_runner`` lookahead staging control."""
    _verify_report_internal_consistency(report)
    return {
        "schema": "prefetch_staging.dag_runner_projection/1",
        "case_id": report["case_id"],
        "recipe_id": report["recipe_id"],
        "verdict": report["verdict"],
        "lookahead_enabled": bool(report["prefetch_enabled"]),
        "staged_count": report["staged_count"],
        "used_count": report["used_count"],
        "waste_count": report["waste_count"],
        "stale_discarded_count": report["stale_discarded_count"],
        "undeclared_not_staged_count": report["undeclared_not_staged_count"],
        "hit_rate": report["hit_rate"],
        "hit_rate_interval": report["hit_rate_interval"],
        "ingestion_path": report["ingestion_plan"]["path"],
        "contradictions": list(report["contradictions"]),
        "absence_claimable": False,
    }


def project_to_knowledge_mount_prefetch(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified prefetch report to ``_compose.knowledge_image`` mount staging control."""
    _verify_report_internal_consistency(report)
    return {
        "schema": "prefetch_staging.knowledge_mount_projection/1",
        "case_id": report["case_id"],
        "recipe_id": report["recipe_id"],
        "verdict": report["verdict"],
        "mount_prefetch_enabled": bool(report["prefetch_enabled"]),
        "staged_bytes": report["total_staged_bytes"],
        "used_bytes": report["used_bytes"],
        "waste_bytes": report["waste_bytes"],
        "stale_discarded_count": report["stale_discarded_count"],
        "hit_rate": report["hit_rate"],
        "hit_rate_interval": report["hit_rate_interval"],
        "chunk_count": report["ingestion_plan"]["chunk_count"],
        "ingestion_path": report["ingestion_plan"]["path"],
        "contradictions": list(report["contradictions"]),
        "absence_claimable": False,
    }
