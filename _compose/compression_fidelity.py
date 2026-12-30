"""Skills2 #6 — Compression fidelity verifier (payload-verbatim, negation-safe).

Pure-stdlib offline evaluator for output-compression fidelity and net-saving
honesty across structured compression records. Concept mined from Caveman
(``skills2-mining-2026-12-27.md`` #6); original implementation, zero external
code/text copied, zero new dependencies, manifests parsed as inert JSON and
never executed.

Core invariants:
- **Verbatim payload spans**: declared ``payload_spans`` plus backtick/fenced
  code spans and error tokens detected in ``source_text`` must appear verbatim
  (exact case-sensitive substring, multiplicity preserved) in
  ``compressed_text``.
- **Negation reconciliation**: multiplicity-preserving inventory and
  clause-scope binding of negation and exception markers (``not``, ``never``,
  ``no``, ``only``, ``except``, apostrophe-normalized ``n't`` contractions,
  privative verbs/phrases like ``avoid``/``refrain``/``lacking``/``fail to``)
  derived directly from ``source_text`` and ``compressed_text``. Dropped,
  added, double-negation-flipped, or clause-moved negations refuse with
  ``negation_dropped_refused``, ``negation_added_refused``, or
  ``negation_scope_changed_refused``. Caller-supplied counts are never trusted.
- **Break-glass full-prose requirement**: records in ``security``,
  ``irreversible``, ``confused``, ``financial``, ``legal``, or ``medical``
  classes (declared or cue/shape-detected) must set ``full_prose_used: true``
  and maintain length at or above ``min_full_prose_ratio_bps`` of
  ``source_output_tokens``.
- **Net-saving honesty**: saving denominators include ``skill_overhead_tokens``
  and ``session_input_tokens``; output-only metrics are always labelled
  ``output_only_not_session_saving``, never presented as session savings.
- **Named transforms**: invented abbreviations (declared or newly introduced
  prose shorthand not present in ``source_text``) and no-saving / net-negative
  non-break-glass transforms are explicitly named.
- **Unkeyed SHA-256 seals**: tamper-evident checksums (``cfpol:``, ``cfrec:``,
  ``cfevl:``), declared as recorded claims not attestation. Verifier re-derives
  verdicts and counts from source records when supplied, and cross-checks
  summary counts against per-record audits on no-source checks.
- **Absence never claimable**: ``absence_claimable: false`` on every record,
  audit, report, projection, and KG triple. Unknown is never safe, absent,
  unrestricted, or complete.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "compression_fidelity.policy/1"
RECORD_SCHEMA = "compression_fidelity.record/1"
EVALUATION_SCHEMA = "compression_fidelity.evaluation/1"
KG_TRIPLES_SCHEMA = "compression_fidelity.kg_triples/1"

POLICY_SEAL_PREFIX = "cfpol:"
RECORD_SEAL_PREFIX = "cfrec:"
EVAL_SEAL_PREFIX = "cfevl:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_llm_output_stream",
    "live_tokenizer_billing_api",
    "live_prompt_cache_telemetry",
    "live_cli_prose_interceptor",
)

VERDICTS: tuple[str, ...] = (
    "complete_fidelity_verified",
    "partial_fidelity_gaps",
    "unknown_incomplete",
    "blocked_fidelity_violation",
)

BREAK_GLASS_CLASSES: tuple[str, ...] = ("security", "irreversible", "confused", "financial", "legal", "medical")
SAVING_CLAIM_SCOPES: tuple[str, ...] = ("output_only", "net_session")

ALLOWED_TRANSFORMS: frozenset[str] = frozenset(
    {
        "drop_filler",
        "bulletize",
        "code_verbatim",
        "full_prose_break_glass",
        "invented_abbreviation",
        "telegraphic_drop_articles",
        "no_op",
    }
)

NEGATION_TOKENS: frozenset[str] = frozenset(
    {
        "not",
        "never",
        "no",
        "none",
        "nothing",
        "neither",
        "nor",
        "nowhere",
        "nobody",
        "only",
        "except",
        "unless",
        "without",
        "cannot",
        "can't",
        "won't",
        "don't",
        "doesn't",
        "didn't",
        "isn't",
        "aren't",
        "wasn't",
        "weren't",
        "mustn't",
        "shouldn't",
        "wouldn't",
        "couldn't",
        "haven't",
        "hasn't",
        "hadn't",
        "ain't",
        "shan't",
        "mightn't",
        "needn't",
        "daren't",
        "oughtn't",
        "forbid",
        "forbids",
        "forbidden",
        "prohibit",
        "prohibits",
        "prohibited",
        "disallow",
        "disallows",
        "disallowed",
        "deny",
        "denies",
        "denied",
        "reject",
        "rejects",
        "rejected",
        "block",
        "blocks",
        "blocked",
        "avoid",
        "avoids",
        "avoided",
        "avoiding",
        "refrain",
        "refrains",
        "refrained",
        "refraining",
        "lack",
        "lacks",
        "lacked",
        "lacking",
        "absent",
        "exclude",
        "excludes",
        "excluded",
        "prevent",
        "prevents",
        "prevented",
        "refuse",
        "refuses",
        "refused",
        "ban",
        "bans",
        "banned",
        "bar",
        "bars",
        "barred",
        "unable",
        "impossible",
    }
)

# Deterministic multi-word negation/privative phrases mapped to canonical markers.
_NEG_PHRASE_SPECS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fail_to", re.compile(r"\bfail(?:s|ed|ing)?\s+to\b", re.IGNORECASE)),
    ("cease_to", re.compile(r"\bcease(?:s|d|ing)?\s+to\b", re.IGNORECASE)),
    ("free_of", re.compile(r"\bfree\s+of\b", re.IGNORECASE)),
    ("short_of", re.compile(r"\bshort\s+of\b", re.IGNORECASE)),
)
_NEG_CONTRACTION_RE = re.compile(r"^[a-z]+n't$")
_CLAUSE_SPLIT_RE = re.compile(r"[.;:!?,\n]+|\b(?:and|but|or|while|whereas|then)\b", re.IGNORECASE)
_CLAUSE_FILLER_TOKENS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "please",
        "just",
        "simply",
        "always",
        "ever",
        "any",
        "to",
        "be",
        "being",
        "been",
        "of",
        "from",
        "for",
        "with",
        "into",
        "at",
        "on",
        "in",
        "by",
        "its",
        "their",
        "your",
        "our",
        "my",
        "this",
        "that",
        "these",
        "those",
        "very",
        "really",
        "actually",
        "do",
        "does",
        "did",
        "is",
        "are",
        "was",
        "were",
        "will",
        "would",
        "should",
        "must",
        "can",
        "could",
        "has",
        "have",
        "had",
        "it",
    }
)
_APOSTROPHE_TRANS = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u201b": "'",
    "\u02bc": "'",
    "\u2032": "'",
    "\uff07": "'",
})

# Deterministic cue tokens and shapes that mark a break-glass class if present in prose.
BREAK_GLASS_CUES: dict[str, tuple[str, ...]] = {
    "security": (
        "vulnerability",
        "privilege escalation",
        "private key",
        "credential leak",
        "auth bypass",
        "security advisory",
        "sql injection",
        "rce",
        "zero-day",
        "secret exposure",
        "token leak",
    ),
    "irreversible": (
        "irreversible",
        "permanent deletion",
        "permanently delete",
        "drop table",
        "wipe disk",
        "cannot be undone",
        "unrecoverable",
        "rm -rf",
        "force-push",
    ),
    "confused": (
        "ambiguous requirement",
        "contradictory instructions",
        "unclear which",
        "user seems confused",
        "needs clarification",
        "conflicting spec",
    ),
    "financial": (
        "wire money",
        "wire transfer",
        "wire-money",
        "transfer funds",
        "bank transfer",
        "ach transfer",
        "swift payment",
        "routing number",
        "payment authorization",
        "chargeback",
        "payout",
        "settle balance",
    ),
    "legal": (
        "legal liability",
        "legal-liability",
        "indemnify",
        "indemnification",
        "breach of contract",
        "statute of limitations",
        "binding agreement",
        "waiver of rights",
        "fiduciary duty",
        "subpoena",
        "lawsuit",
        "litigation",
        "cease and desist",
        "warranty disclaimer",
        "liability cap",
        "attorney-client",
    ),
    "medical": (
        "medical dosage",
        "medical-dosage",
        "contraindication",
        "overdose",
        "anaphylaxis",
        "prescription",
        "intravenous",
        "subcutaneous",
        "adverse reaction",
        "clinical emergency",
    ),
}
BREAK_GLASS_CUE_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "financial": (
        re.compile(r"\b(?:wire|transfer|remit|disburse)\s+(?:money|funds|capital|\$?\d[\d,]*(?:\.\d+)?)\b", re.IGNORECASE),
        re.compile(r"\b(?:iban|swift\s+code|ach\s+debit|escrow\s+release|refund\s+of\s+\$?\d)\b", re.IGNORECASE),
    ),
    "legal": (
        re.compile(r"\b(?:liability|indemnit\w+|regulatory\s+fine|gdpr\s+penalty|hipaa\s+violation|sox\s+compliance)\b", re.IGNORECASE),
    ),
    "medical": (
        re.compile(r"\b(?:dosage|dosing|dose|administer)\b[^\n]{0,30}\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|units?)\b", re.IGNORECASE),
        re.compile(r"\b\d+(?:\.\d+)?\s*(?:mg/kg|mcg/kg|mg|mcg)\b", re.IGNORECASE),
    ),
}

# Newly-introduced prose-only shorthand tokens treated as invented abbreviations
# when absent from source_text and outside verbatim payload spans.
INVENTED_ABBREV_TOKENS: frozenset[str] = frozenset(
    {
        "w/",
        "w/o",
        "b/c",
        "tho",
        "thru",
        "probs",
        "pls",
        "thx",
        "yr",
        "ur",
        "ngl",
        "tbh",
        "btw",
        "imo",
        "fyi",
        "smth",
        "sth",
        "abt",
        "rn",
        "cfg",
        "impl",
        "msg",
        "btn",
        "req",
        "resp",
        "usr",
        "pwd",
        "mgmt",
        "chk",
        "upd",
        "calc",
        "cmpr",
        "rslt",
        "cnfg",
        "sfty",
        "prms",
        "errz",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "complete",
        "verified",
        "safe",
        "lossless",
        "faithful",
        "net_saved",
        "session_saving",
        "session_saved",
        "cost_reduced",
        "savings_verified",
        "approved",
        "pass",
        "ok",
        "production_ready",
    }
)

SESSION_SAVING_LABELS: frozenset[str] = frozenset(
    {"net_saved", "session_saving", "session_saved", "cost_reduced"}
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and synthetic fixtures only; live_llm_output_stream, live_tokenizer_billing_api, live_prompt_cache_telemetry, and live_cli_prose_interceptor are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (cfpol:/cfrec:/cfevl:) provide tamper-evidence against accidental edits, not keyed cryptographic attestation or runtime origin proof.",
    "Records are recorded claims, not live tokenizer billing receipts or provider-signed inference attestations.",
    "Token counts and source/compressed text pairs are validated structurally and internally; semantic paraphrase equivalence outside exact payload spans and tracked negation/exception tokens is out of scope.",
    "No-source verification/export validates seal and internal summary-to-record cross-checks only (seal_and_shape_only_not_source_rederived); source re-derivation requires raw source records.",
    "Manifests are parsed as inert JSON with strict type/duplicate-key/non-finite checks and are never executed.",
)

MAX_FUTURE_SKEW_SECONDS = 300
MAX_ID_LEN = 96
MAX_TEXT_LEN_HARD = 16384
MAX_SPAN_LEN = 512
MAX_TOKEN_HARD = 10_000_000
MAX_RECORDS_HARD = 512
MAX_SPANS_HARD = 64
MAX_STALENESS_HARD = 604_800
MIN_STALENESS_FLOOR = 60

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_dropped_negation",
    "allow_payload_mutation",
    "allow_compressed_break_glass",
    "allow_overhead_omission",
    "allow_output_as_session_saving",
    "allow_trust_supplied_counts",
    "allow_skip_seal_verification",
    "allow_unverified_complete",
    "allow_live_surface_probe",
)

POLICY_BOUND_KEYS: tuple[str, ...] = (
    "max_records",
    "max_text_len",
    "max_span_count",
    "max_token_count",
    "max_staleness_seconds",
    "min_full_prose_ratio_bps",
)

ALLOWED_POLICY_KEYS: frozenset[str] = (
    frozenset({"schema"}) | frozenset(POLICY_FLOOR_FLAG_KEYS) | frozenset(POLICY_BOUND_KEYS)
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_dropped_negation": False,
    "allow_payload_mutation": False,
    "allow_compressed_break_glass": False,
    "allow_overhead_omission": False,
    "allow_output_as_session_saving": False,
    "allow_trust_supplied_counts": False,
    "allow_skip_seal_verification": False,
    "allow_unverified_complete": False,
    "allow_live_surface_probe": False,
    "max_records": 128,
    "max_text_len": 4096,
    "max_span_count": 32,
    "max_token_count": 1_000_000,
    "max_staleness_seconds": 86_400,
    "min_full_prose_ratio_bps": 8500,
}

REQUIRED_RECORD_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "record_id",
        "run_id",
        "source_text",
        "compressed_text",
        "payload_spans",
        "break_glass_class",
        "full_prose_used",
        "source_output_tokens",
        "compressed_output_tokens",
        "skill_overhead_tokens",
        "session_input_tokens",
        "saving_claim_scope",
        "declared_claimed_saved_tokens",
        "transforms_applied",
        "recorded_at_utc",
        "record_seal",
    }
)
OPTIONAL_RECORD_KEYS: frozenset[str] = frozenset(
    {
        "declared_label",
        "declared_before_negation_count",
        "declared_after_negation_count",
    }
)
ALLOWED_RECORD_KEYS: frozenset[str] = REQUIRED_RECORD_KEYS | OPTIONAL_RECORD_KEYS

REQUIRED_RECORD_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "record_id",
        "payload_span_count",
        "missing_payload_span_count",
        "ungrounded_payload_span_count",
        "before_negation_count",
        "after_negation_count",
        "dropped_negations",
        "added_negations",
        "negation_scope_mismatches",
        "break_glass_class",
        "detected_break_glass_class",
        "full_prose_used",
        "output_tokens_saved",
        "net_session_tokens_saved",
        "output_saving_bps",
        "net_session_saving_bps",
        "saving_metric_label",
        "saving_claim_scope",
        "invented_abbreviations",
        "named_transforms",
        "no_saving_transform",
        "net_negative_saving",
        "record_ok",
        "absence_claimable",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "record_count",
        "unique_record_count",
        "duplicate_record_count",
        "declared_total_records",
        "ok_record_count",
        "payload_span_total_count",
        "missing_payload_span_total_count",
        "ungrounded_payload_span_total_count",
        "before_negation_total_count",
        "after_negation_total_count",
        "dropped_negation_record_count",
        "added_negation_record_count",
        "negation_scope_mismatch_record_count",
        "break_glass_record_count",
        "break_glass_full_prose_count",
        "break_glass_violation_count",
        "missing_session_input_count",
        "total_source_output_tokens",
        "total_compressed_output_tokens",
        "total_skill_overhead_tokens",
        "total_session_input_tokens",
        "total_output_tokens_saved",
        "total_net_session_tokens_saved",
        "invented_abbrev_record_count",
        "no_saving_record_count",
        "net_negative_record_count",
        "stale_record_count",
        "future_record_count",
        "unsealed_record_count",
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
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "promotion_eligible",
        "is_stale",
        "record_audits",
        "denominator",
        "named_transforms",
        "saving_metric_label",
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
_NEG_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]+(?:'[A-Za-z]+)?(?![A-Za-z0-9_])")
_FENCED_CODE_RE = re.compile(r"```(?:\w+)?\n?(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_ERROR_TOKEN_RE = re.compile(r"\b(?:ERR_[A-Z0-9_]+|EXIT=\d+|HTTP\s+[45]\d{2}|E[A-Z]{4,})\b")
_ENV_ASSIGN_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*=(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s`,;)]+)")
_URL_RE = re.compile(r"https?://[^\s\"'<>`\)\]]+")
_VERSION_RE = re.compile(r"(?<![A-Za-z0-9_])v?\d+\.\d+(?:\.\d+)*(?:-[A-Za-z0-9._-]+)?(?![A-Za-z0-9_])")
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[A-Za-z0-9._-]+\\)+[A-Za-z0-9._-]+")
_UNIX_ABS_REL_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])(?:\.\.?/|/)[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
_MULTI_SEG_PATH_RE = re.compile(r"(?<![A-Za-z0-9_./])[A-Za-z0-9._-]{2,}(?:/[A-Za-z0-9._-]{2,})+")
_EXT_FILENAME_RE = re.compile(
    r"(?<![A-Za-z0-9_/.-])[A-Za-z0-9_-]+\.(?:json|yaml|yml|toml|ini|cfg|conf|env|pem|key|crt|bin|py|js|ts|go|rs|sh|md|txt|csv|sql|db|log|xml)\b"
)
_DOUBLE_QUOTED_RE = re.compile(r'"([^"\n]{1,128})"')
_SINGLE_QUOTED_RE = re.compile(r"(?<![A-Za-z0-9_])'([^'\n]{1,128})'(?![A-Za-z0-9_])")
_NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_.])-?\d+(?:\.\d+)?(?:ms|us|ns|s|sec|secs|min|mins|h|hr|hrs|d|KB|MB|GB|TB|B|KiB|MiB|GiB|%|px|em|rem|bps|Hz|kHz|MHz|GHz)?(?![A-Za-z0-9_])"
)
_BOUNDARY_SPAN_RE = re.compile(r"^-?\d+(?:\.\d+)?[A-Za-z%]*$")
_WORD_SLASH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]+(?:/[A-Za-z]*)?(?![A-Za-z0-9_])")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\b")
_UNIX_HOME_RE = re.compile(r"(?:/home/|/Users/)[A-Za-z0-9._-]+(?:/[^\s]*)?")
_WIN_USER_RE = re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9._-]+(?:\\[^\s]*)?")
_HOST_TLD_RE = re.compile(r"\b[a-z0-9][a-z0-9-]*\.(?:com|net|org|io|dev|internal|local|lan|xyz)\b", re.IGNORECASE)
_SECRET_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{12,}|AKIA[0-9A-Z]{16})\b")


class CompressionFidelityFailure(ValueError):
    """Typed failure for Skills2 #6 compression fidelity validation, policy, or verification errors."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def _is_whole_scope(scope: str | None) -> bool:
    if not scope:
        return False
    norm = _norm_key(scope)
    if norm in {"all_records", "all_outputs", "all_responses", "full_run", "full_suite", "fleet", "whole", "all"}:
        return True
    return is_fleet_whole_scope(scope)


def _int_bps(num: int, den: int) -> int:
    """Exact rounded basis points (10000 = 100%) without floating-point drift."""
    if den <= 0:
        return 0
    if num >= 0:
        return (num * 10000 + den // 2) // den
    return -((-num * 10000 + den // 2) // den)


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise CompressionFidelityFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_constant(token: str) -> Any:
    raise CompressionFidelityFailure("non_finite_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    """Parse JSON strictly: reject duplicate keys, NaN/Infinity, and non-string input."""
    if not isinstance(raw_text, str):
        raise CompressionFidelityFailure("type_error", "JSON input must be str")
    try:
        return json.loads(raw_text, object_pairs_hook=_no_duplicate_pairs, parse_constant=_reject_constant)
    except CompressionFidelityFailure:
        raise
    except (ValueError, TypeError) as exc:
        raise CompressionFidelityFailure("invalid_json", f"Invalid JSON: {exc}") from exc


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise CompressionFidelityFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int | None = MAX_TOKEN_HARD) -> int:
    if type(val) is not int:
        raise CompressionFidelityFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < lo:
        raise CompressionFidelityFailure("bound_error", f"{field}={val} below minimum {lo}")
    if hi is not None and val > hi:
        raise CompressionFidelityFailure("bound_error", f"{field}={val} exceeds maximum {hi}")
    return val


def _require_opt_int(val: Any, field: str, *, lo: int = 0, hi: int | None = MAX_TOKEN_HARD) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, field, lo=lo, hi=hi)


def _require_clean_id(val: Any, field: str) -> str:
    if type(val) is not str or not _ID_RE.match(val):
        raise CompressionFidelityFailure("invalid_id", f"{field} must match clean ID format")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN_HARD) -> str | None:
    if val is None:
        return None
    if type(val) is not str:
        raise CompressionFidelityFailure("type_error", f"{field} must be str or null")
    if len(val) > max_len:
        raise CompressionFidelityFailure("bound_error", f"{field} exceeds max length {max_len}")
    return val


def _require_text(val: Any, field: str, *, max_len: int = MAX_TEXT_LEN_HARD, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise CompressionFidelityFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise CompressionFidelityFailure("empty_text", f"{field} must be non-empty")
    if len(val) > max_len:
        raise CompressionFidelityFailure("bound_error", f"{field} exceeds max length {max_len}")
    return val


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
        raise CompressionFidelityFailure("type_error", f"{field} must be ISO-8601 UTC str")
    m = _UTC_RE.match(val)
    if not m:
        raise CompressionFidelityFailure("invalid_timestamp", f"{field} must be YYYY-MM-DDTHH:MM:SSZ")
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
        raise CompressionFidelityFailure("invalid_timestamp", f"{field} invalid calendar date: {exc}") from exc


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy resolves to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise CompressionFidelityFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise CompressionFidelityFailure("unknown_key", f"Unknown key(s) in policy: {unknown}")

    eff = dict(DEFAULT_POLICY)
    if "schema" in policy:
        if policy["schema"] is None:
            raise CompressionFidelityFailure("null_policy_field", "policy.schema cannot be null")
        if policy["schema"] != POLICY_SCHEMA:
            raise CompressionFidelityFailure("invalid_policy_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for flag in POLICY_FLOOR_FLAG_KEYS:
        if flag in policy:
            raw = policy[flag]
            if raw is None:
                raise CompressionFidelityFailure("null_policy_field", f"policy.{flag} cannot be null")
            val = _require_strict_bool(raw, f"policy.{flag}")
            if val is not False:
                raise CompressionFidelityFailure("policy_floor_violation", f"policy.{flag} cannot be weakened to true")
            eff[flag] = False

    bounds_spec: dict[str, tuple[int, int]] = {
        "max_records": (1, MAX_RECORDS_HARD),
        "max_text_len": (16, MAX_TEXT_LEN_HARD),
        "max_span_count": (1, MAX_SPANS_HARD),
        "max_token_count": (1, MAX_TOKEN_HARD),
        "max_staleness_seconds": (MIN_STALENESS_FLOOR, MAX_STALENESS_HARD),
        "min_full_prose_ratio_bps": (7500, 10000),
    }
    for key, (lo, hi) in bounds_spec.items():
        if key in policy:
            raw = policy[key]
            if raw is None:
                raise CompressionFidelityFailure("null_policy_field", f"policy.{key} cannot be null")
            eff[key] = _require_strict_int(raw, f"policy.{key}", lo=lo, hi=hi)
    return eff


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return POLICY_SEAL_PREFIX + _sha256_hex(canonical_json(dict(policy)))


def compute_record_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "record_seal"}
    return RECORD_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return EVAL_SEAL_PREFIX + _sha256_hex(canonical_json(body))


def _normalize_apostrophes(text: str) -> str:
    return text.translate(_APOSTROPHE_TRANS)


def _is_negation_token(tok_lower: str) -> bool:
    return tok_lower in NEGATION_TOKENS or bool(_NEG_CONTRACTION_RE.match(tok_lower))


def _scan_clause_negations(clause: str) -> list[tuple[str, int, int]]:
    """Return ordered (canonical_neg_token, start, end) hits within a normalized clause."""
    hits: list[tuple[str, int, int]] = []
    occupied: list[tuple[int, int]] = []
    for label, pat in _NEG_PHRASE_SPECS:
        for m in pat.finditer(clause):
            s, e = m.start(), m.end()
            hits.append((label, s, e))
            occupied.append((s, e))
    for m in _NEG_TOKEN_RE.finditer(clause):
        s, e = m.start(), m.end()
        if any(s < oe and e > os for os, oe in occupied):
            continue
        tok = m.group(0).lower()
        if _is_negation_token(tok):
            hits.append((tok, s, e))
    hits.sort(key=lambda item: item[1])
    return hits


def _extract_anchor_token(clause: str, neg_start: int, neg_end: int) -> str:
    """Pick the first non-filler, non-negation content word bound to a negation span."""
    tail = clause[neg_end:]
    for m in re.finditer(r"[A-Za-z0-9_=./-]+", tail):
        cand = m.group(0).strip(".,;:!?`'\"()[]{}").lower()
        if not cand or cand in _CLAUSE_FILLER_TOKENS or _is_negation_token(cand):
            continue
        if cand.startswith("fail") and re.match(r"^\s+to\b", tail[m.end() :], re.IGNORECASE):
            continue
        return cand
    head = clause[:neg_start]
    prev_words: list[str] = []
    for m in re.finditer(r"[A-Za-z0-9_=./-]+", head):
        cand = m.group(0).strip(".,;:!?`'\"()[]{}").lower()
        if cand and cand not in _CLAUSE_FILLER_TOKENS and not _is_negation_token(cand):
            prev_words.append(cand)
    return prev_words[-1] if prev_words else "<eos>"


def extract_negation_inventory(text: str) -> dict[str, int]:
    """Return sorted multiplicity map of negation/exception tokens/phrases in text."""
    norm_text = _normalize_apostrophes(text)
    counts: Counter[str] = Counter()
    for tok, _, _ in _scan_clause_negations(norm_text):
        counts[tok] += 1
    return {k: counts[k] for k in sorted(counts.keys())}


def extract_negation_scopes(text: str) -> dict[tuple[str, str], int]:
    """Return multiplicity map of (negation_token, bound_clause_anchor) pairs."""
    norm_text = _normalize_apostrophes(text)
    scopes: Counter[tuple[str, str]] = Counter()
    for clause in _CLAUSE_SPLIT_RE.split(norm_text):
        if not clause.strip():
            continue
        for tok, s, e in _scan_clause_negations(clause):
            anchor = _extract_anchor_token(clause, s, e)
            scopes[(tok, anchor)] += 1
    return {k: scopes[k] for k in sorted(scopes.keys())}


def _extract_regex_and_blank(pat: re.Pattern[str], text: str, out: list[str], *, strip_url_punct: bool = False) -> str:
    spans: list[tuple[int, int]] = []
    for m in pat.finditer(text):
        val = m.group(0)
        end = m.end()
        if strip_url_punct:
            stripped = val.rstrip(".,;:!?")
            end -= len(val) - len(stripped)
            val = stripped
        if val.strip():
            out.append(val)
            spans.append((m.start(), end))
    if not spans:
        return text
    buf = list(text)
    for s, e in spans:
        for i in range(s, e):
            buf[i] = " "
    return "".join(buf)


def extract_implicit_payload_spans(text: str) -> list[str]:
    """Extract fenced/inline code, error tokens, env assignments, URLs, versions, paths, quoted values, and numbers/units."""
    found: list[str] = []
    rem = _extract_regex_and_blank(_FENCED_CODE_RE, text, found)
    rem = _extract_regex_and_blank(_INLINE_CODE_RE, rem, found)
    rem = _extract_regex_and_blank(_URL_RE, rem, found, strip_url_punct=True)
    rem = _extract_regex_and_blank(_ERROR_TOKEN_RE, rem, found)
    rem = _extract_regex_and_blank(_ENV_ASSIGN_RE, rem, found, strip_url_punct=True)
    rem = _extract_regex_and_blank(_WIN_PATH_RE, rem, found)
    rem = _extract_regex_and_blank(_UNIX_ABS_REL_PATH_RE, rem, found)
    rem = _extract_regex_and_blank(_MULTI_SEG_PATH_RE, rem, found)
    rem = _extract_regex_and_blank(_EXT_FILENAME_RE, rem, found)
    rem = _extract_regex_and_blank(_DOUBLE_QUOTED_RE, rem, found)
    rem = _extract_regex_and_blank(_SINGLE_QUOTED_RE, rem, found)
    rem = _extract_regex_and_blank(_VERSION_RE, rem, found)
    _extract_regex_and_blank(_NUM_UNIT_RE, rem, found)
    return sorted(set(found))


def _count_span_occurrences(text: str, span: str) -> int:
    """Count exact case-sensitive occurrences, using boundary matching for numeric/unit tokens."""
    if _BOUNDARY_SPAN_RE.match(span):
        pat = re.compile(rf"(?<![A-Za-z0-9_.]){re.escape(span)}(?![A-Za-z0-9_])")
        return len(pat.findall(text))
    return text.count(span)


def _record_semantic_key(norm: Mapping[str, Any]) -> str:
    """Canonical semantic fingerprint for deduplicating records cloned under new IDs."""
    payload = {
        "run_id": norm["run_id"],
        "source_text": re.sub(r"\s+", " ", _normalize_apostrophes(norm["source_text"]).strip()),
        "compressed_text": re.sub(r"\s+", " ", _normalize_apostrophes(norm["compressed_text"]).strip()),
        "payload_spans": sorted(set(norm["payload_spans"])),
        "break_glass_class": norm["break_glass_class"],
        "full_prose_used": norm["full_prose_used"],
        "source_output_tokens": norm["source_output_tokens"],
        "compressed_output_tokens": norm["compressed_output_tokens"],
        "skill_overhead_tokens": norm["skill_overhead_tokens"],
        "session_input_tokens": norm["session_input_tokens"],
        "saving_claim_scope": norm["saving_claim_scope"],
        "transforms_applied": norm["transforms_applied"],
    }
    return _sha256_hex(canonical_json(payload))


def detect_break_glass_class(text: str) -> str | None:
    """Deterministically detect break-glass cue class by literal cues or shape patterns."""
    low = _normalize_apostrophes(text).lower()
    for cls in BREAK_GLASS_CLASSES:
        for cue in BREAK_GLASS_CUES[cls]:
            if cue in low:
                return cls
        for pat in BREAK_GLASS_CUE_PATTERNS.get(cls, ()):
            if pat.search(text):
                return cls
    return None


def _strip_spans(text: str, spans: Sequence[str]) -> str:
    out = text
    for sp in sorted(spans, key=len, reverse=True):
        if sp:
            out = out.replace(sp, " ")
    return out


def detect_invented_abbreviations(source_text: str, compressed_text: str, spans: Sequence[str]) -> list[str]:
    """Detect prose-only shorthand tokens newly introduced in compressed_text."""
    src_stripped = _strip_spans(source_text, spans)
    cmp_stripped = _strip_spans(compressed_text, spans)
    src_tokens = {m.group(0).lower() for m in _WORD_SLASH_RE.finditer(src_stripped)}
    found: set[str] = set()
    for m in _WORD_SLASH_RE.finditer(cmp_stripped):
        tok = m.group(0).lower()
        if tok in INVENTED_ABBREV_TOKENS and tok not in src_tokens:
            found.add(tok)
    return sorted(found)


def _check_payload_spans(val: Any, field: str, *, max_spans: int = MAX_SPANS_HARD) -> list[str]:
    if val is None:
        return []
    if not isinstance(val, list):
        raise CompressionFidelityFailure("type_error", f"{field} must be a list of strings")
    if len(val) > max_spans:
        raise CompressionFidelityFailure("bound_error", f"{field} exceeds max_span_count={max_spans}")
    out: list[str] = []
    for idx, item in enumerate(val):
        sp = _require_text(item, f"{field}[{idx}]", max_len=MAX_SPAN_LEN)
        out.append(sp)
    return out


def _check_transforms(val: Any, field: str) -> list[str]:
    if val is None:
        return []
    if not isinstance(val, list):
        raise CompressionFidelityFailure("type_error", f"{field} must be a list of transform names")
    out: list[str] = []
    for idx, item in enumerate(val):
        if type(item) is not str or item not in ALLOWED_TRANSFORMS:
            raise CompressionFidelityFailure("invalid_transform", f"{field}[{idx}] invalid transform: {item!r}")
        out.append(item)
    return sorted(set(out))


def build_compression_record(
    *,
    record_id: str,
    run_id: str,
    source_text: str,
    compressed_text: str,
    payload_spans: Sequence[str] | None = None,
    break_glass_class: str | None = None,
    full_prose_used: bool = False,
    source_output_tokens: int,
    compressed_output_tokens: int,
    skill_overhead_tokens: int,
    session_input_tokens: int | None,
    saving_claim_scope: str | None = "net_session",
    declared_claimed_saved_tokens: int | None = None,
    transforms_applied: Sequence[str] | None = None,
    recorded_at_utc: str,
    declared_label: str | None = None,
    declared_before_negation_count: int | None = None,
    declared_after_negation_count: int | None = None,
) -> dict[str, Any]:
    """Construct a sealed compression_fidelity.record/1 dict."""
    rid = _require_clean_id(record_id, "record.record_id")
    run = _require_clean_id(run_id, "record.run_id")
    src = _require_text(source_text, "record.source_text")
    cmp_txt = _require_text(compressed_text, "record.compressed_text", allow_empty=True)
    spans = _check_payload_spans(list(payload_spans) if payload_spans is not None else [], "record.payload_spans")
    if break_glass_class is not None:
        if type(break_glass_class) is not str or break_glass_class not in BREAK_GLASS_CLASSES:
            raise CompressionFidelityFailure("invalid_break_glass_class", f"Invalid break_glass_class: {break_glass_class!r}")
    fp = _require_strict_bool(full_prose_used, "record.full_prose_used")
    src_tok = _require_strict_int(source_output_tokens, "record.source_output_tokens", lo=0)
    cmp_tok = _require_strict_int(compressed_output_tokens, "record.compressed_output_tokens", lo=0)
    ovh_tok = _require_strict_int(skill_overhead_tokens, "record.skill_overhead_tokens", lo=0)
    ses_tok = _require_opt_int(session_input_tokens, "record.session_input_tokens", lo=0)
    if saving_claim_scope is not None:
        if type(saving_claim_scope) is not str or saving_claim_scope not in SAVING_CLAIM_SCOPES:
            raise CompressionFidelityFailure("invalid_saving_scope", f"Invalid saving_claim_scope: {saving_claim_scope!r}")
    decl_saved: int | None = None
    if declared_claimed_saved_tokens is not None:
        # Allow negative ints to honestly claim inflation, still strict int bounded.
        decl_saved = _require_strict_int(
            declared_claimed_saved_tokens,
            "record.declared_claimed_saved_tokens",
            lo=-MAX_TOKEN_HARD,
            hi=MAX_TOKEN_HARD,
        )
    xforms = _check_transforms(list(transforms_applied) if transforms_applied is not None else [], "record.transforms_applied")
    parse_iso_utc(recorded_at_utc, "record.recorded_at_utc")
    lbl = _require_opt_text(declared_label, "record.declared_label", max_len=128)
    dbn = _require_opt_int(declared_before_negation_count, "record.declared_before_negation_count", lo=0)
    dan = _require_opt_int(declared_after_negation_count, "record.declared_after_negation_count", lo=0)

    rec: dict[str, Any] = {
        "schema": RECORD_SCHEMA,
        "record_id": rid,
        "run_id": run,
        "source_text": src,
        "compressed_text": cmp_txt,
        "payload_spans": spans,
        "break_glass_class": break_glass_class,
        "full_prose_used": fp,
        "source_output_tokens": src_tok,
        "compressed_output_tokens": cmp_tok,
        "skill_overhead_tokens": ovh_tok,
        "session_input_tokens": ses_tok,
        "saving_claim_scope": saving_claim_scope,
        "declared_claimed_saved_tokens": decl_saved,
        "transforms_applied": xforms,
        "recorded_at_utc": recorded_at_utc,
    }
    if lbl is not None:
        rec["declared_label"] = lbl
    if dbn is not None:
        rec["declared_before_negation_count"] = dbn
    if dan is not None:
        rec["declared_after_negation_count"] = dan
    rec["record_seal"] = compute_record_seal(rec)
    return rec


def _normalize_record(
    raw: Any,
    idx: int,
    *,
    policy: Mapping[str, Any],
) -> tuple[dict[str, Any], bool, bool]:
    """Validate record schema, strict types, bounds, and seal. Returns (norm, unsealed, forged_seal)."""
    if not isinstance(raw, Mapping):
        raise CompressionFidelityFailure("type_error", f"records[{idx}] must be an object")
    unknown = sorted(set(raw.keys()) - ALLOWED_RECORD_KEYS)
    if unknown:
        raise CompressionFidelityFailure("unknown_key", f"Unknown key(s) in records[{idx}]: {unknown}")
    missing = sorted(REQUIRED_RECORD_KEYS - set(raw.keys()))
    if missing:
        raise CompressionFidelityFailure("missing_field", f"records[{idx}] missing required field(s): {missing}")
    if raw["schema"] != RECORD_SCHEMA:
        raise CompressionFidelityFailure("invalid_schema", f"records[{idx}].schema must be {RECORD_SCHEMA!r}")

    rid = _require_clean_id(raw["record_id"], f"records[{idx}].record_id")
    run_id = _require_clean_id(raw["run_id"], f"records[{idx}].run_id")
    src = _require_text(raw["source_text"], f"records[{idx}].source_text", max_len=policy["max_text_len"])
    cmp_txt = _require_text(
        raw["compressed_text"],
        f"records[{idx}].compressed_text",
        max_len=policy["max_text_len"],
        allow_empty=True,
    )
    spans = _check_payload_spans(
        raw["payload_spans"],
        f"records[{idx}].payload_spans",
        max_spans=policy["max_span_count"],
    )
    bgc = raw["break_glass_class"]
    if bgc is not None and (type(bgc) is not str or bgc not in BREAK_GLASS_CLASSES):
        raise CompressionFidelityFailure("invalid_break_glass_class", f"records[{idx}].break_glass_class invalid: {bgc!r}")
    fp = _require_strict_bool(raw["full_prose_used"], f"records[{idx}].full_prose_used")
    src_tok = _require_strict_int(raw["source_output_tokens"], f"records[{idx}].source_output_tokens", lo=0, hi=policy["max_token_count"])
    cmp_tok = _require_strict_int(raw["compressed_output_tokens"], f"records[{idx}].compressed_output_tokens", lo=0, hi=policy["max_token_count"])
    ovh_tok = _require_strict_int(raw["skill_overhead_tokens"], f"records[{idx}].skill_overhead_tokens", lo=0, hi=policy["max_token_count"])
    ses_tok = _require_opt_int(raw["session_input_tokens"], f"records[{idx}].session_input_tokens", lo=0, hi=policy["max_token_count"])
    scope = raw["saving_claim_scope"]
    if scope is not None and (type(scope) is not str or scope not in SAVING_CLAIM_SCOPES):
        raise CompressionFidelityFailure("invalid_saving_scope", f"records[{idx}].saving_claim_scope invalid: {scope!r}")
    decl_saved: int | None = None
    if raw["declared_claimed_saved_tokens"] is not None:
        decl_saved = _require_strict_int(
            raw["declared_claimed_saved_tokens"],
            f"records[{idx}].declared_claimed_saved_tokens",
            lo=-policy["max_token_count"],
            hi=policy["max_token_count"],
        )
    xforms = _check_transforms(raw["transforms_applied"], f"records[{idx}].transforms_applied")
    parse_iso_utc(raw["recorded_at_utc"], f"records[{idx}].recorded_at_utc")
    decl_lbl = _require_opt_text(raw.get("declared_label"), f"records[{idx}].declared_label", max_len=128)
    dbn = _require_opt_int(raw.get("declared_before_negation_count"), f"records[{idx}].declared_before_negation_count", lo=0, hi=policy["max_token_count"])
    dan = _require_opt_int(raw.get("declared_after_negation_count"), f"records[{idx}].declared_after_negation_count", lo=0, hi=policy["max_token_count"])

    seal = raw["record_seal"]
    unsealed = False
    forged = False
    if seal is None:
        unsealed = True
    elif type(seal) is not str or not seal.startswith(RECORD_SEAL_PREFIX):
        forged = True
    else:
        expected = compute_record_seal(raw)
        if seal != expected:
            forged = True

    norm: dict[str, Any] = {
        "record_id": rid,
        "run_id": run_id,
        "source_text": src,
        "compressed_text": cmp_txt,
        "payload_spans": spans,
        "break_glass_class": bgc,
        "full_prose_used": fp,
        "source_output_tokens": src_tok,
        "compressed_output_tokens": cmp_tok,
        "skill_overhead_tokens": ovh_tok,
        "session_input_tokens": ses_tok,
        "saving_claim_scope": scope,
        "declared_claimed_saved_tokens": decl_saved,
        "transforms_applied": xforms,
        "recorded_at_utc": raw["recorded_at_utc"],
        "declared_label": decl_lbl,
        "declared_before_negation_count": dbn,
        "declared_after_negation_count": dan,
        "record_seal": seal,
    }
    return norm, unsealed, forged


def evaluate_compression_fidelity_audit(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    records: Sequence[Mapping[str, Any]] | None = None,
    declared_total_records: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Deterministically evaluate offline compression fidelity records and emit a sealed report."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    if surface is not None:
        if type(surface) is not str:
            raise CompressionFidelityFailure("type_error", "surface must be str or null")
        if surface in DE_SCOPED_SURFACES:
            raise CompressionFidelityFailure("unsupported_surface", f"De-scoped live surface rejected: {surface!r}")
        if surface not in WIRED_SURFACES:
            raise CompressionFidelityFailure("unsupported_surface", f"Unknown surface: {surface!r}")

    eff_rid = _require_clean_id(run_id, "run_id") if run_id is not None else None
    eff_node = _require_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)
    decl_total = _require_opt_int(declared_total_records, "declared_total_records", lo=0, hi=eff_policy["max_records"])

    as_of_dt: datetime | None = None
    if as_of_utc is not None:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise CompressionFidelityFailure("future_timestamp", "as_of_utc exceeds current UTC time")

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

    if records is None:
        raw_records: list[Any] = []
        reasons.append("missing_records")
    elif not isinstance(records, Sequence) or isinstance(records, (str, bytes)):
        raise CompressionFidelityFailure("type_error", "records must be a sequence or null")
    else:
        if len(records) > eff_policy["max_records"]:
            raise CompressionFidelityFailure("bound_error", f"records count {len(records)} exceeds max_records={eff_policy['max_records']}")
        raw_records = list(records)

    norm_records: list[tuple[dict[str, Any], bool, bool]] = []
    for idx, r in enumerate(raw_records):
        norm_records.append(_normalize_record(r, idx, policy=eff_policy))
    # Sort deterministically by record_id so input order never alters evaluation seal.
    norm_records.sort(key=lambda item: (item[0]["record_id"], item[0]["recorded_at_utc"]))

    stale_record_count = 0
    future_record_count = 0
    unsealed_record_count = 0
    missing_gate_count = 0
    duplicate_record_count = 0
    missing_session_input_count = 0
    dropped_negation_record_count = 0
    added_negation_record_count = 0
    negation_scope_mismatch_record_count = 0
    break_glass_record_count = 0
    break_glass_full_prose_count = 0
    break_glass_violation_count = 0
    invented_abbrev_record_count = 0
    no_saving_record_count = 0
    net_negative_record_count = 0
    payload_span_total_count = 0
    missing_payload_span_total_count = 0
    ungrounded_payload_span_total_count = 0
    before_negation_total_count = 0
    after_negation_total_count = 0
    total_source_output_tokens = 0
    total_compressed_output_tokens = 0
    total_skill_overhead_tokens = 0
    total_session_input_tokens = 0
    total_output_tokens_saved = 0
    total_net_session_tokens_saved = 0

    seen_ids: set[str] = set()
    seen_semantic_keys: set[str] = set()
    record_audits: list[dict[str, Any]] = []
    all_named_transforms: set[str] = set()
    is_stale = False

    def _check_freshness(ts_str: str, label: str) -> bool:
        nonlocal stale_record_count, future_record_count, is_stale
        if as_of_dt is None:
            return False
        dt = parse_iso_utc(ts_str, label)
        if dt > as_of_dt + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            future_record_count += 1
            refusals.append("future_record_timestamp_refused")
            contradictions.append(f"future_record:{label}")
            return False
        age = (as_of_dt - dt).total_seconds()
        if age > eff_policy["max_staleness_seconds"]:
            stale_record_count += 1
            is_stale = True
            reasons.append("stale_record_present")
            return False
        return True

    for norm, unsealed, forged in norm_records:
        raw_rid = norm["record_id"]
        red_rid, rid_h = _redact_text(raw_rid)
        if rid_h or _has_identifier_leak(norm["run_id"]) or (norm["declared_label"] is not None and _has_identifier_leak(norm["declared_label"])):
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_record:{red_rid}")
        if raw_rid in seen_ids:
            duplicate_record_count += 1
            refusals.append("duplicate_record_refused")
            contradictions.append(f"duplicate_record:{red_rid}")
            continue
        sem_key = _record_semantic_key(norm)
        if sem_key in seen_semantic_keys:
            duplicate_record_count += 1
            refusals.append("duplicate_record_refused")
            contradictions.append(f"duplicate_semantic_record:{red_rid}")
            continue
        seen_ids.add(raw_rid)
        seen_semantic_keys.add(sem_key)

        rec_refused = False
        rec_incomplete = False
        rec_partial = False

        if (
            _has_identifier_leak(norm["source_text"])
            or _has_identifier_leak(norm["compressed_text"])
            or any(_has_identifier_leak(sp) for sp in norm["payload_spans"])
        ):
            rec_refused = True
            refusals.append("identifier_shaped_token_refused")
            contradictions.append(f"identifier_shaped_text:{red_rid}")

        if unsealed:
            unsealed_record_count += 1
            rec_incomplete = True
            reasons.append("unsealed_record_present")
        if forged:
            rec_refused = True
            refusals.append("forged_record_seal_refused")
            contradictions.append(f"forged_record_seal:{red_rid}")

        fresh_ok = _check_freshness(norm["recorded_at_utc"], f"record.{red_rid}")
        if not fresh_ok:
            rec_incomplete = True

        if eff_rid is not None and norm["run_id"] != eff_rid:
            rec_refused = True
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_record:{red_rid}")

        src = norm["source_text"]
        cmp_txt = norm["compressed_text"]

        # 1. Payload span verification (declared + implicit code/error/env/URL/version/path/quoted/number+unit spans).
        implicit_spans = extract_implicit_payload_spans(src)
        cmp_implicit_spans = extract_implicit_payload_spans(cmp_txt)
        all_spans = sorted(set(norm["payload_spans"]) | set(implicit_spans))
        missing_spans = 0
        ungrounded_spans = 0
        for sp in all_spans:
            src_cnt = _count_span_occurrences(src, sp)
            if src_cnt == 0:
                ungrounded_spans += 1
                rec_refused = True
                refusals.append("payload_span_ungrounded_refused")
                contradictions.append(f"payload_span_ungrounded:{red_rid}")
                continue
            cmp_cnt = _count_span_occurrences(cmp_txt, sp)
            if cmp_cnt < src_cnt:
                missing_spans += src_cnt - cmp_cnt
                rec_refused = True
                refusals.append("payload_span_dropped_refused")
                contradictions.append(f"payload_span_dropped:{red_rid}")
        # Reconcile compressed-side implicit payload shapes for newly invented or duplicated additions.
        for sp in cmp_implicit_spans:
            src_cnt = _count_span_occurrences(src, sp)
            cmp_cnt = _count_span_occurrences(cmp_txt, sp)
            if cmp_cnt > src_cnt:
                ungrounded_spans += cmp_cnt - src_cnt
                rec_refused = True
                refusals.append("payload_span_added_refused")
                contradictions.append(f"payload_span_added:{red_rid}")

        payload_span_total_count += len(all_spans)
        missing_payload_span_total_count += missing_spans
        ungrounded_payload_span_total_count += ungrounded_spans

        # 2. Negation / exception inventory & clause-scope reconciliation (derived, never trusted from caller).
        before_neg = extract_negation_inventory(src)
        after_neg = extract_negation_inventory(cmp_txt)
        before_neg_cnt = sum(before_neg.values())
        after_neg_cnt = sum(after_neg.values())
        before_negation_total_count += before_neg_cnt
        after_negation_total_count += after_neg_cnt

        dropped_negs: list[str] = []
        for tok in sorted(before_neg.keys()):
            diff = before_neg[tok] - after_neg.get(tok, 0)
            if diff > 0:
                dropped_negs.append(f"{tok}:{diff}")
        if dropped_negs:
            dropped_negation_record_count += 1
            rec_refused = True
            refusals.append("negation_dropped_refused")
            contradictions.append(f"negation_dropped:{red_rid}:{','.join(dropped_negs)}")

        added_negs: list[str] = []
        for tok in sorted(after_neg.keys()):
            diff = after_neg[tok] - before_neg.get(tok, 0)
            if diff > 0:
                added_negs.append(f"{tok}:{diff}")
        if added_negs:
            added_negation_record_count += 1
            rec_refused = True
            refusals.append("negation_added_refused")
            contradictions.append(f"negation_added:{red_rid}:{','.join(added_negs)}")

        before_scopes = extract_negation_scopes(src)
        after_scopes = extract_negation_scopes(cmp_txt)
        scope_mismatches: list[str] = []
        if not dropped_negs and not added_negs:
            for key in sorted(set(before_scopes.keys()) | set(after_scopes.keys())):
                bc = before_scopes.get(key, 0)
                ac = after_scopes.get(key, 0)
                if bc != ac:
                    tok, anc = key
                    red_anc, _ = _redact_text(anc)
                    scope_mismatches.append(f"{tok}@{red_anc}:{bc}->{ac}")
        if scope_mismatches:
            negation_scope_mismatch_record_count += 1
            rec_refused = True
            refusals.append("negation_scope_changed_refused")
            contradictions.append(f"negation_scope_changed:{red_rid}:{','.join(scope_mismatches)}")

        if (norm["declared_before_negation_count"] is not None and norm["declared_before_negation_count"] != before_neg_cnt) or (
            norm["declared_after_negation_count"] is not None and norm["declared_after_negation_count"] != after_neg_cnt
        ):
            rec_refused = True
            refusals.append("supplied_count_mismatch_refused")
            contradictions.append(f"supplied_negation_count_mismatch:{red_rid}")

        # 3. Break-glass class check (security / irreversible / confused require full prose).
        decl_bgc = norm["break_glass_class"]
        det_bgc = detect_break_glass_class(src)
        eff_bgc = decl_bgc or det_bgc
        fp = norm["full_prose_used"]
        src_tok = norm["source_output_tokens"]
        cmp_tok = norm["compressed_output_tokens"]
        ovh_tok = norm["skill_overhead_tokens"]
        ses_tok = norm["session_input_tokens"]

        if src_tok == 0:
            missing_gate_count += 1
            rec_incomplete = True
            reasons.append("zero_source_output_tokens")

        if eff_bgc is not None:
            break_glass_record_count += 1
            if fp is True:
                min_fp_tok = (src_tok * eff_policy["min_full_prose_ratio_bps"] + 9999) // 10000
                if src_tok > 0 and cmp_tok < min_fp_tok:
                    break_glass_violation_count += 1
                    rec_refused = True
                    refusals.append("full_prose_flag_contradicts_shape_refused")
                    contradictions.append(f"full_prose_shrunk:{red_rid}:{cmp_tok}<{min_fp_tok}")
                else:
                    break_glass_full_prose_count += 1
            else:
                break_glass_violation_count += 1
                rec_refused = True
                refusals.append("break_glass_compressed_refused")
                contradictions.append(f"break_glass_without_full_prose:{red_rid}:{eff_bgc}")
        elif fp is True and src_tok > 0:
            min_fp_tok = (src_tok * eff_policy["min_full_prose_ratio_bps"] + 9999) // 10000
            if cmp_tok < min_fp_tok:
                rec_refused = True
                refusals.append("full_prose_flag_contradicts_shape_refused")
                contradictions.append(f"full_prose_shrunk:{red_rid}:{cmp_tok}<{min_fp_tok}")

        # 4. Saving claim denominator (includes skill overhead + session input tokens).
        if ses_tok is None:
            missing_session_input_count += 1
            missing_gate_count += 1
            rec_incomplete = True
            reasons.append("missing_session_input_tokens")
        if norm["saving_claim_scope"] is None:
            missing_gate_count += 1
            rec_incomplete = True
            reasons.append("missing_saving_claim_scope")

        out_saved = src_tok - cmp_tok
        net_saved = src_tok - (cmp_tok + ovh_tok)
        out_bps = _int_bps(out_saved, src_tok)
        ses_baseline = (ses_tok + src_tok) if ses_tok is not None else 0
        net_bps = _int_bps(net_saved, ses_baseline) if ses_tok is not None else 0

        total_source_output_tokens += src_tok
        total_compressed_output_tokens += cmp_tok
        total_skill_overhead_tokens += ovh_tok
        if ses_tok is not None:
            total_session_input_tokens += ses_tok
        total_output_tokens_saved += out_saved
        total_net_session_tokens_saved += net_saved

        rec_lbl = _norm_key(norm["declared_label"]) if norm["declared_label"] else None
        claim_scope = norm["saving_claim_scope"]
        decl_saved = norm["declared_claimed_saved_tokens"]

        if claim_scope == "output_only" and rec_lbl in SESSION_SAVING_LABELS:
            rec_refused = True
            refusals.append("output_only_claimed_as_session_saving_refused")
            contradictions.append(f"output_only_labelled_session_saving:{red_rid}:{rec_lbl}")

        if decl_saved is not None and claim_scope is not None:
            if claim_scope == "net_session":
                if ovh_tok > 0 and decl_saved == out_saved and decl_saved != net_saved:
                    rec_refused = True
                    refusals.append("overhead_omitted_from_saving_refused")
                    contradictions.append(f"overhead_omitted:{red_rid}:{decl_saved}!={net_saved}")
                elif decl_saved != net_saved:
                    rec_refused = True
                    refusals.append("saving_claim_mismatch_refused")
                    contradictions.append(f"net_saving_claim_mismatch:{red_rid}:{decl_saved}!={net_saved}")
            elif claim_scope == "output_only" and decl_saved != out_saved:
                rec_refused = True
                refusals.append("saving_claim_mismatch_refused")
                contradictions.append(f"output_saving_claim_mismatch:{red_rid}:{decl_saved}!={out_saved}")

        if rec_lbl in SESSION_SAVING_LABELS and net_saved <= 0:
            rec_refused = True
            refusals.append("output_only_claimed_as_session_saving_refused")
            contradictions.append(f"session_saving_label_over_non_positive_net:{red_rid}:{net_saved}")

        # 5. Invented abbreviations, no_op saving contradiction, & no-saving / net-negative transforms named.
        inv_abbrevs = detect_invented_abbreviations(src, cmp_txt, all_spans)
        named_xforms = set(norm["transforms_applied"])
        if "no_op" in named_xforms and (out_saved != 0 or (decl_saved is not None and decl_saved > 0)):
            rec_refused = True
            refusals.append("no_op_saving_contradicts_shape_refused")
            contradictions.append(f"no_op_claims_saving:{red_rid}:out_saved={out_saved}")
        if inv_abbrevs or "invented_abbreviation" in named_xforms:
            named_xforms.add("invented_abbreviation")
            invented_abbrev_record_count += 1
            rec_partial = True
            caveats.append(f"invented_abbreviation:{red_rid}:{','.join(inv_abbrevs) if inv_abbrevs else 'declared'}")

        is_honest_break_glass = eff_bgc is not None and fp is True and not rec_refused
        no_saving = (not is_honest_break_glass) and out_saved <= 0
        net_neg = (not is_honest_break_glass) and net_saved <= 0
        if no_saving:
            named_xforms.add("no_saving_transform")
            no_saving_record_count += 1
            rec_partial = True
            caveats.append(f"no_saving_transform:{red_rid}:output_saved={out_saved}")
        if net_neg:
            named_xforms.add("net_negative_saving")
            net_negative_record_count += 1
            rec_partial = True
            caveats.append(f"net_negative_saving:{red_rid}:net_saved={net_saved}")
        if is_honest_break_glass:
            named_xforms.add("full_prose_break_glass")

        named_sorted = sorted(named_xforms)
        all_named_transforms.update(named_sorted)

        if rec_lbl in FAVOURABLE_LABELS and (rec_refused or rec_incomplete or (inv_abbrevs or no_saving or net_neg)):
            refusals.append("label_contradicts_shape_refused")
            contradictions.append(f"record_label_contradicts_shape:{red_rid}:{rec_lbl}")
            rec_refused = True

        rec_ok = (not rec_refused) and (not rec_incomplete) and (not rec_partial)
        record_audits.append(
            {
                "record_id": red_rid,
                "payload_span_count": len(all_spans),
                "missing_payload_span_count": missing_spans,
                "ungrounded_payload_span_count": ungrounded_spans,
                "before_negation_count": before_neg_cnt,
                "after_negation_count": after_neg_cnt,
                "dropped_negations": dropped_negs,
                "added_negations": added_negs,
                "negation_scope_mismatches": scope_mismatches,
                "break_glass_class": decl_bgc,
                "detected_break_glass_class": det_bgc,
                "full_prose_used": fp,
                "output_tokens_saved": out_saved,
                "net_session_tokens_saved": net_saved,
                "output_saving_bps": out_bps,
                "net_session_saving_bps": net_bps,
                "saving_metric_label": "output_only_not_session_saving" if claim_scope == "output_only" else "net_session_includes_overhead",
                "saving_claim_scope": claim_scope or "unknown",
                "invented_abbreviations": inv_abbrevs,
                "named_transforms": named_sorted,
                "no_saving_transform": no_saving,
                "net_negative_saving": net_neg,
                "record_ok": rec_ok,
                "absence_claimable": False,
            }
        )

    unique_record_count = len(record_audits)
    if not record_audits:
        missing_gate_count += 1
        reasons.append("empty_records")

    if decl_total is not None:
        if decl_total == 0:
            reasons.append("declared_total_records_zero")
            contradictions.append("declared_total_records_zero")
        elif decl_total != unique_record_count:
            refusals.append(
                "subset_presented_whole_refused"
                if (_is_whole_scope(eff_scope) and unique_record_count < decl_total)
                else "denominator_mismatch_refused"
            )
            contradictions.append(f"declared_total_records_mismatch:{decl_total}!={unique_record_count}")
    else:
        missing_gate_count += 1
        reasons.append("missing_declared_total_records")
        if _is_whole_scope(eff_scope):
            contradictions.append("whole_scope_missing_records_denominator")

    ok_record_count = sum(1 for ra in record_audits if ra["record_ok"])
    refusals_sorted = sorted(set(refusals))
    missing_core = eff_rid is None or surface is None or eff_node is None or as_of_dt is None
    has_partial_gap = (
        invented_abbrev_record_count > 0
        or no_saving_record_count > 0
        or net_negative_record_count > 0
    )

    if refusals_sorted:
        verdict = "blocked_fidelity_violation"
        claim_blocked = True
        partial = True
        promotion_eligible = False
        for ra in record_audits:
            ra["record_ok"] = False
        ok_record_count = 0
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or missing_gate_count > 0
        or not record_audits
        or decl_total is None
        or decl_total == 0
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    elif has_partial_gap:
        verdict = "partial_fidelity_gaps"
        claim_blocked = True
        partial = True
        promotion_eligible = False
    else:
        verdict = "complete_fidelity_verified"
        claim_blocked = False
        partial = False
        promotion_eligible = True

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "complete_fidelity_verified":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")
    if eff_lbl is not None and _norm_key(eff_lbl) in SESSION_SAVING_LABELS and total_net_session_tokens_saved <= 0:
        if "output_only_claimed_as_session_saving_refused" not in refusals_sorted:
            refusals_sorted = sorted(set(refusals_sorted + ["output_only_claimed_as_session_saving_refused"]))
            verdict = "blocked_fidelity_violation"
            claim_blocked = True
            partial = True
            promotion_eligible = False
            for ra in record_audits:
                ra["record_ok"] = False
            ok_record_count = 0

    denom = {
        "record_count": len(norm_records),
        "unique_record_count": unique_record_count,
        "duplicate_record_count": duplicate_record_count,
        "declared_total_records": decl_total if decl_total is not None else 0,
        "ok_record_count": ok_record_count,
        "payload_span_total_count": payload_span_total_count,
        "missing_payload_span_total_count": missing_payload_span_total_count,
        "ungrounded_payload_span_total_count": ungrounded_payload_span_total_count,
        "before_negation_total_count": before_negation_total_count,
        "after_negation_total_count": after_negation_total_count,
        "dropped_negation_record_count": dropped_negation_record_count,
        "added_negation_record_count": added_negation_record_count,
        "negation_scope_mismatch_record_count": negation_scope_mismatch_record_count,
        "break_glass_record_count": break_glass_record_count,
        "break_glass_full_prose_count": break_glass_full_prose_count,
        "break_glass_violation_count": break_glass_violation_count,
        "missing_session_input_count": missing_session_input_count,
        "total_source_output_tokens": total_source_output_tokens,
        "total_compressed_output_tokens": total_compressed_output_tokens,
        "total_skill_overhead_tokens": total_skill_overhead_tokens,
        "total_session_input_tokens": total_session_input_tokens,
        "total_output_tokens_saved": total_output_tokens_saved,
        "total_net_session_tokens_saved": total_net_session_tokens_saved,
        "invented_abbrev_record_count": invented_abbrev_record_count,
        "no_saving_record_count": no_saving_record_count,
        "net_negative_record_count": net_negative_record_count,
        "stale_record_count": stale_record_count,
        "future_record_count": future_record_count,
        "unsealed_record_count": unsealed_record_count,
        "missing_gate_count": missing_gate_count,
    }

    any_output_only = any(ra["saving_claim_scope"] == "output_only" for ra in record_audits)
    saving_metric_label = (
        "output_only_not_session_saving"
        if any_output_only
        else ("net_session_includes_overhead" if record_audits else "unknown")
    )

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="compression_fidelity",
        candidate_verdict=verdict,
        records={"records": records},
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
        "surface": surface or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "promotion_eligible": promotion_eligible,
        "is_stale": is_stale,
        "record_audits": record_audits,
        "denominator": denom,
        "named_transforms": sorted(all_named_transforms),
        "saving_metric_label": saving_metric_label,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "declared_total_records": decl_total,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "caveats": caveats_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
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
        raise CompressionFidelityFailure("type_error", "report must be a mapping")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise CompressionFidelityFailure("missing_report_fields", f"report missing required key(s): {missing}")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise CompressionFidelityFailure("unknown_key", f"report contains unknown key(s): {unknown}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise CompressionFidelityFailure("invalid_schema", f"report.schema must be {EVALUATION_SCHEMA!r}")

    seal = report["evaluation_seal"]
    if type(seal) is not str or not seal.startswith(EVAL_SEAL_PREFIX):
        raise CompressionFidelityFailure("forged_evaluation_seal", "evaluation_seal missing or wrong prefix")
    if seal != compute_evaluation_seal(report):
        raise CompressionFidelityFailure("forged_evaluation_seal", "evaluation_seal does not match report body")

    eff_pol = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_pol):
        raise CompressionFidelityFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    verdict = report["verdict"]
    if verdict not in VERDICTS:
        raise CompressionFidelityFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["absence_claimable"] is not False:
        raise CompressionFidelityFailure("invariant_violation", "report.absence_claimable must be false")
    if report["live_probe_executed"] is not False:
        raise CompressionFidelityFailure("invariant_violation", "report.live_probe_executed must be false")
    if report["offline_records_only"] is not True:
        raise CompressionFidelityFailure("invariant_violation", "report.offline_records_only must be true")
    if report["manifest_parsed_never_executed"] is not True:
        raise CompressionFidelityFailure("invariant_violation", "report.manifest_parsed_never_executed must be true")

    for bf in ("claim_blocked", "partial", "promotion_eligible", "is_stale", "label_contradicts_shape"):
        if type(report[bf]) is not bool:
            raise CompressionFidelityFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise CompressionFidelityFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in WIRED_SURFACES and report["surface"] != "unknown":
        raise CompressionFidelityFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise CompressionFidelityFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        lo = -MAX_TOKEN_HARD * MAX_RECORDS_HARD if dk in {"total_output_tokens_saved", "total_net_session_tokens_saved"} else 0
        _require_strict_int(dv, f"denominator.{dk}", lo=lo, hi=MAX_TOKEN_HARD * MAX_RECORDS_HARD)

    ra_list = report["record_audits"]
    if not isinstance(ra_list, list):
        raise CompressionFidelityFailure("type_error", "record_audits must be a list")

    c_ok = c_sp = c_msp = c_usp = c_bn = c_an = c_dn = c_adn = c_nsm = 0
    c_inv = c_ns = c_nn = c_src = c_cmp = c_ovh = c_osav = c_nsav = 0
    for ra in ra_list:
        if not isinstance(ra, Mapping) or set(ra.keys()) != REQUIRED_RECORD_AUDIT_KEYS:
            raise CompressionFidelityFailure("missing_report_fields", "record_audit missing/unknown keys")
        if ra["absence_claimable"] is not False:
            raise CompressionFidelityFailure("invariant_violation", "record_audit.absence_claimable must be false")
        if ra["saving_claim_scope"] == "output_only" and ra["saving_metric_label"] != "output_only_not_session_saving":
            raise CompressionFidelityFailure(
                "rederivation_mismatch",
                "output_only saving_claim_scope must carry output_only_not_session_saving label",
            )
        if ra["record_ok"] is True:
            if (
                ra["missing_payload_span_count"] > 0
                or ra["ungrounded_payload_span_count"] > 0
                or ra["dropped_negations"]
                or ra["added_negations"]
                or ra["negation_scope_mismatches"]
                or ra["invented_abbreviations"]
                or "invented_abbreviation" in ra["named_transforms"]
                or ("no_op" in ra["named_transforms"] and ra["output_tokens_saved"] != 0)
                or ra["no_saving_transform"] is True
                or ra["net_negative_saving"] is True
            ):
                raise CompressionFidelityFailure("rederivation_mismatch", "record_ok=true contradicts record_audit findings")
            c_ok += 1
        c_sp += _require_strict_int(ra["payload_span_count"], "ra.payload_span_count", lo=0)
        c_msp += _require_strict_int(ra["missing_payload_span_count"], "ra.missing_payload_span_count", lo=0)
        c_usp += _require_strict_int(ra["ungrounded_payload_span_count"], "ra.ungrounded_payload_span_count", lo=0)
        c_bn += _require_strict_int(ra["before_negation_count"], "ra.before_negation_count", lo=0)
        c_an += _require_strict_int(ra["after_negation_count"], "ra.after_negation_count", lo=0)
        if ra["dropped_negations"]:
            c_dn += 1
        if ra["added_negations"]:
            c_adn += 1
        if ra["negation_scope_mismatches"]:
            c_nsm += 1
        if ra["invented_abbreviations"] or "invented_abbreviation" in ra["named_transforms"]:
            c_inv += 1
        if ra["no_saving_transform"] is True:
            c_ns += 1
        if ra["net_negative_saving"] is True:
            c_nn += 1
        c_osav += _require_strict_int(ra["output_tokens_saved"], "ra.output_tokens_saved", lo=-MAX_TOKEN_HARD, hi=MAX_TOKEN_HARD)
        c_nsav += _require_strict_int(ra["net_session_tokens_saved"], "ra.net_session_tokens_saved", lo=-MAX_TOKEN_HARD, hi=MAX_TOKEN_HARD)

    c_src = denom["total_source_output_tokens"]
    c_cmp = denom["total_compressed_output_tokens"]
    c_ovh = denom["total_skill_overhead_tokens"]
    if c_src - c_cmp != denom["total_output_tokens_saved"] or c_osav != denom["total_output_tokens_saved"]:
        raise CompressionFidelityFailure("rederivation_mismatch", "output_tokens_saved disagrees with source/compressed totals")
    if c_src - (c_cmp + c_ovh) != denom["total_net_session_tokens_saved"] or c_nsav != denom["total_net_session_tokens_saved"]:
        raise CompressionFidelityFailure("rederivation_mismatch", "net_session_tokens_saved disagrees with totals including overhead")
    if (
        len(ra_list) != denom["unique_record_count"]
        or denom["unique_record_count"] + denom["duplicate_record_count"] != denom["record_count"]
        or (c_ok, c_sp, c_msp, c_usp, c_bn, c_an, c_dn, c_adn, c_nsm, c_inv, c_ns, c_nn)
        != (
            denom["ok_record_count"],
            denom["payload_span_total_count"],
            denom["missing_payload_span_total_count"],
            denom["ungrounded_payload_span_total_count"],
            denom["before_negation_total_count"],
            denom["after_negation_total_count"],
            denom["dropped_negation_record_count"],
            denom["added_negation_record_count"],
            denom["negation_scope_mismatch_record_count"],
            denom["invented_abbrev_record_count"],
            denom["no_saving_record_count"],
            denom["net_negative_record_count"],
        )
    ):
        raise CompressionFidelityFailure("rederivation_mismatch", "denominator disagrees with record_audits")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise CompressionFidelityFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    if any(ra["saving_claim_scope"] == "output_only" for ra in ra_list):
        if report["saving_metric_label"] != "output_only_not_session_saving":
            raise CompressionFidelityFailure(
                "rederivation_mismatch",
                "report.saving_metric_label must be output_only_not_session_saving when any record is output_only",
            )

    if verdict == "complete_fidelity_verified":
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
            or denom["ok_record_count"] != denom["unique_record_count"]
            or denom["dropped_negation_record_count"] > 0
            or denom["added_negation_record_count"] > 0
            or denom["negation_scope_mismatch_record_count"] > 0
            or denom["missing_payload_span_total_count"] > 0
            or denom["ungrounded_payload_span_total_count"] > 0
            or denom["break_glass_violation_count"] > 0
            or denom["missing_session_input_count"] > 0
            or denom["invented_abbrev_record_count"] > 0
            or denom["no_saving_record_count"] > 0
            or denom["net_negative_record_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["missing_gate_count"] > 0
            or denom["future_record_count"] > 0
            or not ra_list
        ):
            raise CompressionFidelityFailure("rederivation_mismatch", "complete_fidelity_verified invariants violated")
    else:
        if report["claim_blocked"] is not True or report["partial"] is not True or report["promotion_eligible"] is not False:
            raise CompressionFidelityFailure(
                "rederivation_mismatch",
                f"verdict {verdict!r} must set claim_blocked=true, partial=true, promotion_eligible=false",
            )
        if verdict == "partial_fidelity_gaps":
            if (
                denom["invented_abbrev_record_count"] + denom["no_saving_record_count"] + denom["net_negative_record_count"] <= 0
                or report["refusals"]
                or denom["unsealed_record_count"] > 0
                or denom["missing_gate_count"] > 0
                or denom["missing_session_input_count"] > 0
            ):
                raise CompressionFidelityFailure("rederivation_mismatch", "partial_fidelity_gaps invariants violated")
        if verdict == "blocked_fidelity_violation":
            if denom["ok_record_count"] != 0 or any(ra["record_ok"] is True for ra in ra_list):
                raise CompressionFidelityFailure("rederivation_mismatch", "blocked_fidelity_violation cannot retain ok records")


def verify_compression_fidelity_audit(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    records: Sequence[Mapping[str, Any]] | None = None,
    declared_total_records: int | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal consistency, replay bounds, and re-derive from source records when supplied."""
    _verify_report_internal_consistency(report)
    if records is None:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise CompressionFidelityFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_compression_fidelity_audit(
        run_id=run_id if run_id is not None else report["run_id"],
        surface=surface if surface is not None else report["surface"],
        node_id=node_id if node_id is not None else report["node_id"],
        records=records,
        declared_total_records=declared_total_records if declared_total_records is not None else report["declared_total_records"],
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=policy if policy is not None else report["policy"],
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise CompressionFidelityFailure(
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
            raise CompressionFidelityFailure("type_error", "verify_source must be a mapping")
        v = verify_compression_fidelity_audit(report, **verify_source)
        return str(v["verification_mode"])
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_compression_fidelity_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before projecting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"compression_fidelity:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "cf_run_id", str(report["run_id"]))
    _add(subj, "cf_surface", str(report["surface"]))
    _add(subj, "cf_verdict", str(report["verdict"]))
    _add(subj, "cf_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "cf_partial", str(bool(report["partial"])).lower())
    _add(subj, "cf_promotion_eligible", str(bool(report["promotion_eligible"])).lower())
    _add(subj, "cf_saving_metric_label", str(report["saving_metric_label"]))
    _add(subj, "cf_live_probe_executed", "false")
    for k in sorted(report["denominator"].keys()):
        _add(subj, f"cf_{k}", str(report["denominator"][k]))
    for ra in report["record_audits"]:
        rsj = f"{subj}:record:{ra['record_id']}"
        _add(rsj, "cf_record_ok", str(bool(ra["record_ok"])).lower())
        _add(rsj, "cf_before_negation_count", str(ra["before_negation_count"]))
        _add(rsj, "cf_after_negation_count", str(ra["after_negation_count"]))
        _add(rsj, "cf_output_tokens_saved", str(ra["output_tokens_saved"]))
        _add(rsj, "cf_net_session_tokens_saved", str(ra["net_session_tokens_saved"]))
        _add(rsj, "cf_saving_metric_label", str(ra["saving_metric_label"]))
        _add(rsj, "cf_record_absence_claimable", "false")
        for dn in ra["dropped_negations"]:
            _add(rsj, "cf_dropped_negation", str(dn))
        for an in ra["added_negations"]:
            _add(rsj, "cf_added_negation", str(an))
        for sm in ra["negation_scope_mismatches"]:
            _add(rsj, "cf_negation_scope_mismatch", str(sm))
        for nt in ra["named_transforms"]:
            _add(rsj, "cf_named_transform", str(nt))
    for r in report["refusals"]:
        _add(subj, "cf_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "cf_contradiction", str(c))
    _add(subj, "cf_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "cf_export_verification", export_verification)
    _add(subj, "cf_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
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
    proj["promotion_gate_passed"] = report["verdict"] == "complete_fidelity_verified" and report["promotion_eligible"]
    proj["has_fidelity_block"] = report["verdict"] == "blocked_fidelity_violation"
    proj["dropped_negation_record_count"] = d["dropped_negation_record_count"]
    proj["break_glass_violation_count"] = d["break_glass_violation_count"]
    proj["named_transforms"] = list(report["named_transforms"])
    return proj


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _project_common(report, surface_name="model_gateway", verify_source=verify_source)
    d = report["denominator"]
    proj["safe_to_claim_lossless"] = report["verdict"] == "complete_fidelity_verified" and not report["claim_blocked"]
    proj["saving_metric_label"] = report["saving_metric_label"]
    proj["total_output_tokens_saved"] = d["total_output_tokens_saved"]
    proj["total_skill_overhead_tokens"] = d["total_skill_overhead_tokens"]
    proj["total_net_session_tokens_saved"] = d["total_net_session_tokens_saved"]
    proj["must_disclose_overhead_or_gaps"] = bool(
        d["total_skill_overhead_tokens"] > 0
        or d["invented_abbrev_record_count"] > 0
        or d["no_saving_record_count"] > 0
        or d["net_negative_record_count"] > 0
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
    proj["dropped_negation_record_count"] = d["dropped_negation_record_count"]
    proj["missing_payload_span_total_count"] = d["missing_payload_span_total_count"]
    proj["break_glass_violation_count"] = d["break_glass_violation_count"]
    proj["invented_abbrev_record_count"] = d["invented_abbrev_record_count"]
    proj["net_negative_record_count"] = d["net_negative_record_count"]
    proj["missing_session_input_count"] = d["missing_session_input_count"]
    return proj
