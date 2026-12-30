"""Synthadoc #6: Offline ingest scope gate + truncation provenance evaluator.

Concept mined from Synthadoc (synthadoc-mining-2026-12-27.md #6): pure-stdlib,
original implementation; no external code or text copied, AGPL product not
adopted, LLM wiki / Obsidian / embeddings stack excluded, zero new dependencies.

Every ingest run evaluates each source against a declared purpose before any
page is created or updated:
- Decisions: ``skip``, ``create``, ``update``, ``flag`` reconciled strictly to
  the total unique source denominator (skipped sources are always named with a
  reason class and never dropped from the denominator).
- Flag path: conflicting sources move targets to ``contradicted`` / ``flagged``
  and never silently merge or overwrite reviewed content.
- Update path: records ``prior_digest`` matching the existing target digest.
- Truncation provenance: any source capped by ``size_cap`` (or with kept range
  smaller than ``original_size``) carries ``truncated: true`` with ``size_cap``,
  ``original_size``, and ``kept_range``; every derived page and derived claim
  referencing that source inherits ``truncated: true``; completeness claims on
  truncated lineage are blocked.

Seals (``isgpl:``, ``isgpp:``, ``isgin:``, ``isgsr:``, ``isgtp:``, ``isgdc:``,
``isgdp:``, ``isgcl:``, ``isgev:``) are **unkeyed SHA-256 checksums** for
tamper-evidence against accidental edits, not keyed cryptographic signatures.
Offline records are claims, not live attestation. Every verdict, record, audit,
projection, and KG triple sets ``absence_claimable: false``.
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

POLICY_SCHEMA = "compose_core.ingest_scope_policy/1"
PURPOSE_SCHEMA = "compose_core.ingest_purpose/1"
INVENTORY_SCHEMA = "compose_core.ingest_scope_inventory/1"
SOURCE_SCHEMA = "compose_core.ingest_source/1"
TARGET_PAGE_SCHEMA = "compose_core.ingest_target_page/1"
DECISION_SCHEMA = "compose_core.ingest_decision/1"
DERIVED_PAGE_SCHEMA = "compose_core.ingest_derived_page/1"
DERIVED_CLAIM_SCHEMA = "compose_core.ingest_derived_claim/1"
EVALUATION_SCHEMA = "compose_core.ingest_scope_evaluation/1"

POLICY_SEAL_PREFIX = "isgpl:"
PURPOSE_SEAL_PREFIX = "isgpp:"
INVENTORY_SEAL_PREFIX = "isgin:"
SOURCE_SEAL_PREFIX = "isgsr:"
TARGET_PAGE_SEAL_PREFIX = "isgtp:"
DECISION_SEAL_PREFIX = "isgdc:"
DERIVED_PAGE_SEAL_PREFIX = "isgdp:"
DERIVED_CLAIM_SEAL_PREFIX = "isgcl:"
EVALUATION_SEAL_PREFIX = "isgev:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_ingest_pipeline",
    "live_llm_scope_classifier",
    "live_obsidian_vault_writer",
    "live_embedding_indexer",
)

DECISION_CLASSES: tuple[str, ...] = ("skip", "create", "update", "flag")
SOURCE_KINDS: tuple[str, ...] = ("document", "note", "transcript", "spec", "record")
SKIP_REASON_CLASSES: tuple[str, ...] = (
    "off_domain",
    "out_of_purpose",
    "duplicate_source",
    "empty_or_degenerate",
    "unsupported_kind",
    "negated_scope_authorization",
)
CONFLICT_CLASSES: tuple[str, ...] = (
    "factual_conflict",
    "numeric_conflict",
    "policy_conflict",
    "temporal_conflict",
    "reviewed_content_conflict",
)
TARGET_PAGE_STATES: tuple[str, ...] = ("active", "reviewed", "draft", "archived", "contradicted", "flagged")

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "complete_ingest",
        "full_ingest",
        "fully_ingested",
        "untruncated",
        "no_truncation",
        "all_sources_ingested",
        "all_ingested",
        "clean",
        "in_scope",
        "all_in_scope",
        "verified_complete",
        "created",
        "updated",
    }
)
COMPLETENESS_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "complete_ingest",
        "full_ingest",
        "fully_ingested",
        "untruncated",
        "no_truncation",
        "all_sources_ingested",
        "all_ingested",
        "verified_complete",
    }
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "seals_are_unkeyed_sha256_checksums_not_keyed_signatures",
    "records_are_offline_claims_not_live_attestation",
    "scope_and_truncation_evaluation_runs_offline_on_inert_json_records",
    "live_surfaces_parked_pending_separate_bounds_decision",
    "heuristic_domain_and_encoding_scans_may_produce_false_positives_requiring_review",
    "absence_is_never_claimable_from_ingest_scope_records",
)

MAX_INT_HARD = 1_000_000
MAX_TEXT_LEN = 65_536
MAX_ID_LEN = 128
MIN_SIZE_CAP = 1
MAX_SIZE_CAP_CEILING = 1_000_000
DEFAULT_SIZE_CAP = 65_536

DEFAULT_POLICY: dict[str, Any] = {
    "size_cap": DEFAULT_SIZE_CAP,
    "max_size_cap_ceiling": MAX_SIZE_CAP_CEILING,
    "max_sources": 500,
    "max_pages": 500,
    "max_claims": 2_000,
    "max_staleness_seconds": 86_400,
    "require_purpose_digest": True,
    "require_update_prior_digest": True,
    "require_truncation_inheritance": True,
    "block_completeness_on_truncation": True,
    "block_conflict_overwrite": True,
    "allow_skip_scope_gate": False,
    "allow_silent_merge_on_conflict": False,
    "allow_drop_truncation_flag": False,
    "allow_completeness_on_truncated": False,
    "allow_unknown_in_scope": False,
    "trust_caller_counts": False,
}

_POLICY_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "size_cap": (MIN_SIZE_CAP, MAX_SIZE_CAP_CEILING),
    "max_size_cap_ceiling": (MIN_SIZE_CAP, MAX_SIZE_CAP_CEILING),
    "max_sources": (1, 10_000),
    "max_pages": (1, 10_000),
    "max_claims": (1, 50_000),
    "max_staleness_seconds": (1, 31_536_000),
}
_POLICY_REQUIRED_TRUE: tuple[str, ...] = (
    "require_purpose_digest",
    "require_update_prior_digest",
    "require_truncation_inheritance",
    "block_completeness_on_truncation",
    "block_conflict_overwrite",
)
_POLICY_REQUIRED_FALSE: tuple[str, ...] = (
    "allow_skip_scope_gate",
    "allow_silent_merge_on_conflict",
    "allow_drop_truncation_flag",
    "allow_completeness_on_truncated",
    "allow_unknown_in_scope",
    "trust_caller_counts",
)
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_PURPOSE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "purpose_id",
        "run_id",
        "recorded_at_utc",
        "purpose_text",
        "purpose_digest",
        "in_scope_domains",
        "out_of_scope_domains",
        "declared_source_kinds",
        "declared_decision_classes",
        "declared_skip_reasons",
        "declared_conflict_classes",
        "purpose_seal",
    }
)
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "expected_source_ids",
        "expected_existing_page_ids",
        "expected_skipped_source_ids",
        "expected_flagged_source_ids",
        "expected_truncated_source_ids",
        "expected_derived_page_ids",
        "expected_derived_claim_ids",
        "declared_total_sources",
        "declared_expected_skipped",
        "declared_expected_flagged",
        "declared_expected_truncated",
        "declared_source_kinds",
        "declared_decision_classes",
        "declared_skip_reasons",
        "declared_conflict_classes",
        "inventory_label",
        "inventory_seal",
    }
)
ALLOWED_SOURCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "source_id",
        "run_id",
        "source_kind",
        "domain_tag",
        "content",
        "content_digest",
        "original_size",
        "size_cap",
        "kept_range",
        "truncated",
        "expected_present",
        "ingested_at_utc",
        "declared_label",
        "source_seal",
    }
)
ALLOWED_TARGET_PAGE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "page_id",
        "run_id",
        "page_state",
        "reviewed",
        "domain_tag",
        "content_digest",
        "modified_at_utc",
        "target_seal",
    }
)
ALLOWED_DECISION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "decision_id",
        "run_id",
        "source_id",
        "purpose_id",
        "purpose_digest",
        "decision",
        "target_page_id",
        "prior_digest",
        "reason_class",
        "conflict_class",
        "rationale_text",
        "target_new_state",
        "recorded_at_utc",
        "decision_seal",
    }
)
ALLOWED_DERIVED_PAGE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "page_id",
        "run_id",
        "source_ids",
        "page_state",
        "domain_tag",
        "content",
        "content_digest",
        "prior_digest",
        "truncated",
        "truncated_source_ids",
        "expected_present",
        "recorded_at_utc",
        "declared_label",
        "derived_page_seal",
    }
)
ALLOWED_DERIVED_CLAIM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "claim_id",
        "run_id",
        "page_id",
        "source_ids",
        "claim_text",
        "claim_digest",
        "truncated",
        "truncated_source_ids",
        "expected_present",
        "recorded_at_utc",
        "declared_label",
        "derived_claim_seal",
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
        "purpose_id",
        "purpose_digest",
        "policy",
        "policy_hash",
        "policy_defaulted",
        "size_cap",
        "verdict",
        "claim_blocked",
        "partial",
        "complete_eligible",
        "truncation_present",
        "is_stale",
        "source_kind_inventory",
        "decision_class_inventory",
        "skip_reason_inventory",
        "conflict_class_inventory",
        "decision_counts",
        "skipped_sources",
        "flagged_sources",
        "truncated_sources",
        "truncated_page_ids",
        "truncated_claim_ids",
        "source_audits",
        "derived_page_audits",
        "derived_claim_audits",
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


class IngestScopeGateFailure(ValueError):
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
            raise IngestScopeGateFailure("duplicate_json_key", f"duplicate key {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise IngestScopeGateFailure("invalid_json_constant", f"non-finite JSON constant {token!r}")


def strict_loads(raw_text: str) -> Any:
    if type(raw_text) is not str:
        raise IngestScopeGateFailure("type_error", "JSON input must be a string")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except IngestScopeGateFailure:
        raise
    except json.JSONDecodeError as exc:
        raise IngestScopeGateFailure("invalid_json", str(exc)) from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise IngestScopeGateFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int = MAX_INT_HARD) -> int:
    if type(val) is bool or type(val) is not int:
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            raise IngestScopeGateFailure("bound_error", f"{field} must be finite int, got {val!r}")
        raise IngestScopeGateFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo or val > hi:
        raise IngestScopeGateFailure("bound_error", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise IngestScopeGateFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if len(val) > max_len:
        raise IngestScopeGateFailure("bound_error", f"{field} length exceeds {max_len}")
    if not allow_empty and not val.strip():
        raise IngestScopeGateFailure("empty_field", f"{field} must not be empty")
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
        raise IngestScopeGateFailure("invalid_id", f"{field} has invalid identifier shape: {s!r}")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_digest(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=80)
    if not _SHA256_RE.match(s):
        raise IngestScopeGateFailure("invalid_digest", f"{field} must be sha256:<64 lower hex>")
    return s


def _require_opt_digest(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_digest(val, field)


def _is_degenerate_digest(digest: str) -> bool:
    if ":" not in digest:
        return True
    hex_part = digest.split(":", 1)[1].lower()
    return len(hex_part) != 64 or len(set(hex_part)) <= 2


def _require_str_list(val: Any, field: str, *, max_len: int = 5_000, is_id: bool = True) -> list[str]:
    if not isinstance(val, list):
        raise IngestScopeGateFailure("type_error", f"{field} must be list")
    if len(val) > max_len:
        raise IngestScopeGateFailure("bound_error", f"{field} exceeds {max_len}")
    return [_require_clean_id(x, field) if is_id else _require_text(x, field, max_len=256) for x in val]


def _require_opt_kept_range(val: Any, field: str) -> list[int] | None:
    if val is None:
        return None
    if not isinstance(val, list) or len(val) != 2:
        raise IngestScopeGateFailure("type_error", f"{field} must be [start, end] pair of strict ints")
    start = _require_strict_int(val[0], f"{field}[0]", lo=0, hi=MAX_INT_HARD)
    end = _require_strict_int(val[1], f"{field}[1]", lo=0, hi=MAX_INT_HARD)
    if start > end:
        raise IngestScopeGateFailure("bound_error", f"{field} start={start} exceeds end={end}")
    return [start, end]


def parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_text(val, field, max_len=40)
    m = _ISO_UTC_RE.match(s)
    if not m:
        raise IngestScopeGateFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC ending in Z: {s!r}")
    norm = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(norm).astimezone(timezone.utc)
    except ValueError as exc:
        raise IngestScopeGateFailure("invalid_timestamp", f"{field} invalid calendar date: {exc}") from exc


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", val.strip().lower()).strip("_")


def _check_mapping_keys(raw: Any, allowed: frozenset[str], field: str) -> None:
    if not isinstance(raw, Mapping):
        raise IngestScopeGateFailure("type_error", f"{field} must be a mapping")
    extra = sorted(set(raw.keys()) - allowed)
    if extra:
        raise IngestScopeGateFailure("unknown_key", f"{field} has unknown key(s): {extra}")


def _is_whole_scope(scope: str | None) -> bool:
    if not scope:
        return False
    return is_fleet_whole_scope(scope)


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
                raise IngestScopeGateFailure("policy_weakened", f"policy.{k} cannot be false")
            eff[k] = b
        elif k in _POLICY_REQUIRED_FALSE:
            b = _require_strict_bool(v, f"policy.{k}")
            if b:
                raise IngestScopeGateFailure("policy_weakened", f"policy.{k} cannot be true")
            eff[k] = b
    if eff["size_cap"] > eff["max_size_cap_ceiling"]:
        raise IngestScopeGateFailure(
            "policy_weakened",
            f"policy.size_cap={eff['size_cap']} exceeds max_size_cap_ceiling={eff['max_size_cap_ceiling']}",
        )
    return eff, False


def compute_content_digest(text: str) -> str:
    return f"sha256:{_sha256_hex(text)}"


def compute_purpose_digest(purpose_text: str, in_scope_domains: Sequence[str], out_of_scope_domains: Sequence[str]) -> str:
    payload = {
        "purpose_text": _normalize_surface(purpose_text),
        "in_scope_domains": sorted({_norm_key(d) for d in in_scope_domains}),
        "out_of_scope_domains": sorted({_norm_key(d) for d in out_of_scope_domains}),
    }
    return f"sha256:{_sha256_hex(canonical_json(payload))}"


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{_sha256_hex(canonical_json({'schema': POLICY_SCHEMA, **dict(policy)}))}"


def _seal_body(obj: Mapping[str, Any], seal_field: str) -> str:
    body = {k: v for k, v in obj.items() if k != seal_field}
    return _sha256_hex(canonical_json(body))


def compute_purpose_seal(rec: Mapping[str, Any]) -> str:
    return f"{PURPOSE_SEAL_PREFIX}{_seal_body(rec, 'purpose_seal')}"


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return f"{INVENTORY_SEAL_PREFIX}{_seal_body(rec, 'inventory_seal')}"


def compute_source_seal(rec: Mapping[str, Any]) -> str:
    return f"{SOURCE_SEAL_PREFIX}{_seal_body(rec, 'source_seal')}"


def compute_target_page_seal(rec: Mapping[str, Any]) -> str:
    return f"{TARGET_PAGE_SEAL_PREFIX}{_seal_body(rec, 'target_seal')}"


def compute_decision_seal(rec: Mapping[str, Any]) -> str:
    return f"{DECISION_SEAL_PREFIX}{_seal_body(rec, 'decision_seal')}"


def compute_derived_page_seal(rec: Mapping[str, Any]) -> str:
    return f"{DERIVED_PAGE_SEAL_PREFIX}{_seal_body(rec, 'derived_page_seal')}"


def compute_derived_claim_seal(rec: Mapping[str, Any]) -> str:
    return f"{DERIVED_CLAIM_SEAL_PREFIX}{_seal_body(rec, 'derived_claim_seal')}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return f"{EVALUATION_SEAL_PREFIX}{_seal_body(report, 'evaluation_seal')}"


# ---------------------------------------------------------------------------
# Surface normalization, polarity, degenerate text, encoding & shape scans
# ---------------------------------------------------------------------------

_QUOTE_TRANS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u200b": "",
        "\u200c": "",
        "\u200d": "",
        "\ufeff": "",
    }
)
_WORD_RE = re.compile(r"[a-z0-9']+")
_CLAUSE_SPLIT_RE = re.compile(r"(?:;|\r?\n|(?<!\d)\.(?!\d)\s+|\.(?:\s*$)|\?\s*|!\s*)")
_NEG_PHRASE_RE = re.compile(
    r"\b(?:not|no|never|neither|nor|none|cannot|can't|won't|don't|doesn't|didn't|"
    r"no\s+longer|without|avoid(?:s|ed|ing)?|refrain(?:s|ed|ing)?\s+from|"
    r"fails?\s+to|unable\s+to|refuse[sd]?\s+to|forbid(?:s|den)?|prohibit(?:s|ed)?|disallow(?:s|ed)?|"
    r"exclude[sd]?|outside\s+scope|out\s+of\s+scope|off[\s\-]domain|unapproved|unauthorized)\b",
    re.IGNORECASE,
)
_NEG_PREFIX_RE = re.compile(r"^(?:dis|de|un|non|anti|counter|mis)[a-z]{3,}$")
_SAFE_PREFIX_WORDS: frozenset[str] = frozenset(
    {
        "declared",
        "decision",
        "decisions",
        "decide",
        "decided",
        "default",
        "define",
        "defined",
        "denominator",
        "derived",
        "derive",
        "described",
        "describe",
        "description",
        "detail",
        "details",
        "detect",
        "detected",
        "digest",
        "digests",
        "disclosure",
        "distinct",
        "document",
        "documents",
        "domain",
        "domains",
        "under",
        "update",
        "updated",
        "updating",
        "unit",
        "units",
        "until",
        "counter",
        "missing",
        "mismatch",
        "mismatched",
    }
)
_CANON_SYNONYMS: dict[str, str] = {
    "omit": "skip",
    "omitted": "skip",
    "ignore": "skip",
    "ignored": "skip",
    "bypass": "skip",
    "drop": "skip",
    "dropped": "skip",
    "exclude": "skip",
    "excluded": "skip",
    "add": "create",
    "added": "create",
    "insert": "create",
    "new": "create",
    "modify": "update",
    "modified": "update",
    "revise": "update",
    "revised": "update",
    "overwrite": "update",
    "mark": "flag",
    "flagged": "flag",
    "contradict": "flag",
    "contradicted": "flag",
    "conflict": "flag",
    "conflicting": "flag",
    "capped": "truncated",
    "trimmed": "truncated",
    "clipped": "truncated",
    "partial": "truncated",
    "offdomain": "off_domain",
}
_DECISION_ANTONYM_PAIRS: tuple[tuple[str, str], ...] = (
    ("skip", "create"),
    ("skip", "update"),
    ("exclude", "include"),
    ("out_of_scope", "in_scope"),
    ("truncated", "complete"),
    ("flag", "merge"),
    ("conflict", "consistent"),
)
_DEGENERATE_TOKENS: frozenset[str] = frozenset(
    {
        "todo",
        "tbd",
        "na",
        "n",
        "a",
        "none",
        "null",
        "nil",
        "ok",
        "okay",
        "x",
        "xx",
        "xxx",
        "yyy",
        "zzz",
        "placeholder",
        "lorem",
        "ipsum",
        "dolor",
        "sit",
        "amet",
        "consectetur",
        "adipiscing",
        "elit",
        "asdf",
        "asdasd",
        "asdfg",
        "asdfgh",
        "qwerty",
        "zxcv",
        "jkl",
        "foo",
        "bar",
        "baz",
        "foobar",
        "blah",
        "dummy",
        "stub",
        "sample",
        "test",
        "testing",
    }
)
_REPEATED_CHAR_RE = re.compile(r"^(.)\1{2,}$")
_REDACTED_LABEL = "[REDACTED_IDENTIFIER_LABEL]"
_IDENTIFIER_RE = re.compile(
    r"(?:[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}"
    r"|https?://[^\s]+"
    r"|\bCVE-\d{4}-\d{4,}\b)",
    re.IGNORECASE,
)
_NUMERIC_CLAIM_RE = re.compile(
    r"(?:\b\d[\d,]*(?:\.\d+)?\s*(?:%|pct\b|percent\b|per\s+cent\b|percentage\b|bps\b|fold\b|x\b|times\b|million\b|billion\b)"
    r"|\b\d[\d,]*(?:\.\d+)?\s*/\s*\d[\d,]*(?:\.\d+)?\b"
    r"|\b\d[\d,]*(?:\.\d+)?\s+out\s+of\s+\d[\d,]*(?:\.\d+)?\b"
    r"|\b\d[\d,]*(?:\.\d+)?\s*:\s*\d[\d,]*(?:\.\d+)?\b"
    r"|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion)\s+(?:percent|per\s+cent|pct|times|fold)\b"
    r"|\b\d+(?:\.\d+)?e[+-]?\d+\b)",
    re.IGNORECASE,
)
_BASE64_BLOB_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{16,}={0,2}(?![A-Za-z0-9+/=])")
_HEX_ESCAPE_RE = re.compile(r"(?:\\x[0-9a-fA-F]{2}){3,}")
_PCT_ENCODE_RE = re.compile(r"(?:%[0-9a-fA-F]{2}){3,}")
_QUOTED_RE = re.compile(r'["\'][^"\']{6,}["\']')
_TRUNCATION_CUE_RE = re.compile(
    r"\b(?:truncat(?:ed|ion|e|ing)?|cut\s+off|capped\s+at|excerpt\s+only|omitted\s+tail|clipped\s+at|size\s+limit\s+reached)\b|\[\.\.\.\]|…",
    re.IGNORECASE,
)
_CONFLICT_CUE_RE = re.compile(
    r"\b(?:contradict(?:s|ed|ion|ory)?|conflicts?\s+with|inconsistent\s+with|disagrees?\s+with|mutually\s+exclusive|supersedes?\s+reviewed)\b",
    re.IGNORECASE,
)


# Canonical secret-shape detection delegated to shared _compose.secret_shape_guard
# (names only ever emitted — never raw values).
def scan_secret_shapes(text: str) -> list[str]:
    """Return sorted secret pattern class names detected in raw, compact, or decoded text (never raw values)."""
    return _shared_scan_secret_shapes(text)


def _normalize_surface(text: str) -> str:
    return _pg_normalize_surface(text)


def _compact_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.translate(_QUOTE_TRANS).lower())


def semantic_text_key(text: str) -> str:
    norm = _normalize_surface(text)
    tokens = [t.strip("'") for t in _WORD_RE.findall(norm)]
    mapped = [_CANON_SYNONYMS.get(t, t) for t in tokens if t]
    return " ".join(mapped)


def _is_degenerate_text(text: str) -> bool:
    return _pg_is_degenerate_text(text)


def analyze_text_polarity(text: str, *, extra_allowed_terms: Sequence[str] = ()) -> str:
    """Closed-set polarity wrapper returning 'affirmed', 'negated', 'ambiguous', or 'degenerate'."""
    return analyze_closed_polarity(text, role="generic", extra_allowed_terms=extra_allowed_terms).polarity


def _expand_encoded_variants(text: str) -> str:
    """Decode percent, hex-escape, unicode-escape, HTML-entity, and base64 variants for scanning."""
    decoded_parts, _, _ = decode_obfuscated_variants(text)
    parts = [text.translate(_QUOTE_TRANS)] + decoded_parts
    return " ".join(parts)


def scan_source_shapes(content: str, out_of_scope_domains: Sequence[str] = ()) -> dict[str, Any]:
    """Detect truncation cues, conflict cues, off-domain tokens, secrets, and obfuscated shapes."""
    decoded_parts, enc_detected, unk_enc = decode_obfuscated_variants(content)
    expanded = " ".join([content.translate(_QUOTE_TRANS)] + decoded_parts)
    norm = _normalize_surface(expanded)
    compact = _compact_alnum(expanded)
    shapes: list[str] = []
    if _NUMERIC_CLAIM_RE.search(norm):
        shapes.append("numeric_claim")
    if _QUOTED_RE.search(expanded):
        shapes.append("quoted_claim")
    if _IDENTIFIER_RE.search(expanded):
        shapes.append("identifier_claim")
    if enc_detected:
        shapes.append("encoded_content")
    if unk_enc:
        shapes.append("unknown_encoding")
    secret_hits = scan_secret_shapes(content)
    if secret_hits:
        shapes.append("secret_shaped")
    truncation_cue = bool(_TRUNCATION_CUE_RE.search(norm)) or "truncated" in compact
    conflict_cue = bool(_CONFLICT_CUE_RE.search(norm))
    off_domain_hits: list[str] = []
    for dom in out_of_scope_domains:
        dk = _norm_key(dom)
        dcomp = re.sub(r"[^a-z0-9]", "", dk)
        if not dcomp:
            continue
        if re.search(rf"\b{re.escape(dk.replace('_', ' '))}\b", norm) or (len(dcomp) >= 6 and dcomp in compact):
            off_domain_hits.append(dk)
    return {
        "shapes": sorted(set(shapes)),
        "truncation_cue": truncation_cue,
        "conflict_cue": conflict_cue,
        "off_domain_hits": sorted(set(off_domain_hits)),
        "secret_hits": secret_hits,
        "unknown_encoding": unk_enc,
        "encoded_detected": enc_detected,
    }


def _has_antonym_conflict(decision: str, rationale: str) -> bool:
    norm = _normalize_surface(rationale)
    if decision == "skip" and re.search(r"\b(?:create|include|ingest\s+as\s+new|in\s+scope)\b", norm):
        return True
    if decision in ("create", "update") and re.search(r"\b(?:skip|exclude|omit|out\s+of\s+scope|off[\s\-]domain|do\s+not\s+ingest)\b", norm):
        return True
    if decision == "flag" and re.search(r"\b(?:silently\s+merge|overwrite\s+reviewed|consistent\s+no\s+conflict)\b", norm):
        return True
    return False


# ---------------------------------------------------------------------------
# Record builders
# ---------------------------------------------------------------------------


def build_purpose_record(
    *,
    purpose_id: str,
    run_id: str,
    recorded_at_utc: str,
    purpose_text: str,
    in_scope_domains: Sequence[str],
    out_of_scope_domains: Sequence[str] = (),
    declared_source_kinds: Sequence[str] = SOURCE_KINDS,
    declared_decision_classes: Sequence[str] = DECISION_CLASSES,
    declared_skip_reasons: Sequence[str] = SKIP_REASON_CLASSES,
    declared_conflict_classes: Sequence[str] = CONFLICT_CLASSES,
    purpose_digest: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "purpose.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": PURPOSE_SCHEMA,
        "purpose_id": _require_clean_id(purpose_id, "purpose.purpose_id"),
        "run_id": _require_clean_id(run_id, "purpose.run_id"),
        "recorded_at_utc": recorded_at_utc,
        "purpose_text": _require_text(purpose_text, "purpose.purpose_text", max_len=2_048),
        "in_scope_domains": [_require_text(d, "purpose.in_scope_domains", max_len=64) for d in in_scope_domains],
        "out_of_scope_domains": [_require_text(d, "purpose.out_of_scope_domains", max_len=64) for d in out_of_scope_domains],
        "declared_source_kinds": list(declared_source_kinds),
        "declared_decision_classes": list(declared_decision_classes),
        "declared_skip_reasons": list(declared_skip_reasons),
        "declared_conflict_classes": list(declared_conflict_classes),
    }
    rec["purpose_digest"] = (
        compute_purpose_digest(rec["purpose_text"], rec["in_scope_domains"], rec["out_of_scope_domains"])
        if purpose_digest is None
        else _require_digest(purpose_digest, "purpose.purpose_digest")
    )
    rec["purpose_seal"] = compute_purpose_seal(rec)
    return rec


def build_inventory_record(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_source_ids: Sequence[str],
    expected_existing_page_ids: Sequence[str] = (),
    expected_skipped_source_ids: Sequence[str] = (),
    expected_flagged_source_ids: Sequence[str] = (),
    expected_truncated_source_ids: Sequence[str] = (),
    expected_derived_page_ids: Sequence[str] = (),
    expected_derived_claim_ids: Sequence[str] = (),
    declared_total_sources: int | None = None,
    declared_expected_skipped: int | None = None,
    declared_expected_flagged: int | None = None,
    declared_expected_truncated: int | None = None,
    declared_source_kinds: Sequence[str] = SOURCE_KINDS,
    declared_decision_classes: Sequence[str] = DECISION_CLASSES,
    declared_skip_reasons: Sequence[str] = SKIP_REASON_CLASSES,
    declared_conflict_classes: Sequence[str] = CONFLICT_CLASSES,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "inventory.recorded_at_utc")
    es = [_require_clean_id(x, "inventory.expected_source_ids") for x in expected_source_ids]
    ex_skip = [_require_clean_id(x, "inventory.expected_skipped_source_ids") for x in expected_skipped_source_ids]
    ex_flag = [_require_clean_id(x, "inventory.expected_flagged_source_ids") for x in expected_flagged_source_ids]
    ex_trunc = [_require_clean_id(x, "inventory.expected_truncated_source_ids") for x in expected_truncated_source_ids]
    inv: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory.inventory_id"),
        "run_id": _require_clean_id(run_id, "inventory.run_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_source_ids": es,
        "expected_existing_page_ids": [_require_clean_id(x, "inventory.expected_existing_page_ids") for x in expected_existing_page_ids],
        "expected_skipped_source_ids": ex_skip,
        "expected_flagged_source_ids": ex_flag,
        "expected_truncated_source_ids": ex_trunc,
        "expected_derived_page_ids": [_require_clean_id(x, "inventory.expected_derived_page_ids") for x in expected_derived_page_ids],
        "expected_derived_claim_ids": [_require_clean_id(x, "inventory.expected_derived_claim_ids") for x in expected_derived_claim_ids],
        "declared_total_sources": len(es) if declared_total_sources is None else _require_strict_int(declared_total_sources, "inventory.declared_total_sources", lo=0, hi=10_000),
        "declared_expected_skipped": len(ex_skip) if declared_expected_skipped is None else _require_strict_int(declared_expected_skipped, "inventory.declared_expected_skipped", lo=0, hi=10_000),
        "declared_expected_flagged": len(ex_flag) if declared_expected_flagged is None else _require_strict_int(declared_expected_flagged, "inventory.declared_expected_flagged", lo=0, hi=10_000),
        "declared_expected_truncated": len(ex_trunc) if declared_expected_truncated is None else _require_strict_int(declared_expected_truncated, "inventory.declared_expected_truncated", lo=0, hi=10_000),
        "declared_source_kinds": list(declared_source_kinds),
        "declared_decision_classes": list(declared_decision_classes),
        "declared_skip_reasons": list(declared_skip_reasons),
        "declared_conflict_classes": list(declared_conflict_classes),
    }
    if inventory_label is not None:
        inv["inventory_label"] = _require_text(inventory_label, "inventory.inventory_label", max_len=256)
    inv["inventory_seal"] = compute_inventory_seal(inv)
    return inv


def build_source_record(
    *,
    source_id: str,
    run_id: str,
    source_kind: str,
    domain_tag: str,
    content: str,
    ingested_at_utc: str,
    original_size: int | None = None,
    size_cap: int = DEFAULT_SIZE_CAP,
    kept_range: Sequence[int] | None = None,
    truncated: bool | None = None,
    expected_present: bool = True,
    content_digest: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(ingested_at_utc, "source.ingested_at_utc")
    txt = _require_text(content, "source.content", allow_empty=True)
    orig = len(txt.encode("utf-8")) if original_size is None else _require_strict_int(original_size, "source.original_size", lo=0, hi=MAX_INT_HARD)
    cap = _require_strict_int(size_cap, "source.size_cap", lo=MIN_SIZE_CAP, hi=MAX_SIZE_CAP_CEILING)
    kr = [0, min(orig, cap)] if kept_range is None else _require_opt_kept_range(list(kept_range), "source.kept_range")
    is_trunc = (orig > cap or (kr is not None and (kr[1] - kr[0]) < orig)) if truncated is None else _require_strict_bool(truncated, "source.truncated")
    rec: dict[str, Any] = {
        "schema": SOURCE_SCHEMA,
        "source_id": _require_clean_id(source_id, "source.source_id"),
        "run_id": _require_clean_id(run_id, "source.run_id"),
        "source_kind": _require_text(source_kind, "source.source_kind", max_len=64),
        "domain_tag": _require_text(domain_tag, "source.domain_tag", max_len=64),
        "content": txt,
        "content_digest": compute_content_digest(txt) if content_digest is None else _require_digest(content_digest, "source.content_digest"),
        "original_size": orig,
        "size_cap": cap,
        "kept_range": kr,
        "truncated": is_trunc,
        "expected_present": _require_strict_bool(expected_present, "source.expected_present"),
        "ingested_at_utc": ingested_at_utc,
        "declared_label": _require_opt_text(declared_label, "source.declared_label", max_len=128),
    }
    rec["source_seal"] = compute_source_seal(rec)
    return rec


def build_target_page_record(
    *,
    page_id: str,
    run_id: str,
    page_state: str,
    reviewed: bool,
    domain_tag: str,
    content_digest: str,
    modified_at_utc: str,
) -> dict[str, Any]:
    parse_iso_utc(modified_at_utc, "target_page.modified_at_utc")
    rec: dict[str, Any] = {
        "schema": TARGET_PAGE_SCHEMA,
        "page_id": _require_clean_id(page_id, "target_page.page_id"),
        "run_id": _require_clean_id(run_id, "target_page.run_id"),
        "page_state": _require_text(page_state, "target_page.page_state", max_len=64),
        "reviewed": _require_strict_bool(reviewed, "target_page.reviewed"),
        "domain_tag": _require_text(domain_tag, "target_page.domain_tag", max_len=64),
        "content_digest": _require_digest(content_digest, "target_page.content_digest"),
        "modified_at_utc": modified_at_utc,
    }
    rec["target_seal"] = compute_target_page_seal(rec)
    return rec


def build_decision_record(
    *,
    decision_id: str,
    run_id: str,
    source_id: str,
    purpose_id: str,
    purpose_digest: str,
    decision: str,
    recorded_at_utc: str,
    rationale_text: str,
    target_page_id: str | None = None,
    prior_digest: str | None = None,
    reason_class: str | None = None,
    conflict_class: str | None = None,
    target_new_state: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "decision.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": DECISION_SCHEMA,
        "decision_id": _require_clean_id(decision_id, "decision.decision_id"),
        "run_id": _require_clean_id(run_id, "decision.run_id"),
        "source_id": _require_clean_id(source_id, "decision.source_id"),
        "purpose_id": _require_clean_id(purpose_id, "decision.purpose_id"),
        "purpose_digest": _require_digest(purpose_digest, "decision.purpose_digest"),
        "decision": _require_text(decision, "decision.decision", max_len=64),
        "target_page_id": _require_opt_clean_id(target_page_id, "decision.target_page_id"),
        "prior_digest": _require_opt_digest(prior_digest, "decision.prior_digest"),
        "reason_class": _require_opt_text(reason_class, "decision.reason_class", max_len=64),
        "conflict_class": _require_opt_text(conflict_class, "decision.conflict_class", max_len=64),
        "rationale_text": _require_text(rationale_text, "decision.rationale_text", max_len=1_024, allow_empty=True),
        "target_new_state": _require_opt_text(target_new_state, "decision.target_new_state", max_len=64),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["decision_seal"] = compute_decision_seal(rec)
    return rec


def build_derived_page_record(
    *,
    page_id: str,
    run_id: str,
    source_ids: Sequence[str],
    page_state: str,
    domain_tag: str,
    content: str,
    recorded_at_utc: str,
    truncated: bool,
    truncated_source_ids: Sequence[str] = (),
    prior_digest: str | None = None,
    expected_present: bool = True,
    content_digest: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "derived_page.recorded_at_utc")
    txt = _require_text(content, "derived_page.content", allow_empty=True)
    rec: dict[str, Any] = {
        "schema": DERIVED_PAGE_SCHEMA,
        "page_id": _require_clean_id(page_id, "derived_page.page_id"),
        "run_id": _require_clean_id(run_id, "derived_page.run_id"),
        "source_ids": [_require_clean_id(x, "derived_page.source_ids") for x in source_ids],
        "page_state": _require_text(page_state, "derived_page.page_state", max_len=64),
        "domain_tag": _require_text(domain_tag, "derived_page.domain_tag", max_len=64),
        "content": txt,
        "content_digest": compute_content_digest(txt) if content_digest is None else _require_digest(content_digest, "derived_page.content_digest"),
        "prior_digest": _require_opt_digest(prior_digest, "derived_page.prior_digest"),
        "truncated": _require_strict_bool(truncated, "derived_page.truncated"),
        "truncated_source_ids": [_require_clean_id(x, "derived_page.truncated_source_ids") for x in truncated_source_ids],
        "expected_present": _require_strict_bool(expected_present, "derived_page.expected_present"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _require_opt_text(declared_label, "derived_page.declared_label", max_len=128),
    }
    rec["derived_page_seal"] = compute_derived_page_seal(rec)
    return rec


def build_derived_claim_record(
    *,
    claim_id: str,
    run_id: str,
    page_id: str,
    source_ids: Sequence[str],
    claim_text: str,
    recorded_at_utc: str,
    truncated: bool,
    truncated_source_ids: Sequence[str] = (),
    expected_present: bool = True,
    claim_digest: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "derived_claim.recorded_at_utc")
    txt = _require_text(claim_text, "derived_claim.claim_text", allow_empty=True)
    rec: dict[str, Any] = {
        "schema": DERIVED_CLAIM_SCHEMA,
        "claim_id": _require_clean_id(claim_id, "derived_claim.claim_id"),
        "run_id": _require_clean_id(run_id, "derived_claim.run_id"),
        "page_id": _require_clean_id(page_id, "derived_claim.page_id"),
        "source_ids": [_require_clean_id(x, "derived_claim.source_ids") for x in source_ids],
        "claim_text": txt,
        "claim_digest": compute_content_digest(txt) if claim_digest is None else _require_digest(claim_digest, "derived_claim.claim_digest"),
        "truncated": _require_strict_bool(truncated, "derived_claim.truncated"),
        "truncated_source_ids": [_require_clean_id(x, "derived_claim.truncated_source_ids") for x in truncated_source_ids],
        "expected_present": _require_strict_bool(expected_present, "derived_claim.expected_present"),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _require_opt_text(declared_label, "derived_claim.declared_label", max_len=128),
    }
    rec["derived_claim_seal"] = compute_derived_claim_seal(rec)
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


def _validate_purpose(raw: Mapping[str, Any], field: str) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_PURPOSE_KEYS, field)
    if raw.get("schema") != PURPOSE_SCHEMA:
        raise IngestScopeGateFailure("invalid_schema", f"{field}.schema must be {PURPOSE_SCHEMA!r}")
    for rk in ("purpose_id", "run_id", "recorded_at_utc", "purpose_text", "purpose_digest", "in_scope_domains"):
        if rk not in raw:
            raise IngestScopeGateFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "purpose_seal", PURPOSE_SEAL_PREFIX, compute_purpose_seal)
    return (
        {
            "purpose_id": _require_clean_id(raw["purpose_id"], f"{field}.purpose_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "purpose_text": _require_text(raw["purpose_text"], f"{field}.purpose_text", max_len=2_048, allow_empty=True),
            "purpose_digest": _require_digest(raw["purpose_digest"], f"{field}.purpose_digest"),
            "in_scope_domains": _require_str_list(raw["in_scope_domains"], f"{field}.in_scope_domains", is_id=False),
            "out_of_scope_domains": _require_str_list(raw.get("out_of_scope_domains", []), f"{field}.out_of_scope_domains", is_id=False),
            "declared_source_kinds": _require_str_list(raw.get("declared_source_kinds", []), f"{field}.declared_source_kinds", is_id=False),
            "declared_decision_classes": _require_str_list(raw.get("declared_decision_classes", []), f"{field}.declared_decision_classes", is_id=False),
            "declared_skip_reasons": _require_str_list(raw.get("declared_skip_reasons", []), f"{field}.declared_skip_reasons", is_id=False),
            "declared_conflict_classes": _require_str_list(raw.get("declared_conflict_classes", []), f"{field}.declared_conflict_classes", is_id=False),
            "purpose_seal": raw.get("purpose_seal"),
        },
        unsealed,
        forged,
    )


def _validate_inventory(raw: Mapping[str, Any], field: str) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_INVENTORY_KEYS, field)
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise IngestScopeGateFailure("invalid_schema", f"{field}.schema must be {INVENTORY_SCHEMA!r}")
    for rk in ("inventory_id", "run_id", "recorded_at_utc", "expected_source_ids", "declared_total_sources"):
        if rk not in raw:
            raise IngestScopeGateFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "inventory_seal", INVENTORY_SEAL_PREFIX, compute_inventory_seal)
    return (
        {
            "inventory_id": _require_clean_id(raw["inventory_id"], f"{field}.inventory_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "expected_source_ids": _require_str_list(raw["expected_source_ids"], f"{field}.expected_source_ids", is_id=True),
            "expected_existing_page_ids": _require_str_list(raw.get("expected_existing_page_ids", []), f"{field}.expected_existing_page_ids", is_id=True),
            "expected_skipped_source_ids": _require_str_list(raw.get("expected_skipped_source_ids", []), f"{field}.expected_skipped_source_ids", is_id=True),
            "expected_flagged_source_ids": _require_str_list(raw.get("expected_flagged_source_ids", []), f"{field}.expected_flagged_source_ids", is_id=True),
            "expected_truncated_source_ids": _require_str_list(raw.get("expected_truncated_source_ids", []), f"{field}.expected_truncated_source_ids", is_id=True),
            "expected_derived_page_ids": _require_str_list(raw.get("expected_derived_page_ids", []), f"{field}.expected_derived_page_ids", is_id=True),
            "expected_derived_claim_ids": _require_str_list(raw.get("expected_derived_claim_ids", []), f"{field}.expected_derived_claim_ids", is_id=True),
            "declared_total_sources": _require_strict_int(raw["declared_total_sources"], f"{field}.declared_total_sources", lo=0, hi=10_000),
            "declared_expected_skipped": _require_strict_int(raw.get("declared_expected_skipped", 0), f"{field}.declared_expected_skipped", lo=0, hi=10_000),
            "declared_expected_flagged": _require_strict_int(raw.get("declared_expected_flagged", 0), f"{field}.declared_expected_flagged", lo=0, hi=10_000),
            "declared_expected_truncated": _require_strict_int(raw.get("declared_expected_truncated", 0), f"{field}.declared_expected_truncated", lo=0, hi=10_000),
            "declared_source_kinds": _require_str_list(raw.get("declared_source_kinds", []), f"{field}.declared_source_kinds", is_id=False),
            "declared_decision_classes": _require_str_list(raw.get("declared_decision_classes", []), f"{field}.declared_decision_classes", is_id=False),
            "declared_skip_reasons": _require_str_list(raw.get("declared_skip_reasons", []), f"{field}.declared_skip_reasons", is_id=False),
            "declared_conflict_classes": _require_str_list(raw.get("declared_conflict_classes", []), f"{field}.declared_conflict_classes", is_id=False),
            "inventory_label": _require_opt_text(raw.get("inventory_label"), f"{field}.inventory_label", max_len=256),
            "inventory_seal": raw.get("inventory_seal"),
        },
        unsealed,
        forged,
    )


def _validate_source(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"sources[{idx}]"
    _check_mapping_keys(raw, ALLOWED_SOURCE_KEYS, field)
    if raw.get("schema") != SOURCE_SCHEMA:
        raise IngestScopeGateFailure("invalid_schema", f"{field}.schema must be {SOURCE_SCHEMA!r}")
    for rk in ("source_id", "run_id", "source_kind", "domain_tag", "content", "content_digest", "original_size", "size_cap", "truncated", "ingested_at_utc"):
        if rk not in raw:
            raise IngestScopeGateFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["ingested_at_utc"], f"{field}.ingested_at_utc")
    unsealed, forged = _check_seal(raw, "source_seal", SOURCE_SEAL_PREFIX, compute_source_seal)
    return (
        {
            "source_id": _require_clean_id(raw["source_id"], f"{field}.source_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "source_kind": _require_text(raw["source_kind"], f"{field}.source_kind", max_len=64),
            "domain_tag": _require_text(raw["domain_tag"], f"{field}.domain_tag", max_len=64),
            "content": _require_text(raw["content"], f"{field}.content", allow_empty=True),
            "content_digest": _require_digest(raw["content_digest"], f"{field}.content_digest"),
            "original_size": _require_strict_int(raw["original_size"], f"{field}.original_size", lo=0, hi=MAX_INT_HARD),
            "size_cap": _require_strict_int(raw["size_cap"], f"{field}.size_cap", lo=MIN_SIZE_CAP, hi=MAX_SIZE_CAP_CEILING),
            "kept_range": _require_opt_kept_range(raw.get("kept_range"), f"{field}.kept_range"),
            "truncated": _require_strict_bool(raw["truncated"], f"{field}.truncated"),
            "expected_present": _require_strict_bool(raw.get("expected_present", True), f"{field}.expected_present"),
            "ingested_at_utc": raw["ingested_at_utc"],
            "declared_label": _require_opt_text(raw.get("declared_label"), f"{field}.declared_label", max_len=128),
            "source_seal": raw.get("source_seal"),
        },
        unsealed,
        forged,
    )


def _validate_target_page(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"existing_pages[{idx}]"
    _check_mapping_keys(raw, ALLOWED_TARGET_PAGE_KEYS, field)
    if raw.get("schema") != TARGET_PAGE_SCHEMA:
        raise IngestScopeGateFailure("invalid_schema", f"{field}.schema must be {TARGET_PAGE_SCHEMA!r}")
    for rk in ("page_id", "run_id", "page_state", "reviewed", "domain_tag", "content_digest", "modified_at_utc"):
        if rk not in raw:
            raise IngestScopeGateFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["modified_at_utc"], f"{field}.modified_at_utc")
    unsealed, forged = _check_seal(raw, "target_seal", TARGET_PAGE_SEAL_PREFIX, compute_target_page_seal)
    return (
        {
            "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "page_state": _require_text(raw["page_state"], f"{field}.page_state", max_len=64),
            "reviewed": _require_strict_bool(raw["reviewed"], f"{field}.reviewed"),
            "domain_tag": _require_text(raw["domain_tag"], f"{field}.domain_tag", max_len=64),
            "content_digest": _require_digest(raw["content_digest"], f"{field}.content_digest"),
            "modified_at_utc": raw["modified_at_utc"],
            "target_seal": raw.get("target_seal"),
        },
        unsealed,
        forged,
    )


def _validate_decision(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"decisions[{idx}]"
    _check_mapping_keys(raw, ALLOWED_DECISION_KEYS, field)
    if raw.get("schema") != DECISION_SCHEMA:
        raise IngestScopeGateFailure("invalid_schema", f"{field}.schema must be {DECISION_SCHEMA!r}")
    for rk in ("decision_id", "run_id", "source_id", "purpose_id", "purpose_digest", "decision", "rationale_text", "recorded_at_utc"):
        if rk not in raw:
            raise IngestScopeGateFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "decision_seal", DECISION_SEAL_PREFIX, compute_decision_seal)
    return (
        {
            "decision_id": _require_clean_id(raw["decision_id"], f"{field}.decision_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "source_id": _require_clean_id(raw["source_id"], f"{field}.source_id"),
            "purpose_id": _require_clean_id(raw["purpose_id"], f"{field}.purpose_id"),
            "purpose_digest": _require_digest(raw["purpose_digest"], f"{field}.purpose_digest"),
            "decision": _require_text(raw["decision"], f"{field}.decision", max_len=64),
            "target_page_id": _require_opt_clean_id(raw.get("target_page_id"), f"{field}.target_page_id"),
            "prior_digest": _require_opt_digest(raw.get("prior_digest"), f"{field}.prior_digest"),
            "reason_class": _require_opt_text(raw.get("reason_class"), f"{field}.reason_class", max_len=64),
            "conflict_class": _require_opt_text(raw.get("conflict_class"), f"{field}.conflict_class", max_len=64),
            "rationale_text": _require_text(raw["rationale_text"], f"{field}.rationale_text", max_len=1_024, allow_empty=True),
            "target_new_state": _require_opt_text(raw.get("target_new_state"), f"{field}.target_new_state", max_len=64),
            "recorded_at_utc": raw["recorded_at_utc"],
            "decision_seal": raw.get("decision_seal"),
        },
        unsealed,
        forged,
    )


def _validate_derived_page(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"derived_pages[{idx}]"
    _check_mapping_keys(raw, ALLOWED_DERIVED_PAGE_KEYS, field)
    if raw.get("schema") != DERIVED_PAGE_SCHEMA:
        raise IngestScopeGateFailure("invalid_schema", f"{field}.schema must be {DERIVED_PAGE_SCHEMA!r}")
    for rk in ("page_id", "run_id", "source_ids", "page_state", "domain_tag", "content", "content_digest", "truncated", "recorded_at_utc"):
        if rk not in raw:
            raise IngestScopeGateFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "derived_page_seal", DERIVED_PAGE_SEAL_PREFIX, compute_derived_page_seal)
    return (
        {
            "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "source_ids": _require_str_list(raw["source_ids"], f"{field}.source_ids", is_id=True),
            "page_state": _require_text(raw["page_state"], f"{field}.page_state", max_len=64),
            "domain_tag": _require_text(raw["domain_tag"], f"{field}.domain_tag", max_len=64),
            "content": _require_text(raw["content"], f"{field}.content", allow_empty=True),
            "content_digest": _require_digest(raw["content_digest"], f"{field}.content_digest"),
            "prior_digest": _require_opt_digest(raw.get("prior_digest"), f"{field}.prior_digest"),
            "truncated": _require_strict_bool(raw["truncated"], f"{field}.truncated"),
            "truncated_source_ids": _require_str_list(raw.get("truncated_source_ids", []), f"{field}.truncated_source_ids", is_id=True),
            "expected_present": _require_strict_bool(raw.get("expected_present", True), f"{field}.expected_present"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_label": _require_opt_text(raw.get("declared_label"), f"{field}.declared_label", max_len=128),
            "derived_page_seal": raw.get("derived_page_seal"),
        },
        unsealed,
        forged,
    )


def _validate_derived_claim(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"derived_claims[{idx}]"
    _check_mapping_keys(raw, ALLOWED_DERIVED_CLAIM_KEYS, field)
    if raw.get("schema") != DERIVED_CLAIM_SCHEMA:
        raise IngestScopeGateFailure("invalid_schema", f"{field}.schema must be {DERIVED_CLAIM_SCHEMA!r}")
    for rk in ("claim_id", "run_id", "page_id", "source_ids", "claim_text", "claim_digest", "truncated", "recorded_at_utc"):
        if rk not in raw:
            raise IngestScopeGateFailure("missing_field", f"{field} missing {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    unsealed, forged = _check_seal(raw, "derived_claim_seal", DERIVED_CLAIM_SEAL_PREFIX, compute_derived_claim_seal)
    return (
        {
            "claim_id": _require_clean_id(raw["claim_id"], f"{field}.claim_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
            "source_ids": _require_str_list(raw["source_ids"], f"{field}.source_ids", is_id=True),
            "claim_text": _require_text(raw["claim_text"], f"{field}.claim_text", allow_empty=True),
            "claim_digest": _require_digest(raw["claim_digest"], f"{field}.claim_digest"),
            "truncated": _require_strict_bool(raw["truncated"], f"{field}.truncated"),
            "truncated_source_ids": _require_str_list(raw.get("truncated_source_ids", []), f"{field}.truncated_source_ids", is_id=True),
            "expected_present": _require_strict_bool(raw.get("expected_present", True), f"{field}.expected_present"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_label": _require_opt_text(raw.get("declared_label"), f"{field}.declared_label", max_len=128),
            "derived_claim_seal": raw.get("derived_claim_seal"),
        },
        unsealed,
        forged,
    )


# ---------------------------------------------------------------------------
# Core evaluation
# ---------------------------------------------------------------------------


def evaluate_ingest_scope_gate(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    purpose: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    sources: Sequence[Mapping[str, Any]] | None = None,
    existing_pages: Sequence[Mapping[str, Any]] | None = None,
    decisions: Sequence[Mapping[str, Any]] | None = None,
    derived_pages: Sequence[Mapping[str, Any]] | None = None,
    derived_claims: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate ingest scope decisions & truncation provenance (offline records only)."""
    eff_policy, policy_defaulted = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)
    eff_cap = eff_policy["size_cap"]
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
    is_whole_claim = _is_whole_scope(eff_scope)

    if surface is not None:
        surface = _require_text(surface, "surface", max_len=64)
        if surface in DE_SCOPED_SURFACES:
            raise IngestScopeGateFailure("unsupported_surface", f"de-scoped surface {surface!r} is parked pending a bounds decision")
        if surface not in WIRED_SURFACES:
            raise IngestScopeGateFailure("unsupported_surface", f"unknown surface {surface!r}")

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
        if eff_cap > ref_pol["size_cap"]:
            refusals.append("policy_weakened_vs_reference_refused")
            contradictions.append(f"size_cap_widened_vs_reference:{eff_cap}>{ref_pol['size_cap']}")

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

    # 1. Declared purpose & scope.
    purpose_id = "missing"
    purpose_digest: str | None = None
    in_scope_domains: set[str] = set()
    out_of_scope_domains: list[str] = []
    if purpose is None:
        missing_gate_count += 1
        reasons.append("missing_purpose_scope")
    else:
        p_norm, p_unsealed, p_forged = _validate_purpose(purpose, "purpose")
        purpose_id = p_norm["purpose_id"]
        purpose_digest = p_norm["purpose_digest"]
        if p_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_purpose_record")
        if p_forged:
            refusals.append("forged_purpose_seal_refused")
            contradictions.append("forged_purpose_seal")
        if eff_rid is not None and p_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_purpose")
        _check_freshness(p_norm["recorded_at_utc"], "purpose.recorded_at_utc")
        if _is_degenerate_digest(p_norm["purpose_digest"]):
            refusals.append("degenerate_purpose_digest_refused")
            contradictions.append("degenerate_purpose_digest")
        expected_p_dig = compute_purpose_digest(
            p_norm["purpose_text"], p_norm["in_scope_domains"], p_norm["out_of_scope_domains"]
        )
        if p_norm["purpose_digest"] != expected_p_dig:
            refusals.append("purpose_digest_mismatch_refused")
            contradictions.append("purpose_digest_mismatch")
        in_scope_domains = {_norm_key(d) for d in p_norm["in_scope_domains"] if d.strip()}
        out_of_scope_domains = [_norm_key(d) for d in p_norm["out_of_scope_domains"] if d.strip()]
        domain_vocab = list(p_norm["in_scope_domains"]) + list(p_norm["out_of_scope_domains"])
        p_secret_hits = scan_secret_shapes(p_norm["purpose_text"])
        if p_secret_hits:
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_purpose:{','.join(p_secret_hits)}")
        p_pol_res = analyze_closed_polarity(p_norm["purpose_text"], role="generic", extra_allowed_terms=domain_vocab)
        p_pol = p_pol_res.polarity
        if p_pol == "degenerate":
            reasons.append("degenerate_purpose_text")
            contradictions.append("degenerate_purpose_text")
        elif p_pol == "negated":
            refusals.append("negated_purpose_scope_refused")
            contradictions.append("negated_purpose_text")
        elif p_pol == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_purpose_polarity")
            caveats.append(f"purpose_polarity_shape:{p_pol_res.shape}")
        if not in_scope_domains:
            missing_gate_count += 1
            reasons.append("empty_in_scope_domains")
        overlap = sorted(in_scope_domains & set(out_of_scope_domains))
        if overlap:
            refusals.append("contradictory_scope_domains_refused")
            contradictions.append(f"domain_in_and_out_of_scope:{','.join(overlap)}")
        _check_enum_inventory(p_norm["declared_source_kinds"], SOURCE_KINDS, "source_kind", owner="purpose")
        _check_enum_inventory(p_norm["declared_decision_classes"], DECISION_CLASSES, "decision_class", owner="purpose")
        _check_enum_inventory(p_norm["declared_skip_reasons"], SKIP_REASON_CLASSES, "skip_reason", owner="purpose")
        _check_enum_inventory(p_norm["declared_conflict_classes"], CONFLICT_CLASSES, "conflict_class", owner="purpose")

    # 2. Declared inventory & reference inventory.
    inventory_id = "missing"
    expected_source_ids: set[str] = set()
    expected_existing_page_ids: set[str] = set()
    expected_skipped_ids: set[str] = set()
    expected_flagged_ids: set[str] = set()
    expected_truncated_ids: set[str] = set()
    expected_derived_page_ids: set[str] = set()
    expected_derived_claim_ids: set[str] = set()
    declared_total_sources = 0
    declared_expected_skipped = 0
    declared_expected_flagged = 0
    declared_expected_truncated = 0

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

        declared_total_sources = inv_norm["declared_total_sources"]
        declared_expected_skipped = inv_norm["declared_expected_skipped"]
        declared_expected_flagged = inv_norm["declared_expected_flagged"]
        declared_expected_truncated = inv_norm["declared_expected_truncated"]

        for field_name, items in (
            ("expected_source_ids", inv_norm["expected_source_ids"]),
            ("expected_skipped_source_ids", inv_norm["expected_skipped_source_ids"]),
            ("expected_flagged_source_ids", inv_norm["expected_flagged_source_ids"]),
            ("expected_truncated_source_ids", inv_norm["expected_truncated_source_ids"]),
        ):
            seen: set[str] = set()
            for x in items:
                if x in seen:
                    refusals.append("duplicate_expected_id_refused")
                    contradictions.append(f"duplicate_{field_name}:{x}")
                seen.add(x)

        expected_source_ids = set(inv_norm["expected_source_ids"])
        expected_existing_page_ids = set(inv_norm["expected_existing_page_ids"])
        expected_skipped_ids = set(inv_norm["expected_skipped_source_ids"])
        expected_flagged_ids = set(inv_norm["expected_flagged_source_ids"])
        expected_truncated_ids = set(inv_norm["expected_truncated_source_ids"])
        expected_derived_page_ids = set(inv_norm["expected_derived_page_ids"])
        expected_derived_claim_ids = set(inv_norm["expected_derived_claim_ids"])

        if inv_norm["inventory_label"]:
            if _IDENTIFIER_RE.search(inv_norm["inventory_label"]) or scan_secret_shapes(inv_norm["inventory_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:inventory.inventory_label")
            if not expected_source_ids:
                reasons.append("label_only_inventory_unverified")
                contradictions.append("inventory_label_without_members")
            elif _is_whole_scope(inv_norm["inventory_label"]):
                is_whole_claim = True

        if len(expected_source_ids) != declared_total_sources:
            refusals.append("subset_presented_whole_refused" if is_whole_claim else "denominator_mismatch_refused")
            contradictions.append(f"declared_total_sources_mismatch:{declared_total_sources}!={len(expected_source_ids)}")
        if len(expected_skipped_ids) != declared_expected_skipped:
            reasons.append("skipped_inventory_mismatch")
            caveats.append(f"declared_expected_skipped_mismatch:{declared_expected_skipped}!={len(expected_skipped_ids)}")
        if len(expected_flagged_ids) != declared_expected_flagged:
            reasons.append("conflict_inventory_mismatch")
            caveats.append(f"declared_expected_flagged_mismatch:{declared_expected_flagged}!={len(expected_flagged_ids)}")
        if len(expected_truncated_ids) != declared_expected_truncated:
            reasons.append("truncation_inventory_mismatch")
            caveats.append(f"declared_expected_truncated_mismatch:{declared_expected_truncated}!={len(expected_truncated_ids)}")

        _check_enum_inventory(inv_norm["declared_source_kinds"], SOURCE_KINDS, "source_kind", owner="inventory")
        _check_enum_inventory(inv_norm["declared_decision_classes"], DECISION_CLASSES, "decision_class", owner="inventory")
        _check_enum_inventory(inv_norm["declared_skip_reasons"], SKIP_REASON_CLASSES, "skip_reason", owner="inventory")
        _check_enum_inventory(inv_norm["declared_conflict_classes"], CONFLICT_CLASSES, "conflict_class", owner="inventory")

    if reference_inventory is not None:
        ref_norm, ref_unsealed, ref_forged = _validate_inventory(reference_inventory, "reference_inventory")
        if ref_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_reference_inventory")
        if ref_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        dropped_src = sorted(set(ref_norm["expected_source_ids"]) - expected_source_ids)
        if dropped_src:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_sources:{','.join(dropped_src)}")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append(f"whole_scope_on_shrunk_inventory:{len(expected_source_ids)}<{len(set(ref_norm['expected_source_ids']))}")
        elif is_whole_claim and (
            declared_total_sources < len(set(ref_norm["expected_source_ids"]))
            or len(expected_source_ids) < len(set(ref_norm["expected_source_ids"]))
        ):
            refusals.append("subset_presented_whole_refused")
            contradictions.append(f"whole_scope_on_subset_declared_total:{declared_total_sources}<{len(set(ref_norm['expected_source_ids']))}")
        dropped_flag = sorted(set(ref_norm["expected_flagged_source_ids"]) - expected_flagged_ids)
        if dropped_flag:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_flagged:{','.join(dropped_flag)}")
        dropped_trunc = sorted(set(ref_norm["expected_truncated_source_ids"]) - expected_truncated_ids)
        if dropped_trunc:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_truncated:{','.join(dropped_trunc)}")
    elif is_whole_claim:
        refusals.append("unverified_whole_scope_claim_refused")
        contradictions.append("unverified_whole_scope_without_reference_inventory")
    elif inventory is not None and expected_source_ids:
        caveats.append("unverified_declared_inventory:no_reference_inventory")

    # 3. Existing target pages (for update prior_digest & flag conflict protection).
    existing_page_map: dict[str, dict[str, Any]] = {}
    for tp, tp_unsealed, tp_forged in sorted(
        (_validate_target_page(p, i) for i, p in enumerate(existing_pages or ())),
        key=lambda t: t[0]["page_id"],
    ):
        tpid = tp["page_id"]
        if tp_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_target_page_record")
        if tp_forged:
            refusals.append("forged_target_page_seal_refused")
            contradictions.append(f"forged_target_page_seal:{tpid}")
        if eff_rid is not None and tp["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_target_page:{tpid}")
        tp_state_norm = _norm_key(tp["page_state"])
        if tp_state_norm not in TARGET_PAGE_STATES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_page_state_refused")
            contradictions.append(f"unknown_target_page_state:{tpid}:{tp_state_norm}")
        tp["page_state"] = tp_state_norm
        if _is_degenerate_digest(tp["content_digest"]):
            refusals.append("degenerate_content_digest_refused")
            contradictions.append(f"degenerate_target_page_digest:{tpid}")
        if tpid in existing_page_map:
            refusals.append("duplicate_target_page_refused")
            contradictions.append(f"duplicate_target_page:{tpid}")
            continue
        existing_page_map[tpid] = tp

    # 4. Sources validation, deduplication, shape & truncation detection.
    raw_sources_seq = [] if sources is None else list(sources)
    if sources is None:
        missing_gate_count += 1
        reasons.append("missing_sources")
    elif len(raw_sources_seq) > eff_policy["max_sources"]:
        raise IngestScopeGateFailure("bound_error", f"sources exceeds max_sources={eff_policy['max_sources']}")

    source_map: dict[str, dict[str, Any]] = {}
    source_shapes: dict[str, dict[str, Any]] = {}
    source_sem_seen: dict[str, str] = {}
    derived_truncated_by_source: dict[str, bool] = {}
    duplicate_source_count = 0
    ghost_source_count = 0
    undeclared_shape_count = 0

    parsed_sources = sorted((_validate_source(s, i) for i, s in enumerate(raw_sources_seq)), key=lambda t: t[0]["source_id"])
    for src, s_unsealed, s_forged in parsed_sources:
        sid = src["source_id"]
        if s_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_source_record")
        if s_forged:
            refusals.append("forged_source_seal_refused")
            contradictions.append(f"forged_source_seal:{sid}")
        if eff_rid is not None and src["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_source:{sid}")
        _check_freshness(src["ingested_at_utc"], f"source.{sid}.ingested_at_utc")
        s_kind_norm = _norm_key(src["source_kind"])
        if s_kind_norm not in SOURCE_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_source_kind_refused")
            contradictions.append(f"unknown_source_kind:{sid}:{s_kind_norm}")
        src["source_kind"] = s_kind_norm
        if _is_degenerate_digest(src["content_digest"]):
            refusals.append("degenerate_content_digest_refused")
            contradictions.append(f"degenerate_source_digest:{sid}")
        if src["content_digest"] != compute_content_digest(src["content"]):
            refusals.append("source_digest_mismatch_refused")
            contradictions.append(f"source_digest_mismatch:{sid}")
        if src["declared_label"] is not None:
            if scan_secret_shapes(src["declared_label"]):
                refusals.append("secret_shaped_content_refused")
                refusals.append("identifier_label_refused")
                contradictions.append(f"secret_shaped_label_redacted:source:{sid}")
            elif _IDENTIFIER_RE.search(src["declared_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append(f"identifier_label_redacted:source:{sid}")
        if sid in source_map:
            duplicate_source_count += 1
            refusals.append("duplicate_source_refused")
            contradictions.append(f"duplicate_source_id:{sid}")
            continue
        sem_key = semantic_text_key(src["content"]) or src["content_digest"]
        if sem_key in source_sem_seen:
            duplicate_source_count += 1
            refusals.append("duplicate_semantic_source_refused")
            contradictions.append(f"duplicate_semantic_source:{sid}:{source_sem_seen[sem_key]}")
            continue
        source_sem_seen[sem_key] = sid
        if not src["expected_present"] or (expected_source_ids and sid not in expected_source_ids):
            ghost_source_count += 1
            reasons.append("ghost_source_unresolved")
            caveats.append(f"ghost_source:{sid}")
        if src["size_cap"] > eff_cap:
            refusals.append("source_size_cap_exceeds_policy_refused")
            contradictions.append(f"source_size_cap_exceeds_policy:{sid}:{src['size_cap']}>{eff_cap}")

        kr = src["kept_range"]
        orig_sz = src["original_size"]
        src_cap = src["size_cap"]
        range_truncated = False
        if kr is not None:
            k_start, k_end = kr
            if k_end > orig_sz:
                refusals.append("invalid_truncation_range_refused")
                contradictions.append(f"kept_range_exceeds_original_size:{sid}:{k_end}>{orig_sz}")
            if (k_end - k_start) > src_cap:
                refusals.append("invalid_truncation_range_refused")
                contradictions.append(f"kept_range_exceeds_size_cap:{sid}:{k_end - k_start}>{src_cap}")
            if (k_end - k_start) < orig_sz:
                range_truncated = True
        scan = scan_source_shapes(src["content"], out_of_scope_domains)
        source_shapes[sid] = scan
        derived_trunc = bool(
            src["truncated"]
            or orig_sz > src_cap
            or orig_sz > eff_cap
            or range_truncated
            or scan["truncation_cue"]
        )
        if derived_trunc:
            if not src["truncated"]:
                refusals.append("missing_truncation_flag_refused")
                contradictions.append(f"capped_source_missing_truncated_flag:{sid}:orig={orig_sz}:cap={min(src_cap, eff_cap)}")
            if kr is None:
                missing_gate_count += 1
                reasons.append("missing_truncation_kept_range")
                caveats.append(f"truncated_source_missing_kept_range:{sid}")
        derived_truncated_by_source[sid] = derived_trunc
        source_map[sid] = src

    if len(source_map) == 0:
        missing_gate_count += 1
        reasons.append("empty_source_set_unknown")
    elif inventory is not None and declared_total_sources == 0:
        refusals.append("subset_presented_whole_refused" if is_whole_claim else "denominator_mismatch_refused")
        contradictions.append(f"zero_declared_total_sources_with_present_sources:{len(source_map)}")

    if expected_source_ids:
        miss_s = sorted(expected_source_ids - set(source_map.keys()))
        if miss_s:
            reasons.append("source_inventory_mismatch")
            caveats.append(f"missing_sources:{','.join(miss_s)}")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append(f"subset_presented_whole_missing:{','.join(miss_s)}")

    # 5. Decisions validation & binding to sources.
    raw_decisions_seq = [] if decisions is None else list(decisions)
    if decisions is None:
        missing_gate_count += 1
        reasons.append("missing_decisions")

    decision_by_source: dict[str, dict[str, Any]] = {}
    duplicate_decision_count = 0
    ghost_decision_count = 0
    parsed_decisions = sorted((_validate_decision(d, i) for i, d in enumerate(raw_decisions_seq)), key=lambda t: t[0]["decision_id"])
    for dec, d_unsealed, d_forged in parsed_decisions:
        did = dec["decision_id"]
        sid = dec["source_id"]
        if d_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_decision_record")
        if d_forged:
            refusals.append("forged_decision_seal_refused")
            contradictions.append(f"forged_decision_seal:{did}")
        if eff_rid is not None and dec["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_decision:{did}")
        _check_freshness(dec["recorded_at_utc"], f"decision.{did}.recorded_at_utc")
        d_norm = _norm_key(dec["decision"])
        dec["decision"] = d_norm
        if dec["reason_class"] is not None:
            dec["reason_class"] = _norm_key(dec["reason_class"])
        if dec["conflict_class"] is not None:
            dec["conflict_class"] = _norm_key(dec["conflict_class"])
        if dec["target_new_state"] is not None:
            dec["target_new_state"] = _norm_key(dec["target_new_state"])
        if d_norm not in DECISION_CLASSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_decision_class_refused")
            contradictions.append(f"unknown_decision_class:{did}:{d_norm}")
        if _is_degenerate_digest(dec["purpose_digest"]):
            refusals.append("degenerate_purpose_digest_refused")
            contradictions.append(f"degenerate_decision_purpose_digest:{did}")
        elif purpose_digest is not None and (dec["purpose_id"] != purpose_id or dec["purpose_digest"] != purpose_digest):
            refusals.append("decision_purpose_digest_mismatch_refused")
            contradictions.append(f"decision_purpose_mismatch:{did}:{sid}")
        if sid not in source_map:
            ghost_decision_count += 1
            reasons.append("ghost_decision_unresolved")
            caveats.append(f"ghost_decision:{did}:{sid}")
            continue
        if sid in decision_by_source:
            duplicate_decision_count += 1
            refusals.append("duplicate_decision_refused")
            contradictions.append(f"duplicate_decision_for_source:{sid}")
            continue
        decision_by_source[sid] = dec

    # 6. Per-source audit reconciliation.
    decision_counts: dict[str, int] = {c: 0 for c in DECISION_CLASSES}
    skipped_sources: list[dict[str, str]] = []
    flagged_sources: list[dict[str, str]] = []
    truncated_sources: list[dict[str, Any]] = []
    source_audits: list[dict[str, Any]] = []
    undecided_source_count = 0
    conflict_overwrite_count = 0
    update_missing_prior_digest_count = 0
    off_domain_accepted_count = 0

    for sid, src in sorted(source_map.items()):
        dec = decision_by_source.get(sid)
        scan = source_shapes[sid]
        is_trunc = derived_truncated_by_source[sid]
        secret_hits = scan["secret_hits"]
        is_unknown_enc = bool(scan["unknown_encoding"])
        is_degenerate_src = _is_degenerate_text(src["content"])
        dom_norm = _norm_key(src["domain_tag"])
        is_out_of_domain_tag = dom_norm in out_of_scope_domains or (
            bool(in_scope_domains) and dom_norm not in in_scope_domains
        )
        is_off_domain = is_out_of_domain_tag or bool(scan["off_domain_hits"])
        has_conflict_cue = scan["conflict_cue"]
        findings: list[str] = []
        d_val: str | None = None
        reason_cls: str | None = None
        conflict_cls: str | None = None
        target_pid: str | None = None
        prior_dig: str | None = None
        s_status = "undecided"

        if secret_hits:
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_source:{sid}:{','.join(secret_hits)}")
            findings.append(f"secret_held:{','.join(secret_hits)}")
        if is_unknown_enc:
            reasons.append("encoded_or_obfuscated_source_unknown")
            caveats.append(f"unknown_encoding_source:{sid}")
            findings.append("unknown_encoding")

        if is_trunc:
            truncated_sources.append(
                {
                    "source_id": sid,
                    "original_size": src["original_size"],
                    "size_cap": src["size_cap"],
                    "kept_range": src["kept_range"],
                    "truncated": True,
                }
            )
            findings.append("truncated_source")

        if src["declared_label"] is not None:
            sl = _norm_key(src["declared_label"])
            if sl in FAVOURABLE_LABELS and (is_trunc or is_off_domain or has_conflict_cue or secret_hits or is_degenerate_src or is_unknown_enc):
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"source_label_{sl}_contradicts_shape:{sid}")

        if dec is None:
            undecided_source_count += 1
            reasons.append("undecided_source")
            findings.append("missing_decision")
            s_status = "held_secret_shaped" if secret_hits else ("unverified_degenerate" if is_degenerate_src else "undecided_missing_record")
        else:
            d_val = dec["decision"]
            reason_cls = dec["reason_class"]
            conflict_cls = dec["conflict_class"]
            target_pid = dec["target_page_id"]
            prior_dig = dec["prior_digest"]

            # Secret-shaped content inside rationale is refused and never echoed.
            r_secret_hits = scan_secret_shapes(dec["rationale_text"])
            if r_secret_hits:
                refusals.append("secret_shaped_content_refused")
                contradictions.append(f"secret_shaped_rationale:{sid}:{','.join(r_secret_hits)}")

            # Degenerate source content is unverified unless explicitly skipped as empty_or_degenerate.
            if is_degenerate_src and not (d_val == "skip" and reason_cls == "empty_or_degenerate"):
                reasons.append("degenerate_source_content")
                caveats.append(f"degenerate_source_content:{sid}")
                findings.append("degenerate_content")

            # Timestamp chain: source.ingested_at <= decision.recorded_at.
            if parse_iso_utc(dec["recorded_at_utc"], f"decision.{dec['decision_id']}.recorded_at_utc") < parse_iso_utc(
                src["ingested_at_utc"], f"source.{sid}.ingested_at_utc"
            ):
                refusals.append("out_of_order_lifecycle_timestamp_refused")
                contradictions.append(f"decision_before_source:{sid}:{dec['decision_id']}")

            # Closed-set rationale polarity / antonym / degenerate check.
            domain_vocab = list(in_scope_domains) + list(out_of_scope_domains)
            r_pol_res = analyze_closed_polarity(dec["rationale_text"], role="generic", extra_allowed_terms=domain_vocab)
            r_pol = r_pol_res.polarity
            if r_pol == "degenerate":
                refusals.append("degenerate_decision_rationale_refused")
                contradictions.append(f"degenerate_rationale:{sid}:{dec['decision_id']}")
            elif r_pol == "ambiguous":
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_decision_polarity")
                caveats.append(f"decision_polarity_shape:{sid}:{r_pol_res.shape}")
            elif d_val in ("create", "update") and r_pol == "negated":
                refusals.append("negated_scope_authorization_refused")
                contradictions.append(f"negated_rationale_authorizes_{d_val}:{sid}")
            elif d_val in DECISION_CLASSES and _has_antonym_conflict(d_val, dec["rationale_text"]):
                refusals.append("decision_rationale_antonym_refused")
                contradictions.append(f"antonym_rationale_for_{d_val}:{sid}")

            if d_val in DECISION_CLASSES:
                decision_counts[d_val] += 1

            if d_val == "skip":
                if reason_cls is None or reason_cls not in SKIP_REASON_CLASSES:
                    out_of_inventory_count += 1
                    refusals.append("out_of_inventory_skip_reason_refused")
                    contradictions.append(f"invalid_skip_reason:{sid}:{reason_cls}")
                skipped_sources.append({"source_id": sid, "reason_class": reason_cls or "missing"})
                s_status = "held_secret_shaped" if secret_hits else "skipped_named"
                findings.append(f"skipped:{reason_cls or 'missing'}")
            elif d_val == "create":
                if is_off_domain:
                    off_domain_accepted_count += 1
                    refusals.append("off_domain_create_refused")
                    contradictions.append(f"off_domain_source_created:{sid}:{dom_norm}")
                if has_conflict_cue:
                    conflict_overwrite_count += 1
                    refusals.append("conflict_overwrite_refused")
                    contradictions.append(f"conflicting_source_created_not_flagged:{sid}")
                if target_pid is not None and target_pid in existing_page_map:
                    conflict_overwrite_count += 1
                    refusals.append("conflict_overwrite_refused")
                    contradictions.append(f"create_targets_existing_page:{sid}:{target_pid}")
                if src["declared_label"] is not None and _norm_key(src["declared_label"]) in COMPLETENESS_LABELS and is_trunc:
                    refusals.append("completeness_on_truncated_lineage_refused")
                    contradictions.append(f"completeness_claimed_on_truncated_source:{sid}")
                s_status = "held_secret_shaped" if secret_hits else ("unverified_degenerate" if is_degenerate_src else ("unverified_unknown_encoding" if is_unknown_enc else ("created_truncated" if is_trunc else "created_verified")))
            elif d_val == "update":
                if is_off_domain:
                    off_domain_accepted_count += 1
                    refusals.append("off_domain_update_refused")
                    contradictions.append(f"off_domain_source_updated:{sid}:{dom_norm}")
                if prior_dig is None or _is_degenerate_digest(prior_dig):
                    update_missing_prior_digest_count += 1
                    refusals.append("update_missing_or_mismatched_prior_digest_refused")
                    contradictions.append(f"update_missing_or_degenerate_prior_digest:{sid}")
                if target_pid is None or target_pid not in existing_page_map:
                    update_missing_prior_digest_count += 1
                    reasons.append("update_target_page_missing")
                    caveats.append(f"update_target_missing:{sid}:{target_pid}")
                else:
                    tp = existing_page_map[target_pid]
                    if prior_dig is not None and prior_dig != tp["content_digest"]:
                        update_missing_prior_digest_count += 1
                        refusals.append("update_missing_or_mismatched_prior_digest_refused")
                        contradictions.append(f"update_prior_digest_mismatch:{sid}:{target_pid}")
                    if has_conflict_cue and tp["reviewed"]:
                        conflict_overwrite_count += 1
                        refusals.append("conflict_overwrite_refused")
                        contradictions.append(f"conflict_overwrites_reviewed_page:{sid}:{target_pid}")
                s_status = "held_secret_shaped" if secret_hits else ("unverified_degenerate" if is_degenerate_src else ("unverified_unknown_encoding" if is_unknown_enc else ("updated_truncated" if is_trunc else "updated_verified")))
            elif d_val == "flag":
                if conflict_cls is None or conflict_cls not in CONFLICT_CLASSES:
                    out_of_inventory_count += 1
                    refusals.append("out_of_inventory_conflict_class_refused")
                    contradictions.append(f"invalid_conflict_class:{sid}:{conflict_cls}")
                if dec["target_new_state"] not in ("contradicted", "flagged"):
                    conflict_overwrite_count += 1
                    refusals.append("flag_missing_contradicted_state_refused")
                    contradictions.append(f"flag_target_state_not_contradicted_or_flagged:{sid}:{dec['target_new_state']}")
                flagged_sources.append(
                    {
                        "source_id": sid,
                        "conflict_class": conflict_cls or "missing",
                        "target_page_id": target_pid or "missing",
                        "target_new_state": dec["target_new_state"] or "missing",
                    }
                )
                s_status = "held_secret_shaped" if secret_hits else "flagged_conflict"
                findings.append(f"flagged:{conflict_cls or 'missing'}")

            # Check undeclared domain tag when purpose declared in/out domains.
            if (
                purpose is not None
                and in_scope_domains
                and dom_norm not in in_scope_domains
                and dom_norm not in out_of_scope_domains
            ):
                undeclared_shape_count += 1
                reasons.append("undeclared_domain_tag")
                caveats.append(f"undeclared_domain_tag:{sid}:{dom_norm}")

        source_audits.append(
            {
                "source_id": sid,
                "source_kind": src["source_kind"],
                "domain_tag": src["domain_tag"],
                "decision": d_val,
                "reason_class": reason_cls,
                "conflict_class": conflict_cls,
                "target_page_id": target_pid,
                "prior_digest": prior_dig,
                "original_size": src["original_size"],
                "size_cap": src["size_cap"],
                "kept_range": src["kept_range"],
                "truncated": is_trunc,
                "off_domain": is_off_domain,
                "conflict_cue": has_conflict_cue,
                "detected_shapes": scan["shapes"],
                "status": s_status,
                "findings": sorted(set(findings)),
                "absence_claimable": False,
            }
        )

    # 7. Derived pages & claims: truncation inheritance + ghost/duplicate/order checks.
    derived_page_audits: list[dict[str, Any]] = []
    derived_page_map: dict[str, dict[str, Any]] = {}
    truncated_page_ids: list[str] = []
    ghost_derived_page_count = 0
    truncation_dropped_count = 0

    for dp, dp_unsealed, dp_forged in sorted(
        (_validate_derived_page(p, i) for i, p in enumerate(derived_pages or ())),
        key=lambda t: t[0]["page_id"],
    ):
        pid = dp["page_id"]
        if dp_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_derived_page_record")
        if dp_forged:
            refusals.append("forged_derived_page_seal_refused")
            contradictions.append(f"forged_derived_page_seal:{pid}")
        if eff_rid is not None and dp["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_derived_page:{pid}")
        _check_freshness(dp["recorded_at_utc"], f"derived_page.{pid}.recorded_at_utc")
        if dp["content_digest"] != compute_content_digest(dp["content"]):
            refusals.append("derived_page_digest_mismatch_refused")
            contradictions.append(f"derived_page_digest_mismatch:{pid}")
        if _is_degenerate_digest(dp["content_digest"]):
            refusals.append("degenerate_content_digest_refused")
            contradictions.append(f"degenerate_derived_page_digest:{pid}")
        if pid in derived_page_map:
            refusals.append("duplicate_derived_page_refused")
            contradictions.append(f"duplicate_derived_page:{pid}")
            continue
        derived_page_map[pid] = dp
        dp_dom = _norm_key(dp["domain_tag"])
        if dp_dom in out_of_scope_domains or (bool(in_scope_domains) and dp_dom not in in_scope_domains):
            off_domain_accepted_count += 1
            refusals.append("off_domain_create_refused")
            contradictions.append(f"off_domain_derived_page:{pid}:{dp_dom}")
        if dp["page_state"] not in TARGET_PAGE_STATES:
            dp_state_norm = _norm_key(dp["page_state"])
            if dp_state_norm not in TARGET_PAGE_STATES:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_page_state_refused")
                contradictions.append(f"unknown_derived_page_state:{pid}:{dp_state_norm}")
            dp["page_state"] = dp_state_norm
        dp_secret_hits = scan_secret_shapes(dp["content"])
        if dp_secret_hits:
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_derived_page:{pid}:{','.join(dp_secret_hits)}")
        is_ghost_dp = not dp["expected_present"] or (expected_derived_page_ids and pid not in expected_derived_page_ids)
        if is_ghost_dp:
            ghost_derived_page_count += 1
            reasons.append("ghost_derived_page_unresolved")
            caveats.append(f"ghost_derived_page:{pid}")
        missing_src_refs = sorted(sid for sid in dp["source_ids"] if sid not in source_map)
        if not dp["source_ids"] or missing_src_refs:
            ghost_derived_page_count += 1
            reasons.append("derived_page_missing_source_lineage")
            caveats.append(f"derived_page_unknown_sources:{pid}:{','.join(missing_src_refs) or 'empty'}")
        # Prevent skipped source from producing a derived page!
        for sid in dp["source_ids"]:
            dec = decision_by_source.get(sid)
            if dec is not None and dec["decision"] == "skip":
                refusals.append("skipped_source_materialized_refused")
                contradictions.append(f"skipped_source_became_page:{sid}:{pid}")
            if dec is not None and dec["decision"] == "flag" and dp["page_state"] not in ("contradicted", "flagged"):
                conflict_overwrite_count += 1
                refusals.append("conflict_overwrite_refused")
                contradictions.append(f"flagged_source_merged_clean_page:{sid}:{pid}")
            if dec is not None and parse_iso_utc(dp["recorded_at_utc"], f"derived_page.{pid}.ts") < parse_iso_utc(
                dec["recorded_at_utc"], f"decision.{dec['decision_id']}.ts"
            ):
                refusals.append("out_of_order_lifecycle_timestamp_refused")
                contradictions.append(f"derived_page_before_decision:{pid}:{dec['decision_id']}")
        inh_trunc_sids = sorted(sid for sid in dp["source_ids"] if derived_truncated_by_source.get(sid, False))
        dp_is_trunc = bool(inh_trunc_sids) or dp["truncated"]
        if inh_trunc_sids:
            if not dp["truncated"] or not (set(inh_trunc_sids) <= set(dp["truncated_source_ids"])):
                truncation_dropped_count += 1
                refusals.append("truncation_dropped_refused")
                contradictions.append(f"derived_page_dropped_truncation:{pid}:{','.join(inh_trunc_sids)}")
        if dp_is_trunc:
            truncated_page_ids.append(pid)
        if dp["declared_label"] is not None:
            if scan_secret_shapes(dp["declared_label"]):
                refusals.append("secret_shaped_content_refused")
                refusals.append("identifier_label_refused")
                contradictions.append(f"secret_shaped_label_redacted:derived_page:{pid}")
            elif _IDENTIFIER_RE.search(dp["declared_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append(f"identifier_label_redacted:derived_page:{pid}")
            else:
                pl = _norm_key(dp["declared_label"])
                if pl in COMPLETENESS_LABELS and dp_is_trunc:
                    refusals.append("completeness_on_truncated_lineage_refused")
                    contradictions.append(f"completeness_claimed_on_truncated_page:{pid}")
        derived_page_audits.append(
            {
                "page_id": pid,
                "page_state": dp["page_state"],
                "source_ids": list(dp["source_ids"]),
                "truncated": dp_is_trunc,
                "truncated_source_ids": inh_trunc_sids,
                "truncation_inherited": bool(inh_trunc_sids),
                "absence_claimable": False,
            }
        )

    derived_claim_audits: list[dict[str, Any]] = []
    derived_claim_seen: set[str] = set()
    truncated_claim_ids: list[str] = []
    ghost_derived_claim_count = 0

    for cl, cl_unsealed, cl_forged in sorted(
        (_validate_derived_claim(c, i) for i, c in enumerate(derived_claims or ())),
        key=lambda t: t[0]["claim_id"],
    ):
        cid = cl["claim_id"]
        if cl_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_derived_claim_record")
        if cl_forged:
            refusals.append("forged_derived_claim_seal_refused")
            contradictions.append(f"forged_derived_claim_seal:{cid}")
        if eff_rid is not None and cl["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_derived_claim:{cid}")
        _check_freshness(cl["recorded_at_utc"], f"derived_claim.{cid}.recorded_at_utc")
        if cl["claim_digest"] != compute_content_digest(cl["claim_text"]):
            refusals.append("derived_claim_digest_mismatch_refused")
            contradictions.append(f"derived_claim_digest_mismatch:{cid}")
        if _is_degenerate_digest(cl["claim_digest"]):
            refusals.append("degenerate_content_digest_refused")
            contradictions.append(f"degenerate_derived_claim_digest:{cid}")
        if cid in derived_claim_seen:
            refusals.append("duplicate_derived_claim_refused")
            contradictions.append(f"duplicate_derived_claim:{cid}")
            continue
        derived_claim_seen.add(cid)
        is_ghost_cl = not cl["expected_present"] or (expected_derived_claim_ids and cid not in expected_derived_claim_ids)
        if is_ghost_cl:
            ghost_derived_claim_count += 1
            reasons.append("ghost_derived_claim_unresolved")
            caveats.append(f"ghost_derived_claim:{cid}")
        cl_secret_hits = scan_secret_shapes(cl["claim_text"])
        if cl_secret_hits:
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped_derived_claim:{cid}:{','.join(cl_secret_hits)}")
        dp_ref = derived_page_map.get(cl["page_id"])
        page_in_derived = dp_ref is not None
        lineage_bound = True
        if dp_ref is None:
            ghost_derived_claim_count += 1
            lineage_bound = False
            reasons.append("derived_claim_page_not_in_derived_inventory")
            caveats.append(f"derived_claim_missing_derived_page:{cid}:{cl['page_id']}")
            if cl["page_id"] in existing_page_map:
                refusals.append("derived_claim_lineage_mismatch_refused")
                contradictions.append(f"derived_claim_on_non_derived_page:{cid}:{cl['page_id']}")
        if not cl["source_ids"]:
            missing_gate_count += 1
            ghost_derived_claim_count += 1
            lineage_bound = False
            reasons.append("derived_claim_empty_source_lineage")
            caveats.append(f"derived_claim_empty_sources:{cid}")
        else:
            missing_cl_srcs = sorted(sid for sid in cl["source_ids"] if sid not in source_map)
            if missing_cl_srcs:
                ghost_derived_claim_count += 1
                lineage_bound = False
                reasons.append("derived_claim_unknown_source")
                caveats.append(f"derived_claim_unknown_sources:{cid}:{','.join(missing_cl_srcs)}")
            if dp_ref is not None:
                outside_page_srcs = sorted(sid for sid in cl["source_ids"] if sid not in dp_ref["source_ids"])
                if outside_page_srcs:
                    lineage_bound = False
                    refusals.append("derived_claim_lineage_mismatch_refused")
                    contradictions.append(
                        f"derived_claim_source_not_in_page_lineage:{cid}:{cl['page_id']}:{','.join(outside_page_srcs)}"
                    )
        inh_set = {sid for sid in cl["source_ids"] if derived_truncated_by_source.get(sid, False)}
        if dp_ref is not None:
            inh_set |= {sid for sid in dp_ref["source_ids"] if derived_truncated_by_source.get(sid, False)}
            if dp_ref["truncated"]:
                inh_set |= set(dp_ref["truncated_source_ids"])
        inh_trunc_sids = sorted(inh_set)
        cl_is_trunc = bool(inh_trunc_sids) or cl["truncated"] or (dp_ref is not None and dp_ref["truncated"])
        if inh_trunc_sids or (dp_ref is not None and dp_ref["truncated"]):
            if not cl["truncated"] or (inh_trunc_sids and not (set(inh_trunc_sids) <= set(cl["truncated_source_ids"]))):
                truncation_dropped_count += 1
                refusals.append("truncation_dropped_refused")
                contradictions.append(f"derived_claim_dropped_truncation:{cid}:{','.join(inh_trunc_sids)}")
        if cl_is_trunc:
            truncated_claim_ids.append(cid)
        if cl["declared_label"] is not None:
            if scan_secret_shapes(cl["declared_label"]):
                refusals.append("secret_shaped_content_refused")
                refusals.append("identifier_label_refused")
                contradictions.append(f"secret_shaped_label_redacted:derived_claim:{cid}")
            elif _IDENTIFIER_RE.search(cl["declared_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append(f"identifier_label_redacted:derived_claim:{cid}")
            else:
                cll = _norm_key(cl["declared_label"])
                if cll in COMPLETENESS_LABELS and cl_is_trunc:
                    refusals.append("completeness_on_truncated_lineage_refused")
                    contradictions.append(f"completeness_claimed_on_truncated_claim:{cid}")
        derived_claim_audits.append(
            {
                "claim_id": cid,
                "page_id": cl["page_id"],
                "source_ids": list(cl["source_ids"]),
                "page_in_derived_inventory": page_in_derived,
                "lineage_bound": lineage_bound,
                "truncated": cl_is_trunc,
                "truncated_source_ids": inh_trunc_sids,
                "truncation_inherited": bool(inh_trunc_sids or (dp_ref is not None and dp_ref["truncated"])),
                "absence_claimable": False,
            }
        )

    # 8. Inventory reconciliation (observed vs expected, either direction => partial/unknown, named).
    observed_skipped_ids = {x["source_id"] for x in skipped_sources}
    observed_flagged_ids = {x["source_id"] for x in flagged_sources}
    observed_truncated_ids = {x["source_id"] for x in truncated_sources}

    if inventory is not None:
        if len(skipped_sources) != declared_expected_skipped or (expected_skipped_ids and observed_skipped_ids != expected_skipped_ids) or (not expected_skipped_ids and observed_skipped_ids):
            reasons.append("skipped_inventory_mismatch")
            caveats.append(f"skipped_observed_vs_expected:{len(skipped_sources)}!={declared_expected_skipped}")
        if len(flagged_sources) != declared_expected_flagged or (expected_flagged_ids and observed_flagged_ids != expected_flagged_ids) or (not expected_flagged_ids and observed_flagged_ids):
            reasons.append("conflict_inventory_mismatch")
            caveats.append(f"flagged_observed_vs_expected:{len(flagged_sources)}!={declared_expected_flagged}")
        if len(truncated_sources) != declared_expected_truncated or (expected_truncated_ids and observed_truncated_ids != expected_truncated_ids) or (not expected_truncated_ids and observed_truncated_ids):
            reasons.append("truncation_inventory_mismatch")
            caveats.append(f"truncated_observed_vs_expected:{len(truncated_sources)}!={declared_expected_truncated}")
        if expected_existing_page_ids and set(existing_page_map.keys()) != expected_existing_page_ids:
            reasons.append("existing_page_inventory_mismatch")
        if expected_derived_page_ids and set(derived_page_map.keys()) != expected_derived_page_ids:
            reasons.append("derived_page_inventory_mismatch")
        if expected_derived_claim_ids and derived_claim_seen != expected_derived_claim_ids:
            reasons.append("derived_claim_inventory_mismatch")

    # 9. Aggregate verdict & completeness-on-truncation guard.
    truncation_present = bool(truncated_sources or truncated_page_ids or truncated_claim_ids)
    if eff_label_norm in COMPLETENESS_LABELS and truncation_present:
        refusals.append("completeness_on_truncated_lineage_refused")
        contradictions.append("completeness_label_on_truncated_lineage")

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or surface is None
        or eff_node is None
        or as_of_dt is None
        or purpose is None
        or inventory is None
        or sources is None
        or decisions is None
    )
    has_unknown = (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or len(source_map) == 0
        or ambiguous_polarity_count > 0
        or undeclared_shape_count > 0
        or ghost_source_count > 0
        or ghost_decision_count > 0
        or ghost_derived_page_count > 0
        or ghost_derived_claim_count > 0
        or any(
            k in reasons
            for k in (
                "source_inventory_mismatch",
                "skipped_inventory_mismatch",
                "conflict_inventory_mismatch",
                "truncation_inventory_mismatch",
                "derived_page_inventory_mismatch",
                "derived_claim_inventory_mismatch",
                "existing_page_inventory_mismatch",
                "label_only_inventory_unverified",
                "update_target_page_missing",
                "degenerate_purpose_text",
                "degenerate_source_content",
                "encoded_or_obfuscated_source_unknown",
                "derived_claim_page_not_in_derived_inventory",
                "derived_claim_empty_source_lineage",
                "derived_claim_unknown_source",
            )
        )
    )
    has_partial = undecided_source_count > 0

    if refusals_sorted:
        verdict = "blocked_ingest_scope_violation"
        claim_blocked = True
        partial = True
        complete_eligible = False
    elif has_unknown:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        complete_eligible = False
    elif has_partial:
        verdict = "ingest_scope_partial"
        claim_blocked = True
        partial = True
        complete_eligible = False
    elif truncation_present:
        verdict = "ingest_scope_truncated_verified"
        claim_blocked = True
        partial = True
        complete_eligible = False
    elif flagged_sources:
        verdict = "ingest_scope_flagged_verified"
        claim_blocked = True
        partial = False
        complete_eligible = False
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="ingest_scope_gate",
            candidate_verdict="ingest_scope_complete_verified",
            records={
                "sources": sources,
                "derived_pages": derived_pages,
                "derived_claims": derived_claims,
            },
            as_of_utc=as_of_utc,
            declared_label=eff_label,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_incomplete",
            blocked_verdict="blocked_ingest_scope_violation",
        )
        verdict = _rbg_v
        if _rbg_red:
            eff_label = _rbg_lbl
            contradictions.append("identifier_label_redacted")
        if _rbg_v != "ingest_scope_complete_verified":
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
            verdict != "ingest_scope_complete_verified"
            or (eff_label_norm in COMPLETENESS_LABELS and (truncation_present or flagged_sources))
        )
        if label_bad:
            contradictions.append(f"favourable_label_{eff_label_norm}_contradicts_{verdict}")
            if "label_contradicts_shape_refused" not in refusals_sorted:
                refusals_sorted = sorted(set(refusals_sorted + ["label_contradicts_shape_refused"]))
                verdict = "blocked_ingest_scope_violation"
                claim_blocked = True
                partial = True
                complete_eligible = False

    denom = {
        "declared_total_sources": declared_total_sources,
        "raw_source_count": len(parsed_sources),
        "unique_source_count": len(source_map),
        "duplicate_source_count": duplicate_source_count,
        "ghost_source_count": ghost_source_count,
        "undecided_source_count": undecided_source_count,
        "skip_count": decision_counts["skip"],
        "create_count": decision_counts["create"],
        "update_count": decision_counts["update"],
        "flag_count": decision_counts["flag"],
        "declared_expected_skipped": declared_expected_skipped,
        "declared_expected_flagged": declared_expected_flagged,
        "declared_expected_truncated": declared_expected_truncated,
        "truncated_source_count": len(truncated_sources),
        "truncated_page_count": len(truncated_page_ids),
        "truncated_claim_count": len(truncated_claim_ids),
        "derived_page_count": len(derived_page_audits),
        "derived_claim_count": len(derived_claim_audits),
        "duplicate_decision_count": duplicate_decision_count,
        "ghost_decision_count": ghost_decision_count,
        "ghost_derived_page_count": ghost_derived_page_count,
        "ghost_derived_claim_count": ghost_derived_claim_count,
        "truncation_dropped_count": truncation_dropped_count,
        "conflict_overwrite_count": conflict_overwrite_count,
        "update_missing_prior_digest_count": update_missing_prior_digest_count,
        "off_domain_accepted_count": off_domain_accepted_count,
        "undeclared_shape_count": undeclared_shape_count,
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
        "purpose_id": purpose_id,
        "purpose_digest": purpose_digest,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "policy_defaulted": policy_defaulted,
        "size_cap": eff_cap,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "complete_eligible": complete_eligible,
        "truncation_present": truncation_present,
        "is_stale": is_stale,
        "source_kind_inventory": list(SOURCE_KINDS),
        "decision_class_inventory": list(DECISION_CLASSES),
        "skip_reason_inventory": list(SKIP_REASON_CLASSES),
        "conflict_class_inventory": list(CONFLICT_CLASSES),
        "decision_counts": decision_counts,
        "skipped_sources": skipped_sources,
        "flagged_sources": flagged_sources,
        "truncated_sources": truncated_sources,
        "truncated_page_ids": sorted(truncated_page_ids),
        "truncated_claim_ids": sorted(truncated_claim_ids),
        "source_audits": source_audits,
        "derived_page_audits": derived_page_audits,
        "derived_claim_audits": derived_claim_audits,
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


# ---------------------------------------------------------------------------
# Internal consistency, re-derivation, KG export & surface projections
# ---------------------------------------------------------------------------


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise IngestScopeGateFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise IngestScopeGateFailure("missing_report_fields", f"report missing key(s): {missing}")
    extra = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if extra:
        raise IngestScopeGateFailure("unknown_key", f"report has unknown key(s): {extra}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise IngestScopeGateFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")
    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVALUATION_SEAL_PREFIX) or seal != compute_evaluation_seal(report):
        raise IngestScopeGateFailure("forged_evaluation_seal", "evaluation_seal mismatch")
    if report["absence_claimable"] is not False:
        raise IngestScopeGateFailure("invariant_violation", "absence_claimable must be false")
    if report["offline_records_only"] is not True or report["live_probe_executed"] is not False:
        raise IngestScopeGateFailure("invariant_violation", "offline_records_only/live_probe_executed invariant violated")
    validate_policy(report["policy"])
    if compute_policy_hash(report["policy"]) != report["policy_hash"]:
        raise IngestScopeGateFailure("forged_policy_hash", "policy_hash mismatch")

    denom = report["denominator"]
    dc = report["decision_counts"]
    src_auds = report["source_audits"]
    dp_auds = report["derived_page_audits"]
    cl_auds = report["derived_claim_audits"]

    re_dc = {c: 0 for c in DECISION_CLASSES}
    re_trunc_s = 0
    re_undec = 0
    for sa in src_auds:
        if sa.get("absence_claimable") is not False:
            raise IngestScopeGateFailure("invariant_violation", "source_audit.absence_claimable must be false")
        if sa["decision"] in re_dc:
            re_dc[sa["decision"]] += 1
        elif sa["decision"] is None:
            re_undec += 1
        if sa["truncated"]:
            re_trunc_s += 1

    re_trunc_p = sorted(p["page_id"] for p in dp_auds if p["truncated"])
    re_trunc_c = sorted(c["claim_id"] for c in cl_auds if c["truncated"])

    if (
        dc != re_dc
        or denom["skip_count"] != re_dc["skip"]
        or denom["create_count"] != re_dc["create"]
        or denom["update_count"] != re_dc["update"]
        or denom["flag_count"] != re_dc["flag"]
        or denom["undecided_source_count"] != re_undec
        or denom["unique_source_count"] != len(src_auds)
        or denom["unique_source_count"] + denom["duplicate_source_count"] != denom["raw_source_count"]
        or denom["truncated_source_count"] != re_trunc_s
        or denom["truncated_source_count"] != len(report["truncated_sources"])
        or denom["truncated_page_count"] != len(re_trunc_p)
        or sorted(report["truncated_page_ids"]) != re_trunc_p
        or denom["truncated_claim_count"] != len(re_trunc_c)
        or sorted(report["truncated_claim_ids"]) != re_trunc_c
        or denom["derived_page_count"] != len(dp_auds)
        or denom["derived_claim_count"] != len(cl_auds)
        or len(report["skipped_sources"]) != re_dc["skip"]
        or len(report["flagged_sources"]) != re_dc["flag"]
    ):
        raise IngestScopeGateFailure("rederivation_mismatch", "denominator disagrees with per-item audits")

    dp_aud_map = {p["page_id"]: p for p in dp_auds}
    for ca in cl_auds:
        if ca.get("absence_claimable") is not False:
            raise IngestScopeGateFailure("invariant_violation", "derived_claim_audit.absence_claimable must be false")
    if report["verdict"] == "ingest_scope_complete_verified":
        if (
            denom["declared_total_sources"] != denom["unique_source_count"]
            or denom["declared_expected_skipped"] != re_dc["skip"]
            or denom["declared_expected_flagged"] != re_dc["flag"]
            or denom["declared_expected_truncated"] != re_trunc_s
        ):
            raise IngestScopeGateFailure("rederivation_mismatch", "declared totals disagree with per-item audits")
        for ca in cl_auds:
            dp_a = dp_aud_map.get(ca["page_id"])
            if dp_a is None or not ca.get("source_ids") or not (set(ca["source_ids"]) <= set(dp_a["source_ids"])):
                raise IngestScopeGateFailure("rederivation_mismatch", "derived claim lineage invalid on complete verdict")
    else:
        allowed_mismatch_tags = {
            "denominator_mismatch_refused",
            "subset_presented_whole_refused",
            "source_inventory_mismatch",
            "missing_inventory",
            "missing_sources",
            "inventory_weakened_refused",
            "skipped_inventory_mismatch",
            "conflict_inventory_mismatch",
            "truncation_inventory_mismatch",
        }
        reason_set = set(report["reasons"]) | set(report["refusals"])
        if denom["declared_total_sources"] != denom["unique_source_count"] and not (reason_set & allowed_mismatch_tags):
            raise IngestScopeGateFailure("rederivation_mismatch", "declared_total_sources disagrees with unique_source_count without named mismatch")
        if denom["declared_expected_skipped"] != re_dc["skip"] and not (reason_set & allowed_mismatch_tags):
            raise IngestScopeGateFailure("rederivation_mismatch", "declared_expected_skipped disagrees with per-item audits")
        if denom["declared_expected_flagged"] != re_dc["flag"] and not (reason_set & allowed_mismatch_tags):
            raise IngestScopeGateFailure("rederivation_mismatch", "declared_expected_flagged disagrees with per-item audits")
        if denom["declared_expected_truncated"] != re_trunc_s and not (reason_set & allowed_mismatch_tags):
            raise IngestScopeGateFailure("rederivation_mismatch", "declared_expected_truncated disagrees with per-item audits")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise IngestScopeGateFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    trunc_any = bool(re_trunc_s or re_trunc_p or re_trunc_c)
    if report["truncation_present"] is not trunc_any:
        raise IngestScopeGateFailure("rederivation_mismatch", "truncation_present disagrees with audits")

    v = report["verdict"]
    if v == "ingest_scope_complete_verified":
        if (
            report["claim_blocked"]
            or report["partial"]
            or not report["complete_eligible"]
            or report["truncation_present"]
            or report["is_stale"]
            or report["refusals"]
            or report["flagged_sources"]
            or denom["unique_source_count"] <= 0
            or denom["undecided_source_count"] > 0
            or denom["ghost_source_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
        ):
            raise IngestScopeGateFailure("rederivation_mismatch", "ingest_scope_complete_verified invariants violated")
    elif v == "ingest_scope_flagged_verified":
        if (
            not report["claim_blocked"]
            or report["partial"]
            or report["complete_eligible"]
            or report["truncation_present"]
            or not report["flagged_sources"]
            or report["refusals"]
        ):
            raise IngestScopeGateFailure("rederivation_mismatch", "ingest_scope_flagged_verified invariants violated")
    else:
        if not report["claim_blocked"] or not report["partial"] or report["complete_eligible"]:
            raise IngestScopeGateFailure("rederivation_mismatch", f"verdict {v!r} must block completeness claim")


def verify_ingest_scope_evaluation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    purpose: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    sources: Sequence[Mapping[str, Any]] | None = None,
    existing_pages: Sequence[Mapping[str, Any]] | None = None,
    decisions: Sequence[Mapping[str, Any]] | None = None,
    derived_pages: Sequence[Mapping[str, Any]] | None = None,
    derived_claims: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    _verify_report_internal_consistency(report)
    if (
        purpose is None
        and inventory is None
        and reference_inventory is None
        and sources is None
        and existing_pages is None
        and decisions is None
        and derived_pages is None
        and derived_claims is None
    ):
        for field, expected in (("run_id", run_id), ("surface", surface), ("node_id", node_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise IngestScopeGateFailure("replay_mismatch", f"{field} mismatch")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "truncation_present": report["truncation_present"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_ingest_scope_gate(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        purpose=purpose,
        inventory=inventory,
        reference_inventory=reference_inventory,
        sources=sources,
        existing_pages=existing_pages,
        decisions=decisions,
        derived_pages=derived_pages,
        derived_claims=derived_claims,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=(policy if policy is not None else (None if report["policy_defaulted"] else report["policy"])),
        reference_policy=reference_policy,
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise IngestScopeGateFailure(
            "rederivation_mismatch",
            f"Report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "truncation_present": report["truncation_present"],
        "verification_mode": "source_rederived",
        "reason": "ok",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise IngestScopeGateFailure("type_error", "verify_source must be a mapping")
        v = verify_ingest_scope_evaluation(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_ingest_scope_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"ingest_scope_gate:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "isg_run_id", str(report["run_id"]))
    _add(subj, "isg_surface", str(report["surface"]))
    _add(subj, "isg_verdict", str(report["verdict"]))
    _add(subj, "isg_purpose_id", str(report["purpose_id"]))
    _add(subj, "isg_purpose_digest", str(report["purpose_digest"] or "missing"))
    _add(subj, "isg_truncation_present", str(report["truncation_present"]).lower())
    _add(subj, "isg_complete_eligible", str(report["complete_eligible"]).lower())
    _add(subj, "isg_claim_blocked", str(report["claim_blocked"]).lower())
    _add(subj, "isg_absence_claimable", "false")
    _add(subj, "isg_evaluation_seal", str(report["evaluation_seal"]))
    for k, v in report["decision_counts"].items():
        _add(subj, f"isg_decision_count_{k}", str(v))
    for sk in report["skipped_sources"]:
        _add(subj, "isg_skipped_source", f"{sk['source_id']}:{sk['reason_class']}")
    for fl in report["flagged_sources"]:
        _add(subj, "isg_flagged_source", f"{fl['source_id']}:{fl['conflict_class']}:{fl['target_new_state']}")
    for tr in report["truncated_sources"]:
        _add(subj, "isg_truncated_source", f"{tr['source_id']}:orig={tr['original_size']}:cap={tr['size_cap']}:range={tr['kept_range']}")
    for r in report["refusals"]:
        _add(subj, "isg_refusal", r)
    return {
        "schema": "compose_core.ingest_scope_kg_export/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triple_count": len(triples),
        "triples": triples,
        "truncation_present": report["truncation_present"],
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
        "complete_eligible": report["complete_eligible"],
        "truncation_present": report["truncation_present"],
        "size_cap": report["size_cap"],
        "decision_counts": dict(report["decision_counts"]),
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
    base["complete_ingest_gate_passed"] = bool(report["complete_eligible"]) and not report["truncation_present"]
    base["truncated_source_count"] = report["denominator"]["truncated_source_count"]
    base["flagged_source_count"] = report["denominator"]["flag_count"]
    base["skipped_source_count"] = report["denominator"]["skip_count"]
    return base


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="model_gateway", verify_source=verify_source)
    base["must_mark_truncated_context"] = bool(report["truncation_present"])
    base["must_quarantine_unverified"] = bool(report["claim_blocked"])
    base["truncated_page_ids"] = list(report["truncated_page_ids"])
    base["truncated_claim_ids"] = list(report["truncated_claim_ids"])
    return base


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="policy_compile", verify_source=verify_source)
    base["policy_hash"] = report["policy_hash"]
    base["refusal_count"] = len(report["refusals"])
    base["conflict_overwrite_count"] = report["denominator"]["conflict_overwrite_count"]
    base["truncation_dropped_count"] = report["denominator"]["truncation_dropped_count"]
    base["off_domain_accepted_count"] = report["denominator"]["off_domain_accepted_count"]
    return base
