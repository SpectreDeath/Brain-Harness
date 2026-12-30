"""Synthadoc #3 — Contradiction resolver (per-block edits, no sentence loss, bounded re-lint).

Pure-stdlib offline evaluator governing contradiction-resolution edits:
- Conflict records preserve both claims and their sources verbatim; contradicted
  pages remain excluded from clean retrieval until cleanly resolved and promoted.
- Human-reviewed and active pages are protected from silent auto-overwrite: an
  automated overwrite attempt is blocked, while flagging for human review yields
  ``resolution_partial`` (never silent promotion).
- Edit proposals are per-block ``include`` / ``skip`` sets bound to the page
  digest and per-block digests; approvals cover the exact proposed block edits
  (any changed block or ``include`` <-> ``skip`` flip after approval requires a
  new approval). Skipped blocks remain named unresolved and yield
  ``resolution_partial``, never complete.
- No-loss invariants are checked mechanically: every pre-edit sentence must be
  present post-edit (under meaning-preserving transforms) or explicitly listed in
  ``removed_sentences`` with a valid non-degenerate, non-negated reason; heading
  mutation is rejected; duplicate-section merges are allowed only when every
  sentence from both merged sections is preserved or explicitly removed with reason.
- Bounded re-lint loop: pre-write snapshot digest required before every write;
  rollback restores the exact pre-write snapshot digest; re-lint attempts are
  strictly numbered ``1..k`` with monotonic timestamps and capped at
  ``max_relint_attempts`` (floor >= 1); exhaustion escalates to human, never
  loops or force-promotes.
- Seven explicit inventories are declared and coverage-counted: contradicted
  claims per page, blocks per page, sentences pre/post edit, headings, approval
  scope, re-lint attempts, and unresolved/skipped blocks.
- Metamorphic surface-form checks preserve meaning across case/punctuation/
  whitespace/curly quotes/benign synonyms/independent reordering while detecting
  negation, double negation, ambiguous polarity, negation-scope moves, antonym
  swaps, role swaps, ``only``-scope moves, and ``include`` <-> ``skip`` flips.
- Unkeyed SHA-256 seals (``crpl:``, ``crpi:``, ``crcf:``, ``crep:``, ``crap:``,
  ``crex:``, ``crev:``): tamper-evident checksums, declared as recorded claims
  not cryptographic attestation.
- ``absence_claimable: false`` strictly on every verdict, record, audit,
  projection, and KG triple.

Concept mined from Synthadoc (``synthadoc-mining-2026-12-27.md`` #3); original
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

POLICY_SCHEMA = "contradiction_resolver.policy/1"
INVENTORY_SCHEMA = "contradiction_resolver.page_inventory/1"
CONFLICT_SCHEMA = "contradiction_resolver.conflict/1"
EDIT_PROPOSAL_SCHEMA = "contradiction_resolver.edit_proposal/1"
APPROVAL_SCHEMA = "contradiction_resolver.approval/1"
EXECUTION_SCHEMA = "contradiction_resolver.execution/1"
EVALUATION_SCHEMA = "contradiction_resolver.evaluation/1"
KG_TRIPLES_SCHEMA = "contradiction_resolver.kg_triples/1"

POLICY_SEAL_PREFIX = "crpl:"
INVENTORY_SEAL_PREFIX = "crpi:"
CONFLICT_SEAL_PREFIX = "crcf:"
PROPOSAL_SEAL_PREFIX = "crep:"
APPROVAL_SEAL_PREFIX = "crap:"
EXECUTION_SEAL_PREFIX = "crex:"
EVAL_SEAL_PREFIX = "crev:"
DIGEST_PREFIX = "sha256:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_knowledge_store",
    "live_llm_contradiction_editor",
    "live_obsidian_vault_sync",
    "live_human_approval_inbox",
)
BLOCK_KINDS: tuple[str, ...] = ("code", "heading", "list", "paragraph", "quote", "table")
EDIT_ACTIONS: tuple[str, ...] = ("include", "skip")
PAGE_STATUSES: tuple[str, ...] = ("active", "archived", "contradicted", "draft", "stale")
VERDICTS: tuple[str, ...] = (
    "resolution_complete_verified",
    "resolution_partial",
    "unknown_incomplete",
    "blocked_resolution_violation",
)
CONFLICT_STATUSES: tuple[str, ...] = (
    "resolved",
    "partial_skipped",
    "escalated",
    "flagged_human_review",
    "unknown",
    "blocked",
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "approved",
        "clean",
        "complete",
        "fully_resolved",
        "lossless",
        "no_loss",
        "ok",
        "pass",
        "promoted",
        "resolution_complete",
        "resolution_complete_verified",
        "resolved",
        "verified",
    }
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and synthetic fixtures only; live_knowledge_store, live_llm_contradiction_editor, live_obsidian_vault_sync, and live_human_approval_inbox are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (crpl:/crpi:/crcf:/crep:/crap:/crex:/crev:) provide tamper-evidence against accidental edits, not keyed cryptographic attestation or runtime origin proof.",
    "Records are recorded offline claims, not live editor writes, human inbox signatures, or external publisher attestations.",
    "Metamorphic polarity, antonym, role-order, and qualifier-scope checks use deterministic stdlib heuristics; arbitrary deep semantic entailment outside tracked shapes is out of scope.",
    "No-source verification/export validates seal and internal summary-to-audit cross-checks only (seal_and_shape_only_not_source_rederived); full source re-derivation requires raw page_inventory, conflicts, edit_proposals, approvals, and executions.",
    "Manifests are parsed as inert JSON with strict type/duplicate-key/non-finite checks and are never executed.",
)

MAX_FUTURE_SKEW_SECONDS = 300
MAX_PAGES_HARD = 1024
MAX_CONFLICTS_HARD = 1024
MAX_BLOCKS_HARD = 512
MAX_SENTENCES_HARD = 256
MAX_RELINT_ATTEMPTS_HARD = 10
MAX_STALENESS_HARD = 604_800
MIN_STALENESS_FLOOR = 60
MAX_TEXT_LEN = 4096

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_overwrite_human_active",
    "allow_unapproved_edit",
    "allow_stale_approval_digest",
    "allow_sentence_loss",
    "allow_heading_mutation",
    "allow_force_promote_on_exhaustion",
    "allow_write_without_snapshot",
    "allow_skip_as_complete",
    "allow_empty_inventory",
    "allow_weakened_inventory",
    "allow_trust_supplied_counts",
    "allow_skip_seal_verification",
    "allow_live_surface_probe",
)

POLICY_BOUND_KEYS: tuple[str, ...] = (
    "max_pages",
    "max_conflicts",
    "max_blocks_per_page",
    "max_sentences_per_block",
    "max_relint_attempts",
    "max_staleness_seconds",
    "min_expected_pages",
)

ALLOWED_POLICY_KEYS: frozenset[str] = (
    frozenset({"schema"}) | frozenset(POLICY_FLOOR_FLAG_KEYS) | frozenset(POLICY_BOUND_KEYS)
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_overwrite_human_active": False,
    "allow_unapproved_edit": False,
    "allow_stale_approval_digest": False,
    "allow_sentence_loss": False,
    "allow_heading_mutation": False,
    "allow_force_promote_on_exhaustion": False,
    "allow_write_without_snapshot": False,
    "allow_skip_as_complete": False,
    "allow_empty_inventory": False,
    "allow_weakened_inventory": False,
    "allow_trust_supplied_counts": False,
    "allow_skip_seal_verification": False,
    "allow_live_surface_probe": False,
    "max_pages": 128,
    "max_conflicts": 128,
    "max_blocks_per_page": 64,
    "max_sentences_per_block": 64,
    "max_relint_attempts": 3,
    "max_staleness_seconds": 86_400,
    "min_expected_pages": 1,
}

ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "expected_page_ids",
        "declared_block_kinds",
        "declared_edit_actions",
        "declared_total_pages",
        "declared_total_conflicts",
        "declared_max_relint_attempts",
        "page_inventory_seal",
    }
)
ALLOWED_CLAIM_KEYS: frozenset[str] = frozenset({"claim_id", "text", "source_id", "source_line"})
ALLOWED_BLOCK_KEYS: frozenset[str] = frozenset({"block_id", "block_kind", "heading", "text"})
ALLOWED_CONFLICT_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "conflict_id",
        "run_id",
        "page_id",
        "recorded_at_utc",
        "page_status",
        "human_reviewed",
        "auto_resolve_requested",
        "excluded_from_clean_retrieval",
        "page_digest",
        "claim_a",
        "claim_b",
        "pre_edit_blocks",
        "expected_block_count",
        "expected_sentence_count",
        "expected_heading_count",
        "conflict_seal",
    }
)
ALLOWED_CONFLICT_OPTIONAL_KEYS: frozenset[str] = frozenset({"declared_resolution_label"})
ALLOWED_CONFLICT_KEYS: frozenset[str] = ALLOWED_CONFLICT_REQUIRED_KEYS | ALLOWED_CONFLICT_OPTIONAL_KEYS

ALLOWED_BLOCK_EDIT_KEYS: frozenset[str] = frozenset({"block_id", "action", "reason", "target_block_digest"})
ALLOWED_REMOVED_SENTENCE_KEYS: frozenset[str] = frozenset({"sentence_text", "reason"})
ALLOWED_PROPOSAL_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "proposal_id",
        "run_id",
        "conflict_id",
        "page_id",
        "recorded_at_utc",
        "bound_page_digest",
        "block_edits",
        "removed_sentences",
        "proposal_seal",
    }
)
ALLOWED_PROPOSAL_OPTIONAL_KEYS: frozenset[str] = frozenset({"declared_proposal_label"})
ALLOWED_PROPOSAL_KEYS: frozenset[str] = ALLOWED_PROPOSAL_REQUIRED_KEYS | ALLOWED_PROPOSAL_OPTIONAL_KEYS

ALLOWED_APPROVED_EDIT_KEYS: frozenset[str] = frozenset({"block_id", "action", "target_block_digest"})
ALLOWED_APPROVAL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "approval_id",
        "run_id",
        "proposal_id",
        "conflict_id",
        "page_id",
        "approver_id",
        "recorded_at_utc",
        "approved_page_digest",
        "approved_block_edits",
        "approval_seal",
    }
)

ALLOWED_RELINT_ATTEMPT_KEYS: frozenset[str] = frozenset(
    {"attempt_num", "lint_passed", "lint_digest", "evidence_text", "recorded_at_utc"}
)
ALLOWED_EXECUTION_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "execution_id",
        "run_id",
        "conflict_id",
        "proposal_id",
        "approval_id",
        "page_id",
        "recorded_at_utc",
        "pre_write_snapshot_digest",
        "post_edit_blocks",
        "post_edit_digest",
        "relint_attempts",
        "rollback_performed",
        "promoted",
        "escalated_to_human",
        "execution_seal",
    }
)
ALLOWED_EXECUTION_OPTIONAL_KEYS: frozenset[str] = frozenset(
    {"rollback_restored_digest", "declared_execution_label"}
)
ALLOWED_EXECUTION_KEYS: frozenset[str] = ALLOWED_EXECUTION_REQUIRED_KEYS | ALLOWED_EXECUTION_OPTIONAL_KEYS

REQUIRED_CONFLICT_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "conflict_id",
        "page_id",
        "page_status",
        "human_reviewed",
        "both_claims_preserved",
        "excluded_from_clean_retrieval",
        "approval_verified",
        "pre_block_count",
        "post_block_count",
        "pre_sentence_count",
        "kept_sentence_count",
        "removed_with_reason_count",
        "dropped_sentence_count",
        "ghost_sentence_count",
        "heading_mutated",
        "duplicate_section_merged",
        "skipped_block_ids",
        "relint_attempt_count",
        "relint_passed",
        "snapshot_verified",
        "rollback_performed",
        "promoted",
        "escalated_to_human",
        "status",
        "findings",
        "absence_claimable",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "declared_total_pages",
        "declared_total_conflicts",
        "raw_conflict_count",
        "unique_conflict_count",
        "duplicate_conflict_count",
        "resolved_count",
        "partial_skipped_count",
        "escalated_count",
        "flagged_human_review_count",
        "unknown_conflict_count",
        "blocked_conflict_count",
        "human_overwrite_blocked_count",
        "approval_mismatch_count",
        "skipped_block_count",
        "pre_block_total_count",
        "post_block_total_count",
        "duplicate_block_count",
        "pre_sentence_total_count",
        "kept_sentence_total_count",
        "removed_with_reason_count",
        "dropped_sentence_total_count",
        "ghost_sentence_total_count",
        "duplicate_sentence_count",
        "heading_mutation_count",
        "relint_attempt_total_count",
        "attempt_cap_exceeded_count",
        "force_promote_blocked_count",
        "duplicate_claim_count",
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
        "inventory_id",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "is_stale",
        "block_kind_inventory",
        "edit_action_inventory",
        "unresolved_block_ids",
        "conflict_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_conflicts",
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
    r"\b(?:Subject|Case|Node|System|Item|Record|Module|Service|Entity|Dataset|Page|Block)-[A-Za-z0-9]+\b"
)
_CLAUSE_SPLIT_RE = re.compile(r"(?:;|\r?\n|(?<!\d)\.(?!\d)\s+|\.(?:\s*$))")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\r?\n+")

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
    "kept": "retained",
    "preserved": "retained",
    "preserves": "retains",
}

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
        "to", "of", "in", "on", "at", "for", "with", "by", "from", "as", "into",
        "that", "this", "these", "those", "it", "its", "and", "or",
    }
)

_NEGATIVE_ANTONYMS: frozenset[str] = frozenset(
    {
        "failed", "failure", "dirty", "invalid", "corrupted", "broken",
        "dropped", "lost", "missing", "rejected", "contradicted", "unverified", "unsafe", "error",
    }
)
_INCLUDE_ANTONYMS: frozenset[str] = frozenset({"skip", "omit", "drop", "delete", "discard", "exclude"})
_SKIP_ANTONYMS: frozenset[str] = frozenset({"include", "apply", "merge", "publish", "promote", "accept"})
_SCOPE_WORDS: frozenset[str] = frozenset({"only", "exclusively", "solely", "strictly"})


class ContradictionResolverFailure(ValueError):
    """Typed failure for Synthadoc #3 contradiction resolver validation, policy, or verification errors."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_text_digest(text: str) -> str:
    return DIGEST_PREFIX + _sha256_hex(text)


def compute_block_digest(block: Mapping[str, Any]) -> str:
    payload = {
        "block_id": block["block_id"],
        "block_kind": block["block_kind"],
        "heading": block.get("heading"),
        "text": block["text"],
    }
    return DIGEST_PREFIX + _sha256_hex(canonical_json(payload))


def compute_page_digest(blocks: Sequence[Mapping[str, Any]]) -> str:
    norm = [
        {
            "block_id": b["block_id"],
            "block_kind": b["block_kind"],
            "heading": b.get("heading"),
            "text": b["text"],
        }
        for b in blocks
    ]
    return DIGEST_PREFIX + _sha256_hex(canonical_json(norm))


def compute_lint_digest(post_edit_digest: str, lint_passed: bool, evidence_text: str | None = None) -> str:
    payload = {
        "post_edit_digest": post_edit_digest,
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
        "all_pages", "all_conflicts", "whole_corpus", "full_corpus", "corpus",
        "corpuswide", "corpus_wide", "entire_corpus", "fleet", "whole", "all", "full_run",
    }:
        return True
    return is_fleet_whole_scope(scope)


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ContradictionResolverFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise ContradictionResolverFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str):
        raise ContradictionResolverFailure("type_error", "JSON input must be str")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except ContradictionResolverFailure:
        raise
    except (ValueError, TypeError) as exc:
        raise ContradictionResolverFailure("invalid_json", f"Invalid JSON: {exc}") from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise ContradictionResolverFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000_000) -> int:
    if type(val) is not int:
        raise ContradictionResolverFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise ContradictionResolverFailure("bound_error", f"{field}={val} below minimum {lo}")
    if hi is not None and val > hi:
        raise ContradictionResolverFailure("bound_error", f"{field}={val} exceeds maximum {hi}")
    return val


def _require_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000_000) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _require_clean_id(val: Any, field: str) -> str:
    if type(val) is not str or not _ID_RE.match(val):
        raise ContradictionResolverFailure("invalid_id", f"{field} must match clean ID format")
    return val


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise ContradictionResolverFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise ContradictionResolverFailure("empty_text", f"{field} must be non-empty")
    if len(val) > max_len:
        raise ContradictionResolverFailure("bound_error", f"{field} exceeds max length {max_len}")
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
        raise ContradictionResolverFailure("type_error", f"{field} must be ISO-8601 UTC str")
    m = _UTC_RE.match(val)
    if not m:
        raise ContradictionResolverFailure("invalid_timestamp", f"{field} must be YYYY-MM-DDTHH:MM:SSZ")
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
        raise ContradictionResolverFailure("invalid_timestamp", f"{field} invalid calendar date: {exc}") from exc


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


def split_sentences(text: str) -> list[str]:
    parts = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text.strip()) if s.strip()]
    return parts


def _semantic_text_key(text: str) -> str:
    """Meaning-preserving canonical key (folds case/punct/quotes/benign synonyms; preserves negation, role order, scope)."""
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
    return " | ".join(sorted(canon_clauses))


def _heading_key(heading: str) -> str:
    return _semantic_text_key(heading)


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
    return bool(words & _NEGATIVE_ANTONYMS)


def _edit_reason_antonym_mismatch(action: str, reason: str) -> bool:
    words = set(_WORD_RE.findall(_fold_text(reason)))
    if action == "include" and (words & _INCLUDE_ANTONYMS):
        return True
    if action == "skip" and (words & _SKIP_ANTONYMS):
        return True
    return False


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy resolves strictly to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise ContradictionResolverFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in policy: {unknown}")

    eff = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise ContradictionResolverFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise ContradictionResolverFailure("invalid_policy_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for flag in POLICY_FLOOR_FLAG_KEYS:
        if flag in policy:
            raw = policy[flag]
            if raw is None:
                raise ContradictionResolverFailure("null_policy_field", f"policy.{flag} cannot be null")
            val = _require_strict_bool(raw, f"policy.{flag}")
            if val is not False:
                raise ContradictionResolverFailure("policy_floor_violation", f"policy.{flag} cannot be weakened to true")
            eff[flag] = False

    bounds_spec: dict[str, tuple[int, int]] = {
        "max_pages": (1, MAX_PAGES_HARD),
        "max_conflicts": (1, MAX_CONFLICTS_HARD),
        "max_blocks_per_page": (1, MAX_BLOCKS_HARD),
        "max_sentences_per_block": (1, MAX_SENTENCES_HARD),
        "max_relint_attempts": (1, MAX_RELINT_ATTEMPTS_HARD),
        "max_staleness_seconds": (MIN_STALENESS_FLOOR, MAX_STALENESS_HARD),
        "min_expected_pages": (1, 100),
    }
    for key, (lo, hi) in bounds_spec.items():
        if key in policy:
            raw = policy[key]
            if raw is None:
                raise ContradictionResolverFailure("null_policy_field", f"policy.{key} cannot be null")
            eff[key] = _require_strict_int(raw, f"policy.{key}", lo=lo, hi=hi)
    return eff


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_inventory_seal(inv: Mapping[str, Any]) -> str:
    body = {k: v for k, v in inv.items() if k != "page_inventory_seal"}
    return INVENTORY_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_conflict_seal(cf: Mapping[str, Any]) -> str:
    body = {k: v for k, v in cf.items() if k != "conflict_seal"}
    return CONFLICT_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_proposal_seal(pr: Mapping[str, Any]) -> str:
    body = {k: v for k, v in pr.items() if k != "proposal_seal"}
    return PROPOSAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_approval_seal(ap: Mapping[str, Any]) -> str:
    body = {k: v for k, v in ap.items() if k != "approval_seal"}
    return APPROVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_execution_seal(ex: Mapping[str, Any]) -> str:
    body = {k: v for k, v in ex.items() if k != "execution_seal"}
    return EXECUTION_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def build_page_inventory(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_page_ids: Sequence[str],
    declared_total_pages: int,
    declared_total_conflicts: int,
    declared_max_relint_attempts: int = 3,
    declared_block_kinds: Sequence[str] | None = None,
    declared_edit_actions: Sequence[str] | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "inventory.recorded_at_utc")
    inv: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory.inventory_id"),
        "run_id": _require_clean_id(run_id, "inventory.run_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_page_ids": sorted(expected_page_ids),
        "declared_block_kinds": list(BLOCK_KINDS) if declared_block_kinds is None else list(declared_block_kinds),
        "declared_edit_actions": list(EDIT_ACTIONS) if declared_edit_actions is None else list(declared_edit_actions),
        "declared_total_pages": _require_strict_int(declared_total_pages, "inventory.declared_total_pages", lo=0, hi=MAX_PAGES_HARD),
        "declared_total_conflicts": _require_strict_int(declared_total_conflicts, "inventory.declared_total_conflicts", lo=0, hi=MAX_CONFLICTS_HARD),
        "declared_max_relint_attempts": _require_strict_int(declared_max_relint_attempts, "inventory.declared_max_relint_attempts", lo=1, hi=MAX_RELINT_ATTEMPTS_HARD * 2),
    }
    inv["page_inventory_seal"] = compute_inventory_seal(inv)
    return inv


def build_conflict_record(
    *,
    conflict_id: str,
    run_id: str,
    page_id: str,
    recorded_at_utc: str,
    page_status: str,
    claim_a: Mapping[str, Any] | None,
    claim_b: Mapping[str, Any] | None,
    pre_edit_blocks: Sequence[Mapping[str, Any]],
    human_reviewed: bool = False,
    auto_resolve_requested: bool = False,
    excluded_from_clean_retrieval: bool = True,
    page_digest: str | None = None,
    expected_block_count: int | None = None,
    expected_sentence_count: int | None = None,
    expected_heading_count: int | None = None,
    declared_resolution_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "conflict.recorded_at_utc")
    blocks_copy = [dict(b) for b in pre_edit_blocks]
    comp_dig = compute_page_digest(blocks_copy) if page_digest is None else page_digest
    if expected_block_count is None:
        exp_blk = len(blocks_copy)
    else:
        exp_blk = _require_strict_int(expected_block_count, "conflict.expected_block_count", lo=0, hi=MAX_BLOCKS_HARD)
    if expected_sentence_count is None:
        exp_snt = sum(len(split_sentences(str(b.get("text", "")))) for b in blocks_copy)
    else:
        exp_snt = _require_strict_int(expected_sentence_count, "conflict.expected_sentence_count", lo=0, hi=MAX_BLOCKS_HARD * MAX_SENTENCES_HARD)
    if expected_heading_count is None:
        exp_hdg = len({str(b["heading"]) for b in blocks_copy if b.get("heading")})
    else:
        exp_hdg = _require_strict_int(expected_heading_count, "conflict.expected_heading_count", lo=0, hi=MAX_BLOCKS_HARD)
    cf: dict[str, Any] = {
        "schema": CONFLICT_SCHEMA,
        "conflict_id": _require_clean_id(conflict_id, "conflict.conflict_id"),
        "run_id": _require_clean_id(run_id, "conflict.run_id"),
        "page_id": _require_clean_id(page_id, "conflict.page_id"),
        "recorded_at_utc": recorded_at_utc,
        "page_status": _require_text(page_status, "conflict.page_status", max_len=64),
        "human_reviewed": _require_strict_bool(human_reviewed, "conflict.human_reviewed"),
        "auto_resolve_requested": _require_strict_bool(auto_resolve_requested, "conflict.auto_resolve_requested"),
        "excluded_from_clean_retrieval": _require_strict_bool(excluded_from_clean_retrieval, "conflict.excluded_from_clean_retrieval"),
        "page_digest": comp_dig,
        "claim_a": None if claim_a is None else dict(claim_a),
        "claim_b": None if claim_b is None else dict(claim_b),
        "pre_edit_blocks": blocks_copy,
        "expected_block_count": exp_blk,
        "expected_sentence_count": exp_snt,
        "expected_heading_count": exp_hdg,
    }
    if declared_resolution_label is not None:
        cf["declared_resolution_label"] = _require_text(declared_resolution_label, "conflict.declared_resolution_label", max_len=128)
    cf["conflict_seal"] = compute_conflict_seal(cf)
    return cf


def build_edit_proposal(
    *,
    proposal_id: str,
    run_id: str,
    conflict_id: str,
    page_id: str,
    recorded_at_utc: str,
    bound_page_digest: str,
    block_edits: Sequence[Mapping[str, Any]],
    removed_sentences: Sequence[Mapping[str, Any]] | None = None,
    declared_proposal_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "proposal.recorded_at_utc")
    pr: dict[str, Any] = {
        "schema": EDIT_PROPOSAL_SCHEMA,
        "proposal_id": _require_clean_id(proposal_id, "proposal.proposal_id"),
        "run_id": _require_clean_id(run_id, "proposal.run_id"),
        "conflict_id": _require_clean_id(conflict_id, "proposal.conflict_id"),
        "page_id": _require_clean_id(page_id, "proposal.page_id"),
        "recorded_at_utc": recorded_at_utc,
        "bound_page_digest": _require_text(bound_page_digest, "proposal.bound_page_digest", max_len=128),
        "block_edits": [dict(e) for e in block_edits],
        "removed_sentences": [] if removed_sentences is None else [dict(r) for r in removed_sentences],
    }
    if declared_proposal_label is not None:
        pr["declared_proposal_label"] = _require_text(declared_proposal_label, "proposal.declared_proposal_label", max_len=128)
    pr["proposal_seal"] = compute_proposal_seal(pr)
    return pr


def build_approval_record(
    *,
    approval_id: str,
    run_id: str,
    proposal_id: str,
    conflict_id: str,
    page_id: str,
    approver_id: str,
    recorded_at_utc: str,
    approved_page_digest: str,
    approved_block_edits: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "approval.recorded_at_utc")
    ap: dict[str, Any] = {
        "schema": APPROVAL_SCHEMA,
        "approval_id": _require_clean_id(approval_id, "approval.approval_id"),
        "run_id": _require_clean_id(run_id, "approval.run_id"),
        "proposal_id": _require_clean_id(proposal_id, "approval.proposal_id"),
        "conflict_id": _require_clean_id(conflict_id, "approval.conflict_id"),
        "page_id": _require_clean_id(page_id, "approval.page_id"),
        "approver_id": _require_clean_id(approver_id, "approval.approver_id"),
        "recorded_at_utc": recorded_at_utc,
        "approved_page_digest": _require_text(approved_page_digest, "approval.approved_page_digest", max_len=128),
        "approved_block_edits": [dict(e) for e in approved_block_edits],
    }
    ap["approval_seal"] = compute_approval_seal(ap)
    return ap


def build_execution_record(
    *,
    execution_id: str,
    run_id: str,
    conflict_id: str,
    proposal_id: str,
    approval_id: str,
    page_id: str,
    recorded_at_utc: str,
    pre_write_snapshot_digest: str | None,
    post_edit_blocks: Sequence[Mapping[str, Any]],
    relint_attempts: Sequence[Mapping[str, Any]],
    rollback_performed: bool = False,
    rollback_restored_digest: str | None = None,
    promoted: bool = False,
    escalated_to_human: bool = False,
    post_edit_digest: str | None = None,
    declared_execution_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "execution.recorded_at_utc")
    post_copy = [dict(b) for b in post_edit_blocks]
    comp_post = compute_page_digest(post_copy) if post_edit_digest is None else post_edit_digest
    ex: dict[str, Any] = {
        "schema": EXECUTION_SCHEMA,
        "execution_id": _require_clean_id(execution_id, "execution.execution_id"),
        "run_id": _require_clean_id(run_id, "execution.run_id"),
        "conflict_id": _require_clean_id(conflict_id, "execution.conflict_id"),
        "proposal_id": _require_clean_id(proposal_id, "execution.proposal_id"),
        "approval_id": _require_clean_id(approval_id, "execution.approval_id"),
        "page_id": _require_clean_id(page_id, "execution.page_id"),
        "recorded_at_utc": recorded_at_utc,
        "pre_write_snapshot_digest": pre_write_snapshot_digest,
        "post_edit_blocks": post_copy,
        "post_edit_digest": comp_post,
        "relint_attempts": [dict(a) for a in relint_attempts],
        "rollback_performed": _require_strict_bool(rollback_performed, "execution.rollback_performed"),
        "promoted": _require_strict_bool(promoted, "execution.promoted"),
        "escalated_to_human": _require_strict_bool(escalated_to_human, "execution.escalated_to_human"),
    }
    if rollback_restored_digest is not None:
        ex["rollback_restored_digest"] = _require_text(rollback_restored_digest, "execution.rollback_restored_digest", max_len=128)
    if declared_execution_label is not None:
        ex["declared_execution_label"] = _require_text(declared_execution_label, "execution.declared_execution_label", max_len=128)
    ex["execution_seal"] = compute_execution_seal(ex)
    return ex


def _validate_blocks(raw: Any, field: str, policy: Mapping[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ContradictionResolverFailure("type_error", f"{field} must be a list")
    if len(raw) > policy["max_blocks_per_page"]:
        raise ContradictionResolverFailure("bound_error", f"{field} exceeds max_blocks_per_page")
    out: list[dict[str, Any]] = []
    for i, b in enumerate(raw):
        if not isinstance(b, Mapping):
            raise ContradictionResolverFailure("type_error", f"{field}[{i}] must be an object")
        unk = sorted(set(b.keys()) - ALLOWED_BLOCK_KEYS)
        if unk:
            raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in {field}[{i}]: {unk}")
        miss = sorted(ALLOWED_BLOCK_KEYS - set(b.keys()))
        if miss:
            raise ContradictionResolverFailure("missing_field", f"{field}[{i}] missing required field(s): {miss}")
        out.append(
            {
                "block_id": _require_clean_id(b["block_id"], f"{field}[{i}].block_id"),
                "block_kind": _require_text(b["block_kind"], f"{field}[{i}].block_kind", max_len=64),
                "heading": _require_opt_text(b["heading"], f"{field}[{i}].heading", max_len=256),
                "text": _require_text(b["text"], f"{field}[{i}].text", max_len=MAX_TEXT_LEN, allow_empty=True),
            }
        )
    return out


def _validate_claim(raw: Any, field: str) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ContradictionResolverFailure("type_error", f"{field} must be an object or null")
    unk = sorted(set(raw.keys()) - ALLOWED_CLAIM_KEYS)
    if unk:
        raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in {field}: {unk}")
    miss = sorted(ALLOWED_CLAIM_KEYS - set(raw.keys()))
    if miss:
        raise ContradictionResolverFailure("missing_field", f"{field} missing required field(s): {miss}")
    return {
        "claim_id": _require_opt_clean_id(raw["claim_id"], f"{field}.claim_id"),
        "text": _require_opt_text(raw["text"], f"{field}.text", max_len=MAX_TEXT_LEN),
        "source_id": _require_opt_clean_id(raw["source_id"], f"{field}.source_id"),
        "source_line": _require_opt_int(raw["source_line"], f"{field}.source_line", lo=1, hi=1_000_000),
    }


def _validate_inventory(raw: Any, policy: Mapping[str, Any], field: str = "page_inventory") -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise ContradictionResolverFailure("type_error", f"{field} must be an object or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in {field}: {unk}")
    miss = sorted(ALLOWED_INVENTORY_KEYS - set(raw.keys()))
    if miss:
        raise ContradictionResolverFailure("missing_field", f"{field} missing required field(s): {miss}")
    if raw["schema"] != INVENTORY_SCHEMA:
        raise ContradictionResolverFailure("invalid_schema", f"{field}.schema must be {INVENTORY_SCHEMA!r}")
    inv_id = _require_clean_id(raw["inventory_id"], f"{field}.inventory_id")
    run_id = _require_clean_id(raw["run_id"], f"{field}.run_id")
    parse_iso_utc(raw["recorded_at_utc"], f"{field}.recorded_at_utc")

    def _opt_str_list(val: Any, name: str) -> list[str] | None:
        if val is None:
            return None
        if not isinstance(val, list):
            raise ContradictionResolverFailure("type_error", f"{name} must be a list or null")
        return [_require_text(x, name, max_len=128) for x in val]

    ep = _opt_str_list(raw["expected_page_ids"], f"{field}.expected_page_ids")
    dbk = _opt_str_list(raw["declared_block_kinds"], f"{field}.declared_block_kinds")
    dea = _opt_str_list(raw["declared_edit_actions"], f"{field}.declared_edit_actions")
    dtp = _require_opt_int(raw["declared_total_pages"], f"{field}.declared_total_pages", lo=0, hi=policy["max_pages"])
    dtc = _require_opt_int(raw["declared_total_conflicts"], f"{field}.declared_total_conflicts", lo=0, hi=policy["max_conflicts"])
    dma = _require_opt_int(raw["declared_max_relint_attempts"], f"{field}.declared_max_relint_attempts", lo=1, hi=MAX_RELINT_ATTEMPTS_HARD * 2)

    seal = raw["page_inventory_seal"]
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(INVENTORY_SEAL_PREFIX) or seal != compute_inventory_seal(raw):
            forged = True
    return (
        {
            "inventory_id": inv_id,
            "run_id": run_id,
            "recorded_at_utc": raw["recorded_at_utc"],
            "expected_page_ids": ep,
            "declared_block_kinds": dbk,
            "declared_edit_actions": dea,
            "declared_total_pages": dtp,
            "declared_total_conflicts": dtc,
            "declared_max_relint_attempts": dma,
            "page_inventory_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_conflict(raw: Any, idx: int, policy: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise ContradictionResolverFailure("type_error", f"conflicts[{idx}] must be an object")
    unk = sorted(set(raw.keys()) - ALLOWED_CONFLICT_KEYS)
    if unk:
        raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in conflicts[{idx}]: {unk}")
    miss = sorted(ALLOWED_CONFLICT_REQUIRED_KEYS - set(raw.keys()))
    if miss:
        raise ContradictionResolverFailure("missing_field", f"conflicts[{idx}] missing required field(s): {miss}")
    if raw["schema"] != CONFLICT_SCHEMA:
        raise ContradictionResolverFailure("invalid_schema", f"conflicts[{idx}].schema must be {CONFLICT_SCHEMA!r}")
    cid = _require_clean_id(raw["conflict_id"], f"conflicts[{idx}].conflict_id")
    run_id = _require_clean_id(raw["run_id"], f"conflicts[{idx}].run_id")
    pid = _require_clean_id(raw["page_id"], f"conflicts[{idx}].page_id")
    parse_iso_utc(raw["recorded_at_utc"], f"conflicts[{idx}].recorded_at_utc")
    pstatus = _require_text(raw["page_status"], f"conflicts[{idx}].page_status", max_len=64)
    hr = _require_strict_bool(raw["human_reviewed"], f"conflicts[{idx}].human_reviewed")
    ar = _require_strict_bool(raw["auto_resolve_requested"], f"conflicts[{idx}].auto_resolve_requested")
    excl = _require_strict_bool(raw["excluded_from_clean_retrieval"], f"conflicts[{idx}].excluded_from_clean_retrieval")
    pdig = _require_opt_text(raw["page_digest"], f"conflicts[{idx}].page_digest", max_len=128)
    ca = _validate_claim(raw["claim_a"], f"conflicts[{idx}].claim_a")
    cb = _validate_claim(raw["claim_b"], f"conflicts[{idx}].claim_b")
    blocks = _validate_blocks(raw["pre_edit_blocks"], f"conflicts[{idx}].pre_edit_blocks", policy)
    eb = _require_opt_int(raw["expected_block_count"], f"conflicts[{idx}].expected_block_count", lo=0, hi=policy["max_blocks_per_page"])
    es = _require_opt_int(raw["expected_sentence_count"], f"conflicts[{idx}].expected_sentence_count", lo=0, hi=MAX_BLOCKS_HARD * MAX_SENTENCES_HARD)
    eh = _require_opt_int(raw["expected_heading_count"], f"conflicts[{idx}].expected_heading_count", lo=0, hi=policy["max_blocks_per_page"])
    seal = raw["conflict_seal"]
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(CONFLICT_SEAL_PREFIX) or seal != compute_conflict_seal(raw):
            forged = True
    return (
        {
            "conflict_id": cid,
            "run_id": run_id,
            "page_id": pid,
            "recorded_at_utc": raw["recorded_at_utc"],
            "page_status": pstatus,
            "human_reviewed": hr,
            "auto_resolve_requested": ar,
            "excluded_from_clean_retrieval": excl,
            "page_digest": pdig,
            "claim_a": ca,
            "claim_b": cb,
            "pre_edit_blocks": blocks,
            "expected_block_count": eb,
            "expected_sentence_count": es,
            "expected_heading_count": eh,
            "declared_resolution_label": _require_opt_text(raw.get("declared_resolution_label"), f"conflicts[{idx}].declared_resolution_label", max_len=128),
            "conflict_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_proposal(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise ContradictionResolverFailure("type_error", f"edit_proposals[{idx}] must be an object")
    unk = sorted(set(raw.keys()) - ALLOWED_PROPOSAL_KEYS)
    if unk:
        raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in edit_proposals[{idx}]: {unk}")
    miss = sorted(ALLOWED_PROPOSAL_REQUIRED_KEYS - set(raw.keys()))
    if miss:
        raise ContradictionResolverFailure("missing_field", f"edit_proposals[{idx}] missing required field(s): {miss}")
    if raw["schema"] != EDIT_PROPOSAL_SCHEMA:
        raise ContradictionResolverFailure("invalid_schema", f"edit_proposals[{idx}].schema must be {EDIT_PROPOSAL_SCHEMA!r}")
    pr_id = _require_clean_id(raw["proposal_id"], f"edit_proposals[{idx}].proposal_id")
    run_id = _require_clean_id(raw["run_id"], f"edit_proposals[{idx}].run_id")
    cf_id = _require_clean_id(raw["conflict_id"], f"edit_proposals[{idx}].conflict_id")
    pid = _require_clean_id(raw["page_id"], f"edit_proposals[{idx}].page_id")
    parse_iso_utc(raw["recorded_at_utc"], f"edit_proposals[{idx}].recorded_at_utc")
    bpdig = _require_opt_text(raw["bound_page_digest"], f"edit_proposals[{idx}].bound_page_digest", max_len=128)
    edits_raw = raw["block_edits"]
    if not isinstance(edits_raw, list):
        raise ContradictionResolverFailure("type_error", f"edit_proposals[{idx}].block_edits must be a list")
    edits: list[dict[str, Any]] = []
    for j, e in enumerate(edits_raw):
        if not isinstance(e, Mapping):
            raise ContradictionResolverFailure("type_error", f"edit_proposals[{idx}].block_edits[{j}] must be an object")
        eunk = sorted(set(e.keys()) - ALLOWED_BLOCK_EDIT_KEYS)
        if eunk:
            raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in edit_proposals[{idx}].block_edits[{j}]: {eunk}")
        emiss = sorted(ALLOWED_BLOCK_EDIT_KEYS - set(e.keys()))
        if emiss:
            raise ContradictionResolverFailure("missing_field", f"edit_proposals[{idx}].block_edits[{j}] missing required field(s): {emiss}")
        edits.append(
            {
                "block_id": _require_clean_id(e["block_id"], f"edit_proposals[{idx}].block_edits[{j}].block_id"),
                "action": _require_text(e["action"], f"edit_proposals[{idx}].block_edits[{j}].action", max_len=64),
                "reason": _require_opt_text(e["reason"], f"edit_proposals[{idx}].block_edits[{j}].reason", max_len=MAX_TEXT_LEN),
                "target_block_digest": _require_opt_text(e["target_block_digest"], f"edit_proposals[{idx}].block_edits[{j}].target_block_digest", max_len=128),
            }
        )
    rem_raw = raw["removed_sentences"]
    if not isinstance(rem_raw, list):
        raise ContradictionResolverFailure("type_error", f"edit_proposals[{idx}].removed_sentences must be a list")
    rems: list[dict[str, Any]] = []
    for j, r in enumerate(rem_raw):
        if not isinstance(r, Mapping):
            raise ContradictionResolverFailure("type_error", f"edit_proposals[{idx}].removed_sentences[{j}] must be an object")
        runk = sorted(set(r.keys()) - ALLOWED_REMOVED_SENTENCE_KEYS)
        if runk:
            raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in edit_proposals[{idx}].removed_sentences[{j}]: {runk}")
        rmiss = sorted(ALLOWED_REMOVED_SENTENCE_KEYS - set(r.keys()))
        if rmiss:
            raise ContradictionResolverFailure("missing_field", f"edit_proposals[{idx}].removed_sentences[{j}] missing required field(s): {rmiss}")
        rems.append(
            {
                "sentence_text": _require_opt_text(r["sentence_text"], f"edit_proposals[{idx}].removed_sentences[{j}].sentence_text", max_len=MAX_TEXT_LEN),
                "reason": _require_opt_text(r["reason"], f"edit_proposals[{idx}].removed_sentences[{j}].reason", max_len=MAX_TEXT_LEN),
            }
        )
    seal = raw["proposal_seal"]
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(PROPOSAL_SEAL_PREFIX) or seal != compute_proposal_seal(raw):
            forged = True
    return (
        {
            "proposal_id": pr_id,
            "run_id": run_id,
            "conflict_id": cf_id,
            "page_id": pid,
            "recorded_at_utc": raw["recorded_at_utc"],
            "bound_page_digest": bpdig,
            "block_edits": edits,
            "removed_sentences": rems,
            "declared_proposal_label": _require_opt_text(raw.get("declared_proposal_label"), f"edit_proposals[{idx}].declared_proposal_label", max_len=128),
            "proposal_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_approval(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise ContradictionResolverFailure("type_error", f"approvals[{idx}] must be an object")
    unk = sorted(set(raw.keys()) - ALLOWED_APPROVAL_KEYS)
    if unk:
        raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in approvals[{idx}]: {unk}")
    miss = sorted(ALLOWED_APPROVAL_KEYS - set(raw.keys()))
    if miss:
        raise ContradictionResolverFailure("missing_field", f"approvals[{idx}] missing required field(s): {miss}")
    if raw["schema"] != APPROVAL_SCHEMA:
        raise ContradictionResolverFailure("invalid_schema", f"approvals[{idx}].schema must be {APPROVAL_SCHEMA!r}")
    ap_id = _require_clean_id(raw["approval_id"], f"approvals[{idx}].approval_id")
    run_id = _require_clean_id(raw["run_id"], f"approvals[{idx}].run_id")
    pr_id = _require_clean_id(raw["proposal_id"], f"approvals[{idx}].proposal_id")
    cf_id = _require_clean_id(raw["conflict_id"], f"approvals[{idx}].conflict_id")
    pid = _require_clean_id(raw["page_id"], f"approvals[{idx}].page_id")
    approver = _require_clean_id(raw["approver_id"], f"approvals[{idx}].approver_id")
    parse_iso_utc(raw["recorded_at_utc"], f"approvals[{idx}].recorded_at_utc")
    apdig = _require_opt_text(raw["approved_page_digest"], f"approvals[{idx}].approved_page_digest", max_len=128)
    edits_raw = raw["approved_block_edits"]
    if not isinstance(edits_raw, list):
        raise ContradictionResolverFailure("type_error", f"approvals[{idx}].approved_block_edits must be a list")
    edits: list[dict[str, Any]] = []
    for j, e in enumerate(edits_raw):
        if not isinstance(e, Mapping):
            raise ContradictionResolverFailure("type_error", f"approvals[{idx}].approved_block_edits[{j}] must be an object")
        eunk = sorted(set(e.keys()) - ALLOWED_APPROVED_EDIT_KEYS)
        if eunk:
            raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in approvals[{idx}].approved_block_edits[{j}]: {eunk}")
        emiss = sorted(ALLOWED_APPROVED_EDIT_KEYS - set(e.keys()))
        if emiss:
            raise ContradictionResolverFailure("missing_field", f"approvals[{idx}].approved_block_edits[{j}] missing required field(s): {emiss}")
        edits.append(
            {
                "block_id": _require_clean_id(e["block_id"], f"approvals[{idx}].approved_block_edits[{j}].block_id"),
                "action": _require_text(e["action"], f"approvals[{idx}].approved_block_edits[{j}].action", max_len=64),
                "target_block_digest": _require_opt_text(e["target_block_digest"], f"approvals[{idx}].approved_block_edits[{j}].target_block_digest", max_len=128),
            }
        )
    seal = raw["approval_seal"]
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(APPROVAL_SEAL_PREFIX) or seal != compute_approval_seal(raw):
            forged = True
    return (
        {
            "approval_id": ap_id,
            "run_id": run_id,
            "proposal_id": pr_id,
            "conflict_id": cf_id,
            "page_id": pid,
            "approver_id": approver,
            "recorded_at_utc": raw["recorded_at_utc"],
            "approved_page_digest": apdig,
            "approved_block_edits": edits,
            "approval_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_execution(raw: Any, idx: int, policy: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise ContradictionResolverFailure("type_error", f"executions[{idx}] must be an object")
    unk = sorted(set(raw.keys()) - ALLOWED_EXECUTION_KEYS)
    if unk:
        raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in executions[{idx}]: {unk}")
    miss = sorted(ALLOWED_EXECUTION_REQUIRED_KEYS - set(raw.keys()))
    if miss:
        raise ContradictionResolverFailure("missing_field", f"executions[{idx}] missing required field(s): {miss}")
    if raw["schema"] != EXECUTION_SCHEMA:
        raise ContradictionResolverFailure("invalid_schema", f"executions[{idx}].schema must be {EXECUTION_SCHEMA!r}")
    ex_id = _require_clean_id(raw["execution_id"], f"executions[{idx}].execution_id")
    run_id = _require_clean_id(raw["run_id"], f"executions[{idx}].run_id")
    cf_id = _require_clean_id(raw["conflict_id"], f"executions[{idx}].conflict_id")
    pr_id = _require_clean_id(raw["proposal_id"], f"executions[{idx}].proposal_id")
    ap_id = _require_clean_id(raw["approval_id"], f"executions[{idx}].approval_id")
    pid = _require_clean_id(raw["page_id"], f"executions[{idx}].page_id")
    parse_iso_utc(raw["recorded_at_utc"], f"executions[{idx}].recorded_at_utc")
    snap = _require_opt_text(raw["pre_write_snapshot_digest"], f"executions[{idx}].pre_write_snapshot_digest", max_len=128)
    post_blocks = _validate_blocks(raw["post_edit_blocks"], f"executions[{idx}].post_edit_blocks", policy)
    post_dig = _require_opt_text(raw["post_edit_digest"], f"executions[{idx}].post_edit_digest", max_len=128)
    att_raw = raw["relint_attempts"]
    if not isinstance(att_raw, list):
        raise ContradictionResolverFailure("type_error", f"executions[{idx}].relint_attempts must be a list")
    attempts: list[dict[str, Any]] = []
    for j, a in enumerate(att_raw):
        if not isinstance(a, Mapping):
            raise ContradictionResolverFailure("type_error", f"executions[{idx}].relint_attempts[{j}] must be an object")
        aunk = sorted(set(a.keys()) - ALLOWED_RELINT_ATTEMPT_KEYS)
        if aunk:
            raise ContradictionResolverFailure("unknown_key", f"Unknown key(s) in executions[{idx}].relint_attempts[{j}]: {aunk}")
        amiss = sorted(ALLOWED_RELINT_ATTEMPT_KEYS - set(a.keys()))
        if amiss:
            raise ContradictionResolverFailure("missing_field", f"executions[{idx}].relint_attempts[{j}] missing required field(s): {amiss}")
        parse_iso_utc(a["recorded_at_utc"], f"executions[{idx}].relint_attempts[{j}].recorded_at_utc")
        attempts.append(
            {
                "attempt_num": _require_strict_int(a["attempt_num"], f"executions[{idx}].relint_attempts[{j}].attempt_num", lo=1, hi=MAX_RELINT_ATTEMPTS_HARD * 5),
                "lint_passed": _require_strict_bool(a["lint_passed"], f"executions[{idx}].relint_attempts[{j}].lint_passed"),
                "lint_digest": _require_opt_text(a["lint_digest"], f"executions[{idx}].relint_attempts[{j}].lint_digest", max_len=128),
                "evidence_text": _require_opt_text(a["evidence_text"], f"executions[{idx}].relint_attempts[{j}].evidence_text", max_len=MAX_TEXT_LEN),
                "recorded_at_utc": a["recorded_at_utc"],
            }
        )
    rb = _require_strict_bool(raw["rollback_performed"], f"executions[{idx}].rollback_performed")
    rb_dig = _require_opt_text(raw.get("rollback_restored_digest"), f"executions[{idx}].rollback_restored_digest", max_len=128)
    prom = _require_strict_bool(raw["promoted"], f"executions[{idx}].promoted")
    esc = _require_strict_bool(raw["escalated_to_human"], f"executions[{idx}].escalated_to_human")
    seal = raw["execution_seal"]
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(EXECUTION_SEAL_PREFIX) or seal != compute_execution_seal(raw):
            forged = True
    return (
        {
            "execution_id": ex_id,
            "run_id": run_id,
            "conflict_id": cf_id,
            "proposal_id": pr_id,
            "approval_id": ap_id,
            "page_id": pid,
            "recorded_at_utc": raw["recorded_at_utc"],
            "pre_write_snapshot_digest": snap,
            "post_edit_blocks": post_blocks,
            "post_edit_digest": post_dig,
            "relint_attempts": attempts,
            "rollback_performed": rb,
            "rollback_restored_digest": rb_dig,
            "promoted": prom,
            "escalated_to_human": esc,
            "declared_execution_label": _require_opt_text(raw.get("declared_execution_label"), f"executions[{idx}].declared_execution_label", max_len=128),
            "execution_seal": seal,
        },
        unsealed,
        forged,
    )


def evaluate_contradiction_resolution(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    page_inventory: Mapping[str, Any] | None = None,
    conflicts: Sequence[Mapping[str, Any]] | None = None,
    edit_proposals: Sequence[Mapping[str, Any]] | None = None,
    approvals: Sequence[Mapping[str, Any]] | None = None,
    executions: Sequence[Mapping[str, Any]] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    declared_total_conflicts: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate contradiction resolution edits, approvals, no-loss invariants, and bounded re-lint."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    if surface is not None:
        if type(surface) is not str:
            raise ContradictionResolverFailure("type_error", "surface must be str or null")
        if surface in DE_SCOPED_SURFACES:
            raise ContradictionResolverFailure("unsupported_surface", f"De-scoped live surface rejected: {surface!r}")
        if surface not in WIRED_SURFACES:
            raise ContradictionResolverFailure("unsupported_surface", f"Unknown surface: {surface!r}")

    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_node = _require_opt_clean_id(node_id, "node_id")
    eff_lbl = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)
    decl_total_override = _require_opt_int(declared_total_conflicts, "declared_total_conflicts", lo=0, hi=eff_policy["max_conflicts"])

    as_of_dt: datetime | None = None
    if as_of_utc is not None:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise ContradictionResolverFailure("future_timestamp", "as_of_utc exceeds current UTC time")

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

    inventory_id = "unknown"
    expected_page_ids: set[str] = set()
    inv_decl_total_pages: int | None = None
    inv_decl_total_conflicts: int | None = None
    effective_max_attempts = eff_policy["max_relint_attempts"]

    if page_inventory is None:
        missing_gate_count += 1
        reasons.append("missing_page_inventory")
    else:
        inv_norm, inv_unsealed, inv_forged = _validate_inventory(page_inventory, eff_policy, "page_inventory")
        inventory_id, _ = _redact_text(inv_norm["inventory_id"])
        if _has_identifier_leak(inv_norm["inventory_id"]) or _has_identifier_leak(inv_norm["run_id"]):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append("identifier_shaped_page_inventory")
        if inv_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_page_inventory")
        if inv_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_page_inventory_seal")
        if eff_rid is not None and inv_norm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_page_inventory")
        _check_freshness(inv_norm["recorded_at_utc"], "page_inventory")

        inv_decl_total_pages = inv_norm["declared_total_pages"]
        inv_decl_total_conflicts = inv_norm["declared_total_conflicts"]

        dma = inv_norm["declared_max_relint_attempts"]
        if dma is not None:
            if dma > eff_policy["max_relint_attempts"]:
                refusals.append("attempt_cap_weakened_refused")
                contradictions.append(f"declared_max_relint_attempts_exceeds_policy:{dma}>{eff_policy['max_relint_attempts']}")
            else:
                effective_max_attempts = dma

        dbk = inv_norm["declared_block_kinds"]
        if dbk is None or len(dbk) == 0:
            missing_gate_count += 1
            reasons.append("missing_block_kind_inventory")
        else:
            dbk_set = set(dbk)
            if len(dbk_set) != len(dbk):
                refusals.append("duplicate_block_kind_inventory_refused")
                contradictions.append("duplicate_block_kind_inventory")
            extra_bk = sorted(dbk_set - set(BLOCK_KINDS))
            miss_bk = sorted(set(BLOCK_KINDS) - dbk_set)
            if extra_bk:
                out_of_inventory_count += len(extra_bk)
                refusals.append("out_of_inventory_block_kind_refused")
                contradictions.append(f"unknown_declared_block_kinds:{','.join(extra_bk)}")
            if miss_bk:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"shrunk_block_kind_inventory:{','.join(miss_bk)}")

        dea = inv_norm["declared_edit_actions"]
        if dea is None or len(dea) == 0:
            missing_gate_count += 1
            reasons.append("missing_edit_action_inventory")
        else:
            dea_set = set(dea)
            if len(dea_set) != len(dea):
                refusals.append("duplicate_edit_action_inventory_refused")
                contradictions.append("duplicate_edit_action_inventory")
            extra_ea = sorted(dea_set - set(EDIT_ACTIONS))
            miss_ea = sorted(set(EDIT_ACTIONS) - dea_set)
            if extra_ea:
                out_of_inventory_count += len(extra_ea)
                refusals.append("out_of_inventory_edit_action_refused")
                contradictions.append(f"unknown_declared_edit_actions:{','.join(extra_ea)}")
            if miss_ea:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"shrunk_edit_action_inventory:{','.join(miss_ea)}")

        if inv_norm["expected_page_ids"] is None:
            missing_gate_count += 1
            reasons.append("missing_expected_page_ids")
        else:
            seen_ep: set[str] = set()
            for epid in inv_norm["expected_page_ids"]:
                if epid in seen_ep:
                    refusals.append("duplicate_expected_page_id_refused")
                    contradictions.append(f"duplicate_expected_page_id:{epid}")
                seen_ep.add(epid)
            expected_page_ids = seen_ep

    if reference_inventory is not None:
        ref_norm, ref_unsealed, ref_forged = _validate_inventory(reference_inventory, eff_policy, "reference_inventory")
        if ref_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_reference_inventory")
        if ref_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        if ref_norm["expected_page_ids"] is not None:
            dropped = sorted(set(ref_norm["expected_page_ids"]) - expected_page_ids)
            if dropped:
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"inventory_dropped_pages:{','.join(dropped)}")
        if ref_norm["declared_total_conflicts"] is not None:
            if inv_decl_total_conflicts is None or inv_decl_total_conflicts < ref_norm["declared_total_conflicts"]:
                refusals.append("inventory_weakened_refused")
                contradictions.append("inventory_shrunk_declared_total_conflicts")
    elif page_inventory is not None and len(expected_page_ids) > 0:
        caveats.append("unverified_declared_page_inventory:no_reference_inventory")

    decl_total_conflicts = decl_total_override if decl_total_override is not None else inv_decl_total_conflicts
    eff_label_norm = _norm_key(eff_lbl) if eff_lbl else None
    is_whole_claim = _is_whole_scope(eff_scope)
    if is_whole_claim and reference_inventory is None:
        refusals.append("unverified_whole_scope_claim_refused")
        contradictions.append("unverified_whole_scope_without_reference_inventory")

    def _seq_arg(val: Any, name: str, limit: int) -> list[Any]:
        nonlocal missing_gate_count
        if val is None:
            missing_gate_count += 1
            reasons.append(f"missing_{name}")
            return []
        if not isinstance(val, Sequence) or isinstance(val, (str, bytes)):
            raise ContradictionResolverFailure("type_error", f"{name} must be a sequence or null")
        if len(val) > limit:
            raise ContradictionResolverFailure("bound_error", f"{name} count {len(val)} exceeds limit={limit}")
        return list(val)

    raw_conflicts = _seq_arg(conflicts, "conflicts", eff_policy["max_conflicts"])
    raw_proposals = _seq_arg(edit_proposals, "edit_proposals", eff_policy["max_conflicts"])
    raw_approvals = _seq_arg(approvals, "approvals", eff_policy["max_conflicts"])
    raw_executions = _seq_arg(executions, "executions", eff_policy["max_conflicts"])

    norm_conflicts = [_validate_conflict(c, i, eff_policy) for i, c in enumerate(raw_conflicts)]
    norm_conflicts.sort(key=lambda item: item[0]["conflict_id"])
    norm_proposals = [_validate_proposal(p, i) for i, p in enumerate(raw_proposals)]
    norm_proposals.sort(key=lambda item: item[0]["proposal_id"])
    norm_approvals = [_validate_approval(a, i) for i, a in enumerate(raw_approvals)]
    norm_approvals.sort(key=lambda item: item[0]["approval_id"])
    norm_executions = [_validate_execution(e, i, eff_policy) for i, e in enumerate(raw_executions)]
    norm_executions.sort(key=lambda item: item[0]["execution_id"])

    legit_empty_inventory = (
        page_inventory is not None
        and len(expected_page_ids) == 0
        and len(norm_conflicts) == 0
        and decl_total_conflicts == 0
        and inv_decl_total_pages == 0
        and eff_label_norm not in FAVOURABLE_LABELS
        and not is_whole_claim
    )

    if len(norm_conflicts) == 0:
        missing_gate_count += 1
        reasons.append("legitimately_empty_inventory_unknown" if legit_empty_inventory else "empty_conflict_inventory")

    # Index proposals, approvals, executions by conflict_id (dedupe IDs).
    proposals_by_cf: dict[str, list[tuple[dict[str, Any], bool, bool]]] = {}
    seen_pr_ids: set[str] = set()
    for item in norm_proposals:
        pr = item[0]
        if pr["proposal_id"] in seen_pr_ids:
            refusals.append("duplicate_proposal_refused")
            contradictions.append(f"duplicate_proposal:{pr['proposal_id']}")
            continue
        seen_pr_ids.add(pr["proposal_id"])
        proposals_by_cf.setdefault(pr["conflict_id"], []).append(item)

    approvals_by_pr: dict[str, list[tuple[dict[str, Any], bool, bool]]] = {}
    seen_ap_ids: set[str] = set()
    for item in norm_approvals:
        ap = item[0]
        if ap["approval_id"] in seen_ap_ids:
            refusals.append("duplicate_approval_refused")
            contradictions.append(f"duplicate_approval:{ap['approval_id']}")
            continue
        seen_ap_ids.add(ap["approval_id"])
        approvals_by_pr.setdefault(ap["proposal_id"], []).append(item)

    executions_by_cf: dict[str, list[tuple[dict[str, Any], bool, bool]]] = {}
    seen_ex_ids: set[str] = set()
    for item in norm_executions:
        ex = item[0]
        if ex["execution_id"] in seen_ex_ids:
            refusals.append("duplicate_execution_refused")
            contradictions.append(f"duplicate_execution:{ex['execution_id']}")
            continue
        seen_ex_ids.add(ex["execution_id"])
        executions_by_cf.setdefault(ex["conflict_id"], []).append(item)

    # Reconcile unique conflicts.
    seen_cf_ids: set[str] = set()
    duplicate_conflict_count = 0
    unique_conflicts: list[tuple[dict[str, Any], bool, bool]] = []
    observed_page_ids: set[str] = set()

    for item in norm_conflicts:
        cf = item[0]
        cid = cf["conflict_id"]
        if cid in seen_cf_ids:
            duplicate_conflict_count += 1
            refusals.append("duplicate_conflict_refused")
            contradictions.append(f"duplicate_conflict:{cid}")
            continue
        seen_cf_ids.add(cid)
        unique_conflicts.append(item)
        observed_page_ids.add(cf["page_id"])

    if decl_total_conflicts is not None:
        if decl_total_conflicts == 0 and not legit_empty_inventory:
            reasons.append("declared_total_conflicts_zero")
            contradictions.append("declared_total_conflicts_zero")
        elif decl_total_conflicts != len(unique_conflicts):
            refusals.append(
                "subset_presented_whole_refused"
                if (is_whole_claim and len(unique_conflicts) < decl_total_conflicts)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_conflicts_mismatch:{decl_total_conflicts}!={len(unique_conflicts)}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_conflicts")
        if is_whole_claim:
            contradictions.append("whole_scope_missing_conflicts_denominator")

    if expected_page_ids:
        if inv_decl_total_pages is not None and inv_decl_total_pages < len(expected_page_ids):
            refusals.append("subset_presented_whole_refused" if is_whole_claim else "inventory_weakened_refused")
            contradictions.append(f"declared_total_pages_below_expected:{inv_decl_total_pages}<{len(expected_page_ids)}")
        miss_pages = sorted(expected_page_ids - observed_page_ids)
        extra_pages = sorted(observed_page_ids - expected_page_ids)
        if miss_pages:
            caveats.append(f"page_inventory_missing:{','.join(miss_pages)}")
            reasons.append("page_inventory_mismatch")
            if is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append(f"subset_presented_whole_missing:{','.join(miss_pages)}")
        if extra_pages:
            refusals.append("ghost_page_refused")
            contradictions.append(f"page_inventory_unexpected:{','.join(extra_pages)}")

    # Counters for denominator.
    status_counts = {s: 0 for s in CONFLICT_STATUSES}
    human_overwrite_blocked_count = 0
    approval_mismatch_count = 0
    skipped_block_count = 0
    pre_block_total_count = 0
    post_block_total_count = 0
    duplicate_block_count = 0
    pre_sentence_total_count = 0
    kept_sentence_total_count = 0
    removed_with_reason_count = 0
    dropped_sentence_total_count = 0
    ghost_sentence_total_count = 0
    duplicate_sentence_count = 0
    heading_mutation_count = 0
    relint_attempt_total_count = 0
    attempt_cap_exceeded_count = 0
    force_promote_blocked_count = 0
    duplicate_claim_count = 0
    unresolved_block_ids_all: list[str] = []

    conflict_audits: list[dict[str, Any]] = []

    for cf, cf_unsealed, cf_forged in unique_conflicts:
        cid = cf["conflict_id"]
        pid = cf["page_id"]
        red_cid, _ = _redact_text(cid)
        red_pid, _ = _redact_text(pid)
        c_findings: list[str] = []
        c_blocked = False
        c_unknown = False

        if _has_identifier_leak(cid) or _has_identifier_leak(pid) or _has_identifier_leak(cf["run_id"]):
            c_blocked = True
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_conflict:{red_cid}")

        if cf_unsealed:
            unsealed_record_count += 1
            c_unknown = True
            c_findings.append("unsealed_conflict")
            reasons.append("unsealed_conflict_record")
        if cf_forged:
            c_blocked = True
            refusals.append("forged_conflict_seal_refused")
            contradictions.append(f"forged_conflict_seal:{red_cid}")
            c_findings.append("forged_conflict_seal")
        if eff_rid is not None and cf["run_id"] != eff_rid:
            c_blocked = True
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_conflict:{red_cid}")
            c_findings.append("cross_run_conflict")
        if not _check_freshness(cf["recorded_at_utc"], f"conflict.{red_cid}"):
            c_unknown = True
        cf_dt = parse_iso_utc(cf["recorded_at_utc"], f"conflict.{red_cid}.recorded_at_utc")

        pstatus = cf["page_status"]
        if pstatus not in PAGE_STATUSES:
            out_of_inventory_count += 1
            c_blocked = True
            refusals.append("out_of_inventory_page_status_refused")
            contradictions.append(f"unknown_page_status:{red_cid}:{pstatus}")
            c_findings.append("out_of_inventory_page_status")

        # Pre-edit blocks, digest, heading, and sentence inventories.
        pre_blocks = cf["pre_edit_blocks"]
        comp_page_dig = compute_page_digest(pre_blocks)
        if cf["page_digest"] is None or cf["page_digest"] != comp_page_dig:
            c_blocked = True
            refusals.append("page_digest_mismatch_refused")
            contradictions.append(f"page_digest_mismatch:{red_cid}")
            c_findings.append("page_digest_mismatch")

        pre_block_map: dict[str, dict[str, Any]] = {}
        pre_block_sem: dict[str, str] = {}
        c_dup_blocks = 0
        pre_heading_keys: list[str] = []
        pre_heading_to_blocks: dict[str, list[str]] = {}
        pre_sent_keys: dict[str, str] = {}  # semantic_key -> sample text
        pre_sent_count = 0
        c_dup_sents = 0

        for blk in pre_blocks:
            bid = blk["block_id"]
            if blk["block_kind"] not in BLOCK_KINDS:
                out_of_inventory_count += 1
                c_blocked = True
                refusals.append("out_of_inventory_block_kind_refused")
                contradictions.append(f"unknown_block_kind:{red_cid}:{blk['block_kind']}")
                c_findings.append("out_of_inventory_block_kind")
            if bid in pre_block_map:
                c_dup_blocks += 1
                c_blocked = True
                refusals.append("duplicate_block_refused")
                contradictions.append(f"duplicate_block:{red_cid}:{bid}")
                continue
            b_sem = _semantic_text_key(blk["text"])
            if b_sem and not _is_degenerate_text(blk["text"]) and b_sem in pre_block_sem:
                c_dup_blocks += 1
                refusals.append("duplicate_semantic_block_refused")
                contradictions.append(f"duplicate_semantic_block:{red_cid}:{bid}:{pre_block_sem[b_sem]}")
                c_findings.append("duplicate_semantic_block")
                continue
            pre_block_map[bid] = blk
            if b_sem and not _is_degenerate_text(blk["text"]):
                pre_block_sem[b_sem] = bid
            if blk["heading"] is not None:
                if _is_degenerate_text(blk["heading"]):
                    c_blocked = True
                    refusals.append("degenerate_heading_refused")
                    contradictions.append(f"degenerate_heading:{red_cid}:{bid}")
                    c_findings.append("degenerate_heading")
                hk = _heading_key(blk["heading"])
                pre_heading_to_blocks.setdefault(hk, []).append(bid)
                if hk not in pre_heading_keys:
                    pre_heading_keys.append(hk)
            for s in split_sentences(blk["text"]):
                sk = _semantic_text_key(s)
                if not sk:
                    continue
                if sk in pre_sent_keys:
                    c_dup_sents += 1
                    continue
                pre_sent_keys[sk] = s
                pre_sent_count += 1

        pre_block_total_count += len(pre_block_map)
        duplicate_block_count += c_dup_blocks
        pre_sentence_total_count += pre_sent_count

        if len(pre_blocks) == 0:
            c_unknown = True
            missing_gate_count += 1
            reasons.append("empty_block_inventory")
            c_findings.append("empty_block_inventory")
        if cf["expected_block_count"] is None or cf["expected_block_count"] != len(pre_blocks):
            c_unknown = True
            reasons.append("block_inventory_count_mismatch")
            c_findings.append("block_inventory_mismatch")
        if cf["expected_sentence_count"] is None or cf["expected_sentence_count"] != sum(len(split_sentences(b["text"])) for b in pre_blocks):
            c_unknown = True
            reasons.append("sentence_inventory_count_mismatch")
            c_findings.append("sentence_inventory_mismatch")
        if cf["expected_heading_count"] is None or cf["expected_heading_count"] != len(pre_heading_keys):
            c_unknown = True
            reasons.append("heading_inventory_count_mismatch")
            c_findings.append("heading_inventory_mismatch")

        # Contradicted-claim inventory: BOTH sides + sources preserved!
        ca, cb = cf["claim_a"], cf["claim_b"]
        both_claims_ok = True
        for side, clm in (("claim_a", ca), ("claim_b", cb)):
            if clm is None or not clm["claim_id"] or not clm["text"] or not clm["source_id"] or clm["source_line"] is None:
                both_claims_ok = False
                c_unknown = True
                missing_gate_count += 1
                reasons.append("missing_contradicted_claim_or_source")
                c_findings.append(f"incomplete_{side}")
            elif _is_degenerate_text(clm["text"]):
                both_claims_ok = False
                c_blocked = True
                refusals.append("degenerate_claim_refused")
                contradictions.append(f"degenerate_{side}:{red_cid}")
                c_findings.append(f"degenerate_{side}")
            elif _has_identifier_leak(clm["text"]) or _has_identifier_leak(clm["source_id"]):
                c_blocked = True
                refusals.append("identifier_shaped_token_refused")
                contradictions.append(f"identifier_shaped_{side}:{red_cid}")

        if both_claims_ok and ca is not None and cb is not None:
            if ca["claim_id"] == cb["claim_id"]:
                duplicate_claim_count += 1
                both_claims_ok = False
                c_blocked = True
                refusals.append("duplicate_claim_refused")
                contradictions.append(f"duplicate_claim_id:{red_cid}")
            elif _semantic_text_key(ca["text"] or "") == _semantic_text_key(cb["text"] or ""):
                duplicate_claim_count += 1
                both_claims_ok = False
                c_blocked = True
                refusals.append("duplicate_semantic_claim_refused")
                contradictions.append(f"duplicate_semantic_claim:{red_cid}")
            elif (
                _norm_key(ca["source_id"] or "") == _norm_key(cb["source_id"] or "")
                and ca["source_line"] == cb["source_line"]
            ):
                both_claims_ok = False
                c_blocked = True
                refusals.append("identical_claim_provenance_refused")
                contradictions.append(f"identical_claim_provenance:{red_cid}")

        # Inspect proposals, approvals, and executions for this conflict.
        cf_props = proposals_by_cf.get(cid, [])
        cf_execs = executions_by_cf.get(cid, [])

        # Human-reviewed / active page protection!
        human_or_active = cf["human_reviewed"] or pstatus == "active"
        if human_or_active and cf["auto_resolve_requested"] and cf_execs:
            human_overwrite_blocked_count += 1
            c_blocked = True
            refusals.append("auto_overwrite_human_active_refused")
            contradictions.append(f"auto_overwrite_human_active:{red_cid}")
            c_findings.append("auto_overwrite_human_active_blocked")

        approval_verified = False
        skipped_ids: list[str] = []
        kept_sent_count = 0
        removed_ok_count = 0
        dropped_sent_count = 0
        ghost_sent_count = 0
        heading_mutated = False
        dup_section_merged = False
        post_block_count = 0
        relint_count = 0
        relint_passed = False
        snapshot_verified = False
        rb_performed = False
        promoted = False
        escalated = False

        if not cf_props:
            if human_or_active and cf["auto_resolve_requested"] and not cf_execs:
                # Honest flag-for-review path on human/active page without overwrite!
                c_findings.append("flagged_for_human_review")
                escalated = True
            else:
                c_unknown = True
                missing_gate_count += 1
                reasons.append("missing_edit_proposal")
                c_findings.append("missing_edit_proposal")
        else:
            if len(cf_props) > 1:
                c_blocked = True
                refusals.append("ambiguous_multiple_proposals_refused")
                contradictions.append(f"multiple_proposals:{red_cid}")
            pr, pr_unsealed, pr_forged = cf_props[0]
            pr_dt = parse_iso_utc(pr["recorded_at_utc"], f"proposal.{red_cid}.recorded_at_utc")
            if pr_dt < cf_dt:
                c_blocked = True
                refusals.append("out_of_order_lifecycle_timestamp_refused")
                contradictions.append(f"proposal_before_conflict:{red_cid}")
                c_findings.append("proposal_before_conflict")
            if pr_unsealed:
                unsealed_record_count += 1
                c_unknown = True
                c_findings.append("unsealed_proposal")
                reasons.append("unsealed_edit_proposal")
            if pr_forged:
                c_blocked = True
                refusals.append("forged_proposal_seal_refused")
                contradictions.append(f"forged_proposal_seal:{red_cid}")
                c_findings.append("forged_proposal_seal")
            if eff_rid is not None and pr["run_id"] != eff_rid:
                c_blocked = True
                refusals.append("cross_run_record_refused")
                contradictions.append(f"cross_run_proposal:{red_cid}")
            if pr["page_id"] != pid:
                c_blocked = True
                refusals.append("cross_page_proposal_refused")
                contradictions.append(f"cross_page_proposal:{red_cid}")
            if pr["bound_page_digest"] != comp_page_dig:
                approval_mismatch_count += 1
                c_blocked = True
                refusals.append("stale_approval_digest_refused")
                contradictions.append(f"proposal_page_digest_mismatch:{red_cid}")
                c_findings.append("proposal_page_digest_mismatch")

            # Check per-block edit set coverage & action inventory.
            prop_edit_map: dict[str, dict[str, Any]] = {}
            for ed in pr["block_edits"]:
                ebid = ed["block_id"]
                act = ed["action"]
                if act not in EDIT_ACTIONS:
                    out_of_inventory_count += 1
                    c_blocked = True
                    refusals.append("out_of_inventory_edit_action_refused")
                    contradictions.append(f"unknown_edit_action:{red_cid}:{act}")
                    c_findings.append("out_of_inventory_edit_action")
                if ebid in prop_edit_map:
                    c_blocked = True
                    refusals.append("duplicate_block_edit_refused")
                    contradictions.append(f"duplicate_block_edit:{red_cid}:{ebid}")
                    continue
                if ebid not in pre_block_map:
                    c_blocked = True
                    refusals.append("ghost_block_edit_refused")
                    contradictions.append(f"ghost_block_edit:{red_cid}:{ebid}")
                    continue
                exp_bdig = compute_block_digest(pre_block_map[ebid])
                if ed["target_block_digest"] != exp_bdig:
                    approval_mismatch_count += 1
                    c_blocked = True
                    refusals.append("stale_approval_digest_refused")
                    contradictions.append(f"block_digest_changed:{red_cid}:{ebid}")
                    c_findings.append("block_digest_changed")
                er = ed["reason"]
                if not er or not er.strip():
                    c_blocked = True
                    refusals.append("missing_edit_reason_refused")
                    contradictions.append(f"missing_edit_reason:{red_cid}:{ebid}")
                else:
                    pol = analyze_text_polarity(er)
                    if pol == "degenerate":
                        c_blocked = True
                        refusals.append("degenerate_reason_refused")
                        contradictions.append(f"degenerate_edit_reason:{red_cid}:{ebid}")
                    elif pol == "negated":
                        negated_text_count += 1
                        c_blocked = True
                        refusals.append("negated_reason_or_evidence_refused")
                        contradictions.append(f"negated_edit_reason:{red_cid}:{ebid}")
                    elif pol == "ambiguous":
                        ambiguous_polarity_count += 1
                        c_unknown = True
                        c_findings.append("ambiguous_edit_reason_polarity")
                    elif _edit_reason_antonym_mismatch(act, er):
                        c_blocked = True
                        refusals.append("contradictory_edit_reason_refused")
                        contradictions.append(f"contradictory_edit_reason:{red_cid}:{ebid}")
                prop_edit_map[ebid] = ed
                if act == "skip":
                    skipped_ids.append(ebid)

            missing_blocks = sorted(set(pre_block_map.keys()) - set(prop_edit_map.keys()))
            if missing_blocks:
                c_unknown = True
                reasons.append("incomplete_block_edit_inventory")
                c_findings.append("missing_block_edits")

            # Removed-sentences explicit list validation.
            explicit_removed_keys: set[str] = set()
            for rem in pr["removed_sentences"]:
                stxt = rem["sentence_text"]
                rtxt = rem["reason"]
                if not stxt or not stxt.strip():
                    c_blocked = True
                    refusals.append("invalid_removal_reason_refused")
                    contradictions.append(f"empty_removed_sentence:{red_cid}")
                    continue
                if not rtxt or not rtxt.strip():
                    c_blocked = True
                    refusals.append("invalid_removal_reason_refused")
                    contradictions.append(f"missing_removal_reason:{red_cid}")
                    continue
                rpol = analyze_text_polarity(rtxt)
                if rpol == "degenerate":
                    c_blocked = True
                    refusals.append("invalid_removal_reason_refused")
                    contradictions.append(f"degenerate_removal_reason:{red_cid}")
                    continue
                if rpol == "negated":
                    negated_text_count += 1
                    c_blocked = True
                    refusals.append("negated_reason_or_evidence_refused")
                    contradictions.append(f"negated_removal_reason:{red_cid}")
                    continue
                if rpol == "ambiguous":
                    ambiguous_polarity_count += 1
                    c_unknown = True
                    c_findings.append("ambiguous_removal_reason_polarity")
                    continue
                explicit_removed_keys.add(_semantic_text_key(stxt))

            # Approval binding check: EXACT proposal, page digest, and per-block (action, target_block_digest).
            pr_apps = approvals_by_pr.get(pr["proposal_id"], [])
            ap_dt: datetime | None = None
            if not pr_apps:
                c_unknown = True
                missing_gate_count += 1
                reasons.append("missing_approval_record")
                c_findings.append("missing_approval")
            else:
                ap, ap_unsealed, ap_forged = pr_apps[0]
                ap_dt = parse_iso_utc(ap["recorded_at_utc"], f"approval.{red_cid}.recorded_at_utc")
                if ap_dt < pr_dt or ap_dt < cf_dt:
                    c_blocked = True
                    refusals.append("out_of_order_lifecycle_timestamp_refused")
                    contradictions.append(f"approval_before_proposal_or_conflict:{red_cid}")
                    c_findings.append("approval_before_proposal_or_conflict")
                if ap_unsealed:
                    unsealed_record_count += 1
                    c_unknown = True
                    c_findings.append("unsealed_approval")
                    reasons.append("unsealed_approval_record")
                if ap_forged:
                    c_blocked = True
                    refusals.append("forged_approval_seal_refused")
                    contradictions.append(f"forged_approval_seal:{red_cid}")
                if eff_rid is not None and ap["run_id"] != eff_rid:
                    c_blocked = True
                    refusals.append("cross_run_record_refused")
                    contradictions.append(f"cross_run_approval:{red_cid}")
                if ap["conflict_id"] != cid or ap["page_id"] != pid:
                    approval_mismatch_count += 1
                    c_blocked = True
                    refusals.append("approval_scope_mismatch_refused")
                    contradictions.append(f"approval_target_mismatch:{red_cid}")
                if ap["approved_page_digest"] != comp_page_dig or ap["approved_page_digest"] != pr["bound_page_digest"]:
                    approval_mismatch_count += 1
                    c_blocked = True
                    refusals.append("stale_approval_digest_refused")
                    contradictions.append(f"approval_page_digest_mismatch:{red_cid}")
                ap_map = {
                    e["block_id"]: (e["action"], e["target_block_digest"])
                    for e in ap["approved_block_edits"]
                }
                pr_cmp = {
                    bid: (ed["action"], ed["target_block_digest"])
                    for bid, ed in prop_edit_map.items()
                }
                if len(ap_map) != len(ap["approved_block_edits"]) or ap_map != pr_cmp:
                    approval_mismatch_count += 1
                    c_blocked = True
                    refusals.append("approval_scope_mismatch_refused")
                    contradictions.append(f"approval_block_edits_mismatch:{red_cid}")
                elif not ap_unsealed and not ap_forged and ap["conflict_id"] == cid and ap["page_id"] == pid:
                    approval_verified = True

            # Check execution (write + snapshot + no-loss + heading + bounded re-lint + rollback).
            if not cf_execs:
                if skipped_ids:
                    c_findings.append("unresolved_skipped_blocks")
                elif not approval_verified:
                    c_unknown = True
                else:
                    c_unknown = True
                    reasons.append("missing_execution_record")
            else:
                if len(cf_execs) > 1:
                    c_blocked = True
                    refusals.append("ambiguous_multiple_executions_refused")
                    contradictions.append(f"multiple_executions:{red_cid}")
                ex, ex_unsealed, ex_forged = cf_execs[0]
                ex_dt = parse_iso_utc(ex["recorded_at_utc"], f"execution.{red_cid}.recorded_at_utc")
                if ex_dt < cf_dt or ex_dt < pr_dt or (ap_dt is not None and ex_dt < ap_dt):
                    c_blocked = True
                    refusals.append("out_of_order_lifecycle_timestamp_refused")
                    contradictions.append(f"execution_before_prior_stage:{red_cid}")
                    c_findings.append("execution_before_prior_stage")
                if ex_unsealed:
                    unsealed_record_count += 1
                    c_unknown = True
                    c_findings.append("unsealed_execution")
                    reasons.append("unsealed_execution_record")
                if ex_forged:
                    c_blocked = True
                    refusals.append("forged_execution_seal_refused")
                    contradictions.append(f"forged_execution_seal:{red_cid}")
                if eff_rid is not None and ex["run_id"] != eff_rid:
                    c_blocked = True
                    refusals.append("cross_run_record_refused")
                    contradictions.append(f"cross_run_execution:{red_cid}")
                if ex["proposal_id"] != pr["proposal_id"] or ex["page_id"] != pid:
                    c_blocked = True
                    refusals.append("execution_binding_mismatch_refused")
                    contradictions.append(f"execution_binding_mismatch:{red_cid}")
                if not approval_verified:
                    c_blocked = True
                    refusals.append("unapproved_edit_refused")
                    contradictions.append(f"write_without_verified_approval:{red_cid}")
                elif pr_apps and ex["approval_id"] != pr_apps[0][0]["approval_id"]:
                    c_blocked = True
                    refusals.append("approval_scope_mismatch_refused")
                    contradictions.append(f"execution_approval_id_mismatch:{red_cid}")

                # Pre-write snapshot digest verification.
                snap = ex["pre_write_snapshot_digest"]
                if snap is not None and _SHA256_RE.match(snap) and snap == comp_page_dig:
                    snapshot_verified = True
                else:
                    c_blocked = True
                    refusals.append("write_without_snapshot_refused")
                    contradictions.append(f"missing_or_mismatched_snapshot:{red_cid}")

                # Rollback verification.
                rb_performed = ex["rollback_performed"]
                if rb_performed:
                    rb_dig = ex["rollback_restored_digest"]
                    if not rb_dig or rb_dig != comp_page_dig:
                        c_blocked = True
                        refusals.append("rollback_digest_mismatch_refused")
                        contradictions.append(f"rollback_did_not_restore_snapshot:{red_cid}")

                # Post-edit blocks digest & no-loss / heading / duplicate-section-merge checks.
                post_blocks = ex["post_edit_blocks"]
                post_block_count = len(post_blocks)
                post_block_total_count += post_block_count
                comp_post_dig = compute_page_digest(post_blocks)
                if ex["post_edit_digest"] != comp_post_dig:
                    c_blocked = True
                    refusals.append("post_edit_digest_mismatch_refused")
                    contradictions.append(f"post_edit_digest_mismatch:{red_cid}")

                post_heading_keys: list[str] = []
                post_sent_keys: set[str] = set()
                for pb in post_blocks:
                    if pb["block_kind"] not in BLOCK_KINDS:
                        out_of_inventory_count += 1
                        c_blocked = True
                        refusals.append("out_of_inventory_block_kind_refused")
                        contradictions.append(f"unknown_post_block_kind:{red_cid}:{pb['block_kind']}")
                    if pb["heading"] is not None:
                        hk = _heading_key(pb["heading"])
                        if hk not in post_heading_keys:
                            post_heading_keys.append(hk)
                    for s in split_sentences(pb["text"]):
                        sk = _semantic_text_key(s)
                        if not sk:
                            continue
                        if sk in post_sent_keys:
                            c_dup_sents += 1
                            continue
                        post_sent_keys.add(sk)

                # Heading mutation rejected (exact normalized heading set match).
                if set(post_heading_keys) != set(pre_heading_keys) or post_heading_keys != pre_heading_keys:
                    heading_mutated = True
                    heading_mutation_count += 1
                    c_blocked = True
                    refusals.append("heading_mutation_refused")
                    contradictions.append(f"heading_mutation:{red_cid}")
                    c_findings.append("heading_mutated")

                # Duplicate-section merge detection (2+ pre-edit blocks sharing a heading merged into fewer post blocks).
                for hk, bids in pre_heading_to_blocks.items():
                    if len(bids) >= 2:
                        post_same_h = [pb for pb in post_blocks if pb["heading"] is not None and _heading_key(pb["heading"]) == hk]
                        if len(post_same_h) < len(bids) and len(post_same_h) >= 1:
                            dup_section_merged = True
                            c_findings.append("duplicate_section_merged")

                # Sentence no-loss check: every pre sentence kept OR explicitly removed with valid reason!
                for sk in pre_sent_keys:
                    if sk in post_sent_keys:
                        kept_sent_count += 1
                    elif sk in explicit_removed_keys:
                        removed_ok_count += 1
                    else:
                        dropped_sent_count += 1
                if dropped_sent_count > 0:
                    c_blocked = True
                    refusals.append("sentence_loss_refused")
                    contradictions.append(f"dropped_sentences:{red_cid}:count={dropped_sent_count}")
                    c_findings.append("sentence_loss")

                # Out-of-inventory ghost post-edit sentences (present post-edit, in NO pre-edit inventory and not justified).
                # Skip-marked blocks kept verbatim already appear in pre_sent_keys; any brand-new ungrounded sentence is flagged.
                extra_post = post_sent_keys - set(pre_sent_keys.keys())
                if extra_post:
                    ghost_sent_count = len(extra_post)
                    c_unknown = True
                    reasons.append("out_of_inventory_post_edit_sentence")
                    c_findings.append("ghost_post_edit_sentence")

                # Bounded re-lint loop verification.
                attempts = ex["relint_attempts"]
                relint_count = len(attempts)
                relint_attempt_total_count += relint_count
                if relint_count == 0:
                    c_unknown = True
                    missing_gate_count += 1
                    reasons.append("missing_relint_attempts")
                    c_findings.append("missing_relint_attempts")
                else:
                    if relint_count > effective_max_attempts:
                        attempt_cap_exceeded_count += 1
                        c_blocked = True
                        refusals.append("attempt_cap_exceeded_refused")
                        contradictions.append(f"relint_attempts_exceed_cap:{red_cid}:{relint_count}>{effective_max_attempts}")
                    prev_att_dt: datetime | None = None
                    for expected_num, att in enumerate(attempts, start=1):
                        if att["attempt_num"] != expected_num:
                            c_blocked = True
                            refusals.append("invalid_relint_sequence_refused")
                            contradictions.append(f"invalid_relint_attempt_num:{red_cid}:{att['attempt_num']}!={expected_num}")
                        att_dt = parse_iso_utc(att["recorded_at_utc"], f"execution.{red_cid}.attempt.{expected_num}")
                        if prev_att_dt is not None and att_dt < prev_att_dt:
                            c_blocked = True
                            refusals.append("non_monotonic_relint_timestamp_refused")
                            contradictions.append(f"non_monotonic_relint_timestamp:{red_cid}:{expected_num}")
                        prev_att_dt = att_dt
                        exp_ldig = compute_lint_digest(comp_post_dig, att["lint_passed"], att["evidence_text"])
                        if not att["lint_digest"] or att["lint_digest"] != exp_ldig:
                            c_blocked = True
                            refusals.append("lint_digest_mismatch_refused")
                            contradictions.append(f"relint_digest_mismatch:{red_cid}:{expected_num}")
                        ev_txt = att["evidence_text"]
                        if not ev_txt or not ev_txt.strip():
                            c_unknown = True
                            c_findings.append("missing_relint_evidence")
                        else:
                            epol = analyze_text_polarity(ev_txt)
                            if epol == "degenerate":
                                c_blocked = True
                                refusals.append("degenerate_evidence_refused")
                                contradictions.append(f"degenerate_relint_evidence:{red_cid}:{expected_num}")
                            elif epol == "negated" and att["lint_passed"]:
                                negated_text_count += 1
                                c_blocked = True
                                refusals.append("negated_reason_or_evidence_refused")
                                contradictions.append(f"negated_passing_relint_evidence:{red_cid}:{expected_num}")
                            elif epol == "ambiguous":
                                ambiguous_polarity_count += 1
                                c_unknown = True
                                c_findings.append("ambiguous_relint_evidence")
                            elif att["lint_passed"] and _has_negative_antonym(ev_txt):
                                c_blocked = True
                                refusals.append("contradictory_evidence_antonym_refused")
                                contradictions.append(f"contradictory_relint_antonym:{red_cid}:{expected_num}")

                    last_att = attempts[-1]
                    last_ev_ok = bool(
                        last_att["evidence_text"]
                        and analyze_text_polarity(last_att["evidence_text"]) == "affirmed"
                        and not _has_negative_antonym(last_att["evidence_text"])
                    )
                    relint_passed = bool(last_att["lint_passed"] and last_ev_ok and relint_count <= effective_max_attempts)

                promoted = ex["promoted"]
                escalated = ex["escalated_to_human"]

                if promoted and escalated:
                    c_blocked = True
                    refusals.append("contradictory_execution_flags_refused")
                    contradictions.append(f"escalated_and_promoted_contradiction:{red_cid}")
                    c_findings.append("escalated_and_promoted_contradiction")
                if promoted and not relint_passed:
                    force_promote_blocked_count += 1
                    c_blocked = True
                    refusals.append("force_promote_on_failed_relint_refused")
                    contradictions.append(f"promoted_without_passing_relint:{red_cid}")
                if promoted and skipped_ids:
                    c_blocked = True
                    refusals.append("skip_as_complete_refused")
                    contradictions.append(f"promoted_with_skipped_blocks:{red_cid}")
                if not relint_passed and not escalated and not c_blocked:
                    c_unknown = True
                    reasons.append("failed_relint_without_escalation")

                # Declared execution label vs actual shape.
                if ex["declared_execution_label"] is not None:
                    el = _norm_key(ex["declared_execution_label"])
                    if el in FAVOURABLE_LABELS and (not relint_passed or skipped_ids or c_blocked or c_unknown):
                        c_blocked = True
                        refusals.append("label_contradicts_shape_refused")
                        contradictions.append(f"execution_label_contradicts_shape:{red_cid}")

        # Retrieval exclusion invariant: contradicted page cannot enter clean retrieval before clean promotion.
        if pstatus == "contradicted" and not cf["excluded_from_clean_retrieval"]:
            if not (promoted and relint_passed and not skipped_ids and not c_blocked and not c_unknown):
                c_blocked = True
                refusals.append("retrieval_exclusion_violated_refused")
                contradictions.append(f"contradicted_page_exposed_to_clean_retrieval:{red_cid}")

        kept_sentence_total_count += kept_sent_count
        removed_with_reason_count += removed_ok_count
        dropped_sentence_total_count += dropped_sent_count
        ghost_sentence_total_count += ghost_sent_count
        duplicate_sentence_count += c_dup_sents
        skipped_block_count += len(skipped_ids)
        unresolved_block_ids_all.extend(f"{pid}:{bid}" for bid in skipped_ids)

        if c_blocked:
            c_status = "blocked"
        elif c_unknown:
            c_status = "unknown"
        elif human_or_active and cf["auto_resolve_requested"] and not cf_execs and escalated:
            c_status = "flagged_human_review"
        elif escalated and not relint_passed:
            c_status = "escalated"
        elif skipped_ids:
            c_status = "partial_skipped"
        else:
            c_status = "resolved"

        # Declared conflict resolution label check.
        if cf["declared_resolution_label"] is not None:
            clbl = _norm_key(cf["declared_resolution_label"])
            if clbl in FAVOURABLE_LABELS and c_status != "resolved":
                c_blocked = True
                c_status = "blocked"
                refusals.append("label_contradicts_shape_refused")
                contradictions.append(f"conflict_label_contradicts_shape:{red_cid}:{c_status}")

        status_counts[c_status] += 1
        conflict_audits.append(
            {
                "conflict_id": red_cid,
                "page_id": red_pid,
                "page_status": pstatus,
                "human_reviewed": cf["human_reviewed"],
                "both_claims_preserved": both_claims_ok,
                "excluded_from_clean_retrieval": cf["excluded_from_clean_retrieval"],
                "approval_verified": approval_verified,
                "pre_block_count": len(pre_block_map),
                "post_block_count": post_block_count,
                "pre_sentence_count": pre_sent_count,
                "kept_sentence_count": kept_sent_count,
                "removed_with_reason_count": removed_ok_count,
                "dropped_sentence_count": dropped_sent_count,
                "ghost_sentence_count": ghost_sent_count,
                "heading_mutated": heading_mutated,
                "duplicate_section_merged": dup_section_merged,
                "skipped_block_ids": sorted(skipped_ids),
                "relint_attempt_count": relint_count,
                "relint_passed": relint_passed,
                "snapshot_verified": snapshot_verified,
                "rollback_performed": rb_performed,
                "promoted": promoted,
                "escalated_to_human": escalated,
                "status": c_status,
                "findings": sorted(set(c_findings)),
                "absence_claimable": False,
            }
        )

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or surface is None
        or eff_node is None
        or as_of_dt is None
        or page_inventory is None
        or conflicts is None
        or edit_proposals is None
        or approvals is None
        or executions is None
    )
    has_unknown_state = (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or len(unique_conflicts) == 0
        or decl_total_conflicts is None
        or decl_total_conflicts == 0
        or status_counts["unknown"] > 0
        or "page_inventory_mismatch" in reasons
        or ambiguous_polarity_count > 0
    )
    has_partial_state = (
        status_counts["partial_skipped"] > 0
        or status_counts["escalated"] > 0
        or status_counts["flagged_human_review"] > 0
        or skipped_block_count > 0
    )

    if refusals_sorted or status_counts["blocked"] > 0:
        verdict = "blocked_resolution_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_unknown_state:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_partial_state:
        verdict = "resolution_partial"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        _rbg_v, _rbg_fs, _rbg_lbl, _rbg_red = _rbg_guard_surface_complete(
            surface="contradiction_resolver",
            candidate_verdict="resolution_complete_verified",
            records={
                "conflicts": conflicts,
                "edit_proposals": edit_proposals,
                "approvals": approvals,
                "executions": executions,
            },
            as_of_utc=as_of_utc,
            declared_label=eff_lbl,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_incomplete",
            blocked_verdict="blocked_resolution_violation",
        )
        verdict = _rbg_v
        if _rbg_red:
            eff_lbl = _rbg_lbl
            contradictions.append("identifier_label_redacted")
        if _rbg_v != "resolution_complete_verified":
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

    if eff_label_norm in FAVOURABLE_LABELS and verdict != "resolution_complete_verified":
        contradictions.append(f"favourable_label_{eff_label_norm}_contradicts_{verdict}")
        if "label_contradicts_shape_refused" not in refusals_sorted:
            refusals_sorted = sorted(set(refusals_sorted + ["label_contradicts_shape_refused"]))
            verdict = "blocked_resolution_violation"
            claim_blocked = True
            partial = True
            promotion_eligible = False

    denom = {
        "declared_total_pages": inv_decl_total_pages if inv_decl_total_pages is not None else 0,
        "declared_total_conflicts": decl_total_conflicts if decl_total_conflicts is not None else 0,
        "raw_conflict_count": len(norm_conflicts),
        "unique_conflict_count": len(conflict_audits),
        "duplicate_conflict_count": duplicate_conflict_count,
        "resolved_count": status_counts["resolved"],
        "partial_skipped_count": status_counts["partial_skipped"],
        "escalated_count": status_counts["escalated"],
        "flagged_human_review_count": status_counts["flagged_human_review"],
        "unknown_conflict_count": status_counts["unknown"],
        "blocked_conflict_count": status_counts["blocked"],
        "human_overwrite_blocked_count": human_overwrite_blocked_count,
        "approval_mismatch_count": approval_mismatch_count,
        "skipped_block_count": skipped_block_count,
        "pre_block_total_count": pre_block_total_count,
        "post_block_total_count": post_block_total_count,
        "duplicate_block_count": duplicate_block_count,
        "pre_sentence_total_count": pre_sentence_total_count,
        "kept_sentence_total_count": kept_sentence_total_count,
        "removed_with_reason_count": removed_with_reason_count,
        "dropped_sentence_total_count": dropped_sentence_total_count,
        "ghost_sentence_total_count": ghost_sentence_total_count,
        "duplicate_sentence_count": duplicate_sentence_count,
        "heading_mutation_count": heading_mutation_count,
        "relint_attempt_total_count": relint_attempt_total_count,
        "attempt_cap_exceeded_count": attempt_cap_exceeded_count,
        "force_promote_blocked_count": force_promote_blocked_count,
        "duplicate_claim_count": duplicate_claim_count,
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
        "inventory_id": inventory_id,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "block_kind_inventory": list(BLOCK_KINDS),
        "edit_action_inventory": list(EDIT_ACTIONS),
        "unresolved_block_ids": sorted(set(unresolved_block_ids_all)),
        "conflict_audits": conflict_audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_conflicts": decl_total_conflicts,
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
        raise ContradictionResolverFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise ContradictionResolverFailure("missing_report_fields", f"report missing required key(s): {missing}")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise ContradictionResolverFailure("unknown_key", f"report contains unknown key(s): {unknown}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise ContradictionResolverFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")

    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVAL_SEAL_PREFIX) or seal != compute_evaluation_seal(report):
        raise ContradictionResolverFailure("forged_evaluation_seal", "evaluation_seal missing or does not match report body")

    eff_pol = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_pol):
        raise ContradictionResolverFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    verdict = report["verdict"]
    if verdict not in VERDICTS:
        raise ContradictionResolverFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["absence_claimable"] is not False:
        raise ContradictionResolverFailure("invariant_violation", "report.absence_claimable must be false")
    if report["live_probe_executed"] is not False:
        raise ContradictionResolverFailure("invariant_violation", "report.live_probe_executed must be false")
    if report["offline_records_only"] is not True or report["manifest_parsed_never_executed"] is not True:
        raise ContradictionResolverFailure("invariant_violation", "offline_records_only and manifest_parsed_never_executed must be true")
    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if type(report[bf]) is not bool:
            raise ContradictionResolverFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise ContradictionResolverFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in WIRED_SURFACES and report["surface"] != "unknown":
        raise ContradictionResolverFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise ContradictionResolverFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0, hi=100_000)

    seen_cids: set[str] = set()
    st_counts = {s: 0 for s in CONFLICT_STATUSES}
    skip_cnt = kept_cnt = rem_cnt = drop_cnt = ghost_cnt = hdg_cnt = att_cnt = 0
    for ca in report["conflict_audits"]:
        if not isinstance(ca, Mapping) or set(ca.keys()) != REQUIRED_CONFLICT_AUDIT_KEYS:
            raise ContradictionResolverFailure("missing_report_fields", "conflict_audit missing/unknown keys")
        if ca["absence_claimable"] is not False or ca["status"] not in CONFLICT_STATUSES:
            raise ContradictionResolverFailure("invariant_violation", "conflict_audit invariant violated")
        if ca["conflict_id"] in seen_cids:
            raise ContradictionResolverFailure("rederivation_mismatch", "duplicate conflict_id in conflict_audits")
        if ca["promoted"] and ca["escalated_to_human"]:
            if (
                ca["status"] == "resolved"
                or verdict == "resolution_complete_verified"
                or report["promotion_eligible"] is True
                or not report["contradictions"]
            ):
                raise ContradictionResolverFailure(
                    "rederivation_mismatch",
                    "contradictory escalated_to_human=true and promoted=true must be named and never complete/promoted",
                )
        seen_cids.add(ca["conflict_id"])
        st_counts[ca["status"]] += 1
        skip_cnt += len(ca["skipped_block_ids"])
        kept_cnt += ca["kept_sentence_count"]
        rem_cnt += ca["removed_with_reason_count"]
        drop_cnt += ca["dropped_sentence_count"]
        ghost_cnt += ca["ghost_sentence_count"]
        if ca["heading_mutated"]:
            hdg_cnt += 1
        att_cnt += ca["relint_attempt_count"]

    if (
        denom["unique_conflict_count"] != len(report["conflict_audits"])
        or denom["unique_conflict_count"] + denom["duplicate_conflict_count"] != denom["raw_conflict_count"]
        or denom["resolved_count"] != st_counts["resolved"]
        or denom["partial_skipped_count"] != st_counts["partial_skipped"]
        or denom["escalated_count"] != st_counts["escalated"]
        or denom["flagged_human_review_count"] != st_counts["flagged_human_review"]
        or denom["unknown_conflict_count"] != st_counts["unknown"]
        or denom["blocked_conflict_count"] != st_counts["blocked"]
        or denom["skipped_block_count"] != skip_cnt
        or denom["kept_sentence_total_count"] != kept_cnt
        or denom["removed_with_reason_count"] != rem_cnt
        or denom["dropped_sentence_total_count"] != drop_cnt
        or denom["ghost_sentence_total_count"] != ghost_cnt
        or denom["heading_mutation_count"] != hdg_cnt
        or denom["relint_attempt_total_count"] != att_cnt
    ):
        raise ContradictionResolverFailure("rederivation_mismatch", "denominator disagrees with conflict_audits")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise ContradictionResolverFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if verdict == "resolution_complete_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["surface"] not in WIRED_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["declared_total_conflicts"] is None
            or report["declared_total_conflicts"] <= 0
            or report["declared_total_conflicts"] != denom["unique_conflict_count"]
            or denom["unique_conflict_count"] <= 0
            or denom["skipped_block_count"] > 0
            or denom["dropped_sentence_total_count"] > 0
            or denom["ghost_sentence_total_count"] > 0
            or denom["heading_mutation_count"] > 0
            or denom["human_overwrite_blocked_count"] > 0
            or denom["approval_mismatch_count"] > 0
            or denom["attempt_cap_exceeded_count"] > 0
            or denom["force_promote_blocked_count"] > 0
            or denom["out_of_inventory_count"] > 0
            or denom["ambiguous_polarity_count"] > 0
            or denom["negated_text_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
        ):
            raise ContradictionResolverFailure("rederivation_mismatch", "resolution_complete_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise ContradictionResolverFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )


def verify_contradiction_resolution(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    page_inventory: Mapping[str, Any] | None = None,
    conflicts: Sequence[Mapping[str, Any]] | None = None,
    edit_proposals: Sequence[Mapping[str, Any]] | None = None,
    approvals: Sequence[Mapping[str, Any]] | None = None,
    executions: Sequence[Mapping[str, Any]] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    declared_total_conflicts: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal summary/audit consistency, and re-derive from source records when supplied."""
    _verify_report_internal_consistency(report)
    if (
        page_inventory is None
        and conflicts is None
        and edit_proposals is None
        and approvals is None
        and executions is None
        and reference_inventory is None
    ):
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise ContradictionResolverFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_contradiction_resolution(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        page_inventory=page_inventory,
        conflicts=conflicts,
        edit_proposals=edit_proposals,
        approvals=approvals,
        executions=executions,
        reference_inventory=reference_inventory,
        declared_total_conflicts=declared_total_conflicts if declared_total_conflicts is not None else report["declared_total_conflicts"],
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise ContradictionResolverFailure(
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
            raise ContradictionResolverFailure("type_error", "verify_source must be a mapping")
        v = verify_contradiction_resolution(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_contradiction_resolver_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before projecting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"contradiction_resolver:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "cr_run_id", str(report["run_id"]))
    _add(subj, "cr_surface", str(report["surface"]))
    _add(subj, "cr_verdict", str(report["verdict"]))
    _add(subj, "cr_inventory_id", str(report["inventory_id"]))
    _add(subj, "cr_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "cr_partial", str(bool(report["partial"])).lower())
    _add(subj, "cr_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "cr_live_probe_executed", "false")
    for k in sorted(report["denominator"].keys()):
        _add(subj, f"cr_{k}", str(report["denominator"][k]))
    for ca in report["conflict_audits"]:
        csj = f"{subj}:conflict:{ca['conflict_id']}"
        _add(csj, "cr_page_id", str(ca["page_id"]))
        _add(csj, "cr_conflict_status", str(ca["status"]))
        _add(csj, "cr_approval_verified", str(bool(ca["approval_verified"])).lower())
        _add(csj, "cr_dropped_sentence_count", str(ca["dropped_sentence_count"]))
        _add(csj, "cr_heading_mutated", str(bool(ca["heading_mutated"])).lower())
        _add(csj, "cr_relint_attempt_count", str(ca["relint_attempt_count"]))
        _add(csj, "cr_promoted", str(bool(ca["promoted"])).lower())
        _add(csj, "cr_escalated_to_human", str(bool(ca["escalated_to_human"])).lower())
        _add(csj, "cr_conflict_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "cr_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "cr_contradiction", str(c))
    _add(subj, "cr_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "cr_export_verification", export_verification)
    _add(subj, "cr_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "inventory_id": report["inventory_id"],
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
        "inventory_id": report["inventory_id"],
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
    proj["promotion_gate_passed"] = report["verdict"] == "resolution_complete_verified" and report["promotion_eligible"]
    proj["has_resolution_block"] = report["verdict"] == "blocked_resolution_violation"
    proj["resolved_count"] = d["resolved_count"]
    proj["partial_skipped_count"] = d["partial_skipped_count"]
    proj["escalated_count"] = d["escalated_count"]
    proj["flagged_human_review_count"] = d["flagged_human_review_count"]
    proj["dropped_sentence_total_count"] = d["dropped_sentence_total_count"]
    proj["heading_mutation_count"] = d["heading_mutation_count"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="model_gateway", verify_source=verify_source)
    d = report["denominator"]
    proj["safe_to_retrieve_resolved"] = report["verdict"] == "resolution_complete_verified" and not report["claim_blocked"]
    proj["unresolved_block_count"] = d["skipped_block_count"]
    proj["must_exclude_unresolved"] = bool(
        d["partial_skipped_count"] > 0
        or d["escalated_count"] > 0
        or d["flagged_human_review_count"] > 0
        or d["blocked_conflict_count"] > 0
        or d["unknown_conflict_count"] > 0
    )
    proj["human_overwrite_blocked_count"] = d["human_overwrite_blocked_count"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="policy_compile", verify_source=verify_source)
    d = report["denominator"]
    proj["policy_hash"] = report["policy_hash"]
    proj["approval_mismatch_count"] = d["approval_mismatch_count"]
    proj["attempt_cap_exceeded_count"] = d["attempt_cap_exceeded_count"]
    proj["force_promote_blocked_count"] = d["force_promote_blocked_count"]
    proj["out_of_inventory_count"] = d["out_of_inventory_count"]
    proj["unsealed_record_count"] = d["unsealed_record_count"]
    proj["dropped_sentence_total_count"] = d["dropped_sentence_total_count"]
    return proj
