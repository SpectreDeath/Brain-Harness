"""Synthadoc #1 — Claim-citation faithfulness audit (supported / drift / unsupported).

Pure-stdlib offline auditor that reconciles exact claim text against exact
cited source lines, classifying every claim as ``supported``, ``drift``,
``unsupported``, ``broken_citation``, ``uncited``, or ``unknown``, with
auditor-independence shape checks, cache invalidation honesty, inventory
completeness verification, and unkeyed tamper-evident SHA-256 seals.

Concept mined from Synthadoc (``synthadoc-mining-2026-12-27.md`` #1); original
implementation, zero external code/text copied, zero new dependencies, AGPL
product not adopted (LLM wiki / Obsidian / embeddings stack excluded).
Manifests are parsed strictly as inert JSON and never executed.

Core invariants:
- **Four explicit inventories (a list is a denominator)**:
  1. Declared corpus / page inventory (``corpus_inventory.pages``) with
     ``page_id``, ``page_digest``, and ``expected_claim_count``.
  2. Per-page claim inventory (``claims``) reconciled against declared expected
     counts in both directions; empty observed claims yield ``unknown``, never
     faithful.
  3. Per-claim citation inventory (``claim.citations``) and cited source-line
     inventory (``corpus_inventory.sources``); absent/empty citations remain
     ``uncited`` in the denominator; missing file/line-range or missing source
     digest yields ``broken_citation``; never dropped or counted supported.
  4. Payload-shape inventory (``digits``, ``date``, ``url``, ``path``,
     ``version``, ``quoted_value``, ``entity_label``) derived directly from
     ``claim_text`` vs cited lines; author or policy cannot narrow it.
- **Faithfulness derived from shape**: negation/exception parity (incl. curly
  apostrophes and ``fail to``/``refrain from``), qualifier parity
  (``only``/``except``/``always``/``all``/``may``/``must``), punctuation-masked
  changed terms, paraphrase/synonym scope widening, and exact payload-shape
  grounding drive verdicts — favourable labels never override shape.
- **Auditor independence & blindness recorded by shape**: auditor identity must
  differ from author identity; auditor envelope may contain claim + cited
  lines only (any question/context/hint field = contradiction, verdict
  ``unknown``).
- **Cache honesty**: cached verdicts remain valid only while page digest AND
  source digest AND line range match unchanged; any change invalidates to
  ``unknown`` unless ``force_reaudit`` is explicitly recorded.
- **Worst-first aggregation**: any ``unsupported``/``broken_citation``/refusal
  blocks clean; ``drift``-only = ``partial_drift``; empty claim set =
  ``unknown_incomplete``; subset of pages presented as whole corpus = blocked.
- **Unkeyed SHA-256 seals** (``ccapl:``, ``ccacp:``, ``ccacl:``, ``ccach:``,
  ``ccaau:``, ``ccaev:``): tamper-evident checksums, declared as recorded
  claims not attestation.
- **Absence never claimable**: ``absence_claimable: false`` on every verdict,
  record, page audit, claim audit, projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "claim_citation_audit.policy/1"
CORPUS_INVENTORY_SCHEMA = "claim_citation_audit.corpus_inventory/1"
CLAIM_RECORD_SCHEMA = "claim_citation_audit.claim_record/1"
CACHE_ENTRY_SCHEMA = "claim_citation_audit.cache_entry/1"
AUDITOR_ENVELOPE_SCHEMA = "claim_citation_audit.auditor_envelope/1"
EVALUATION_SCHEMA = "claim_citation_audit.evaluation/1"
KG_TRIPLES_SCHEMA = "claim_citation_audit.kg_triples/1"

POLICY_SEAL_PREFIX = "ccapl:"
CORPUS_SEAL_PREFIX = "ccacp:"
CLAIM_SEAL_PREFIX = "ccacl:"
CACHE_SEAL_PREFIX = "ccach:"
AUDITOR_SEAL_PREFIX = "ccaau:"
EVAL_SEAL_PREFIX = "ccaev:"
DIGEST_PREFIX = "sha256:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_llm_faithfulness_judge",
    "live_obsidian_vault_sync",
    "live_embedding_retriever",
    "live_wiki_page_watcher",
)

CLAIM_VERDICTS: tuple[str, ...] = (
    "supported",
    "drift",
    "unsupported",
    "broken_citation",
    "uncited",
    "unknown",
)
PAGE_VERDICTS: tuple[str, ...] = (
    "faithful_complete",
    "partial_drift",
    "unknown_incomplete",
    "blocked_violation",
)
VERDICTS: tuple[str, ...] = (
    "faithful_complete",
    "partial_drift",
    "unknown_incomplete",
    "blocked_citation_violation",
)
PAYLOAD_SHAPE_CLASSES: tuple[str, ...] = (
    "date",
    "digits",
    "entity_label",
    "path",
    "quoted_value",
    "url",
    "version",
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "complete",
        "faithful",
        "faithful_complete",
        "supported",
        "verified",
        "accurate",
        "grounded",
        "approved",
        "pass",
        "ok",
        "all_faithful",
        "corpus_verified",
        "citation_verified",
    }
)
SUPPORTED_CLAIM_LABELS: frozenset[str] = frozenset({"supported", "faithful", "grounded", "verified", "clean", "ok"})
DRIFT_CLAIM_LABELS: frozenset[str] = frozenset({"drift", "partial", "overstated"})
UNSUPPORTED_CLAIM_LABELS: frozenset[str] = frozenset({"unsupported", "contradicted", "refuted"})

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and synthetic fixtures only; live_llm_faithfulness_judge, live_obsidian_vault_sync, live_embedding_retriever, and live_wiki_page_watcher are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (ccapl:/ccacp:/ccacl:/ccach:/ccaau:/ccaev:) provide tamper-evidence against accidental edits, not keyed cryptographic attestation or runtime origin proof.",
    "Records are recorded offline claims, not live LLM judge telemetry or external publisher attestations.",
    "Claim-to-line faithfulness uses deterministic stdlib token, payload-shape, clause role-order, qualifier-scope, negation/qualifier, and synonym-group heuristics; arbitrary deep semantic entailment outside tracked shapes is out of scope.",
    "Without a supplied reference_corpus, author-declared expected_claim_count values are caveated (unverified_declared_page_inventory:no_reference_corpus) and cannot be independently verified against an external baseline.",
    "No-source verification/export validates seal and internal summary-to-audit cross-checks only (seal_and_shape_only_not_source_rederived); full source re-derivation requires raw corpus_inventory and claims.",
    "Manifests are parsed as inert JSON with strict type/duplicate-key/non-finite checks and are never executed.",
)

MAX_FUTURE_SKEW_SECONDS = 300
MAX_PAGES_HARD = 256
MAX_SOURCES_HARD = 256
MAX_CLAIMS_HARD = 2048
MAX_CITATIONS_HARD = 32
MAX_LINES_HARD = 10_000
MAX_STALENESS_HARD = 604_800
MIN_STALENESS_FLOOR = 60
MAX_TEXT_LEN = 2048
MAX_LINE_LEN = 1024

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_same_identity_auditor",
    "allow_non_blind_auditor",
    "allow_stale_cache_reuse",
    "allow_uncited_supported",
    "allow_broken_citation_drop",
    "allow_drift_as_supported",
    "allow_empty_inventory",
    "allow_weakened_inventory",
    "allow_trust_supplied_counts",
    "allow_skip_seal_verification",
    "allow_narrow_payload_shapes",
    "allow_live_surface_probe",
)

POLICY_BOUND_KEYS: tuple[str, ...] = (
    "max_pages",
    "max_sources",
    "max_claims",
    "max_citations_per_claim",
    "max_lines_per_source",
    "max_staleness_seconds",
    "min_expected_claims_per_page",
    "min_expected_citations_per_claim",
    "min_overlap_bps",
)

ALLOWED_POLICY_KEYS: frozenset[str] = (
    frozenset({"schema"}) | frozenset(POLICY_FLOOR_FLAG_KEYS) | frozenset(POLICY_BOUND_KEYS)
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_same_identity_auditor": False,
    "allow_non_blind_auditor": False,
    "allow_stale_cache_reuse": False,
    "allow_uncited_supported": False,
    "allow_broken_citation_drop": False,
    "allow_drift_as_supported": False,
    "allow_empty_inventory": False,
    "allow_weakened_inventory": False,
    "allow_trust_supplied_counts": False,
    "allow_skip_seal_verification": False,
    "allow_narrow_payload_shapes": False,
    "allow_live_surface_probe": False,
    "max_pages": 64,
    "max_sources": 64,
    "max_claims": 512,
    "max_citations_per_claim": 16,
    "max_lines_per_source": 2000,
    "max_staleness_seconds": 86_400,
    "min_expected_claims_per_page": 1,
    "min_expected_citations_per_claim": 1,
    "min_overlap_bps": 2500,
}

ALLOWED_PAGE_KEYS: frozenset[str] = frozenset(
    {"page_id", "page_digest", "expected_claim_count"}
)
ALLOWED_SOURCE_KEYS: frozenset[str] = frozenset(
    {"source_id", "file_path", "source_digest", "lines"}
)
REQUIRED_CORPUS_KEYS: frozenset[str] = frozenset(
    {"schema", "corpus_id", "run_id", "recorded_at_utc", "pages", "sources", "corpus_seal"}
)

ALLOWED_CITATION_KEYS: frozenset[str] = frozenset(
    {"citation_id", "source_id", "file_path", "line_start", "line_end"}
)
REQUIRED_AUDITOR_KEYS: frozenset[str] = frozenset(
    {"schema", "claim_id", "auditor_id", "author_id", "claim_text", "cited_lines", "envelope_seal"}
)
REQUIRED_CACHE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "claim_id",
        "page_digest",
        "source_digest",
        "line_start",
        "line_end",
        "cached_verdict",
        "recorded_at_utc",
        "force_reaudit",
        "cache_seal",
    }
)
REQUIRED_CLAIM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "claim_id",
        "run_id",
        "page_id",
        "claim_text",
        "claim_digest",
        "expected_citation_count",
        "citations",
        "author_id",
        "recorded_at_utc",
        "claim_seal",
    }
)
OPTIONAL_CLAIM_KEYS: frozenset[str] = frozenset(
    {
        "declared_verdict_label",
        "declared_payload_shapes",
        "auditor_envelope",
        "cache_entry",
    }
)
ALLOWED_CLAIM_KEYS: frozenset[str] = REQUIRED_CLAIM_KEYS | OPTIONAL_CLAIM_KEYS

REQUIRED_CLAIM_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "claim_id",
        "page_id",
        "claim_digest",
        "expected_citation_count",
        "observed_citation_count",
        "citation_digests",
        "citation_statuses",
        "verdict",
        "faithfulness_findings",
        "payload_shapes_derived",
        "undeclared_payload_shapes",
        "auditor_independent",
        "auditor_blind",
        "cache_status",
        "force_reaudited",
        "overlap_bps",
        "absence_claimable",
    }
)

REQUIRED_PAGE_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "page_id",
        "page_digest",
        "expected_claim_count",
        "observed_claim_count",
        "supported_count",
        "drift_count",
        "unsupported_count",
        "broken_citation_count",
        "uncited_count",
        "unknown_count",
        "inventory_mismatch",
        "page_verdict",
        "absence_claimable",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "declared_page_count",
        "declared_total_pages",
        "expected_claim_total",
        "raw_claim_count",
        "unique_claim_count",
        "duplicate_claim_count",
        "duplicate_citation_count",
        "supported_count",
        "drift_count",
        "unsupported_count",
        "broken_citation_count",
        "uncited_count",
        "unknown_count",
        "ghost_page_ref_count",
        "ghost_source_ref_count",
        "same_identity_auditor_count",
        "non_blind_auditor_count",
        "stale_cache_count",
        "force_reaudit_count",
        "payload_mismatch_claim_count",
        "unsealed_record_count",
        "stale_record_count",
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
        "page_audits",
        "claim_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "declared_total_pages",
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
_URL_RE = re.compile(r"https?://[^\s\"'<>`\)\]]+")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[A-Za-z0-9._-]+\\)+[A-Za-z0-9._-]+")
_UNIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])(?:\.\.?/|/)[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+")
_DATE_RE = re.compile(r"(?<![A-Za-z0-9_])\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}Z)?(?![A-Za-z0-9_])")
_VERSION_RE = re.compile(r"(?<![A-Za-z0-9_])v\d+\.\d+(?:\.\d+)*(?:-[A-Za-z0-9._-]+)?|(?<![A-Za-z0-9_])\d+\.\d+(?:\.\d+)+(?![A-Za-z0-9_])")
_DIGITS_RE = re.compile(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?(?![A-Za-z0-9_.])")
_QUOTED_RE = re.compile(r'"[^"\n]{1,128}"|\'[^\'\n]{1,128}\'')
_ENTITY_LABEL_RE = re.compile(
    r"\b(?:Subject|Case|Node|System|Item|Record|Module|Service|Entity|Dataset)-[A-Za-z0-9]+\b"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\b")
_UNIX_HOME_RE = re.compile(r"(?:/home/|/Users/)[A-Za-z0-9._-]+(?:/[^\s]*)?")
_WIN_USER_RE = re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s]*)?")
_HOST_TLD_RE = re.compile(r"\b[a-z0-9][a-z0-9-]*\.(?:com|net|org|io|dev|internal|local|lan|xyz)\b", re.IGNORECASE)
_SECRET_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{12,}|AKIA[0-9A-Z]{16})\b")
_APOSTROPHE_TRANS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201b": "'",
        "\u02bc": "'",
        "\u2032": "'",
        "\uff07": "'",
    }
)
_HYPHEN_TRANS = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-"})

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
        "to", "of", "in", "on", "at", "for", "with", "by", "from", "as", "into",
        "that", "this", "these", "those", "it", "its", "and", "or", "if", "then",
        "when", "while", "during", "per", "via", "after", "before", "under", "over",
    }
)

_NEGATION_SINGLE_TOKENS: frozenset[str] = frozenset(
    {
        "not", "never", "no", "none", "neither", "nor", "without", "cannot",
        "avoid", "avoids", "avoided", "lacks", "lacking", "absent", "unable",
        "disable", "disabled", "deny", "denied", "forbid", "forbidden",
        "prohibit", "prohibited", "refuse", "refused",
    }
)
_NEGATION_PHRASES: tuple[tuple[str, str], ...] = (
    ("fail to", "fail_to"),
    ("fails to", "fail_to"),
    ("failed to", "fail_to"),
    ("refrain from", "refrain_from"),
    ("refrains from", "refrain_from"),
    ("refrained from", "refrain_from"),
    ("does not", "not"),
    ("do not", "not"),
    ("did not", "not"),
    ("is not", "not"),
    ("are not", "not"),
    ("will not", "not"),
    ("must not", "not"),
    ("cannot", "not"),
    ("can't", "not"),
    ("doesn't", "not"),
    ("don't", "not"),
    ("didn't", "not"),
    ("isn't", "not"),
    ("aren't", "not"),
    ("won't", "not"),
    ("mustn't", "not"),
    ("shouldn't", "not"),
    ("wouldn't", "not"),
    ("couldn't", "not"),
)

_QUALIFIER_SINGLE_TOKENS: frozenset[str] = frozenset(
    {
        "only", "except", "unless", "until", "always", "every", "all",
        "most", "mostly", "some", "sometimes", "may", "might", "could",
        "optional", "optionally", "must", "required", "exclusively",
        "strictly", "solely", "approximately", "roughly", "nearly",
        "guarantee", "guarantees", "guaranteed", "prove", "proves", "proven",
        "eliminate", "eliminates", "eliminated", "completely", "entirely",
        "fully", "zero",
    }
)
_QUALIFIER_PHRASES: tuple[tuple[str, str], ...] = (
    ("at least", "at_least"),
    ("at most", "at_most"),
    ("up to", "up_to"),
    ("more than", "more_than"),
    ("less than", "less_than"),
    ("in all cases", "all"),
    ("without exception", "always"),
)

# Synonym / scope-widening pairs: token in claim matching a *different* word from same group in source => drift.
_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"supports", "support", "enables", "enable", "guarantees", "guarantee", "proves", "prove"}),
    frozenset({"reduces", "reduce", "limits", "limit", "eliminates", "eliminate", "removes", "remove"}),
    frozenset({"checks", "check", "validates", "validate", "verifies", "verify", "certifies", "certify", "proves", "prove"}),
    frozenset({"caches", "cache", "stores", "store", "persists", "persist"}),
    frozenset({"warns", "warn", "flags", "flag", "blocks", "block", "prevents", "prevent"}),
    frozenset({"reads", "read", "inspects", "inspect", "writes", "write", "modifies", "modify"}),
    frozenset({"partial", "partially", "full", "fully", "complete", "completely"}),
    frozenset({"local", "scoped", "global", "fleet", "universal"}),
    frozenset({"some", "several", "most", "all", "every"}),
    frozenset({"optional", "recommended", "required", "mandatory"}),
    frozenset({"may", "might", "can", "will", "must"}),
    frozenset({"draft", "candidate", "verified", "authoritative"}),
)
_SYNONYM_MAP: dict[str, frozenset[str]] = {}
for _grp in _SYNONYM_GROUPS:
    for _tok in _grp:
        _SYNONYM_MAP[_tok] = _grp - {_tok}

_PLACEHOLDER_EXACT: frozenset[str] = frozenset(
    {
        "todo", "tbd", "tba", "fixme", "wip", "xxx", "lorem", "ipsum",
        "lorem ipsum", "placeholder", "dummy", "temp", "tmp",
        "none", "null", "na", "n a", "sample", "example",
    }
)
_PLACEHOLDER_PREFIX_RE = re.compile(r"^(?:todo|tbd|tba|fixme|wip|placeholder|lorem)\b")

_BOUNDARY_PREFIX_NEG_RE = re.compile(r"\b(non|un|in|dis)[-\s_]?([a-z]{3,})\b")


class ClaimCitationAuditFailure(ValueError):
    """Typed failure for Synthadoc #1 claim-citation faithfulness audit validation, policy, or verification errors."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_text_digest(text: str) -> str:
    return DIGEST_PREFIX + _sha256_hex(text)


def compute_source_digest(lines: Sequence[str]) -> str:
    return DIGEST_PREFIX + _sha256_hex("\n".join(lines))


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def _norm_identity(val: str) -> str:
    return re.sub(r"[\s\-_]+", "", val.strip().lower())


def _is_whole_scope(scope: str | None) -> bool:
    if not scope:
        return False
    norm = _norm_key(scope)
    if norm in {"all_pages", "whole_corpus", "full_corpus", "corpus", "fleet", "whole", "all", "full_run"}:
        return True
    return is_fleet_whole_scope(scope)


def _int_bps(num: int, den: int) -> int:
    if den <= 0:
        return 0
    return (num * 10000 + den // 2) // den


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ClaimCitationAuditFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise ClaimCitationAuditFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str):
        raise ClaimCitationAuditFailure("type_error", "JSON input must be str")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except ClaimCitationAuditFailure:
        raise
    except (ValueError, TypeError) as exc:
        raise ClaimCitationAuditFailure("invalid_json", f"Invalid JSON: {exc}") from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise ClaimCitationAuditFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000) -> int:
    if type(val) is not int:
        raise ClaimCitationAuditFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise ClaimCitationAuditFailure("bound_error", f"{field}={val} below minimum {lo}")
    if hi is not None and val > hi:
        raise ClaimCitationAuditFailure("bound_error", f"{field}={val} exceeds maximum {hi}")
    return val


def _require_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = 1_000_000) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _require_clean_id(val: Any, field: str) -> str:
    if type(val) is not str or not _ID_RE.match(val):
        raise ClaimCitationAuditFailure("invalid_id", f"{field} must match clean ID format")
    return val


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise ClaimCitationAuditFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise ClaimCitationAuditFailure("empty_text", f"{field} must be non-empty")
    if len(val) > max_len:
        raise ClaimCitationAuditFailure("bound_error", f"{field} exceeds max length {max_len}")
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
        raise ClaimCitationAuditFailure("type_error", f"{field} must be ISO-8601 UTC str")
    m = _UTC_RE.match(val)
    if not m:
        raise ClaimCitationAuditFailure("invalid_timestamp", f"{field} must be YYYY-MM-DDTHH:MM:SSZ")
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
        raise ClaimCitationAuditFailure("invalid_timestamp", f"{field} invalid calendar date: {exc}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy resolves strictly to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise ClaimCitationAuditFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise ClaimCitationAuditFailure("unknown_key", f"Unknown key(s) in policy: {unknown}")

    eff = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise ClaimCitationAuditFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise ClaimCitationAuditFailure("invalid_policy_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for flag in POLICY_FLOOR_FLAG_KEYS:
        if flag in policy:
            raw = policy[flag]
            if raw is None:
                raise ClaimCitationAuditFailure("null_policy_field", f"policy.{flag} cannot be null")
            val = _require_strict_bool(raw, f"policy.{flag}")
            if val is not False:
                raise ClaimCitationAuditFailure("policy_floor_violation", f"policy.{flag} cannot be weakened to true")
            eff[flag] = False

    bounds_spec: dict[str, tuple[int, int]] = {
        "max_pages": (1, MAX_PAGES_HARD),
        "max_sources": (1, MAX_SOURCES_HARD),
        "max_claims": (1, MAX_CLAIMS_HARD),
        "max_citations_per_claim": (1, MAX_CITATIONS_HARD),
        "max_lines_per_source": (1, MAX_LINES_HARD),
        "max_staleness_seconds": (MIN_STALENESS_FLOOR, MAX_STALENESS_HARD),
        "min_expected_claims_per_page": (1, 100),
        "min_expected_citations_per_claim": (1, 16),
        "min_overlap_bps": (500, 10000),
    }
    for key, (lo, hi) in bounds_spec.items():
        if key in policy:
            raw = policy[key]
            if raw is None:
                raise ClaimCitationAuditFailure("null_policy_field", f"policy.{key} cannot be null")
            eff[key] = _require_strict_int(raw, f"policy.{key}", lo=lo, hi=hi)
    return eff


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_corpus_seal(inv: Mapping[str, Any]) -> str:
    body = {k: v for k, v in inv.items() if k != "corpus_seal"}
    return CORPUS_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_claim_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "claim_seal"}
    return CLAIM_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_auditor_seal(env: Mapping[str, Any]) -> str:
    body = {k: v for k, v in env.items() if k != "envelope_seal"}
    return AUDITOR_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_cache_seal(entry: Mapping[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k != "cache_seal"}
    return CACHE_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def _fold_text(text: str) -> str:
    norm = text.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_TRANS).lower()
    norm = re.sub(r"[-_]+", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


def _semantic_dedupe_key(text: str) -> str:
    return " ".join(_WORD_RE.findall(_fold_text(text)))


_SCOPE_QUALIFIERS: frozenset[str] = frozenset({"only", "exclusively", "solely", "strictly"})
_CLAUSE_SPLIT_RE = re.compile(r"(?:;|\r?\n|(?<!\d)\.(?!\d)\s+|\.(?:\s*$))")


def _is_degenerate_text(text: str) -> bool:
    folded = _fold_text(text)
    words = _WORD_RE.findall(folded)
    if not words:
        return True
    joined_words = " ".join(words)
    if "lorem ipsum" in joined_words:
        return True
    if folded in _PLACEHOLDER_EXACT or all(w in _PLACEHOLDER_EXACT or len(w) <= 1 for w in words):
        return True
    if _PLACEHOLDER_PREFIX_RE.match(joined_words) and len(words) <= 6:
        return True
    return False


def _split_clauses(text: str) -> list[str]:
    return [part.strip() for part in _CLAUSE_SPLIT_RE.split(text) if part.strip()]


def _extract_clause_role_tokens(clause: str) -> list[tuple[str, bool]]:
    """Return ordered (token, is_entity_label) pairs for role-order and subject-omission checks."""
    rem = _URL_RE.sub(" ", clause)
    rem = _WIN_PATH_RE.sub(" ", rem)
    rem = _UNIX_PATH_RE.sub(" ", rem)
    rem = _DATE_RE.sub(" ", rem)
    rem = _VERSION_RE.sub(" ", rem)
    ent_markers: dict[str, str] = {}
    def _mark_ent(m: re.Match[str]) -> str:
        tok = f"entmarker{len(ent_markers)}z"
        ent_markers[tok] = m.group(0).lower()
        return f" {tok} "
    rem = _ENTITY_LABEL_RE.sub(_mark_ent, rem)
    out: list[tuple[str, bool]] = []
    for w in _WORD_RE.findall(_fold_text(rem)):
        if w in ent_markers:
            out.append((ent_markers[w], True))
        elif (
            w not in _STOPWORDS
            and w not in _NEGATION_SINGLE_TOKENS
            and w not in _QUALIFIER_SINGLE_TOKENS
            and len(w) > 1
        ):
            out.append((w, False))
    return out


def _extract_clause_scope_bindings(clause: str) -> tuple[tuple[str, str, str], ...]:
    """Extract (scope_word, 'next'|'end', anchor_token) bindings within one clause."""
    rem = _URL_RE.sub(" ", clause)
    rem = _WIN_PATH_RE.sub(" ", rem)
    rem = _UNIX_PATH_RE.sub(" ", rem)
    rem = _DATE_RE.sub(" ", rem)
    rem = _VERSION_RE.sub(" ", rem)
    ent_markers: dict[str, str] = {}
    def _mark_ent(m: re.Match[str]) -> str:
        tok = f"entmarker{len(ent_markers)}z"
        ent_markers[tok] = m.group(0).lower()
        return f" {tok} "
    rem = _ENTITY_LABEL_RE.sub(_mark_ent, rem)
    raw_words = _WORD_RE.findall(_fold_text(rem))
    toks = [ent_markers.get(w, w) for w in raw_words]
    bindings: list[tuple[str, str, str]] = []
    for i, tok in enumerate(toks):
        if tok not in _SCOPE_QUALIFIERS:
            continue
        next_anchor = next(
            (t for t in toks[i + 1 :] if t not in _STOPWORDS and t not in _SCOPE_QUALIFIERS),
            None,
        )
        if next_anchor is not None:
            bindings.append((tok, "next", next_anchor))
        else:
            prev_anchor = next(
                (t for t in reversed(toks[:i]) if t not in _STOPWORDS and t not in _SCOPE_QUALIFIERS),
                "__none__",
            )
            bindings.append((tok, "end", prev_anchor))
    return tuple(sorted(bindings))


def _is_order_preserving_subseq(needle: Sequence[str], haystack: Sequence[str]) -> tuple[bool, int]:
    """Return (matched, first_match_index) for needle as an ordered subsequence of haystack."""
    if not needle:
        return True, 0
    idx = 0
    first_idx = -1
    for h_i, h_tok in enumerate(haystack):
        if h_tok == needle[idx]:
            if first_idx == -1:
                first_idx = h_i
            idx += 1
            if idx == len(needle):
                return True, first_idx
    return False, -1


def _check_clause_order_scope_and_subject(claim_text: str, cited_text: str) -> tuple[bool, bool, bool]:
    """Return (role_order_mismatch, scope_mismatch, subject_omission) across independent clauses."""
    c_clauses = _split_clauses(claim_text)
    s_clauses = _split_clauses(cited_text)
    if not c_clauses or not s_clauses:
        return False, False, False

    s_data = [
        (_extract_clause_role_tokens(sc), _extract_clause_scope_bindings(sc))
        for sc in s_clauses
    ]
    role_mismatch = False
    scope_mismatch = False
    subject_omission = False

    for cc in c_clauses:
        c_roles = _extract_clause_role_tokens(cc)
        c_toks_seq = [t for t, _ in c_roles]
        c_scopes = _extract_clause_scope_bindings(cc)
        c_tok_set = set(c_toks_seq)

        # Single-word benign claim skips clause order/subject checks (scope still checked if present).
        check_order = len(c_toks_seq) >= 2
        if not check_order and not c_scopes:
            continue

        # Find cited clause candidates with best token overlap (for accurate per-clause matching).
        best_scope_ok = not c_scopes
        found_full_token_match = False
        matched_any_subseq = False
        omitted_entity_on_match = False

        for s_roles, s_scopes in s_data:
            s_toks_seq = [t for t, _ in s_roles]
            s_tok_set = set(s_toks_seq)
            if c_tok_set and c_tok_set <= s_tok_set:
                found_full_token_match = True
                if check_order:
                    ok, first_idx = _is_order_preserving_subseq(c_toks_seq, s_toks_seq)
                    if ok:
                        matched_any_subseq = True
                        # Check if cited clause has a subject entity_label strictly before the match that the claim omitted.
                        leading_entities = [t for t, is_ent in s_roles[:first_idx] if is_ent and t not in c_tok_set]
                        if leading_entities:
                            omitted_entity_on_match = True
                if c_scopes and c_scopes == s_scopes:
                    best_scope_ok = True
            elif not c_tok_set and c_scopes and c_scopes == s_scopes:
                best_scope_ok = True

        if check_order and found_full_token_match and not matched_any_subseq:
            role_mismatch = True
        if c_scopes and found_full_token_match and not best_scope_ok:
            scope_mismatch = True
        if check_order and matched_any_subseq and omitted_entity_on_match:
            subject_omission = True
        if c_scopes and not found_full_token_match:
            # Scope present in claim without a matching cited clause having identical scope binding.
            all_s_scopes = {sc for _, ss in s_data for sc in ss}
            if any(b not in all_s_scopes for b in c_scopes):
                scope_mismatch = True

    return role_mismatch, scope_mismatch, subject_omission


def extract_payload_shapes(text: str) -> dict[str, list[str]]:
    """Extract canonical payload values by shape class without double-counting overlapping spans."""
    out: dict[str, set[str]] = {c: set() for c in PAYLOAD_SHAPE_CLASSES}
    rem = text

    for m in _URL_RE.finditer(rem):
        out["url"].add(m.group(0).rstrip(".,;:)"))
    rem = _URL_RE.sub(" ", rem)

    for m in _WIN_PATH_RE.finditer(rem):
        out["path"].add(m.group(0))
    rem = _WIN_PATH_RE.sub(" ", rem)
    for m in _UNIX_PATH_RE.finditer(rem):
        out["path"].add(m.group(0))
    rem = _UNIX_PATH_RE.sub(" ", rem)

    for m in _QUOTED_RE.finditer(rem):
        out["quoted_value"].add(m.group(0)[1:-1].strip())
    rem = _QUOTED_RE.sub(" ", rem)

    for m in _DATE_RE.finditer(rem):
        out["date"].add(m.group(0))
    rem = _DATE_RE.sub(" ", rem)

    for m in _VERSION_RE.finditer(rem):
        out["version"].add(m.group(0))
    rem = _VERSION_RE.sub(" ", rem)

    for m in _ENTITY_LABEL_RE.finditer(rem):
        out["entity_label"].add(m.group(0))
    rem = _ENTITY_LABEL_RE.sub(" ", rem)

    for m in _DIGITS_RE.finditer(rem):
        out["digits"].add(m.group(0))

    return {k: sorted(v) for k, v in out.items() if v}


def _extract_negations(text: str) -> set[str]:
    norm = text.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_TRANS).lower()
    hits: set[str] = set()
    for phrase, tag in _NEGATION_PHRASES:
        if re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", norm):
            hits.add(tag)
    for tok in re.findall(r"[a-z0-9']+", norm):
        if tok in _NEGATION_SINGLE_TOKENS or tok.endswith("n't"):
            hits.add("not" if tok.endswith("n't") else tok)
    for m in _BOUNDARY_PREFIX_NEG_RE.finditer(norm):
        prefix, stem = m.group(1), m.group(2)
        if stem in {"the", "and", "der", "den", "ter", "tin", "use", "ion"}:
            continue
        if prefix == "non" and (f"non-{stem}" in norm or f"non {stem}" in norm or f"non_{stem}" in norm):
            hits.add(f"non_{stem}")
        elif prefix == "un" and f"un-{stem}" in norm:
            hits.add(f"un_{stem}")
    return hits


def _extract_qualifiers(text: str) -> set[str]:
    norm = text.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_TRANS).lower()
    hits: set[str] = set()
    for phrase, tag in _QUALIFIER_PHRASES:
        if re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", norm):
            hits.add(tag)
    for tok in re.findall(r"[a-z0-9]+", norm):
        if tok in _QUALIFIER_SINGLE_TOKENS:
            hits.add(tok)
    return hits


def _detect_punct_masked_term_change(claim_text: str, cited_text: str) -> list[str]:
    """Detect punctuation/apostrophe variants masking changed polarity or hyphenated compound terms."""
    issues: list[str] = []
    c_apos = claim_text.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_TRANS).lower()
    s_apos = cited_text.translate(_APOSTROPHE_TRANS).translate(_HYPHEN_TRANS).lower()

    # Curly/straight apostrophe contraction vs uncontracted word (e.g. "can't" vs "cant" / "can").
    c_contr = set(re.findall(r"\b[a-z]+n't\b", c_apos))
    s_contr = set(re.findall(r"\b[a-z]+n't\b", s_apos))
    if c_contr != s_contr:
        issues.append("punctuation_masked_contraction_change")

    # Hyphen/underscore compounds normalized away masking polarity (e.g. non-admin vs admin, read-only vs read-write).
    c_comp = set(re.findall(r"\b[a-z]+[-_][a-z]+\b", c_apos))
    s_comp = set(re.findall(r"\b[a-z]+[-_][a-z]+\b", s_apos))
    for comp in sorted(c_comp - s_comp):
        parts = re.split(r"[-_]", comp)
        joined = "".join(parts)
        spaced = " ".join(parts)
        if joined in s_apos or spaced in s_apos:
            continue
        issues.append(f"punctuation_compound_mismatch:{comp}")
    return issues


def _content_tokens(text: str) -> set[str]:
    rem = _URL_RE.sub(" ", text)
    rem = _WIN_PATH_RE.sub(" ", rem)
    rem = _UNIX_PATH_RE.sub(" ", rem)
    rem = _DATE_RE.sub(" ", rem)
    rem = _VERSION_RE.sub(" ", rem)
    rem = _ENTITY_LABEL_RE.sub(" ", rem)
    words = _WORD_RE.findall(_fold_text(rem))
    return {
        w
        for w in words
        if w not in _STOPWORDS
        and w not in _NEGATION_SINGLE_TOKENS
        and w not in _QUALIFIER_SINGLE_TOKENS
        and len(w) > 1
    }


def _reconcile_claim_against_lines(
    claim_text: str,
    cited_text: str,
    *,
    min_overlap_bps: int,
) -> tuple[str, list[str], dict[str, list[str]], list[str], int]:
    """Return (verdict, findings, derived_payload_shapes, undeclared_payload_shapes, overlap_bps)."""
    findings: list[str] = []
    if _is_degenerate_text(claim_text):
        return "unknown", ["degenerate_claim_text"], {}, [], 0
    if not cited_text.strip():
        return "broken_citation", ["empty_cited_lines"], extract_payload_shapes(claim_text), [], 0

    claim_shapes = extract_payload_shapes(claim_text)
    c_toks = _content_tokens(claim_text)
    if not c_toks and not claim_shapes:
        return "unknown", ["vacuous_claim_text"], {}, [], 0
    cited_shapes = extract_payload_shapes(cited_text)
    undeclared_classes: list[str] = []
    payload_changed = False
    payload_absent = False
    for cls, cvals in sorted(claim_shapes.items()):
        svals = set(cited_shapes.get(cls, []))
        missing = [v for v in cvals if v not in svals]
        if missing:
            undeclared_classes.append(cls)
            if svals:
                payload_changed = True
                findings.append(f"payload_value_changed:{cls}")
            else:
                payload_absent = True
                findings.append(f"undeclared_payload_shape:{cls}")

    c_neg = _extract_negations(claim_text)
    s_neg = _extract_negations(cited_text)
    neg_mismatch = c_neg != s_neg
    if neg_mismatch:
        findings.append("negation_mismatch")

    c_qual = _extract_qualifiers(claim_text)
    s_qual = _extract_qualifiers(cited_text)
    qual_mismatch = c_qual != s_qual
    if qual_mismatch:
        findings.append("qualifier_mismatch")

    punct_issues = _detect_punct_masked_term_change(claim_text, cited_text)
    findings.extend(punct_issues)

    role_mismatch, scope_mismatch, subject_omission = _check_clause_order_scope_and_subject(claim_text, cited_text)
    if role_mismatch:
        findings.append("role_or_order_mismatch")
    if scope_mismatch:
        findings.append("qualifier_scope_mismatch")
    if subject_omission:
        findings.append("subject_omission")

    s_toks = _content_tokens(cited_text)
    if c_toks:
        matched = len(c_toks & s_toks)
        overlap_bps = _int_bps(matched, len(c_toks))
    else:
        overlap_bps = 10000 if (claim_shapes and not undeclared_classes and not neg_mismatch and not qual_mismatch) else 0

    extra_toks = sorted(c_toks - s_toks)
    synonym_widening = False
    for tok in extra_toks:
        if tok in _SYNONYM_MAP and bool(_SYNONYM_MAP[tok] & s_toks):
            synonym_widening = True
            findings.append(f"scope_widening_synonym:{tok}")
            break
    if extra_toks and not synonym_widening:
        findings.append("ungrounded_claim_terms")

    # Classify strictly worst-first: unsupported > drift > supported.
    if neg_mismatch:
        return "unsupported", sorted(set(findings)), claim_shapes, sorted(set(undeclared_classes)), overlap_bps
    if role_mismatch:
        return "unsupported", sorted(set(findings)), claim_shapes, sorted(set(undeclared_classes)), overlap_bps
    if payload_absent and not payload_changed and overlap_bps < 6000:
        return "unsupported", sorted(set(findings)), claim_shapes, sorted(set(undeclared_classes)), overlap_bps
    if c_toks and overlap_bps < min_overlap_bps and not synonym_widening and not payload_changed:
        findings.append("insufficient_grounding_overlap")
        return "unsupported", sorted(set(findings)), claim_shapes, sorted(set(undeclared_classes)), overlap_bps
    if payload_absent:
        return "unsupported", sorted(set(findings)), claim_shapes, sorted(set(undeclared_classes)), overlap_bps
    if payload_changed or qual_mismatch or scope_mismatch or subject_omission or punct_issues or synonym_widening or extra_toks:
        return "drift", sorted(set(findings)), claim_shapes, sorted(set(undeclared_classes)), overlap_bps
    return "supported", [], claim_shapes, [], overlap_bps


def build_corpus_inventory(
    *,
    corpus_id: str,
    run_id: str,
    recorded_at_utc: str,
    pages: Sequence[Mapping[str, Any]],
    sources: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    cid = _require_clean_id(corpus_id, "corpus.corpus_id")
    rid = _require_clean_id(run_id, "corpus.run_id")
    parse_iso_utc(recorded_at_utc, "corpus.recorded_at_utc")
    norm_pages = []
    for i, p in enumerate(pages):
        if not isinstance(p, Mapping):
            raise ClaimCitationAuditFailure("type_error", f"pages[{i}] must be an object")
        unknown = sorted(set(p.keys()) - ALLOWED_PAGE_KEYS)
        if unknown:
            raise ClaimCitationAuditFailure("unknown_key", f"Unknown key(s) in pages[{i}]: {unknown}")
        norm_pages.append(
            {
                "page_id": _require_clean_id(p.get("page_id"), f"pages[{i}].page_id"),
                "page_digest": _require_opt_text(p.get("page_digest"), f"pages[{i}].page_digest", max_len=128),
                "expected_claim_count": _require_opt_int(p.get("expected_claim_count"), f"pages[{i}].expected_claim_count", lo=0, hi=MAX_CLAIMS_HARD),
            }
        )
    norm_pages.sort(key=lambda x: x["page_id"])
    norm_sources = []
    for i, s in enumerate(sources):
        if not isinstance(s, Mapping):
            raise ClaimCitationAuditFailure("type_error", f"sources[{i}] must be an object")
        unknown = sorted(set(s.keys()) - ALLOWED_SOURCE_KEYS)
        if unknown:
            raise ClaimCitationAuditFailure("unknown_key", f"Unknown key(s) in sources[{i}]: {unknown}")
        lines_raw = s.get("lines")
        if lines_raw is None:
            lines: list[str] | None = None
        elif not isinstance(lines_raw, Sequence) or isinstance(lines_raw, (str, bytes)):
            raise ClaimCitationAuditFailure("type_error", f"sources[{i}].lines must be a list or null")
        else:
            lines = [_require_text(ln, f"sources[{i}].lines[{j}]", max_len=MAX_LINE_LEN, allow_empty=True) for j, ln in enumerate(lines_raw)]
        norm_sources.append(
            {
                "source_id": _require_clean_id(s.get("source_id"), f"sources[{i}].source_id"),
                "file_path": _require_opt_text(s.get("file_path"), f"sources[{i}].file_path", max_len=256),
                "source_digest": _require_opt_text(s.get("source_digest"), f"sources[{i}].source_digest", max_len=128),
                "lines": lines,
            }
        )
    norm_sources.sort(key=lambda x: x["source_id"])
    inv: dict[str, Any] = {
        "schema": CORPUS_INVENTORY_SCHEMA,
        "corpus_id": cid,
        "run_id": rid,
        "recorded_at_utc": recorded_at_utc,
        "pages": norm_pages,
        "sources": norm_sources,
    }
    inv["corpus_seal"] = compute_corpus_seal(inv)
    return inv


def build_auditor_envelope(
    *,
    claim_id: str,
    auditor_id: str,
    author_id: str,
    claim_text: str,
    cited_lines: Sequence[str],
    extra_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    env: dict[str, Any] = {
        "schema": AUDITOR_ENVELOPE_SCHEMA,
        "claim_id": _require_clean_id(claim_id, "auditor_envelope.claim_id"),
        "auditor_id": _require_clean_id(auditor_id, "auditor_envelope.auditor_id"),
        "author_id": _require_clean_id(author_id, "auditor_envelope.author_id"),
        "claim_text": _require_text(claim_text, "auditor_envelope.claim_text", max_len=MAX_TEXT_LEN, allow_empty=True),
        "cited_lines": [_require_text(ln, "auditor_envelope.cited_lines", max_len=MAX_LINE_LEN, allow_empty=True) for ln in cited_lines],
    }
    if extra_context:
        for k, v in extra_context.items():
            env[str(k)] = v
    env["envelope_seal"] = compute_auditor_seal(env)
    return env


def build_cache_entry(
    *,
    claim_id: str,
    page_digest: str,
    source_digest: str,
    line_start: int,
    line_end: int,
    cached_verdict: str,
    recorded_at_utc: str,
    force_reaudit: bool = False,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "cache_entry.recorded_at_utc")
    entry: dict[str, Any] = {
        "schema": CACHE_ENTRY_SCHEMA,
        "claim_id": _require_clean_id(claim_id, "cache_entry.claim_id"),
        "page_digest": _require_text(page_digest, "cache_entry.page_digest", max_len=128),
        "source_digest": _require_text(source_digest, "cache_entry.source_digest", max_len=128),
        "line_start": _require_strict_int(line_start, "cache_entry.line_start", lo=1, hi=MAX_LINES_HARD),
        "line_end": _require_strict_int(line_end, "cache_entry.line_end", lo=1, hi=MAX_LINES_HARD),
        "cached_verdict": _require_text(cached_verdict, "cache_entry.cached_verdict", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "force_reaudit": _require_strict_bool(force_reaudit, "cache_entry.force_reaudit"),
    }
    entry["cache_seal"] = compute_cache_seal(entry)
    return entry


def build_claim_record(
    *,
    claim_id: str,
    run_id: str,
    page_id: str,
    claim_text: str,
    expected_citation_count: int,
    citations: Sequence[Mapping[str, Any]] | None,
    author_id: str,
    recorded_at_utc: str,
    claim_digest: str | None = None,
    declared_verdict_label: str | None = None,
    declared_payload_shapes: Sequence[str] | None = None,
    auditor_envelope: Mapping[str, Any] | None = None,
    cache_entry: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "claim.recorded_at_utc")
    ctext = _require_text(claim_text, "claim.claim_text", max_len=MAX_TEXT_LEN, allow_empty=True)
    cdigest = compute_text_digest(ctext) if claim_digest is None else _require_text(claim_digest, "claim.claim_digest", max_len=128)
    cits: list[dict[str, Any]] | None
    if citations is None:
        cits = None
    else:
        cits = [dict(c) for c in citations]
    rec: dict[str, Any] = {
        "schema": CLAIM_RECORD_SCHEMA,
        "claim_id": _require_clean_id(claim_id, "claim.claim_id"),
        "run_id": _require_clean_id(run_id, "claim.run_id"),
        "page_id": _require_clean_id(page_id, "claim.page_id"),
        "claim_text": ctext,
        "claim_digest": cdigest,
        "expected_citation_count": _require_strict_int(expected_citation_count, "claim.expected_citation_count", lo=0, hi=MAX_CITATIONS_HARD),
        "citations": cits,
        "author_id": _require_clean_id(author_id, "claim.author_id"),
        "recorded_at_utc": recorded_at_utc,
    }
    if declared_verdict_label is not None:
        rec["declared_verdict_label"] = _require_text(declared_verdict_label, "claim.declared_verdict_label", max_len=128)
    if declared_payload_shapes is not None:
        rec["declared_payload_shapes"] = list(declared_payload_shapes)
    if auditor_envelope is not None:
        rec["auditor_envelope"] = dict(auditor_envelope)
    if cache_entry is not None:
        rec["cache_entry"] = dict(cache_entry)
    rec["claim_seal"] = compute_claim_seal(rec)
    return rec


def _validate_corpus(raw: Any, policy: Mapping[str, Any], field_name: str = "corpus_inventory") -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise ClaimCitationAuditFailure("type_error", f"{field_name} must be an object or null")
    unknown = sorted(set(raw.keys()) - REQUIRED_CORPUS_KEYS)
    if unknown:
        raise ClaimCitationAuditFailure("unknown_key", f"Unknown key(s) in {field_name}: {unknown}")
    missing = sorted(REQUIRED_CORPUS_KEYS - set(raw.keys()))
    if missing:
        raise ClaimCitationAuditFailure("missing_field", f"{field_name} missing required field(s): {missing}")
    if raw["schema"] != CORPUS_INVENTORY_SCHEMA:
        raise ClaimCitationAuditFailure("invalid_schema", f"{field_name}.schema must be {CORPUS_INVENTORY_SCHEMA!r}")
    cid = _require_clean_id(raw["corpus_id"], f"{field_name}.corpus_id")
    rid = _require_clean_id(raw["run_id"], f"{field_name}.run_id")
    parse_iso_utc(raw["recorded_at_utc"], f"{field_name}.recorded_at_utc")
    pages_raw = raw["pages"]
    sources_raw = raw["sources"]
    if not isinstance(pages_raw, list):
        raise ClaimCitationAuditFailure("type_error", f"{field_name}.pages must be a list")
    if not isinstance(sources_raw, list):
        raise ClaimCitationAuditFailure("type_error", f"{field_name}.sources must be a list")
    if len(pages_raw) > policy["max_pages"]:
        raise ClaimCitationAuditFailure("bound_error", f"{field_name}.pages exceeds max_pages={policy['max_pages']}")
    if len(sources_raw) > policy["max_sources"]:
        raise ClaimCitationAuditFailure("bound_error", f"{field_name}.sources exceeds max_sources={policy['max_sources']}")

    pages: list[dict[str, Any]] = []
    for i, p in enumerate(pages_raw):
        if not isinstance(p, Mapping):
            raise ClaimCitationAuditFailure("type_error", f"{field_name}.pages[{i}] must be an object")
        unk = sorted(set(p.keys()) - ALLOWED_PAGE_KEYS)
        if unk:
            raise ClaimCitationAuditFailure("unknown_key", f"Unknown key(s) in {field_name}.pages[{i}]: {unk}")
        pid = _require_clean_id(p.get("page_id"), f"{field_name}.pages[{i}].page_id")
        pdig = _require_opt_text(p.get("page_digest"), f"{field_name}.pages[{i}].page_digest", max_len=128)
        ecc = _require_opt_int(p.get("expected_claim_count"), f"{field_name}.pages[{i}].expected_claim_count", lo=0, hi=MAX_CLAIMS_HARD)
        pages.append({"page_id": pid, "page_digest": pdig, "expected_claim_count": ecc})

    sources: list[dict[str, Any]] = []
    for i, s in enumerate(sources_raw):
        if not isinstance(s, Mapping):
            raise ClaimCitationAuditFailure("type_error", f"{field_name}.sources[{i}] must be an object")
        unk = sorted(set(s.keys()) - ALLOWED_SOURCE_KEYS)
        if unk:
            raise ClaimCitationAuditFailure("unknown_key", f"Unknown key(s) in {field_name}.sources[{i}]: {unk}")
        sid = _require_clean_id(s.get("source_id"), f"{field_name}.sources[{i}].source_id")
        fpath = _require_opt_text(s.get("file_path"), f"{field_name}.sources[{i}].file_path", max_len=256)
        sdig = _require_opt_text(s.get("source_digest"), f"{field_name}.sources[{i}].source_digest", max_len=128)
        lraw = s.get("lines")
        if lraw is None:
            lines: list[str] | None = None
        elif not isinstance(lraw, list):
            raise ClaimCitationAuditFailure("type_error", f"{field_name}.sources[{i}].lines must be a list or null")
        else:
            if len(lraw) > policy["max_lines_per_source"]:
                raise ClaimCitationAuditFailure("bound_error", f"{field_name}.sources[{i}].lines exceeds max_lines_per_source")
            lines = [_require_text(ln, f"{field_name}.sources[{i}].lines[{j}]", max_len=MAX_LINE_LEN, allow_empty=True) for j, ln in enumerate(lraw)]
        sources.append({"source_id": sid, "file_path": fpath, "source_digest": sdig, "lines": lines})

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
            "pages": pages,
            "sources": sources,
            "corpus_seal": seal,
        },
        unsealed,
        forged,
    )


def _validate_claim(raw: Any, idx: int, policy: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise ClaimCitationAuditFailure("type_error", f"claims[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_CLAIM_KEYS)
    if unknown:
        raise ClaimCitationAuditFailure("unknown_key", f"Unknown key(s) in claims[{idx}]: {unknown}")
    missing = sorted(REQUIRED_CLAIM_KEYS - set(raw.keys()))
    if missing:
        raise ClaimCitationAuditFailure("missing_field", f"claims[{idx}] missing required field(s): {missing}")
    if raw["schema"] != CLAIM_RECORD_SCHEMA:
        raise ClaimCitationAuditFailure("invalid_schema", f"claims[{idx}].schema must be {CLAIM_RECORD_SCHEMA!r}")
    cid = _require_clean_id(raw["claim_id"], f"claims[{idx}].claim_id")
    rid = _require_clean_id(raw["run_id"], f"claims[{idx}].run_id")
    pid = _require_clean_id(raw["page_id"], f"claims[{idx}].page_id")
    ctext = _require_text(raw["claim_text"], f"claims[{idx}].claim_text", max_len=MAX_TEXT_LEN, allow_empty=True)
    cdig = _require_opt_text(raw["claim_digest"], f"claims[{idx}].claim_digest", max_len=128)
    ecc = _require_opt_int(raw["expected_citation_count"], f"claims[{idx}].expected_citation_count", lo=0, hi=MAX_CITATIONS_HARD)
    aid = _require_clean_id(raw["author_id"], f"claims[{idx}].author_id")
    parse_iso_utc(raw["recorded_at_utc"], f"claims[{idx}].recorded_at_utc")

    cits_raw = raw["citations"]
    if cits_raw is None:
        cits: list[dict[str, Any]] | None = None
    elif not isinstance(cits_raw, list):
        raise ClaimCitationAuditFailure("type_error", f"claims[{idx}].citations must be a list or null")
    else:
        if len(cits_raw) > policy["max_citations_per_claim"]:
            raise ClaimCitationAuditFailure("bound_error", f"claims[{idx}].citations exceeds max_citations_per_claim")
        cits = []
        for j, c in enumerate(cits_raw):
            if not isinstance(c, Mapping):
                raise ClaimCitationAuditFailure("type_error", f"claims[{idx}].citations[{j}] must be an object")
            unk = sorted(set(c.keys()) - ALLOWED_CITATION_KEYS)
            if unk:
                raise ClaimCitationAuditFailure("unknown_key", f"Unknown key(s) in claims[{idx}].citations[{j}]: {unk}")
            cits.append(
                {
                    "citation_id": _require_clean_id(c.get("citation_id"), f"claims[{idx}].citations[{j}].citation_id"),
                    "source_id": _require_opt_clean_id(c.get("source_id"), f"claims[{idx}].citations[{j}].source_id"),
                    "file_path": _require_opt_text(c.get("file_path"), f"claims[{idx}].citations[{j}].file_path", max_len=256),
                    "line_start": _require_opt_int(c.get("line_start"), f"claims[{idx}].citations[{j}].line_start", lo=-1000, hi=1_000_000),
                    "line_end": _require_opt_int(c.get("line_end"), f"claims[{idx}].citations[{j}].line_end", lo=-1000, hi=1_000_000),
                }
            )

    decl_lbl = _require_opt_text(raw.get("declared_verdict_label"), f"claims[{idx}].declared_verdict_label", max_len=128)
    dps_raw = raw.get("declared_payload_shapes")
    if dps_raw is None:
        dps: list[str] | None = None
    elif not isinstance(dps_raw, list):
        raise ClaimCitationAuditFailure("type_error", f"claims[{idx}].declared_payload_shapes must be a list or null")
    else:
        for j, cls in enumerate(dps_raw):
            if type(cls) is not str or cls not in PAYLOAD_SHAPE_CLASSES:
                raise ClaimCitationAuditFailure("invalid_payload_shape", f"claims[{idx}].declared_payload_shapes[{j}] invalid: {cls!r}")
        dps = sorted(set(dps_raw))

    aud_raw = raw.get("auditor_envelope")
    if aud_raw is not None and not isinstance(aud_raw, Mapping):
        raise ClaimCitationAuditFailure("type_error", f"claims[{idx}].auditor_envelope must be an object or null")
    cac_raw = raw.get("cache_entry")
    if cac_raw is not None and not isinstance(cac_raw, Mapping):
        raise ClaimCitationAuditFailure("type_error", f"claims[{idx}].cache_entry must be an object or null")

    seal = raw["claim_seal"]
    unsealed = seal is None
    forged = False
    if not unsealed:
        if type(seal) is not str or not seal.startswith(CLAIM_SEAL_PREFIX) or seal != compute_claim_seal(raw):
            forged = True

    return (
        {
            "claim_id": cid,
            "run_id": rid,
            "page_id": pid,
            "claim_text": ctext,
            "claim_digest": cdig,
            "expected_citation_count": ecc,
            "citations": cits,
            "author_id": aid,
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_verdict_label": decl_lbl,
            "declared_payload_shapes": dps,
            "auditor_envelope": dict(aud_raw) if aud_raw is not None else None,
            "cache_entry": dict(cac_raw) if cac_raw is not None else None,
            "claim_seal": seal,
        },
        unsealed,
        forged,
    )


def evaluate_claim_citation_audit(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    corpus_inventory: Mapping[str, Any] | None = None,
    claims: Sequence[Mapping[str, Any]] | None = None,
    reference_corpus: Mapping[str, Any] | None = None,
    declared_total_pages: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Deterministically audit claim-citation faithfulness, independence, cache validity, and inventory completeness."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    if surface is not None:
        if type(surface) is not str:
            raise ClaimCitationAuditFailure("type_error", "surface must be str or null")
        if surface in DE_SCOPED_SURFACES:
            raise ClaimCitationAuditFailure("unsupported_surface", f"De-scoped live surface rejected: {surface!r}")
        if surface not in WIRED_SURFACES:
            raise ClaimCitationAuditFailure("unsupported_surface", f"Unknown surface: {surface!r}")

    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_node = _require_opt_clean_id(node_id, "node_id")
    eff_lbl = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)
    decl_total = _require_opt_int(declared_total_pages, "declared_total_pages", lo=0, hi=eff_policy["max_pages"])

    as_of_dt: datetime | None = None
    if as_of_utc is not None:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise ClaimCitationAuditFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if eff_rid is not None and _has_identifier_leak(eff_rid):
        refusals.append("identifier_shaped_token_refused")
        contradictions.append("identifier_shaped_run_id")
        eff_rid, _ = _redact_text(eff_rid)
    if eff_node is not None and _has_identifier_leak(eff_node):
        refusals.append("identifier_shaped_token_refused")
        contradictions.append("identifier_shaped_node_id")
        eff_node, _ = _redact_text(eff_node)
    if eff_lbl is not None and _has_identifier_leak(eff_lbl):
        refusals.append("identifier_shaped_token_refused")
        contradictions.append("identifier_shaped_declared_label")
        eff_lbl, _ = _redact_text(eff_lbl)

    unsealed_record_count = 0
    stale_record_count = 0
    future_record_count = 0
    missing_gate_count = 0
    is_stale = False

    def _check_freshness(ts_str: str, label: str) -> bool:
        nonlocal stale_record_count, future_record_count, is_stale
        if as_of_dt is None:
            return False
        dt = parse_iso_utc(ts_str, label)
        if dt > as_of_dt + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            future_record_count += 1
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_record:{label}")
            return False
        if (as_of_dt - dt).total_seconds() > eff_policy["max_staleness_seconds"]:
            stale_record_count += 1
            is_stale = True
            reasons.append("stale_record_present")
            return False
        return True

    corpus_id = "unknown"
    pages_by_id: dict[str, dict[str, Any]] = {}
    sources_by_id: dict[str, dict[str, Any]] = {}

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
        for p in sorted(corp_norm["pages"], key=lambda x: x["page_id"]):
            pid = p["page_id"]
            if _has_identifier_leak(pid):
                refusals.append("identifier_shaped_token_refused")
                contradictions.append(f"identifier_shaped_page:{_redact_text(pid)[0]}")
            if pid in pages_by_id:
                refusals.append("duplicate_page_refused")
                contradictions.append(f"duplicate_page:{_redact_text(pid)[0]}")
                continue
            pages_by_id[pid] = p
        for s in sorted(corp_norm["sources"], key=lambda x: x["source_id"]):
            sid = s["source_id"]
            if _has_identifier_leak(sid) or (s["file_path"] and _has_identifier_leak(s["file_path"])):
                refusals.append("identifier_shaped_token_refused")
                contradictions.append(f"identifier_shaped_source:{_redact_text(sid)[0]}")
            if sid in sources_by_id:
                refusals.append("duplicate_source_refused")
                contradictions.append(f"duplicate_source:{_redact_text(sid)[0]}")
                continue
            sources_by_id[sid] = s

    # Probe (d): Inventory weakening against reference_corpus.
    if reference_corpus is not None:
        ref_norm, ref_unsealed, ref_forged = _validate_corpus(reference_corpus, eff_policy, "reference_corpus")
        if ref_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_reference_corpus")
        if ref_forged:
            refusals.append("forged_corpus_seal_refused")
            contradictions.append("forged_reference_corpus_seal")
        ref_pages = {p["page_id"]: p for p in ref_norm["pages"]}
        dropped_pages = sorted(set(ref_pages.keys()) - set(pages_by_id.keys()))
        if dropped_pages:
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"inventory_dropped_pages:{','.join(dropped_pages)}")
        for rpid, rp in sorted(ref_pages.items()):
            cur = pages_by_id.get(rpid)
            if cur is not None and rp["expected_claim_count"] is not None:
                if cur["expected_claim_count"] is None or cur["expected_claim_count"] < rp["expected_claim_count"]:
                    refusals.append("inventory_weakened_refused")
                    contradictions.append(f"inventory_shrunk_expected_claims:{rpid}")
    elif corpus_inventory is not None and len(pages_by_id) > 0:
        caveats.append("unverified_declared_page_inventory:no_reference_corpus")

    eff_label_norm = _norm_key(eff_lbl) if eff_lbl else None
    is_whole_claim = _is_whole_scope(eff_scope)

    # Probe (f): Legitimately empty inventory control (declared_total_pages == 0, no favourable claim).
    legit_empty_inventory = (
        corpus_inventory is not None
        and len(pages_by_id) == 0
        and (claims is None or len(claims) == 0)
        and decl_total == 0
        and eff_label_norm not in FAVOURABLE_LABELS
        and not is_whole_claim
    )

    if len(pages_by_id) == 0:
        missing_gate_count += 1
        reasons.append("legitimately_empty_inventory_unknown" if legit_empty_inventory else "empty_page_inventory")

    if decl_total is not None:
        if decl_total == 0 and not legit_empty_inventory:
            reasons.append("declared_total_pages_zero")
            contradictions.append("declared_total_pages_zero")
        elif decl_total != len(pages_by_id):
            refusals.append(
                "subset_presented_whole_refused"
                if (is_whole_claim and len(pages_by_id) < decl_total)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_pages_mismatch:{decl_total}!={len(pages_by_id)}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_pages")
        if is_whole_claim:
            contradictions.append("whole_scope_missing_pages_denominator")

    if claims is None:
        raw_claims: list[Any] = []
        missing_gate_count += 1
        reasons.append("missing_claims")
    elif not isinstance(claims, Sequence) or isinstance(claims, (str, bytes)):
        raise ClaimCitationAuditFailure("type_error", "claims must be a sequence or null")
    else:
        if len(claims) > eff_policy["max_claims"]:
            raise ClaimCitationAuditFailure("bound_error", f"claims count {len(claims)} exceeds max_claims={eff_policy['max_claims']}")
        raw_claims = list(claims)

    norm_claims = [_validate_claim(c, i, eff_policy) for i, c in enumerate(raw_claims)]
    norm_claims.sort(key=lambda item: (item[0]["page_id"], item[0]["claim_id"]))

    seen_claim_ids: set[str] = set()
    seen_claim_sem_keys: dict[tuple[str, str], str] = {}
    duplicate_claim_count = 0
    duplicate_citation_count = 0
    ghost_page_ref_count = 0
    ghost_source_ref_count = 0
    same_identity_auditor_count = 0
    non_blind_auditor_count = 0
    stale_cache_count = 0
    force_reaudit_count = 0
    payload_mismatch_claim_count = 0

    claim_audits: list[dict[str, Any]] = []
    page_stats: dict[str, dict[str, Any]] = {
        pid: {
            "obs": 0,
            "supported": 0,
            "drift": 0,
            "unsupported": 0,
            "broken_citation": 0,
            "uncited": 0,
            "unknown": 0,
            "blocked": False,
        }
        for pid in sorted(pages_by_id.keys())
    }

    for cl, c_unsealed, c_forged in norm_claims:
        cid = cl["claim_id"]
        pid = cl["page_id"]
        ctext = cl["claim_text"]
        red_cid, _ = _redact_text(cid)
        red_pid, _ = _redact_text(pid)

        if (
            _has_identifier_leak(cid)
            or _has_identifier_leak(pid)
            or _has_identifier_leak(ctext)
            or _has_identifier_leak(cl["author_id"])
        ):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_claim:{red_cid}")

        raw_cl_lbl = cl["declared_verdict_label"]
        if raw_cl_lbl is not None and _has_identifier_leak(raw_cl_lbl):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_claim_label:{red_cid}")
            raw_cl_lbl, _ = _redact_text(raw_cl_lbl)
        cl_lbl_norm = _norm_key(raw_cl_lbl) if raw_cl_lbl else None

        if cid in seen_claim_ids:
            duplicate_claim_count += 1
            refusals.append("duplicate_claim_refused")
            contradictions.append(f"duplicate_claim:{red_cid}")
            continue
        sem_key = (pid, _semantic_dedupe_key(ctext))
        if sem_key[1] and sem_key in seen_claim_sem_keys:
            duplicate_claim_count += 1
            refusals.append("duplicate_semantic_claim_refused")
            contradictions.append(f"duplicate_semantic_claim:{red_cid}:{seen_claim_sem_keys[sem_key]}")
            continue
        seen_claim_ids.add(cid)
        if sem_key[1]:
            seen_claim_sem_keys[sem_key] = red_cid

        computed_cdig = compute_text_digest(ctext)
        claim_refused = False
        claim_unknown = False
        findings: list[str] = []

        if c_unsealed:
            unsealed_record_count += 1
            claim_unknown = True
            reasons.append("unsealed_claim_record")
        if c_forged:
            claim_refused = True
            refusals.append("forged_claim_seal_refused")
            contradictions.append(f"forged_claim_seal:{red_cid}")
        if not _check_freshness(cl["recorded_at_utc"], f"claim.{red_cid}"):
            claim_unknown = True
        if eff_rid is not None and cl["run_id"] != eff_rid:
            claim_refused = True
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_claim:{red_cid}")
        if cl["claim_digest"] is None or cl["claim_digest"] != computed_cdig:
            claim_refused = True
            refusals.append("claim_digest_mismatch_refused")
            contradictions.append(f"claim_digest_mismatch:{red_cid}")

        if pid not in pages_by_id:
            ghost_page_ref_count += 1
            claim_refused = True
            refusals.append("ghost_page_id_refused")
            contradictions.append(f"ghost_page:{red_cid}:{red_pid}")
            claim_audits.append(
                {
                    "claim_id": red_cid,
                    "page_id": red_pid,
                    "claim_digest": computed_cdig,
                    "expected_citation_count": cl["expected_citation_count"] or 0,
                    "observed_citation_count": 0,
                    "citation_digests": [],
                    "citation_statuses": ["broken_citation"],
                    "verdict": "broken_citation",
                    "faithfulness_findings": ["ghost_page_id"],
                    "payload_shapes_derived": [],
                    "undeclared_payload_shapes": [],
                    "auditor_independent": False,
                    "auditor_blind": False,
                    "cache_status": "none",
                    "force_reaudited": False,
                    "overlap_bps": 0,
                    "absence_claimable": False,
                }
            )
            continue

        ps = page_stats[pid]
        ps["obs"] += 1
        page_obj = pages_by_id[pid]
        page_digest = page_obj["page_digest"]

        # Citation validation & cited text assembly.
        cits_raw = cl["citations"]
        citation_statuses: list[str] = []
        citation_digests: list[str] = []
        cited_line_texts: list[str] = []
        unique_cits = 0
        primary_source_digest: str | None = None
        primary_line_start: int | None = None
        primary_line_end: int | None = None
        has_broken_citation = False

        if cits_raw is None or len(cits_raw) == 0:
            findings.append("missing_citations")
        else:
            seen_cit_ids: set[str] = set()
            seen_cit_sem: set[tuple[str | None, str | None, int | None, int | None]] = set()
            for cit in cits_raw:
                cit_id = cit["citation_id"]
                if cit_id in seen_cit_ids:
                    duplicate_citation_count += 1
                    refusals.append("duplicate_citation_refused")
                    contradictions.append(f"duplicate_citation:{red_cid}:{_redact_text(cit_id)[0]}")
                    continue
                csem = (cit["source_id"], cit["file_path"], cit["line_start"], cit["line_end"])
                if csem in seen_cit_sem:
                    duplicate_citation_count += 1
                    refusals.append("duplicate_semantic_citation_refused")
                    contradictions.append(f"duplicate_semantic_citation:{red_cid}:{_redact_text(cit_id)[0]}")
                    continue
                seen_cit_ids.add(cit_id)
                seen_cit_sem.add(csem)
                unique_cits += 1

                if _has_identifier_leak(cit_id) or (cit["file_path"] and _has_identifier_leak(cit["file_path"])):
                    refusals.append("identifier_shaped_token_refused")
                    contradictions.append(f"identifier_shaped_citation:{red_cid}:{_redact_text(cit_id)[0]}")

                sid = cit["source_id"]
                fpath = cit["file_path"]
                ls = cit["line_start"]
                le = cit["line_end"]

                # Label-only citation missing source/file/line range.
                if sid is None or not fpath or ls is None or le is None:
                    has_broken_citation = True
                    citation_statuses.append("broken_citation")
                    findings.append("label_only_citation_missing_members")
                    continue
                if sid not in sources_by_id:
                    ghost_source_ref_count += 1
                    has_broken_citation = True
                    citation_statuses.append("broken_citation")
                    refusals.append("ghost_source_id_refused")
                    contradictions.append(f"ghost_source:{red_cid}:{_redact_text(sid)[0]}")
                    continue
                src = sources_by_id[sid]
                if src["source_digest"] is None or not _SHA256_RE.match(src["source_digest"]) or src["lines"] is None:
                    has_broken_citation = True
                    citation_statuses.append("broken_citation")
                    findings.append("label_only_source_missing_digest_or_lines")
                    continue
                re_sdig = compute_source_digest(src["lines"])
                if src["source_digest"] != re_sdig:
                    has_broken_citation = True
                    citation_statuses.append("broken_citation")
                    refusals.append("source_digest_mismatch_refused")
                    contradictions.append(f"source_digest_mismatch:{_redact_text(sid)[0]}")
                    continue
                if src["file_path"] is None or fpath != src["file_path"]:
                    has_broken_citation = True
                    citation_statuses.append("broken_citation")
                    findings.append("citation_file_path_mismatch")
                    continue
                nlines = len(src["lines"])
                if ls < 1 or le < ls or le > nlines:
                    has_broken_citation = True
                    citation_statuses.append("broken_citation")
                    findings.append("citation_line_range_out_of_bounds")
                    continue
                slice_lines = src["lines"][ls - 1 : le]
                cited_line_texts.extend(slice_lines)
                citation_digests.append(re_sdig)
                citation_statuses.append("ok")
                if primary_source_digest is None:
                    primary_source_digest = re_sdig
                    primary_line_start = ls
                    primary_line_end = le

        exp_cc = cl["expected_citation_count"]
        if exp_cc is None:
            claim_unknown = True
            reasons.append("missing_expected_citation_count")
        else:
            if exp_cc < eff_policy["min_expected_citations_per_claim"]:
                claim_refused = True
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"claim_expected_citations_below_floor:{red_cid}")
            if unique_cits != exp_cc:
                claim_unknown = True
                caveats.append(f"citation_inventory_mismatch:{red_cid}:obs={unique_cits}!=exp={exp_cc}")

        # Faithfulness derivation from claim text vs exact cited lines.
        cited_joined = "\n".join(cited_line_texts)
        derived_shapes = extract_payload_shapes(ctext)
        derived_shape_classes = sorted(derived_shapes.keys())
        undeclared_payload_shapes: list[str] = []
        overlap_bps = 0

        # Probe (d): author cannot weaken declared_payload_shapes below derived shapes.
        if cl["declared_payload_shapes"] is not None:
            missing_declared = sorted(set(derived_shape_classes) - set(cl["declared_payload_shapes"]))
            if missing_declared:
                claim_refused = True
                refusals.append("inventory_weakened_refused")
                contradictions.append(f"payload_shape_inventory_shrunk:{red_cid}:{','.join(missing_declared)}")

        if cits_raw is None or len(cits_raw) == 0:
            raw_verdict = "uncited"
        elif has_broken_citation:
            raw_verdict = "broken_citation"
        else:
            raw_verdict, faith_findings, _, undeclared_payload_shapes, overlap_bps = _reconcile_claim_against_lines(
                ctext, cited_joined, min_overlap_bps=eff_policy["min_overlap_bps"]
            )
            findings.extend(faith_findings)
            if undeclared_payload_shapes:
                payload_mismatch_claim_count += 1

        # Auditor independence & blindness check (recorded by shape).
        aud_env = cl["auditor_envelope"]
        aud_independent = False
        aud_blind = False
        if aud_env is None:
            claim_unknown = True
            reasons.append("missing_auditor_envelope")
            findings.append("missing_auditor_envelope")
        else:
            extra_keys = sorted(set(aud_env.keys()) - REQUIRED_AUDITOR_KEYS)
            missing_aud = sorted(REQUIRED_AUDITOR_KEYS - set(aud_env.keys()))
            if extra_keys:
                non_blind_auditor_count += 1
                claim_unknown = True
                refusals.append("auditor_not_blind_refused")
                contradictions.append(f"auditor_context_leak:{red_cid}:{','.join(extra_keys)}")
                findings.append("auditor_not_blind")
            else:
                aud_blind = True
            if missing_aud:
                claim_unknown = True
                findings.append("auditor_envelope_incomplete")
            else:
                aud_seal = aud_env.get("envelope_seal")
                if aud_seal is None:
                    unsealed_record_count += 1
                    claim_unknown = True
                    findings.append("unsealed_auditor_envelope")
                elif type(aud_seal) is not str or not aud_seal.startswith(AUDITOR_SEAL_PREFIX) or aud_seal != compute_auditor_seal(aud_env):
                    claim_refused = True
                    refusals.append("forged_auditor_seal_refused")
                    contradictions.append(f"forged_auditor_seal:{red_cid}")
                if aud_env.get("schema") != AUDITOR_ENVELOPE_SCHEMA or aud_env.get("claim_id") != cid:
                    claim_refused = True
                    refusals.append("auditor_binding_mismatch_refused")
                    contradictions.append(f"auditor_binding_mismatch:{red_cid}")
                aud_id = aud_env.get("auditor_id")
                env_author = aud_env.get("author_id")
                if type(aud_id) is not str or not _ID_RE.match(aud_id):
                    claim_unknown = True
                    findings.append("invalid_auditor_id")
                else:
                    if _has_identifier_leak(aud_id):
                        refusals.append("identifier_shaped_token_refused")
                        contradictions.append(f"identifier_shaped_auditor_id:{red_cid}")
                    if _norm_identity(aud_id) == _norm_identity(cl["author_id"]) or (
                        type(env_author) is str and _norm_identity(aud_id) == _norm_identity(env_author)
                    ):
                        same_identity_auditor_count += 1
                        claim_unknown = True
                        refusals.append("same_identity_auditor_refused")
                        contradictions.append(f"same_identity_auditor:{red_cid}")
                    else:
                        aud_independent = True
                if env_author != cl["author_id"]:
                    claim_refused = True
                    refusals.append("auditor_binding_mismatch_refused")
                    contradictions.append(f"auditor_author_mismatch:{red_cid}")
                if aud_env.get("claim_text") != ctext or list(aud_env.get("cited_lines") or []) != cited_line_texts:
                    if not has_broken_citation and cits_raw:
                        claim_refused = True
                        refusals.append("auditor_input_mismatch_refused")
                        contradictions.append(f"auditor_input_mismatch:{red_cid}")

        # Cache honesty check.
        cache_env = cl["cache_entry"]
        cache_status = "none"
        force_reaudited = False
        if cache_env is not None:
            unk_c = sorted(set(cache_env.keys()) - REQUIRED_CACHE_KEYS)
            miss_c = sorted(REQUIRED_CACHE_KEYS - set(cache_env.keys()))
            if unk_c or miss_c:
                claim_refused = True
                refusals.append("invalid_cache_entry_refused")
                contradictions.append(f"invalid_cache_entry:{red_cid}")
                cache_status = "invalid"
            else:
                c_seal = cache_env.get("cache_seal")
                if c_seal is None:
                    unsealed_record_count += 1
                    claim_unknown = True
                elif type(c_seal) is not str or not c_seal.startswith(CACHE_SEAL_PREFIX) or c_seal != compute_cache_seal(cache_env):
                    claim_refused = True
                    refusals.append("forged_cache_seal_refused")
                    contradictions.append(f"forged_cache_seal:{red_cid}")
                force_flag = _require_strict_bool(cache_env.get("force_reaudit"), f"cache_entry.force_reaudit[{red_cid}]")
                _check_freshness(str(cache_env.get("recorded_at_utc")), f"cache.{red_cid}")
                cache_match = (
                    cache_env.get("claim_id") == cid
                    and page_digest is not None
                    and cache_env.get("page_digest") == page_digest
                    and primary_source_digest is not None
                    and cache_env.get("source_digest") == primary_source_digest
                    and cache_env.get("line_start") == primary_line_start
                    and cache_env.get("line_end") == primary_line_end
                )
                if force_flag:
                    force_reaudited = True
                    force_reaudit_count += 1
                    cache_status = "force_reaudited"
                elif not cache_match:
                    stale_cache_count += 1
                    claim_unknown = True
                    cache_status = "stale_invalidated"
                    reasons.append("stale_cache_invalidated")
                    findings.append("stale_cache_digest_or_range_changed")
                else:
                    cache_status = "valid_hit"
                    if cache_env.get("cached_verdict") != raw_verdict:
                        claim_refused = True
                        refusals.append("cached_verdict_mismatch_refused")
                        contradictions.append(f"cached_verdict_mismatch:{red_cid}")

        # Determine final claim verdict (worst-first: broken/uncited/unsupported/unknown/drift/supported).
        if raw_verdict == "uncited":
            final_verdict = "uncited"
        elif raw_verdict == "broken_citation":
            final_verdict = "broken_citation"
        elif raw_verdict == "unsupported":
            final_verdict = "unsupported"
        elif raw_verdict == "unknown" or claim_unknown or not aud_independent or not aud_blind:
            final_verdict = "unknown"
        elif raw_verdict == "drift":
            final_verdict = "drift"
        else:
            final_verdict = "supported"

        # Claim-level declared label vs derived verdict contradiction.
        if cl_lbl_norm in SUPPORTED_CLAIM_LABELS and final_verdict != "supported":
            claim_refused = True
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"claim_label_contradicts_verdict:{red_cid}:{final_verdict}")
        elif cl_lbl_norm in DRIFT_CLAIM_LABELS and final_verdict in {"unsupported", "broken_citation", "uncited"}:
            claim_refused = True
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"claim_label_contradicts_verdict:{red_cid}:{final_verdict}")
        elif cl_lbl_norm in UNSUPPORTED_CLAIM_LABELS and final_verdict == "supported":
            claim_refused = True
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"claim_label_contradicts_verdict:{red_cid}:{final_verdict}")

        if claim_refused:
            ps["blocked"] = True
        ps[final_verdict] += 1

        claim_audits.append(
            {
                "claim_id": red_cid,
                "page_id": red_pid,
                "claim_digest": computed_cdig,
                "expected_citation_count": exp_cc if exp_cc is not None else 0,
                "observed_citation_count": unique_cits,
                "citation_digests": sorted(set(citation_digests)),
                "citation_statuses": citation_statuses,
                "verdict": final_verdict,
                "faithfulness_findings": sorted(set(findings)),
                "payload_shapes_derived": derived_shape_classes,
                "undeclared_payload_shapes": undeclared_payload_shapes,
                "auditor_independent": aud_independent,
                "auditor_blind": aud_blind,
                "cache_status": cache_status,
                "force_reaudited": force_reaudited,
                "overlap_bps": overlap_bps,
                "absence_claimable": False,
            }
        )

    # Per-page aggregation (worst-first).
    page_audits: list[dict[str, Any]] = []
    expected_claim_total = 0
    has_page_unknown = False
    has_page_drift = False
    has_page_blocked = False

    for pid in sorted(pages_by_id.keys()):
        p = pages_by_id[pid]
        ps = page_stats[pid]
        red_pid, _ = _redact_text(pid)
        pdig = p["page_digest"]
        ecc = p["expected_claim_count"]
        obs = ps["obs"]
        if ecc is not None:
            expected_claim_total += ecc
        label_only_page = pdig is None or not _SHA256_RE.match(pdig) or ecc is None
        if label_only_page:
            missing_gate_count += 1
            reasons.append("label_only_page_inventory")
            caveats.append(f"label_only_page:{red_pid}")
        if ecc is not None and ecc < eff_policy["min_expected_claims_per_page"]:
            ps["blocked"] = True
            refusals.append("inventory_weakened_refused")
            contradictions.append(f"page_expected_claims_below_floor:{red_pid}")

        inv_mismatch = (ecc is None) or (obs != ecc)
        if inv_mismatch:
            caveats.append(f"claim_inventory_mismatch:{red_pid}:obs={obs}!=exp={ecc}")
        if obs == 0:
            reasons.append("empty_observed_claims_on_page")

        if ps["blocked"] or ps["unsupported"] > 0 or ps["broken_citation"] > 0 or ps["uncited"] > 0:
            pver = "blocked_violation"
            has_page_blocked = True
        elif label_only_page or inv_mismatch or obs == 0 or ps["unknown"] > 0:
            pver = "unknown_incomplete"
            has_page_unknown = True
        elif ps["drift"] > 0:
            pver = "partial_drift"
            has_page_drift = True
        else:
            pver = "faithful_complete"

        page_audits.append(
            {
                "page_id": red_pid,
                "page_digest": pdig,
                "expected_claim_count": ecc if ecc is not None else 0,
                "observed_claim_count": obs,
                "supported_count": ps["supported"],
                "drift_count": ps["drift"],
                "unsupported_count": ps["unsupported"],
                "broken_citation_count": ps["broken_citation"],
                "uncited_count": ps["uncited"],
                "unknown_count": ps["unknown"],
                "inventory_mismatch": inv_mismatch,
                "page_verdict": pver,
                "absence_claimable": False,
            }
        )

    c_sup = sum(1 for ca in claim_audits if ca["verdict"] == "supported")
    c_drf = sum(1 for ca in claim_audits if ca["verdict"] == "drift")
    c_uns = sum(1 for ca in claim_audits if ca["verdict"] == "unsupported")
    c_brk = sum(1 for ca in claim_audits if ca["verdict"] == "broken_citation")
    c_unc = sum(1 for ca in claim_audits if ca["verdict"] == "uncited")
    c_unk = sum(1 for ca in claim_audits if ca["verdict"] == "unknown")

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or surface is None
        or eff_node is None
        or as_of_dt is None
        or corpus_inventory is None
        or claims is None
    )
    has_unknown_state = (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or len(pages_by_id) == 0
        or decl_total is None
        or decl_total == 0
        or has_page_unknown
        or c_unk > 0
        or stale_cache_count > 0
    )

    if refusals_sorted or has_page_blocked or c_uns > 0 or c_brk > 0 or c_unc > 0:
        verdict = "blocked_citation_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_unknown_state:
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_page_drift or c_drf > 0:
        verdict = "partial_drift"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        verdict = "faithful_complete"
        claim_blocked = False
        partial = False
        promotion_eligible = True

    if eff_label_norm in FAVOURABLE_LABELS and verdict != "faithful_complete":
        contradictions.append(f"favourable_label_{eff_label_norm}_contradicts_{verdict}")
        if "label_contradicts_shape_refused" not in refusals_sorted:
            refusals_sorted = sorted(set(refusals_sorted + ["label_contradicts_shape_refused"]))
            verdict = "blocked_citation_violation"
            claim_blocked = True
            partial = True
            promotion_eligible = False

    denom = {
        "declared_page_count": len(pages_by_id),
        "declared_total_pages": decl_total if decl_total is not None else 0,
        "expected_claim_total": expected_claim_total,
        "raw_claim_count": len(norm_claims),
        "unique_claim_count": len(claim_audits),
        "duplicate_claim_count": duplicate_claim_count,
        "duplicate_citation_count": duplicate_citation_count,
        "supported_count": c_sup,
        "drift_count": c_drf,
        "unsupported_count": c_uns,
        "broken_citation_count": c_brk,
        "uncited_count": c_unc,
        "unknown_count": c_unk,
        "ghost_page_ref_count": ghost_page_ref_count,
        "ghost_source_ref_count": ghost_source_ref_count,
        "same_identity_auditor_count": same_identity_auditor_count,
        "non_blind_auditor_count": non_blind_auditor_count,
        "stale_cache_count": stale_cache_count,
        "force_reaudit_count": force_reaudit_count,
        "payload_mismatch_claim_count": payload_mismatch_claim_count,
        "unsealed_record_count": unsealed_record_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "missing_gate_count": missing_gate_count,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="claim_citation_audit",
        candidate_verdict=verdict,
        records={"corpus_inventory": corpus_inventory, "claims": claims},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
        check_text_polarity=False,
        descriptive_fields=frozenset({"lines", "cited_lines"}),
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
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
        "page_audits": page_audits,
        "claim_audits": claim_audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_pages": decl_total,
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
        raise ClaimCitationAuditFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise ClaimCitationAuditFailure("missing_report_fields", f"report missing required key(s): {missing}")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise ClaimCitationAuditFailure("unknown_key", f"report contains unknown key(s): {unknown}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise ClaimCitationAuditFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")

    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVAL_SEAL_PREFIX) or seal != compute_evaluation_seal(report):
        raise ClaimCitationAuditFailure("forged_evaluation_seal", "evaluation_seal missing or does not match report body")

    eff_pol = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_pol):
        raise ClaimCitationAuditFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    verdict = report["verdict"]
    if verdict not in VERDICTS:
        raise ClaimCitationAuditFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["absence_claimable"] is not False:
        raise ClaimCitationAuditFailure("invariant_violation", "report.absence_claimable must be false")
    if report["live_probe_executed"] is not False:
        raise ClaimCitationAuditFailure("invariant_violation", "report.live_probe_executed must be false")
    if report["offline_records_only"] is not True or report["manifest_parsed_never_executed"] is not True:
        raise ClaimCitationAuditFailure("invariant_violation", "offline_records_only and manifest_parsed_never_executed must be true")
    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if type(report[bf]) is not bool:
            raise ClaimCitationAuditFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise ClaimCitationAuditFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in WIRED_SURFACES and report["surface"] != "unknown":
        raise ClaimCitationAuditFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise ClaimCitationAuditFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0, hi=100_000)

    seen_pids: set[str] = set()
    p_exp_total = 0
    for pa in report["page_audits"]:
        if not isinstance(pa, Mapping) or set(pa.keys()) != REQUIRED_PAGE_AUDIT_KEYS:
            raise ClaimCitationAuditFailure("missing_report_fields", "page_audit missing/unknown keys")
        if pa["absence_claimable"] is not False or pa["page_verdict"] not in PAGE_VERDICTS:
            raise ClaimCitationAuditFailure("invariant_violation", "page_audit invariant violated")
        if pa["page_id"] in seen_pids:
            raise ClaimCitationAuditFailure("rederivation_mismatch", "duplicate page_id in page_audits")
        seen_pids.add(pa["page_id"])
        p_exp_total += pa["expected_claim_count"]

    seen_cids: set[str] = set()
    counts = {v: 0 for v in CLAIM_VERDICTS}
    by_page: dict[str, dict[str, int]] = {}
    c_payload_mismatch = 0
    for ca in report["claim_audits"]:
        if not isinstance(ca, Mapping) or set(ca.keys()) != REQUIRED_CLAIM_AUDIT_KEYS:
            raise ClaimCitationAuditFailure("missing_report_fields", "claim_audit missing/unknown keys")
        if ca["absence_claimable"] is not False or ca["verdict"] not in CLAIM_VERDICTS:
            raise ClaimCitationAuditFailure("invariant_violation", "claim_audit invariant violated")
        if ca["claim_id"] in seen_cids:
            raise ClaimCitationAuditFailure("rederivation_mismatch", "duplicate claim_id in claim_audits")
        seen_cids.add(ca["claim_id"])
        if ca["verdict"] == "supported" and (
            ca["observed_citation_count"] <= 0
            or not ca["auditor_independent"]
            or not ca["auditor_blind"]
            or ca["undeclared_payload_shapes"]
        ):
            raise ClaimCitationAuditFailure("rederivation_mismatch", "supported claim_audit violates invariants")
        counts[ca["verdict"]] += 1
        if ca["undeclared_payload_shapes"]:
            c_payload_mismatch += 1
        if ca["page_id"] in seen_pids:
            rec = by_page.setdefault(ca["page_id"], {v: 0 for v in CLAIM_VERDICTS})
            rec[ca["verdict"]] += 1

    for pa in report["page_audits"]:
        rec = by_page.get(pa["page_id"], {v: 0 for v in CLAIM_VERDICTS})
        obs = sum(rec.values())
        if (
            pa["observed_claim_count"] != obs
            or pa["supported_count"] != rec["supported"]
            or pa["drift_count"] != rec["drift"]
            or pa["unsupported_count"] != rec["unsupported"]
            or pa["broken_citation_count"] != rec["broken_citation"]
            or pa["uncited_count"] != rec["uncited"]
            or pa["unknown_count"] != rec["unknown"]
        ):
            raise ClaimCitationAuditFailure("rederivation_mismatch", f"page_audit disagrees with claim_audits for {pa['page_id']!r}")

    if (
        len(report["page_audits"]) != denom["declared_page_count"]
        or denom["expected_claim_total"] != p_exp_total
        or len(report["claim_audits"]) != denom["unique_claim_count"]
        or denom["unique_claim_count"] + denom["duplicate_claim_count"] != denom["raw_claim_count"]
        or denom["supported_count"] != counts["supported"]
        or denom["drift_count"] != counts["drift"]
        or denom["unsupported_count"] != counts["unsupported"]
        or denom["broken_citation_count"] != counts["broken_citation"]
        or denom["uncited_count"] != counts["uncited"]
        or denom["unknown_count"] != counts["unknown"]
        or denom["payload_mismatch_claim_count"] != c_payload_mismatch
    ):
        raise ClaimCitationAuditFailure("rederivation_mismatch", "denominator disagrees with page_audits / claim_audits")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise ClaimCitationAuditFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if verdict == "faithful_complete":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["promotion_eligible"] is not True
            or report["is_stale"] is not False
            or report["surface"] not in WIRED_SURFACES
            or report["as_of_utc"] is None
            or report["refusals"]
            or report["declared_total_pages"] is None
            or report["declared_total_pages"] <= 0
            or report["declared_total_pages"] != denom["declared_page_count"]
            or denom["declared_page_count"] <= 0
            or denom["supported_count"] <= 0
            or denom["drift_count"] > 0
            or denom["unsupported_count"] > 0
            or denom["broken_citation_count"] > 0
            or denom["uncited_count"] > 0
            or denom["unknown_count"] > 0
            or denom["same_identity_auditor_count"] > 0
            or denom["non_blind_auditor_count"] > 0
            or denom["stale_cache_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or any(pa["page_verdict"] != "faithful_complete" for pa in report["page_audits"])
        ):
            raise ClaimCitationAuditFailure("rederivation_mismatch", "faithful_complete invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise ClaimCitationAuditFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )


def verify_claim_citation_audit(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    corpus_inventory: Mapping[str, Any] | None = None,
    claims: Sequence[Mapping[str, Any]] | None = None,
    reference_corpus: Mapping[str, Any] | None = None,
    declared_total_pages: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal summary/audit consistency, and re-derive from source records when supplied."""
    _verify_report_internal_consistency(report)
    if corpus_inventory is None and claims is None and reference_corpus is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise ClaimCitationAuditFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_claim_citation_audit(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        corpus_inventory=corpus_inventory,
        claims=claims,
        reference_corpus=reference_corpus,
        declared_total_pages=declared_total_pages if declared_total_pages is not None else report["declared_total_pages"],
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise ClaimCitationAuditFailure(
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
            raise ClaimCitationAuditFailure("type_error", "verify_source must be a mapping")
        v = verify_claim_citation_audit(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_claim_citation_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before projecting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"claim_citation_audit:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "cca_run_id", str(report["run_id"]))
    _add(subj, "cca_surface", str(report["surface"]))
    _add(subj, "cca_verdict", str(report["verdict"]))
    _add(subj, "cca_corpus_id", str(report["corpus_id"]))
    _add(subj, "cca_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "cca_partial", str(bool(report["partial"])).lower())
    _add(subj, "cca_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "cca_live_probe_executed", "false")
    for k in sorted(report["denominator"].keys()):
        _add(subj, f"cca_{k}", str(report["denominator"][k]))
    for pa in report["page_audits"]:
        psj = f"{subj}:page:{pa['page_id']}"
        _add(psj, "cca_page_verdict", str(pa["page_verdict"]))
        _add(psj, "cca_supported_count", str(pa["supported_count"]))
        _add(psj, "cca_drift_count", str(pa["drift_count"]))
        _add(psj, "cca_unsupported_count", str(pa["unsupported_count"]))
        _add(psj, "cca_broken_citation_count", str(pa["broken_citation_count"]))
        _add(psj, "cca_uncited_count", str(pa["uncited_count"]))
        _add(psj, "cca_page_absence_claimable", "false")
    for ca in report["claim_audits"]:
        csj = f"{subj}:claim:{ca['claim_id']}"
        _add(csj, "cca_claim_verdict", str(ca["verdict"]))
        _add(csj, "cca_auditor_independent", str(bool(ca["auditor_independent"])).lower())
        _add(csj, "cca_auditor_blind", str(bool(ca["auditor_blind"])).lower())
        _add(csj, "cca_cache_status", str(ca["cache_status"]))
        _add(csj, "cca_claim_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "cca_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "cca_contradiction", str(c))
    _add(subj, "cca_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "cca_export_verification", export_verification)
    _add(subj, "cca_absence_claimable", "false")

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
    proj["promotion_gate_passed"] = report["verdict"] == "faithful_complete" and report["promotion_eligible"]
    proj["has_citation_block"] = report["verdict"] == "blocked_citation_violation"
    proj["supported_count"] = d["supported_count"]
    proj["drift_count"] = d["drift_count"]
    proj["unsupported_count"] = d["unsupported_count"]
    proj["broken_citation_count"] = d["broken_citation_count"]
    proj["uncited_count"] = d["uncited_count"]
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="model_gateway", verify_source=verify_source)
    d = report["denominator"]
    proj["safe_to_claim_faithful"] = report["verdict"] == "faithful_complete" and not report["claim_blocked"]
    proj["drift_count"] = d["drift_count"]
    proj["unsupported_count"] = d["unsupported_count"]
    proj["uncited_count"] = d["uncited_count"]
    proj["unknown_count"] = d["unknown_count"]
    proj["must_disclose_drift_or_gap"] = bool(
        d["drift_count"] > 0
        or d["unsupported_count"] > 0
        or d["broken_citation_count"] > 0
        or d["uncited_count"] > 0
        or d["unknown_count"] > 0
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
    proj["same_identity_auditor_count"] = d["same_identity_auditor_count"]
    proj["non_blind_auditor_count"] = d["non_blind_auditor_count"]
    proj["stale_cache_count"] = d["stale_cache_count"]
    proj["ghost_page_ref_count"] = d["ghost_page_ref_count"]
    proj["ghost_source_ref_count"] = d["ghost_source_ref_count"]
    proj["unsealed_record_count"] = d["unsealed_record_count"]
    return proj
