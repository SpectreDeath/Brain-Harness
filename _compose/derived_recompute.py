"""Incremental derived-artifact recomputation with lineage (Pylibs #2).

Concept mined from KDnuggets 12 Python libraries 2027 / ``pixeltable/pixeltable``
(``pylibs-mining-2026-12-26.md`` #2):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no library adopted. All artifact graphs, source inputs, transform specs,
  prior state snapshots, recomputation records, rollback requests, and
  policies are parsed strictly as inert JSON data and are NEVER executed.
- Incremental dependency-graph propagation: each derived artifact declares its
  inputs (source inputs or upstream derived artifacts) and its transform spec
  (id, version, kind: compute/prompt/model/aggregate, digest). Changing a
  source input or a transform/prompt/model invalidates *only* that artifact and
  its transitive dependents; unaffected artifacts retain their prior sealed
  receipt (``drar:``) with validity re-derived.
- Strict cache hits: a cache hit requires an exact digest match on EVERY input,
  exact transform binding (id + version + kind + digest), valid prior receipt
  seal, non-stale prior receipt, and zero prior error rows. Caller-supplied
  cache-hit claims (``declared_cache_hit: true``) are never trusted.
- Error rows & denominator honesty: ``total_rows``, ``succeeded_rows``, and
  ``error_rows`` are strictly derived from per-artifact records and never
  silently dropped from denominators. Upstream errors propagate to dependents.
- Append-only version history & explicit rollback: every recomputation appends
  a version entry; rollbacks require explicit selection, reason, timestamp, and
  valid seal (``drrb:``) targeting an existing version, and append a new
  version referencing ``restored_from_version`` without truncating history.
- Policy floors: unknown keys at every level block fail-closed; ``policy=None``
  uses bounded defaults; null policy fields, strict-type violations, non-finite
  floats, huge ints, and weakening keys (``skip_lineage``, ``trust_cache_claim``,
  ``drop_error_rows``, ``allow_cycle``, ``allow_silent_rollback``,
  ``trust_label``, ``skip_stale_check``) block.
- Unkeyed SHA-256 seals (``drpl:``, ``drin:``, ``drrr:``, ``drar:``, ``drst:``,
  ``drrb:``, ``drev:``) are tamper-evident checksums against accidental edits
  and inconsistent re-seals, not keyed cryptographic signatures. Every
  no-source surface (``verify``, KG export, all projections) rejects unknown
  report keys and re-derives lineage digests, subgraph sets, denominators, row
  totals, contradictions, and verdicts from embedded artifact audits.
- ``absence_claimable`` is strictly ``False`` on every verdict, audit, receipt,
  state snapshot, rollback receipt, projection, and KG triple. Unknown is never
  safe, absent, fresh, or valid.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import heapq
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "derived_recompute.policy/1"
SOURCE_INPUT_SCHEMA = "derived_recompute.source_input/1"
TRANSFORM_SCHEMA = "derived_recompute.transform/1"
ARTIFACT_SCHEMA = "derived_recompute.artifact/1"
RECOMPUTE_RECORD_SCHEMA = "derived_recompute.recompute_record/1"
ARTIFACT_RECEIPT_SCHEMA = "derived_recompute.artifact_receipt/1"
STATE_SCHEMA = "derived_recompute.state/1"
ROLLBACK_REQUEST_SCHEMA = "derived_recompute.rollback_request/1"
EVALUATION_SCHEMA = "derived_recompute.evaluation/1"
KG_TRIPLES_SCHEMA = "derived_recompute.kg_triples/1"

POLICY_SEAL_PREFIX = "drpl:"
INPUT_SEAL_PREFIX = "drin:"
RECOMPUTE_SEAL_PREFIX = "drrr:"
ARTIFACT_RECEIPT_PREFIX = "drar:"
STATE_SEAL_PREFIX = "drst:"
ROLLBACK_SEAL_PREFIX = "drrb:"
EVAL_SEAL_PREFIX = "drev:"

INPUT_KINDS: tuple[str, ...] = ("source", "artifact")
TRANSFORM_KINDS: tuple[str, ...] = ("compute", "prompt", "model", "aggregate")

ARTIFACT_STATUSES: tuple[str, ...] = (
    "valid_cache_hit",
    "recomputed",
    "recomputed_with_errors",
    "rollback_recorded",
    "invalidated_needs_recompute",
    "blocked_lineage_mismatch",
    "stale_record",
    "incomplete",
    "unknown",
)
VALID_COMPLETED_STATUSES: frozenset[str] = frozenset({"valid_cache_hit", "recomputed", "rollback_recorded"})

VERDICTS: tuple[str, ...] = (
    "completed_incremental",
    "partial_with_errors",
    "partial_invalidated",
    "blocked_lineage_mismatch",
    "stale_record",
    "incomplete",
    "unknown",
)

WIRED_SURFACES: tuple[str, ...] = (
    "knowledge_image",
    "patchbay",
    "dag_runner",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_pixeltable_runtime",
    "live_llm_recompute_executor",
    "live_distributed_artifact_cache",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "fresh",
        "valid",
        "cached",
        "complete",
        "ok",
        "up_to_date",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "whole_fleet",
        "all_artifacts",
        "all_surfaces",
        "full",
        "fleet_wide",
    }
)

DERIVED_RECOMPUTE_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (drpl:/drin:/drrr:/drar:/drst:/drrb:/drev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded source inputs, recompute records, row counts, and output digests are provenance claims, not live compute attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, artifact audit, receipt, state snapshot, rollback receipt, projection, and KG triple; valid_cache_hit never proves external unrecorded state did not change.",
    "Pure-stdlib offline lineage/recompute planner and verifier only — no live Pixeltable runtime, no live LLM transform executor, and no live distributed artifact cache (live_pixeltable_runtime, live_llm_recompute_executor, and live_distributed_artifact_cache are de-scoped pending a dependency/platform bounds decision).",
    "Missing/null inputs, unsealed records, or missing prior state read unknown or incomplete (never cache-hit, fresh, valid, or zero error rows); cycles in the dependency graph fail closed.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SHA256_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^drpl:[0-9a-f]{64}$")
_INPUT_SEAL_RX = re.compile(r"^drin:[0-9a-f]{64}$")
_RECOMPUTE_SEAL_RX = re.compile(r"^drrr:[0-9a-f]{64}$")
_ARTIFACT_RECEIPT_RX = re.compile(r"^drar:[0-9a-f]{64}$")
_STATE_SEAL_RX = re.compile(r"^drst:[0-9a-f]{64}$")
_ROLLBACK_SEAL_RX = re.compile(r"^drrb:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^drev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 31_536_000
MAX_ARTIFACTS_CEILING = 5_000
MAX_INPUTS_CEILING = 500
MAX_HISTORY_CEILING = 1_000
MAX_ROWS_CEILING = 100_000_000
MAX_VERSION_CEILING = 100_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "skip_lineage": False,
    "trust_cache_claim": False,
    "drop_error_rows": False,
    "allow_cycle": False,
    "allow_silent_rollback": False,
    "trust_label": False,
    "skip_stale_check": False,
    "max_artifacts": 500,
    "max_inputs_per_artifact": 64,
    "max_history_per_artifact": 100,
    "max_record_age_seconds": 86_400,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_SOURCE_INPUT_KEYS: frozenset[str] = frozenset(
    {"schema", "input_id", "digest", "updated_at_utc", "declared_label", "input_seal"}
)
ALLOWED_TRANSFORM_KEYS: frozenset[str] = frozenset(
    {"schema", "transform_id", "version", "kind", "digest"}
)
ALLOWED_INPUT_REF_KEYS: frozenset[str] = frozenset({"input_id", "kind"})
ALLOWED_ARTIFACT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "artifact_id",
        "inputs",
        "transform",
        "declared_label",
        "declared_scope",
        "declared_cache_hit",
        "declared_input_digests",
    }
)
ALLOWED_RECOMPUTE_RECORD_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "artifact_id",
        "surface",
        "policy_hash",
        "inputs_digest",
        "transform_binding",
        "output_digest",
        "total_rows",
        "succeeded_rows",
        "error_rows",
        "error_details",
        "computed_at_utc",
        "recompute_seal",
    }
)
ALLOWED_ARTIFACT_RECEIPT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "artifact_id",
        "surface",
        "policy_hash",
        "version",
        "inputs_digest",
        "input_digests",
        "transform_id",
        "transform_version",
        "transform_kind",
        "transform_digest",
        "transform_binding",
        "artifact_key",
        "output_digest",
        "total_rows",
        "succeeded_rows",
        "error_rows",
        "has_errors",
        "recompute_reasons",
        "restored_from_version",
        "recorded_at_utc",
        "absence_claimable",
        "receipt_seal",
    }
)
ALLOWED_STATE_KEYS: frozenset[str] = frozenset(
    {"schema", "surface", "policy_hash", "recorded_at_utc", "artifacts", "version_history", "state_seal"}
)
ALLOWED_ROLLBACK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "artifact_id",
        "surface",
        "target_version",
        "explicit_rollback",
        "reason",
        "requested_by",
        "requested_at_utc",
        "request_seal",
    }
)
REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "recorded_at_utc",
        "policy",
        "policy_hash",
        "verdict",
        "partial",
        "complete",
        "claim_blocked",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "declared_affected_ids",
        "topological_order",
        "valid_cached_artifact_ids",
        "recompute_artifact_ids",
        "invalidated_artifact_ids",
        "error_artifact_ids",
        "rollback_artifact_ids",
        "denominator",
        "artifact_audits",
        "rollback_receipts",
        "state_in_seal",
        "state_out",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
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


class DerivedRecomputeFailure(ValueError):
    """Fail-closed error for schema, cycle, policy floor, seal, type, lineage, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise DerivedRecomputeFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
    if isinstance(data, Mapping):
        for k, v in data.items():
            _assert_finite(v, f"{path}.{k}")
    elif isinstance(data, (list, tuple)):
        for idx, item in enumerate(data):
            _assert_finite(item, f"{path}[{idx}]")


def canonical_json(data: Any) -> str:
    _assert_finite(data)
    try:
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except ValueError as exc:
        raise DerivedRecomputeFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise DerivedRecomputeFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise DerivedRecomputeFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise DerivedRecomputeFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise DerivedRecomputeFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except DerivedRecomputeFailure:
        raise
    except Exception as exc:
        raise DerivedRecomputeFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise DerivedRecomputeFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise DerivedRecomputeFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise DerivedRecomputeFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise DerivedRecomputeFailure(
            "invalid_identifier",
            f"{field} must match strict ASCII identifier pattern (no homoglyphs/whitespace/control chars)",
        )
    return val


def _check_sha256_ref(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SHA256_RX.match(val):
        raise DerivedRecomputeFailure("invalid_digest", f"{field} must match 'sha256:<64 lowercase hex>'")
    return val


def _check_text_opt(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise DerivedRecomputeFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise DerivedRecomputeFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise DerivedRecomputeFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise DerivedRecomputeFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_input_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "input_seal"}
    return f"{INPUT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_recompute_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "recompute_seal"}
    return f"{RECOMPUTE_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_artifact_receipt_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "receipt_seal"}
    return f"{ARTIFACT_RECEIPT_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_state_seal(state: Mapping[str, Any]) -> str:
    body = {k: v for k, v in state.items() if k != "state_seal"}
    return f"{STATE_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_rollback_seal(req: Mapping[str, Any]) -> str:
    body = {k: v for k, v in req.items() if k != "request_seal"}
    return f"{ROLLBACK_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_inputs_digest(input_digests: Mapping[str, str | None]) -> str:
    ordered = {k: input_digests[k] for k in sorted(input_digests.keys())}
    return f"sha256:{sha256_hex(canonical_json(ordered))}"


def compute_transform_binding(transform: Mapping[str, Any]) -> str:
    body = {
        "transform_id": transform["transform_id"],
        "version": transform["version"],
        "kind": transform["kind"],
        "digest": transform["digest"],
    }
    return f"sha256:{sha256_hex(canonical_json(body))}"


def compute_artifact_key(artifact_id: str, inputs_digest: str, transform_binding: str) -> str:
    body = {
        "artifact_id": artifact_id,
        "inputs_digest": inputs_digest,
        "transform_binding": transform_binding,
    }
    return f"sha256:{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys & flips block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise DerivedRecomputeFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise DerivedRecomputeFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise DerivedRecomputeFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise DerivedRecomputeFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for bkey in (
        "skip_lineage",
        "trust_cache_claim",
        "drop_error_rows",
        "allow_cycle",
        "allow_silent_rollback",
        "trust_label",
        "skip_stale_check",
    ):
        bval = _require_strict_bool(policy.get(bkey, False), f"policy.{bkey}")
        if bval is not False:
            raise DerivedRecomputeFailure("policy_floor_violation", f"policy.{bkey} cannot be enabled (must be false)")

    return {
        "schema": POLICY_SCHEMA,
        "skip_lineage": False,
        "trust_cache_claim": False,
        "drop_error_rows": False,
        "allow_cycle": False,
        "allow_silent_rollback": False,
        "trust_label": False,
        "skip_stale_check": False,
        "max_artifacts": _require_strict_int(
            policy.get("max_artifacts", DEFAULT_POLICY["max_artifacts"]), "policy.max_artifacts", lo=1, hi=MAX_ARTIFACTS_CEILING
        ),
        "max_inputs_per_artifact": _require_strict_int(
            policy.get("max_inputs_per_artifact", DEFAULT_POLICY["max_inputs_per_artifact"]),
            "policy.max_inputs_per_artifact",
            lo=1,
            hi=MAX_INPUTS_CEILING,
        ),
        "max_history_per_artifact": _require_strict_int(
            policy.get("max_history_per_artifact", DEFAULT_POLICY["max_history_per_artifact"]),
            "policy.max_history_per_artifact",
            lo=1,
            hi=MAX_HISTORY_CEILING,
        ),
        "max_record_age_seconds": _require_strict_int(
            policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
            "policy.max_record_age_seconds",
            lo=MAX_RECORD_AGE_FLOOR,
            hi=MAX_RECORD_AGE_CEILING,
        ),
    }


def build_source_input(
    *,
    input_id: str,
    digest: str,
    updated_at_utc: str,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal a source-input record."""
    iid = _check_clean_id(input_id, "input_id")
    dig = _check_sha256_ref(digest, "digest")
    parse_iso_utc(updated_at_utc, "updated_at_utc")
    rec: dict[str, Any] = {
        "schema": SOURCE_INPUT_SCHEMA,
        "input_id": iid,
        "digest": dig,
        "updated_at_utc": updated_at_utc,
        "declared_label": _check_text_opt(declared_label, "declared_label", max_len=128),
    }
    rec["input_seal"] = compute_input_seal(rec)
    return rec


def build_transform(
    *,
    transform_id: str,
    version: str,
    kind: str,
    digest: str,
) -> dict[str, Any]:
    """Build a transform declaration (compute/prompt/model/aggregate)."""
    tid = _check_clean_id(transform_id, "transform_id")
    ver = _check_clean_id(version, "version")
    if not isinstance(kind, str) or kind not in TRANSFORM_KINDS:
        raise DerivedRecomputeFailure("invalid_transform_kind", f"transform.kind must be one of {TRANSFORM_KINDS}")
    dig = _check_sha256_ref(digest, "transform.digest")
    return {
        "schema": TRANSFORM_SCHEMA,
        "transform_id": tid,
        "version": ver,
        "kind": kind,
        "digest": dig,
    }


def build_artifact(
    *,
    artifact_id: str,
    inputs: Sequence[Mapping[str, Any]],
    transform: Mapping[str, Any],
    declared_label: str | None = None,
    declared_scope: str | None = None,
    declared_cache_hit: bool | None = None,
    declared_input_digests: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build an inert derived-artifact declaration."""
    aid = _check_clean_id(artifact_id, "artifact_id")
    if not isinstance(inputs, Sequence) or isinstance(inputs, (str, bytes)):
        raise DerivedRecomputeFailure("type_error", "inputs must be a list")
    seen_inputs: set[str] = set()
    cleaned_inputs: list[dict[str, str]] = []
    for idx, iref in enumerate(inputs):
        if not isinstance(iref, Mapping):
            raise DerivedRecomputeFailure("type_error", f"inputs[{idx}] must be an object")
        uk = sorted(set(iref.keys()) - ALLOWED_INPUT_REF_KEYS)
        if uk:
            raise DerivedRecomputeFailure("unknown_key", f"Unknown key(s) in inputs[{idx}]: {uk}")
        iid = _check_clean_id(iref.get("input_id"), f"inputs[{idx}].input_id")
        kind = iref.get("kind")
        if not isinstance(kind, str) or kind not in INPUT_KINDS:
            raise DerivedRecomputeFailure("invalid_input_kind", f"inputs[{idx}].kind must be one of {INPUT_KINDS}")
        key = f"{kind}:{_norm_key(iid)}"
        if key in seen_inputs:
            raise DerivedRecomputeFailure("duplicate_input_ref", f"Duplicate input ref on {aid!r}: {kind}:{iid}")
        seen_inputs.add(key)
        cleaned_inputs.append({"input_id": iid, "kind": kind})
    cleaned_inputs.sort(key=lambda x: (x["kind"], x["input_id"]))
    tr = _normalize_transform_raw(transform, f"artifact({aid}).transform")
    if declared_cache_hit is not None:
        _require_strict_bool(declared_cache_hit, "declared_cache_hit")
    decl_digs: dict[str, str] | None = None
    if declared_input_digests is not None:
        if not isinstance(declared_input_digests, Mapping):
            raise DerivedRecomputeFailure("type_error", "declared_input_digests must be an object or null")
        decl_digs = {
            _check_clean_id(k, "declared_input_digests.key"): _check_sha256_ref(v, f"declared_input_digests[{k}]")
            for k, v in sorted(declared_input_digests.items())
        }
    return {
        "schema": ARTIFACT_SCHEMA,
        "artifact_id": aid,
        "inputs": cleaned_inputs,
        "transform": tr,
        "declared_label": _check_text_opt(declared_label, "declared_label", max_len=128),
        "declared_scope": _check_text_opt(declared_scope, "declared_scope", max_len=128),
        "declared_cache_hit": declared_cache_hit,
        "declared_input_digests": decl_digs,
    }


def build_recompute_record(
    *,
    artifact_id: str,
    surface: str,
    policy_hash: str,
    inputs_digest: str,
    transform_binding: str,
    output_digest: str,
    total_rows: int,
    succeeded_rows: int,
    error_rows: int,
    error_details: Sequence[str] | None = None,
    computed_at_utc: str,
) -> dict[str, Any]:
    """Build and seal an inert recomputation-execution record bound to exact input & transform digests."""
    aid = _check_clean_id(artifact_id, "artifact_id")
    surf = _check_clean_id(surface, "surface")
    if surf not in VALID_SURFACES:
        raise DerivedRecomputeFailure("unsupported_surface", f"Unsupported surface {surf!r}")
    if not isinstance(policy_hash, str) or not _POLICY_SEAL_RX.match(policy_hash):
        raise DerivedRecomputeFailure("invalid_policy_hash", "policy_hash must match 'drpl:<64 lowercase hex>'")
    idig = _check_sha256_ref(inputs_digest, "inputs_digest")
    tbind = _check_sha256_ref(transform_binding, "transform_binding")
    odig = _check_sha256_ref(output_digest, "output_digest")
    tot = _require_strict_int(total_rows, "total_rows", lo=0, hi=MAX_ROWS_CEILING)
    succ = _require_strict_int(succeeded_rows, "succeeded_rows", lo=0, hi=MAX_ROWS_CEILING)
    err = _require_strict_int(error_rows, "error_rows", lo=0, hi=MAX_ROWS_CEILING)
    if succ + err != tot:
        raise DerivedRecomputeFailure(
            "row_denominator_mismatch", f"total_rows={tot} != succeeded_rows={succ} + error_rows={err}"
        )
    errs: list[str] = []
    if error_details is not None:
        if not isinstance(error_details, Sequence) or isinstance(error_details, (str, bytes)):
            raise DerivedRecomputeFailure("type_error", "error_details must be a list of strings")
        for idx, msg in enumerate(error_details):
            checked = _check_text_opt(msg, f"error_details[{idx}]", max_len=256)
            if checked is None:
                raise DerivedRecomputeFailure("type_error", f"error_details[{idx}] cannot be null")
            errs.append(checked)
    if err > 0 and errs and len(errs) != err:
        raise DerivedRecomputeFailure("error_detail_count_mismatch", f"len(error_details)={len(errs)} != error_rows={err}")
    parse_iso_utc(computed_at_utc, "computed_at_utc")
    rec: dict[str, Any] = {
        "schema": RECOMPUTE_RECORD_SCHEMA,
        "artifact_id": aid,
        "surface": surf,
        "policy_hash": policy_hash,
        "inputs_digest": idig,
        "transform_binding": tbind,
        "output_digest": odig,
        "total_rows": tot,
        "succeeded_rows": succ,
        "error_rows": err,
        "error_details": sorted(errs),
        "computed_at_utc": computed_at_utc,
    }
    rec["recompute_seal"] = compute_recompute_seal(rec)
    return rec


def build_artifact_receipt(
    *,
    artifact_id: str,
    surface: str,
    policy_hash: str,
    version: int,
    input_digests: Mapping[str, str],
    transform: Mapping[str, Any],
    output_digest: str,
    total_rows: int,
    succeeded_rows: int,
    error_rows: int,
    recompute_reasons: Sequence[str],
    recorded_at_utc: str,
    restored_from_version: int | None = None,
) -> dict[str, Any]:
    """Build and seal an immutable derived-artifact receipt."""
    aid = _check_clean_id(artifact_id, "artifact_id")
    surf = _check_clean_id(surface, "surface")
    if surf not in VALID_SURFACES:
        raise DerivedRecomputeFailure("unsupported_surface", f"Unsupported surface {surf!r}")
    if not isinstance(policy_hash, str) or not _POLICY_SEAL_RX.match(policy_hash):
        raise DerivedRecomputeFailure("invalid_policy_hash", "policy_hash must match 'drpl:<64 lowercase hex>'")
    ver = _require_strict_int(version, "version", lo=1, hi=MAX_VERSION_CEILING)
    if restored_from_version is not None:
        _require_strict_int(restored_from_version, "restored_from_version", lo=1, hi=MAX_VERSION_CEILING)
    if not isinstance(input_digests, Mapping):
        raise DerivedRecomputeFailure("type_error", "input_digests must be a mapping")
    ordered_digs = {
        _check_clean_id(k, "input_digests.key"): _check_sha256_ref(v, f"input_digests[{k}]")
        for k, v in sorted(input_digests.items())
    }
    idig = compute_inputs_digest(ordered_digs)
    tr = _normalize_transform_raw(transform, f"receipt({aid}).transform")
    tbind = compute_transform_binding(tr)
    akey = compute_artifact_key(aid, idig, tbind)
    odig = _check_sha256_ref(output_digest, "output_digest")
    tot = _require_strict_int(total_rows, "total_rows", lo=0, hi=MAX_ROWS_CEILING)
    succ = _require_strict_int(succeeded_rows, "succeeded_rows", lo=0, hi=MAX_ROWS_CEILING)
    err = _require_strict_int(error_rows, "error_rows", lo=0, hi=MAX_ROWS_CEILING)
    if succ + err != tot:
        raise DerivedRecomputeFailure("row_denominator_mismatch", f"total_rows={tot} != succeeded_rows={succ} + error_rows={err}")
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    reasons = sorted(set(str(r) for r in recompute_reasons if isinstance(r, str) and r.strip()))
    rec: dict[str, Any] = {
        "schema": ARTIFACT_RECEIPT_SCHEMA,
        "artifact_id": aid,
        "surface": surf,
        "policy_hash": policy_hash,
        "version": ver,
        "inputs_digest": idig,
        "input_digests": ordered_digs,
        "transform_id": tr["transform_id"],
        "transform_version": tr["version"],
        "transform_kind": tr["kind"],
        "transform_digest": tr["digest"],
        "transform_binding": tbind,
        "artifact_key": akey,
        "output_digest": odig,
        "total_rows": tot,
        "succeeded_rows": succ,
        "error_rows": err,
        "has_errors": err > 0,
        "recompute_reasons": reasons,
        "restored_from_version": restored_from_version,
        "recorded_at_utc": recorded_at_utc,
        "absence_claimable": False,
    }
    rec["receipt_seal"] = compute_artifact_receipt_seal(rec)
    return rec


def build_state_snapshot(
    *,
    surface: str,
    policy_hash: str,
    recorded_at_utc: str,
    artifacts: Mapping[str, Mapping[str, Any]],
    version_history: Mapping[str, Sequence[Mapping[str, Any]]],
) -> dict[str, Any]:
    """Build and seal a lineage state snapshot with append-only version history."""
    surf = _check_clean_id(surface, "surface")
    if surf not in VALID_SURFACES:
        raise DerivedRecomputeFailure("unsupported_surface", f"Unsupported surface {surf!r}")
    if not isinstance(policy_hash, str) or not _POLICY_SEAL_RX.match(policy_hash):
        raise DerivedRecomputeFailure("invalid_policy_hash", "policy_hash must match 'drpl:<64 lowercase hex>'")
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    norm_arts = {aid: dict(rec) for aid, rec in sorted(artifacts.items())}
    norm_hist = {aid: [dict(e) for e in entries] for aid, entries in sorted(version_history.items())}
    state: dict[str, Any] = {
        "schema": STATE_SCHEMA,
        "surface": surf,
        "policy_hash": policy_hash,
        "recorded_at_utc": recorded_at_utc,
        "artifacts": norm_arts,
        "version_history": norm_hist,
    }
    state["state_seal"] = compute_state_seal(state)
    return state


def build_rollback_request(
    *,
    artifact_id: str,
    surface: str,
    target_version: int,
    explicit_rollback: bool,
    reason: str,
    requested_by: str,
    requested_at_utc: str,
) -> dict[str, Any]:
    """Build and seal an explicit rollback request targeting a prior recorded version."""
    aid = _check_clean_id(artifact_id, "artifact_id")
    surf = _check_clean_id(surface, "surface")
    if surf not in VALID_SURFACES:
        raise DerivedRecomputeFailure("unsupported_surface", f"Unsupported surface {surf!r}")
    tver = _require_strict_int(target_version, "target_version", lo=1, hi=MAX_VERSION_CEILING)
    exp_rb = _require_strict_bool(explicit_rollback, "explicit_rollback")
    rsn = _check_text_opt(reason, "reason", max_len=256)
    if rsn is None:
        raise DerivedRecomputeFailure("missing_rollback_reason", "rollback request requires non-empty reason")
    by = _check_clean_id(requested_by, "requested_by")
    parse_iso_utc(requested_at_utc, "requested_at_utc")
    req: dict[str, Any] = {
        "schema": ROLLBACK_REQUEST_SCHEMA,
        "artifact_id": aid,
        "surface": surf,
        "target_version": tver,
        "explicit_rollback": exp_rb,
        "reason": rsn,
        "requested_by": by,
        "requested_at_utc": requested_at_utc,
    }
    req["request_seal"] = compute_rollback_seal(req)
    return req


def _normalize_transform_raw(raw: Any, field: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise DerivedRecomputeFailure("type_error", f"{field} must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_TRANSFORM_KEYS)
    if uk:
        raise DerivedRecomputeFailure("unknown_key", f"Unknown key(s) in {field}: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != TRANSFORM_SCHEMA:
        raise DerivedRecomputeFailure("invalid_schema", f"{field}.schema must be {TRANSFORM_SCHEMA!r}")
    return build_transform(
        transform_id=raw.get("transform_id"),
        version=raw.get("version"),
        kind=raw.get("kind"),
        digest=raw.get("digest"),
    )


def _normalize_source_input_raw(raw: Any, idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise DerivedRecomputeFailure("type_error", f"source_inputs[{idx}] must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_SOURCE_INPUT_KEYS)
    if uk:
        raise DerivedRecomputeFailure("unknown_key", f"Unknown key(s) in source_inputs[{idx}]: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != SOURCE_INPUT_SCHEMA:
        raise DerivedRecomputeFailure("invalid_schema", f"source_inputs[{idx}].schema must be {SOURCE_INPUT_SCHEMA!r}")
    iid = _check_clean_id(raw.get("input_id"), f"source_inputs[{idx}].input_id")
    dig_raw = raw.get("digest")
    dig = _check_sha256_ref(dig_raw, f"source_inputs[{idx}].digest") if dig_raw is not None else None
    ts = raw.get("updated_at_utc")
    if ts is not None:
        parse_iso_utc(ts, f"source_inputs[{idx}].updated_at_utc")
    lbl = _check_text_opt(raw.get("declared_label"), f"source_inputs[{idx}].declared_label", max_len=128)
    norm: dict[str, Any] = {
        "schema": SOURCE_INPUT_SCHEMA,
        "input_id": iid,
        "digest": dig,
        "updated_at_utc": ts,
        "declared_label": lbl,
    }
    seal = raw.get("input_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _INPUT_SEAL_RX.match(seal):
            raise DerivedRecomputeFailure("invalid_input_seal", f"source_inputs[{idx}].input_seal malformed")
        if compute_input_seal(norm) != seal:
            raise DerivedRecomputeFailure("forged_input_seal", f"source_inputs[{idx}].input_seal mismatch")
        seal_ok = True
    norm["input_seal"] = seal
    return norm, seal_ok


def _normalize_artifact_raw(raw: Any, idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise DerivedRecomputeFailure("type_error", f"artifacts[{idx}] must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_ARTIFACT_KEYS)
    if uk:
        raise DerivedRecomputeFailure("unknown_key", f"Unknown key(s) in artifacts[{idx}]: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != ARTIFACT_SCHEMA:
        raise DerivedRecomputeFailure("invalid_schema", f"artifacts[{idx}].schema must be {ARTIFACT_SCHEMA!r}")
    return build_artifact(
        artifact_id=raw.get("artifact_id"),
        inputs=raw.get("inputs"),
        transform=raw.get("transform"),
        declared_label=raw.get("declared_label"),
        declared_scope=raw.get("declared_scope"),
        declared_cache_hit=raw.get("declared_cache_hit"),
        declared_input_digests=raw.get("declared_input_digests"),
    )


def _normalize_recompute_record_raw(raw: Any, idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise DerivedRecomputeFailure("type_error", f"recompute_records[{idx}] must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_RECOMPUTE_RECORD_KEYS)
    if uk:
        raise DerivedRecomputeFailure("unknown_key", f"Unknown key(s) in recompute_records[{idx}]: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != RECOMPUTE_RECORD_SCHEMA:
        raise DerivedRecomputeFailure("invalid_schema", f"recompute_records[{idx}].schema must be {RECOMPUTE_RECORD_SCHEMA!r}")
    built = build_recompute_record(
        artifact_id=raw.get("artifact_id"),
        surface=raw.get("surface"),
        policy_hash=raw.get("policy_hash"),
        inputs_digest=raw.get("inputs_digest"),
        transform_binding=raw.get("transform_binding"),
        output_digest=raw.get("output_digest"),
        total_rows=raw.get("total_rows"),
        succeeded_rows=raw.get("succeeded_rows"),
        error_rows=raw.get("error_rows"),
        error_details=raw.get("error_details"),
        computed_at_utc=raw.get("computed_at_utc"),
    )
    seal = raw.get("recompute_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _RECOMPUTE_SEAL_RX.match(seal):
            raise DerivedRecomputeFailure("invalid_recompute_seal", f"recompute_records[{idx}].recompute_seal malformed")
        if compute_recompute_seal(raw) != seal:
            raise DerivedRecomputeFailure("forged_recompute_seal", f"recompute_records[{idx}].recompute_seal mismatch")
        seal_ok = True
    built["recompute_seal"] = seal
    return built, seal_ok


def _normalize_artifact_receipt_raw(raw: Any, field: str) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise DerivedRecomputeFailure("type_error", f"{field} must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_ARTIFACT_RECEIPT_KEYS)
    if uk:
        raise DerivedRecomputeFailure("unknown_key", f"Unknown key(s) in {field}: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != ARTIFACT_RECEIPT_SCHEMA:
        raise DerivedRecomputeFailure("invalid_schema", f"{field}.schema must be {ARTIFACT_RECEIPT_SCHEMA!r}")
    if raw.get("absence_claimable") is not False:
        raise DerivedRecomputeFailure("absence_claim_violation", f"{field}.absence_claimable must be strictly false")

    aid = _check_clean_id(raw.get("artifact_id"), f"{field}.artifact_id")
    surf = _check_clean_id(raw.get("surface"), f"{field}.surface")
    if surf not in VALID_SURFACES:
        raise DerivedRecomputeFailure("unsupported_surface", f"{field}.surface={surf!r} unsupported")
    ph = raw.get("policy_hash")
    if not isinstance(ph, str) or not _POLICY_SEAL_RX.match(ph):
        raise DerivedRecomputeFailure("invalid_policy_hash", f"{field}.policy_hash malformed")
    ver = _require_strict_int(raw.get("version"), f"{field}.version", lo=1, hi=MAX_VERSION_CEILING)
    rfrom = raw.get("restored_from_version")
    if rfrom is not None:
        rfrom = _require_strict_int(rfrom, f"{field}.restored_from_version", lo=1, hi=MAX_VERSION_CEILING)
    idigs_raw = raw.get("input_digests")
    if not isinstance(idigs_raw, Mapping):
        raise DerivedRecomputeFailure("type_error", f"{field}.input_digests must be an object")
    idigs = {
        _check_clean_id(k, f"{field}.input_digests.key"): _check_sha256_ref(v, f"{field}.input_digests[{k}]")
        for k, v in sorted(idigs_raw.items())
    }
    exp_idig = compute_inputs_digest(idigs)
    if _check_sha256_ref(raw.get("inputs_digest"), f"{field}.inputs_digest") != exp_idig:
        raise DerivedRecomputeFailure("forged_lineage_digest", f"{field}.inputs_digest disagrees with input_digests")
    tr = {
        "schema": TRANSFORM_SCHEMA,
        "transform_id": _check_clean_id(raw.get("transform_id"), f"{field}.transform_id"),
        "version": _check_clean_id(raw.get("transform_version"), f"{field}.transform_version"),
        "kind": raw.get("transform_kind"),
        "digest": _check_sha256_ref(raw.get("transform_digest"), f"{field}.transform_digest"),
    }
    if tr["kind"] not in TRANSFORM_KINDS:
        raise DerivedRecomputeFailure("invalid_transform_kind", f"{field}.transform_kind invalid")
    exp_tbind = compute_transform_binding(tr)
    if _check_sha256_ref(raw.get("transform_binding"), f"{field}.transform_binding") != exp_tbind:
        raise DerivedRecomputeFailure("forged_lineage_digest", f"{field}.transform_binding disagrees with transform fields")
    exp_akey = compute_artifact_key(aid, exp_idig, exp_tbind)
    if _check_sha256_ref(raw.get("artifact_key"), f"{field}.artifact_key") != exp_akey:
        raise DerivedRecomputeFailure("forged_lineage_digest", f"{field}.artifact_key disagrees with lineage")
    odig = _check_sha256_ref(raw.get("output_digest"), f"{field}.output_digest")
    tot = _require_strict_int(raw.get("total_rows"), f"{field}.total_rows", lo=0, hi=MAX_ROWS_CEILING)
    succ = _require_strict_int(raw.get("succeeded_rows"), f"{field}.succeeded_rows", lo=0, hi=MAX_ROWS_CEILING)
    err = _require_strict_int(raw.get("error_rows"), f"{field}.error_rows", lo=0, hi=MAX_ROWS_CEILING)
    if succ + err != tot:
        raise DerivedRecomputeFailure("row_denominator_mismatch", f"{field} row counts do not sum")
    has_err = _require_strict_bool(raw.get("has_errors"), f"{field}.has_errors")
    if has_err is not (err > 0):
        raise DerivedRecomputeFailure("rederivation_mismatch", f"{field}.has_errors disagrees with error_rows")
    parse_iso_utc(raw.get("recorded_at_utc"), f"{field}.recorded_at_utc")
    reasons_raw = raw.get("recompute_reasons")
    if not isinstance(reasons_raw, list) or not all(isinstance(r, str) for r in reasons_raw):
        raise DerivedRecomputeFailure("type_error", f"{field}.recompute_reasons must be a list of strings")

    norm: dict[str, Any] = {
        "schema": ARTIFACT_RECEIPT_SCHEMA,
        "artifact_id": aid,
        "surface": surf,
        "policy_hash": ph,
        "version": ver,
        "inputs_digest": exp_idig,
        "input_digests": idigs,
        "transform_id": tr["transform_id"],
        "transform_version": tr["version"],
        "transform_kind": tr["kind"],
        "transform_digest": tr["digest"],
        "transform_binding": exp_tbind,
        "artifact_key": exp_akey,
        "output_digest": odig,
        "total_rows": tot,
        "succeeded_rows": succ,
        "error_rows": err,
        "has_errors": has_err,
        "recompute_reasons": list(reasons_raw),
        "restored_from_version": rfrom,
        "recorded_at_utc": raw["recorded_at_utc"],
        "absence_claimable": False,
    }
    seal = raw.get("receipt_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _ARTIFACT_RECEIPT_RX.match(seal):
            raise DerivedRecomputeFailure("invalid_receipt_seal", f"{field}.receipt_seal malformed")
        if compute_artifact_receipt_seal(raw) != seal:
            raise DerivedRecomputeFailure("forged_receipt_seal", f"{field}.receipt_seal mismatch")
        seal_ok = True
    norm["receipt_seal"] = seal
    return norm, seal_ok


def _normalize_state_raw(raw: Any, *, max_history: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise DerivedRecomputeFailure("type_error", "previous_state must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_STATE_KEYS)
    if uk:
        raise DerivedRecomputeFailure("unknown_key", f"Unknown key(s) in previous_state: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != STATE_SCHEMA:
        raise DerivedRecomputeFailure("invalid_schema", f"previous_state.schema must be {STATE_SCHEMA!r}")
    surf = _check_clean_id(raw.get("surface"), "previous_state.surface")
    if surf not in VALID_SURFACES:
        raise DerivedRecomputeFailure("unsupported_surface", f"previous_state.surface={surf!r} unsupported")
    ph = raw.get("policy_hash")
    if not isinstance(ph, str) or not _POLICY_SEAL_RX.match(ph):
        raise DerivedRecomputeFailure("invalid_policy_hash", "previous_state.policy_hash malformed")
    parse_iso_utc(raw.get("recorded_at_utc"), "previous_state.recorded_at_utc")

    arts_raw = raw.get("artifacts")
    hist_raw = raw.get("version_history")
    if not isinstance(arts_raw, Mapping) or not isinstance(hist_raw, Mapping):
        raise DerivedRecomputeFailure("type_error", "previous_state.artifacts and version_history must be objects")

    norm_arts: dict[str, dict[str, Any]] = {}
    art_seals_ok: dict[str, bool] = {}
    for aid, arec in sorted(arts_raw.items()):
        caid = _check_clean_id(aid, "previous_state.artifacts.key")
        nrec, rok = _normalize_artifact_receipt_raw(arec, f"previous_state.artifacts[{caid}]")
        if nrec["artifact_id"] != caid:
            raise DerivedRecomputeFailure("rederivation_mismatch", f"previous_state artifact key {caid!r} != receipt.artifact_id")
        norm_arts[caid] = nrec
        art_seals_ok[caid] = rok

    norm_hist: dict[str, list[dict[str, Any]]] = {}
    for aid, entries in sorted(hist_raw.items()):
        caid = _check_clean_id(aid, "previous_state.version_history.key")
        if not isinstance(entries, list):
            raise DerivedRecomputeFailure("type_error", f"previous_state.version_history[{caid}] must be a list")
        if len(entries) > max_history:
            raise DerivedRecomputeFailure("out_of_bounds", f"version_history[{caid}] exceeds max_history_per_artifact={max_history}")
        cleaned_h: list[dict[str, Any]] = []
        seen_vers: set[int] = set()
        prev_ver = 0
        for idx, hrec in enumerate(entries):
            nh, _ = _normalize_artifact_receipt_raw(hrec, f"previous_state.version_history[{caid}][{idx}]")
            if nh["artifact_id"] != caid:
                raise DerivedRecomputeFailure("rederivation_mismatch", f"history entry artifact_id mismatch on {caid!r}")
            if nh["version"] in seen_vers or nh["version"] <= prev_ver:
                raise DerivedRecomputeFailure("non_monotonic_history", f"version_history[{caid}] must be strictly monotonic")
            seen_vers.add(nh["version"])
            prev_ver = nh["version"]
            cleaned_h.append(nh)
        norm_hist[caid] = cleaned_h

    # Ensure every current artifact receipt appears as the tip of its version history (if history exists).
    for aid, arec in norm_arts.items():
        if aid not in norm_hist or not norm_hist[aid]:
            raise DerivedRecomputeFailure("history_integrity_mismatch", f"previous_state missing version_history for {aid!r}")
        if norm_hist[aid][-1]["receipt_seal"] != arec["receipt_seal"] or norm_hist[aid][-1]["version"] != arec["version"]:
            raise DerivedRecomputeFailure("history_integrity_mismatch", f"previous_state artifact {aid!r} disagrees with history tip")

    seal = raw.get("state_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _STATE_SEAL_RX.match(seal):
            raise DerivedRecomputeFailure("invalid_state_seal", "previous_state.state_seal malformed")
        if compute_state_seal(raw) != seal:
            raise DerivedRecomputeFailure("forged_state_seal", "previous_state.state_seal mismatch")
        seal_ok = True
    all_art_seals = all(art_seals_ok.values())
    norm_state = {
        "schema": STATE_SCHEMA,
        "surface": surf,
        "policy_hash": ph,
        "recorded_at_utc": raw["recorded_at_utc"],
        "artifacts": norm_arts,
        "version_history": norm_hist,
        "state_seal": seal,
    }
    return norm_state, (seal_ok and all_art_seals)


def _normalize_rollback_raw(raw: Any, idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise DerivedRecomputeFailure("type_error", f"rollback_requests[{idx}] must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_ROLLBACK_KEYS)
    if uk:
        raise DerivedRecomputeFailure("unknown_key", f"Unknown key(s) in rollback_requests[{idx}]: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != ROLLBACK_REQUEST_SCHEMA:
        raise DerivedRecomputeFailure("invalid_schema", f"rollback_requests[{idx}].schema must be {ROLLBACK_REQUEST_SCHEMA!r}")
    built = build_rollback_request(
        artifact_id=raw.get("artifact_id"),
        surface=raw.get("surface"),
        target_version=raw.get("target_version"),
        explicit_rollback=raw.get("explicit_rollback"),
        reason=raw.get("reason"),
        requested_by=raw.get("requested_by"),
        requested_at_utc=raw.get("requested_at_utc"),
    )
    seal = raw.get("request_seal")
    seal_ok = False
    if seal is not None:
        if not isinstance(seal, str) or not _ROLLBACK_SEAL_RX.match(seal):
            raise DerivedRecomputeFailure("invalid_rollback_seal", f"rollback_requests[{idx}].request_seal malformed")
        if compute_rollback_seal(raw) != seal:
            raise DerivedRecomputeFailure("forged_rollback_seal", f"rollback_requests[{idx}].request_seal mismatch")
        seal_ok = True
    built["request_seal"] = seal
    return built, seal_ok


def _toposort_artifacts(artifacts_by_id: Mapping[str, Mapping[str, Any]]) -> tuple[list[str], dict[str, list[str]]]:
    """Deterministic lexicographic Kahn topological sort; raises DerivedRecomputeFailure on cycle."""
    in_degree: dict[str, int] = {aid: 0 for aid in artifacts_by_id}
    dependents: dict[str, list[str]] = {aid: [] for aid in artifacts_by_id}
    missing_deps: dict[str, list[str]] = {}
    for aid, art in artifacts_by_id.items():
        for iref in art["inputs"]:
            if iref["kind"] == "artifact":
                dep = iref["input_id"]
                if dep == aid:
                    raise DerivedRecomputeFailure("dependency_cycle", f"Self-cycle detected on artifact {aid!r}")
                if dep not in artifacts_by_id:
                    missing_deps.setdefault(aid, []).append(dep)
                    continue
                dependents[dep].append(aid)
                in_degree[aid] += 1

    heap: list[str] = [aid for aid, deg in in_degree.items() if deg == 0]
    heapq.heapify(heap)
    order: list[str] = []
    while heap:
        cur = heapq.heappop(heap)
        order.append(cur)
        for nxt in sorted(dependents[cur]):
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                heapq.heappush(heap, nxt)
    if len(order) != len(artifacts_by_id):
        cycle_nodes = sorted(set(artifacts_by_id.keys()) - set(order))
        raise DerivedRecomputeFailure("dependency_cycle", f"Cycle detected in artifact dependency graph: {cycle_nodes}")
    return order, missing_deps


def _validate_declared_affected(
    declared_affected_ids: Sequence[str] | None,
) -> list[str] | None:
    if declared_affected_ids is None:
        return None
    if not isinstance(declared_affected_ids, Sequence) or isinstance(declared_affected_ids, (str, bytes)):
        raise DerivedRecomputeFailure("type_error", "declared_affected_ids must be a list of strings or null")
    out = sorted({_check_clean_id(x, "declared_affected_ids[]") for x in declared_affected_ids})
    return out


def evaluate_derived_recompute(
    *,
    run_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-gov-1",
    as_of_utc: str | None = None,
    artifacts: Sequence[Mapping[str, Any]] | None = None,
    source_inputs: Sequence[Mapping[str, Any]] | None = None,
    previous_state: Mapping[str, Any] | None = None,
    recompute_records: Sequence[Mapping[str, Any]] | None = None,
    rollback_requests: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_affected_ids: Sequence[str] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate incremental derived-artifact recomputation strictly from inert JSON records."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf: str | None = None
    if surface is not None:
        eff_surf = _check_clean_id(surface, "surface")
        if eff_surf not in VALID_SURFACES:
            raise DerivedRecomputeFailure("unsupported_surface", f"Unsupported surface {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    eff_decl_affected = _validate_declared_affected(declared_affected_ids)
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    reasons: list[str] = []
    contradictions: list[str] = []

    fleet_scope_claim = False
    if is_fleet_whole_scope(eff_scope):
        fleet_scope_claim = True
        contradictions.append("subset_presented_as_fleet_whole")
        reasons.append("subset_presented_as_fleet_whole")

    # Normalize source inputs (detect duplicates & future timestamps).
    inputs_by_id: dict[str, tuple[dict[str, Any], bool]] = {}
    if source_inputs is not None:
        if not isinstance(source_inputs, Sequence) or isinstance(source_inputs, (str, bytes)):
            raise DerivedRecomputeFailure("type_error", "source_inputs must be a list or null")
        seen_in: set[str] = set()
        for idx, sin in enumerate(source_inputs):
            nin, sok = _normalize_source_input_raw(sin, idx)
            nk = _norm_key(nin["input_id"])
            if nk in seen_in:
                raise DerivedRecomputeFailure("duplicate_input_id", f"Duplicate or colliding input_id: {nin['input_id']!r}")
            seen_in.add(nk)
            if nin["updated_at_utc"] is not None and as_of_dt is not None:
                idt = parse_iso_utc(nin["updated_at_utc"], f"source_inputs[{idx}].updated_at_utc")
                if (idt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise DerivedRecomputeFailure("future_timestamp", f"source_inputs[{idx}].updated_at_utc exceeds as_of_utc")
            inputs_by_id[nin["input_id"]] = (nin, sok)

    # Normalize artifacts (detect duplicates & enforce bounds).
    artifacts_by_id: dict[str, dict[str, Any]] = {}
    if artifacts is not None:
        if not isinstance(artifacts, Sequence) or isinstance(artifacts, (str, bytes)):
            raise DerivedRecomputeFailure("type_error", "artifacts must be a list or null")
        if len(artifacts) > eff_policy["max_artifacts"]:
            raise DerivedRecomputeFailure("out_of_bounds", f"artifacts exceeds max_artifacts={eff_policy['max_artifacts']}")
        seen_a: set[str] = set()
        for idx, art in enumerate(artifacts):
            na = _normalize_artifact_raw(art, idx)
            if len(na["inputs"]) > eff_policy["max_inputs_per_artifact"]:
                raise DerivedRecomputeFailure(
                    "out_of_bounds", f"artifact {na['artifact_id']!r} exceeds max_inputs_per_artifact={eff_policy['max_inputs_per_artifact']}"
                )
            nk = _norm_key(na["artifact_id"])
            if nk in seen_a:
                raise DerivedRecomputeFailure("duplicate_artifact_id", f"Duplicate or colliding artifact_id: {na['artifact_id']!r}")
            seen_a.add(nk)
            artifacts_by_id[na["artifact_id"]] = na

    # Normalize previous_state if provided.
    norm_prev: dict[str, Any] | None = None
    prev_ok = False
    prev_mismatch = False
    if previous_state is not None:
        norm_prev, prev_ok = _normalize_state_raw(previous_state, max_history=eff_policy["max_history_per_artifact"])
        if not prev_ok:
            prev_mismatch = True
            reasons.append("previous_state_unsealed")
        if eff_surf is not None and norm_prev["surface"] != eff_surf:
            prev_mismatch = True
            reasons.append("previous_state_surface_mismatch")
        if norm_prev["policy_hash"] != policy_hash:
            prev_mismatch = True
            reasons.append("previous_state_policy_hash_mismatch")
        if as_of_dt is not None:
            sdt = parse_iso_utc(norm_prev["recorded_at_utc"], "previous_state.recorded_at_utc")
            if (sdt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise DerivedRecomputeFailure("future_timestamp", "previous_state.recorded_at_utc exceeds as_of_utc")

    # Normalize recompute records (unique per artifact_id).
    recomp_by_id: dict[str, tuple[dict[str, Any], bool]] = {}
    if recompute_records is not None:
        if not isinstance(recompute_records, Sequence) or isinstance(recompute_records, (str, bytes)):
            raise DerivedRecomputeFailure("type_error", "recompute_records must be a list or null")
        for idx, rr in enumerate(recompute_records):
            nr, rok = _normalize_recompute_record_raw(rr, idx)
            aid = nr["artifact_id"]
            if aid in recomp_by_id:
                raise DerivedRecomputeFailure("duplicate_recompute_record", f"Duplicate recompute_record for artifact {aid!r}")
            if as_of_dt is not None:
                rdt = parse_iso_utc(nr["computed_at_utc"], f"recompute_records[{idx}].computed_at_utc")
                if (rdt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise DerivedRecomputeFailure("future_timestamp", f"recompute_records[{idx}].computed_at_utc exceeds as_of_utc")
            recomp_by_id[aid] = (nr, rok)

    # Normalize rollback requests (unique per artifact_id).
    rollback_by_id: dict[str, tuple[dict[str, Any], bool]] = {}
    if rollback_requests is not None:
        if not isinstance(rollback_requests, Sequence) or isinstance(rollback_requests, (str, bytes)):
            raise DerivedRecomputeFailure("type_error", "rollback_requests must be a list or null")
        for idx, rb in enumerate(rollback_requests):
            nrb, rbok = _normalize_rollback_raw(rb, idx)
            aid = nrb["artifact_id"]
            if aid in rollback_by_id:
                raise DerivedRecomputeFailure("duplicate_rollback_request", f"Duplicate rollback_request for artifact {aid!r}")
            if as_of_dt is not None:
                bdt = parse_iso_utc(nrb["requested_at_utc"], f"rollback_requests[{idx}].requested_at_utc")
                if (bdt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise DerivedRecomputeFailure("future_timestamp", f"rollback_requests[{idx}].requested_at_utc exceeds as_of_utc")
            rollback_by_id[aid] = (nrb, rbok)

    # Topological sort (raises DerivedRecomputeFailure("dependency_cycle", ...) on cycle!).
    topo_order, missing_deps = _toposort_artifacts(artifacts_by_id)

    # Evaluate each artifact in topological order.
    artifact_audits: list[dict[str, Any]] = []
    out_artifacts: dict[str, dict[str, Any]] = {}
    out_history: dict[str, list[dict[str, Any]]] = (
        {aid: [dict(e) for e in entries] for aid, entries in norm_prev["version_history"].items()}
        if norm_prev is not None
        else {}
    )
    resolved_output_digests: dict[str, str] = {}
    resolved_statuses: dict[str, str] = {}
    rollback_receipts: list[dict[str, Any]] = []

    latest_ts: str | None = norm_prev["recorded_at_utc"] if norm_prev is not None else None
    latest_dt: datetime | None = parse_iso_utc(latest_ts, "previous_state.recorded_at_utc") if latest_ts else None

    def _bump_ts(ts_val: str | None) -> None:
        nonlocal latest_ts, latest_dt
        if ts_val is None:
            return
        dt = parse_iso_utc(ts_val, "timestamp_utc")
        if latest_dt is None or dt > latest_dt:
            latest_dt = dt
            latest_ts = ts_val

    for aid in topo_order:
        art = artifacts_by_id[aid]
        tr = art["transform"]
        tbind = compute_transform_binding(tr)
        a_reasons: list[str] = []
        a_contradictions: list[str] = []
        upstream_changed: list[str] = []
        upstream_problem: str | None = None
        missing_input_flag = False
        stale_input_flag = False
        unsealed_input_flag = False
        input_digests: dict[str, str] = {}

        if aid in missing_deps:
            missing_input_flag = True
            for dep in sorted(missing_deps[aid]):
                a_reasons.append(f"missing_artifact_dependency:{dep}")

        if is_fleet_whole_scope(art["declared_scope"]):
            fleet_scope_claim = True
            a_contradictions.append(f"subset_presented_as_fleet_whole:{aid}")
            a_reasons.append(f"subset_presented_as_fleet_whole:{aid}")

        for iref in art["inputs"]:
            iid = iref["input_id"]
            ikind = iref["kind"]
            if ikind == "source":
                if iid not in inputs_by_id:
                    missing_input_flag = True
                    a_reasons.append(f"missing_source_input:{iid}")
                    continue
                sin, sin_ok = inputs_by_id[iid]
                _bump_ts(sin["updated_at_utc"])
                if not sin_ok:
                    unsealed_input_flag = True
                    a_reasons.append(f"unsealed_source_input:{iid}")
                if sin["digest"] is None:
                    missing_input_flag = True
                    a_reasons.append(f"null_source_digest:{iid}")
                    continue
                if sin["updated_at_utc"] is not None and as_of_dt is not None:
                    age_i = (as_of_dt - parse_iso_utc(sin["updated_at_utc"], "source_input.updated_at_utc")).total_seconds()
                    if age_i > eff_policy["max_record_age_seconds"]:
                        stale_input_flag = True
                        a_reasons.append(f"stale_source_input:{iid}")
                input_digests[f"source:{iid}"] = sin["digest"]
            else:
                if iid in missing_deps.get(aid, []):
                    continue
                ust = resolved_statuses.get(iid, "unknown")
                if ust in ("recomputed", "rollback_recorded"):
                    upstream_changed.append(iid)
                    a_reasons.append(f"upstream_artifact_changed:{iid}")
                elif ust != "valid_cache_hit":
                    upstream_problem = upstream_problem or ust
                    a_reasons.append(f"upstream_artifact_{ust}:{iid}")
                if iid in resolved_output_digests:
                    input_digests[f"artifact:{iid}"] = resolved_output_digests[iid]
                elif ust == "incomplete":
                    missing_input_flag = True
                    a_reasons.append(f"missing_upstream_output_digest:{iid}")
                else:
                    a_reasons.append(f"upstream_output_pending:{iid}")

        # Check caller-declared input digest claims (never trusted).
        if art["declared_input_digests"] is not None:
            for dk, dv in sorted(art["declared_input_digests"].items()):
                actual = input_digests.get(dk)
                if actual is not None and actual != dv:
                    a_contradictions.append(f"declared_input_digest_mismatch:{aid}:{dk}")

        inputs_digest = compute_inputs_digest(input_digests)
        artifact_key = compute_artifact_key(aid, inputs_digest, tbind)

        prior_rec = norm_prev["artifacts"].get(aid) if (norm_prev is not None and not prev_mismatch) else None
        prior_hist = out_history.get(aid, [])
        next_version = (prior_hist[-1]["version"] + 1) if prior_hist else 1

        # Determine whether prior receipt is still valid without recompute.
        invalidation_reasons: list[str] = []
        prior_stale = False
        if prev_mismatch:
            invalidation_reasons.append("previous_state_mismatch")
        elif prior_rec is None:
            invalidation_reasons.append("initial_compute")
        else:
            if prior_rec["surface"] != eff_surf:
                invalidation_reasons.append("prior_surface_mismatch")
            if prior_rec["policy_hash"] != policy_hash:
                invalidation_reasons.append("prior_policy_hash_mismatch")
            if prior_rec["has_errors"] or prior_rec["error_rows"] > 0:
                invalidation_reasons.append("prior_had_errors")
            if as_of_dt is not None:
                pdt = parse_iso_utc(prior_rec["recorded_at_utc"], "prior_receipt.recorded_at_utc")
                if (as_of_dt - pdt).total_seconds() > eff_policy["max_record_age_seconds"]:
                    prior_stale = True
                    invalidation_reasons.append("prior_receipt_stale")
            if prior_rec["transform_binding"] != tbind:
                invalidation_reasons.append(f"transform_changed:{tr['kind']}")
            for k in sorted(set(input_digests.keys()) | set(prior_rec["input_digests"].keys())):
                if input_digests.get(k) != prior_rec["input_digests"].get(k):
                    if k.startswith("artifact:"):
                        invalidation_reasons.append(f"upstream_digest_changed:{k.split(':', 1)[1]}")
                    else:
                        invalidation_reasons.append(f"input_digest_changed:{k.split(':', 1)[1]}")
            if upstream_changed:
                invalidation_reasons.append("upstream_recomputed")

        a_reasons.extend(invalidation_reasons)

        # Handle explicit rollback request if present.
        rb_entry = rollback_by_id.get(aid)
        rr_entry = recomp_by_id.get(aid)

        status: str
        recomputed = False
        cache_hit = False
        retained_receipt = False
        tot_rows = succ_rows = err_rows = 0
        out_digest: str | None = None
        receipt_out: dict[str, Any] | None = None
        receipt_version = prior_rec["version"] if prior_rec is not None else None
        restored_from: int | None = None
        recompute_reasons_out = sorted(set(invalidation_reasons))

        if rb_entry is not None:
            rb, rb_ok = rb_entry
            _bump_ts(rb["requested_at_utc"])
            if not rb_ok:
                status = "incomplete"
                a_reasons.append("rollback_request_unsealed")
            elif rb["surface"] != eff_surf:
                status = "blocked_lineage_mismatch"
                a_reasons.append("rollback_surface_mismatch")
            elif not rb["explicit_rollback"]:
                status = "blocked_lineage_mismatch"
                a_reasons.append("silent_rollback_forbidden")
            elif norm_prev is None or prev_mismatch:
                status = "blocked_lineage_mismatch"
                a_reasons.append("rollback_without_valid_state")
            else:
                target = next((h for h in prior_hist if h["version"] == rb["target_version"]), None)
                if target is None:
                    status = "blocked_lineage_mismatch"
                    a_reasons.append("rollback_target_version_not_found")
                else:
                    restored_from = target["version"]
                    receipt_version = next_version
                    recompute_reasons_out = ["explicit_rollback"]
                    receipt_out = build_artifact_receipt(
                        artifact_id=aid,
                        surface=eff_surf or "generic_fixture",
                        policy_hash=policy_hash,
                        version=next_version,
                        input_digests=target["input_digests"],
                        transform={
                            "transform_id": target["transform_id"],
                            "version": target["transform_version"],
                            "kind": target["transform_kind"],
                            "digest": target["transform_digest"],
                        },
                        output_digest=target["output_digest"],
                        total_rows=target["total_rows"],
                        succeeded_rows=target["succeeded_rows"],
                        error_rows=target["error_rows"],
                        recompute_reasons=recompute_reasons_out,
                        recorded_at_utc=rb["requested_at_utc"],
                        restored_from_version=restored_from,
                    )
                    out_artifacts[aid] = receipt_out
                    out_history.setdefault(aid, []).append(receipt_out)
                    tot_rows = receipt_out["total_rows"]
                    succ_rows = receipt_out["succeeded_rows"]
                    err_rows = receipt_out["error_rows"]
                    out_digest = receipt_out["output_digest"]
                    resolved_output_digests[aid] = out_digest
                    rollback_receipts.append(
                        {
                            "artifact_id": aid,
                            "new_version": next_version,
                            "restored_from_version": restored_from,
                            "reason": rb["reason"],
                            "requested_by": rb["requested_by"],
                            "request_seal": rb["request_seal"],
                            "receipt_seal": receipt_out["receipt_seal"],
                            "history_preserved_count": len(out_history[aid]),
                            "absence_claimable": False,
                        }
                    )
                    status = "recomputed_with_errors" if err_rows > 0 else "rollback_recorded"
                    recomputed = True
        elif missing_input_flag or unsealed_input_flag or eff_surf is None or as_of_dt is None:
            status = "incomplete"
        elif stale_input_flag:
            status = "stale_record"
        elif upstream_problem is not None:
            if upstream_problem in ("blocked_lineage_mismatch",):
                status = "blocked_lineage_mismatch"
            elif upstream_problem == "stale_record":
                status = "stale_record"
            elif upstream_problem == "incomplete":
                status = "incomplete"
            elif upstream_problem == "recomputed_with_errors":
                status = "invalidated_needs_recompute"
                a_reasons.append("upstream_has_errors")
            else:
                status = "invalidated_needs_recompute"
        elif not invalidation_reasons and prior_rec is not None:
            # Strict cache hit — retain prior sealed receipt unchanged!
            status = "valid_cache_hit"
            cache_hit = True
            retained_receipt = True
            receipt_out = dict(prior_rec)
            out_artifacts[aid] = receipt_out
            tot_rows = receipt_out["total_rows"]
            succ_rows = receipt_out["succeeded_rows"]
            err_rows = receipt_out["error_rows"]
            out_digest = receipt_out["output_digest"]
            resolved_output_digests[aid] = out_digest
            recompute_reasons_out = []
        elif rr_entry is not None:
            rr, rr_ok = rr_entry
            _bump_ts(rr["computed_at_utc"])
            if not rr_ok:
                status = "incomplete"
                a_reasons.append("recompute_record_unsealed")
            elif (
                rr["surface"] != eff_surf
                or rr["policy_hash"] != policy_hash
                or rr["inputs_digest"] != inputs_digest
                or rr["transform_binding"] != tbind
            ):
                status = "blocked_lineage_mismatch"
                a_reasons.append("recompute_record_lineage_mismatch")
            elif as_of_dt is not None and (as_of_dt - parse_iso_utc(rr["computed_at_utc"], "computed_at_utc")).total_seconds() > eff_policy["max_record_age_seconds"]:
                status = "stale_record"
                a_reasons.append("recompute_record_stale")
            else:
                tot_rows = rr["total_rows"]
                succ_rows = rr["succeeded_rows"]
                err_rows = rr["error_rows"]
                if tot_rows == 0:
                    status = "unknown"
                    a_reasons.append("empty_recompute_rows")
                else:
                    receipt_version = next_version
                    receipt_out = build_artifact_receipt(
                        artifact_id=aid,
                        surface=eff_surf,
                        policy_hash=policy_hash,
                        version=next_version,
                        input_digests=input_digests,
                        transform=tr,
                        output_digest=rr["output_digest"],
                        total_rows=tot_rows,
                        succeeded_rows=succ_rows,
                        error_rows=err_rows,
                        recompute_reasons=recompute_reasons_out or ["recomputed"],
                        recorded_at_utc=rr["computed_at_utc"],
                    )
                    out_artifacts[aid] = receipt_out
                    out_history.setdefault(aid, []).append(receipt_out)
                    out_digest = receipt_out["output_digest"]
                    resolved_output_digests[aid] = out_digest
                    recomputed = True
                    status = "recomputed_with_errors" if err_rows > 0 else "recomputed"
        elif prior_stale:
            status = "stale_record"
        elif prev_mismatch:
            status = "blocked_lineage_mismatch"
        else:
            status = "invalidated_needs_recompute"

        # Never trust caller-supplied cache-hit claim!
        if art["declared_cache_hit"] is True and not cache_hit:
            a_contradictions.append(f"claimed_cache_hit_contradicts_{status}:{aid}")
        if art["declared_label"] is not None and art["declared_label"].lower() in FAVOURABLE_LABELS and status not in VALID_COMPLETED_STATUSES:
            a_contradictions.append(f"favourable_label_{art['declared_label'].lower()}_contradicts_{status}:{aid}")

        contradictions.extend(a_contradictions)
        resolved_statuses[aid] = status

        artifact_audits.append(
            {
                "artifact_id": aid,
                "transform_id": tr["transform_id"],
                "transform_version": tr["version"],
                "transform_kind": tr["kind"],
                "transform_digest": tr["digest"],
                "transform_binding": tbind,
                "input_digests": input_digests,
                "inputs_digest": inputs_digest,
                "artifact_key": artifact_key,
                "status": status,
                "recomputed": recomputed,
                "cache_hit": cache_hit,
                "retained_receipt": retained_receipt,
                "version": receipt_version,
                "restored_from_version": restored_from,
                "output_digest": out_digest,
                "receipt_seal": receipt_out["receipt_seal"] if receipt_out is not None else None,
                "total_rows": tot_rows,
                "succeeded_rows": succ_rows,
                "error_rows": err_rows,
                "recompute_reasons": sorted(set(recompute_reasons_out if not cache_hit else [])),
                "reasons": sorted(set(a_reasons)),
                "contradictions": sorted(set(a_contradictions)),
                "absence_claimable": False,
            }
        )

    # Compute subgraph lists & check declared_affected_ids omission abuse.
    valid_cached_ids = sorted(a["artifact_id"] for a in artifact_audits if a["status"] == "valid_cache_hit")
    recompute_ids = sorted(a["artifact_id"] for a in artifact_audits if a["status"] in ("recomputed", "recomputed_with_errors", "rollback_recorded"))
    invalidated_ids = sorted(a["artifact_id"] for a in artifact_audits if a["status"] == "invalidated_needs_recompute")
    error_ids = sorted(a["artifact_id"] for a in artifact_audits if a["error_rows"] > 0 or a["status"] == "recomputed_with_errors")
    rollback_ids = sorted(a["artifact_id"] for a in artifact_audits if a["status"] == "rollback_recorded")
    actual_affected = sorted(a["artifact_id"] for a in artifact_audits if a["status"] != "valid_cache_hit")

    if eff_decl_affected is not None:
        omitted = sorted(set(actual_affected) - set(eff_decl_affected))
        for oid in omitted:
            contradictions.append(f"dependent_omitted_from_cascade:{oid}")

    # Denominator derived strictly from artifact_audits.
    denom = {
        "artifact_count": len(artifact_audits),
        "valid_cache_hit_count": sum(1 for a in artifact_audits if a["status"] == "valid_cache_hit"),
        "recomputed_count": sum(1 for a in artifact_audits if a["status"] == "recomputed"),
        "recomputed_with_errors_count": sum(1 for a in artifact_audits if a["status"] == "recomputed_with_errors"),
        "rollback_count": sum(1 for a in artifact_audits if a["status"] == "rollback_recorded"),
        "invalidated_count": sum(1 for a in artifact_audits if a["status"] == "invalidated_needs_recompute"),
        "blocked_count": sum(1 for a in artifact_audits if a["status"] == "blocked_lineage_mismatch"),
        "stale_count": sum(1 for a in artifact_audits if a["status"] == "stale_record"),
        "incomplete_count": sum(1 for a in artifact_audits if a["status"] == "incomplete"),
        "unknown_count": sum(1 for a in artifact_audits if a["status"] == "unknown"),
        "total_rows": sum(a["total_rows"] for a in artifact_audits),
        "succeeded_rows": sum(a["succeeded_rows"] for a in artifact_audits),
        "error_rows": sum(a["error_rows"] for a in artifact_audits),
    }

    incomplete_inputs = eff_rid is None or eff_surf is None or as_of_dt is None or artifacts is None or source_inputs is None
    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")
    if artifacts is None:
        reasons.append("missing_artifacts")
    if source_inputs is None:
        reasons.append("missing_source_inputs")

    if prev_mismatch or denom["blocked_count"] > 0:
        verdict = "blocked_lineage_mismatch"
        partial = True
        complete = False
        claim_blocked = True
    elif denom["stale_count"] > 0:
        verdict = "stale_record"
        partial = True
        complete = False
        claim_blocked = True
    elif incomplete_inputs or denom["incomplete_count"] > 0:
        verdict = "incomplete"
        partial = True
        complete = False
        claim_blocked = True
    elif len(artifact_audits) == 0:
        verdict = "unknown"
        partial = True
        complete = False
        claim_blocked = True
        reasons.append("empty_artifact_graph")
    elif denom["unknown_count"] > 0:
        verdict = "unknown"
        partial = True
        complete = False
        claim_blocked = True
    elif denom["error_rows"] > 0 or denom["recomputed_with_errors_count"] > 0:
        verdict = "partial_with_errors"
        partial = True
        complete = False
        claim_blocked = True
    elif denom["invalidated_count"] > 0:
        verdict = "partial_invalidated"
        partial = True
        complete = False
        claim_blocked = True
    elif fleet_scope_claim:
        verdict = "incomplete"
        partial = True
        complete = False
        claim_blocked = True
    else:
        verdict = "completed_incremental"
        partial = False
        complete = True
        claim_blocked = False

    if eff_lbl is not None and eff_lbl.lower() in FAVOURABLE_LABELS and verdict != "completed_incremental":
        contradictions.append(f"favourable_label_{eff_lbl.lower()}_contradicts_{verdict}")

    for a in artifact_audits:
        reasons.extend(a["reasons"])

    state_out: dict[str, Any] | None = None
    if eff_surf is not None and latest_ts is not None and out_artifacts and not prev_mismatch and verdict != "blocked_lineage_mismatch":
        state_out = build_state_snapshot(
            surface=eff_surf,
            policy_hash=policy_hash,
            recorded_at_utc=latest_ts,
            artifacts=out_artifacts,
            version_history=out_history,
        )

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="derived_recompute",
        candidate_verdict=verdict,
        records={"artifacts": artifacts, "source_inputs": source_inputs, "recompute_records": recompute_records},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "fleet_id": eff_fleet or "unknown",
        "as_of_utc": as_of_utc,
        "recorded_at_utc": latest_ts,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "partial": partial,
        "complete": complete,
        "claim_blocked": claim_blocked,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "declared_affected_ids": eff_decl_affected,
        "topological_order": topo_order,
        "valid_cached_artifact_ids": valid_cached_ids,
        "recompute_artifact_ids": recompute_ids,
        "invalidated_artifact_ids": invalidated_ids,
        "error_artifact_ids": error_ids,
        "rollback_artifact_ids": rollback_ids,
        "denominator": denom,
        "artifact_audits": artifact_audits,
        "rollback_receipts": rollback_receipts,
        "state_in_seal": norm_prev["state_seal"] if norm_prev is not None else None,
        "state_out": state_out,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DERIVED_RECOMPUTE_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Reject unknown keys, invalid seals, and re-derive lineage/counts/subgraph/verdict from artifact_audits."""
    if not isinstance(report, Mapping):
        raise DerivedRecomputeFailure("type_error", "report must be a mapping")
    unknown_keys = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown_keys:
        raise DerivedRecomputeFailure("unknown_key", f"Unknown key(s) in evaluation report: {unknown_keys}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise DerivedRecomputeFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise DerivedRecomputeFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise DerivedRecomputeFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise DerivedRecomputeFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise DerivedRecomputeFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise DerivedRecomputeFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise DerivedRecomputeFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    eff_policy = validate_policy(report["policy"])
    exp_ph = compute_policy_hash(eff_policy)
    if report["policy_hash"] != exp_ph:
        raise DerivedRecomputeFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise DerivedRecomputeFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    for bf in ("partial", "complete", "claim_blocked", "label_contradicts_shape", "fleet_wide_verified"):
        if not isinstance(report[bf], bool):
            raise DerivedRecomputeFailure("type_error", f"report.{bf} must be a strict bool")
    if report["fleet_wide_verified"] is not False:
        raise DerivedRecomputeFailure("rederivation_mismatch", "fleet_wide_verified must be false")

    audits = report["artifact_audits"]
    if not isinstance(audits, list):
        raise DerivedRecomputeFailure("type_error", "artifact_audits must be a list")

    seen_aids: set[str] = set()
    for a in audits:
        if not isinstance(a, Mapping) or a.get("absence_claimable") is not False:
            raise DerivedRecomputeFailure("rederivation_mismatch", "Invalid artifact_audit or absence_claimable != false")
        aid = a.get("artifact_id")
        if not isinstance(aid, str) or _norm_key(aid) in seen_aids:
            raise DerivedRecomputeFailure("rederivation_mismatch", f"Duplicate or invalid artifact_audit id: {aid!r}")
        seen_aids.add(_norm_key(aid))
        st = a.get("status")
        if st not in ARTIFACT_STATUSES:
            raise DerivedRecomputeFailure("rederivation_mismatch", f"Invalid artifact status: {st!r}")
        # Re-derive lineage digests!
        idigs = a.get("input_digests")
        if not isinstance(idigs, Mapping):
            raise DerivedRecomputeFailure("rederivation_mismatch", f"artifact_audit[{aid}].input_digests must be a mapping")
        exp_idig = compute_inputs_digest(idigs)
        if a.get("inputs_digest") != exp_idig:
            raise DerivedRecomputeFailure("forged_lineage_digest", f"artifact_audit[{aid}].inputs_digest disagrees with input_digests")
        exp_tbind = compute_transform_binding(
            {
                "transform_id": a.get("transform_id"),
                "version": a.get("transform_version"),
                "kind": a.get("transform_kind"),
                "digest": a.get("transform_digest"),
            }
        )
        if a.get("transform_binding") != exp_tbind:
            raise DerivedRecomputeFailure("forged_lineage_digest", f"artifact_audit[{aid}].transform_binding mismatch")
        exp_akey = compute_artifact_key(aid, exp_idig, exp_tbind)
        if a.get("artifact_key") != exp_akey:
            raise DerivedRecomputeFailure("forged_lineage_digest", f"artifact_audit[{aid}].artifact_key mismatch")
        tot = _require_strict_int(a.get("total_rows"), "artifact_audit.total_rows", lo=0, hi=MAX_ROWS_CEILING)
        succ = _require_strict_int(a.get("succeeded_rows"), "artifact_audit.succeeded_rows", lo=0, hi=MAX_ROWS_CEILING)
        err = _require_strict_int(a.get("error_rows"), "artifact_audit.error_rows", lo=0, hi=MAX_ROWS_CEILING)
        if succ + err != tot:
            raise DerivedRecomputeFailure("row_denominator_mismatch", f"artifact_audit[{aid}] row counts do not sum")
        if st == "valid_cache_hit" and (a.get("cache_hit") is not True or a.get("recomputed") is not False or a.get("receipt_seal") is None):
            raise DerivedRecomputeFailure("rederivation_mismatch", f"artifact_audit[{aid}] cache_hit flags inconsistent")
        if st == "valid_cache_hit" and err > 0:
            raise DerivedRecomputeFailure("rederivation_mismatch", f"artifact_audit[{aid}] cache_hit cannot carry error_rows > 0")

    exp_denom = {
        "artifact_count": len(audits),
        "valid_cache_hit_count": sum(1 for a in audits if a["status"] == "valid_cache_hit"),
        "recomputed_count": sum(1 for a in audits if a["status"] == "recomputed"),
        "recomputed_with_errors_count": sum(1 for a in audits if a["status"] == "recomputed_with_errors"),
        "rollback_count": sum(1 for a in audits if a["status"] == "rollback_recorded"),
        "invalidated_count": sum(1 for a in audits if a["status"] == "invalidated_needs_recompute"),
        "blocked_count": sum(1 for a in audits if a["status"] == "blocked_lineage_mismatch"),
        "stale_count": sum(1 for a in audits if a["status"] == "stale_record"),
        "incomplete_count": sum(1 for a in audits if a["status"] == "incomplete"),
        "unknown_count": sum(1 for a in audits if a["status"] == "unknown"),
        "total_rows": sum(a["total_rows"] for a in audits),
        "succeeded_rows": sum(a["succeeded_rows"] for a in audits),
        "error_rows": sum(a["error_rows"] for a in audits),
    }
    for sf in ("run_id", "surface", "fleet_id"):
        if not isinstance(report[sf], str) or not report[sf].strip():
            raise DerivedRecomputeFailure("type_error", f"report.{sf} must be a non-empty str")
    if not isinstance(report["reasons"], list) or not isinstance(report["contradictions"], list):
        raise DerivedRecomputeFailure("type_error", "report.reasons and report.contradictions must be lists")

    as_of_dt: datetime | None = None
    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
    rec_dt: datetime | None = None
    if report["recorded_at_utc"] is not None:
        rec_dt = parse_iso_utc(report["recorded_at_utc"], "report.recorded_at_utc")
        if as_of_dt is not None and (rec_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
            raise DerivedRecomputeFailure("future_timestamp", "report.recorded_at_utc exceeds as_of_utc")

    if not isinstance(report["denominator"], Mapping):
        raise DerivedRecomputeFailure("type_error", "report.denominator must be a mapping")
    if dict(report["denominator"]) != exp_denom:
        raise DerivedRecomputeFailure("rederivation_mismatch", "denominator disagrees with artifact_audits")

    if list(report["valid_cached_artifact_ids"]) != sorted(a["artifact_id"] for a in audits if a["status"] == "valid_cache_hit"):
        raise DerivedRecomputeFailure("rederivation_mismatch", "valid_cached_artifact_ids disagrees with artifact_audits")
    if list(report["recompute_artifact_ids"]) != sorted(
        a["artifact_id"] for a in audits if a["status"] in ("recomputed", "recomputed_with_errors", "rollback_recorded")
    ):
        raise DerivedRecomputeFailure("rederivation_mismatch", "recompute_artifact_ids disagrees with artifact_audits")
    if list(report["invalidated_artifact_ids"]) != sorted(a["artifact_id"] for a in audits if a["status"] == "invalidated_needs_recompute"):
        raise DerivedRecomputeFailure("rederivation_mismatch", "invalidated_artifact_ids disagrees with artifact_audits")
    if list(report["error_artifact_ids"]) != sorted(a["artifact_id"] for a in audits if a["error_rows"] > 0 or a["status"] == "recomputed_with_errors"):
        raise DerivedRecomputeFailure("rederivation_mismatch", "error_artifact_ids disagrees with artifact_audits")
    if list(report["rollback_artifact_ids"]) != sorted(a["artifact_id"] for a in audits if a["status"] == "rollback_recorded"):
        raise DerivedRecomputeFailure("rederivation_mismatch", "rollback_artifact_ids disagrees with artifact_audits")

    decl_scope = report["declared_scope"]
    scope_is_fleet = is_fleet_whole_scope(decl_scope)
    has_subset_contradiction = scope_is_fleet or any(
        "subset_presented_as_fleet_whole" in str(c) for c in report["contradictions"]
    ) or any(
        "subset_presented_as_fleet_whole" in str(c)
        for a in audits
        for c in (a.get("contradictions") or [])
    )
    if scope_is_fleet and not any("subset_presented_as_fleet_whole" in str(c) for c in report["contradictions"]):
        raise DerivedRecomputeFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")

    if verdict == "completed_incremental":
        if report["partial"] is not False or report["complete"] is not True or report["claim_blocked"] is not False:
            raise DerivedRecomputeFailure("rederivation_mismatch", "completed_incremental flags inconsistent")
        if not audits or exp_denom["error_rows"] > 0:
            raise DerivedRecomputeFailure("rederivation_mismatch", "completed_incremental cannot be empty or carry error_rows")
        if has_subset_contradiction:
            raise DerivedRecomputeFailure("rederivation_mismatch", "subset_presented_as_fleet_whole cannot read completed_incremental")
        if report["as_of_utc"] is None or report["recorded_at_utc"] is None:
            raise DerivedRecomputeFailure("missing_report_fields", "completed_incremental requires non-null as_of_utc and recorded_at_utc")
        if report["surface"] not in VALID_SURFACES:
            raise DerivedRecomputeFailure("unsupported_surface", f"completed_incremental requires valid surface (got {report['surface']!r})")
        if report["state_out"] is None:
            raise DerivedRecomputeFailure("missing_state_out", "completed_incremental requires non-null sealed state_out")
        for key in ("recomputed_with_errors_count", "invalidated_count", "blocked_count", "stale_count", "incomplete_count", "unknown_count"):
            if exp_denom[key] != 0:
                raise DerivedRecomputeFailure("rederivation_mismatch", f"completed_incremental cannot have {key}={exp_denom[key]}")
    else:
        if report["complete"] is not False or report["claim_blocked"] is not True:
            raise DerivedRecomputeFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} cannot be complete or unblocked")
        if not isinstance(report["reasons"], list) or not report["reasons"]:
            raise DerivedRecomputeFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} cannot drop reasons")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise DerivedRecomputeFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    if report["declared_label"] and report["declared_label"].lower() in FAVOURABLE_LABELS and verdict != "completed_incremental":
        if not report["contradictions"]:
            raise DerivedRecomputeFailure("rederivation_mismatch", "dropped contradiction on favourable label")

    if report["state_out"] is not None:
        norm_st, st_ok = _normalize_state_raw(report["state_out"], max_history=eff_policy["max_history_per_artifact"])
        if not st_ok:
            raise DerivedRecomputeFailure("forged_state_seal", "state_out missing or invalid seal")
        if as_of_dt is not None:
            st_dt = parse_iso_utc(norm_st["recorded_at_utc"], "state_out.recorded_at_utc")
            if (st_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise DerivedRecomputeFailure("future_timestamp", "state_out.recorded_at_utc exceeds as_of_utc")
        if verdict == "completed_incremental":
            for a in audits:
                aid = a["artifact_id"]
                if aid not in norm_st["artifacts"] or norm_st["artifacts"][aid]["receipt_seal"] != a.get("receipt_seal"):
                    raise DerivedRecomputeFailure("rederivation_mismatch", f"state_out missing or mismatched receipt for {aid!r}")


def verify_derived_recompute_evaluation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    as_of_utc: str | None = None,
    artifacts: Sequence[Mapping[str, Any]] | None = None,
    source_inputs: Sequence[Mapping[str, Any]] | None = None,
    previous_state: Mapping[str, Any] | None = None,
    recompute_records: Sequence[Mapping[str, Any]] | None = None,
    rollback_requests: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_affected_ids: Sequence[str] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = any(x is not None for x in (artifacts, source_inputs, previous_state, recompute_records, rollback_requests))
    if not source_supplied:
        for field, expected in (("run_id", run_id), ("surface", surface), ("fleet_id", fleet_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise DerivedRecomputeFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_derived_recompute(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        as_of_utc=as_of_utc,
        artifacts=artifacts,
        source_inputs=source_inputs,
        previous_state=previous_state,
        recompute_records=recompute_records,
        rollback_requests=rollback_requests,
        policy=policy,
        declared_affected_ids=declared_affected_ids,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise DerivedRecomputeFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed evaluation disagrees with re-derived lineage/counts/verdict from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def export_derived_recompute_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before KG export."""
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise DerivedRecomputeFailure("type_error", "verify_source must be a mapping or null")
        verify_derived_recompute_evaluation(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"derived_recompute:{report['run_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append({"subject": subject, "predicate": predicate, "object": obj, "provenance": prov, "inferred": False})

    d = report["denominator"]
    _add(subj, "drvrec_run_id", str(report["run_id"]))
    _add(subj, "drvrec_surface", str(report["surface"]))
    _add(subj, "drvrec_verdict", str(report["verdict"]))
    _add(subj, "drvrec_partial", str(bool(report["partial"])).lower())
    _add(subj, "drvrec_complete", str(bool(report["complete"])).lower())
    _add(subj, "drvrec_claim_blocked", str(bool(report["claim_blocked"])).lower())
    for k in (
        "artifact_count",
        "valid_cache_hit_count",
        "recomputed_count",
        "recomputed_with_errors_count",
        "rollback_count",
        "invalidated_count",
        "blocked_count",
        "stale_count",
        "incomplete_count",
        "unknown_count",
        "total_rows",
        "succeeded_rows",
        "error_rows",
    ):
        _add(subj, f"drvrec_{k}", str(d[k]))
    for aid in report["valid_cached_artifact_ids"]:
        _add(subj, "drvrec_valid_cached_artifact", str(aid))
    for aid in report["recompute_artifact_ids"]:
        _add(subj, "drvrec_recomputed_artifact", str(aid))
    for aid in report["invalidated_artifact_ids"]:
        _add(subj, "drvrec_invalidated_artifact", str(aid))
    for aid in report["error_artifact_ids"]:
        _add(subj, "drvrec_error_artifact", str(aid))
    for aid in report["rollback_artifact_ids"]:
        _add(subj, "drvrec_rollback_artifact", str(aid))
    _add(subj, "drvrec_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    for c in report["contradictions"]:
        _add(subj, "drvrec_contradiction", str(c))
    _add(subj, "drvrec_export_verification", export_verification)
    _add(subj, "drvrec_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_knowledge_image(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified incremental artifact freshness/validity to ``knowledge_image`` (claim_proven=false)."""
    _verify_report_internal_consistency(report)
    d = report["denominator"]
    return {
        "schema": "derived_recompute.knowledge_image_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "valid_cached_artifact_ids": list(report["valid_cached_artifact_ids"]),
        "invalidated_artifact_ids": list(report["invalidated_artifact_ids"]),
        "stale_count": d["stale_count"],
        "error_rows": d["error_rows"],
        "claim_blocked": report["claim_blocked"],
        "fleet_wide_verified": False,
        "claim_proven": False,
        "absence_claimable": False,
    }


def project_to_patchbay(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified lineage DAG & recompute reasons to ``patchbay`` session-graph vocabulary."""
    _verify_report_internal_consistency(report)
    nodes = [
        {
            "artifact_id": a["artifact_id"],
            "status": a["status"],
            "version": a["version"],
            "recompute_reasons": list(a["recompute_reasons"]),
            "error_rows": a["error_rows"],
            "absence_claimable": False,
        }
        for a in report["artifact_audits"]
    ]
    return {
        "schema": "derived_recompute.patchbay_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "topological_order": list(report["topological_order"]),
        "nodes": nodes,
        "rollback_count": report["denominator"]["rollback_count"],
        "absence_claimable": False,
    }


def project_to_dag_runner(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified affected subgraph vs valid cached subgraph to ``dag_runner`` selective recompute plan."""
    _verify_report_internal_consistency(report)
    affected = sorted(
        a["artifact_id"] for a in report["artifact_audits"] if a["status"] != "valid_cache_hit"
    )
    return {
        "schema": "derived_recompute.dag_runner_projection/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "valid_cached_artifact_ids": list(report["valid_cached_artifact_ids"]),
        "recompute_artifact_ids": list(report["recompute_artifact_ids"]),
        "affected_subgraph_ids": affected,
        "partial": report["partial"],
        "complete": report["complete"],
        "claim_blocked": report["claim_blocked"],
        "fleet_wide_verified": False,
        "absence_claimable": False,
    }
