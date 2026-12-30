"""Synthadoc #2 — Knowledge lifecycle + retrieval eligibility (draft/active/contradicted/stale/archived).

Pure-stdlib offline evaluator implementing a 5-state knowledge lifecycle where:
- Only declared eligible states (default ``active`` + ``stale``, with ``stale``
  flagged) enter ``search`` / ``export`` / ``context`` surfaces; ``draft``,
  ``contradicted``, and ``archived`` are excluded and counted in the denominator,
  never silently absent.
- State transitions are derived and checked against the canonical legal-edge
  graph (e.g. ``archived -> active`` without restore-to-draft is blocked).
- Every transition carries a non-degenerate reason, prior state, and content
  snapshot digest in an immutable log.
- Auto-transitions (``stale_detection``, ``contradiction_demotion``,
  ``clean_draft_promotion``) record trigger evidence; auto-promotion requires a
  clean lint record, never age alone.
- Archiving cascades inbound references honestly: every inbound reference is
  classified ``cleaned``, ``dangling``, or ``ghost`` (ghost counted dangling,
  never cleaned); any dangling remainder forces ``lifecycle_partial``, never
  complete.
- Rollback restores a prior snapshot body and snapshots the current body first
  (undoable), with a required reason.
- Six explicit inventories are declared and coverage-counted (records,
  lifecycle states, legal transitions, per-surface eligibility, per-archived
  inbound references, and transition log).
- Metamorphic surface-form checks normalize case/punctuation/whitespace/curly
  quotes/non-load-bearing synonyms for dedupe and invariance, while negation,
  double negation, ambiguous polarity, antonym flips, role swaps, and
  ``only``-scope moves never read clean.
- Unkeyed SHA-256 seals (``klcpl:``, ``klccr:``, ``klcrc:``, ``klctr:``,
  ``klcev:``): tamper-evident checksums, declared as recorded claims not
  cryptographic attestation.
- ``absence_claimable: false`` strictly on every verdict, record, audit,
  projection, and KG triple.

Concept mined from Synthadoc (``synthadoc-mining-2026-12-27.md`` #2); original
implementation, zero external code/text copied, zero new dependencies, AGPL
product not adopted (LLM wiki / Obsidian / embeddings stack excluded).
Manifests are parsed strictly as inert JSON and never executed.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any

from .record_binding_guard import (
    guard_surface_complete as _rbg_guard_surface_complete,
    sanitize_declared_label as _rbg_sanitize_declared_label,
)
from .scope_tokens import is_fleet_whole_scope

POLICY_SCHEMA = "knowledge_lifecycle.policy/1"
CORPUS_INVENTORY_SCHEMA = "knowledge_lifecycle.corpus_inventory/1"
RECORD_SCHEMA = "knowledge_lifecycle.record/1"
TRANSITION_SCHEMA = "knowledge_lifecycle.transition/1"
EVALUATION_SCHEMA = "knowledge_lifecycle.evaluation/1"
KG_TRIPLES_SCHEMA = "knowledge_lifecycle.kg_triples/1"

POLICY_SEAL_PREFIX = "klcpl:"
CORPUS_SEAL_PREFIX = "klccr:"
RECORD_SEAL_PREFIX = "klcrc:"
TRANSITION_SEAL_PREFIX = "klctr:"
EVAL_SEAL_PREFIX = "klcev:"
DIGEST_PREFIX = "sha256:"

LIFECYCLE_STATES: tuple[str, ...] = (
    "draft",
    "active",
    "contradicted",
    "stale",
    "archived",
)
ELIGIBILITY_SURFACES: tuple[str, ...] = ("search", "export", "context")
WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_knowledge_store",
    "live_search_index",
    "live_obsidian_vault_sync",
    "live_context_retriever",
)
REFERENCE_KINDS: tuple[str, ...] = ("alias", "citation", "depends_on", "link")
REFERENCE_STATUSES: tuple[str, ...] = ("cleaned", "dangling", "ghost")
TRANSITION_TRIGGERS: tuple[str, ...] = (
    "archive_cascade",
    "clean_draft_promotion",
    "contradiction_demotion",
    "manual",
    "rollback",
    "stale_detection",
)
VERDICTS: tuple[str, ...] = (
    "lifecycle_complete_verified",
    "lifecycle_partial",
    "unknown_incomplete",
    "blocked_lifecycle_violation",
)
RECORD_STATUSES: tuple[str, ...] = ("ok", "stale_flagged", "excluded", "partial_dangling", "unknown", "blocked")

# Canonical legal transition graph: direct archived->active and contradicted->active are ILLEGAL.
LEGAL_TRANSITIONS: tuple[tuple[str, str], ...] = (
    ("active", "archived"),
    ("active", "contradicted"),
    ("active", "stale"),
    ("archived", "draft"),
    ("contradicted", "archived"),
    ("contradicted", "draft"),
    ("draft", "active"),
    ("draft", "archived"),
    ("stale", "active"),
    ("stale", "archived"),
    ("stale", "contradicted"),
)
LEGAL_TRANSITION_SET: frozenset[tuple[str, str]] = frozenset(LEGAL_TRANSITIONS)
LEGAL_TRANSITION_STRS: tuple[str, ...] = tuple(f"{a}->{b}" for a, b in LEGAL_TRANSITIONS)

DEFAULT_ELIGIBLE_STATES: tuple[str, ...] = ("active", "stale")
MAX_ALLOWED_ELIGIBLE_STATES: frozenset[str] = frozenset({"active", "stale"})
INELIGIBLE_STATES: frozenset[str] = frozenset({"draft", "contradicted", "archived"})

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "complete",
        "verified",
        "eligible",
        "all_eligible",
        "no_dangling",
        "cascade_complete",
        "lifecycle_complete",
        "lifecycle_complete_verified",
        "approved",
        "pass",
        "ok",
        "active_only",
        "fully_cleaned",
    }
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and synthetic fixtures only; live_knowledge_store, live_search_index, live_obsidian_vault_sync, and live_context_retriever are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (klcpl:/klccr:/klcrc:/klctr:/klcev:) provide tamper-evidence against accidental edits, not keyed cryptographic attestation or runtime origin proof.",
    "Records are recorded offline claims, not live storage engine state, search index commits, or external publisher attestations.",
    "Metamorphic polarity, antonym, role-order, and qualifier-scope checks use deterministic stdlib heuristics; arbitrary deep semantic entailment outside tracked shapes is out of scope.",
    "No-source verification/export validates seal and internal summary-to-audit cross-checks only (seal_and_shape_only_not_source_rederived); full source re-derivation requires raw corpus_inventory, records, and transitions.",
    "Manifests are parsed as inert JSON with strict type/duplicate-key/non-finite checks and are never executed.",
)

MAX_FUTURE_SKEW_SECONDS = 300
MAX_RECORDS_HARD = 2048
MAX_TRANSITIONS_HARD = 4096
MAX_INBOUND_REFS_HARD = 256
MAX_STALENESS_HARD = 604_800
MIN_STALENESS_FLOOR = 60
MAX_ACTIVE_AGE_HARD = 31_536_000
MAX_TEXT_LEN = 2048

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_illegal_transition",
    "allow_archived_direct_active",
    "allow_eligibility_widening",
    "allow_age_only_promotion",
    "allow_drop_ineligible_from_denominator",
    "allow_dangling_as_complete",
    "allow_rollback_without_snapshot",
    "allow_empty_inventory",
    "allow_weakened_inventory",
    "allow_trust_supplied_counts",
    "allow_skip_seal_verification",
    "allow_live_surface_probe",
)

POLICY_BOUND_KEYS: tuple[str, ...] = (
    "max_records",
    "max_transitions",
    "max_inbound_refs_per_record",
    "max_staleness_seconds",
    "max_active_age_seconds",
    "min_expected_records",
)

ALLOWED_POLICY_KEYS: frozenset[str] = (
    frozenset({"schema", "eligible_states"}) | frozenset(POLICY_FLOOR_FLAG_KEYS) | frozenset(POLICY_BOUND_KEYS)
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_illegal_transition": False,
    "allow_archived_direct_active": False,
    "allow_eligibility_widening": False,
    "allow_age_only_promotion": False,
    "allow_drop_ineligible_from_denominator": False,
    "allow_dangling_as_complete": False,
    "allow_rollback_without_snapshot": False,
    "allow_empty_inventory": False,
    "allow_weakened_inventory": False,
    "allow_trust_supplied_counts": False,
    "allow_skip_seal_verification": False,
    "allow_live_surface_probe": False,
    "max_records": 256,
    "max_transitions": 1024,
    "max_inbound_refs_per_record": 64,
    "max_staleness_seconds": 86_400,
    "max_active_age_seconds": 604_800,
    "min_expected_records": 1,
    "eligible_states": list(DEFAULT_ELIGIBLE_STATES),
}

ALLOWED_CORPUS_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "corpus_id",
        "run_id",
        "recorded_at_utc",
        "declared_state_inventory",
        "declared_transition_inventory",
        "declared_surface_eligibility",
        "expected_record_ids",
        "declared_total_records",
        "declared_total_transitions",
        "corpus_seal",
    }
)
ALLOWED_INBOUND_REF_KEYS: frozenset[str] = frozenset(
    {"ref_id", "source_record_id", "ref_kind", "status", "detail"}
)
ALLOWED_LINT_KEYS: frozenset[str] = frozenset({"lint_passed", "lint_digest", "evidence_text"})
ALLOWED_RECORD_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "record_id",
        "run_id",
        "body_text",
        "body_digest",
        "state",
        "recorded_at_utc",
        "age_seconds",
        "record_seal",
    }
)
ALLOWED_RECORD_OPTIONAL_KEYS: frozenset[str] = frozenset(
    {
        "declared_state_label",
        "declared_eligible_surfaces",
        "declared_cascade_label",
        "lint_record",
        "inbound_references",
        "expected_inbound_ref_count",
        "contradiction_evidence",
        "last_verified_at_utc",
    }
)
ALLOWED_RECORD_KEYS: frozenset[str] = ALLOWED_RECORD_REQUIRED_KEYS | ALLOWED_RECORD_OPTIONAL_KEYS

ALLOWED_TRANSITION_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "transition_id",
        "run_id",
        "record_id",
        "from_state",
        "to_state",
        "trigger",
        "reason",
        "prior_state",
        "content_snapshot_digest",
        "recorded_at_utc",
        "transition_seal",
    }
)
ALLOWED_TRANSITION_OPTIONAL_KEYS: frozenset[str] = frozenset(
    {
        "trigger_evidence",
        "lint_record",
        "pre_rollback_snapshot_digest",
        "restored_body_digest",
        "rollback_of_transition_id",
        "declared_transition_label",
    }
)
ALLOWED_TRANSITION_KEYS: frozenset[str] = ALLOWED_TRANSITION_REQUIRED_KEYS | ALLOWED_TRANSITION_OPTIONAL_KEYS

REQUIRED_RECORD_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "record_id",
        "state_derived",
        "body_digest",
        "eligible_surfaces",
        "excluded_surfaces",
        "stale_flagged",
        "lint_clean",
        "inbound_cleaned_count",
        "inbound_dangling_count",
        "inbound_ghost_count",
        "cascade_status",
        "status",
        "findings",
        "absence_claimable",
    }
)
REQUIRED_TRANSITION_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "transition_id",
        "record_id",
        "from_state",
        "to_state",
        "trigger",
        "legal",
        "reason_polarity",
        "snapshot_present",
        "rollback_undoable",
        "status",
        "findings",
        "absence_claimable",
    }
)
REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "declared_total_records",
        "declared_total_transitions",
        "raw_record_count",
        "unique_record_count",
        "duplicate_record_count",
        "draft_count",
        "active_count",
        "contradicted_count",
        "stale_count",
        "archived_count",
        "unknown_state_count",
        "raw_transition_count",
        "unique_transition_count",
        "duplicate_transition_count",
        "illegal_transition_count",
        "auto_promotion_count",
        "blocked_auto_promotion_count",
        "rollback_count",
        "unundoable_rollback_count",
        "inbound_total_count",
        "inbound_cleaned_count",
        "inbound_dangling_count",
        "inbound_ghost_count",
        "duplicate_inbound_ref_count",
        "ghost_record_ref_count",
        "out_of_inventory_count",
        "ambiguous_polarity_count",
        "negated_text_count",
        "unsealed_record_count",
        "stale_metadata_count",
        "future_record_count",
        "missing_gate_count",
    }
)
REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "corpus_id",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "is_stale",
        "state_inventory",
        "legal_transition_inventory",
        "surface_eligibility",
        "record_audits",
        "transition_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_records",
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

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}$")
_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_WORD_RE = re.compile(r"[a-z0-9]+")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\b")
_UNIX_HOME_RE = re.compile(r"(?:/home/|/Users/)[A-Za-z0-9._-]+(?:/[^\s]*)?")
_WIN_USER_RE = re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s]*)?")
_HOST_TLD_RE = re.compile(r"\b[a-z0-9][a-z0-9-]*\.(?:com|net|org|io|dev|internal|local|lan|xyz)\b", re.IGNORECASE)
_SECRET_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{12,}|AKIA[0-9A-Z]{16})\b")
_APOSTROPHE_TRANS = str.maketrans(
    {"\u2018": "'", "\u2019": "'", "\u201b": "'", "\u02bc": "'", "\u2032": "'", "\uff07": "'"}
)
_HYPHEN_TRANS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-"})
_ENTITY_LABEL_RE = re.compile(
    r"\b(?:Subject|Case|Node|System|Item|Record|Module|Service|Entity|Dataset)-[A-Za-z0-9]+\b"
)
_CLAUSE_SPLIT_RE = re.compile(r"(?:;|\r?\n|(?<!\d)\.(?!\d)\s+|\.(?:\s*$))")

_NEG_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"no\s+longer|fails?\s+to|failed\s+to|refrains?\s+from|refrained\s+from|"
    r"do\s+not|does\s+not|did\s+not|is\s+not|are\s+not|was\s+not|were\s+not|"
    r"will\s+not|would\s+not|should\s+not|must\s+not|can\s+not|cannot|could\s+not|"
    r"may\s+not|might\s+not|"
    r"don't|doesn't|didn't|isn't|aren't|wasn't|weren't|won't|wouldn't|"
    r"shouldn't|mustn't|couldn't|can't|haven't|hasn't|hadn't|"
    r"not|never|none|neither|nor|no|without|"
    r"avoid(?:s|ed|ing)?|forbid(?:s|den)?|prohibit(?:s|ed)?|deny|denies|denied|refuse[sd]?"
    r")(?![a-z0-9])"
)

_PLACEHOLDER_EXACT: frozenset[str] = frozenset(
    {
        "todo", "tbd", "tba", "fixme", "wip", "xxx", "lorem", "ipsum",
        "lorem ipsum", "placeholder", "dummy", "temp", "tmp", "none", "null", "na", "n a",
    }
)
_PLACEHOLDER_PREFIX_RE = re.compile(r"^(?:todo|tbd|tba|fixme|wip|placeholder|lorem)\b")

# Non-load-bearing synonym canonicalization (preserves meaning under dedupe/invariance).
_BENIGN_SYNONYMS: dict[str, str] = {
    "doc": "record",
    "document": "record",
    "page": "record",
    "entry": "record",
    "note": "record",
    "verified": "checked",
    "validated": "checked",
    "reviewed": "checked",
    "updated": "refreshed",
    "renewed": "refreshed",
    "removed": "cleared",
    "cleaned": "cleared",
    "restored": "reverted",
    "rolled": "reverted",
}

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
        "to", "of", "in", "on", "at", "for", "with", "by", "from", "as", "into",
        "that", "this", "these", "those", "it", "its", "and", "or",
    }
)

# Load-bearing negative/antonym terms that contradict clean/positive transition reasons.
_NEGATIVE_REASON_ANTONYMS: frozenset[str] = frozenset(
    {
        "failed", "failure", "dirty", "invalid", "corrupted", "broken",
        "dangling", "uncleaned", "rejected", "contradicted", "unverified", "unsafe",
    }
)
_ACTIVE_PROMO_ANTONYMS: frozenset[str] = _NEGATIVE_REASON_ANTONYMS | frozenset(
    {"stale", "expired", "missing", "incomplete", "error", "wrong", "flawed"}
)
_POSITIVE_CLEAN_WORDS: frozenset[str] = frozenset(
    {"clean", "consistent", "valid", "verified", "healthy", "fresh", "unchanged"}
)
_CONTRADICTION_MARKERS: frozenset[str] = frozenset(
    {"contradiction", "contradicted", "conflict", "conflicting", "mismatch", "drift", "opposing", "dispute", "inconsistent"}
)
_FRESH_WORDS: frozenset[str] = frozenset({"fresh", "current", "recent", "updated", "renewed"})
_STALE_MARKERS: frozenset[str] = frozenset(
    {"stale", "age", "aged", "expired", "outdated", "threshold", "exceeded", "old", "retention"}
)
_RETAIN_WORDS: frozenset[str] = frozenset({"keep", "retain", "retained", "active", "unarchived"})
_ARCHIVE_MARKERS: frozenset[str] = frozenset(
    {"archive", "archived", "retire", "retired", "deprecate", "deprecated", "cleanup", "remove", "removed", "obsolete"}
)
_SCOPE_WORDS: frozenset[str] = frozenset({"only", "exclusively", "solely", "strictly"})


class KnowledgeLifecycleFailure(ValueError):
    """Typed failure for Synthadoc #2 knowledge lifecycle validation, policy, or verification errors."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_text_digest(text: str) -> str:
    return DIGEST_PREFIX + _sha256_hex(text)


def compute_lint_digest(body_digest: str, lint_passed: bool, evidence_text: str | None = None) -> str:
    payload = {
        "body_digest": body_digest,
        "lint_passed": lint_passed,
        "evidence_text": evidence_text or "",
    }
    return DIGEST_PREFIX + _sha256_hex(canonical_json(payload))


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def _is_whole_scope(scope: str | None) -> bool:
    if not scope:
        return False
    norm = _norm_key(scope)
    if norm in {
        "all_records", "whole_corpus", "full_corpus", "corpus", "corpuswide", "corpus_wide",
        "entire_corpus", "fleet", "whole", "all", "full_run",
    }:
        return True
    return is_fleet_whole_scope(scope)


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise KnowledgeLifecycleFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise KnowledgeLifecycleFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str):
        raise KnowledgeLifecycleFailure("type_error", "JSON input must be str")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except KnowledgeLifecycleFailure:
        raise
    except (ValueError, TypeError) as exc:
        raise KnowledgeLifecycleFailure("invalid_json", f"Invalid JSON: {exc}") from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise KnowledgeLifecycleFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000_000) -> int:
    if type(val) is not int:
        raise KnowledgeLifecycleFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise KnowledgeLifecycleFailure("bound_error", f"{field}={val} below minimum {lo}")
    if hi is not None and val > hi:
        raise KnowledgeLifecycleFailure("bound_error", f"{field}={val} exceeds maximum {hi}")
    return val


def _require_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000_000) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _require_clean_id(val: Any, field: str) -> str:
    if type(val) is not str or not _ID_RE.match(val):
        raise KnowledgeLifecycleFailure("invalid_id", f"{field} must match clean ID format")
    return val


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise KnowledgeLifecycleFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise KnowledgeLifecycleFailure("empty_text", f"{field} must be non-empty")
    if len(val) > max_len:
        raise KnowledgeLifecycleFailure("bound_error", f"{field} exceeds max length {max_len}")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len, allow_empty=True)


def _redact_text(val: str) -> tuple[str, bool]:
    hit = False

    def _sub(pat: re.Pattern[str], repl: str, text: str) -> str:
        nonlocal hit
        new_text, n = pat.subn(repl, text)
        if n:
            hit = True
        return new_text

    out = _sub(_SECRET_TOKEN_RE, "[REDACTED_SECRET]", val)
    out = _sub(_EMAIL_RE, "[REDACTED_EMAIL]", out)
    out = _sub(_UNIX_HOME_RE, "[REDACTED_PATH]", out)
    out = _sub(_WIN_USER_RE, "[REDACTED_PATH]", out)
    out = _sub(_HOST_TLD_RE, "[REDACTED_HOST]", out)
    return out, hit


def _has_identifier_leak(val: str) -> bool:
    _, hit = _redact_text(val)
    return hit


def parse_iso_utc(val: Any, field: str) -> datetime:
    if type(val) is not str:
        raise KnowledgeLifecycleFailure("type_error", f"{field} must be ISO-8601 UTC str")
    m = _UTC_RE.match(val)
    if not m:
        raise KnowledgeLifecycleFailure("invalid_timestamp", f"{field} must be YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime(
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
            int(m.group(4)),
            int(m.group(5)),
            int(m.group(6)),
            tzinfo=timezone.utc,
        )
    except ValueError as exc:
        raise KnowledgeLifecycleFailure("invalid_timestamp", f"{field} invalid calendar date: {exc}") from exc


def _fold_text(text: str) -> str:
    norm = text.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_TRANS).lower()
    norm = re.sub(r"[-_]+", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


def _is_degenerate_text(text: str) -> bool:
    folded = _fold_text(text)
    words = _WORD_RE.findall(folded)
    if not words:
        return True
    joined = " ".join(words)
    if "lorem ipsum" in joined:
        return True
    if folded in _PLACEHOLDER_EXACT or all(w in _PLACEHOLDER_EXACT or len(w) <= 1 for w in words):
        return True
    if _PLACEHOLDER_PREFIX_RE.match(joined) and len(words) <= 6:
        return True
    return False


def _semantic_text_key(text: str) -> str:
    """Meaning-preserving canonical key (folds case/punct/quotes/benign synonyms; preserves roles, negation, scope)."""
    folded = _fold_text(text)
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(folded) if c.strip()]
    canon_clauses: list[str] = []
    for cl in clauses:
        cl_norm = cl
        ent_map: dict[str, str] = {}

        def _mark(m: re.Match[str], _em: dict[str, str] = ent_map) -> str:
            tok = f"entm{len(_em)}z"
            _em[tok] = m.group(0).lower()
            return f" {tok} "

        cl_norm = _ENTITY_LABEL_RE.sub(_mark, cl_norm)
        words = _WORD_RE.findall(cl_norm)
        out: list[str] = []
        for w in words:
            if w in ent_map:
                out.append(ent_map[w])
            elif w in _STOPWORDS:
                continue
            else:
                out.append(_BENIGN_SYNONYMS.get(w, w))
        if out:
            canon_clauses.append(" ".join(out))
    # Independent clauses reordered produce the same key; word order/role/scope inside a clause are preserved.
    return " | ".join(sorted(canon_clauses))


def analyze_text_polarity(text: str) -> str:
    """Return 'affirmed', 'negated', 'ambiguous', or 'degenerate' for reason/evidence text."""
    if _is_degenerate_text(text):
        return "degenerate"
    norm = text.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_TRANS).lower()
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(norm) if c.strip()]
    if not clauses:
        return "degenerate"
    polarities: set[str] = set()
    for cl in clauses:
        cl_norm = re.sub(r"\s+", " ", cl)
        hits = list(_NEG_RE.finditer(cl_norm))
        if not hits:
            polarities.add("affirmed")
        elif len(hits) >= 2:
            polarities.add("ambiguous")
        else:
            # Negation after a comma in subordinate clause is ambiguous polarity.
            comma_pos = cl_norm.find(",")
            if comma_pos != -1 and hits[0].start() > comma_pos:
                polarities.add("ambiguous")
            else:
                polarities.add("negated")
    if "ambiguous" in polarities:
        return "ambiguous"
    if "negated" in polarities and "affirmed" in polarities:
        return "ambiguous"
    if "negated" in polarities:
        return "negated"
    return "affirmed"


def _has_negative_antonym(text: str) -> bool:
    words = set(_WORD_RE.findall(_fold_text(text)))
    return bool(words & _NEGATIVE_REASON_ANTONYMS)


def _reason_antonym_mismatch(text: str, *, from_state: str, to_state: str, trigger: str) -> bool:
    words = set(_WORD_RE.findall(_fold_text(text)))
    if to_state == "active" or trigger == "clean_draft_promotion":
        if words & _ACTIVE_PROMO_ANTONYMS:
            return True
    elif trigger in {"archive_cascade", "rollback"}:
        if words & _NEGATIVE_REASON_ANTONYMS:
            return True
    if to_state == "contradicted" or trigger == "contradiction_demotion":
        if (words & _POSITIVE_CLEAN_WORDS) and not (words & _CONTRADICTION_MARKERS):
            return True
    if to_state == "stale" or trigger == "stale_detection":
        if (words & _FRESH_WORDS) and not (words & _STALE_MARKERS):
            return True
    if to_state == "archived" or trigger == "archive_cascade":
        if (words & _RETAIN_WORDS) and not (words & _ARCHIVE_MARKERS):
            return True
    return False


def _extract_scope_bindings(text: str) -> tuple[tuple[str, str], ...]:
    words = _WORD_RE.findall(_fold_text(text))
    out: list[tuple[str, str]] = []
    for i, w in enumerate(words):
        if w in _SCOPE_WORDS:
            nxt = next((t for t in words[i + 1 :] if t not in _STOPWORDS and t not in _SCOPE_WORDS), None)
            if nxt is not None:
                out.append((w, f"next:{nxt}"))
            else:
                prv = next((t for t in reversed(words[:i]) if t not in _STOPWORDS and t not in _SCOPE_WORDS), "none")
                out.append((w, f"end:{prv}"))
    return tuple(sorted(out))


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy resolves strictly to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise KnowledgeLifecycleFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise KnowledgeLifecycleFailure("unknown_key", f"Unknown key(s) in policy: {unknown}")

    eff = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise KnowledgeLifecycleFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise KnowledgeLifecycleFailure("invalid_policy_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for flag in POLICY_FLOOR_FLAG_KEYS:
        if flag in policy:
            raw = policy[flag]
            if raw is None:
                raise KnowledgeLifecycleFailure("null_policy_field", f"policy.{flag} cannot be null")
            val = _require_strict_bool(raw, f"policy.{flag}")
            if val is not False:
                raise KnowledgeLifecycleFailure("policy_floor_violation", f"policy.{flag} cannot be weakened to true")
            eff[flag] = False

    bounds_spec: dict[str, tuple[int, int]] = {
        "max_records": (1, MAX_RECORDS_HARD),
        "max_transitions": (1, MAX_TRANSITIONS_HARD),
        "max_inbound_refs_per_record": (1, MAX_INBOUND_REFS_HARD),
        "max_staleness_seconds": (MIN_STALENESS_FLOOR, MAX_STALENESS_HARD),
        "max_active_age_seconds": (MIN_STALENESS_FLOOR, MAX_ACTIVE_AGE_HARD),
        "min_expected_records": (1, 100),
    }
    for key, (lo, hi) in bounds_spec.items():
        if key in policy:
            raw = policy[key]
            if raw is None:
                raise KnowledgeLifecycleFailure("null_policy_field", f"policy.{key} cannot be null")
            eff[key] = _require_strict_int(raw, f"policy.{key}", lo=lo, hi=hi)

    if "eligible_states" in policy:
        raw_es = policy["eligible_states"]
        if raw_es is None:
            raise KnowledgeLifecycleFailure("null_policy_field", "policy.eligible_states cannot be null")
        if not isinstance(raw_es, list) or not raw_es:
            raise KnowledgeLifecycleFailure("policy_floor_violation", "policy.eligible_states must be a non-empty list")
        es_clean: list[str] = []
        for s in raw_es:
            if type(s) is not str:
                raise KnowledgeLifecycleFailure("type_error", "policy.eligible_states entries must be str")
            if s not in MAX_ALLOWED_ELIGIBLE_STATES:
                raise KnowledgeLifecycleFailure(
                    "policy_floor_violation",
                    f"policy.eligible_states cannot widen eligibility with {s!r}",
                )
            es_clean.append(s)
        eff["eligible_states"] = sorted(set(es_clean))
    return eff


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_corpus_seal(inv: Mapping[str, Any]) -> str:
    body = {k: v for k, v in inv.items() if k != "corpus_seal"}
    return CORPUS_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_record_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "record_seal"}
    return RECORD_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_transition_seal(tr: Mapping[str, Any]) -> str:
    body = {k: v for k, v in tr.items() if k != "transition_seal"}
    return TRANSITION_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def build_corpus_inventory(
    *,
    corpus_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_record_ids: Sequence[str],
    declared_total_records: int,
    declared_total_transitions: int,
    declared_state_inventory: Sequence[str] | None = None,
    declared_transition_inventory: Sequence[str] | None = None,
    declared_surface_eligibility: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "corpus.recorded_at_utc")
    inv: dict[str, Any] = {
        "schema": CORPUS_INVENTORY_SCHEMA,
        "corpus_id": _require_clean_id(corpus_id, "corpus.corpus_id"),
        "run_id": _require_clean_id(run_id, "corpus.run_id"),
        "recorded_at_utc": recorded_at_utc,
        "declared_state_inventory": list(LIFECYCLE_STATES) if declared_state_inventory is None else list(declared_state_inventory),
        "declared_transition_inventory": list(LEGAL_TRANSITION_STRS) if declared_transition_inventory is None else list(declared_transition_inventory),
        "declared_surface_eligibility": (
            {s: list(DEFAULT_ELIGIBLE_STATES) for s in ELIGIBILITY_SURFACES}
            if declared_surface_eligibility is None
            else {str(k): list(v) for k, v in declared_surface_eligibility.items()}
        ),
        "expected_record_ids": sorted(expected_record_ids),
        "declared_total_records": _require_strict_int(declared_total_records, "corpus.declared_total_records", lo=0, hi=MAX_RECORDS_HARD),
        "declared_total_transitions": _require_strict_int(declared_total_transitions, "corpus.declared_total_transitions", lo=0, hi=MAX_TRANSITIONS_HARD),
    }
    inv["corpus_seal"] = compute_corpus_seal(inv)
    return inv


def build_knowledge_record(
    *,
    record_id: str,
    run_id: str,
    body_text: str,
    state: str,
    recorded_at_utc: str,
    age_seconds: int = 0,
    body_digest: str | None = None,
    declared_state_label: str | None = None,
    declared_eligible_surfaces: Sequence[str] | None = None,
    declared_cascade_label: str | None = None,
    lint_record: Mapping[str, Any] | None = None,
    inbound_references: Sequence[Mapping[str, Any]] | None = None,
    expected_inbound_ref_count: int | None = None,
    contradiction_evidence: str | None = None,
    last_verified_at_utc: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "record.recorded_at_utc")
    btext = _require_text(body_text, "record.body_text", max_len=MAX_TEXT_LEN, allow_empty=True)
    rec: dict[str, Any] = {
        "schema": RECORD_SCHEMA,
        "record_id": _require_clean_id(record_id, "record.record_id"),
        "run_id": _require_clean_id(run_id, "record.run_id"),
        "body_text": btext,
        "body_digest": compute_text_digest(btext) if body_digest is None else _require_text(body_digest, "record.body_digest", max_len=128),
        "state": _require_text(state, "record.state", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "age_seconds": _require_strict_int(age_seconds, "record.age_seconds", lo=0, hi=MAX_ACTIVE_AGE_HARD * 10),
    }
    if declared_state_label is not None:
        rec["declared_state_label"] = _require_text(declared_state_label, "record.declared_state_label", max_len=128)
    if declared_eligible_surfaces is not None:
        rec["declared_eligible_surfaces"] = list(declared_eligible_surfaces)
    if declared_cascade_label is not None:
        rec["declared_cascade_label"] = _require_text(declared_cascade_label, "record.declared_cascade_label", max_len=128)
    if lint_record is not None:
        rec["lint_record"] = dict(lint_record)
    if inbound_references is not None:
        rec["inbound_references"] = [dict(r) for r in inbound_references]
    if expected_inbound_ref_count is not None:
        rec["expected_inbound_ref_count"] = _require_strict_int(
            expected_inbound_ref_count, "record.expected_inbound_ref_count", lo=0, hi=MAX_INBOUND_REFS_HARD
        )
    if contradiction_evidence is not None:
        rec["contradiction_evidence"] = _require_text(contradiction_evidence, "record.contradiction_evidence", max_len=MAX_TEXT_LEN, allow_empty=True)
    if last_verified_at_utc is not None:
        parse_iso_utc(last_verified_at_utc, "record.last_verified_at_utc")
        rec["last_verified_at_utc"] = last_verified_at_utc
    rec["record_seal"] = compute_record_seal(rec)
    return rec


def build_transition_record(
    *,
    transition_id: str,
    run_id: str,
    record_id: str,
    from_state: str,
    to_state: str,
    trigger: str,
    reason: str | None,
    prior_state: str,
    content_snapshot_digest: str | None,
    recorded_at_utc: str,
    trigger_evidence: str | None = None,
    lint_record: Mapping[str, Any] | None = None,
    pre_rollback_snapshot_digest: str | None = None,
    restored_body_digest: str | None = None,
    rollback_of_transition_id: str | None = None,
    declared_transition_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "transition.recorded_at_utc")
    tr: dict[str, Any] = {
        "schema": TRANSITION_SCHEMA,
        "transition_id": _require_clean_id(transition_id, "transition.transition_id"),
        "run_id": _require_clean_id(run_id, "transition.run_id"),
        "record_id": _require_clean_id(record_id, "transition.record_id"),
        "from_state": _require_text(from_state, "transition.from_state", max_len=64),
        "to_state": _require_text(to_state, "transition.to_state", max_len=64),
        "trigger": _require_text(trigger, "transition.trigger", max_len=64),
        "reason": reason,
        "prior_state": _require_text(prior_state, "transition.prior_state", max_len=64),
        "content_snapshot_digest": content_snapshot_digest,
        "recorded_at_utc": recorded_at_utc,
    }
    if trigger_evidence is not None:
        tr["trigger_evidence"] = _require_text(trigger_evidence, "transition.trigger_evidence", max_len=MAX_TEXT_LEN, allow_empty=True)
    if lint_record is not None:
        tr["lint_record"] = dict(lint_record)
    if pre_rollback_snapshot_digest is not None:
        tr["pre_rollback_snapshot_digest"] = _require_text(pre_rollback_snapshot_digest, "transition.pre_rollback_snapshot_digest", max_len=128)
    if restored_body_digest is not None:
        tr["restored_body_digest"] = _require_text(restored_body_digest, "transition.restored_body_digest", max_len=128)
    if rollback_of_transition_id is not None:
        tr["rollback_of_transition_id"] = _require_clean_id(rollback_of_transition_id, "transition.rollback_of_transition_id")
    if declared_transition_label is not None:
        tr["declared_transition_label"] = _require_text(declared_transition_label, "transition.declared_transition_label", max_len=128)
    tr["transition_seal"] = compute_transition_seal(tr)
    return tr


def _validate_lint(raw: Any, field: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise KnowledgeLifecycleFailure("type_error", f"{field} must be an object or null")
    unk = sorted(set(raw.keys()) - ALLOWED_LINT_KEYS)
    if unk:
        raise KnowledgeLifecycleFailure("unknown_key", f"Unknown key(s) in {field}: {unk}")
    passed = _require_strict_bool(raw.get("lint_passed"), f"{field}.lint_passed")
    ldig = _require_opt_text(raw.get("lint_digest"), f"{field}.lint_digest", max_len=128)
    ev = _require_opt_text(raw.get("evidence_text"), f"{field}.evidence_text", max_len=MAX_TEXT_LEN)
    return {"lint_passed": passed, "lint_digest": ldig, "evidence_text": ev}


def _validate_corpus(raw: Any, policy: Mapping[str, Any], field: str = "corpus_inventory") -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise KnowledgeLifecycleFailure("type_error", f"{field} must be an object or null")
    unk = sorted(set(raw.keys()) - ALLOWED_CORPUS_KEYS)
    if unk:
        raise KnowledgeLifecycleFailure("unknown_key", f"Unknown key(s) in {field}: {unk}")
    miss = sorted(ALLOWED_CORPUS_KEYS - set(raw.keys()))
    if miss:
        raise KnowledgeLifecycleFailure("missing_field", f"{field} missing required field(s): {miss}")
    if raw["schema"] != CORPUS_INVENTORY_SCHEMA:
        raise KnowledgeLifecycleFailure("invalid_schema", f"{field}.schema must be {CORPUS_INVENTORY_SCHEMA!r}")
    cid = _require_clean_id(raw["corpus_id"], f"{field}.corpus_id")
    rid = _require_clean_id(raw["run_id"], f"{field}.run_id")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")

    def _opt_str_list(val: Any, name: str) -> list[str] | None:
        if val is None:
            return None
        if not isinstance(val, list):
            raise KnowledgeLifecycleFailure("type_error", f"{name} must be a list or null")
        return [_require_text(x, name, max_len=128) for x in val]

    dsi = _opt_str_list(raw["declared_state_inventory"], f"{field}.declared_state_inventory")
    dti = _opt_str_list(raw["declared_transition_inventory"], f"{field}.declared_transition_inventory")
    eri = _opt_str_list(raw["expected_record_ids"], f"{field}.expected_record_ids")
    if eri is not None and len(eri) > policy["max_records"]:
        raise KnowledgeLifecycleFailure("bound_error", f"{field}.expected_record_ids exceeds max_records")

    dse_raw = raw["declared_surface_eligibility"]
    if dse_raw is None:
        dse: dict[str, list[str]] | None = None
    elif not isinstance(dse_raw, Mapping):
        raise KnowledgeLifecycleFailure("type_error", f"{field}.declared_surface_eligibility must be an object or null")
    else:
        dse = {}
        for sk, sv in dse_raw.items():
            if type(sk) is not str:
                raise KnowledgeLifecycleFailure("type_error", f"{field}.declared_surface_eligibility keys must be str")
            if sv is None:
                dse[sk] = []
            elif not isinstance(sv, list):
                raise KnowledgeLifecycleFailure("type_error", f"{field}.declared_surface_eligibility[{sk!r}] must be a list")
            else:
                dse[sk] = [_require_text(x, f"{field}.declared_surface_eligibility[{sk!r}]", max_len=64) for x in sv]

    dtr = _require_opt_int(raw["declared_total_records"], f"{field}.declared_total_records", lo=0, hi=policy["max_records"])
    dtt = _require_opt_int(raw["declared_total_transitions"], f"{field}.declared_total_transitions", lo=0, hi=policy["max_transitions"])

    seal = raw["corpus_seal"]
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(CORPUS_SEAL_PREFIX) or seal != compute_corpus_seal(raw):
            forged = True
    return (
        {
            "corpus_id": cid,
            "run_id": rid,
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_state_inventory": dsi,
            "declared_transition_inventory": dti,
            "declared_surface_eligibility": dse,
            "expected_record_ids": eri,
            "declared_total_records": dtr,
            "declared_total_transitions": dtt,
            "corpus_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_record(raw: Any, idx: int, policy: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise KnowledgeLifecycleFailure("type_error", f"records[{idx}] must be an object")
    unk = sorted(set(raw.keys()) - ALLOWED_RECORD_KEYS)
    if unk:
        raise KnowledgeLifecycleFailure("unknown_key", f"Unknown key(s) in records[{idx}]: {unk}")
    miss = sorted(ALLOWED_RECORD_REQUIRED_KEYS - set(raw.keys()))
    if miss:
        raise KnowledgeLifecycleFailure("missing_field", f"records[{idx}] missing required field(s): {miss}")
    if raw["schema"] != RECORD_SCHEMA:
        raise KnowledgeLifecycleFailure("invalid_schema", f"records[{idx}].schema must be {RECORD_SCHEMA!r}")
    rid = _require_clean_id(raw["record_id"], f"records[{idx}].record_id")
    run_id = _require_clean_id(raw["run_id"], f"records[{idx}].run_id")
    btext = _require_text(raw["body_text"], f"records[{idx}].body_text", max_len=MAX_TEXT_LEN, allow_empty=True)
    bdig = _require_opt_text(raw["body_digest"], f"records[{idx}].body_digest", max_len=128)
    state = _require_text(raw["state"], f"records[{idx}].state", max_len=64)
    parse_iso_utc(raw["recorded_at_utc"], f"records[{idx}].recorded_at_utc")
    age = _require_strict_int(raw["age_seconds"], f"records[{idx}].age_seconds", lo=0, hi=MAX_ACTIVE_AGE_HARD * 10)

    des_raw = raw.get("declared_eligible_surfaces")
    if des_raw is None:
        des: list[str] | None = None
    elif not isinstance(des_raw, list):
        raise KnowledgeLifecycleFailure("type_error", f"records[{idx}].declared_eligible_surfaces must be a list or null")
    else:
        des = [_require_text(x, f"records[{idx}].declared_eligible_surfaces", max_len=64) for x in des_raw]

    lint = _validate_lint(raw["lint_record"], f"records[{idx}].lint_record") if raw.get("lint_record") is not None else None
    refs_raw = raw.get("inbound_references")
    if refs_raw is None:
        refs: list[dict[str, Any]] | None = None
    elif not isinstance(refs_raw, list):
        raise KnowledgeLifecycleFailure("type_error", f"records[{idx}].inbound_references must be a list or null")
    else:
        if len(refs_raw) > policy["max_inbound_refs_per_record"]:
            raise KnowledgeLifecycleFailure("bound_error", f"records[{idx}].inbound_references exceeds max_inbound_refs_per_record")
        refs = []
        for j, r in enumerate(refs_raw):
            if not isinstance(r, Mapping):
                raise KnowledgeLifecycleFailure("type_error", f"records[{idx}].inbound_references[{j}] must be an object")
            runk = sorted(set(r.keys()) - ALLOWED_INBOUND_REF_KEYS)
            if runk:
                raise KnowledgeLifecycleFailure("unknown_key", f"Unknown key(s) in records[{idx}].inbound_references[{j}]: {runk}")
            refs.append(
                {
                    "ref_id": _require_opt_clean_id(r.get("ref_id"), f"records[{idx}].inbound_references[{j}].ref_id"),
                    "source_record_id": _require_opt_clean_id(r.get("source_record_id"), f"records[{idx}].inbound_references[{j}].source_record_id"),
                    "ref_kind": _require_opt_text(r.get("ref_kind"), f"records[{idx}].inbound_references[{j}].ref_kind", max_len=64),
                    "status": _require_opt_text(r.get("status"), f"records[{idx}].inbound_references[{j}].status", max_len=64),
                    "detail": _require_opt_text(r.get("detail"), f"records[{idx}].inbound_references[{j}].detail", max_len=256),
                }
            )

    lv = raw.get("last_verified_at_utc")
    if lv is not None:
        parse_iso_utc(lv, f"records[{idx}].last_verified_at_utc")

    exp_inb = _require_opt_int(
        raw.get("expected_inbound_ref_count"),
        f"records[{idx}].expected_inbound_ref_count",
        lo=0,
        hi=policy["max_inbound_refs_per_record"],
    )

    seal = raw["record_seal"]
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(RECORD_SEAL_PREFIX) or seal != compute_record_seal(raw):
            forged = True

    return (
        {
            "record_id": rid,
            "run_id": run_id,
            "body_text": btext,
            "body_digest": bdig,
            "state": state,
            "recorded_at_utc": raw["recorded_at_utc"],
            "age_seconds": age,
            "declared_state_label": _require_opt_text(raw.get("declared_state_label"), f"records[{idx}].declared_state_label", max_len=128),
            "declared_eligible_surfaces": des,
            "declared_cascade_label": _require_opt_text(raw.get("declared_cascade_label"), f"records[{idx}].declared_cascade_label", max_len=128),
            "lint_record": lint,
            "inbound_references": refs,
            "expected_inbound_ref_count": exp_inb,
            "contradiction_evidence": _require_opt_text(raw.get("contradiction_evidence"), f"records[{idx}].contradiction_evidence", max_len=MAX_TEXT_LEN),
            "last_verified_at_utc": lv,
            "record_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_transition(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise KnowledgeLifecycleFailure("type_error", f"transitions[{idx}] must be an object")
    unk = sorted(set(raw.keys()) - ALLOWED_TRANSITION_KEYS)
    if unk:
        raise KnowledgeLifecycleFailure("unknown_key", f"Unknown key(s) in transitions[{idx}]: {unk}")
    miss = sorted(ALLOWED_TRANSITION_REQUIRED_KEYS - set(raw.keys()))
    if miss:
        raise KnowledgeLifecycleFailure("missing_field", f"transitions[{idx}] missing required field(s): {miss}")
    if raw["schema"] != TRANSITION_SCHEMA:
        raise KnowledgeLifecycleFailure("invalid_schema", f"transitions[{idx}].schema must be {TRANSITION_SCHEMA!r}")
    tid = _require_clean_id(raw["transition_id"], f"transitions[{idx}].transition_id")
    run_id = _require_clean_id(raw["run_id"], f"transitions[{idx}].run_id")
    rid = _require_clean_id(raw["record_id"], f"transitions[{idx}].record_id")
    f_state = _require_text(raw["from_state"], f"transitions[{idx}].from_state", max_len=64)
    t_state = _require_text(raw["to_state"], f"transitions[{idx}].to_state", max_len=64)
    trig = _require_text(raw["trigger"], f"transitions[{idx}].trigger", max_len=64)
    reason = _require_opt_text(raw["reason"], f"transitions[{idx}].reason", max_len=MAX_TEXT_LEN)
    p_state = _require_text(raw["prior_state"], f"transitions[{idx}].prior_state", max_len=64)
    snap = _require_opt_text(raw["content_snapshot_digest"], f"transitions[{idx}].content_snapshot_digest", max_len=128)
    parse_iso_utc(raw["recorded_at_utc"], f"transitions[{idx}].recorded_at_utc")

    lint = _validate_lint(raw["lint_record"], f"transitions[{idx}].lint_record") if raw.get("lint_record") is not None else None
    seal = raw["transition_seal"]
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(TRANSITION_SEAL_PREFIX) or seal != compute_transition_seal(raw):
            forged = True
    return (
        {
            "transition_id": tid,
            "run_id": run_id,
            "record_id": rid,
            "from_state": f_state,
            "to_state": t_state,
            "trigger": trig,
            "reason": reason,
            "prior_state": p_state,
            "content_snapshot_digest": snap,
            "recorded_at_utc": raw["recorded_at_utc"],
            "trigger_evidence": _require_opt_text(raw.get("trigger_evidence"), f"transitions[{idx}].trigger_evidence", max_len=MAX_TEXT_LEN),
            "lint_record": lint,
            "pre_rollback_snapshot_digest": _require_opt_text(raw.get("pre_rollback_snapshot_digest"), f"transitions[{idx}].pre_rollback_snapshot_digest", max_len=128),
            "restored_body_digest": _require_opt_text(raw.get("restored_body_digest"), f"transitions[{idx}].restored_body_digest", max_len=128),
            "rollback_of_transition_id": _require_opt_clean_id(raw.get("rollback_of_transition_id"), f"transitions[{idx}].rollback_of_transition_id"),
            "declared_transition_label": _require_opt_text(raw.get("declared_transition_label"), f"transitions[{idx}].declared_transition_label", max_len=128),
            "transition_seal": seal,
        },
        unsealed,
        forged,
    )


def evaluate_knowledge_lifecycle(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    corpus_inventory: Mapping[str, Any] | None = None,
    records: Sequence[Mapping[str, Any]] | None = None,
    transitions: Sequence[Mapping[str, Any]] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    declared_total_records: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate 5-state knowledge lifecycle, transition legality, cascades, and retrieval eligibility."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    if surface is not None:
        if type(surface) is not str:
            raise KnowledgeLifecycleFailure("type_error", "surface must be str or null")
        if surface in DE_SCOPED_SURFACES:
            raise KnowledgeLifecycleFailure("unsupported_surface", f"De-scoped live surface rejected: {surface!r}")
        if surface not in WIRED_SURFACES:
            raise KnowledgeLifecycleFailure("unsupported_surface", f"Unknown surface: {surface!r}")

    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_node = _require_opt_clean_id(node_id, "node_id")
    eff_lbl = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)
    decl_total_override = _require_opt_int(declared_total_records, "declared_total_records", lo=0, hi=eff_policy["max_records"])

    as_of_dt: datetime | None = None
    if as_of_utc is not None:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise KnowledgeLifecycleFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    for fld_name, val in (("run_id", eff_rid), ("node_id", eff_node), ("declared_label", eff_lbl)):
        if val is not None and _has_identifier_leak(val):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_{fld_name}")
    if eff_rid is not None:
        eff_rid, _ = _redact_text(eff_rid)
    if eff_node is not None:
        eff_node, _ = _redact_text(eff_node)
    if eff_lbl is not None:
        eff_lbl, _ = _redact_text(eff_lbl)

    unsealed_record_count = 0
    stale_metadata_count = 0
    future_record_count = 0
    missing_gate_count = 0
    out_of_inventory_count = 0
    ambiguous_polarity_count = 0
    negated_text_count = 0
    is_stale = False

    def _check_freshness(ts_str: str, label: str) -> bool:
        nonlocal stale_metadata_count, future_record_count, is_stale
        if as_of_dt is None:
            return False
        dt = parse_iso_utc(ts_str, label)
        if dt > as_of_dt + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            future_record_count += 1
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_record:{label}")
            return False
        if (as_of_dt - dt).total_seconds() > eff_policy["max_staleness_seconds"]:
            stale_metadata_count += 1
            is_stale = True
            reasons.append("stale_metadata_present")
            return False
        return True

    corpus_id = "unknown"
    corp_norm: dict[str, Any] | None = None
    expected_record_ids: set[str] = set()
    corp_decl_total_records: int | None = None
    corp_decl_total_transitions: int | None = None
    eff_eligible_states: list[str] = list(eff_policy["eligible_states"])

    if corpus_inventory is None:
        missing_gate_count += 1
        reasons.append("missing_corpus_inventory")
    else:
        corp_norm, corp_unsealed, corp_forged = _validate_corpus(corpus_inventory, eff_policy, "corpus_inventory")
        corpus_id, _ = _redact_text(corp_norm["corpus_id"])
        if _has_identifier_leak(corp_norm["corpus_id"]) or _has_identifier_leak(corp_norm["run_id"]):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append("identifier_shaped_corpus_inventory")
        if corp_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_corpus_inventory")
        if corp_forged:
            refusals.append("forged_corpus_seal_refused")
            contradictions.append("forged_corpus_seal")
        if eff_rid is not None and corp_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_corpus_inventory")
        _check_freshness(corp_norm["recorded_at_utc"], "corpus_inventory")

        corp_decl_total_records = corp_norm["declared_total_records"]
        corp_decl_total_transitions = corp_norm["declared_total_transitions"]

        # Inventory probe: lifecycle-state inventory must contain exactly the 5 canonical states (no shrinking/alias).
        dsi = corp_norm["declared_state_inventory"]
        if dsi is None or len(dsi) == 0:
            missing_gate_count += 1
            reasons.append("missing_state_inventory")
        else:
            dsi_set = set(dsi)
            if len(dsi_set) != len(dsi):
                refusals.append("duplicate_state_inventory_refused")
                contradictions.append("duplicate_state_inventory")
            unknown_states = sorted(dsi_set - set(LIFECYCLE_STATES))
            missing_states = sorted(set(LIFECYCLE_STATES) - dsi_set)
            if unknown_states:
                out_of_inventory_count += len(unknown_states)
                refusals.append("out_of_inventory_state_refused")
                contradictions.append(f"unknown_declared_states:{','.join(unknown_states)}")
            if missing_states:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"shrunk_state_inventory:{','.join(missing_states)}")

        # Inventory probe: legal-transition inventory must match canonical legal edges.
        dti = corp_norm["declared_transition_inventory"]
        if dti is None or len(dti) == 0:
            missing_gate_count += 1
            reasons.append("missing_transition_inventory")
        else:
            dti_set = set(dti)
            if len(dti_set) != len(dti):
                refusals.append("duplicate_transition_inventory_refused")
                contradictions.append("duplicate_transition_inventory")
            extra_tr = sorted(dti_set - set(LEGAL_TRANSITION_STRS))
            missing_tr = sorted(set(LEGAL_TRANSITION_STRS) - dti_set)
            if extra_tr:
                out_of_inventory_count += len(extra_tr)
                refusals.append("illegal_transition_inventory_refused")
                contradictions.append(f"undeclared_or_illegal_transitions:{','.join(extra_tr)}")
            if missing_tr:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"shrunk_transition_inventory:{','.join(missing_tr)}")

        # Inventory probe: eligibility inventory per surface (search/export/context).
        dse = corp_norm["declared_surface_eligibility"]
        if dse is None or len(dse) == 0:
            missing_gate_count += 1
            reasons.append("missing_eligibility_inventory")
        else:
            unk_surfs = sorted(set(dse.keys()) - set(ELIGIBILITY_SURFACES))
            miss_surfs = sorted(set(ELIGIBILITY_SURFACES) - set(dse.keys()))
            if unk_surfs:
                out_of_inventory_count += len(unk_surfs)
                refusals.append("undeclared_surface_refused")
                contradictions.append(f"undeclared_eligibility_surfaces:{','.join(unk_surfs)}")
            if miss_surfs:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"missing_eligibility_surfaces:{','.join(miss_surfs)}")
            for sk in sorted(set(dse.keys()) & set(ELIGIBILITY_SURFACES)):
                sv = dse[sk]
                if not sv:
                    missing_gate_count += 1
                    reasons.append(f"empty_surface_eligibility:{sk}")
                    continue
                bad_states = sorted(set(sv) - set(eff_eligible_states))
                if bad_states:
                    refusals.append("eligibility_widening_refused")
                    contradictions.append(f"surface_eligibility_widened:{sk}:{','.join(bad_states)}")

        if corp_norm["expected_record_ids"] is None:
            missing_gate_count += 1
            reasons.append("missing_expected_record_ids")
        else:
            seen_exp: set[str] = set()
            for erid in corp_norm["expected_record_ids"]:
                if erid in seen_exp:
                    refusals.append("duplicate_expected_record_id_refused")
                    contradictions.append(f"duplicate_expected_record_id:{erid}")
                seen_exp.add(erid)
            expected_record_ids = seen_exp

    # Inventory weakening check against reference_inventory.
    ref_inv_valid = False
    if reference_inventory is not None:
        ref_norm, ref_unsealed, ref_forged = _validate_corpus(reference_inventory, eff_policy, "reference_inventory")
        if ref_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_reference_inventory")
        if ref_forged:
            refusals.append("forged_corpus_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        ref_inv_valid = not ref_unsealed and not ref_forged
        if ref_norm["expected_record_ids"] is not None:
            dropped = sorted(set(ref_norm["expected_record_ids"]) - expected_record_ids)
            if dropped:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"inventory_dropped_records:{','.join(dropped)}")
        if ref_norm["declared_total_records"] is not None:
            if corp_decl_total_records is None or corp_decl_total_records < ref_norm["declared_total_records"]:
                refusals.append("inventory_weakened_refused")
                contradictions.append("inventory_shrunk_declared_total_records")
    elif corpus_inventory is not None and len(expected_record_ids) > 0:
        caveats.append("unverified_declared_record_inventory:no_reference_inventory")

    decl_total_records = decl_total_override if decl_total_override is not None else corp_decl_total_records
    eff_label_norm = _norm_key(eff_lbl) if eff_lbl else None
    is_whole_claim = _is_whole_scope(eff_scope)

    if records is None:
        raw_records: list[Any] = []
        missing_gate_count += 1
        reasons.append("missing_records")
    elif not isinstance(records, Sequence) or isinstance(records, (str, bytes)):
        raise KnowledgeLifecycleFailure("type_error", "records must be a sequence or null")
    else:
        if len(records) > eff_policy["max_records"]:
            raise KnowledgeLifecycleFailure("bound_error", f"records count {len(records)} exceeds max_records={eff_policy['max_records']}")
        raw_records = list(records)

    if transitions is None:
        raw_transitions: list[Any] = []
        missing_gate_count += 1
        reasons.append("missing_transitions")
    elif not isinstance(transitions, Sequence) or isinstance(transitions, (str, bytes)):
        raise KnowledgeLifecycleFailure("type_error", "transitions must be a sequence or null")
    else:
        if len(transitions) > eff_policy["max_transitions"]:
            raise KnowledgeLifecycleFailure("bound_error", f"transitions count {len(transitions)} exceeds max_transitions={eff_policy['max_transitions']}")
        raw_transitions = list(transitions)

    norm_records = [_validate_record(r, i, eff_policy) for i, r in enumerate(raw_records)]
    norm_records.sort(key=lambda item: item[0]["record_id"])
    norm_transitions = [_validate_transition(t, i) for i, t in enumerate(raw_transitions)]
    norm_transitions.sort(
        key=lambda item: (
            item[0]["recorded_at_utc"],
            1 if item[0]["trigger"] == "rollback" else 0,
            item[0]["transition_id"],
        )
    )

    # Legitimately empty inventory control (declared 0 expected, no favourable claim).
    legit_empty_inventory = (
        corpus_inventory is not None
        and len(expected_record_ids) == 0
        and len(norm_records) == 0
        and decl_total_records == 0
        and eff_label_norm not in FAVOURABLE_LABELS
        and not is_whole_claim
    )

    if len(norm_records) == 0:
        missing_gate_count += 1
        reasons.append("legitimately_empty_inventory_unknown" if legit_empty_inventory else "empty_record_inventory")

    # Reconcile record count denominator in both directions.
    seen_record_ids: set[str] = set()
    seen_record_sem_keys: dict[str, str] = {}
    duplicate_record_count = 0
    unique_records: dict[str, dict[str, Any]] = {}
    record_meta: dict[str, tuple[bool, bool]] = {}

    for rec, r_unsealed, r_forged in norm_records:
        rid = rec["record_id"]
        red_rid, _ = _redact_text(rid)
        if _has_identifier_leak(rid) or _has_identifier_leak(rec["run_id"]) or _has_identifier_leak(rec["body_text"]):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_record:{red_rid}")
        if rid in seen_record_ids:
            duplicate_record_count += 1
            refusals.append("duplicate_record_refused")
            contradictions.append(f"duplicate_record:{red_rid}")
            continue
        sem_k = _semantic_text_key(rec["body_text"])
        if sem_k and not _is_degenerate_text(rec["body_text"]) and sem_k in seen_record_sem_keys:
            duplicate_record_count += 1
            refusals.append("duplicate_semantic_record_refused")
            contradictions.append(f"duplicate_semantic_record:{red_rid}:{seen_record_sem_keys[sem_k]}")
            continue
        seen_record_ids.add(rid)
        if sem_k and not _is_degenerate_text(rec["body_text"]):
            seen_record_sem_keys[sem_k] = red_rid
        unique_records[rid] = rec
        record_meta[rid] = (r_unsealed, r_forged)

    if decl_total_records is not None:
        if decl_total_records == 0 and not legit_empty_inventory:
            reasons.append("declared_total_records_zero")
            contradictions.append("declared_total_records_zero")
        elif decl_total_records != len(unique_records):
            refusals.append(
                "subset_presented_whole_refused"
                if (is_whole_claim and len(unique_records) < decl_total_records)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_records_mismatch:{decl_total_records}!={len(unique_records)}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_records")
        if is_whole_claim:
            contradictions.append("whole_scope_missing_records_denominator")

    if expected_record_ids:
        if decl_total_records is not None and decl_total_records < len(expected_record_ids):
            refusals.append(
                "subset_presented_whole_refused" if is_whole_claim else "inventory_weakened_refused"
            )
            contradictions.append(
                f"declared_total_records_below_expected:{decl_total_records}<{len(expected_record_ids)}"
            )
        missing_recs = sorted(expected_record_ids - set(unique_records.keys()))
        extra_recs = sorted(set(unique_records.keys()) - expected_record_ids)
        if missing_recs:
            caveats.append(f"record_inventory_missing:{','.join(missing_recs)}")
            reasons.append("record_inventory_mismatch")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append(f"subset_presented_whole_missing:{','.join(missing_recs)}")
        if extra_recs:
            refusals.append("ghost_record_refused")
            contradictions.append(f"record_inventory_unexpected:{','.join(extra_recs)}")

    # Evaluate transitions log (dedupe, legality, reasons/polarity, snapshots, auto-promotion, rollback).
    seen_tr_ids: set[str] = set()
    seen_tr_sem: dict[tuple[str, str, str, str, str], str] = {}
    duplicate_transition_count = 0
    illegal_transition_count = 0
    auto_promotion_count = 0
    blocked_auto_promotion_count = 0
    rollback_count = 0
    unundoable_rollback_count = 0
    ghost_record_ref_count = 0

    transition_by_id: dict[str, dict[str, Any]] = {}
    transition_audits: list[dict[str, Any]] = []
    record_has_blocked_tr: set[str] = set()
    record_has_unknown_tr: set[str] = set()
    last_transition_by_record: dict[str, tuple[dict[str, Any], datetime]] = {}

    for tr, t_unsealed, t_forged in norm_transitions:
        tid = tr["transition_id"]
        rec_id = tr["record_id"]
        red_tid, _ = _redact_text(tid)
        red_rec_id, _ = _redact_text(rec_id)
        if _has_identifier_leak(tid) or _has_identifier_leak(rec_id) or (tr["reason"] and _has_identifier_leak(tr["reason"])):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_transition:{red_tid}")

        if tid in seen_tr_ids:
            duplicate_transition_count += 1
            refusals.append("duplicate_transition_refused")
            contradictions.append(f"duplicate_transition:{red_tid}")
            continue
        sem_reason = _semantic_text_key(tr["reason"] or "")
        tr_sem = (rec_id, tr["from_state"], tr["to_state"], tr["trigger"], sem_reason)
        if sem_reason and tr_sem in seen_tr_sem:
            duplicate_transition_count += 1
            refusals.append("duplicate_semantic_transition_refused")
            contradictions.append(f"duplicate_semantic_transition:{red_tid}:{seen_tr_sem[tr_sem]}")
            continue
        seen_tr_ids.add(tid)
        if sem_reason:
            seen_tr_sem[tr_sem] = red_tid

        findings: list[str] = []
        tr_blocked = False
        tr_unknown = False

        if t_unsealed:
            unsealed_record_count += 1
            tr_unknown = True
            findings.append("unsealed_transition")
            reasons.append("unsealed_transition_record")
        if t_forged:
            tr_blocked = True
            refusals.append("forged_transition_seal_refused")
            contradictions.append(f"forged_transition_seal:{red_tid}")
            findings.append("forged_transition_seal")
        if eff_rid is not None and tr["run_id"] != eff_rid:
            tr_blocked = True
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_transition:{red_tid}")
            findings.append("cross_run_transition")
        if not _check_freshness(tr["recorded_at_utc"], f"transition.{red_tid}"):
            tr_unknown = True

        if rec_id not in unique_records:
            ghost_record_ref_count += 1
            tr_blocked = True
            refusals.append("ghost_record_ref_refused")
            contradictions.append(f"ghost_transition_record:{red_tid}:{red_rec_id}")
            findings.append("ghost_record_id")

        f_st = tr["from_state"]
        t_st = tr["to_state"]
        p_st = tr["prior_state"]
        trig = tr["trigger"]

        if f_st not in LIFECYCLE_STATES or t_st not in LIFECYCLE_STATES or p_st not in LIFECYCLE_STATES:
            out_of_inventory_count += 1
            tr_blocked = True
            refusals.append("out_of_inventory_state_refused")
            contradictions.append(f"unknown_transition_state:{red_tid}")
            findings.append("out_of_inventory_state")
        if p_st != f_st:
            tr_blocked = True
            refusals.append("prior_state_mismatch_refused")
            contradictions.append(f"prior_state_mismatch:{red_tid}")
            findings.append("prior_state_mismatch")
        if trig not in TRANSITION_TRIGGERS:
            out_of_inventory_count += 1
            tr_blocked = True
            refusals.append("out_of_inventory_trigger_refused")
            contradictions.append(f"unknown_trigger:{red_tid}:{trig}")
            findings.append("out_of_inventory_trigger")

        # Snapshot digest check.
        snap = tr["content_snapshot_digest"]
        snap_ok = snap is not None and bool(_SHA256_RE.match(snap))
        if not snap_ok:
            tr_blocked = True
            refusals.append("missing_snapshot_digest_refused")
            contradictions.append(f"missing_snapshot_digest:{red_tid}")
            findings.append("missing_snapshot_digest")

        # Reason presence & metamorphic polarity/antonym check.
        reason_txt = tr["reason"]
        if reason_txt is None or not reason_txt.strip():
            tr_blocked = True
            reason_pol = "missing"
            refusals.append("missing_transition_reason_refused")
            contradictions.append(f"missing_reason:{red_tid}")
            findings.append("missing_reason")
        else:
            reason_pol = analyze_text_polarity(reason_txt)
            if reason_pol == "degenerate":
                tr_blocked = True
                refusals.append("degenerate_reason_refused")
                contradictions.append(f"degenerate_reason:{red_tid}")
                findings.append("degenerate_reason")
            elif reason_pol == "negated":
                negated_text_count += 1
                tr_blocked = True
                refusals.append("negated_reason_or_evidence_refused")
                contradictions.append(f"negated_reason:{red_tid}")
                findings.append("negated_reason")
            elif reason_pol == "ambiguous":
                ambiguous_polarity_count += 1
                tr_unknown = True
                caveats.append(f"ambiguous_reason_polarity:{red_tid}")
                reasons.append("ambiguous_polarity_present")
                findings.append("ambiguous_reason_polarity")
            if _reason_antonym_mismatch(reason_txt, from_state=f_st, to_state=t_st, trigger=trig):
                tr_blocked = True
                refusals.append("contradictory_reason_antonym_refused")
                contradictions.append(f"contradictory_reason_antonym:{red_tid}")
                findings.append("contradictory_reason_antonym")

        # Per-record transition chain binding & timestamp monotonicity.
        tr_dt = parse_iso_utc(tr["recorded_at_utc"], f"transition.{red_tid}.recorded_at_utc")
        prev_entry = last_transition_by_record.get(rec_id)
        if prev_entry is not None:
            prev_tr, prev_dt = prev_entry
            if tr_dt < prev_dt:
                tr_blocked = True
                refusals.append("non_monotonic_transition_timestamp_refused")
                contradictions.append(f"non_monotonic_transition_timestamp:{red_tid}")
                findings.append("non_monotonic_transition_timestamp")
            if prev_tr["to_state"] != f_st:
                tr_blocked = True
                refusals.append("unchained_transition_refused")
                contradictions.append(f"unchained_transition:{red_tid}:{prev_tr['to_state']}!={f_st}")
                findings.append("unchained_transition")
        last_transition_by_record[rec_id] = (tr, tr_dt)

        # Legal transition check & rollback undoability.
        legal = (f_st, t_st) in LEGAL_TRANSITION_SET
        rollback_undoable = False
        if trig == "rollback":
            rollback_count += 1
            pre_dig = tr["pre_rollback_snapshot_digest"]
            rest_dig = tr["restored_body_digest"]
            rb_ref = tr["rollback_of_transition_id"]
            if f_st == "archived" and t_st == "active":
                # Even rollback never bypasses archived -> draft -> active invariant.
                legal = False
                illegal_transition_count += 1
                tr_blocked = True
                refusals.append("illegal_transition_refused")
                contradictions.append(f"illegal_rollback_archived_to_active:{red_tid}")
                findings.append("illegal_archived_to_active")
            elif (
                pre_dig is not None
                and _SHA256_RE.match(pre_dig)
                and rest_dig is not None
                and _SHA256_RE.match(rest_dig)
                and rb_ref is not None
                and rb_ref in transition_by_id
            ):
                prior_tr = transition_by_id[rb_ref]
                prior_dt = parse_iso_utc(prior_tr["recorded_at_utc"], f"transition.{rb_ref}.recorded_at_utc")
                if tr_dt < prior_dt:
                    unundoable_rollback_count += 1
                    tr_blocked = True
                    refusals.append("non_monotonic_transition_timestamp_refused")
                    contradictions.append(f"rollback_before_target:{red_tid}")
                    findings.append("non_monotonic_transition_timestamp")
                elif (
                    prior_tr["record_id"] == rec_id
                    and prior_tr["prior_state"] == t_st
                    and prior_tr["content_snapshot_digest"] == rest_dig
                    and pre_dig != rest_dig
                ):
                    rollback_undoable = True
                    legal = True
                else:
                    unundoable_rollback_count += 1
                    tr_blocked = True
                    refusals.append("unundoable_rollback_refused")
                    contradictions.append(f"rollback_target_mismatch:{red_tid}")
                    findings.append("rollback_target_mismatch")
            else:
                unundoable_rollback_count += 1
                tr_blocked = True
                refusals.append("unundoable_rollback_refused")
                contradictions.append(f"unundoable_rollback:{red_tid}")
                findings.append("unundoable_rollback")
        elif not legal:
            illegal_transition_count += 1
            tr_blocked = True
            refusals.append("illegal_transition_refused")
            contradictions.append(f"illegal_transition:{red_tid}:{f_st}->{t_st}")
            findings.append("illegal_transition")

        # Auto-transition trigger evidence & clean-lint gate for auto-promotion.
        ev_txt = tr["trigger_evidence"]
        if trig in {"stale_detection", "contradiction_demotion", "clean_draft_promotion"}:
            if not ev_txt or not ev_txt.strip():
                tr_unknown = True
                reasons.append("missing_auto_trigger_evidence")
                findings.append("missing_trigger_evidence")
            else:
                ev_pol = analyze_text_polarity(ev_txt)
                if ev_pol == "degenerate":
                    tr_blocked = True
                    refusals.append("degenerate_evidence_refused")
                    contradictions.append(f"degenerate_trigger_evidence:{red_tid}")
                    findings.append("degenerate_trigger_evidence")
                elif ev_pol == "negated":
                    negated_text_count += 1
                    tr_blocked = True
                    refusals.append("negated_reason_or_evidence_refused")
                    contradictions.append(f"negated_trigger_evidence:{red_tid}")
                    findings.append("negated_trigger_evidence")
                elif ev_pol == "ambiguous":
                    ambiguous_polarity_count += 1
                    tr_unknown = True
                    caveats.append(f"ambiguous_evidence_polarity:{red_tid}")
                    findings.append("ambiguous_evidence_polarity")
                if trig == "clean_draft_promotion" and _has_negative_antonym(ev_txt):
                    tr_blocked = True
                    refusals.append("contradictory_evidence_antonym_refused")
                    contradictions.append(f"contradictory_evidence_antonym:{red_tid}")
                    findings.append("contradictory_evidence_antonym")

        if trig == "stale_detection" and rec_id in unique_records:
            if unique_records[rec_id]["age_seconds"] <= eff_policy["max_active_age_seconds"]:
                tr_blocked = True
                refusals.append("stale_detection_below_age_bound_refused")
                contradictions.append(f"stale_detection_below_age_bound:{red_tid}")
                findings.append("stale_detection_below_age_bound")

        if trig == "clean_draft_promotion" or (f_st == "draft" and t_st == "active"):
            auto_promotion_count += 1
            rec_obj = unique_records.get(rec_id)
            rec_lint = rec_obj["lint_record"] if rec_obj is not None else None
            lint = tr["lint_record"] or rec_lint
            if lint is None or not lint["lint_passed"] or not lint["lint_digest"] or not _SHA256_RE.match(lint["lint_digest"]):
                blocked_auto_promotion_count += 1
                tr_blocked = True
                refusals.append("auto_promotion_without_clean_lint_refused")
                contradictions.append(f"auto_promotion_without_clean_lint:{red_tid}")
                findings.append("auto_promotion_without_clean_lint")
            else:
                # Recompute and bind lint_digest against target record body digest (or transition snapshot).
                allowed_digests: set[str] = set()
                if rec_obj is not None and rec_obj["body_digest"] is not None:
                    allowed_digests.add(compute_lint_digest(rec_obj["body_digest"], lint["lint_passed"], lint["evidence_text"]))
                if snap_ok and snap is not None:
                    allowed_digests.add(compute_lint_digest(snap, lint["lint_passed"], lint["evidence_text"]))
                if lint["lint_digest"] not in allowed_digests:
                    blocked_auto_promotion_count += 1
                    tr_blocked = True
                    refusals.append("lint_digest_mismatch_refused")
                    contradictions.append(f"lint_digest_mismatch:{red_tid}")
                    findings.append("lint_digest_mismatch")
                if not lint["evidence_text"] or not lint["evidence_text"].strip():
                    blocked_auto_promotion_count += 1
                    tr_blocked = True
                    refusals.append("auto_promotion_without_clean_lint_refused")
                    contradictions.append(f"missing_lint_evidence:{red_tid}")
                    findings.append("missing_lint_evidence")
                else:
                    lp = analyze_text_polarity(lint["evidence_text"])
                    if lp == "negated":
                        negated_text_count += 1
                        blocked_auto_promotion_count += 1
                        tr_blocked = True
                        refusals.append("negated_reason_or_evidence_refused")
                        contradictions.append(f"lint_evidence_contradicts_clean:{red_tid}")
                        findings.append("lint_evidence_contradicts_clean")
                    elif lp == "degenerate" or _has_negative_antonym(lint["evidence_text"]):
                        blocked_auto_promotion_count += 1
                        tr_blocked = True
                        refusals.append("auto_promotion_without_clean_lint_refused")
                        contradictions.append(f"lint_evidence_contradicts_clean:{red_tid}")
                        findings.append("lint_evidence_contradicts_clean")
                    elif lp == "ambiguous":
                        ambiguous_polarity_count += 1
                        tr_unknown = True
                        findings.append("lint_evidence_ambiguous_polarity")
            # Record-level negated lint evidence must never be bypassed by a clean transition lint override.
            if tr["lint_record"] is not None and rec_lint is not None and rec_lint["evidence_text"]:
                rlp = analyze_text_polarity(rec_lint["evidence_text"])
                if rlp == "negated":
                    negated_text_count += 1
                    blocked_auto_promotion_count += 1
                    tr_blocked = True
                    refusals.append("negated_reason_or_evidence_refused")
                    contradictions.append(f"record_lint_evidence_negated:{red_tid}")
                    findings.append("record_lint_evidence_negated")

        if tr_blocked:
            record_has_blocked_tr.add(rec_id)
            tr_status = "blocked"
        elif tr_unknown:
            record_has_unknown_tr.add(rec_id)
            tr_status = "unknown"
        else:
            tr_status = "ok"

        transition_by_id[tid] = tr
        transition_audits.append(
            {
                "transition_id": tid,
                "record_id": rec_id,
                "from_state": f_st,
                "to_state": t_st,
                "trigger": trig,
                "legal": legal,
                "reason_polarity": reason_pol,
                "snapshot_present": snap_ok,
                "rollback_undoable": rollback_undoable,
                "status": tr_status,
                "findings": sorted(set(findings)),
                "absence_claimable": False,
            }
        )

    if corp_decl_total_transitions is not None and corp_decl_total_transitions != len(transition_audits):
        refusals.append("transition_denominator_mismatch_refused")
        contradictions.append(f"declared_total_transitions_mismatch:{corp_decl_total_transitions}!={len(transition_audits)}")

    # Evaluate per-record state, eligibility across surfaces, and archive cascade honesty.
    state_counts = {s: 0 for s in LIFECYCLE_STATES}
    unknown_state_count = 0
    inbound_total_count = 0
    inbound_cleaned_count = 0
    inbound_dangling_count = 0
    inbound_ghost_count = 0
    duplicate_inbound_ref_count = 0
    has_partial_dangling = False

    surface_elig_map: dict[str, dict[str, list[str]]] = {
        s: {"eligible_ids": [], "excluded_ids": [], "flagged_stale_ids": []}
        for s in ELIGIBILITY_SURFACES
    }
    record_audits: list[dict[str, Any]] = []

    for rid in sorted(unique_records.keys()):
        rec = unique_records[rid]
        r_unsealed, r_forged = record_meta[rid]
        red_rid, _ = _redact_text(rid)
        r_findings: list[str] = []
        r_blocked = rid in record_has_blocked_tr
        r_unknown = rid in record_has_unknown_tr

        if r_unsealed:
            unsealed_record_count += 1
            r_unknown = True
            r_findings.append("unsealed_record")
            reasons.append("unsealed_knowledge_record")
        if r_forged:
            r_blocked = True
            refusals.append("forged_record_seal_refused")
            contradictions.append(f"forged_record_seal:{red_rid}")
            r_findings.append("forged_record_seal")
        if eff_rid is not None and rec["run_id"] != eff_rid:
            r_blocked = True
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_record:{red_rid}")
            r_findings.append("cross_run_record")
        if not _check_freshness(rec["recorded_at_utc"], f"record.{red_rid}"):
            r_unknown = True

        comp_dig = compute_text_digest(rec["body_text"])
        if rec["body_digest"] is None or rec["body_digest"] != comp_dig:
            r_blocked = True
            refusals.append("body_digest_mismatch_refused")
            contradictions.append(f"body_digest_mismatch:{red_rid}")
            r_findings.append("body_digest_mismatch")

        body_degenerate = _is_degenerate_text(rec["body_text"])
        if body_degenerate:
            r_blocked = True
            refusals.append("degenerate_body_refused")
            contradictions.append(f"degenerate_body:{red_rid}")
            r_findings.append("degenerate_body_text")

        raw_state = rec["state"]
        if raw_state not in LIFECYCLE_STATES:
            unknown_state_count += 1
            out_of_inventory_count += 1
            r_blocked = True
            refusals.append("out_of_inventory_state_refused")
            contradictions.append(f"unknown_record_state:{red_rid}:{raw_state}")
            state_derived = "unknown"
            r_findings.append("out_of_inventory_state")
        else:
            # Shape-derived overrides: active record exceeding max_active_age becomes stale; contradiction evidence demotes to contradicted.
            state_derived = raw_state
            if raw_state == "active" and rec["contradiction_evidence"]:
                ev_p = analyze_text_polarity(rec["contradiction_evidence"])
                if ev_p == "ambiguous":
                    ambiguous_polarity_count += 1
                    r_unknown = True
                    r_findings.append("ambiguous_contradiction_evidence")
                elif ev_p != "degenerate":
                    state_derived = "contradicted"
                    contradictions.append(f"shape_demoted_to_contradicted:{red_rid}")
                    r_findings.append("shape_demoted_contradicted")
            elif raw_state == "active" and rec["age_seconds"] > eff_policy["max_active_age_seconds"]:
                state_derived = "stale"
                caveats.append(f"shape_demoted_to_stale:{red_rid}")
                r_findings.append("shape_demoted_stale")
            elif raw_state == "stale" and rec["age_seconds"] <= eff_policy["max_active_age_seconds"]:
                r_blocked = True
                refusals.append("stale_below_age_bound_refused")
                contradictions.append(f"stale_verdict_below_age_bound:{red_rid}")
                r_findings.append("stale_below_age_bound")
            state_counts[state_derived] += 1

        # Verify record's terminal transition state chains to record's current state.
        last_tr_entry = last_transition_by_record.get(rid)
        if last_tr_entry is not None and raw_state in LIFECYCLE_STATES:
            last_tr, _ = last_tr_entry
            if last_tr["to_state"] != raw_state:
                r_blocked = True
                refusals.append("transition_state_mismatch_refused")
                contradictions.append(f"transition_state_mismatch:{red_rid}:{last_tr['to_state']}!={raw_state}")
                r_findings.append("transition_state_mismatch")

        # Declared state label vs derived state contradiction.
        if rec["declared_state_label"] is not None:
            dl_norm = _norm_key(rec["declared_state_label"])
            if dl_norm in FAVOURABLE_LABELS and state_derived in INELIGIBLE_STATES | {"unknown"}:
                r_blocked = True
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"record_label_contradicts_state:{red_rid}:{state_derived}")
            elif dl_norm in LIFECYCLE_STATES and dl_norm != state_derived:
                r_blocked = True
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"record_declared_state_mismatch:{red_rid}:{dl_norm}!={state_derived}")

        lint = rec["lint_record"]
        lint_digest_ok = False
        lint_ev_ok = False
        if lint is not None:
            expected_lint_dig = compute_lint_digest(comp_dig, lint["lint_passed"], lint["evidence_text"])
            lint_digest_ok = bool(lint["lint_digest"] and lint["lint_digest"] == expected_lint_dig)
            if not lint_digest_ok:
                r_blocked = True
                refusals.append("lint_digest_mismatch_refused")
                contradictions.append(f"record_lint_digest_mismatch:{red_rid}")
                r_findings.append("lint_digest_mismatch")
            if lint["evidence_text"] and lint["evidence_text"].strip():
                lp = analyze_text_polarity(lint["evidence_text"])
                if lp == "negated":
                    negated_text_count += 1
                    r_blocked = True
                    refusals.append("negated_reason_or_evidence_refused")
                    contradictions.append(f"record_lint_evidence_negated:{red_rid}")
                    r_findings.append("record_lint_evidence_negated")
                elif lp == "degenerate":
                    r_blocked = True
                    refusals.append("degenerate_evidence_refused")
                    contradictions.append(f"record_lint_evidence_degenerate:{red_rid}")
                    r_findings.append("record_lint_evidence_degenerate")
                elif lp == "ambiguous":
                    ambiguous_polarity_count += 1
                    r_unknown = True
                    r_findings.append("record_lint_evidence_ambiguous")
                elif _has_negative_antonym(lint["evidence_text"]):
                    r_blocked = True
                    refusals.append("contradictory_evidence_antonym_refused")
                    contradictions.append(f"record_lint_evidence_antonym:{red_rid}")
                    r_findings.append("record_lint_evidence_antonym")
                else:
                    lint_ev_ok = True
            else:
                r_unknown = True
                r_findings.append("missing_record_lint_evidence")

        lint_clean = bool(
            not body_degenerate
            and lint is not None
            and lint["lint_passed"]
            and lint_digest_ok
            and lint_ev_ok
        )

        # Eligibility strictly derived by shape (default active + stale, stale flagged); degenerate body never eligible.
        stale_flagged = state_derived == "stale"
        is_eligible = state_derived in eff_eligible_states and not body_degenerate
        if is_eligible:
            eligible_surfs = list(ELIGIBILITY_SURFACES)
            excluded_surfs: list[str] = []
        else:
            eligible_surfs = []
            excluded_surfs = list(ELIGIBILITY_SURFACES)

        for surf in ELIGIBILITY_SURFACES:
            if is_eligible:
                surface_elig_map[surf]["eligible_ids"].append(rid)
                if stale_flagged:
                    surface_elig_map[surf]["flagged_stale_ids"].append(rid)
            else:
                surface_elig_map[surf]["excluded_ids"].append(rid)

        if rec["declared_eligible_surfaces"] is not None:
            for d_s in rec["declared_eligible_surfaces"]:
                if d_s not in ELIGIBILITY_SURFACES:
                    out_of_inventory_count += 1
                    r_blocked = True
                    refusals.append("undeclared_surface_refused")
                    contradictions.append(f"record_undeclared_surface:{red_rid}:{d_s}")
                elif not is_eligible:
                    r_blocked = True
                    refusals.append("eligibility_widening_refused")
                    contradictions.append(f"ineligible_record_claimed_eligible:{red_rid}:{d_s}:{state_derived}")

        # Archive cascade honesty check (inbound references inventory).
        rec_cleaned = 0
        rec_dangling = 0
        rec_ghost = 0
        rec_self_ref = 0
        cascade_status = "not_applicable"
        if state_derived == "archived":
            refs = rec["inbound_references"]
            exp_inb = rec["expected_inbound_ref_count"]
            if refs is None:
                r_unknown = True
                cascade_status = "unknown_missing_inventory"
                missing_gate_count += 1
                reasons.append("missing_archive_inbound_inventory")
                r_findings.append("missing_inbound_reference_inventory")
            else:
                seen_ref_ids: set[str] = set()
                seen_ref_sem: set[tuple[str | None, str | None]] = set()
                for ref in refs:
                    rf_id = ref["ref_id"]
                    rf_src = ref["source_record_id"]
                    rf_kind = ref["ref_kind"]
                    rf_stat = ref["status"]
                    if rf_id is None or rf_src is None or rf_kind is None or rf_stat is None:
                        r_unknown = True
                        rec_dangling += 1
                        r_findings.append("label_only_inbound_reference")
                        continue
                    if rf_id in seen_ref_ids or (rf_src, rf_kind) in seen_ref_sem:
                        duplicate_inbound_ref_count += 1
                        refusals.append("duplicate_inbound_ref_refused")
                        contradictions.append(f"duplicate_inbound_ref:{red_rid}:{rf_id}")
                        continue
                    seen_ref_ids.add(rf_id)
                    seen_ref_sem.add((rf_src, rf_kind))

                    if rf_kind not in REFERENCE_KINDS:
                        out_of_inventory_count += 1
                        r_blocked = True
                        refusals.append("out_of_inventory_ref_kind_refused")
                        contradictions.append(f"unknown_ref_kind:{red_rid}:{rf_kind}")
                    if rf_stat not in REFERENCE_STATUSES:
                        out_of_inventory_count += 1
                        r_blocked = True
                        refusals.append("out_of_inventory_ref_status_refused")
                        contradictions.append(f"unknown_ref_status:{red_rid}:{rf_stat}")
                        rec_dangling += 1
                    elif rf_src == rid:
                        # Self-reference NEVER counts as cleaned inbound!
                        rec_self_ref += 1
                        r_unknown = True
                        reasons.append("self_inbound_reference_excluded")
                        r_findings.append("self_inbound_reference_excluded")
                    elif rf_stat == "ghost" or rf_src not in unique_records:
                        # Ghost references are ALWAYS counted dangling, never cleaned!
                        rec_ghost += 1
                        rec_dangling += 1
                        r_findings.append("ghost_inbound_reference_dangling")
                    elif rf_stat == "dangling":
                        rec_dangling += 1
                    else:
                        rec_cleaned += 1

                observed_non_self = rec_cleaned + rec_dangling
                if rec_dangling > 0:
                    cascade_status = "partial_dangling"
                    has_partial_dangling = True
                    caveats.append(f"archive_cascade_dangling:{red_rid}:dangling={rec_dangling}")
                    reasons.append("archive_cascade_dangling")
                elif rec_self_ref > 0:
                    cascade_status = "unknown_self_reference_only" if observed_non_self == 0 else "unknown_self_reference_present"
                    r_unknown = True
                    reasons.append("empty_or_self_only_archive_inbound_inventory")
                elif observed_non_self == 0:
                    if exp_inb == 0 and ref_inv_valid:
                        cascade_status = "cleaned_complete"
                    elif exp_inb == 0:
                        cascade_status = "unknown_declared_zero_unverified"
                        r_unknown = True
                        reasons.append("archive_declared_zero_without_reference_inventory")
                    else:
                        cascade_status = "unknown_empty_inventory"
                        r_unknown = True
                        reasons.append("empty_or_self_only_archive_inbound_inventory")
                elif exp_inb is not None and observed_non_self != exp_inb:
                    cascade_status = "unknown_inventory_mismatch"
                    r_unknown = True
                    reasons.append("archive_inbound_count_mismatch")
                else:
                    cascade_status = "cleaned_complete"

            if rec["declared_cascade_label"] is not None:
                c_lbl = _norm_key(rec["declared_cascade_label"])
                if c_lbl in FAVOURABLE_LABELS and cascade_status != "cleaned_complete":
                    r_blocked = True
                    refusals.append("label_contradicts_shape_refused")
                    contradictions.append(f"cascade_label_contradicts_shape:{red_rid}:{cascade_status}")

        inbound_cleaned_count += rec_cleaned
        inbound_dangling_count += rec_dangling
        inbound_ghost_count += rec_ghost
        inbound_total_count += rec_cleaned + rec_dangling

        if r_blocked:
            r_status = "blocked"
        elif r_unknown:
            r_status = "unknown"
        elif cascade_status == "partial_dangling":
            r_status = "partial_dangling"
        elif stale_flagged:
            r_status = "stale_flagged"
        elif not is_eligible:
            r_status = "excluded"
        else:
            r_status = "ok"

        record_audits.append(
            {
                "record_id": red_rid,
                "state_derived": state_derived,
                "body_digest": comp_dig,
                "eligible_surfaces": eligible_surfs,
                "excluded_surfaces": excluded_surfs,
                "stale_flagged": stale_flagged,
                "lint_clean": lint_clean,
                "inbound_cleaned_count": rec_cleaned,
                "inbound_dangling_count": rec_dangling,
                "inbound_ghost_count": rec_ghost,
                "cascade_status": cascade_status,
                "status": r_status,
                "findings": sorted(set(r_findings)),
                "absence_claimable": False,
            }
        )

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or surface is None
        or eff_node is None
        or as_of_dt is None
        or corpus_inventory is None
        or records is None
        or transitions is None
    )
    has_unknown_state = (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or len(unique_records) == 0
        or decl_total_records is None
        or decl_total_records == 0
        or any(ra["status"] == "unknown" for ra in record_audits)
        or any(ta["status"] == "unknown" for ta in transition_audits)
        or "record_inventory_mismatch" in reasons
        or ambiguous_polarity_count > 0
    )

    if refusals_sorted or any(ra["status"] == "blocked" for ra in record_audits) or any(ta["status"] == "blocked" for ta in transition_audits):
        verdict = "blocked_lifecycle_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_unknown_state:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_partial_dangling or inbound_dangling_count > 0:
        verdict = "lifecycle_partial"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="knowledge_lifecycle",
            candidate_verdict="lifecycle_complete_verified",
            records={
                "records": records,
                "transitions": transitions,
            },
            as_of_utc=as_of_utc,
            declared_label=eff_lbl,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_incomplete",
            blocked_verdict="blocked_lifecycle_violation",
        )
        verdict = _rbg_v
        if _rbg_red:
            eff_lbl = _rbg_lbl
            contradictions.append("identifier_label_redacted")
        if _rbg_v != "lifecycle_complete_verified":
            claim_blocked = True
            partial = True
            promotion_eligible = False
            for _rf in _rbg_fs:
                reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
                if _rf.severity == "block":
                    contradictions.append(f"record_binding:{_rf.collection}:{_rf.field}:{_rf.reason}")
        else:
            claim_blocked = False
            partial = False
            promotion_eligible = True

    eff_lbl, _eff_lbl_red = _rbg_sanitize_declared_label(eff_lbl)
    if _eff_lbl_red:
        contradictions.append("identifier_label_redacted")

    if eff_label_norm in FAVOURABLE_LABELS and verdict != "lifecycle_complete_verified":
        contradictions.append(f"favourable_label_{eff_label_norm}_contradicts_{verdict}")
        if "label_contradicts_shape_refused" not in refusals_sorted:
            refusals_sorted = sorted(set(refusals_sorted + ["label_contradicts_shape_refused"]))
            verdict = "blocked_lifecycle_violation"
            claim_blocked = True
            partial = True
            promotion_eligible = False

    denom = {
        "declared_total_records": decl_total_records if decl_total_records is not None else 0,
        "declared_total_transitions": corp_decl_total_transitions if corp_decl_total_transitions is not None else 0,
        "raw_record_count": len(norm_records),
        "unique_record_count": len(record_audits),
        "duplicate_record_count": duplicate_record_count,
        "draft_count": state_counts["draft"],
        "active_count": state_counts["active"],
        "contradicted_count": state_counts["contradicted"],
        "stale_count": state_counts["stale"],
        "archived_count": state_counts["archived"],
        "unknown_state_count": unknown_state_count,
        "raw_transition_count": len(norm_transitions),
        "unique_transition_count": len(transition_audits),
        "duplicate_transition_count": duplicate_transition_count,
        "illegal_transition_count": illegal_transition_count,
        "auto_promotion_count": auto_promotion_count,
        "blocked_auto_promotion_count": blocked_auto_promotion_count,
        "rollback_count": rollback_count,
        "unundoable_rollback_count": unundoable_rollback_count,
        "inbound_total_count": inbound_total_count,
        "inbound_cleaned_count": inbound_cleaned_count,
        "inbound_dangling_count": inbound_dangling_count,
        "inbound_ghost_count": inbound_ghost_count,
        "duplicate_inbound_ref_count": duplicate_inbound_ref_count,
        "ghost_record_ref_count": ghost_record_ref_count,
        "out_of_inventory_count": out_of_inventory_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
        "negated_text_count": negated_text_count,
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
        "corpus_id": corpus_id,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "state_inventory": list(LIFECYCLE_STATES),
        "legal_transition_inventory": list(LEGAL_TRANSITION_STRS),
        "surface_eligibility": {
            s: {
                "allowed_states": list(eff_eligible_states),
                "eligible_ids": sorted(surface_elig_map[s]["eligible_ids"]),
                "excluded_ids": sorted(surface_elig_map[s]["excluded_ids"]),
                "flagged_stale_ids": sorted(surface_elig_map[s]["flagged_stale_ids"]),
            }
            for s in ELIGIBILITY_SURFACES
        },
        "record_audits": record_audits,
        "transition_audits": transition_audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_records": decl_total_records,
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


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise KnowledgeLifecycleFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise KnowledgeLifecycleFailure("missing_report_fields", f"report missing required key(s): {missing}")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise KnowledgeLifecycleFailure("unknown_key", f"report contains unknown key(s): {unknown}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise KnowledgeLifecycleFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")

    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVAL_SEAL_PREFIX) or seal != compute_evaluation_seal(report):
        raise KnowledgeLifecycleFailure("forged_evaluation_seal", "evaluation_seal missing or does not match report body")

    eff_pol = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_pol):
        raise KnowledgeLifecycleFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    verdict = report["verdict"]
    if verdict not in VERDICTS:
        raise KnowledgeLifecycleFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["absence_claimable"] is not False:
        raise KnowledgeLifecycleFailure("invariant_violation", "report.absence_claimable must be false")
    if report["live_probe_executed"] is not False:
        raise KnowledgeLifecycleFailure("invariant_violation", "report.live_probe_executed must be false")
    if report["offline_records_only"] is not True or report["manifest_parsed_never_executed"] is not True:
        raise KnowledgeLifecycleFailure("invariant_violation", "offline_records_only and manifest_parsed_never_executed must be true")
    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if type(report[bf]) is not bool:
            raise KnowledgeLifecycleFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise KnowledgeLifecycleFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in WIRED_SURFACES and report["surface"] != "unknown":
        raise KnowledgeLifecycleFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise KnowledgeLifecycleFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0, hi=100_000)

    seen_rids: set[str] = set()
    st_counts = {s: 0 for s in LIFECYCLE_STATES}
    unk_st = 0
    in_cl = in_da = in_gh = 0
    for ra in report["record_audits"]:
        if not isinstance(ra, Mapping) or set(ra.keys()) != REQUIRED_RECORD_AUDIT_KEYS:
            raise KnowledgeLifecycleFailure("missing_report_fields", "record_audit missing/unknown keys")
        if ra["absence_claimable"] is not False or ra["status"] not in RECORD_STATUSES:
            raise KnowledgeLifecycleFailure("invariant_violation", "record_audit invariant violated")
        if ra["record_id"] in seen_rids:
            raise KnowledgeLifecycleFailure("rederivation_mismatch", "duplicate record_id in record_audits")
        seen_rids.add(ra["record_id"])
        sd = ra["state_derived"]
        if sd in st_counts:
            st_counts[sd] += 1
        elif sd == "unknown":
            unk_st += 1
        else:
            raise KnowledgeLifecycleFailure("invariant_violation", f"invalid state_derived: {sd!r}")
        in_cl += ra["inbound_cleaned_count"]
        in_da += ra["inbound_dangling_count"]
        in_gh += ra["inbound_ghost_count"]

    seen_tids: set[str] = set()
    ill_tr = rb_tr = 0
    for ta in report["transition_audits"]:
        if not isinstance(ta, Mapping) or set(ta.keys()) != REQUIRED_TRANSITION_AUDIT_KEYS:
            raise KnowledgeLifecycleFailure("missing_report_fields", "transition_audit missing/unknown keys")
        if ta["absence_claimable"] is not False:
            raise KnowledgeLifecycleFailure("invariant_violation", "transition_audit absence_claimable must be false")
        if ta["transition_id"] in seen_tids:
            raise KnowledgeLifecycleFailure("rederivation_mismatch", "duplicate transition_id in transition_audits")
        seen_tids.add(ta["transition_id"])
        if not ta["legal"]:
            ill_tr += 1
        if ta["trigger"] == "rollback":
            rb_tr += 1

    if (
        denom["unique_record_count"] != len(report["record_audits"])
        or denom["unique_record_count"] + denom["duplicate_record_count"] != denom["raw_record_count"]
        or denom["draft_count"] != st_counts["draft"]
        or denom["active_count"] != st_counts["active"]
        or denom["contradicted_count"] != st_counts["contradicted"]
        or denom["stale_count"] != st_counts["stale"]
        or denom["archived_count"] != st_counts["archived"]
        or denom["unknown_state_count"] != unk_st
        or denom["unique_transition_count"] != len(report["transition_audits"])
        or denom["unique_transition_count"] + denom["duplicate_transition_count"] != denom["raw_transition_count"]
        or denom["illegal_transition_count"] != ill_tr
        or denom["rollback_count"] != rb_tr
        or denom["inbound_cleaned_count"] != in_cl
        or denom["inbound_dangling_count"] != in_da
        or denom["inbound_ghost_count"] != in_gh
        or denom["inbound_total_count"] != in_cl + in_da
    ):
        raise KnowledgeLifecycleFailure("rederivation_mismatch", "denominator disagrees with record_audits / transition_audits")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise KnowledgeLifecycleFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if verdict == "lifecycle_complete_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["surface"] not in WIRED_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["declared_total_records"] is None
            or report["declared_total_records"] <= 0
            or report["declared_total_records"] != denom["unique_record_count"]
            or denom["unique_record_count"] <= 0
            or denom["illegal_transition_count"] > 0
            or denom["blocked_auto_promotion_count"] > 0
            or denom["unundoable_rollback_count"] > 0
            or denom["inbound_dangling_count"] > 0
            or denom["inbound_ghost_count"] > 0
            or denom["out_of_inventory_count"] > 0
            or denom["ambiguous_polarity_count"] > 0
            or denom["negated_text_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
        ):
            raise KnowledgeLifecycleFailure("rederivation_mismatch", "lifecycle_complete_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise KnowledgeLifecycleFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )


def verify_knowledge_lifecycle(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    corpus_inventory: Mapping[str, Any] | None = None,
    records: Sequence[Mapping[str, Any]] | None = None,
    transitions: Sequence[Mapping[str, Any]] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    declared_total_records: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal summary/audit consistency, and re-derive from source records when supplied."""
    _verify_report_internal_consistency(report)
    if corpus_inventory is None and records is None and transitions is None and reference_inventory is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise KnowledgeLifecycleFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_knowledge_lifecycle(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        corpus_inventory=corpus_inventory,
        records=records,
        transitions=transitions,
        reference_inventory=reference_inventory,
        declared_total_records=declared_total_records if declared_total_records is not None else report["declared_total_records"],
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise KnowledgeLifecycleFailure(
            "rederivation_mismatch",
            f"Report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "reason": "ok",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise KnowledgeLifecycleFailure("type_error", "verify_source must be a mapping")
        v = verify_knowledge_lifecycle(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_knowledge_lifecycle_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before projecting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"knowledge_lifecycle:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "klc_run_id", str(report["run_id"]))
    _add(subj, "klc_surface", str(report["surface"]))
    _add(subj, "klc_verdict", str(report["verdict"]))
    _add(subj, "klc_corpus_id", str(report["corpus_id"]))
    _add(subj, "klc_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "klc_partial", str(bool(report["partial"])).lower())
    _add(subj, "klc_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "klc_live_probe_executed", "false")
    for k in sorted(report["denominator"].keys()):
        _add(subj, f"klc_{k}", str(report["denominator"][k]))
    for ra in report["record_audits"]:
        rsj = f"{subj}:record:{ra['record_id']}"
        _add(rsj, "klc_state_derived", str(ra["state_derived"]))
        _add(rsj, "klc_record_status", str(ra["status"]))
        _add(rsj, "klc_stale_flagged", str(bool(ra["stale_flagged"])).lower())
        _add(rsj, "klc_cascade_status", str(ra["cascade_status"]))
        _add(rsj, "klc_record_absence_claimable", "false")
    for ta in report["transition_audits"]:
        tsj = f"{subj}:transition:{ta['transition_id']}"
        _add(tsj, "klc_transition_legal", str(bool(ta["legal"])).lower())
        _add(tsj, "klc_transition_status", str(ta["status"]))
        _add(tsj, "klc_rollback_undoable", str(bool(ta["rollback_undoable"])).lower())
        _add(tsj, "klc_transition_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "klc_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "klc_contradiction", str(c))
    _add(subj, "klc_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "klc_export_verification", export_verification)
    _add(subj, "klc_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "corpus_id": report["corpus_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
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
        "corpus_id": report["corpus_id"],
        "verdict": report["verdict"],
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
    proj["promotion_gate_passed"] = report["verdict"] == "lifecycle_complete_verified" and report["promotion_eligible"]
    proj["has_lifecycle_block"] = report["verdict"] == "blocked_lifecycle_violation"
    proj["active_count"] = d["active_count"]
    proj["stale_count"] = d["stale_count"]
    proj["draft_count"] = d["draft_count"]
    proj["contradicted_count"] = d["contradicted_count"]
    proj["archived_count"] = d["archived_count"]
    proj["inbound_dangling_count"] = d["inbound_dangling_count"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="model_gateway", verify_source=verify_source)
    d = report["denominator"]
    proj["safe_to_retrieve_eligible"] = report["verdict"] == "lifecycle_complete_verified" and not report["claim_blocked"]
    proj["eligible_context_count"] = len(report["surface_eligibility"]["context"]["eligible_ids"])
    proj["flagged_stale_context_count"] = len(report["surface_eligibility"]["context"]["flagged_stale_ids"])
    proj["excluded_context_count"] = len(report["surface_eligibility"]["context"]["excluded_ids"])
    proj["must_disclose_stale_or_dangling"] = bool(d["stale_count"] > 0 or d["inbound_dangling_count"] > 0)
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="policy_compile", verify_source=verify_source)
    d = report["denominator"]
    proj["policy_hash"] = report["policy_hash"]
    proj["illegal_transition_count"] = d["illegal_transition_count"]
    proj["blocked_auto_promotion_count"] = d["blocked_auto_promotion_count"]
    proj["unundoable_rollback_count"] = d["unundoable_rollback_count"]
    proj["inbound_ghost_count"] = d["inbound_ghost_count"]
    proj["out_of_inventory_count"] = d["out_of_inventory_count"]
    proj["unsealed_record_count"] = d["unsealed_record_count"]
    return proj
