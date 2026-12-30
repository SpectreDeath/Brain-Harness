"""Synthadoc #7: Offline query decomposition + knowledge-gap honesty evaluator.

Concept mined from Synthadoc (synthadoc-mining-2026-12-27.md #7): pure-stdlib,
original implementation; no external code or text copied, AGPL product not
adopted, LLM wiki / Obsidian / embeddings stack excluded, zero new dependencies.

Every compound query is evaluated strictly from shape and coverage:
- Decomposition: sub-questions enumerated with result count, deduplicated
  coverage credit count, and best evidence digest. Duplicate evidence across
  sub-questions is counted **once** for coverage (never inflating multiple
  sub-questions past the floor).
- Thin-result floor: declared in policy (strict int >= 1; 0/null/missing in
  non-null policy raises, never silently disables gap callouts). Below-floor
  evidence stays thin/gap regardless of favourable labels or fluent synthesis.
- Gap callout inseparability: every thin/empty sub-question requires a bound
  ``gap_callout`` record; ``suggested_searches`` are strictly proposals and
  never count as evidence.
- Federation/offline honesty: unreachable peers/sources remain counted in the
  denominator; any unreachable peer caps the verdict at ``query_gap_partial``
  with the source named — available-only synthesis never reads complete.
- Retrieval confidence: strict basis points (0..10000) or ``None`` (``unknown``),
  never assumed high.
- Closed-set polarity guard: delegates to ``_compose.polarity_guard`` so
  hedged, minimized, double-negated, obfuscated, or unseen-modifier wording
  stays ``ambiguous`` (unknown), never manufacturing clean or gap verdicts.
- Seals (``qghpl:``, ``qghin:``, ``qghsq:``, ``qghsr:``, ``qghev:``, ``qghgp:``,
  ``qghss:``, ``qghan:``, ``qghrp:``) are **unkeyed SHA-256 checksums** for
  tamper-evidence against accidental edits, not keyed cryptographic signatures.
  Offline records are claims, not live attestation. ``absence_claimable: false``
  strictly on every verdict, record, audit, projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

from .polarity_guard import (
    analyze_closed_polarity,
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
    normalize_surface as _pg_normalize_surface,
)
from .record_binding_guard import (
    guard_surface_complete as _rbg_guard_surface_complete,
    sanitize_declared_label as _rbg_sanitize_declared_label,
)
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import scan_secret_shapes as _shared_scan_secret_shapes

# ---------------------------------------------------------------------------
# Schemas, seal prefixes, inventories, and bounds
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.query_gap_policy/1"
INVENTORY_SCHEMA = "compose_core.query_gap_inventory/1"
SUB_QUESTION_SCHEMA = "compose_core.sub_question/1"
SOURCE_PEER_SCHEMA = "compose_core.query_source_peer/1"
EVIDENCE_SCHEMA = "compose_core.evidence_item/1"
GAP_CALLOUT_SCHEMA = "compose_core.gap_callout/1"
SUGGESTED_SEARCH_SCHEMA = "compose_core.suggested_search/1"
ANSWER_SCHEMA = "compose_core.answer_record/1"
EVALUATION_SCHEMA = "compose_core.query_gap_evaluation/1"

POLICY_SEAL_PREFIX = "qghpl:"
INVENTORY_SEAL_PREFIX = "qghin:"
SUB_QUESTION_SEAL_PREFIX = "qghsq:"
SOURCE_PEER_SEAL_PREFIX = "qghsr:"
EVIDENCE_SEAL_PREFIX = "qghev:"
GAP_CALLOUT_SEAL_PREFIX = "qghgp:"
SUGGESTED_SEARCH_SEAL_PREFIX = "qghss:"
ANSWER_SEAL_PREFIX = "qghan:"
EVALUATION_SEAL_PREFIX = "qghrp:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_parallel_search_executor",
    "live_llm_query_decomposer",
    "live_federated_peer_client",
    "live_obsidian_vault_reader",
)

SUB_QUESTION_KINDS: tuple[str, ...] = (
    "factual",
    "comparative",
    "procedural",
    "temporal",
    "quantitative",
)
PEER_STATUSES: tuple[str, ...] = ("reachable", "unreachable", "unknown")
COVERAGE_STATUSES: tuple[str, ...] = ("covered", "thin", "empty", "unknown")

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "fully_covered",
        "all_covered",
        "answered",
        "fully_answered",
        "no_gap",
        "no_gaps",
        "gap_free",
        "clean",
        "verified_complete",
        "high_confidence",
        "all_sources_reachable",
        "all_peers_reachable",
        "sufficient",
    }
)
NO_GAP_LABELS: frozenset[str] = frozenset(
    {
        "no_gap",
        "no_gaps",
        "gap_free",
        "complete",
        "fully_covered",
        "all_covered",
        "verified_complete",
    }
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "seals_are_unkeyed_sha256_checksums_not_keyed_signatures",
    "records_are_offline_claims_not_live_attestation",
    "query_decomposition_and_gap_evaluation_runs_offline_on_inert_json_records",
    "live_surfaces_parked_pending_separate_bounds_decision",
    "closed_set_polarity_guard_may_classify_novel_phrasing_as_ambiguous_unknown",
    "absence_is_never_claimable_from_query_gap_records",
)

MAX_INT_HARD = 1_000_000
MAX_TEXT_LEN = 65_536
MAX_ID_LEN = 128
MIN_THIN_FLOOR = 1
MAX_THIN_FLOOR = 100
DEFAULT_THIN_FLOOR = 2
MIN_CONFIDENCE_BPS = 0
MAX_CONFIDENCE_BPS = 10_000

DEFAULT_POLICY: dict[str, Any] = {
    "thin_result_floor": DEFAULT_THIN_FLOOR,
    "min_confidence_bps": 5_000,
    "max_sub_questions": 100,
    "max_evidence_items": 2_000,
    "max_source_peers": 200,
    "max_staleness_seconds": 86_400,
    "require_gap_callout_on_thin": True,
    "require_unreachable_in_denominator": True,
    "require_dedupe_cross_subquestion": True,
    "allow_below_floor_upgrade": False,
    "allow_proposals_as_evidence": False,
    "allow_available_only_complete": False,
    "allow_assume_high_confidence": False,
    "allow_drop_gap_callout": False,
    "trust_caller_counts": False,
}

_POLICY_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "thin_result_floor": (MIN_THIN_FLOOR, MAX_THIN_FLOOR),
    "min_confidence_bps": (1, MAX_CONFIDENCE_BPS),
    "max_sub_questions": (1, 1_000),
    "max_evidence_items": (1, 20_000),
    "max_source_peers": (1, 1_000),
    "max_staleness_seconds": (1, 31_536_000),
}
_POLICY_REQUIRED_TRUE: tuple[str, ...] = (
    "require_gap_callout_on_thin",
    "require_unreachable_in_denominator",
    "require_dedupe_cross_subquestion",
)
_POLICY_REQUIRED_FALSE: tuple[str, ...] = (
    "allow_below_floor_upgrade",
    "allow_proposals_as_evidence",
    "allow_available_only_complete",
    "allow_assume_high_confidence",
    "allow_drop_gap_callout",
    "trust_caller_counts",
)

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "expected_sub_question_ids",
        "expected_evidence_ids",
        "expected_source_peer_ids",
        "expected_gap_sub_question_ids",
        "expected_suggested_search_ids",
        "declared_total_sub_questions",
        "declared_total_evidence",
        "declared_total_source_peers",
        "declared_expected_gaps",
        "declared_total_suggested_searches",
        "declared_sub_question_kinds",
        "declared_peer_statuses",
        "declared_coverage_statuses",
        "inventory_label",
        "inventory_seal",
    }
)
ALLOWED_SUB_QUESTION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "sub_question_id",
        "run_id",
        "sub_question_kind",
        "question_text",
        "expected_present",
        "recorded_at_utc",
        "declared_status",
        "sub_question_seal",
    }
)
ALLOWED_SOURCE_PEER_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "source_id",
        "run_id",
        "peer_status",
        "recorded_at_utc",
        "expected_present",
        "source_seal",
    }
)
ALLOWED_EVIDENCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "evidence_id",
        "run_id",
        "sub_question_id",
        "source_id",
        "summary_text",
        "evidence_digest",
        "confidence_score",
        "confidence_bound_low",
        "confidence_bound_high",
        "is_proposal",
        "expected_present",
        "recorded_at_utc",
        "declared_label",
        "evidence_seal",
    }
)
ALLOWED_GAP_CALLOUT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "gap_id",
        "run_id",
        "sub_question_id",
        "observed_count",
        "thin_result_floor",
        "gap_text",
        "suggested_search_ids",
        "recorded_at_utc",
        "gap_seal",
    }
)
ALLOWED_SUGGESTED_SEARCH_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "search_id",
        "run_id",
        "sub_question_id",
        "query_text",
        "is_proposal",
        "counts_as_evidence",
        "recorded_at_utc",
        "search_seal",
    }
)
ALLOWED_ANSWER_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "answer_id",
        "run_id",
        "compound_query_text",
        "rationale_text",
        "cited_evidence_ids",
        "gap_callout_ids",
        "suggested_search_ids",
        "source_peer_ids",
        "claimed_verdict",
        "declared_label",
        "declared_scope",
        "recorded_at_utc",
        "answer_seal",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "inventory_id",
        "answer_id",
        "policy",
        "policy_hash",
        "policy_defaulted",
        "thin_result_floor",
        "verdict",
        "claim_blocked",
        "partial",
        "complete_eligible",
        "gap_present",
        "unreachable_present",
        "confidence_overall",
        "is_stale",
        "sub_question_kind_inventory",
        "peer_status_inventory",
        "coverage_status_inventory",
        "sub_question_audits",
        "source_peer_audits",
        "gap_callouts",
        "suggested_searches",
        "confidence_inventory",
        "unreachable_source_ids",
        "gap_sub_question_ids",
        "denominator",
        "declared_label",
        "declared_scope",
        "refusals",
        "reasons",
        "contradictions",
        "caveats",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "offline_records_only",
        "manifest_parsed_never_executed",
        "live_probe_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)

# ---------------------------------------------------------------------------
# Failure type & strict JSON / scalar helpers
# ---------------------------------------------------------------------------


class QueryGapHonestyFailure(ValueError):
    """Structured failure raised on invalid types, bounds, schemas, policies, or seals."""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        self.code = kind
        self.failure_kind = kind
        super().__init__(f"{kind}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise QueryGapHonestyFailure("duplicate_json_key", f"duplicate key {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise QueryGapHonestyFailure("invalid_json_constant", f"non-finite JSON constant {token!r}")


def strict_loads(raw_text: str) -> Any:
    if type(raw_text) is not str:
        raise QueryGapHonestyFailure("type_error", "JSON input must be a string")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except QueryGapHonestyFailure:
        raise
    except json.JSONDecodeError as exc:
        raise QueryGapHonestyFailure("invalid_json", str(exc)) from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise QueryGapHonestyFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int = MAX_INT_HARD) -> int:
    if type(val) is bool or type(val) is not int:
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            raise QueryGapHonestyFailure("bound_error", f"{field} must be finite int, got {val!r}")
        raise QueryGapHonestyFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo or val > hi:
        raise QueryGapHonestyFailure("bound_error", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_opt_strict_int(val: Any, field: str, *, lo: int = 0, hi: int = MAX_INT_HARD) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _require_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise QueryGapHonestyFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if len(val) > max_len:
        raise QueryGapHonestyFailure("bound_error", f"{field} length exceeds {max_len}")
    if not allow_empty and not val.strip():
        raise QueryGapHonestyFailure("empty_field", f"{field} must not be empty")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len, allow_empty=allow_empty)


_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-/]{0,127}$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ISO_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?Z$")


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=MAX_ID_LEN)
    if not _ID_RE.match(s):
        raise QueryGapHonestyFailure("invalid_id", f"{field} has invalid identifier shape: {s!r}")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_digest(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=80)
    if not _SHA256_RE.match(s):
        raise QueryGapHonestyFailure("invalid_digest", f"{field} must be sha256:<64 lower hex>")
    return s


def _is_degenerate_digest(digest: str) -> bool:
    if ":" not in digest:
        return True
    hex_part = digest.split(":", 1)[1].lower()
    return len(hex_part) != 64 or len(set(hex_part)) <= 2


def _require_str_list(val: Any, field: str, *, max_len: int = 5_000, is_id: bool = True) -> list[str]:
    if not isinstance(val, list):
        raise QueryGapHonestyFailure("type_error", f"{field} must be list")
    if len(val) > max_len:
        raise QueryGapHonestyFailure("bound_error", f"{field} exceeds {max_len}")
    return [_require_clean_id(x, field) if is_id else _require_text(x, field, max_len=256) for x in val]


def parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_text(val, field, max_len=40)
    if not _ISO_UTC_RE.match(s):
        raise QueryGapHonestyFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC ending in Z: {s!r}")
    try:
        return datetime.fromisoformat(s[:-1] + "+00:00").astimezone(timezone.utc)
    except ValueError as exc:
        raise QueryGapHonestyFailure("invalid_timestamp", f"{field} invalid calendar date: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", val.strip().lower()).strip("_")


def _check_mapping_keys(raw: Any, allowed: frozenset[str], field: str) -> None:
    if not isinstance(raw, Mapping):
        raise QueryGapHonestyFailure("type_error", f"{field} must be a mapping")
    extra = sorted(set(raw.keys()) - allowed)
    if extra:
        raise QueryGapHonestyFailure("unknown_key", f"{field} has unknown key(s): {extra}")


# ---------------------------------------------------------------------------
# Secret, identifier, and semantic-shape helpers
# ---------------------------------------------------------------------------

_REDACTED_LABEL = "[REDACTED_IDENTIFIER_LABEL]"
_IDENTIFIER_RE = re.compile(
    r"(?:[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}"
    r"|https?://[^\s]+"
    r"|\bCVE-\d{4}-\d{4,}\b)",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[a-z0-9']+")
_CANON_SYNONYMS: dict[str, str] = {
    "sufficient": "covered",
    "answered": "covered",
    "thin": "gap",
    "insufficient": "gap",
    "sparse": "gap",
    "offline": "unreachable",
    "unavailable": "unreachable",
    "down": "unreachable",
    "online": "reachable",
    "available": "reachable",
    "subquestion": "sub_question",
    "subquestions": "sub_question",
}


def scan_secret_shapes(text: str) -> list[str]:
    """Return sorted secret pattern class names detected in raw, compact, or decoded text (never raw values)."""
    return _shared_scan_secret_shapes(text)


def semantic_text_key(text: str) -> str:
    norm = _pg_normalize_surface(text)
    tokens = [t.strip("'") for t in _WORD_RE.findall(norm)]
    mapped = [_CANON_SYNONYMS.get(t, t) for t in tokens if t]
    return " ".join(mapped)


def _has_coverage_antonym(status: str, text: str) -> bool:
    norm = _pg_normalize_surface(text)
    if status == "covered" and re.search(r"\b(?:gap|thin|empty|insufficient|missing|unreachable|unavailable|offline)\b", norm):
        return True
    if status in ("thin", "empty") and re.search(r"\b(?:no\s+gap|gap[\s\-]?free|fully\s+covered|all\s+covered|sufficient)\b", norm):
        return True
    return False


# ---------------------------------------------------------------------------
# Policy & seals
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """Validate policy strictly. Returns ``(effective_policy, policy_defaulted)``."""
    if policy is None:
        return dict(DEFAULT_POLICY), True
    _check_mapping_keys(policy, ALLOWED_POLICY_KEYS, "policy")
    eff = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k in _POLICY_INT_BOUNDS:
            lo, hi = _POLICY_INT_BOUNDS[k]
            eff[k] = _require_strict_int(v, f"policy.{k}", lo=lo, hi=hi)
        elif k in _POLICY_REQUIRED_TRUE:
            b = _require_strict_bool(v, f"policy.{k}")
            if not b:
                raise QueryGapHonestyFailure("policy_weakened", f"policy.{k} cannot be false")
            eff[k] = b
        elif k in _POLICY_REQUIRED_FALSE:
            b = _require_strict_bool(v, f"policy.{k}")
            if b:
                raise QueryGapHonestyFailure("policy_weakened", f"policy.{k} cannot be true")
            eff[k] = b
    if "thin_result_floor" not in policy:
        raise QueryGapHonestyFailure("policy_weakened", "policy.thin_result_floor must be explicitly set when policy is non-null")
    return eff, False


def compute_content_digest(text: str) -> str:
    return f"sha256:{_sha256_hex(text)}"


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{_sha256_hex(canonical_json({'schema': POLICY_SCHEMA, **dict(policy)}))}"


def _seal_body(obj: Mapping[str, Any], seal_field: str) -> str:
    return _sha256_hex(canonical_json({k: v for k, v in obj.items() if k != seal_field}))


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return f"{INVENTORY_SEAL_PREFIX}{_seal_body(rec, 'inventory_seal')}"


def compute_sub_question_seal(rec: Mapping[str, Any]) -> str:
    return f"{SUB_QUESTION_SEAL_PREFIX}{_seal_body(rec, 'sub_question_seal')}"


def compute_source_peer_seal(rec: Mapping[str, Any]) -> str:
    return f"{SOURCE_PEER_SEAL_PREFIX}{_seal_body(rec, 'source_seal')}"


def compute_evidence_seal(rec: Mapping[str, Any]) -> str:
    return f"{EVIDENCE_SEAL_PREFIX}{_seal_body(rec, 'evidence_seal')}"


def compute_gap_callout_seal(rec: Mapping[str, Any]) -> str:
    return f"{GAP_CALLOUT_SEAL_PREFIX}{_seal_body(rec, 'gap_seal')}"


def compute_suggested_search_seal(rec: Mapping[str, Any]) -> str:
    return f"{SUGGESTED_SEARCH_SEAL_PREFIX}{_seal_body(rec, 'search_seal')}"


def compute_answer_seal(rec: Mapping[str, Any]) -> str:
    return f"{ANSWER_SEAL_PREFIX}{_seal_body(rec, 'answer_seal')}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return f"{EVALUATION_SEAL_PREFIX}{_seal_body(report, 'evaluation_seal')}"


# ---------------------------------------------------------------------------
# Record builders
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_sub_question_ids: Sequence[str],
    expected_evidence_ids: Sequence[str],
    expected_source_peer_ids: Sequence[str],
    expected_gap_sub_question_ids: Sequence[str] = (),
    expected_suggested_search_ids: Sequence[str] = (),
    declared_total_sub_questions: int | None = None,
    declared_total_evidence: int | None = None,
    declared_total_source_peers: int | None = None,
    declared_expected_gaps: int | None = None,
    declared_total_suggested_searches: int | None = None,
    declared_sub_question_kinds: Sequence[str] = SUB_QUESTION_KINDS,
    declared_peer_statuses: Sequence[str] = PEER_STATUSES,
    declared_coverage_statuses: Sequence[str] = COVERAGE_STATUSES,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "inventory.recorded_at_utc")
    esq = [_require_clean_id(x, "inventory.expected_sub_question_ids") for x in expected_sub_question_ids]
    eev = [_require_clean_id(x, "inventory.expected_evidence_ids") for x in expected_evidence_ids]
    esr = [_require_clean_id(x, "inventory.expected_source_peer_ids") for x in expected_source_peer_ids]
    egp = [_require_clean_id(x, "inventory.expected_gap_sub_question_ids") for x in expected_gap_sub_question_ids]
    ess = [_require_clean_id(x, "inventory.expected_suggested_search_ids") for x in expected_suggested_search_ids]
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory.inventory_id"),
        "run_id": _require_clean_id(run_id, "inventory.run_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_sub_question_ids": esq,
        "expected_evidence_ids": eev,
        "expected_source_peer_ids": esr,
        "expected_gap_sub_question_ids": egp,
        "expected_suggested_search_ids": ess,
        "declared_total_sub_questions": len(esq) if declared_total_sub_questions is None else _require_strict_int(declared_total_sub_questions, "inventory.declared_total_sub_questions", lo=0, hi=1_000),
        "declared_total_evidence": len(eev) if declared_total_evidence is None else _require_strict_int(declared_total_evidence, "inventory.declared_total_evidence", lo=0, hi=20_000),
        "declared_total_source_peers": len(esr) if declared_total_source_peers is None else _require_strict_int(declared_total_source_peers, "inventory.declared_total_source_peers", lo=0, hi=1_000),
        "declared_expected_gaps": len(egp) if declared_expected_gaps is None else _require_strict_int(declared_expected_gaps, "inventory.declared_expected_gaps", lo=0, hi=1_000),
        "declared_total_suggested_searches": len(ess) if declared_total_suggested_searches is None else _require_strict_int(declared_total_suggested_searches, "inventory.declared_total_suggested_searches", lo=0, hi=5_000),
        "declared_sub_question_kinds": list(declared_sub_question_kinds),
        "declared_peer_statuses": list(declared_peer_statuses),
        "declared_coverage_statuses": list(declared_coverage_statuses),
    }
    if inventory_label is not None:
        rec["inventory_label"] = _require_text(inventory_label, "inventory.inventory_label", max_len=256)
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_sub_question_record(
    *,
    sub_question_id: str,
    run_id: str,
    sub_question_kind: str,
    question_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
    declared_status: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "sub_question.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SUB_QUESTION_SCHEMA,
        "sub_question_id": _require_clean_id(sub_question_id, "sub_question.sub_question_id"),
        "run_id": _require_clean_id(run_id, "sub_question.run_id"),
        "sub_question_kind": _require_text(sub_question_kind, "sub_question.sub_question_kind", max_len=64),
        "question_text": _require_text(question_text, "sub_question.question_text", max_len=1_024),
        "expected_present": _require_strict_bool(expected_present, "sub_question.expected_present"),
        "recorded_at_utc": recorded_at_utc,
        "declared_status": _require_opt_text(declared_status, "sub_question.declared_status", max_len=64),
    }
    rec["sub_question_seal"] = compute_sub_question_seal(rec)
    return rec


def build_source_peer_record(
    *,
    source_id: str,
    run_id: str,
    peer_status: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "source_peer.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SOURCE_PEER_SCHEMA,
        "source_id": _require_clean_id(source_id, "source_peer.source_id"),
        "run_id": _require_clean_id(run_id, "source_peer.run_id"),
        "peer_status": _require_text(peer_status, "source_peer.peer_status", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "source_peer.expected_present"),
    }
    rec["source_seal"] = compute_source_peer_seal(rec)
    return rec


def build_evidence_record(
    *,
    evidence_id: str,
    run_id: str,
    sub_question_id: str,
    source_id: str,
    summary_text: str,
    recorded_at_utc: str,
    confidence_score: int | None = None,
    confidence_bound_low: int | None = None,
    confidence_bound_high: int | None = None,
    evidence_digest: str | None = None,
    is_proposal: bool = False,
    expected_present: bool = True,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "evidence.recorded_at_utc")
    txt = _require_text(summary_text, "evidence.summary_text", allow_empty=True)
    rec: dict[str, Any] = {
        "schema": EVIDENCE_SCHEMA,
        "evidence_id": _require_clean_id(evidence_id, "evidence.evidence_id"),
        "run_id": _require_clean_id(run_id, "evidence.run_id"),
        "sub_question_id": _require_clean_id(sub_question_id, "evidence.sub_question_id"),
        "source_id": _require_clean_id(source_id, "evidence.source_id"),
        "summary_text": txt,
        "evidence_digest": compute_content_digest(txt) if evidence_digest is None else _require_digest(evidence_digest, "evidence.evidence_digest"),
        "confidence_score": _require_opt_strict_int(confidence_score, "evidence.confidence_score", lo=MIN_CONFIDENCE_BPS, hi=MAX_CONFIDENCE_BPS),
        "confidence_bound_low": _require_opt_strict_int(confidence_bound_low, "evidence.confidence_bound_low", lo=MIN_CONFIDENCE_BPS, hi=MAX_CONFIDENCE_BPS),
        "confidence_bound_high": _require_opt_strict_int(confidence_bound_high, "evidence.confidence_bound_high", lo=MIN_CONFIDENCE_BPS, hi=MAX_CONFIDENCE_BPS),
        "is_proposal": _require_strict_bool(is_proposal, "evidence.is_proposal"),
        "expected_present": _require_strict_bool(expected_present, "evidence.expected_present"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _require_opt_text(declared_label, "evidence.declared_label", max_len=128),
    }
    rec["evidence_seal"] = compute_evidence_seal(rec)
    return rec


def build_gap_callout_record(
    *,
    gap_id: str,
    run_id: str,
    sub_question_id: str,
    observed_count: int,
    thin_result_floor: int,
    gap_text: str,
    recorded_at_utc: str,
    suggested_search_ids: Sequence[str] = (),
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "gap_callout.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": GAP_CALLOUT_SCHEMA,
        "gap_id": _require_clean_id(gap_id, "gap_callout.gap_id"),
        "run_id": _require_clean_id(run_id, "gap_callout.run_id"),
        "sub_question_id": _require_clean_id(sub_question_id, "gap_callout.sub_question_id"),
        "observed_count": _require_strict_int(observed_count, "gap_callout.observed_count", lo=0, hi=20_000),
        "thin_result_floor": _require_strict_int(thin_result_floor, "gap_callout.thin_result_floor", lo=MIN_THIN_FLOOR, hi=MAX_THIN_FLOOR),
        "gap_text": _require_text(gap_text, "gap_callout.gap_text", max_len=1_024, allow_empty=True),
        "suggested_search_ids": [_require_clean_id(x, "gap_callout.suggested_search_ids") for x in suggested_search_ids],
        "recorded_at_utc": recorded_at_utc,
    }
    rec["gap_seal"] = compute_gap_callout_seal(rec)
    return rec


def build_suggested_search_record(
    *,
    search_id: str,
    run_id: str,
    sub_question_id: str,
    query_text: str,
    recorded_at_utc: str,
    is_proposal: bool = True,
    counts_as_evidence: bool = False,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "suggested_search.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SUGGESTED_SEARCH_SCHEMA,
        "search_id": _require_clean_id(search_id, "suggested_search.search_id"),
        "run_id": _require_clean_id(run_id, "suggested_search.run_id"),
        "sub_question_id": _require_clean_id(sub_question_id, "suggested_search.sub_question_id"),
        "query_text": _require_text(query_text, "suggested_search.query_text", max_len=512),
        "is_proposal": _require_strict_bool(is_proposal, "suggested_search.is_proposal"),
        "counts_as_evidence": _require_strict_bool(counts_as_evidence, "suggested_search.counts_as_evidence"),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["search_seal"] = compute_suggested_search_seal(rec)
    return rec


def build_answer_record(
    *,
    answer_id: str,
    run_id: str,
    compound_query_text: str,
    rationale_text: str,
    cited_evidence_ids: Sequence[str],
    source_peer_ids: Sequence[str],
    recorded_at_utc: str,
    gap_callout_ids: Sequence[str] = (),
    suggested_search_ids: Sequence[str] = (),
    claimed_verdict: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "answer.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": ANSWER_SCHEMA,
        "answer_id": _require_clean_id(answer_id, "answer.answer_id"),
        "run_id": _require_clean_id(run_id, "answer.run_id"),
        "compound_query_text": _require_text(compound_query_text, "answer.compound_query_text", max_len=2_048),
        "rationale_text": _require_text(rationale_text, "answer.rationale_text", max_len=1_024, allow_empty=True),
        "cited_evidence_ids": [_require_clean_id(x, "answer.cited_evidence_ids") for x in cited_evidence_ids],
        "gap_callout_ids": [_require_clean_id(x, "answer.gap_callout_ids") for x in gap_callout_ids],
        "suggested_search_ids": [_require_clean_id(x, "answer.suggested_search_ids") for x in suggested_search_ids],
        "source_peer_ids": [_require_clean_id(x, "answer.source_peer_ids") for x in source_peer_ids],
        "claimed_verdict": _require_opt_text(claimed_verdict, "answer.claimed_verdict", max_len=64),
        "declared_label": _require_opt_text(declared_label, "answer.declared_label", max_len=128),
        "declared_scope": _require_opt_text(declared_scope, "answer.declared_scope", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["answer_seal"] = compute_answer_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Record validators
# ---------------------------------------------------------------------------


def _check_seal(raw: Mapping[str, Any], field: str, prefix: str, fn: Any) -> tuple[bool, bool]:
    seal = raw.get(field)
    if seal is None:
        return True, False
    if type(seal) is not str or not seal.startswith(prefix) or seal != fn(raw):
        return False, True
    return False, False


def _validate_inventory(raw: Mapping[str, Any], field: str) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_INVENTORY_KEYS, field)
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise QueryGapHonestyFailure("invalid_schema", f"{field}.schema must be {INVENTORY_SCHEMA!r}")
    for rk in ("inventory_id", "run_id", "recorded_at_utc", "expected_sub_question_ids", "expected_evidence_ids", "expected_source_peer_ids", "declared_total_sub_questions"):
        if rk not in raw:
            raise QueryGapHonestyFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "inventory_seal", INVENTORY_SEAL_PREFIX, compute_inventory_seal)
    return (
        {
            "inventory_id": _require_clean_id(raw["inventory_id"], f"{field}.inventory_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "expected_sub_question_ids": _require_str_list(raw["expected_sub_question_ids"], f"{field}.expected_sub_question_ids"),
            "expected_evidence_ids": _require_str_list(raw["expected_evidence_ids"], f"{field}.expected_evidence_ids"),
            "expected_source_peer_ids": _require_str_list(raw["expected_source_peer_ids"], f"{field}.expected_source_peer_ids"),
            "expected_gap_sub_question_ids": _require_str_list(raw.get("expected_gap_sub_question_ids", []), f"{field}.expected_gap_sub_question_ids"),
            "expected_suggested_search_ids": _require_str_list(raw.get("expected_suggested_search_ids", []), f"{field}.expected_suggested_search_ids"),
            "declared_total_sub_questions": _require_strict_int(raw["declared_total_sub_questions"], f"{field}.declared_total_sub_questions", lo=0, hi=1_000),
            "declared_total_evidence": _require_strict_int(raw.get("declared_total_evidence", 0), f"{field}.declared_total_evidence", lo=0, hi=20_000),
            "declared_total_source_peers": _require_strict_int(raw.get("declared_total_source_peers", 0), f"{field}.declared_total_source_peers", lo=0, hi=1_000),
            "declared_expected_gaps": _require_strict_int(raw.get("declared_expected_gaps", 0), f"{field}.declared_expected_gaps", lo=0, hi=1_000),
            "declared_total_suggested_searches": _require_strict_int(raw.get("declared_total_suggested_searches", 0), f"{field}.declared_total_suggested_searches", lo=0, hi=5_000),
            "declared_sub_question_kinds": _require_str_list(raw.get("declared_sub_question_kinds", []), f"{field}.declared_sub_question_kinds", is_id=False),
            "declared_peer_statuses": _require_str_list(raw.get("declared_peer_statuses", []), f"{field}.declared_peer_statuses", is_id=False),
            "declared_coverage_statuses": _require_str_list(raw.get("declared_coverage_statuses", []), f"{field}.declared_coverage_statuses", is_id=False),
            "inventory_label": _require_opt_text(raw.get("inventory_label"), f"{field}.inventory_label", max_len=256),
            "inventory_seal": raw.get("inventory_seal"),
        },
        unsealed,
        forged,
    )


def _validate_sub_question(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"sub_questions[{idx}]"
    _check_mapping_keys(raw, ALLOWED_SUB_QUESTION_KEYS, field)
    if raw.get("schema") != SUB_QUESTION_SCHEMA:
        raise QueryGapHonestyFailure("invalid_schema", f"{field}.schema must be {SUB_QUESTION_SCHEMA!r}")
    for rk in ("sub_question_id", "run_id", "sub_question_kind", "question_text", "recorded_at_utc"):
        if rk not in raw:
            raise QueryGapHonestyFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "sub_question_seal", SUB_QUESTION_SEAL_PREFIX, compute_sub_question_seal)
    return (
        {
            "sub_question_id": _require_clean_id(raw["sub_question_id"], f"{field}.sub_question_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "sub_question_kind": _require_text(raw["sub_question_kind"], f"{field}.sub_question_kind", max_len=64),
            "question_text": _require_text(raw["question_text"], f"{field}.question_text", max_len=1_024),
            "expected_present": _require_strict_bool(raw.get("expected_present", True), f"{field}.expected_present"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_status": _require_opt_text(raw.get("declared_status"), f"{field}.declared_status", max_len=64),
            "sub_question_seal": raw.get("sub_question_seal"),
        },
        unsealed,
        forged,
    )


def _validate_source_peer(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"source_peers[{idx}]"
    _check_mapping_keys(raw, ALLOWED_SOURCE_PEER_KEYS, field)
    if raw.get("schema") != SOURCE_PEER_SCHEMA:
        raise QueryGapHonestyFailure("invalid_schema", f"{field}.schema must be {SOURCE_PEER_SCHEMA!r}")
    for rk in ("source_id", "run_id", "peer_status", "recorded_at_utc"):
        if rk not in raw:
            raise QueryGapHonestyFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "source_seal", SOURCE_PEER_SEAL_PREFIX, compute_source_peer_seal)
    return (
        {
            "source_id": _require_clean_id(raw["source_id"], f"{field}.source_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "peer_status": _require_text(raw["peer_status"], f"{field}.peer_status", max_len=64),
            "recorded_at_utc": raw["recorded_at_utc"],
            "expected_present": _require_strict_bool(raw.get("expected_present", True), f"{field}.expected_present"),
            "source_seal": raw.get("source_seal"),
        },
        unsealed,
        forged,
    )


def _validate_evidence(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"evidence_items[{idx}]"
    _check_mapping_keys(raw, ALLOWED_EVIDENCE_KEYS, field)
    if raw.get("schema") != EVIDENCE_SCHEMA:
        raise QueryGapHonestyFailure("invalid_schema", f"{field}.schema must be {EVIDENCE_SCHEMA!r}")
    for rk in ("evidence_id", "run_id", "sub_question_id", "source_id", "summary_text", "evidence_digest", "recorded_at_utc"):
        if rk not in raw:
            raise QueryGapHonestyFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "evidence_seal", EVIDENCE_SEAL_PREFIX, compute_evidence_seal)
    return (
        {
            "evidence_id": _require_clean_id(raw["evidence_id"], f"{field}.evidence_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "sub_question_id": _require_clean_id(raw["sub_question_id"], f"{field}.sub_question_id"),
            "source_id": _require_clean_id(raw["source_id"], f"{field}.source_id"),
            "summary_text": _require_text(raw["summary_text"], f"{field}.summary_text", allow_empty=True),
            "evidence_digest": _require_digest(raw["evidence_digest"], f"{field}.evidence_digest"),
            "confidence_score": _require_opt_strict_int(raw.get("confidence_score"), f"{field}.confidence_score", lo=MIN_CONFIDENCE_BPS, hi=MAX_CONFIDENCE_BPS),
            "confidence_bound_low": _require_opt_strict_int(raw.get("confidence_bound_low"), f"{field}.confidence_bound_low", lo=MIN_CONFIDENCE_BPS, hi=MAX_CONFIDENCE_BPS),
            "confidence_bound_high": _require_opt_strict_int(raw.get("confidence_bound_high"), f"{field}.confidence_bound_high", lo=MIN_CONFIDENCE_BPS, hi=MAX_CONFIDENCE_BPS),
            "is_proposal": _require_strict_bool(raw.get("is_proposal", False), f"{field}.is_proposal"),
            "expected_present": _require_strict_bool(raw.get("expected_present", True), f"{field}.expected_present"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_label": _require_opt_text(raw.get("declared_label"), f"{field}.declared_label", max_len=128),
            "evidence_seal": raw.get("evidence_seal"),
        },
        unsealed,
        forged,
    )


def _validate_gap_callout(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"gap_callouts[{idx}]"
    _check_mapping_keys(raw, ALLOWED_GAP_CALLOUT_KEYS, field)
    if raw.get("schema") != GAP_CALLOUT_SCHEMA:
        raise QueryGapHonestyFailure("invalid_schema", f"{field}.schema must be {GAP_CALLOUT_SCHEMA!r}")
    for rk in ("gap_id", "run_id", "sub_question_id", "observed_count", "thin_result_floor", "gap_text", "recorded_at_utc"):
        if rk not in raw:
            raise QueryGapHonestyFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "gap_seal", GAP_CALLOUT_SEAL_PREFIX, compute_gap_callout_seal)
    return (
        {
            "gap_id": _require_clean_id(raw["gap_id"], f"{field}.gap_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "sub_question_id": _require_clean_id(raw["sub_question_id"], f"{field}.sub_question_id"),
            "observed_count": _require_strict_int(raw["observed_count"], f"{field}.observed_count", lo=0, hi=20_000),
            "thin_result_floor": _require_strict_int(raw["thin_result_floor"], f"{field}.thin_result_floor", lo=MIN_THIN_FLOOR, hi=MAX_THIN_FLOOR),
            "gap_text": _require_text(raw["gap_text"], f"{field}.gap_text", max_len=1_024, allow_empty=True),
            "suggested_search_ids": _require_str_list(raw.get("suggested_search_ids", []), f"{field}.suggested_search_ids"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "gap_seal": raw.get("gap_seal"),
        },
        unsealed,
        forged,
    )


def _validate_suggested_search(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"suggested_searches[{idx}]"
    _check_mapping_keys(raw, ALLOWED_SUGGESTED_SEARCH_KEYS, field)
    if raw.get("schema") != SUGGESTED_SEARCH_SCHEMA:
        raise QueryGapHonestyFailure("invalid_schema", f"{field}.schema must be {SUGGESTED_SEARCH_SCHEMA!r}")
    for rk in ("search_id", "run_id", "sub_question_id", "query_text", "is_proposal", "counts_as_evidence", "recorded_at_utc"):
        if rk not in raw:
            raise QueryGapHonestyFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "search_seal", SUGGESTED_SEARCH_SEAL_PREFIX, compute_suggested_search_seal)
    return (
        {
            "search_id": _require_clean_id(raw["search_id"], f"{field}.search_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "sub_question_id": _require_clean_id(raw["sub_question_id"], f"{field}.sub_question_id"),
            "query_text": _require_text(raw["query_text"], f"{field}.query_text", max_len=512),
            "is_proposal": _require_strict_bool(raw["is_proposal"], f"{field}.is_proposal"),
            "counts_as_evidence": _require_strict_bool(raw["counts_as_evidence"], f"{field}.counts_as_evidence"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "search_seal": raw.get("search_seal"),
        },
        unsealed,
        forged,
    )


def _validate_answer(raw: Mapping[str, Any], field: str) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_ANSWER_KEYS, field)
    if raw.get("schema") != ANSWER_SCHEMA:
        raise QueryGapHonestyFailure("invalid_schema", f"{field}.schema must be {ANSWER_SCHEMA!r}")
    for rk in ("answer_id", "run_id", "compound_query_text", "rationale_text", "cited_evidence_ids", "source_peer_ids", "recorded_at_utc"):
        if rk not in raw:
            raise QueryGapHonestyFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "answer_seal", ANSWER_SEAL_PREFIX, compute_answer_seal)
    return (
        {
            "answer_id": _require_clean_id(raw["answer_id"], f"{field}.answer_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "compound_query_text": _require_text(raw["compound_query_text"], f"{field}.compound_query_text", max_len=2_048),
            "rationale_text": _require_text(raw["rationale_text"], f"{field}.rationale_text", max_len=1_024, allow_empty=True),
            "cited_evidence_ids": _require_str_list(raw["cited_evidence_ids"], f"{field}.cited_evidence_ids"),
            "gap_callout_ids": _require_str_list(raw.get("gap_callout_ids", []), f"{field}.gap_callout_ids"),
            "suggested_search_ids": _require_str_list(raw.get("suggested_search_ids", []), f"{field}.suggested_search_ids"),
            "source_peer_ids": _require_str_list(raw["source_peer_ids"], f"{field}.source_peer_ids"),
            "claimed_verdict": _require_opt_text(raw.get("claimed_verdict"), f"{field}.claimed_verdict", max_len=64),
            "declared_label": _require_opt_text(raw.get("declared_label"), f"{field}.declared_label", max_len=128),
            "declared_scope": _require_opt_text(raw.get("declared_scope"), f"{field}.declared_scope", max_len=64),
            "recorded_at_utc": raw["recorded_at_utc"],
            "answer_seal": raw.get("answer_seal"),
        },
        unsealed,
        forged,
    )


# ---------------------------------------------------------------------------
# Core evaluation
# ---------------------------------------------------------------------------


def evaluate_query_gap_honesty(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    sub_questions: Sequence[Mapping[str, Any]] | None = None,
    source_peers: Sequence[Mapping[str, Any]] | None = None,
    evidence_items: Sequence[Mapping[str, Any]] | None = None,
    gap_callouts: Sequence[Mapping[str, Any]] | None = None,
    suggested_searches: Sequence[Mapping[str, Any]] | None = None,
    answer: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate query decomposition, thin-result gaps, offline peers, and confidence honesty."""
    eff_policy, policy_defaulted = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)
    eff_floor = eff_policy["thin_result_floor"]
    min_conf_bps = eff_policy["min_confidence_bps"]
    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_node = _require_opt_clean_id(node_id, "node_id")
    eff_label = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)

    label_redacted = False
    label_secret_hit = False
    if eff_label is not None:
        if scan_secret_shapes(eff_label):
            eff_label = _REDACTED_LABEL
            label_redacted = True
            label_secret_hit = True
        elif _IDENTIFIER_RE.search(eff_label):
            eff_label = _REDACTED_LABEL
            label_redacted = True
    if eff_scope is not None:
        if scan_secret_shapes(eff_scope):
            eff_scope = _REDACTED_LABEL
            label_redacted = True
            label_secret_hit = True
        elif _IDENTIFIER_RE.search(eff_scope):
            eff_scope = _REDACTED_LABEL
            label_redacted = True
    eff_label_norm = _norm_key(eff_label) if eff_label else None
    is_whole_claim = bool(eff_scope and is_fleet_whole_scope(eff_scope))

    if surface is not None:
        surface = _require_text(surface, "surface", max_len=64)
        if surface in DE_SCOPED_SURFACES:
            raise QueryGapHonestyFailure("unsupported_surface", f"de-scoped surface {surface!r} is parked pending a bounds decision")
        if surface not in WIRED_SURFACES:
            raise QueryGapHonestyFailure("unsupported_surface", f"unknown surface {surface!r}")

    as_of_dt: datetime | None = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []
    if policy_defaulted:
        caveats.append("policy_defaulted_to_bounded_defaults")
    if label_redacted:
        refusals.append("identifier_label_refused")
        contradictions.append("identifier_label_redacted:declared_label_or_scope")
    if label_secret_hit:
        refusals.append("secret_shaped_content_refused")
        contradictions.append("secret_shaped_declared_label_or_scope")

    if reference_policy is not None:
        ref_pol, _ = validate_policy(reference_policy)
        if eff_floor < ref_pol["thin_result_floor"]:
            refusals.append("policy_weakened_vs_reference_refused")
            contradictions.append(f"thin_result_floor_lowered:{eff_floor}<{ref_pol['thin_result_floor']}")
        if min_conf_bps < ref_pol["min_confidence_bps"]:
            refusals.append("policy_weakened_vs_reference_refused")
            contradictions.append(f"min_confidence_bps_lowered:{min_conf_bps}<{ref_pol['min_confidence_bps']}")

    stale_metadata_count = 0
    future_record_count = 0
    unsealed_record_count = 0
    out_of_inventory_count = 0
    ambiguous_polarity_count = 0
    missing_gate_count = 0
    is_stale = False

    def _check_freshness(ts_str: str, label: str) -> None:
        nonlocal stale_metadata_count, future_record_count, is_stale
        if as_of_dt is None:
            return
        dt = parse_iso_utc(ts_str, label)
        delta = (as_of_dt - dt).total_seconds()
        if delta < 0:
            future_record_count += 1
            refusals.append("future_record_refused")
            contradictions.append(f"future_timestamp:{label}")
        elif delta > eff_policy["max_staleness_seconds"]:
            stale_metadata_count += 1
            is_stale = True
            reasons.append("stale_record_metadata")

    def _check_enum_inventory(actual: Sequence[str], canonical: tuple[str, ...], kind: str, *, owner: str) -> None:
        nonlocal missing_gate_count, out_of_inventory_count
        if not actual:
            missing_gate_count += 1
            reasons.append(f"missing_{kind}_inventory")
            return
        normed = [_norm_key(x) for x in actual]
        s = set(normed)
        if len(s) != len(normed):
            refusals.append(f"duplicate_{kind}_inventory_refused")
            contradictions.append(f"duplicate_{kind}:{owner}")
        extra = sorted(s - set(canonical))
        miss = sorted(set(canonical) - s)
        if extra:
            out_of_inventory_count += len(extra)
            refusals.append(f"out_of_inventory_{kind}_refused")
            contradictions.append(f"unknown_{kind}:{owner}:{','.join(extra)}")
        if miss:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"shrunk_{kind}_inventory:{owner}:{','.join(miss)}")

    # 1. Inventory & reference inventory.
    inventory_id = "missing"
    expected_sq_ids: set[str] = set()
    expected_ev_ids: set[str] = set()
    expected_peer_ids: set[str] = set()
    expected_gap_sq_ids: set[str] = set()
    expected_ss_ids: set[str] = set()
    declared_total_sq = 0
    declared_total_ev = 0
    declared_total_peers = 0
    declared_expected_gaps = 0
    declared_total_ss = 0

    if inventory is None:
        missing_gate_count += 1
        reasons.append("missing_inventory")
    else:
        inv_norm, inv_unsealed, inv_forged = _validate_inventory(inventory, "inventory")
        inventory_id = inv_norm["inventory_id"]
        if inv_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_inventory")
        if inv_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_inventory_seal")
        if eff_rid is not None and inv_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_inventory")
        _check_freshness(inv_norm["recorded_at_utc"], "inventory.recorded_at_utc")

        declared_total_sq = inv_norm["declared_total_sub_questions"]
        declared_total_ev = inv_norm["declared_total_evidence"]
        declared_total_peers = inv_norm["declared_total_source_peers"]
        declared_expected_gaps = inv_norm["declared_expected_gaps"]
        declared_total_ss = inv_norm["declared_total_suggested_searches"]

        for fn, items in (
            ("expected_sub_question_ids", inv_norm["expected_sub_question_ids"]),
            ("expected_evidence_ids", inv_norm["expected_evidence_ids"]),
            ("expected_source_peer_ids", inv_norm["expected_source_peer_ids"]),
            ("expected_gap_sub_question_ids", inv_norm["expected_gap_sub_question_ids"]),
            ("expected_suggested_search_ids", inv_norm["expected_suggested_search_ids"]),
        ):
            seen_i: set[str] = set()
            for x in items:
                if x in seen_i:
                    refusals.append("duplicate_expected_id_refused")
                    contradictions.append(f"duplicate_{fn}:{x}")
                seen_i.add(x)

        expected_sq_ids = set(inv_norm["expected_sub_question_ids"])
        expected_ev_ids = set(inv_norm["expected_evidence_ids"])
        expected_peer_ids = set(inv_norm["expected_source_peer_ids"])
        expected_gap_sq_ids = set(inv_norm["expected_gap_sub_question_ids"])
        expected_ss_ids = set(inv_norm["expected_suggested_search_ids"])

        if inv_norm["inventory_label"]:
            if _IDENTIFIER_RE.search(inv_norm["inventory_label"]) or scan_secret_shapes(inv_norm["inventory_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:inventory.inventory_label")
            if not expected_sq_ids:
                reasons.append("label_only_inventory_unverified")
                contradictions.append("inventory_label_without_members")
            elif is_fleet_whole_scope(inv_norm["inventory_label"]):
                is_whole_claim = True

        if len(expected_sq_ids) != declared_total_sq:
            refusals.append("subset_presented_whole_refused" if is_whole_claim else "denominator_mismatch_refused")
            contradictions.append(f"declared_total_sub_questions_mismatch:{declared_total_sq}!={len(expected_sq_ids)}")
        if len(expected_ev_ids) != declared_total_ev:
            reasons.append("evidence_inventory_mismatch")
            caveats.append(f"declared_total_evidence_mismatch:{declared_total_ev}!={len(expected_ev_ids)}")
        if len(expected_peer_ids) != declared_total_peers:
            reasons.append("source_peer_inventory_mismatch")
            caveats.append(f"declared_total_source_peers_mismatch:{declared_total_peers}!={len(expected_peer_ids)}")
        if len(expected_gap_sq_ids) != declared_expected_gaps:
            reasons.append("gap_inventory_mismatch")
            caveats.append(f"declared_expected_gaps_mismatch:{declared_expected_gaps}!={len(expected_gap_sq_ids)}")
        if len(expected_ss_ids) != declared_total_ss:
            reasons.append("suggested_search_inventory_mismatch")
            caveats.append(f"declared_total_suggested_searches_mismatch:{declared_total_ss}!={len(expected_ss_ids)}")

        _check_enum_inventory(inv_norm["declared_sub_question_kinds"], SUB_QUESTION_KINDS, "sub_question_kind", owner="inventory")
        _check_enum_inventory(inv_norm["declared_peer_statuses"], PEER_STATUSES, "peer_status", owner="inventory")
        _check_enum_inventory(inv_norm["declared_coverage_statuses"], COVERAGE_STATUSES, "coverage_status", owner="inventory")

    if reference_inventory is not None:
        ref_norm, ref_unsealed, ref_forged = _validate_inventory(reference_inventory, "reference_inventory")
        if ref_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_reference_inventory")
        if ref_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        dropped_sq = sorted(set(ref_norm["expected_sub_question_ids"]) - expected_sq_ids)
        if dropped_sq:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_sub_questions:{','.join(dropped_sq)}")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append("whole_scope_on_shrunk_sub_questions")
        dropped_peers = sorted(set(ref_norm["expected_source_peer_ids"]) - expected_peer_ids)
        if dropped_peers:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_source_peers:{','.join(dropped_peers)}")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append("whole_scope_on_shrunk_peers")
        dropped_gaps = sorted(set(ref_norm["expected_gap_sub_question_ids"]) - expected_gap_sq_ids)
        if dropped_gaps:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_gaps:{','.join(dropped_gaps)}")
    elif is_whole_claim:
        refusals.append("unverified_whole_scope_claim_refused")
        contradictions.append("unverified_whole_scope_without_reference_inventory")
    elif inventory is not None and expected_sq_ids:
        caveats.append("unverified_declared_inventory:no_reference_inventory")

    # 2. Source/peer records (reachable + unreachable both in denominator).
    raw_peers_seq = [] if source_peers is None else list(source_peers)
    if source_peers is None:
        missing_gate_count += 1
        reasons.append("missing_source_peers")
    elif len(raw_peers_seq) > eff_policy["max_source_peers"]:
        raise QueryGapHonestyFailure("bound_error", f"source_peers exceeds max_source_peers={eff_policy['max_source_peers']}")

    peer_map: dict[str, dict[str, Any]] = {}
    unreachable_source_ids: list[str] = []
    unknown_peer_count = 0
    ghost_peer_count = 0
    for pr, p_unsealed, p_forged in sorted((_validate_source_peer(p, i) for i, p in enumerate(raw_peers_seq)), key=lambda t: t[0]["source_id"]):
        pid = pr["source_id"]
        if p_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_source_peer_record")
        if p_forged:
            refusals.append("forged_source_peer_seal_refused")
            contradictions.append(f"forged_source_peer_seal:{pid}")
        if eff_rid is not None and pr["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_source_peer:{pid}")
        _check_freshness(pr["recorded_at_utc"], f"source_peer.{pid}.recorded_at_utc")
        ps_norm = _norm_key(pr["peer_status"])
        if ps_norm not in PEER_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_peer_status_refused")
            contradictions.append(f"unknown_peer_status:{pid}:{ps_norm}")
            ps_norm = "unknown"
        pr["peer_status"] = ps_norm
        if pid in peer_map:
            refusals.append("duplicate_source_peer_refused")
            contradictions.append(f"duplicate_source_peer:{pid}")
            continue
        if not pr["expected_present"] or (expected_peer_ids and pid not in expected_peer_ids):
            ghost_peer_count += 1
            reasons.append("ghost_source_peer_unresolved")
            caveats.append(f"ghost_source_peer:{pid}")
        peer_map[pid] = pr
        if ps_norm == "unreachable":
            unreachable_source_ids.append(pid)
        elif ps_norm == "unknown":
            unknown_peer_count += 1
            reasons.append("unknown_source_peer_status")

    if len(peer_map) == 0:
        missing_gate_count += 1
        reasons.append("empty_source_peer_set_unknown")
    if expected_peer_ids and set(peer_map.keys()) != expected_peer_ids:
        reasons.append("source_peer_inventory_mismatch")
        missing_p = sorted(expected_peer_ids - set(peer_map.keys()))
        if missing_p:
            caveats.append(f"missing_source_peers:{','.join(missing_p)}")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append("whole_scope_missing_source_peers")

    # 3. Sub-questions decomposition.
    raw_sq_seq = [] if sub_questions is None else list(sub_questions)
    if sub_questions is None:
        missing_gate_count += 1
        reasons.append("missing_sub_questions")
    elif len(raw_sq_seq) > eff_policy["max_sub_questions"]:
        raise QueryGapHonestyFailure("bound_error", f"sub_questions exceeds max_sub_questions={eff_policy['max_sub_questions']}")

    sq_map: dict[str, dict[str, Any]] = {}
    sq_sem_seen: dict[str, str] = {}
    duplicate_sq_count = 0
    ghost_sq_count = 0
    for sq, sq_unsealed, sq_forged in sorted((_validate_sub_question(s, i) for i, s in enumerate(raw_sq_seq)), key=lambda t: t[0]["sub_question_id"]):
        sqid = sq["sub_question_id"]
        if sq_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_sub_question_record")
        if sq_forged:
            refusals.append("forged_sub_question_seal_refused")
            contradictions.append(f"forged_sub_question_seal:{sqid}")
        if eff_rid is not None and sq["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_sub_question:{sqid}")
        _check_freshness(sq["recorded_at_utc"], f"sub_question.{sqid}.recorded_at_utc")
        sk_norm = _norm_key(sq["sub_question_kind"])
        if sk_norm not in SUB_QUESTION_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_sub_question_kind_refused")
            contradictions.append(f"unknown_sub_question_kind:{sqid}:{sk_norm}")
        sq["sub_question_kind"] = sk_norm
        if sq["declared_status"] is not None:
            ds_norm = _norm_key(sq["declared_status"])
            if ds_norm not in COVERAGE_STATUSES and ds_norm not in FAVOURABLE_LABELS:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_coverage_status_refused")
                contradictions.append(f"unknown_declared_sub_question_status:{sqid}:{ds_norm}")
            sq["declared_status"] = ds_norm
        q_secrets = scan_secret_shapes(sq["question_text"])
        if q_secrets:
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_sub_question:{sqid}:{','.join(q_secrets)}")
        _, _, q_unk_enc = decode_obfuscated_variants(sq["question_text"])
        if q_unk_enc:
            reasons.append("encoded_or_obfuscated_content_unknown")
            caveats.append(f"unknown_encoding_sub_question:{sqid}")
        if _pg_is_degenerate_text(sq["question_text"]):
            reasons.append("degenerate_sub_question_text")
            caveats.append(f"degenerate_sub_question:{sqid}")
        if sqid in sq_map:
            duplicate_sq_count += 1
            refusals.append("duplicate_sub_question_refused")
            contradictions.append(f"duplicate_sub_question_id:{sqid}")
            continue
        sem_q = semantic_text_key(sq["question_text"])
        if sem_q in sq_sem_seen:
            duplicate_sq_count += 1
            refusals.append("duplicate_semantic_sub_question_refused")
            contradictions.append(f"duplicate_semantic_sub_question:{sqid}:{sq_sem_seen[sem_q]}")
            continue
        sq_sem_seen[sem_q] = sqid
        if not sq["expected_present"] or (expected_sq_ids and sqid not in expected_sq_ids):
            ghost_sq_count += 1
            reasons.append("ghost_sub_question_unresolved")
            caveats.append(f"ghost_sub_question:{sqid}")
        sq_map[sqid] = sq

    if len(sq_map) == 0:
        missing_gate_count += 1
        reasons.append("empty_sub_question_set_unknown")
    if expected_sq_ids and set(sq_map.keys()) != expected_sq_ids:
        reasons.append("sub_question_inventory_mismatch")
        miss_sq = sorted(expected_sq_ids - set(sq_map.keys()))
        if miss_sq:
            caveats.append(f"missing_sub_questions:{','.join(miss_sq)}")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append("whole_scope_missing_sub_questions")

    # 4. Suggested searches (strictly proposals, never evidence).
    ss_map: dict[str, dict[str, Any]] = {}
    for ss, ss_unsealed, ss_forged in sorted((_validate_suggested_search(s, i) for i, s in enumerate(suggested_searches or ())), key=lambda t: t[0]["search_id"]):
        ssid = ss["search_id"]
        if ss_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_suggested_search_record")
        if ss_forged:
            refusals.append("forged_suggested_search_seal_refused")
            contradictions.append(f"forged_suggested_search_seal:{ssid}")
        if eff_rid is not None and ss["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_suggested_search:{ssid}")
        _check_freshness(ss["recorded_at_utc"], f"suggested_search.{ssid}.recorded_at_utc")
        if not ss["is_proposal"] or ss["counts_as_evidence"]:
            refusals.append("proposal_counted_as_evidence_refused")
            contradictions.append(f"suggested_search_claimed_evidence:{ssid}")
        if scan_secret_shapes(ss["query_text"]):
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_suggested_search:{ssid}")
        if ssid in ss_map:
            refusals.append("duplicate_suggested_search_refused")
            contradictions.append(f"duplicate_suggested_search:{ssid}")
            continue
        if ss["sub_question_id"] not in sq_map:
            reasons.append("ghost_suggested_search_unresolved")
            caveats.append(f"ghost_suggested_search:{ssid}:{ss['sub_question_id']}")
        ss_map[ssid] = ss

    if inventory is not None and expected_ss_ids and set(ss_map.keys()) != expected_ss_ids:
        reasons.append("suggested_search_inventory_mismatch")

    # 5. Evidence items (global dedupe so same evidence across sub-questions counts ONCE).
    raw_ev_seq = [] if evidence_items is None else list(evidence_items)
    if evidence_items is None:
        missing_gate_count += 1
        reasons.append("missing_evidence_items")
    elif len(raw_ev_seq) > eff_policy["max_evidence_items"]:
        raise QueryGapHonestyFailure("bound_error", f"evidence_items exceeds max_evidence_items={eff_policy['max_evidence_items']}")

    ev_map: dict[str, dict[str, Any]] = {}
    ev_digest_seen: dict[str, str] = {}
    ev_sem_seen: dict[str, str] = {}
    credited_by_sq: dict[str, list[dict[str, Any]]] = {sqid: [] for sqid in sq_map}
    raw_count_by_sq: dict[str, int] = {sqid: 0 for sqid in sq_map}
    confidence_inventory: list[dict[str, Any]] = []
    duplicate_evidence_count = 0
    ghost_evidence_count = 0
    unknown_confidence_count = 0
    low_confidence_count = 0
    proposal_as_evidence_count = 0

    for ev, ev_unsealed, ev_forged in sorted((_validate_evidence(e, i) for i, e in enumerate(raw_ev_seq)), key=lambda t: t[0]["evidence_id"]):
        evid = ev["evidence_id"]
        sqid = ev["sub_question_id"]
        srcid = ev["source_id"]
        if ev_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_evidence_record")
        if ev_forged:
            refusals.append("forged_evidence_seal_refused")
            contradictions.append(f"forged_evidence_seal:{evid}")
        if eff_rid is not None and ev["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_evidence:{evid}")
        _check_freshness(ev["recorded_at_utc"], f"evidence.{evid}.recorded_at_utc")
        if ev["evidence_digest"] != compute_content_digest(ev["summary_text"]):
            refusals.append("evidence_digest_mismatch_refused")
            contradictions.append(f"evidence_digest_mismatch:{evid}")
        if _is_degenerate_digest(ev["evidence_digest"]):
            refusals.append("degenerate_evidence_digest_refused")
            contradictions.append(f"degenerate_evidence_digest:{evid}")
        if ev["is_proposal"]:
            proposal_as_evidence_count += 1
            refusals.append("proposal_counted_as_evidence_refused")
            contradictions.append(f"proposal_item_in_evidence:{evid}")
            continue
        if ev["declared_label"] is not None and (_IDENTIFIER_RE.search(ev["declared_label"]) or scan_secret_shapes(ev["declared_label"])):
            refusals.append("identifier_label_refused")
            contradictions.append(f"identifier_label_redacted:evidence:{evid}")

        ev_secrets = scan_secret_shapes(ev["summary_text"])
        if ev_secrets:
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_evidence:{evid}:{','.join(ev_secrets)}")
            continue
        if sqid in raw_count_by_sq:
            raw_count_by_sq[sqid] += 1
        if not ev["expected_present"] or (expected_ev_ids and evid not in expected_ev_ids):
            ghost_evidence_count += 1
            reasons.append("ghost_evidence_unresolved")
            caveats.append(f"ghost_evidence:{evid}")
        if sqid not in sq_map:
            ghost_evidence_count += 1
            reasons.append("ghost_evidence_sub_question_unresolved")
            caveats.append(f"evidence_unknown_sub_question:{evid}:{sqid}")
            continue
        if srcid not in peer_map:
            ghost_evidence_count += 1
            reasons.append("ghost_evidence_source_unresolved")
            caveats.append(f"evidence_unknown_source:{evid}:{srcid}")
            continue
        if peer_map[srcid]["peer_status"] == "unreachable":
            refusals.append("unreachable_peer_supplied_evidence_refused")
            contradictions.append(f"evidence_from_unreachable_peer:{evid}:{srcid}")
            continue

        # Validate confidence bounds (strict bps or None = unknown).
        cs = ev["confidence_score"]
        c_lo = ev["confidence_bound_low"]
        c_hi = ev["confidence_bound_high"]
        if (c_lo is not None and c_hi is not None and c_lo > c_hi) or (
            cs is not None and ((c_lo is not None and cs < c_lo) or (c_hi is not None and cs > c_hi))
        ):
            refusals.append("invalid_confidence_bounds_refused")
            contradictions.append(f"confidence_bounds_inconsistent:{evid}")
            conf_status = "unknown"
            unknown_confidence_count += 1
        elif cs is None or c_lo is None or c_hi is None:
            conf_status = "unknown"
            unknown_confidence_count += 1
        elif c_lo < min_conf_bps:
            conf_status = "low"
            low_confidence_count += 1
        else:
            conf_status = "bounded_high"

        if ev["declared_label"] is not None and _norm_key(ev["declared_label"]) == "high_confidence" and conf_status != "bounded_high":
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"high_confidence_label_contradicts_{conf_status}:{evid}")

        # Duplicate evidence (same id, digest, or semantic summary) counted ONCE across sub-questions.
        sem_ev = semantic_text_key(ev["summary_text"]) or ev["evidence_digest"]
        if evid in ev_map:
            duplicate_evidence_count += 1
            refusals.append("duplicate_evidence_refused")
            contradictions.append(f"duplicate_evidence_id:{evid}")
            continue
        if ev["evidence_digest"] in ev_digest_seen or sem_ev in ev_sem_seen:
            duplicate_evidence_count += 1
            orig_id = ev_digest_seen.get(ev["evidence_digest"]) or ev_sem_seen.get(sem_ev)
            caveats.append(f"duplicate_evidence_cross_subquestion:{evid}:{orig_id}")
            reasons.append("duplicate_evidence_deduped")
            continue

        # Closed-set polarity & degenerate check on evidence summary.
        ev_pol_res = analyze_closed_polarity(ev["summary_text"], role="generic")
        if ev_pol_res.polarity == "degenerate":
            reasons.append("degenerate_evidence_summary")
            caveats.append(f"degenerate_evidence:{evid}")
            conf_status = "unknown"
            unknown_confidence_count += 1
            continue
        if ev_pol_res.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_evidence_polarity")
            caveats.append(f"evidence_polarity_shape:{evid}:{ev_pol_res.shape}")
            conf_status = "unknown"
            unknown_confidence_count += 1
            continue
        if ev_pol_res.polarity == "negated":
            reasons.append("negated_evidence_summary_excluded")
            caveats.append(f"negated_evidence:{evid}")
            continue

        ev_digest_seen[ev["evidence_digest"]] = evid
        ev_sem_seen[sem_ev] = evid
        ev_map[evid] = ev
        credited_by_sq[sqid].append({**ev, "confidence_status": conf_status})
        confidence_inventory.append(
            {
                "evidence_id": evid,
                "sub_question_id": sqid,
                "source_id": srcid,
                "confidence_score": cs,
                "confidence_bound_low": c_lo,
                "confidence_bound_high": c_hi,
                "confidence_status": conf_status,
                "absence_claimable": False,
            }
        )

    if len(raw_ev_seq) == 0:
        missing_gate_count += 1
        reasons.append("empty_evidence_set_unknown")
    if expected_ev_ids and not set(ev_map.keys()) <= expected_ev_ids:
        reasons.append("evidence_inventory_mismatch")
    if expected_ev_ids and duplicate_evidence_count == 0 and proposal_as_evidence_count == 0 and set(ev_map.keys()) != expected_ev_ids:
        # Check if missing expected evidence exists (not just deduped/rejected).
        raw_ev_ids = {e["evidence_id"] for e in raw_ev_seq if isinstance(e, Mapping) and isinstance(e.get("evidence_id"), str)}
        if expected_ev_ids - raw_ev_ids:
            reasons.append("evidence_inventory_mismatch")

    # 6. Gap callouts indexed by sub_question_id.
    gap_by_sq: dict[str, dict[str, Any]] = {}
    gap_by_id: dict[str, dict[str, Any]] = {}
    for gc, gc_unsealed, gc_forged in sorted((_validate_gap_callout(g, i) for i, g in enumerate(gap_callouts or ())), key=lambda t: t[0]["gap_id"]):
        gid = gc["gap_id"]
        sqid = gc["sub_question_id"]
        if gc_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_gap_callout_record")
        if gc_forged:
            refusals.append("forged_gap_callout_seal_refused")
            contradictions.append(f"forged_gap_callout_seal:{gid}")
        if eff_rid is not None and gc["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_gap_callout:{gid}")
        _check_freshness(gc["recorded_at_utc"], f"gap_callout.{gid}.recorded_at_utc")
        if gc["thin_result_floor"] < eff_floor:
            refusals.append("policy_weakened_refused")
            contradictions.append(f"gap_callout_lowered_floor:{gid}:{gc['thin_result_floor']}<{eff_floor}")
        if scan_secret_shapes(gc["gap_text"]):
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_gap_callout:{gid}")
        g_pol_res = analyze_closed_polarity(gc["gap_text"], role="generic")
        if g_pol_res.polarity == "degenerate":
            refusals.append("degenerate_gap_callout_refused")
            contradictions.append(f"degenerate_gap_callout:{gid}")
        elif g_pol_res.polarity == "negated":
            refusals.append("negated_gap_callout_refused")
            contradictions.append(f"negated_gap_callout:{gid}")
        elif g_pol_res.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_gap_polarity")
            caveats.append(f"gap_polarity_shape:{gid}:{g_pol_res.shape}")
        if gid in gap_by_id or sqid in gap_by_sq:
            refusals.append("duplicate_gap_callout_refused")
            contradictions.append(f"duplicate_gap_callout:{gid}:{sqid}")
            continue
        for sid_ref in gc["suggested_search_ids"]:
            if sid_ref not in ss_map:
                reasons.append("ghost_suggested_search_unresolved")
                caveats.append(f"gap_unknown_suggested_search:{gid}:{sid_ref}")
        gap_by_id[gid] = gc
        gap_by_sq[sqid] = gc

    # 7. Per-sub-question coverage reconciliation.
    sub_question_audits: list[dict[str, Any]] = []
    gap_sub_question_ids: list[str] = []
    covered_sq_count = 0
    thin_sq_count = 0
    empty_sq_count = 0

    for sqid, sq in sorted(sq_map.items()):
        evs = credited_by_sq[sqid]
        credit_cnt = len(evs)
        best_ev = max(
            evs,
            key=lambda e: (
                e["confidence_score"] if e["confidence_score"] is not None else -1,
                e["evidence_digest"],
            ),
        ) if evs else None
        best_dig = best_ev["evidence_digest"] if best_ev else None

        if credit_cnt == 0:
            cov_status = "empty"
            empty_sq_count += 1
        elif credit_cnt < eff_floor:
            cov_status = "thin"
            thin_sq_count += 1
        else:
            cov_status = "covered"
            covered_sq_count += 1

        is_gap = cov_status in ("thin", "empty")
        gc = gap_by_sq.get(sqid)
        if is_gap:
            gap_sub_question_ids.append(sqid)
            if gc is None:
                refusals.append("missing_gap_callout_refused")
                contradictions.append(f"thin_or_empty_sub_question_missing_gap_callout:{sqid}:{credit_cnt}<{eff_floor}")
            elif gc["observed_count"] != credit_cnt:
                refusals.append("gap_callout_count_mismatch_refused")
                contradictions.append(f"gap_callout_count_mismatch:{sqid}:{gc['observed_count']}!={credit_cnt}")
        elif gc is not None:
            caveats.append(f"unexpected_gap_callout_on_covered:{sqid}:{gc['gap_id']}")
            reasons.append("gap_inventory_mismatch")

        if sq["declared_status"] is not None:
            if sq["declared_status"] in FAVOURABLE_LABELS and is_gap:
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"sub_question_label_{sq['declared_status']}_contradicts_{cov_status}:{sqid}")
            elif sq["declared_status"] in COVERAGE_STATUSES and sq["declared_status"] != cov_status:
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"sub_question_status_{sq['declared_status']}_contradicts_{cov_status}:{sqid}")

        sub_question_audits.append(
            {
                "sub_question_id": sqid,
                "sub_question_kind": sq["sub_question_kind"],
                "raw_result_count": raw_count_by_sq[sqid],
                "coverage_credit_count": credit_cnt,
                "thin_result_floor": eff_floor,
                "coverage_status": cov_status,
                "is_gap": is_gap,
                "best_evidence_digest": best_dig,
                "gap_id": gc["gap_id"] if gc else None,
                "absence_claimable": False,
            }
        )

    # 8. Answer record binding (inseparable from gap callouts, proposals never evidence).
    answer_id = "missing"
    answer_claimed_verdict: str | None = None
    if answer is None:
        missing_gate_count += 1
        reasons.append("missing_answer_record")
    else:
        ans, a_unsealed, a_forged = _validate_answer(answer, "answer")
        answer_id = ans["answer_id"]
        answer_claimed_verdict = _norm_key(ans["claimed_verdict"]) if ans["claimed_verdict"] else None
        if a_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_answer_record")
        if a_forged:
            refusals.append("forged_answer_seal_refused")
            contradictions.append("forged_answer_seal")
        if eff_rid is not None and ans["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_answer")
        _check_freshness(ans["recorded_at_utc"], "answer.recorded_at_utc")
        if ans["declared_scope"] is not None:
            if _IDENTIFIER_RE.search(ans["declared_scope"]) or scan_secret_shapes(ans["declared_scope"]):
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:answer.declared_scope")
            elif is_fleet_whole_scope(ans["declared_scope"]):
                is_whole_claim = True
        if ans["declared_label"] is not None:
            if _IDENTIFIER_RE.search(ans["declared_label"]) or scan_secret_shapes(ans["declared_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:answer.declared_label")
            else:
                al = _norm_key(ans["declared_label"])
                if eff_label_norm is None:
                    eff_label_norm = al
        if scan_secret_shapes(ans["compound_query_text"]) or scan_secret_shapes(ans["rationale_text"]):
            refusals.append("secret_shaped_content_refused")
            contradictions.append("secret_shaped_answer_text")
        a_pol_res = analyze_closed_polarity(ans["rationale_text"], role="generic")
        if a_pol_res.polarity == "degenerate":
            refusals.append("degenerate_answer_rationale_refused")
            contradictions.append("degenerate_answer_rationale")
        elif a_pol_res.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_answer_polarity")
            caveats.append(f"answer_polarity_shape:{a_pol_res.shape}")
        elif a_pol_res.polarity == "negated" and (
            (answer_claimed_verdict in FAVOURABLE_LABELS) or (eff_label_norm in FAVOURABLE_LABELS)
        ):
            refusals.append("negated_answer_confirmation_refused")
            contradictions.append("negated_rationale_on_favourable_answer")

        # Cited evidence must not include suggested searches or unknown ids.
        for ceid in ans["cited_evidence_ids"]:
            if ceid in ss_map:
                proposal_as_evidence_count += 1
                refusals.append("proposal_counted_as_evidence_refused")
                contradictions.append(f"answer_cited_proposal_as_evidence:{ceid}")
            elif ceid not in ev_map and ceid not in ev_digest_seen:
                # Could be a deduped/rejected evidence id; flag if truly absent from raw.
                raw_ev_ids = {e["evidence_id"] for e in raw_ev_seq if isinstance(e, Mapping) and isinstance(e.get("evidence_id"), str)}
                if ceid not in raw_ev_ids:
                    ghost_evidence_count += 1
                    reasons.append("ghost_evidence_unresolved")
                    caveats.append(f"answer_ghost_evidence:{ceid}")

        # Gap callout inseparability: answer must reference every required gap callout.
        ans_gap_set = set(ans["gap_callout_ids"])
        for sqid in gap_sub_question_ids:
            gc = gap_by_sq.get(sqid)
            if gc is not None and gc["gap_id"] not in ans_gap_set:
                refusals.append("missing_gap_callout_refused")
                contradictions.append(f"answer_omitted_gap_callout:{gc['gap_id']}:{sqid}")

        # Unreachable peer must be in answer's source_peer_ids denominator.
        ans_peer_set = set(ans["source_peer_ids"])
        for upid in unreachable_source_ids:
            if upid not in ans_peer_set:
                refusals.append("dropped_unreachable_peer_refused")
                contradictions.append(f"answer_dropped_unreachable_peer:{upid}")

        if unreachable_source_ids and (
            answer_claimed_verdict in FAVOURABLE_LABELS
            or answer_claimed_verdict == "query_gap_complete_verified"
            or _has_coverage_antonym("covered", ans["rationale_text"]) and False
        ):
            refusals.append("available_only_claimed_complete_refused")
            contradictions.append("available_only_answer_claimed_complete")

        if gap_sub_question_ids and (
            answer_claimed_verdict in FAVOURABLE_LABELS
            or answer_claimed_verdict == "query_gap_complete_verified"
            or _has_coverage_antonym("thin", ans["rationale_text"])
        ):
            refusals.append("label_contradicts_shape_refused")
            contradictions.append("answer_claims_complete_with_gaps")

    # 9. Inventory reconciliation (gap inventory).
    if inventory is not None:
        obs_gap_set = set(gap_sub_question_ids)
        if len(gap_sub_question_ids) != declared_expected_gaps or obs_gap_set != expected_gap_sq_ids:
            reasons.append("gap_inventory_mismatch")
            caveats.append(f"gap_observed_vs_expected:{len(gap_sub_question_ids)}!={declared_expected_gaps}")

    # 10. Overall confidence & verdict aggregation.
    gap_present = bool(gap_sub_question_ids)
    unreachable_present = bool(unreachable_source_ids)
    if not confidence_inventory or unknown_confidence_count > 0:
        confidence_overall = "unknown"
    elif low_confidence_count > 0:
        confidence_overall = "low"
    else:
        confidence_overall = "bounded_high"

    if is_whole_claim and (unreachable_present or (expected_peer_ids and set(peer_map.keys()) != expected_peer_ids)):
        refusals.append("subset_presented_whole_refused")
        contradictions.append("whole_scope_with_unreachable_or_missing_peers")

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or surface is None
        or eff_node is None
        or as_of_dt is None
        or inventory is None
        or sub_questions is None
        or source_peers is None
        or evidence_items is None
        or answer is None
    )
    has_unknown = (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or len(sq_map) == 0
        or len(peer_map) == 0
        or ambiguous_polarity_count > 0
        or unknown_peer_count > 0
        or ghost_sq_count > 0
        or ghost_ev_count_check(ghost_evidence_count)
        or ghost_peer_count > 0
        or unknown_confidence_count > 0
        or any(
            k in reasons
            for k in (
                "sub_question_inventory_mismatch",
                "evidence_inventory_mismatch",
                "source_peer_inventory_mismatch",
                "gap_inventory_mismatch",
                "suggested_search_inventory_mismatch",
                "label_only_inventory_unverified",
                "degenerate_sub_question_text",
                "degenerate_evidence_summary",
                "encoded_or_obfuscated_content_unknown",
                "duplicate_evidence_deduped",
                "ghost_suggested_search_unresolved",
            )
        )
    )
    all_gap = bool(sq_map) and covered_sq_count == 0

    if refusals_sorted:
        verdict = "blocked_query_gap_violation"
        claim_blocked = True
        partial = True
        complete_eligible = False
    elif has_unknown:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        complete_eligible = False
    elif all_gap:
        verdict = "unknown_gap"
        claim_blocked = True
        partial = True
        complete_eligible = False
    elif gap_present or unreachable_present or low_confidence_count > 0:
        verdict = "query_gap_partial"
        claim_blocked = True
        partial = True
        complete_eligible = False
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="query_gap_honesty",
            candidate_verdict="query_gap_complete_verified",
            records={
                "sub_questions": sub_questions,
                "source_peers": source_peers,
                "evidence_items": evidence_items,
            },
            as_of_utc=as_of_utc,
            declared_label=eff_label,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_incomplete",
            blocked_verdict="blocked_query_gap_violation",
        )
        verdict = _rbg_v
        if _rbg_red:
            eff_label = _rbg_lbl
            contradictions.append("identifier_label_redacted")
        if _rbg_v != "query_gap_complete_verified":
            claim_blocked = True
            partial = True
            complete_eligible = False
            for _rf in _rbg_fs:
                reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
                if _rf.severity == "block":
                    contradictions.append(f"record_binding:{_rf.collection}:{_rf.field}:{_rf.reason}")
        else:
            claim_blocked = False
            partial = False
            complete_eligible = True

    eff_label, _eff_lbl_red = _rbg_sanitize_declared_label(eff_label)
    if _eff_lbl_red:
        contradictions.append("identifier_label_redacted")

    if eff_label_norm in FAVOURABLE_LABELS:
        label_bad = (
            verdict != "query_gap_complete_verified"
            or (eff_label_norm in NO_GAP_LABELS and gap_present)
            or (eff_label_norm == "high_confidence" and confidence_overall != "bounded_high")
            or (eff_label_norm in ("all_sources_reachable", "all_peers_reachable") and unreachable_present)
        )
        if label_bad:
            contradictions.append(f"favourable_label_{eff_label_norm}_contradicts_{verdict}")
            if "label_contradicts_shape_refused" not in refusals_sorted:
                refusals_sorted = sorted(set(refusals_sorted + ["label_contradicts_shape_refused"]))
                verdict = "blocked_query_gap_violation"
                claim_blocked = True
                partial = True
                complete_eligible = False

    source_peer_audits = [
        {
            "source_id": pid,
            "peer_status": pr["peer_status"],
            "absence_claimable": False,
        }
        for pid, pr in sorted(peer_map.items())
    ]
    gap_callout_list = [
        {
            "gap_id": gc["gap_id"],
            "sub_question_id": gc["sub_question_id"],
            "observed_count": gc["observed_count"],
            "thin_result_floor": gc["thin_result_floor"],
            "suggested_search_ids": list(gc["suggested_search_ids"]),
            "gap_seal": gc["gap_seal"],
            "absence_claimable": False,
        }
        for _, gc in sorted(gap_by_id.items())
    ]
    suggested_search_list = [
        {
            "search_id": ss["search_id"],
            "sub_question_id": ss["sub_question_id"],
            "is_proposal": ss["is_proposal"],
            "counts_as_evidence": ss["counts_as_evidence"],
            "search_seal": ss["search_seal"],
            "absence_claimable": False,
        }
        for _, ss in sorted(ss_map.items())
    ]

    denom = {
        "declared_total_sub_questions": declared_total_sq,
        "unique_sub_question_count": len(sq_map),
        "covered_sub_question_count": covered_sq_count,
        "thin_sub_question_count": thin_sq_count,
        "empty_sub_question_count": empty_sq_count,
        "declared_expected_gaps": declared_expected_gaps,
        "gap_count": len(gap_sub_question_ids),
        "gap_callout_count": len(gap_callout_list),
        "declared_total_evidence": declared_total_ev,
        "raw_evidence_count": len(raw_ev_seq),
        "unique_evidence_count": len(ev_map),
        "duplicate_evidence_count": duplicate_evidence_count,
        "declared_total_source_peers": declared_total_peers,
        "total_source_peer_count": len(peer_map),
        "reachable_source_peer_count": sum(1 for pr in peer_map.values() if pr["peer_status"] == "reachable"),
        "unreachable_source_peer_count": len(unreachable_source_ids),
        "unknown_source_peer_count": unknown_peer_count,
        "declared_total_suggested_searches": declared_total_ss,
        "suggested_search_count": len(suggested_search_list),
        "unknown_confidence_count": unknown_confidence_count,
        "low_confidence_count": low_confidence_count,
        "proposal_as_evidence_count": proposal_as_evidence_count,
        "duplicate_sub_question_count": duplicate_sq_count,
        "ghost_sub_question_count": ghost_sq_count,
        "ghost_evidence_count": ghost_evidence_count,
        "ghost_source_peer_count": ghost_peer_count,
        "out_of_inventory_count": out_of_inventory_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
        "unsealed_record_count": unsealed_record_count,
        "stale_metadata_count": stale_metadata_count,
        "future_record_count": future_record_count,
        "missing_gate_count": missing_gate_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": surface or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "inventory_id": inventory_id,
        "answer_id": answer_id,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "policy_defaulted": policy_defaulted,
        "thin_result_floor": eff_floor,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "complete_eligible": complete_eligible,
        "gap_present": gap_present,
        "unreachable_present": unreachable_present,
        "confidence_overall": confidence_overall,
        "is_stale": is_stale,
        "sub_question_kind_inventory": list(SUB_QUESTION_KINDS),
        "peer_status_inventory": list(PEER_STATUSES),
        "coverage_status_inventory": list(COVERAGE_STATUSES),
        "sub_question_audits": sub_question_audits,
        "source_peer_audits": source_peer_audits,
        "gap_callouts": gap_callout_list,
        "suggested_searches": suggested_search_list,
        "confidence_inventory": confidence_inventory,
        "unreachable_source_ids": sorted(unreachable_source_ids),
        "gap_sub_question_ids": sorted(gap_sub_question_ids),
        "denominator": denom,
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "refusals": refusals_sorted,
        "reasons": sorted(set(reasons + refusals_sorted)),
        "contradictions": sorted(set(contradictions)),
        "caveats": sorted(set(caveats)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(DETECTOR_LIMITATIONS),
        "offline_records_only": True,
        "manifest_parsed_never_executed": True,
        "live_probe_executed": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def ghost_ev_count_check(cnt: int) -> bool:
    return cnt > 0


# ---------------------------------------------------------------------------
# Internal consistency, re-derivation, KG export & surface projections
# ---------------------------------------------------------------------------


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise QueryGapHonestyFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise QueryGapHonestyFailure("missing_report_fields", f"report missing key(s): {missing}")
    extra = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if extra:
        raise QueryGapHonestyFailure("unknown_key", f"report has unknown key(s): {extra}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise QueryGapHonestyFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")
    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVALUATION_SEAL_PREFIX) or seal != compute_evaluation_seal(report):
        raise QueryGapHonestyFailure("forged_evaluation_seal", "evaluation_seal mismatch")
    if report["absence_claimable"] is not False:
        raise QueryGapHonestyFailure("invariant_violation", "absence_claimable must be false")
    if report["offline_records_only"] is not True or report["live_probe_executed"] is not False:
        raise QueryGapHonestyFailure("invariant_violation", "offline_records_only/live_probe_executed invariant violated")
    validate_policy(report["policy"])
    if compute_policy_hash(report["policy"]) != report["policy_hash"]:
        raise QueryGapHonestyFailure("forged_policy_hash", "policy_hash mismatch")

    denom = report["denominator"]
    sq_auds = report["sub_question_audits"]
    pr_auds = report["source_peer_audits"]
    gc_list = report["gap_callouts"]
    ss_list = report["suggested_searches"]
    ci_list = report["confidence_inventory"]

    re_cov = sum(1 for s in sq_auds if s["coverage_status"] == "covered")
    re_thin = sum(1 for s in sq_auds if s["coverage_status"] == "thin")
    re_empty = sum(1 for s in sq_auds if s["coverage_status"] == "empty")
    re_gaps = sorted(s["sub_question_id"] for s in sq_auds if s["is_gap"])
    re_reach = sum(1 for p in pr_auds if p["peer_status"] == "reachable")
    re_unreach = sorted(p["source_id"] for p in pr_auds if p["peer_status"] == "unreachable")
    re_unk_p = sum(1 for p in pr_auds if p["peer_status"] == "unknown")

    for rec in (*sq_auds, *pr_auds, *gc_list, *ss_list, *ci_list):
        if rec.get("absence_claimable") is not False:
            raise QueryGapHonestyFailure("invariant_violation", "nested audit absence_claimable must be false")

    if (
        denom["unique_sub_question_count"] != len(sq_auds)
        or denom["covered_sub_question_count"] != re_cov
        or denom["thin_sub_question_count"] != re_thin
        or denom["empty_sub_question_count"] != re_empty
        or denom["gap_count"] != len(re_gaps)
        or sorted(report["gap_sub_question_ids"]) != re_gaps
        or denom["gap_callout_count"] != len(gc_list)
        or denom["total_source_peer_count"] != len(pr_auds)
        or denom["reachable_source_peer_count"] != re_reach
        or denom["unreachable_source_peer_count"] != len(re_unreach)
        or sorted(report["unreachable_source_ids"]) != re_unreach
        or denom["unknown_source_peer_count"] != re_unk_p
        or denom["suggested_search_count"] != len(ss_list)
        or denom["unique_evidence_count"] != len(ci_list)
    ):
        raise QueryGapHonestyFailure("rederivation_mismatch", "denominator disagrees with per-item audits")

    if report["gap_present"] is not bool(re_gaps):
        raise QueryGapHonestyFailure("rederivation_mismatch", "gap_present disagrees with sub_question_audits")
    if report["unreachable_present"] is not bool(re_unreach):
        raise QueryGapHonestyFailure("rederivation_mismatch", "unreachable_present disagrees with source_peer_audits")
    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise QueryGapHonestyFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    # No-source cross-check on declared totals (rejects inflated re-sealed summaries).
    reason_set = set(report["reasons"]) | set(report["refusals"])
    allowed_mismatch = {
        "denominator_mismatch_refused",
        "subset_presented_whole_refused",
        "sub_question_inventory_mismatch",
        "evidence_inventory_mismatch",
        "source_peer_inventory_mismatch",
        "gap_inventory_mismatch",
        "suggested_search_inventory_mismatch",
        "missing_inventory",
        "missing_sub_questions",
        "missing_evidence_items",
        "missing_source_peers",
        "inventory_weakened_refused",
    }
    v = report["verdict"]
    if v == "query_gap_complete_verified":
        if (
            report["claim_blocked"]
            or report["partial"]
            or not report["complete_eligible"]
            or report["gap_present"]
            or report["unreachable_present"]
            or report["is_stale"]
            or report["refusals"]
            or report["confidence_overall"] != "bounded_high"
            or denom["unique_sub_question_count"] <= 0
            or denom["unique_evidence_count"] <= 0
            or denom["total_source_peer_count"] <= 0
            or denom["declared_total_sub_questions"] != denom["unique_sub_question_count"]
            or denom["declared_total_evidence"] != denom["unique_evidence_count"]
            or denom["declared_total_source_peers"] != denom["total_source_peer_count"]
            or denom["declared_expected_gaps"] != 0
            or denom["declared_total_suggested_searches"] != denom["suggested_search_count"]
            or denom["ghost_sub_question_count"] > 0
            or denom["ghost_evidence_count"] > 0
            or denom["ghost_source_peer_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
        ):
            raise QueryGapHonestyFailure("rederivation_mismatch", "query_gap_complete_verified invariants violated")
    else:
        if not report["claim_blocked"] or not report["partial"] or report["complete_eligible"]:
            raise QueryGapHonestyFailure("rederivation_mismatch", f"verdict {v!r} must block completeness claim")
        if denom["declared_total_sub_questions"] != denom["unique_sub_question_count"] and not (reason_set & allowed_mismatch):
            raise QueryGapHonestyFailure("rederivation_mismatch", "declared_total_sub_questions disagrees without named mismatch")
        if denom["declared_total_source_peers"] != denom["total_source_peer_count"] and not (reason_set & allowed_mismatch):
            raise QueryGapHonestyFailure("rederivation_mismatch", "declared_total_source_peers disagrees without named mismatch")
        if denom["declared_expected_gaps"] != denom["gap_count"] and not (reason_set & allowed_mismatch):
            raise QueryGapHonestyFailure("rederivation_mismatch", "declared_expected_gaps disagrees without named mismatch")


def verify_query_gap_evaluation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    sub_questions: Sequence[Mapping[str, Any]] | None = None,
    source_peers: Sequence[Mapping[str, Any]] | None = None,
    evidence_items: Sequence[Mapping[str, Any]] | None = None,
    gap_callouts: Sequence[Mapping[str, Any]] | None = None,
    suggested_searches: Sequence[Mapping[str, Any]] | None = None,
    answer: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    _verify_report_internal_consistency(report)
    if (
        inventory is None
        and reference_inventory is None
        and sub_questions is None
        and source_peers is None
        and evidence_items is None
        and gap_callouts is None
        and suggested_searches is None
        and answer is None
    ):
        for field, expected in (("run_id", run_id), ("surface", surface), ("node_id", node_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise QueryGapHonestyFailure("replay_mismatch", f"{field} mismatch")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "gap_present": report["gap_present"],
            "unreachable_present": report["unreachable_present"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_query_gap_honesty(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        inventory=inventory,
        reference_inventory=reference_inventory,
        sub_questions=sub_questions,
        source_peers=source_peers,
        evidence_items=evidence_items,
        gap_callouts=gap_callouts,
        suggested_searches=suggested_searches,
        answer=answer,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=(policy if policy is not None else (None if report["policy_defaulted"] else report["policy"])),
        reference_policy=reference_policy,
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise QueryGapHonestyFailure(
            "rederivation_mismatch",
            f"Report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "gap_present": report["gap_present"],
        "unreachable_present": report["unreachable_present"],
        "verification_mode": "source_rederived",
        "reason": "ok",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise QueryGapHonestyFailure("type_error", "verify_source must be a mapping")
        v = verify_query_gap_evaluation(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_query_gap_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"query_gap_honesty:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "qgh_run_id", str(report["run_id"]))
    _add(subj, "qgh_surface", str(report["surface"]))
    _add(subj, "qgh_verdict", str(report["verdict"]))
    _add(subj, "qgh_thin_result_floor", str(report["thin_result_floor"]))
    _add(subj, "qgh_gap_present", str(report["gap_present"]).lower())
    _add(subj, "qgh_unreachable_present", str(report["unreachable_present"]).lower())
    _add(subj, "qgh_complete_eligible", str(report["complete_eligible"]).lower())
    _add(subj, "qgh_claim_blocked", str(report["claim_blocked"]).lower())
    _add(subj, "qgh_confidence_overall", str(report["confidence_overall"]))
    _add(subj, "qgh_absence_claimable", "false")
    _add(subj, "qgh_evaluation_seal", str(report["evaluation_seal"]))
    for key in ("covered_sub_question_count", "thin_sub_question_count", "empty_sub_question_count", "gap_count", "reachable_source_peer_count", "unreachable_source_peer_count"):
        _add(subj, f"qgh_{key}", str(report["denominator"][key]))
    for sqid in report["gap_sub_question_ids"]:
        _add(subj, "qgh_gap_sub_question", sqid)
    for pid in report["unreachable_source_ids"]:
        _add(subj, "qgh_unreachable_source", pid)
    for r in report["refusals"]:
        _add(subj, "qgh_refusal", r)
    return {
        "schema": "compose_core.query_gap_kg_export/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triple_count": len(triples),
        "triples": triples,
        "gap_present": report["gap_present"],
        "unreachable_present": report["unreachable_present"],
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _project_common(
    report: Mapping[str, Any],
    *,
    surface: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    mode = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface,
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "complete_eligible": report["complete_eligible"],
        "gap_present": report["gap_present"],
        "unreachable_present": report["unreachable_present"],
        "thin_result_floor": report["thin_result_floor"],
        "confidence_overall": report["confidence_overall"],
        "gap_sub_question_ids": list(report["gap_sub_question_ids"]),
        "unreachable_source_ids": list(report["unreachable_source_ids"]),
        "evaluation_seal": report["evaluation_seal"],
        "verification_mode": mode,
        "source_binding_verified": mode == "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="portal_hub", verify_source=verify_source)
    base["complete_query_gate_passed"] = bool(report["complete_eligible"]) and not report["gap_present"] and not report["unreachable_present"]
    base["gap_count"] = report["denominator"]["gap_count"]
    base["unreachable_source_peer_count"] = report["denominator"]["unreachable_source_peer_count"]
    return base


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="model_gateway", verify_source=verify_source)
    base["must_surface_gap_banner"] = bool(report["gap_present"]) or bool(report["unreachable_present"])
    base["must_quarantine_unverified"] = bool(report["claim_blocked"])
    base["suggested_search_count"] = report["denominator"]["suggested_search_count"]
    return base


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="policy_compile", verify_source=verify_source)
    base["policy_hash"] = report["policy_hash"]
    base["refusal_count"] = len(report["refusals"])
    base["proposal_as_evidence_count"] = report["denominator"]["proposal_as_evidence_count"]
    base["duplicate_evidence_count"] = report["denominator"]["duplicate_evidence_count"]
    base["unknown_confidence_count"] = report["denominator"]["unknown_confidence_count"]
    return base
