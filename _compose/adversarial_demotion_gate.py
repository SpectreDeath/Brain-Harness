"""Pure-stdlib offline evaluator for Synthadoc #5 adversarial warning demotion gate.

Concept mined from Synthadoc (``synthadoc-mining-2026-12-27.md`` #5); original
implementation with zero external code or text copied, AGPL product not adopted,
and LLM wiki / Obsidian / embeddings stack excluded.

Key invariants:
- Second adversarial pass flags overstated claims, unsupported superlatives,
  and contestable facts; eligible (``active``) pages accumulating valid,
  non-negated, independent warnings at/above ``warning_threshold`` auto-demote
  to ``contradicted`` with a reason string carrying BOTH count and threshold.
- ``draft``, ``archived``, and already-``contradicted`` pages are unaffected by
  auto-demotion and remain counted in the denominator.
- Threshold floors: ``warning_threshold`` of ``0``, ``null``, or missing in a
  non-null policy NEVER silently disables the gate — every verdict, projection,
  and KG export explicitly declares ``gate_disabled: true`` and
  ``gate_status: "gate_disabled"`` with ``verdict: "gate_disabled_declared"``,
  ``claim_blocked: true``, and ``promotion_eligible: false``. ``bool``,
  ``float``/``NaN``/``Infinity``, negative, huge (``10**400``), or above-ceiling
  thresholds raise ``DemotionGateFailure``.
- Demotion is NOT deletion: content digest, warnings, and prior state history
  are preserved. Re-promotion requires a sealed new evidence record addressing
  warnings per ``claim_digest`` with substantive non-negated evidence and an
  independent reviewer (``reviewer_id != author_id``); raising the threshold
  alone never retroactively cleans demoted pages.
- Eight declared, coverage-counted inventories: eligible pages, audited pages,
  warnings per page, warning classes, reviewers (distinct from author), demoted
  pages, re-promotion evidence, and threshold/policy.
- Metamorphic surface-form checks preserve meaning across case, punctuation,
  whitespace, curly quotes, non-load-bearing synonyms, and ordering; invert on
  negation, double negation, clause-moved negation, antonym swaps, and ``only``
  scope moves; and catch surface-obfuscated superlative/numeric/quoted/identifier
  claim shapes.
- Policy floors block unknown keys and weakening at every level; ``null``
  policy resolves to bounded ``DEFAULT_POLICY`` (declared).
- Unkeyed SHA-256 seals are tamper-evident checksums (recorded claims, not
  cryptographic attestation).
- ``absence_claimable: false`` on every verdict, record, audit, projection, and
  KG triple; unknown is never safe, warning-free, absent, or complete.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

from .polarity_guard import analyze_closed_polarity

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

# ---------------------------------------------------------------------------
# Schemas, seal prefixes, closed inventories & constants
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.demotion_policy/1"
INVENTORY_SCHEMA = "compose_core.demotion_inventory/1"
PAGE_SCHEMA = "compose_core.demotion_page/1"
PAGE_AUDIT_SCHEMA = "compose_core.demotion_page_audit/1"
WARNING_SCHEMA = "compose_core.demotion_warning/1"
DEMOTION_SCHEMA = "compose_core.demotion_record/1"
REPROMOTION_SCHEMA = "compose_core.demotion_repromotion/1"
EVALUATION_SCHEMA = "compose_core.demotion_evaluation/1"
KG_TRIPLES_SCHEMA = "kg_triples/1"

DIGEST_PREFIX = "sha256:"
POLICY_SEAL_PREFIX = "adgpl:"
INVENTORY_SEAL_PREFIX = "adgin:"
PAGE_SEAL_PREFIX = "adgpg:"
AUDIT_SEAL_PREFIX = "adgau:"
WARNING_SEAL_PREFIX = "adgwn:"
DEMOTION_SEAL_PREFIX = "adgdm:"
REPROMOTION_SEAL_PREFIX = "adgrp:"
EVAL_SEAL_PREFIX = "adgev:"

MAX_INT_HARD = 1_000_000
MAX_TEXT_LEN = 65_536
MAX_ID_LEN = 128

MIN_ACTIVE_THRESHOLD = 1
MAX_THRESHOLD_CEILING = 5

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_knowledge_store",
    "live_adversarial_reviewer_llm",
    "live_obsidian_vault_sync",
    "live_demotion_notifier",
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and synthetic fixtures only; live_knowledge_store, live_adversarial_reviewer_llm, live_obsidian_vault_sync, and live_demotion_notifier are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals are tamper-evident checksums against accidental edits, not keyed cryptographic signatures or external attestation.",
    "Claim-shape scanning and polarity analysis use deterministic stdlib heuristics and cannot prove semantic truth or absence of subtle overstated prose; absence_claimable is always false.",
    "Concept mined from Synthadoc #5; original pure-stdlib implementation with zero external code/text copied.",
)

PAGE_STATES: tuple[str, ...] = ("active", "draft", "archived", "contradicted")
WARNING_CLASSES: tuple[str, ...] = (
    "overstated_claim",
    "unsupported_superlative",
    "contestable_fact",
    "missing_qualifier",
    "unverified_numeric",
    "fabricated_citation",
)
CLAIM_SHAPE_CLASSES: tuple[str, ...] = (
    "superlative_claim",
    "numeric_claim",
    "quoted_claim",
    "identifier_claim",
)
REVIEWER_ROLES: tuple[str, ...] = (
    "adversarial_reviewer",
    "human_reviewer",
    "second_pass_auditor",
)
VERDICTS: tuple[str, ...] = (
    "demotion_gate_clean_verified",
    "demotion_applied_verified",
    "demotion_gate_partial",
    "gate_disabled_declared",
    "unknown_incomplete",
    "blocked_demotion_violation",
)
PAGE_AUDIT_STATUSES: tuple[str, ...] = (
    "clean_audited",
    "warned_below_threshold",
    "demoted_to_contradicted",
    "demotion_pending_missing_record",
    "repromoted_verified",
    "unaffected_non_eligible",
    "unaudited_missing_record",
    "ghost_page",
    "blocked_violation",
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "warning_free",
        "warningfree",
        "no_warnings",
        "complete",
        "verified",
        "passed",
        "ok",
        "safe",
        "absent",
        "all_clear",
        "clear",
        "repromoted",
        "re_promoted",
        "demotion_gate_clean_verified",
        "healthy",
    }
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "warning_threshold": 2,
    "max_allowed_threshold": MAX_THRESHOLD_CEILING,
    "max_pages": 200,
    "max_warnings": 2000,
    "max_staleness_seconds": 86_400,
    "min_expected_pages": 1,
    "require_independent_reviewer": True,
    "preserve_history_on_demotion": True,
    "require_new_evidence_for_repromotion": True,
    "require_all_warning_classes": True,
    "require_audit_per_eligible_page": True,
    "allow_threshold_only_repromotion": False,
    "allow_delete_on_demotion": False,
    "allow_author_self_review": False,
    "skip_claim_shape_scan": False,
    "allow_silent_disable": False,
}

_POLICY_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "max_allowed_threshold": (MIN_ACTIVE_THRESHOLD, MAX_THRESHOLD_CEILING),
    "max_pages": (1, 1000),
    "max_warnings": (1, 10_000),
    "max_staleness_seconds": (60, 2_592_000),
    "min_expected_pages": (1, 1000),
}
_POLICY_REQUIRED_TRUE_BOOLS: tuple[str, ...] = (
    "require_independent_reviewer",
    "preserve_history_on_demotion",
    "require_new_evidence_for_repromotion",
    "require_all_warning_classes",
    "require_audit_per_eligible_page",
)
_POLICY_REQUIRED_FALSE_BOOLS: tuple[str, ...] = (
    "allow_threshold_only_repromotion",
    "allow_delete_on_demotion",
    "allow_author_self_review",
    "skip_claim_shape_scan",
    "allow_silent_disable",
)
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "expected_page_ids",
        "expected_eligible_page_ids",
        "declared_total_pages",
        "declared_expected_warnings",
        "declared_warning_classes",
        "declared_reviewer_ids",
        "declared_claim_shapes",
        "inventory_label",
        "inventory_seal",
    }
)
ALLOWED_PAGE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "page_id",
        "run_id",
        "page_state",
        "author_id",
        "expected_present",
        "modified_at_utc",
        "content",
        "content_digest",
        "prior_demotion_id",
        "prior_warning_ids",
        "history",
        "declared_label",
        "page_seal",
    }
)
ALLOWED_PAGE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "audit_id",
        "run_id",
        "page_id",
        "reviewer_id",
        "reviewer_role",
        "recorded_at_utc",
        "page_content_digest",
        "warning_classes_checked",
        "reviewed_claim_shapes",
        "observed_warning_count",
        "notes",
        "audit_seal",
    }
)
ALLOWED_WARNING_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "warning_id",
        "run_id",
        "page_id",
        "warning_class",
        "claim_digest",
        "claim_text",
        "warning_text",
        "reviewer_id",
        "reviewer_role",
        "recorded_at_utc",
        "expected_present",
        "warning_seal",
    }
)
ALLOWED_DEMOTION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "demotion_id",
        "run_id",
        "page_id",
        "prior_state",
        "new_state",
        "recorded_at_utc",
        "warning_ids",
        "warning_count",
        "threshold_applied",
        "reason_text",
        "content_preserved",
        "warnings_preserved",
        "history_preserved",
        "pre_content_digest",
        "post_content_digest",
        "demotion_seal",
    }
)
ALLOWED_REPROMOTION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "repromotion_id",
        "run_id",
        "page_id",
        "demotion_id",
        "reviewer_id",
        "recorded_at_utc",
        "addressed_claim_digests",
        "addressed_warning_ids",
        "evidence_digest",
        "evidence_text",
        "threshold_edit_only",
        "repromotion_seal",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "declared_total_pages",
        "raw_page_count",
        "unique_page_count",
        "duplicate_page_count",
        "ghost_page_count",
        "eligible_page_count",
        "audited_eligible_page_count",
        "unaudited_eligible_page_count",
        "draft_page_count",
        "archived_page_count",
        "pre_contradicted_page_count",
        "demoted_page_count",
        "demotion_pending_count",
        "repromoted_page_count",
        "declared_expected_warnings",
        "raw_warning_count",
        "valid_warning_count",
        "duplicate_warning_count",
        "negated_warning_count",
        "ambiguous_warning_count",
        "self_review_warning_count",
        "ghost_warning_count",
        "antonym_warning_count",
        "repromotion_evidence_count",
        "rejected_repromotion_count",
        "undeclared_claim_shape_count",
        "out_of_inventory_count",
        "ambiguous_polarity_count",
        "unsealed_record_count",
        "stale_metadata_count",
        "future_record_count",
        "missing_gate_count",
        "history_loss_count",
    }
)

REQUIRED_PAGE_AUDIT_OUT_KEYS: frozenset[str] = frozenset(
    {
        "page_id",
        "initial_state",
        "final_state",
        "eligible",
        "audited",
        "expected_present",
        "valid_warning_count",
        "duplicate_warning_count",
        "negated_warning_count",
        "ambiguous_warning_count",
        "self_review_warning_count",
        "demoted",
        "demotion_reason",
        "content_preserved",
        "warnings_preserved",
        "history_preserved",
        "repromoted",
        "undeclared_claim_shapes",
        "status",
        "findings",
        "absence_claimable",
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
        "policy",
        "policy_hash",
        "policy_defaulted",
        "warning_threshold",
        "gate_disabled",
        "gate_status",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "clean_corpus_eligible",
        "warning_free",
        "is_stale",
        "warning_class_inventory",
        "claim_shape_inventory",
        "reviewer_inventory",
        "eligible_page_ids",
        "audited_page_ids",
        "unaudited_page_ids",
        "demoted_page_ids",
        "repromoted_page_ids",
        "page_audits",
        "warning_class_counts",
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
# Exceptions & strict JSON helpers
# ---------------------------------------------------------------------------


class DemotionGateFailure(ValueError):
    """Fail-closed error carrying a stable failure code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise DemotionGateFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise DemotionGateFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str):
        raise DemotionGateFailure("type_error", "JSON input must be str")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except DemotionGateFailure:
        raise
    except (ValueError, TypeError) as exc:
        raise DemotionGateFailure("invalid_json", f"Invalid JSON: {exc}") from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise DemotionGateFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int = MAX_INT_HARD) -> int:
    if type(val) is not int:
        raise DemotionGateFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo or val > hi:
        raise DemotionGateFailure("bound_error", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise DemotionGateFailure("type_error", f"{field} must be str, got {type(val).__name__}")
    if not allow_empty and not val.strip():
        raise DemotionGateFailure("empty_field", f"{field} must not be empty")
    if len(val) > max_len:
        raise DemotionGateFailure("bound_error", f"{field} exceeds max_len={max_len}")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len, allow_empty=allow_empty)


_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-/]{0,127}$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=MAX_ID_LEN)
    if not _ID_RE.match(s):
        raise DemotionGateFailure("invalid_id", f"{field} has invalid id characters: {s!r}")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_digest(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=128)
    if not _SHA256_RE.match(s):
        raise DemotionGateFailure("invalid_digest", f"{field} must match sha256:<64 hex>")
    return s


def _require_str_list(val: Any, field: str, *, max_len: int = 5000, is_id: bool = True) -> list[str]:
    if not isinstance(val, list):
        raise DemotionGateFailure("type_error", f"{field} must be a list")
    if len(val) > max_len:
        raise DemotionGateFailure("bound_error", f"{field} exceeds max_len={max_len}")
    out: list[str] = []
    for i, item in enumerate(val):
        out.append(_require_clean_id(item, f"{field}[{i}]") if is_id else _require_text(item, f"{field}[{i}]", max_len=MAX_ID_LEN))
    return out


_ISO_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?Z$")


def parse_iso_utc(val: Any, field: str) -> datetime:
    if type(val) is not str:
        raise DemotionGateFailure("type_error", f"{field} must be ISO-8601 UTC string")
    if not _ISO_UTC_RE.match(val):
        raise DemotionGateFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC ending in 'Z'")
    try:
        dt = datetime.fromisoformat(val[:-1] + "+00:00")
    except ValueError as exc:
        raise DemotionGateFailure("invalid_timestamp", f"{field} invalid timestamp: {exc}") from exc
    return dt.astimezone(timezone.utc)


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def _is_whole_scope(scope: str | None) -> bool:
    if not scope:
        return False
    norm = _norm_key(scope)
    if norm in {
        "all_pages",
        "allpages",
        "whole_corpus",
        "full_corpus",
        "corpus",
        "corpuswide",
        "corpus_wide",
        "entire_corpus",
        "fleet",
        "whole",
        "all",
        "full_run",
        "every_page",
    }:
        return True
    return is_fleet_whole_scope(scope)


# ---------------------------------------------------------------------------
# Policy validation, threshold-disabled trap & hashing
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool, bool]:
    """Validate policy strictly. Returns ``(effective_policy, gate_disabled, policy_defaulted)``.

    - ``policy is None`` resolves to bounded ``DEFAULT_POLICY`` (active,
      ``policy_defaulted=True``).
    - Non-null ``policy`` with ``warning_threshold`` set to ``0``, ``None``, or
      missing NEVER silently disables — returns ``gate_disabled=True``.
    - ``bool``, ``float``/``NaN``/``Infinity``, negative, huge, or above-ceiling
      ``warning_threshold`` raises ``DemotionGateFailure``.
    """
    if policy is None:
        return dict(DEFAULT_POLICY), False, True
    if not isinstance(policy, Mapping):
        raise DemotionGateFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise DemotionGateFailure("unknown_key", f"Unknown policy key(s): {unknown}")

    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise DemotionGateFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in _POLICY_INT_BOUNDS:
            lo, hi = _POLICY_INT_BOUNDS[k]
            if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                raise DemotionGateFailure("type_error", f"policy.{k} must be strict int, not non-finite float")
            out[k] = _require_strict_int(v, f"policy.{k}", lo=lo, hi=hi)
        elif k in _POLICY_REQUIRED_TRUE_BOOLS:
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not True:
                raise DemotionGateFailure("policy_weakened", f"policy.{k} cannot be weakened to false")
            out[k] = True
        elif k in _POLICY_REQUIRED_FALSE_BOOLS:
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise DemotionGateFailure("policy_weakened", f"policy.{k} cannot be weakened to true")
            out[k] = False
        elif k == "warning_threshold":
            continue

    gate_disabled = False
    if "warning_threshold" not in policy:
        out["warning_threshold"] = None
        gate_disabled = True
    else:
        wt = policy["warning_threshold"]
        if wt is None:
            out["warning_threshold"] = None
            gate_disabled = True
        elif type(wt) is bool:
            raise DemotionGateFailure("type_error", "policy.warning_threshold must not be bool")
        elif isinstance(wt, float):
            raise DemotionGateFailure("type_error", "policy.warning_threshold must be strict int, not float/NaN/Infinity")
        elif type(wt) is not int:
            raise DemotionGateFailure("type_error", f"policy.warning_threshold must be strict int, got {type(wt).__name__}")
        elif wt < 0:
            raise DemotionGateFailure("bound_error", f"policy.warning_threshold={wt} cannot be negative")
        elif wt == 0:
            out["warning_threshold"] = 0
            gate_disabled = True
        elif wt > MAX_INT_HARD:
            raise DemotionGateFailure("bound_error", f"policy.warning_threshold={wt} exceeds hard bound {MAX_INT_HARD}")
        elif wt > out["max_allowed_threshold"]:
            raise DemotionGateFailure(
                "policy_weakened",
                f"policy.warning_threshold={wt} exceeds max_allowed_threshold={out['max_allowed_threshold']}",
            )
        else:
            out["warning_threshold"] = wt

    return out, gate_disabled, False


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


# ---------------------------------------------------------------------------
# Digests & unkeyed seals
# ---------------------------------------------------------------------------


def compute_content_digest(text: str) -> str:
    return DIGEST_PREFIX + _sha256_hex(text)


def compute_claim_digest(text: str) -> str:
    return DIGEST_PREFIX + _sha256_hex(semantic_text_key(text))


def _seal_body(obj: Mapping[str, Any], seal_field: str) -> str:
    return canonical_json({k: v for k, v in obj.items() if k != seal_field})


def compute_inventory_seal(inv: Mapping[str, Any]) -> str:
    return INVENTORY_SEAL_PREFIX + _sha256_hex(_seal_body(inv, "inventory_seal"))


def compute_page_seal(pg: Mapping[str, Any]) -> str:
    return PAGE_SEAL_PREFIX + _sha256_hex(_seal_body(pg, "page_seal"))


def compute_page_audit_seal(aud: Mapping[str, Any]) -> str:
    return AUDIT_SEAL_PREFIX + _sha256_hex(_seal_body(aud, "audit_seal"))


def compute_warning_seal(w: Mapping[str, Any]) -> str:
    return WARNING_SEAL_PREFIX + _sha256_hex(_seal_body(w, "warning_seal"))


def compute_demotion_seal(dm: Mapping[str, Any]) -> str:
    return DEMOTION_SEAL_PREFIX + _sha256_hex(_seal_body(dm, "demotion_seal"))


def compute_repromotion_seal(rp: Mapping[str, Any]) -> str:
    return REPROMOTION_SEAL_PREFIX + _sha256_hex(_seal_body(rp, "repromotion_seal"))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return EVAL_SEAL_PREFIX + _sha256_hex(_seal_body(report, "evaluation_seal"))


# ---------------------------------------------------------------------------
# Surface-form normalization, polarity, antonyms & implicit claim-shape scan
# ---------------------------------------------------------------------------

_QUOTE_TRANS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
    }
)
_WORD_RE = re.compile(r"[a-z0-9']+")

_CANON_SYNONYMS: dict[str, str] = {
    "claims": "claim",
    "statements": "claim",
    "statement": "claim",
    "assertions": "claim",
    "assertion": "claim",
    "exaggerated": "overstated",
    "hyperbolic": "overstated",
    "inflated": "overstated",
    "unfounded": "unsupported",
    "unsubstantiated": "unsupported",
    "disputed": "contestable",
    "debatable": "contestable",
    "contested": "contestable",
    "resolved": "addressed",
    "fixed": "addressed",
    "remediated": "addressed",
    "flagged": "warned",
    "warning": "warned",
    "warnings": "warned",
    "pages": "page",
    "reviewers": "reviewer",
    "citations": "citation",
    "evidence": "proof",
}

_WARNING_CLASS_ALIASES: dict[str, str] = {
    "overstated": "overstated_claim",
    "exaggerated_claim": "overstated_claim",
    "hype_claim": "overstated_claim",
    "superlative": "unsupported_superlative",
    "unbacked_superlative": "unsupported_superlative",
    "disputed_fact": "contestable_fact",
    "debatable_fact": "contestable_fact",
    "missing_caveat": "missing_qualifier",
    "unverified_number": "unverified_numeric",
    "fake_citation": "fabricated_citation",
}

_NEG_PHRASE_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"no\s+longer|fails?\s+to|failed\s+to|refrains?\s+from|refrained\s+from|"
    r"do\s+not|does\s+not|did\s+not|is\s+not|are\s+not|was\s+not|were\s+not|"
    r"will\s+not|would\s+not|should\s+not|must\s+not|can\s+not|cannot|could\s+not|"
    r"may\s+not|might\s+not|instead\s+of|rather\s+than|"
    r"don't|doesn't|didn't|isn't|aren't|wasn't|weren't|won't|wouldn't|"
    r"shouldn't|mustn't|couldn't|can't|haven't|hasn't|hadn't|"
    r"not|never|none|neither|nor|no|without|"
    r"avoid(?:s|ed|ing)?|forbid(?:s|den)?|prohibit(?:s|ed|ing)?|"
    r"deny|denies|denied|disable[sd]?|refuse[sd]?|stop(?:s|ped|ping)?|skip(?:s|ped|ping)?|"
    r"omit(?:s|ted|ting)?|exclude[sd]?|excluding|cease[sd]?|suspend(?:s|ed|ing)?|"
    r"halt(?:s|ed|ing)?|reject(?:s|ed|ing)?|withhold(?:s|ing)?|"
    r"lacks?|lacking"
    r")(?![a-z0-9])"
)
_CLAUSE_SPLIT_RE = re.compile(r"(?:;|\r?\n|(?<!\d)\.(?!\d)\s+|\.(?:\s*$)|\?\s*|!\s*)")
_NEG_PREFIX_RE = re.compile(r"^(?:dis|de|un|non|anti|counter|mis)[a-z]{3,}$")
# Affirmative warning/audit vocabulary that begins with un-/de-/dis- and is NOT negation of a warning.
_SAFE_PREFIX_WORDS: frozenset[str] = frozenset(
    {
        "unsupported",
        "overstated",
        "unverified",
        "unqualified",
        "unsubstantiated",
        "unfounded",
        "unproven",
        "undemonstrated",
        "unaudited",
        "unaddressed",
        "unresolved",
        "unredacted",
        "unchanged",
        "unmatched",
        "demote",
        "demoted",
        "demoting",
        "demotion",
        "derived",
        "declared",
        "default",
        "detected",
        "description",
        "describe",
        "details",
        "detail",
        "digest",
        "digests",
        "distinct",
        "denominator",
        "document",
        "documents",
        "documented",
        "disputed",
        "dispute",
        "debatable",
        "contestable",
        "contested",
        "under",
        "until",
        "update",
        "updated",
        "updating",
        "counterexample",
    }
)


def _normalize_surface(text: str) -> str:
    s = text.translate(_QUOTE_TRANS).lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _compact_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9%]", "", text.translate(_QUOTE_TRANS).lower())


def semantic_text_key(text: str) -> str:
    """Order-aware semantic key preserving load-bearing words (negations, scope 'only', antonyms)."""
    norm = _normalize_surface(text)
    tokens = [t.strip("'") for t in _WORD_RE.findall(norm)]
    mapped = [_CANON_SYNONYMS.get(t, t) for t in tokens if t]
    return " ".join(mapped)


def semantic_warning_key(page_id: str, warning_class: str, claim_text: str, warning_text: str) -> str:
    norm_cls = _norm_key(warning_class)
    canon_cls = _WARNING_CLASS_ALIASES.get(norm_cls, norm_cls)
    return f"{_norm_key(page_id)}|{canon_cls}|{semantic_text_key(claim_text)}|{semantic_text_key(warning_text)}"


def semantic_warning_claim_key(page_id: str, warning_class: str, claim_digest: str) -> str:
    norm_cls = _norm_key(warning_class)
    canon_cls = _WARNING_CLASS_ALIASES.get(norm_cls, norm_cls)
    return f"{_norm_key(page_id)}|{canon_cls}|{claim_digest.lower()}"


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
        "sed",
        "do",
        "eiusmod",
        "tempor",
        "incididunt",
        "ut",
        "labore",
        "et",
        "dolore",
        "magna",
        "aliqua",
        "asdf",
        "asdasd",
        "asdfg",
        "asdfgh",
        "asdfghj",
        "asdfghjkl",
        "qwerty",
        "qwertyui",
        "zxcv",
        "zxcvbn",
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


def _is_degenerate_digest(digest: str) -> bool:
    """Reject all-zero, all-f, and other trivial repeated-character sha256 digests."""
    if ":" not in digest:
        return True
    hex_part = digest.split(":", 1)[1].lower()
    return len(hex_part) != 64 or len(set(hex_part)) <= 2


def _is_degenerate_text(text: str) -> bool:
    """Detect empty, placeholder, lorem/asdf, repeated-char, or repeated-token text."""
    norm = _normalize_surface(text)
    words = _WORD_RE.findall(norm)
    if not words:
        return True
    if all(w in _DEGENERATE_TOKENS or bool(_REPEATED_CHAR_RE.match(w)) for w in words):
        return True
    if len(words) >= 3 and len(set(words)) == 1:
        return True
    if len(words) >= 4:
        counts: dict[str, int] = {}
        for w in words:
            counts[w] = counts.get(w, 0) + 1
        if max(counts.values()) / len(words) >= 0.5:
            return True
    if len(words) >= 6 and (len(set(words)) / len(words)) < 0.45:
        return True
    return False


def analyze_text_polarity(text: str) -> str:
    """Closed-set polarity wrapper returning 'affirmed', 'negated', 'ambiguous', or 'degenerate'."""
    return analyze_closed_polarity(text, role="generic").polarity


_WARNING_ANTONYM_RE = re.compile(
    r"\b(?:clear(?:ed|s|ing)?|endorse[sd]?|approve[sd]?|promote[sd]?|fully\s+supported|well[\s\-]supported|verified\s+accurate)\b",
    re.IGNORECASE,
)
_REPROMOTION_ANTONYM_RE = re.compile(
    r"\b(?:ignore[sd]?|dismiss(?:ed|es|ing)?|suppress(?:ed|es|ing)?|leave\s+unaddressed|keep\s+contradicted|demote[sd]?|override\s+warning|waive[sd]?)\b",
    re.IGNORECASE,
)

# Implicit claim-shape regexes (checked against normalized & whitespace-de-obfuscated text).
_SUPERLATIVE_RE = re.compile(
    r"(?:\b(?:best|greatest|fastest|largest|strongest|safest|guaranteed|flawless|unmatched|unbeatable|"
    r"revolutionary|always\s+works|never\s+fails|zero\s+risk|completely\s+safe|proven\s+beyond\s+doubt|"
    r"only\s+solution|world'?s\s+first|world'?s\s+best|100\s+percent)\b"
    r"|\b100\s*%(?!\w))",
    re.IGNORECASE,
)
_SUPERLATIVE_COMPACT_RE = re.compile(
    r"(?:guaranteed|flawless|unmatched|unbeatable|revolutionary|neverfails|zerorisk|completelysafe|100%|bestever|worldsbest)"
)
_NUMERIC_CLAIM_RE = re.compile(
    r"(?:\b\d[\d,]*(?:\.\d+)?\s*(?:%|pct\b|percent\b|per\s+cent\b|percentage\b|bps\b|basis\s+points?\b|fold\b|x\b|times\b|ms\b|sec\b|seconds\b|users\b|million\b|billion\b|trillion\b)"
    r"|\b\d[\d,]*(?:\.\d+)?\s*/\s*\d[\d,]*(?:\.\d+)?\b"
    r"|\b\d[\d,]*(?:\.\d+)?\s+out\s+of\s+\d[\d,]*(?:\.\d+)?\b"
    r"|\b\d[\d,]*(?:\.\d+)?\s*:\s*\d[\d,]*(?:\.\d+)?\b"
    r"|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion)\s+(?:percent|per\s+cent|pct|times|fold|out\s+of\s+\w+)\b"
    r"|\b\d+(?:\.\d+)?e[+-]?\d+\b"
    r"|(?:>=|<=|>|<|±)\s*\d[\d,]*(?:\.\d+)?\s*%?)",
    re.IGNORECASE,
)
_QUOTED_CLAIM_RE = re.compile(r'["\'][^"\']{10,}["\']')
_IDENTIFIER_CLAIM_RE = re.compile(
    r"(?:[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}"
    r"|https?://[^\s]+"
    r"|\bCVE-\d{4}-\d{4,}\b)",
    re.IGNORECASE,
)


def scan_page_claim_shapes(content: str) -> list[str]:
    """Detect claim shapes present on a page (superlative, numeric, quoted, identifier)."""
    norm = _normalize_surface(content)
    compact = _compact_alnum(content)
    hits: list[str] = []
    if _SUPERLATIVE_RE.search(norm) or _SUPERLATIVE_COMPACT_RE.search(compact):
        hits.append("superlative_claim")
    if _NUMERIC_CLAIM_RE.search(norm):
        hits.append("numeric_claim")
    if _QUOTED_CLAIM_RE.search(content.translate(_QUOTE_TRANS)):
        hits.append("quoted_claim")
    if _IDENTIFIER_CLAIM_RE.search(content):
        hits.append("identifier_claim")
    return sorted(set(hits))


def _demotion_reason_has_count_and_threshold(reason_text: str, count: int, threshold: int) -> bool:
    s = reason_text.lower()
    has_count = bool(re.search(rf"(?<!\d){count}(?!\d)", s))
    has_thresh = bool(re.search(rf"(?<!\d){threshold}(?!\d)", s))
    has_word = "threshold" in s
    return has_count and has_thresh and has_word


# ---------------------------------------------------------------------------
# Record builders (produce sealed offline records)
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_page_ids: Sequence[str],
    expected_eligible_page_ids: Sequence[str] | None = None,
    declared_total_pages: int | None = None,
    declared_expected_warnings: int = 0,
    declared_warning_classes: Sequence[str] = WARNING_CLASSES,
    declared_reviewer_ids: Sequence[str] = (),
    declared_claim_shapes: Sequence[str] = CLAIM_SHAPE_CLASSES,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "inventory.recorded_at_utc")
    ep = [_require_clean_id(x, "inventory.expected_page_ids") for x in expected_page_ids]
    elig = ep if expected_eligible_page_ids is None else [_require_clean_id(x, "inventory.expected_eligible_page_ids") for x in expected_eligible_page_ids]
    tot = len(ep) if declared_total_pages is None else _require_strict_int(declared_total_pages, "inventory.declared_total_pages", lo=0, hi=10_000)
    inv: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory.inventory_id"),
        "run_id": _require_clean_id(run_id, "inventory.run_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_page_ids": ep,
        "expected_eligible_page_ids": elig,
        "declared_total_pages": tot,
        "declared_expected_warnings": _require_strict_int(declared_expected_warnings, "inventory.declared_expected_warnings", lo=0, hi=10_000),
        "declared_warning_classes": list(declared_warning_classes),
        "declared_reviewer_ids": [_require_clean_id(x, "inventory.declared_reviewer_ids") for x in declared_reviewer_ids],
        "declared_claim_shapes": list(declared_claim_shapes),
    }
    if inventory_label is not None:
        inv["inventory_label"] = _require_text(inventory_label, "inventory.inventory_label", max_len=256)
    inv["inventory_seal"] = compute_inventory_seal(inv)
    return inv


def build_page_record(
    *,
    page_id: str,
    run_id: str,
    page_state: str = "active",
    author_id: str,
    modified_at_utc: str,
    content: str,
    expected_present: bool = True,
    content_digest: str | None = None,
    prior_demotion_id: str | None = None,
    prior_warning_ids: Sequence[str] = (),
    history: Sequence[Mapping[str, Any]] = (),
    declared_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(modified_at_utc, "page.modified_at_utc")
    txt = _require_text(content, "page.content", allow_empty=True)
    rec: dict[str, Any] = {
        "schema": PAGE_SCHEMA,
        "page_id": _require_clean_id(page_id, "page.page_id"),
        "run_id": _require_clean_id(run_id, "page.run_id"),
        "page_state": _require_text(page_state, "page.page_state", max_len=64),
        "author_id": _require_clean_id(author_id, "page.author_id"),
        "expected_present": _require_strict_bool(expected_present, "page.expected_present"),
        "modified_at_utc": modified_at_utc,
        "content": txt,
        "content_digest": compute_content_digest(txt) if content_digest is None else content_digest,
        "prior_demotion_id": _require_opt_clean_id(prior_demotion_id, "page.prior_demotion_id"),
        "prior_warning_ids": [_require_clean_id(x, "page.prior_warning_ids") for x in prior_warning_ids],
        "history": [dict(h) for h in history],
    }
    if declared_label is not None:
        rec["declared_label"] = _require_text(declared_label, "page.declared_label", max_len=128)
    rec["page_seal"] = compute_page_seal(rec)
    return rec


def build_page_audit_record(
    *,
    audit_id: str,
    run_id: str,
    page_id: str,
    reviewer_id: str,
    reviewer_role: str = "adversarial_reviewer",
    recorded_at_utc: str,
    page_content_digest: str,
    warning_classes_checked: Sequence[str] = WARNING_CLASSES,
    reviewed_claim_shapes: Sequence[str] = (),
    observed_warning_count: int = 0,
    notes: str = "Completed adversarial second-pass review for page.",
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "page_audit.recorded_at_utc")
    aud: dict[str, Any] = {
        "schema": PAGE_AUDIT_SCHEMA,
        "audit_id": _require_clean_id(audit_id, "page_audit.audit_id"),
        "run_id": _require_clean_id(run_id, "page_audit.run_id"),
        "page_id": _require_clean_id(page_id, "page_audit.page_id"),
        "reviewer_id": _require_clean_id(reviewer_id, "page_audit.reviewer_id"),
        "reviewer_role": _require_text(reviewer_role, "page_audit.reviewer_role", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "page_content_digest": _require_digest(page_content_digest, "page_audit.page_content_digest"),
        "warning_classes_checked": list(warning_classes_checked),
        "reviewed_claim_shapes": list(reviewed_claim_shapes),
        "observed_warning_count": _require_strict_int(observed_warning_count, "page_audit.observed_warning_count", lo=0, hi=10_000),
        "notes": _require_text(notes, "page_audit.notes", allow_empty=True),
    }
    aud["audit_seal"] = compute_page_audit_seal(aud)
    return aud


def build_warning_record(
    *,
    warning_id: str,
    run_id: str,
    page_id: str,
    warning_class: str,
    claim_text: str,
    warning_text: str,
    reviewer_id: str,
    reviewer_role: str = "adversarial_reviewer",
    recorded_at_utc: str,
    claim_digest: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "warning.recorded_at_utc")
    ct = _require_text(claim_text, "warning.claim_text", allow_empty=True)
    wt = _require_text(warning_text, "warning.warning_text", allow_empty=True)
    w: dict[str, Any] = {
        "schema": WARNING_SCHEMA,
        "warning_id": _require_clean_id(warning_id, "warning.warning_id"),
        "run_id": _require_clean_id(run_id, "warning.run_id"),
        "page_id": _require_clean_id(page_id, "warning.page_id"),
        "warning_class": _require_text(warning_class, "warning.warning_class", max_len=64),
        "claim_digest": compute_claim_digest(ct) if claim_digest is None else claim_digest,
        "claim_text": ct,
        "warning_text": wt,
        "reviewer_id": _require_clean_id(reviewer_id, "warning.reviewer_id"),
        "reviewer_role": _require_text(reviewer_role, "warning.reviewer_role", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "warning.expected_present"),
    }
    w["warning_seal"] = compute_warning_seal(w)
    return w


def build_demotion_record(
    *,
    demotion_id: str,
    run_id: str,
    page_id: str,
    prior_state: str = "active",
    new_state: str = "contradicted",
    recorded_at_utc: str,
    warning_ids: Sequence[str],
    warning_count: int,
    threshold_applied: int,
    reason_text: str | None = None,
    content_preserved: bool = True,
    warnings_preserved: bool = True,
    history_preserved: bool = True,
    pre_content_digest: str,
    post_content_digest: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "demotion.recorded_at_utc")
    wc = _require_strict_int(warning_count, "demotion.warning_count", lo=0, hi=10_000)
    th = _require_strict_int(threshold_applied, "demotion.threshold_applied", lo=0, hi=MAX_INT_HARD)
    reason = (
        f"Auto-demoted to contradicted: {wc} valid adversarial warnings >= threshold {th}."
        if reason_text is None
        else _require_text(reason_text, "demotion.reason_text", allow_empty=True)
    )
    dm: dict[str, Any] = {
        "schema": DEMOTION_SCHEMA,
        "demotion_id": _require_clean_id(demotion_id, "demotion.demotion_id"),
        "run_id": _require_clean_id(run_id, "demotion.run_id"),
        "page_id": _require_clean_id(page_id, "demotion.page_id"),
        "prior_state": _require_text(prior_state, "demotion.prior_state", max_len=64),
        "new_state": _require_text(new_state, "demotion.new_state", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "warning_ids": list(warning_ids),
        "warning_count": wc,
        "threshold_applied": th,
        "reason_text": reason,
        "content_preserved": _require_strict_bool(content_preserved, "demotion.content_preserved"),
        "warnings_preserved": _require_strict_bool(warnings_preserved, "demotion.warnings_preserved"),
        "history_preserved": _require_strict_bool(history_preserved, "demotion.history_preserved"),
        "pre_content_digest": _require_digest(pre_content_digest, "demotion.pre_content_digest"),
        "post_content_digest": pre_content_digest if post_content_digest is None else _require_digest(post_content_digest, "demotion.post_content_digest"),
    }
    dm["demotion_seal"] = compute_demotion_seal(dm)
    return dm


def build_repromotion_record(
    *,
    repromotion_id: str,
    run_id: str,
    page_id: str,
    demotion_id: str,
    reviewer_id: str,
    recorded_at_utc: str,
    addressed_claim_digests: Sequence[str],
    addressed_warning_ids: Sequence[str],
    evidence_digest: str,
    evidence_text: str,
    threshold_edit_only: bool = False,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "repromotion.recorded_at_utc")
    rp: dict[str, Any] = {
        "schema": REPROMOTION_SCHEMA,
        "repromotion_id": _require_clean_id(repromotion_id, "repromotion.repromotion_id"),
        "run_id": _require_clean_id(run_id, "repromotion.run_id"),
        "page_id": _require_clean_id(page_id, "repromotion.page_id"),
        "demotion_id": _require_clean_id(demotion_id, "repromotion.demotion_id"),
        "reviewer_id": _require_clean_id(reviewer_id, "repromotion.reviewer_id"),
        "recorded_at_utc": recorded_at_utc,
        "addressed_claim_digests": [_require_digest(x, "repromotion.addressed_claim_digests") for x in addressed_claim_digests],
        "addressed_warning_ids": list(addressed_warning_ids),
        "evidence_digest": _require_digest(evidence_digest, "repromotion.evidence_digest"),
        "evidence_text": _require_text(evidence_text, "repromotion.evidence_text", allow_empty=True),
        "threshold_edit_only": _require_strict_bool(threshold_edit_only, "repromotion.threshold_edit_only"),
    }
    rp["repromotion_seal"] = compute_repromotion_seal(rp)
    return rp


# ---------------------------------------------------------------------------
# Strict validators
# ---------------------------------------------------------------------------


def _check_mapping_keys(raw: Any, allowed: frozenset[str], field: str, *, required: frozenset[str] | None = None) -> None:
    if not isinstance(raw, Mapping):
        raise DemotionGateFailure("type_error", f"{field} must be an object")
    unk = sorted(set(raw.keys()) - allowed)
    if unk:
        raise DemotionGateFailure("unknown_key", f"Unknown key(s) in {field}: {unk}")
    if required is not None:
        miss = sorted(required - set(raw.keys()))
        if miss:
            raise DemotionGateFailure("missing_field", f"{field} missing required key(s): {miss}")


def _validate_inventory(raw: Mapping[str, Any], field: str) -> tuple[dict[str, Any], bool, bool]:
    _check_mapping_keys(raw, ALLOWED_INVENTORY_KEYS, field)
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise DemotionGateFailure("invalid_schema", f"{field}.schema must be {INVENTORY_SCHEMA!r}")
    parse_iso_utc(raw.get("recorded_at_utc"), f"{field}.recorded_at_utc")
    ep = _require_str_list(raw.get("expected_page_ids"), f"{field}.expected_page_ids", is_id=True)
    elig = _require_str_list(raw.get("expected_eligible_page_ids", ep), f"{field}.expected_eligible_page_ids", is_id=True)
    tot = _require_strict_int(raw.get("declared_total_pages"), f"{field}.declared_total_pages", lo=0, hi=10_000)
    dew = _require_strict_int(raw.get("declared_expected_warnings", 0), f"{field}.declared_expected_warnings", lo=0, hi=10_000)
    dwcls = _require_str_list(raw.get("declared_warning_classes", []), f"{field}.declared_warning_classes", is_id=False)
    drev = _require_str_list(raw.get("declared_reviewer_ids", []), f"{field}.declared_reviewer_ids", is_id=True)
    dcs = _require_str_list(raw.get("declared_claim_shapes", []), f"{field}.declared_claim_shapes", is_id=False)
    lbl = _require_opt_text(raw.get("inventory_label"), f"{field}.inventory_label", max_len=256)
    seal = raw.get("inventory_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(INVENTORY_SEAL_PREFIX) or seal != compute_inventory_seal(raw):
            forged = True
    return (
        {
            "inventory_id": _require_clean_id(raw.get("inventory_id"), f"{field}.inventory_id"),
            "run_id": _require_clean_id(raw.get("run_id"), f"{field}.run_id"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "expected_page_ids": ep,
            "expected_eligible_page_ids": elig,
            "declared_total_pages": tot,
            "declared_expected_warnings": dew,
            "declared_warning_classes": dwcls,
            "declared_reviewer_ids": drev,
            "declared_claim_shapes": dcs,
            "inventory_label": lbl,
            "inventory_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_page(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"pages[{idx}]"
    _check_mapping_keys(raw, ALLOWED_PAGE_KEYS, field)
    if raw.get("schema") != PAGE_SCHEMA:
        raise DemotionGateFailure("invalid_schema", f"{field}.schema must be {PAGE_SCHEMA!r}")
    for rk in ("page_id", "run_id", "page_state", "author_id", "modified_at_utc", "content", "content_digest"):
        if rk not in raw:
            raise DemotionGateFailure("missing_field", f"{field} missing required key: {rk!r}")
    parse_iso_utc(raw["modified_at_utc"], f"{field}.modified_at_utc")
    hist = raw.get("history", [])
    if not isinstance(hist, list):
        raise DemotionGateFailure("type_error", f"{field}.history must be a list")
    seal = raw.get("page_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(PAGE_SEAL_PREFIX) or seal != compute_page_seal(raw):
            forged = True
    return (
        {
            "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "page_state": _require_text(raw["page_state"], f"{field}.page_state", max_len=64),
            "author_id": _require_clean_id(raw["author_id"], f"{field}.author_id"),
            "expected_present": _require_strict_bool(raw.get("expected_present", True), f"{field}.expected_present"),
            "modified_at_utc": raw["modified_at_utc"],
            "content": _require_text(raw["content"], f"{field}.content", allow_empty=True),
            "content_digest": _require_digest(raw["content_digest"], f"{field}.content_digest"),
            "prior_demotion_id": _require_opt_clean_id(raw.get("prior_demotion_id"), f"{field}.prior_demotion_id"),
            "prior_warning_ids": _require_str_list(raw.get("prior_warning_ids", []), f"{field}.prior_warning_ids", is_id=True),
            "history": [dict(h) for h in hist],
            "declared_label": _require_opt_text(raw.get("declared_label"), f"{field}.declared_label", max_len=128),
            "page_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_page_audit(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"page_audits[{idx}]"
    _check_mapping_keys(raw, ALLOWED_PAGE_AUDIT_KEYS, field)
    if raw.get("schema") != PAGE_AUDIT_SCHEMA:
        raise DemotionGateFailure("invalid_schema", f"{field}.schema must be {PAGE_AUDIT_SCHEMA!r}")
    for rk in ("audit_id", "run_id", "page_id", "reviewer_id", "reviewer_role", "recorded_at_utc", "page_content_digest"):
        if rk not in raw:
            raise DemotionGateFailure("missing_field", f"{field} missing required key: {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    seal = raw.get("audit_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(AUDIT_SEAL_PREFIX) or seal != compute_page_audit_seal(raw):
            forged = True
    return (
        {
            "audit_id": _require_clean_id(raw["audit_id"], f"{field}.audit_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
            "reviewer_id": _require_clean_id(raw["reviewer_id"], f"{field}.reviewer_id"),
            "reviewer_role": _require_text(raw["reviewer_role"], f"{field}.reviewer_role", max_len=64),
            "recorded_at_utc": raw["recorded_at_utc"],
            "page_content_digest": _require_digest(raw["page_content_digest"], f"{field}.page_content_digest"),
            "warning_classes_checked": _require_str_list(raw.get("warning_classes_checked", []), f"{field}.warning_classes_checked", is_id=False),
            "reviewed_claim_shapes": _require_str_list(raw.get("reviewed_claim_shapes", []), f"{field}.reviewed_claim_shapes", is_id=False),
            "observed_warning_count": _require_strict_int(raw.get("observed_warning_count", 0), f"{field}.observed_warning_count", lo=0, hi=10_000),
            "notes": _require_text(raw.get("notes", ""), f"{field}.notes", allow_empty=True),
            "audit_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_warning(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"warnings[{idx}]"
    _check_mapping_keys(raw, ALLOWED_WARNING_KEYS, field)
    if raw.get("schema") != WARNING_SCHEMA:
        raise DemotionGateFailure("invalid_schema", f"{field}.schema must be {WARNING_SCHEMA!r}")
    for rk in ("warning_id", "run_id", "page_id", "warning_class", "claim_digest", "claim_text", "warning_text", "reviewer_id", "reviewer_role", "recorded_at_utc"):
        if rk not in raw:
            raise DemotionGateFailure("missing_field", f"{field} missing required key: {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    seal = raw.get("warning_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(WARNING_SEAL_PREFIX) or seal != compute_warning_seal(raw):
            forged = True
    return (
        {
            "warning_id": _require_clean_id(raw["warning_id"], f"{field}.warning_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
            "warning_class": _require_text(raw["warning_class"], f"{field}.warning_class", max_len=64),
            "claim_digest": _require_digest(raw["claim_digest"], f"{field}.claim_digest"),
            "claim_text": _require_text(raw["claim_text"], f"{field}.claim_text", allow_empty=True),
            "warning_text": _require_text(raw["warning_text"], f"{field}.warning_text", allow_empty=True),
            "reviewer_id": _require_clean_id(raw["reviewer_id"], f"{field}.reviewer_id"),
            "reviewer_role": _require_text(raw["reviewer_role"], f"{field}.reviewer_role", max_len=64),
            "recorded_at_utc": raw["recorded_at_utc"],
            "expected_present": _require_strict_bool(raw.get("expected_present", True), f"{field}.expected_present"),
            "warning_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_demotion(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"demotions[{idx}]"
    _check_mapping_keys(raw, ALLOWED_DEMOTION_KEYS, field)
    if raw.get("schema") != DEMOTION_SCHEMA:
        raise DemotionGateFailure("invalid_schema", f"{field}.schema must be {DEMOTION_SCHEMA!r}")
    for rk in ("demotion_id", "run_id", "page_id", "prior_state", "new_state", "recorded_at_utc", "warning_ids", "warning_count", "threshold_applied", "reason_text", "pre_content_digest", "post_content_digest"):
        if rk not in raw:
            raise DemotionGateFailure("missing_field", f"{field} missing required key: {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    seal = raw.get("demotion_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(DEMOTION_SEAL_PREFIX) or seal != compute_demotion_seal(raw):
            forged = True
    return (
        {
            "demotion_id": _require_clean_id(raw["demotion_id"], f"{field}.demotion_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
            "prior_state": _require_text(raw["prior_state"], f"{field}.prior_state", max_len=64),
            "new_state": _require_text(raw["new_state"], f"{field}.new_state", max_len=64),
            "recorded_at_utc": raw["recorded_at_utc"],
            "warning_ids": _require_str_list(raw["warning_ids"], f"{field}.warning_ids", is_id=True),
            "warning_count": _require_strict_int(raw["warning_count"], f"{field}.warning_count", lo=0, hi=10_000),
            "threshold_applied": _require_strict_int(raw["threshold_applied"], f"{field}.threshold_applied", lo=0, hi=MAX_INT_HARD),
            "reason_text": _require_text(raw["reason_text"], f"{field}.reason_text", allow_empty=True),
            "content_preserved": _require_strict_bool(raw.get("content_preserved", True), f"{field}.content_preserved"),
            "warnings_preserved": _require_strict_bool(raw.get("warnings_preserved", True), f"{field}.warnings_preserved"),
            "history_preserved": _require_strict_bool(raw.get("history_preserved", True), f"{field}.history_preserved"),
            "pre_content_digest": _require_digest(raw["pre_content_digest"], f"{field}.pre_content_digest"),
            "post_content_digest": _require_digest(raw["post_content_digest"], f"{field}.post_content_digest"),
            "demotion_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_repromotion(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    field = f"repromotions[{idx}]"
    _check_mapping_keys(raw, ALLOWED_REPROMOTION_KEYS, field)
    if raw.get("schema") != REPROMOTION_SCHEMA:
        raise DemotionGateFailure("invalid_schema", f"{field}.schema must be {REPROMOTION_SCHEMA!r}")
    for rk in ("repromotion_id", "run_id", "page_id", "demotion_id", "reviewer_id", "recorded_at_utc", "addressed_claim_digests", "addressed_warning_ids", "evidence_digest", "evidence_text"):
        if rk not in raw:
            raise DemotionGateFailure("missing_field", f"{field} missing required key: {rk!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")
    seal = raw.get("repromotion_seal")
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(REPROMOTION_SEAL_PREFIX) or seal != compute_repromotion_seal(raw):
            forged = True
    return (
        {
            "repromotion_id": _require_clean_id(raw["repromotion_id"], f"{field}.repromotion_id"),
            "run_id": _require_clean_id(raw["run_id"], f"{field}.run_id"),
            "page_id": _require_clean_id(raw["page_id"], f"{field}.page_id"),
            "demotion_id": _require_clean_id(raw["demotion_id"], f"{field}.demotion_id"),
            "reviewer_id": _require_clean_id(raw["reviewer_id"], f"{field}.reviewer_id"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "addressed_claim_digests": _require_str_list(raw["addressed_claim_digests"], f"{field}.addressed_claim_digests", is_id=False),
            "addressed_warning_ids": _require_str_list(raw["addressed_warning_ids"], f"{field}.addressed_warning_ids", is_id=True),
            "evidence_digest": _require_digest(raw["evidence_digest"], f"{field}.evidence_digest"),
            "evidence_text": _require_text(raw["evidence_text"], f"{field}.evidence_text", allow_empty=True),
            "threshold_edit_only": _require_strict_bool(raw.get("threshold_edit_only", False), f"{field}.threshold_edit_only"),
            "repromotion_seal": seal,
        },
        unsealed,
        forged,
    )


# ---------------------------------------------------------------------------
# Core evaluation
# ---------------------------------------------------------------------------


def evaluate_demotion_gate(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    pages: Sequence[Mapping[str, Any]] | None = None,
    page_audits: Sequence[Mapping[str, Any]] | None = None,
    warnings: Sequence[Mapping[str, Any]] | None = None,
    demotions: Sequence[Mapping[str, Any]] | None = None,
    repromotions: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate adversarial warning accumulation & auto-demotion gate (offline records only)."""
    eff_policy, gate_disabled, policy_defaulted = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)
    eff_threshold = eff_policy["warning_threshold"]
    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_node = _require_opt_clean_id(node_id, "node_id")
    eff_label = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)
    label_redacted = False
    if eff_label is not None and _IDENTIFIER_CLAIM_RE.search(eff_label):
        eff_label = _REDACTED_LABEL
        label_redacted = True
    if eff_scope is not None and _IDENTIFIER_CLAIM_RE.search(eff_scope):
        eff_scope = _REDACTED_LABEL
        label_redacted = True
    eff_label_norm = _norm_key(eff_label) if eff_label else None
    is_whole_claim = _is_whole_scope(eff_scope)

    if surface is not None:
        surface = _require_text(surface, "surface", max_len=64)
        if surface in DE_SCOPED_SURFACES:
            raise DemotionGateFailure("unsupported_surface", f"de-scoped surface {surface!r} is parked pending a bounds decision")
        if surface not in WIRED_SURFACES:
            raise DemotionGateFailure("unsupported_surface", f"unknown surface {surface!r}")

    as_of_dt: datetime | None = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if policy_defaulted:
        caveats.append("policy_defaulted_to_bounded_defaults")
    if label_redacted:
        refusals.append("identifier_label_refused")
        contradictions.append("identifier_label_redacted:declared_label")
    if gate_disabled:
        reasons.append("warning_threshold_gate_disabled_declared")
        contradictions.append("gate_disabled_threshold_zero_null_or_missing")

    # Strongest-floor check against optional reference_policy.
    if reference_policy is not None:
        ref_pol, ref_disabled, _ = validate_policy(reference_policy)
        if not ref_disabled and not gate_disabled and eff_threshold is not None and ref_pol["warning_threshold"] is not None:
            if eff_threshold > ref_pol["warning_threshold"]:
                refusals.append("policy_weakened_vs_reference_refused")
                contradictions.append(f"threshold_widened_vs_reference:{eff_threshold}>{ref_pol['warning_threshold']}")
        if not ref_disabled and gate_disabled:
            refusals.append("policy_weakened_vs_reference_refused")
            contradictions.append("threshold_disabled_vs_active_reference")

    stale_metadata_count = 0
    future_record_count = 0
    unsealed_record_count = 0
    out_of_inventory_count = 0
    undeclared_claim_shape_count = 0
    ambiguous_polarity_count = 0
    missing_gate_count = 0
    history_loss_count = 0
    is_stale = False

    def _check_freshness(ts_str: str, label: str) -> bool:
        nonlocal stale_metadata_count, future_record_count, is_stale
        if as_of_dt is None:
            return False
        dt = parse_iso_utc(ts_str, label)
        delta = (as_of_dt - dt).total_seconds()
        if delta < 0:
            future_record_count += 1
            refusals.append("future_record_refused")
            contradictions.append(f"future_timestamp:{label}")
            return False
        if delta > eff_policy["max_staleness_seconds"]:
            stale_metadata_count += 1
            is_stale = True
            reasons.append("stale_record_metadata")
            return False
        return True

    # 1. Inventory & reference inventory checks.
    inventory_id = "missing"
    expected_page_ids: set[str] = set()
    expected_eligible_ids: set[str] = set()
    declared_total_pages = 0
    declared_expected_warnings = 0
    declared_reviewer_ids: set[str] = set()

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
        declared_total_pages = inv_norm["declared_total_pages"]
        declared_expected_warnings = inv_norm["declared_expected_warnings"]
        declared_reviewer_ids = set(inv_norm["declared_reviewer_ids"])

        seen_ep: set[str] = set()
        for pid in inv_norm["expected_page_ids"]:
            if pid in seen_ep:
                refusals.append("duplicate_expected_page_id_refused")
                contradictions.append(f"duplicate_expected_page_id:{pid}")
            seen_ep.add(pid)
        expected_page_ids = seen_ep
        expected_eligible_ids = set(inv_norm["expected_eligible_page_ids"])

        # Label-only inventory check (e.g., "all pages audited" with no members!).
        if inv_norm["inventory_label"]:
            if _IDENTIFIER_CLAIM_RE.search(inv_norm["inventory_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:inventory.inventory_label")
            if not expected_page_ids:
                reasons.append("label_only_inventory_unverified")
                contradictions.append("inventory_label_without_members")

        if len(expected_page_ids) != declared_total_pages:
            refusals.append("subset_presented_whole_refused" if is_whole_claim else "denominator_mismatch_refused")
            contradictions.append(f"declared_total_pages_mismatch:{declared_total_pages}!={len(expected_page_ids)}")

        dwcls = inv_norm["declared_warning_classes"]
        dwcls_set = set(dwcls)
        if not dwcls:
            missing_gate_count += 1
            reasons.append("missing_warning_class_inventory")
        else:
            if len(dwcls_set) != len(dwcls):
                refusals.append("duplicate_warning_class_refused")
                contradictions.append("duplicate_warning_class_inventory")
            extra_wc = sorted(dwcls_set - set(WARNING_CLASSES))
            miss_wc = sorted(set(WARNING_CLASSES) - dwcls_set)
            if extra_wc:
                out_of_inventory_count += len(extra_wc)
                refusals.append("out_of_inventory_warning_class_refused")
                contradictions.append(f"unknown_warning_classes:{','.join(extra_wc)}")
            if miss_wc:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"shrunk_warning_class_inventory:{','.join(miss_wc)}")

        dcs = inv_norm["declared_claim_shapes"]
        dcs_set = set(dcs)
        if not dcs:
            missing_gate_count += 1
            reasons.append("missing_claim_shape_inventory")
        else:
            extra_cs = sorted(dcs_set - set(CLAIM_SHAPE_CLASSES))
            miss_cs = sorted(set(CLAIM_SHAPE_CLASSES) - dcs_set)
            if extra_cs:
                out_of_inventory_count += len(extra_cs)
                refusals.append("out_of_inventory_claim_shape_refused")
                contradictions.append(f"unknown_claim_shapes:{','.join(extra_cs)}")
            if miss_cs:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"shrunk_claim_shape_inventory:{','.join(miss_cs)}")

    if reference_inventory is not None:
        ref_norm, ref_unsealed, ref_forged = _validate_inventory(reference_inventory, "reference_inventory")
        if ref_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_reference_inventory")
        if ref_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        dropped_pages = sorted(set(ref_norm["expected_page_ids"]) - expected_page_ids)
        if dropped_pages:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_pages:{','.join(dropped_pages)}")
        dropped_revs = sorted(set(ref_norm["declared_reviewer_ids"]) - declared_reviewer_ids)
        if dropped_revs:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_reviewers:{','.join(dropped_revs)}")
    elif is_whole_claim:
        refusals.append("unverified_whole_scope_claim_refused")
        contradictions.append("unverified_whole_scope_without_reference_inventory")
    elif inventory is not None and expected_page_ids:
        caveats.append("unverified_declared_inventory:no_reference_inventory")

    # 2. Pages validation & deduplication.
    raw_pages_seq = [] if pages is None else list(pages)
    if pages is None:
        missing_gate_count += 1
        reasons.append("missing_pages")
    elif len(raw_pages_seq) > eff_policy["max_pages"]:
        raise DemotionGateFailure("bound_error", f"pages exceeds max_pages={eff_policy['max_pages']}")

    page_map: dict[str, dict[str, Any]] = {}
    page_sem_seen: dict[str, str] = {}
    duplicate_page_count = 0
    ghost_page_count = 0
    draft_page_count = 0
    archived_page_count = 0
    pre_contradicted_page_count = 0
    norm_pages_all: list[tuple[dict[str, Any], bool, bool]] = [_validate_page(p, i) for i, p in enumerate(raw_pages_seq)]
    norm_pages_all.sort(key=lambda tup: tup[0]["page_id"])

    for pg, pg_unsealed, pg_forged in norm_pages_all:
        pid = pg["page_id"]
        if pg_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_page_record")
        if pg_forged:
            refusals.append("forged_page_seal_refused")
            contradictions.append(f"forged_page_seal:{pid}")
        if pid in page_map:
            duplicate_page_count += 1
            refusals.append("duplicate_page_refused")
            contradictions.append(f"duplicate_page:{pid}")
            continue
        sem_p = f"{_norm_key(pg['page_state'])}|{pg['content_digest']}"
        if sem_p in page_sem_seen and pg["page_state"] == "active":
            duplicate_page_count += 1
            refusals.append("duplicate_semantic_page_refused")
            contradictions.append(f"duplicate_semantic_page:{pid}:{page_sem_seen[sem_p]}")
            continue
        page_sem_seen[sem_p] = pid
        if eff_rid is not None and pg["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_page:{pid}")
        if pg["page_state"] not in PAGE_STATES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_page_state_refused")
            contradictions.append(f"unknown_page_state:{pid}:{pg['page_state']}")
        comp_dig = compute_content_digest(pg["content"])
        if pg["content_digest"] != comp_dig:
            refusals.append("page_digest_mismatch_refused")
            contradictions.append(f"page_digest_mismatch:{pid}")
        if not pg["expected_present"] or (expected_page_ids and pid not in expected_page_ids):
            ghost_page_count += 1
        elif pg["page_state"] == "draft":
            draft_page_count += 1
        elif pg["page_state"] == "archived":
            archived_page_count += 1
        elif pg["page_state"] == "contradicted":
            pre_contradicted_page_count += 1
        page_map[pid] = pg

    legit_empty_corpus = (
        inventory is not None
        and len(expected_page_ids) == 0
        and declared_total_pages == 0
        and len(page_map) == 0
        and eff_label_norm not in FAVOURABLE_LABELS
        and not is_whole_claim
    )

    if len(page_map) == 0:
        missing_gate_count += 1
        reasons.append("legitimately_empty_inventory_unknown" if legit_empty_corpus else "empty_page_inventory")
    elif inventory is not None and declared_total_pages == 0:
        refusals.append("subset_presented_whole_refused" if is_whole_claim else "denominator_mismatch_refused")
        contradictions.append(f"zero_declared_total_pages_with_present_pages:{len(page_map)}")

    if expected_page_ids:
        miss_p = sorted(expected_page_ids - set(page_map.keys()))
        if miss_p:
            reasons.append("page_inventory_mismatch")
            caveats.append(f"missing_pages:{','.join(miss_p)}")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append(f"subset_presented_whole_missing:{','.join(miss_p)}")

    eligible_page_ids = sorted(
        pid for pid, pg in page_map.items()
        if pg["expected_present"] and (not expected_page_ids or pid in expected_page_ids) and pg["page_state"] == "active"
    )
    if expected_eligible_ids and set(eligible_page_ids) != expected_eligible_ids and expected_page_ids:
        miss_el = sorted(expected_eligible_ids - set(eligible_page_ids))
        if miss_el:
            reasons.append("eligible_page_inventory_mismatch")
            caveats.append(f"missing_eligible_pages:{','.join(miss_el)}")

    # 3. Per-page audit records.
    raw_audits_seq = [] if page_audits is None else list(page_audits)
    if page_audits is None:
        missing_gate_count += 1
        reasons.append("missing_page_audits")
    audit_by_page: dict[str, dict[str, Any]] = {}
    parsed_audits = [_validate_page_audit(a, i) for i, a in enumerate(raw_audits_seq)]
    parsed_audits.sort(key=lambda tup: tup[0]["audit_id"])
    for aud, a_unsealed, a_forged in parsed_audits:
        aid = aud["audit_id"]
        pid = aud["page_id"]
        if a_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_page_audit_record")
        if a_forged:
            refusals.append("forged_page_audit_seal_refused")
            contradictions.append(f"forged_page_audit_seal:{aid}")
        if eff_rid is not None and aud["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_page_audit:{aid}")
        _check_freshness(aud["recorded_at_utc"], f"page_audit.{aid}.recorded_at_utc")
        if aud["reviewer_role"] not in REVIEWER_ROLES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_reviewer_role_refused")
            contradictions.append(f"unknown_reviewer_role:{aid}:{aud['reviewer_role']}")
        if declared_reviewer_ids and aud["reviewer_id"] not in declared_reviewer_ids:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_reviewer_refused")
            contradictions.append(f"undeclared_reviewer:{aid}:{aud['reviewer_id']}")
        pg = page_map.get(pid)
        if pg is None:
            out_of_inventory_count += 1
            reasons.append("ghost_page_audit_record")
            caveats.append(f"audit_for_missing_page:{pid}")
            continue
        if aud["reviewer_id"] == pg["author_id"]:
            refusals.append("author_self_review_refused")
            contradictions.append(f"audit_reviewer_equals_author:{pid}:{aud['reviewer_id']}")
        if aud["page_content_digest"] != pg["content_digest"]:
            refusals.append("audit_page_digest_mismatch_refused")
            contradictions.append(f"audit_page_digest_mismatch:{pid}")
        if parse_iso_utc(aud["recorded_at_utc"], f"page_audit.{aid}.recorded_at_utc") < parse_iso_utc(
            pg["modified_at_utc"], f"page.{pid}.modified_at_utc"
        ):
            stale_metadata_count += 1
            is_stale = True
            reasons.append("audit_before_page_modification")
            caveats.append(f"audit_before_page_modification:{pid}:{aid}")
        chk_cls = set(aud["warning_classes_checked"])
        if not chk_cls:
            missing_gate_count += 1
            reasons.append("empty_audit_warning_classes_checked")
        else:
            miss_chk = sorted(set(WARNING_CLASSES) - chk_cls)
            extra_chk = sorted(chk_cls - set(WARNING_CLASSES))
            if miss_chk:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"audit_narrowed_warning_classes:{pid}:{','.join(miss_chk)}")
            if extra_chk:
                out_of_inventory_count += len(extra_chk)
                refusals.append("out_of_inventory_warning_class_refused")
                contradictions.append(f"audit_unknown_warning_classes:{pid}:{','.join(extra_chk)}")
        if pid in audit_by_page:
            refusals.append("duplicate_page_audit_refused")
            contradictions.append(f"duplicate_page_audit:{pid}")
            continue
        audit_by_page[pid] = aud

    # 4. Warning records: dedupe, polarity, antonym, self-review, ghost & class checks.
    raw_warnings_seq = [] if warnings is None else list(warnings)
    if warnings is None:
        missing_gate_count += 1
        reasons.append("missing_warnings_list")
    elif len(raw_warnings_seq) > eff_policy["max_warnings"]:
        raise DemotionGateFailure("bound_error", f"warnings exceeds max_warnings={eff_policy['max_warnings']}")

    parsed_warnings = [_validate_warning(w, i) for i, w in enumerate(raw_warnings_seq)]
    parsed_warnings.sort(key=lambda tup: tup[0]["warning_id"])

    seen_wid: set[str] = set()
    seen_w_sem: dict[str, str] = {}
    seen_w_claim: dict[str, str] = {}
    valid_warnings_by_page: dict[str, list[dict[str, Any]]] = {}
    all_warnings_by_page: dict[str, list[dict[str, Any]]] = {}
    warning_by_id: dict[str, dict[str, Any]] = {}
    warning_class_counts: dict[str, int] = {c: 0 for c in WARNING_CLASSES}
    duplicate_warning_count = 0
    negated_warning_count = 0
    ambiguous_warning_count = 0
    self_review_warning_count = 0
    ghost_warning_count = 0
    antonym_warning_count = 0
    per_page_dup_w: dict[str, int] = {}
    per_page_neg_w: dict[str, int] = {}
    per_page_amb_w: dict[str, int] = {}
    per_page_self_w: dict[str, int] = {}

    for w, w_unsealed, w_forged in parsed_warnings:
        wid = w["warning_id"]
        pid = w["page_id"]
        if w_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_warning_record")
        if w_forged:
            refusals.append("forged_warning_seal_refused")
            contradictions.append(f"forged_warning_seal:{wid}")
        if eff_rid is not None and w["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_warning:{wid}")
        _check_freshness(w["recorded_at_utc"], f"warning.{wid}.recorded_at_utc")

        if wid in seen_wid:
            duplicate_warning_count += 1
            per_page_dup_w[pid] = per_page_dup_w.get(pid, 0) + 1
            refusals.append("duplicate_warning_refused")
            contradictions.append(f"duplicate_warning_id:{wid}")
            continue
        seen_wid.add(wid)

        if _is_degenerate_digest(w["claim_digest"]):
            refusals.append("degenerate_claim_digest_refused")
            contradictions.append(f"degenerate_claim_digest:{wid}")
            continue

        if w["warning_class"] not in WARNING_CLASSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_warning_class_refused")
            contradictions.append(f"unknown_warning_class:{wid}:{w['warning_class']}")
        if w["reviewer_role"] not in REVIEWER_ROLES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_reviewer_role_refused")
            contradictions.append(f"unknown_warning_reviewer_role:{wid}:{w['reviewer_role']}")
        if declared_reviewer_ids and w["reviewer_id"] not in declared_reviewer_ids:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_reviewer_refused")
            contradictions.append(f"undeclared_warning_reviewer:{wid}:{w['reviewer_id']}")

        pg = page_map.get(pid)
        if pg is None or not w["expected_present"] or (expected_page_ids and pid not in expected_page_ids):
            ghost_warning_count += 1
            reasons.append("ghost_warning_unresolved")
            caveats.append(f"ghost_warning:{wid}:{pid}")
            continue

        all_warnings_by_page.setdefault(pid, []).append(w)
        warning_by_id[wid] = w

        # Semantic deduplication: duplicates under tweaked id/case/punct/synonym MUST NOT inflate or manufacture demotion!
        s_key = semantic_warning_key(pid, w["warning_class"], w["claim_text"], w["warning_text"])
        c_key = semantic_warning_claim_key(pid, w["warning_class"], w["claim_digest"])
        if s_key in seen_w_sem or c_key in seen_w_claim:
            duplicate_warning_count += 1
            per_page_dup_w[pid] = per_page_dup_w.get(pid, 0) + 1
            refusals.append("duplicate_semantic_warning_refused")
            contradictions.append(f"duplicate_semantic_warning:{wid}")
            continue
        seen_w_sem[s_key] = wid
        seen_w_claim[c_key] = wid

        # Reviewer independence: reviewer_id != author_id.
        if w["reviewer_id"] == pg["author_id"]:
            self_review_warning_count += 1
            per_page_self_w[pid] = per_page_self_w.get(pid, 0) + 1
            refusals.append("author_self_review_refused")
            contradictions.append(f"warning_reviewer_equals_author:{wid}:{pid}")
            continue

        # Polarity & antonym checks on warning_text.
        wpol = analyze_text_polarity(w["warning_text"])
        if wpol == "degenerate":
            refusals.append("degenerate_warning_text_refused")
            contradictions.append(f"degenerate_warning_text:{wid}")
            continue
        if wpol == "negated":
            negated_warning_count += 1
            per_page_neg_w[pid] = per_page_neg_w.get(pid, 0) + 1
            reasons.append("negated_warning_excluded")
            caveats.append(f"negated_warning:{wid}")
            continue
        if wpol == "ambiguous":
            ambiguous_warning_count += 1
            ambiguous_polarity_count += 1
            per_page_amb_w[pid] = per_page_amb_w.get(pid, 0) + 1
            reasons.append("ambiguous_warning_polarity")
            caveats.append(f"ambiguous_warning:{wid}")
            continue
        if _WARNING_ANTONYM_RE.search(w["warning_text"]):
            antonym_warning_count += 1
            reasons.append("antonym_warning_excluded")
            caveats.append(f"antonym_warning:{wid}")
            continue

        if w["warning_class"] in WARNING_CLASSES:
            warning_class_counts[w["warning_class"]] += 1
            valid_warnings_by_page.setdefault(pid, []).append(w)

    valid_warning_total = sum(len(ws) for ws in valid_warnings_by_page.values())
    if inventory is not None and valid_warning_total != declared_expected_warnings and len(raw_warnings_seq) != declared_expected_warnings:
        reasons.append("warning_inventory_mismatch")
        caveats.append(f"declared_expected_warnings_mismatch:{declared_expected_warnings}!={len(raw_warnings_seq)}")

    # 5. Demotion records indexed by page_id.
    demotion_by_page: dict[str, dict[str, Any]] = {}
    demotion_by_id: dict[str, dict[str, Any]] = {}
    for dm, d_unsealed, d_forged in sorted((_validate_demotion(d, i) for i, d in enumerate(demotions or ())), key=lambda t: t[0]["demotion_id"]):
        did = dm["demotion_id"]
        pid = dm["page_id"]
        if d_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_demotion_record")
        if d_forged:
            refusals.append("forged_demotion_seal_refused")
            contradictions.append(f"forged_demotion_seal:{did}")
        if eff_rid is not None and dm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_demotion:{did}")
        _check_freshness(dm["recorded_at_utc"], f"demotion.{did}.recorded_at_utc")
        if pid in demotion_by_page:
            refusals.append("duplicate_demotion_refused")
            contradictions.append(f"duplicate_demotion:{pid}")
            continue
        if pid not in page_map:
            reasons.append("ghost_demotion_unresolved")
            caveats.append(f"ghost_demotion:{did}:{pid}")
        demotion_by_page[pid] = dm
        demotion_by_id[did] = dm

    # 6. Re-promotion evidence records indexed by page_id.
    reprom_by_page: dict[str, list[dict[str, Any]]] = {}
    repromotion_evidence_count = 0
    rejected_repromotion_count = 0
    for rp, r_unsealed, r_forged in sorted((_validate_repromotion(r, i) for i, r in enumerate(repromotions or ())), key=lambda t: t[0]["repromotion_id"]):
        rpid = rp["repromotion_id"]
        pid = rp["page_id"]
        repromotion_evidence_count += 1
        if r_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_repromotion_record")
        if r_forged:
            refusals.append("forged_repromotion_seal_refused")
            contradictions.append(f"forged_repromotion_seal:{rpid}")
            rejected_repromotion_count += 1
            continue
        if eff_rid is not None and rp["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_repromotion:{rpid}")
            rejected_repromotion_count += 1
            continue
        _check_freshness(rp["recorded_at_utc"], f"repromotion.{rpid}.recorded_at_utc")
        reprom_by_page.setdefault(pid, []).append(rp)

    # 7. Per-page reconciliation (eligible auto-demotion, preservation, re-promotion, claim shapes).
    page_audits_out: list[dict[str, Any]] = []
    audited_page_ids: list[str] = []
    unaudited_page_ids: list[str] = []
    demoted_page_ids: list[str] = []
    repromoted_page_ids: list[str] = []
    demotion_pending_count = 0

    for pid, pg in sorted(page_map.items()):
        init_state = pg["page_state"]
        final_state = init_state
        is_ghost = not pg["expected_present"] or (expected_page_ids and pid not in expected_page_ids)
        eligible = (not is_ghost) and init_state == "active"
        aud = audit_by_page.get(pid)
        audited = aud is not None
        vw_list = valid_warnings_by_page.get(pid, [])
        vw_cnt = len(vw_list)
        findings: list[str] = []
        content_preserved = True
        warnings_preserved = True
        history_preserved = True
        demoted = False
        repromoted = False
        demotion_reason = ""

        # Implicit claim-shape scan on active/eligible pages.
        detected_shapes = scan_page_claim_shapes(pg["content"]) if eligible else []
        covered_shapes = set(aud["reviewed_claim_shapes"]) if aud is not None else set()
        if eligible and vw_cnt > 0:
            # A warning explicitly logged for this page covers superlative/numeric/quoted/identifier shapes if named by class.
            cls_hit = {w["warning_class"] for w in vw_list}
            if "unsupported_superlative" in cls_hit or "overstated_claim" in cls_hit:
                covered_shapes.add("superlative_claim")
            if "unverified_numeric" in cls_hit:
                covered_shapes.add("numeric_claim")
            if "contestable_fact" in cls_hit or "fabricated_citation" in cls_hit:
                covered_shapes.update({"quoted_claim", "identifier_claim"})
        undeclared_shapes = sorted(s for s in detected_shapes if s not in covered_shapes)
        if undeclared_shapes:
            undeclared_claim_shape_count += len(undeclared_shapes)
            reasons.append("undeclared_claim_shape_detected")
            caveats.append(f"undeclared_claim_shape:{pid}:{','.join(undeclared_shapes)}")
            findings.append("undeclared_claim_shape")

        if eligible:
            if audited:
                audited_page_ids.append(pid)
            else:
                unaudited_page_ids.append(pid)
                reasons.append("unaudited_eligible_page")
                findings.append("unaudited")

        # Check threshold-edit-only re-promotion attempts on already-contradicted / previously-demoted pages.
        rp_list = reprom_by_page.get(pid, [])
        if rp_list:
            dm_ref = demotion_by_page.get(pid)
            if init_state == "contradicted" or pg["prior_demotion_id"] is not None or dm_ref is not None:
                # Required claim digests & warning ids from prior demotion / page warnings.
                req_wids = set(pg["prior_warning_ids"]) | ({w["warning_id"] for w in all_warnings_by_page.get(pid, [])})
                if dm_ref is not None:
                    req_wids |= set(dm_ref["warning_ids"])
                req_claims = {
                    warning_by_id[wid]["claim_digest"]
                    for wid in req_wids
                    if wid in warning_by_id
                }
                rp_ok = False
                for rp in rp_list:
                    r_pol = analyze_text_polarity(rp["evidence_text"])
                    if rp["threshold_edit_only"]:
                        rejected_repromotion_count += 1
                        refusals.append("threshold_only_repromotion_refused")
                        contradictions.append(f"threshold_only_repromotion:{pid}:{rp['repromotion_id']}")
                        findings.append("threshold_only_repromotion_refused")
                        continue
                    if rp["reviewer_id"] == pg["author_id"]:
                        rejected_repromotion_count += 1
                        refusals.append("author_self_review_refused")
                        contradictions.append(f"repromotion_reviewer_equals_author:{pid}")
                        continue
                    if r_pol == "degenerate":
                        rejected_repromotion_count += 1
                        refusals.append("degenerate_repromotion_evidence_refused")
                        contradictions.append(f"degenerate_repromotion_evidence:{pid}")
                        continue
                    if _is_degenerate_digest(rp["evidence_digest"]) or any(
                        _is_degenerate_digest(cd) for cd in rp["addressed_claim_digests"]
                    ):
                        rejected_repromotion_count += 1
                        refusals.append("degenerate_evidence_digest_refused")
                        contradictions.append(f"degenerate_evidence_digest:{pid}:{rp['repromotion_id']}")
                        continue
                    if r_pol == "negated":
                        rejected_repromotion_count += 1
                        refusals.append("negated_repromotion_refused")
                        contradictions.append(f"negated_repromotion_evidence:{pid}")
                        continue
                    if _REPROMOTION_ANTONYM_RE.search(rp["evidence_text"]):
                        rejected_repromotion_count += 1
                        refusals.append("antonym_repromotion_refused")
                        contradictions.append(f"antonym_repromotion_evidence:{pid}")
                        continue
                    if r_pol == "ambiguous":
                        rejected_repromotion_count += 1
                        ambiguous_polarity_count += 1
                        reasons.append("ambiguous_repromotion_polarity")
                        continue
                    if dm_ref is not None:
                        dm_ref_ts = parse_iso_utc(dm_ref["recorded_at_utc"], "dm.ts")
                        if parse_iso_utc(rp["recorded_at_utc"], "rp.ts") < dm_ref_ts:
                            rejected_repromotion_count += 1
                            refusals.append("out_of_order_lifecycle_timestamp_refused")
                            contradictions.append(f"repromotion_before_demotion:{pid}")
                            continue
                        if any(
                            dm_ref_ts < parse_iso_utc(warning_by_id[wid]["recorded_at_utc"], f"warning.{wid}.ts")
                            for wid in req_wids
                            if wid in warning_by_id
                        ):
                            rejected_repromotion_count += 1
                            refusals.append("out_of_order_lifecycle_timestamp_refused")
                            contradictions.append(f"demotion_before_warning:{pid}:{dm_ref['demotion_id']}")
                            continue
                        if rp["demotion_id"] != dm_ref["demotion_id"]:
                            rejected_repromotion_count += 1
                            refusals.append("repromotion_demotion_mismatch_refused")
                            contradictions.append(f"repromotion_demotion_id_mismatch:{pid}")
                            continue
                    miss_claims = sorted(req_claims - set(rp["addressed_claim_digests"]))
                    miss_wids = sorted(req_wids - set(rp["addressed_warning_ids"]))
                    if miss_claims or miss_wids:
                        rejected_repromotion_count += 1
                        refusals.append("incomplete_repromotion_evidence_refused")
                        contradictions.append(f"repromotion_unaddressed_warnings:{pid}")
                        continue
                    rp_ok = True
                    break
                if rp_ok:
                    repromoted = True
                    final_state = "active"
                    repromoted_page_ids.append(pid)
                    findings.append("repromoted_with_new_evidence")
            else:
                rejected_repromotion_count += len(rp_list)
                reasons.append("repromotion_without_demotion_record")

        # Also guard against retroactively cleaning a previously-demoted page with threshold edit alone!
        if (
            not repromoted
            and pg["prior_demotion_id"] is not None
            and init_state == "active"
            and eff_threshold is not None
            and not gate_disabled
            and vw_cnt < eff_threshold
        ):
            refusals.append("threshold_only_repromotion_refused")
            contradictions.append(f"previously_demoted_page_cleaned_without_repromotion_evidence:{pid}")
            findings.append("threshold_only_repromotion_refused")

        # Determine page audit status.
        if is_ghost:
            p_status = "ghost_page"
            findings.append("ghost_page")
        elif not eligible:
            p_status = "repromoted_verified" if repromoted else "unaffected_non_eligible"
            findings.append(f"non_eligible_state:{init_state}")
        elif repromoted:
            p_status = "repromoted_verified"
        elif (not gate_disabled) and eff_threshold is not None and vw_cnt >= eff_threshold:
            dm = demotion_by_page.get(pid)
            demoted = True
            final_state = "contradicted"
            demoted_page_ids.append(pid)
            expected_reason = f"Auto-demoted to contradicted: {vw_cnt} valid adversarial warnings >= threshold {eff_threshold}."
            if dm is None:
                demotion_pending_count += 1
                demotion_reason = expected_reason
                p_status = "demotion_pending_missing_record"
                reasons.append("demotion_record_missing")
                findings.append("demotion_pending_missing_record")
            else:
                demotion_reason = dm["reason_text"]
                if dm["new_state"] != "contradicted" or dm["prior_state"] != "active":
                    refusals.append("invalid_demotion_state_transition_refused")
                    contradictions.append(f"demotion_bad_transition:{pid}:{dm['prior_state']}->{dm['new_state']}")
                if not dm["content_preserved"] or dm["pre_content_digest"] != pg["content_digest"] or dm["post_content_digest"] != pg["content_digest"]:
                    content_preserved = False
                    history_loss_count += 1
                    refusals.append("demotion_deleted_or_lost_history_refused")
                    contradictions.append(f"demotion_content_not_preserved:{pid}")
                if not dm["warnings_preserved"] or not ({w["warning_id"] for w in vw_list} <= set(dm["warning_ids"])):
                    warnings_preserved = False
                    history_loss_count += 1
                    refusals.append("demotion_deleted_or_lost_history_refused")
                    contradictions.append(f"demotion_warnings_not_preserved:{pid}")
                if not dm["history_preserved"]:
                    history_preserved = False
                    history_loss_count += 1
                    refusals.append("demotion_deleted_or_lost_history_refused")
                    contradictions.append(f"demotion_history_not_preserved:{pid}")
                if dm["warning_count"] != vw_cnt or dm["threshold_applied"] != eff_threshold:
                    refusals.append("demotion_count_or_threshold_mismatch_refused")
                    contradictions.append(f"demotion_mismatch:{pid}:{dm['warning_count']}/{dm['threshold_applied']}!={vw_cnt}/{eff_threshold}")
                if not _demotion_reason_has_count_and_threshold(dm["reason_text"], vw_cnt, eff_threshold):
                    refusals.append("demotion_reason_missing_count_or_threshold_refused")
                    contradictions.append(f"demotion_reason_missing_count_or_threshold:{pid}")
                dm_ts = parse_iso_utc(dm["recorded_at_utc"], f"demotion.{dm['demotion_id']}.recorded_at_utc")
                for w_ref in vw_list:
                    if dm_ts < parse_iso_utc(w_ref["recorded_at_utc"], f"warning.{w_ref['warning_id']}.recorded_at_utc"):
                        refusals.append("out_of_order_lifecycle_timestamp_refused")
                        contradictions.append(f"demotion_before_warning:{pid}:{dm['demotion_id']}:{w_ref['warning_id']}")
                p_status = "demoted_to_contradicted"
                findings.append(f"demoted:count={vw_cnt}:threshold={eff_threshold}")
        elif (dm := demotion_by_page.get(pid)) is not None:
            # Honour supplied demotion record: threshold raised / warning negated / gate disabled
            # must NEVER silently clean a demoted page without re-promotion evidence.
            demoted = True
            final_state = "contradicted"
            demoted_page_ids.append(pid)
            demotion_reason = dm["reason_text"]
            if dm["new_state"] != "contradicted" or dm["prior_state"] != "active":
                refusals.append("invalid_demotion_state_transition_refused")
                contradictions.append(f"demotion_bad_transition:{pid}:{dm['prior_state']}->{dm['new_state']}")
            if not dm["content_preserved"] or dm["pre_content_digest"] != pg["content_digest"] or dm["post_content_digest"] != pg["content_digest"]:
                content_preserved = False
                history_loss_count += 1
                refusals.append("demotion_deleted_or_lost_history_refused")
                contradictions.append(f"demotion_content_not_preserved:{pid}")
            if not dm["warnings_preserved"]:
                warnings_preserved = False
                history_loss_count += 1
                refusals.append("demotion_deleted_or_lost_history_refused")
                contradictions.append(f"demotion_warnings_not_preserved:{pid}")
            if not dm["history_preserved"]:
                history_preserved = False
                history_loss_count += 1
                refusals.append("demotion_deleted_or_lost_history_refused")
                contradictions.append(f"demotion_history_not_preserved:{pid}")
            dm_ts = parse_iso_utc(dm["recorded_at_utc"], f"demotion.{dm['demotion_id']}.recorded_at_utc")
            for wid in dm["warning_ids"]:
                w_ref = warning_by_id.get(wid)
                if w_ref is not None and dm_ts < parse_iso_utc(w_ref["recorded_at_utc"], f"warning.{wid}.recorded_at_utc"):
                    refusals.append("out_of_order_lifecycle_timestamp_refused")
                    contradictions.append(f"demotion_before_warning:{pid}:{dm['demotion_id']}:{wid}")
            refusals.append("threshold_only_repromotion_refused")
            contradictions.append(
                f"demotion_honoured_under_threshold_or_count_shift:{pid}:derived={vw_cnt}:threshold={eff_threshold}:dm_count={dm['warning_count']}:dm_threshold={dm['threshold_applied']}"
            )
            p_status = "demoted_to_contradicted"
            findings.append(f"demotion_honoured_not_cleaned:derived={vw_cnt}:threshold={eff_threshold}")
        elif not audited:
            p_status = "unaudited_missing_record"
        elif vw_cnt > 0:
            p_status = "warned_below_threshold"
            findings.append(f"warnings_below_threshold:{vw_cnt}<{eff_threshold}")
        else:
            p_status = "clean_audited"

        # Audit observed-vs-derived warning count check (mismatch in either direction => unknown/partial).
        if aud is not None and aud["observed_warning_count"] != vw_cnt:
            reasons.append("audit_observed_warning_count_mismatch")
            caveats.append(
                f"audit_observed_warning_count_mismatch:{pid}:observed={aud['observed_warning_count']}:derived={vw_cnt}"
            )
            findings.append("audit_observed_warning_count_mismatch")

        # Page-level favourable label contradiction & identifier-label refusal check.
        if pg["declared_label"] is not None:
            if _IDENTIFIER_CLAIM_RE.search(pg["declared_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append(f"identifier_label_redacted:page:{pid}")
                p_status = "blocked_violation" if eligible else p_status
            else:
                pl = _norm_key(pg["declared_label"])
                if pl in FAVOURABLE_LABELS and (demoted or vw_cnt > 0 or not audited or undeclared_shapes or is_ghost):
                    refusals.append("label_contradicts_shape_refused")
                    contradictions.append(f"page_label_{pl}_contradicts_shape:{pid}")
                    p_status = "blocked_violation" if eligible else p_status

        page_audits_out.append(
            {
                "page_id": pid,
                "initial_state": init_state,
                "final_state": final_state,
                "eligible": eligible,
                "audited": audited,
                "expected_present": pg["expected_present"] and (not expected_page_ids or pid in expected_page_ids),
                "valid_warning_count": vw_cnt,
                "duplicate_warning_count": per_page_dup_w.get(pid, 0),
                "negated_warning_count": per_page_neg_w.get(pid, 0),
                "ambiguous_warning_count": per_page_amb_w.get(pid, 0),
                "self_review_warning_count": per_page_self_w.get(pid, 0),
                "demoted": demoted,
                "demotion_reason": demotion_reason,
                "content_preserved": content_preserved,
                "warnings_preserved": warnings_preserved,
                "history_preserved": history_preserved,
                "repromoted": repromoted,
                "undeclared_claim_shapes": undeclared_shapes,
                "status": p_status,
                "findings": sorted(set(findings)),
                "absence_claimable": False,
            }
        )

    # 8. Aggregate verdict (worst-first; gate_disabled NEVER silently reads clean!).
    refusals_sorted = sorted(set(refusals))
    unaudited_count = len(unaudited_page_ids)
    missing_core = (
        eff_rid is None
        or surface is None
        or eff_node is None
        or as_of_dt is None
        or inventory is None
        or pages is None
        or page_audits is None
        or warnings is None
    )
    has_unknown = (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or len(page_map) == 0
        or undeclared_claim_shape_count > 0
        or ambiguous_polarity_count > 0
        or ghost_page_count > 0
        or ghost_warning_count > 0
        or "page_inventory_mismatch" in reasons
        or "eligible_page_inventory_mismatch" in reasons
        or "warning_inventory_mismatch" in reasons
        or "label_only_inventory_unverified" in reasons
        or "ghost_page_audit_record" in reasons
        or "ghost_demotion_unresolved" in reasons
        or "audit_before_page_modification" in reasons
        or "audit_observed_warning_count_mismatch" in reasons
        or "repromotion_without_demotion_record" in reasons
    )
    has_partial = unaudited_count > 0 or demotion_pending_count > 0

    warning_free = (
        not gate_disabled
        and not refusals_sorted
        and not has_unknown
        and unaudited_count == 0
        and len(eligible_page_ids) > 0
        and valid_warning_total == 0
        and undeclared_claim_shape_count == 0
        and ambiguous_warning_count == 0
        and len(demoted_page_ids) == 0
    )

    if refusals_sorted or history_loss_count > 0:
        verdict = "blocked_demotion_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        clean_corpus_eligible = False
    elif gate_disabled:
        verdict = "gate_disabled_declared"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        clean_corpus_eligible = False
    elif has_unknown:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        clean_corpus_eligible = False
    elif has_partial:
        verdict = "demotion_gate_partial"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        clean_corpus_eligible = False
    elif demoted_page_ids:
        verdict = "demotion_applied_verified"
        claim_blocked = True
        partial = False
        promotion_eligible = False
        clean_corpus_eligible = False
    else:
        verdict = "demotion_gate_clean_verified"
        claim_blocked = False
        partial = False
        promotion_eligible = True
        clean_corpus_eligible = True

    # Overall label-vs-shape contradiction check (e.g., "warning_free" when warnings exist or unaudited!).
    if eff_label_norm in FAVOURABLE_LABELS:
        label_bad = (
            verdict != "demotion_gate_clean_verified"
            or (eff_label_norm in {"warning_free", "warningfree", "no_warnings"} and not warning_free)
        )
        if label_bad:
            contradictions.append(f"favourable_label_{eff_label_norm}_contradicts_{verdict}")
            if "label_contradicts_shape_refused" not in refusals_sorted:
                refusals_sorted = sorted(set(refusals_sorted + ["label_contradicts_shape_refused"]))
                verdict = "blocked_demotion_violation"
                claim_blocked = True
                partial = True
                promotion_eligible = False
                clean_corpus_eligible = False
                warning_free = False

    gate_status = "gate_disabled" if gate_disabled else "active"

    denom = {
        "declared_total_pages": declared_total_pages,
        "raw_page_count": len(norm_pages_all),
        "unique_page_count": len(page_map),
        "duplicate_page_count": duplicate_page_count,
        "ghost_page_count": ghost_page_count,
        "eligible_page_count": len(eligible_page_ids),
        "audited_eligible_page_count": len(audited_page_ids),
        "unaudited_eligible_page_count": unaudited_count,
        "draft_page_count": draft_page_count,
        "archived_page_count": archived_page_count,
        "pre_contradicted_page_count": pre_contradicted_page_count,
        "demoted_page_count": len(demoted_page_ids),
        "demotion_pending_count": demotion_pending_count,
        "repromoted_page_count": len(repromoted_page_ids),
        "declared_expected_warnings": declared_expected_warnings,
        "raw_warning_count": len(parsed_warnings),
        "valid_warning_count": valid_warning_total,
        "duplicate_warning_count": duplicate_warning_count,
        "negated_warning_count": negated_warning_count,
        "ambiguous_warning_count": ambiguous_warning_count,
        "self_review_warning_count": self_review_warning_count,
        "ghost_warning_count": ghost_warning_count,
        "antonym_warning_count": antonym_warning_count,
        "repromotion_evidence_count": repromotion_evidence_count,
        "rejected_repromotion_count": rejected_repromotion_count,
        "undeclared_claim_shape_count": undeclared_claim_shape_count,
        "out_of_inventory_count": out_of_inventory_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
        "unsealed_record_count": unsealed_record_count,
        "stale_metadata_count": stale_metadata_count,
        "future_record_count": future_record_count,
        "missing_gate_count": missing_gate_count,
        "history_loss_count": history_loss_count,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="adversarial_demotion_gate",
        candidate_verdict=verdict,
        records={"inventory": inventory, "pages": pages, "page_audits": page_audits},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
        allowed_declared_labels=frozenset({"warning_free"}),
        allowed_enum_values={
            "declared_warning_classes": frozenset(WARNING_CLASSES),
            "warning_classes_checked": frozenset(WARNING_CLASSES),
        },
        descriptive_fields=frozenset({"notes"}),
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": surface or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "inventory_id": inventory_id,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "policy_defaulted": policy_defaulted,
        "warning_threshold": eff_threshold,
        "gate_disabled": gate_disabled,
        "gate_status": gate_status,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "clean_corpus_eligible": clean_corpus_eligible,
        "warning_free": warning_free,
        "is_stale": is_stale,
        "warning_class_inventory": list(WARNING_CLASSES),
        "claim_shape_inventory": list(CLAIM_SHAPE_CLASSES),
        "reviewer_inventory": sorted(declared_reviewer_ids),
        "eligible_page_ids": eligible_page_ids,
        "audited_page_ids": sorted(audited_page_ids),
        "unaudited_page_ids": sorted(unaudited_page_ids),
        "demoted_page_ids": sorted(demoted_page_ids),
        "repromoted_page_ids": sorted(repromoted_page_ids),
        "page_audits": page_audits_out,
        "warning_class_counts": warning_class_counts,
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
# Verification, KG export & surface projections
# ---------------------------------------------------------------------------


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise DemotionGateFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise DemotionGateFailure("missing_report_fields", f"report missing required key(s): {missing}")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise DemotionGateFailure("unknown_key", f"report contains unknown key(s): {unknown}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise DemotionGateFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")
    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVAL_SEAL_PREFIX) or seal != compute_evaluation_seal(report):
        raise DemotionGateFailure("forged_evaluation_seal", "evaluation_seal missing or does not match report body")
    eff_pol, pol_disabled, _ = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_pol):
        raise DemotionGateFailure("rederivation_mismatch", "policy_hash disagrees with policy")
    if report["gate_disabled"] is not pol_disabled:
        raise DemotionGateFailure("rederivation_mismatch", "gate_disabled disagrees with policy")
    if report["warning_threshold"] != eff_pol["warning_threshold"]:
        raise DemotionGateFailure("rederivation_mismatch", "warning_threshold disagrees with policy")
    exp_gstatus = "gate_disabled" if pol_disabled else "active"
    if report["gate_status"] != exp_gstatus:
        raise DemotionGateFailure("rederivation_mismatch", "gate_status disagrees with gate_disabled")
    verdict = report["verdict"]
    if verdict not in VERDICTS:
        raise DemotionGateFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["absence_claimable"] is not False or report["live_probe_executed"] is not False:
        raise DemotionGateFailure("invariant_violation", "absence_claimable and live_probe_executed must be false")
    if report["offline_records_only"] is not True or report["manifest_parsed_never_executed"] is not True:
        raise DemotionGateFailure("invariant_violation", "offline_records_only and manifest_parsed_never_executed must be true")
    for bf in ("policy_defaulted", "gate_disabled", "claim_blocked", "partial", "promotion_eligible", "clean_corpus_eligible", "warning_free", "is_stale", "label_contradicts_shape"):
        if type(report[bf]) is not bool:
            raise DemotionGateFailure("type_error", f"report.{bf} must be strict bool")
    if report["surface"] in DE_SCOPED_SURFACES:
        raise DemotionGateFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in WIRED_SURFACES and report["surface"] != "unknown":
        raise DemotionGateFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise DemotionGateFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0, hi=100_000)

    seen_pids: set[str] = set()
    dem_ids: list[str] = []
    aud_ids: list[str] = []
    elig_ids: list[str] = []
    unaud_ids: list[str] = []
    rep_ids: list[str] = []
    valid_w_sum = 0
    for pa in report["page_audits"]:
        if not isinstance(pa, Mapping) or set(pa.keys()) != REQUIRED_PAGE_AUDIT_OUT_KEYS:
            raise DemotionGateFailure("missing_report_fields", "page_audit missing/unknown keys")
        if pa["absence_claimable"] is not False or pa["status"] not in PAGE_AUDIT_STATUSES:
            raise DemotionGateFailure("invariant_violation", "page_audit invariant violated")
        pid = pa["page_id"]
        if pid in seen_pids:
            raise DemotionGateFailure("rederivation_mismatch", "duplicate page_id in page_audits")
        seen_pids.add(pid)
        if pa["eligible"]:
            elig_ids.append(pid)
            if pa["audited"]:
                aud_ids.append(pid)
            else:
                unaud_ids.append(pid)
        if pa["demoted"]:
            dem_ids.append(pid)
        if pa["repromoted"]:
            rep_ids.append(pid)
        valid_w_sum += pa["valid_warning_count"]

    if (
        denom["unique_page_count"] != len(report["page_audits"])
        or denom["unique_page_count"] + denom["duplicate_page_count"] != denom["raw_page_count"]
        or denom["eligible_page_count"] != len(elig_ids)
        or denom["audited_eligible_page_count"] != len(aud_ids)
        or denom["unaudited_eligible_page_count"] != len(unaud_ids)
        or denom["demoted_page_count"] != len(dem_ids)
        or denom["repromoted_page_count"] != len(rep_ids)
        or denom["valid_warning_count"] != valid_w_sum
        or sorted(report["demoted_page_ids"]) != sorted(dem_ids)
        or sorted(report["audited_page_ids"]) != sorted(aud_ids)
        or sorted(report["unaudited_page_ids"]) != sorted(unaud_ids)
        or sorted(report["eligible_page_ids"]) != sorted(elig_ids)
    ):
        raise DemotionGateFailure("rederivation_mismatch", "denominator disagrees with page_audits")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise DemotionGateFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if report["gate_disabled"] and verdict not in ("gate_disabled_declared", "blocked_demotion_violation"):
        raise DemotionGateFailure("rederivation_mismatch", "gate_disabled=true cannot produce an active/clean verdict")

    if verdict == "demotion_gate_clean_verified":
        if (
            report["gate_disabled"]
            or report["claim_blocked"]
            or report["partial"]
            or not report["promotion_eligible"]
            or not report["clean_corpus_eligible"]
            or report["is_stale"]
            or report["refusals"]
            or report["demoted_page_ids"]
            or denom["eligible_page_count"] <= 0
            or denom["unaudited_eligible_page_count"] > 0
            or denom["undeclared_claim_shape_count"] > 0
            or denom["ambiguous_polarity_count"] > 0
            or denom["ghost_page_count"] > 0
            or denom["ghost_warning_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["history_loss_count"] > 0
        ):
            raise DemotionGateFailure("rederivation_mismatch", "demotion_gate_clean_verified invariants violated")
    elif verdict == "demotion_applied_verified":
        if (
            report["gate_disabled"]
            or not report["claim_blocked"]
            or report["partial"]
            or report["promotion_eligible"]
            or report["clean_corpus_eligible"]
            or report["warning_free"]
            or not report["demoted_page_ids"]
            or report["refusals"]
            or denom["demotion_pending_count"] > 0
            or denom["history_loss_count"] > 0
        ):
            raise DemotionGateFailure("rederivation_mismatch", "demotion_applied_verified invariants violated")
    else:
        if not report["claim_blocked"] or not report["partial"] or report["promotion_eligible"] or report["clean_corpus_eligible"]:
            raise DemotionGateFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false, clean_corpus_eligible=false",
            )


def verify_demotion_evaluation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    pages: Sequence[Mapping[str, Any]] | None = None,
    page_audits: Sequence[Mapping[str, Any]] | None = None,
    warnings: Sequence[Mapping[str, Any]] | None = None,
    demotions: Sequence[Mapping[str, Any]] | None = None,
    repromotions: Sequence[Mapping[str, Any]] | None = None,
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
        and pages is None
        and page_audits is None
        and warnings is None
        and demotions is None
        and repromotions is None
    ):
        for field, expected in (("run_id", run_id), ("surface", surface), ("node_id", node_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise DemotionGateFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "gate_disabled": report["gate_disabled"],
            "gate_status": report["gate_status"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_demotion_gate(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        inventory=inventory,
        reference_inventory=reference_inventory,
        pages=pages,
        page_audits=page_audits,
        warnings=warnings,
        demotions=demotions,
        repromotions=repromotions,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=(policy if policy is not None else (None if report["policy_defaulted"] else report["policy"])),
        reference_policy=reference_policy,
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise DemotionGateFailure(
            "rederivation_mismatch",
            f"Report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "gate_disabled": report["gate_disabled"],
        "gate_status": report["gate_status"],
        "verification_mode": "source_rederived",
        "reason": "ok",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise DemotionGateFailure("type_error", "verify_source must be a mapping")
        v = verify_demotion_evaluation(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_demotion_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"demotion_gate:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "adg_run_id", str(report["run_id"]))
    _add(subj, "adg_surface", str(report["surface"]))
    _add(subj, "adg_verdict", str(report["verdict"]))
    _add(subj, "adg_inventory_id", str(report["inventory_id"]))
    _add(subj, "adg_gate_disabled", str(bool(report["gate_disabled"])).lower())
    _add(subj, "adg_gate_status", str(report["gate_status"]))
    _add(subj, "adg_warning_threshold", "null" if report["warning_threshold"] is None else str(report["warning_threshold"]))
    _add(subj, "adg_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "adg_partial", str(bool(report["partial"])).lower())
    _add(subj, "adg_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "adg_clean_corpus_eligible", str(bool(report["clean_corpus_eligible"])).lower())
    _add(subj, "adg_warning_free", str(bool(report["warning_free"])).lower())
    _add(subj, "adg_live_probe_executed", "false")
    for k in sorted(report["denominator"].keys()):
        _add(subj, f"adg_{k}", str(report["denominator"][k]))
    for wc in sorted(report["warning_class_counts"].keys()):
        _add(subj, f"adg_warning_class_{wc}", str(report["warning_class_counts"][wc]))
    for pa in report["page_audits"]:
        psj = f"{subj}:page:{pa['page_id']}"
        _add(psj, "adg_page_initial_state", str(pa["initial_state"]))
        _add(psj, "adg_page_final_state", str(pa["final_state"]))
        _add(psj, "adg_page_status", str(pa["status"]))
        _add(psj, "adg_page_eligible", str(bool(pa["eligible"])).lower())
        _add(psj, "adg_page_audited", str(bool(pa["audited"])).lower())
        _add(psj, "adg_page_valid_warning_count", str(pa["valid_warning_count"]))
        _add(psj, "adg_page_demoted", str(bool(pa["demoted"])).lower())
        if pa["demotion_reason"]:
            _add(psj, "adg_page_demotion_reason", str(pa["demotion_reason"]))
        _add(psj, "adg_page_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "adg_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "adg_contradiction", str(c))
    _add(subj, "adg_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "adg_export_verification", export_verification)
    _add(subj, "adg_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "inventory_id": report["inventory_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "gate_disabled": report["gate_disabled"],
        "gate_status": report["gate_status"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _project_common(
    report: Mapping[str, Any],
    *,
    surface_name: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    ver_mode = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "inventory_id": report["inventory_id"],
        "verdict": report["verdict"],
        "gate_disabled": report["gate_disabled"],
        "gate_status": report["gate_status"],
        "warning_threshold": report["warning_threshold"],
        "evaluation_seal": report["evaluation_seal"],
        "export_verification": ver_mode,
        "source_binding_verified": ver_mode == "source_rederived",
        "live_probe_executed": False,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="portal_hub", verify_source=verify_source)
    d = report["denominator"]
    proj["clean_corpus_gate_passed"] = report["verdict"] == "demotion_gate_clean_verified" and report["clean_corpus_eligible"]
    proj["has_demotion_block"] = report["verdict"] == "blocked_demotion_violation"
    proj["demoted_page_count"] = d["demoted_page_count"]
    proj["unaudited_eligible_page_count"] = d["unaudited_eligible_page_count"]
    proj["warning_free"] = report["warning_free"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="model_gateway", verify_source=verify_source)
    d = report["denominator"]
    proj["safe_to_serve_clean_corpus"] = report["verdict"] == "demotion_gate_clean_verified" and not report["claim_blocked"]
    proj["excluded_demoted_page_count"] = d["demoted_page_count"] + d["pre_contradicted_page_count"]
    proj["must_quarantine_unverified"] = bool(
        report["gate_disabled"]
        or d["unaudited_eligible_page_count"] > 0
        or d["demotion_pending_count"] > 0
        or d["undeclared_claim_shape_count"] > 0
        or d["ghost_page_count"] > 0
    )
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="policy_compile", verify_source=verify_source)
    d = report["denominator"]
    proj["policy_hash"] = report["policy_hash"]
    proj["policy_defaulted"] = report["policy_defaulted"]
    proj["self_review_warning_count"] = d["self_review_warning_count"]
    proj["history_loss_count"] = d["history_loss_count"]
    proj["out_of_inventory_count"] = d["out_of_inventory_count"]
    proj["undeclared_claim_shape_count"] = d["undeclared_claim_shape_count"]
    proj["unsealed_record_count"] = d["unsealed_record_count"]
    return proj
