"""Pure-stdlib offline evaluator for Onto #1: Vocabulary-first elicitation from domain description.

Core invariants:
- Candidate terms are extracted by shape from declared description spans; every
  candidate cites ``span_id`` + ``concept_id`` + ``vocabulary_id`` + ``term_id``
  and carries exact span offset provenance inside the declared description text.
- Proposer output is inert data: a suggested term is NEVER auto-adopted.
  Adoption requires an explicit human pick record (``picker_role="human_picker"``);
  no pick leaves the item ``candidate``, and empty candidates yield
  ``unknown_empty_candidates`` (never "no vocabulary fits").
- Ambiguous surface terms mapping to >= 2 distinct ``(vocabulary_id, term_id)``
  pairs stay in the ambiguous queue; label match alone never proves identity or
  equivalence.
- Description digest bound: editing the description invalidates prior spans,
  concepts, candidates, ambiguous items, and picks (stale, never silently
  refreshed).
- Ontologies are data; rules are edges: rules-only records (zero classes/terms/
  properties) are malformed and refused, never a complete ontology.
- Declared inventories (description spans, concepts, candidate terms,
  vocabularies, ambiguous queue, pick records) reconcile against derived
  denominators; whole-scope claims require a ``reference_inventory``.
- Delegates closed-set polarity to ``_compose.polarity_guard``, secret-shape
  scanning to ``_compose.secret_shape_guard``, and whole-scope synonyms to
  ``_compose.scope_tokens``.
- Unkeyed SHA-256 seals provide tamper-evidence (not cryptographic attestation);
  ``absence_claimable`` is strictly ``False`` on every record, audit, verdict,
  projection, and KG triple.

Concept mined from Onto-Explorer/Onto20Q (``onto-mining-2026-12-29.md`` #1);
original pure-stdlib implementation, zero external code/text copied, zero new
dependencies. Offline records/fixtures only; live/network surfaces de-scoped.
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
    ONTOLOGY_SURFACE_CONTRACTS as _RBG_CONTRACTS,
    guard_complete_verdict as _rbg_guard_complete,
    verify_record_bindings as _rbg_verify,
)
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import scan_secret_shapes as _shared_scan_secret_shapes

POLICY_SCHEMA = "compose_core.vocabulary_elicitation_policy/1"
INVENTORY_SCHEMA = "compose_core.vocabulary_elicitation_inventory/1"
DESCRIPTION_SCHEMA = "compose_core.vocabulary_elicitation_description/1"
SPAN_SCHEMA = "compose_core.vocabulary_elicitation_span/1"
CONCEPT_SCHEMA = "compose_core.vocabulary_elicitation_concept/1"
VOCABULARY_SCHEMA = "compose_core.vocabulary_elicitation_vocabulary/1"
CANDIDATE_SCHEMA = "compose_core.vocabulary_elicitation_candidate/1"
AMBIGUOUS_SCHEMA = "compose_core.vocabulary_elicitation_ambiguous_item/1"
PICK_SCHEMA = "compose_core.vocabulary_elicitation_pick/1"
EVALUATION_SCHEMA = "compose_core.vocabulary_elicitation_report/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_llm_term_proposer",
    "live_vocabulary_registry_client",
    "live_ontology_editor_ui",
    "live_embedding_term_matcher",
)

PROPOSER_ROLES: frozenset[str] = frozenset({"proposer", "llm_proposer"})
HUMAN_PICKER_ROLES: frozenset[str] = frozenset({"human_picker"})
PICK_DECISIONS: frozenset[str] = frozenset({"adopt", "reject", "defer"})
AMBIGUITY_STATUSES: frozenset[str] = frozenset({"queued", "resolved", "deferred"})
CONCEPT_STATUSES: frozenset[str] = frozenset({"adopted", "candidate", "unmatched", "unknown"})
ONTOLOGY_RECORD_KINDS: frozenset[str] = frozenset({"vocabulary_data", "ontology_data", "rules_only"})
_MAX_COUNT_CEILING = 10000
_MAX_AGE_SECONDS_CEILING = 31536000
_MIN_AGE_SECONDS_FLOOR = 60
_MAX_JSON_DEPTH = 24
_REDACTED_LABEL = "[redacted]"

_CLEAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-:]{0,127}$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_IDENTIFIER_RE = re.compile(
    r"(?:\b(?:user|acct|account|cust|customer|client|patient|person|emp|employee)[_\-\s][A-Za-z0-9]{2,}\b"
    r"|\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b)",
    re.IGNORECASE,
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "completed",
        "complete_verified",
        "elicitation_complete",
        "elicitation_complete_verified",
        "fully_elicited",
        "fullyelicited",
        "all_adopted",
        "alladopted",
        "clean",
        "verified",
        "pass",
        "passed",
        "ok",
        "done",
        "declared_done",
        "declareddone",
        "approved",
        "adopted",
        "no_vocabulary_fits",
        "novocabularyfits",
        "current",
        "resolved",
        "all_resolved",
        "allresolved",
    }
)

_EVIDENCE_BY_LABEL_SET: frozenset[str] = frozenset(
    {"none", "skip", "skipped", "todo", "tbd", "n/a", "na", "declared_done", "done", "ok", "pass"}
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_explicit_pick": True,
    "allow_auto_adopt": False,
    "require_span_provenance": True,
    "require_ambiguity_queue": True,
    "require_denominator_check": True,
    "allow_label_equivalence": False,
    "allow_rules_only_ontology": False,
    "min_ambiguity_fanout": 2,
    "max_spans": 500,
    "max_concepts": 500,
    "max_candidates": 1000,
    "max_vocabularies": 100,
    "max_ambiguous_items": 500,
    "max_picks": 1000,
    "max_age_seconds": 86400,
}

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and fixtures only; live LLM proposers, vocabulary registry clients, ontology editor UIs, and embedding matchers are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (vel*:) provide tamper-evidence over recorded inputs, not cryptographic authentication or human identity attestation.",
    "Secret-shape scanning delegates to _compose.secret_shape_guard (pattern names only, never echoing raw secret values); closed-set polarity delegates to _compose.polarity_guard.",
    "Ontologies are data and rules are edges: rules-only records are malformed and refused, never treated as a complete ontology.",
    "Term extraction verifies declared span offsets against description text and vocabulary membership; semantic fitness of a human pick remains a human judgment recorded outside code.",
    "Label match alone never proves identity or equivalence; empty candidate sets yield unknown_empty_candidates, never 'no vocabulary fits'.",
    "absence_claimable is strictly false on every verdict, record, audit, projection, and KG triple.",
)

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
_ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "expected_description_id",
        "expected_span_ids",
        "expected_concept_ids",
        "expected_vocabulary_ids",
        "expected_candidate_ids",
        "expected_ambiguous_ids",
        "expected_pick_ids",
        "declared_span_count",
        "declared_concept_count",
        "declared_vocabulary_count",
        "declared_candidate_count",
        "declared_ambiguous_count",
        "declared_pick_count",
        "inventory_label",
        "inventory_seal",
    }
)
_ALLOWED_DESCRIPTION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "description_id",
        "run_id",
        "text",
        "description_digest",
        "recorded_at_utc",
        "declared_label",
        "declared_scope",
        "no_vocabulary_fits_claimed",
        "description_seal",
    }
)
_ALLOWED_SPAN_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "span_id",
        "run_id",
        "description_id",
        "description_digest",
        "start_offset",
        "end_offset",
        "span_text",
        "recorded_at_utc",
        "expected_present",
        "span_seal",
    }
)
_ALLOWED_CONCEPT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "concept_id",
        "run_id",
        "span_id",
        "description_digest",
        "label",
        "explicitly_unmatched",
        "unmatched_rationale",
        "recorded_at_utc",
        "expected_present",
        "concept_seal",
    }
)
_ALLOWED_VOCABULARY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "vocabulary_id",
        "run_id",
        "vocabulary_name",
        "record_kind",
        "term_ids",
        "rule_ids",
        "recorded_at_utc",
        "expected_present",
        "vocabulary_seal",
    }
)
_ALLOWED_CANDIDATE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "candidate_id",
        "run_id",
        "span_id",
        "concept_id",
        "vocabulary_id",
        "term_id",
        "surface_text",
        "description_digest",
        "proposer_role",
        "auto_adopted",
        "claimed_status",
        "label_equivalence_claimed",
        "rationale_text",
        "recorded_at_utc",
        "expected_present",
        "candidate_seal",
    }
)
_ALLOWED_AMBIGUOUS_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "ambiguous_id",
        "run_id",
        "concept_id",
        "candidate_ids",
        "vocabulary_ids",
        "description_digest",
        "resolution_status",
        "resolution_rationale",
        "resolved_pick_id",
        "recorded_at_utc",
        "expected_present",
        "ambiguous_seal",
    }
)
_ALLOWED_PICK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "pick_id",
        "run_id",
        "candidate_id",
        "concept_id",
        "vocabulary_id",
        "term_id",
        "picker_role",
        "decision",
        "rationale_text",
        "description_digest",
        "recorded_at_utc",
        "expected_present",
        "pick_seal",
    }
)
_ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "verdict",
        "claim_blocked",
        "partial",
        "complete_elicited",
        "empty_candidates",
        "stale_elicitation",
        "description_id",
        "description_digest",
        "declared_label",
        "declared_scope",
        "policy_hash",
        "policy_defaulted",
        "policy",
        "denominator",
        "concept_status_counts",
        "adopted_terms",
        "candidate_terms_unpicked",
        "ambiguous_queue_ids",
        "unmatched_concept_ids",
        "unknown_concept_ids",
        "concept_audits",
        "candidate_audits",
        "ambiguous_audits",
        "pick_audits",
        "refusals",
        "reasons",
        "contradictions",
        "caveats",
        "limitations",
        "seals_are_unkeyed_tamper_evidence",
        "absence_claimable",
        "evaluation_seal",
    }
)


class VocabularyElicitationFailure(ValueError):
    """Structured failure raised for malformed, coerced, policy-violating, or forged records."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.failure_kind = kind
        self.detail = message


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _seal(prefix: str, body: Mapping[str, Any]) -> str:
    return f"{prefix}:{_sha256_hex(canonical_json(body))}"


def _strip_key(obj: Mapping[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in obj.items() if k != key}


def _check_json_depth(val: Any, depth: int = 0) -> None:
    if depth > _MAX_JSON_DEPTH:
        raise VocabularyElicitationFailure("parse_error", "JSON nesting depth exceeded")
    if isinstance(val, dict):
        for v in val.values():
            _check_json_depth(v, depth + 1)
    elif isinstance(val, list):
        for item in val:
            _check_json_depth(item, depth + 1)


def _no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise VocabularyElicitationFailure("parse_error", f"duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_nonfinite(val: str) -> Any:
    raise VocabularyElicitationFailure("parse_error", f"non-finite JSON constant rejected: {val}")


def strict_loads(raw: str | bytes) -> Any:
    """Parse JSON strictly rejecting duplicate keys, NaN/Infinity, and excessive depth."""
    if isinstance(raw, bytes):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise VocabularyElicitationFailure("parse_error", "invalid UTF-8 JSON bytes") from exc
    elif type(raw) is str:
        text = raw
    else:
        raise VocabularyElicitationFailure("type_error", "JSON input must be strict str or bytes")
    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_no_dup_pairs,
            parse_constant=_reject_nonfinite,
        )
    except VocabularyElicitationFailure:
        raise
    except (json.JSONDecodeError, ValueError) as exc:
        raise VocabularyElicitationFailure("parse_error", f"invalid JSON: {exc}") from exc
    _check_json_depth(parsed)
    return parsed


def _reject_unknown_keys(obj: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = sorted(set(obj.keys()) - allowed)
    if extra:
        raise VocabularyElicitationFailure("unknown_key", f"{label} contains unknown key(s): {extra}")


def _require_mapping(val: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(val, Mapping):
        raise VocabularyElicitationFailure("type_error", f"{field} must be a mapping")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise VocabularyElicitationFailure("type_error", f"{field} must be a strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if type(val) is not int:
        raise VocabularyElicitationFailure("type_error", f"{field} must be a strict int (not bool/float/str)")
    if val < lo or val > hi:
        raise VocabularyElicitationFailure("bound_error", f"{field} must be in [{lo}, {hi}]")
    return val


def _require_text(val: Any, field: str, *, max_len: int = 8192, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise VocabularyElicitationFailure("type_error", f"{field} must be a strict str")
    if not allow_empty and not val.strip():
        raise VocabularyElicitationFailure("value_error", f"{field} must be non-empty")
    if len(val) > max_len:
        raise VocabularyElicitationFailure("bound_error", f"{field} exceeds max_len={max_len}")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = 4096) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len)


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=128)
    if not _CLEAN_ID_RE.match(s):
        raise VocabularyElicitationFailure("value_error", f"{field} has invalid identifier shape: {s!r}")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_str_list(val: Any, field: str, *, max_items: int = 1000, max_len: int = 256) -> list[str]:
    if not isinstance(val, list):
        raise VocabularyElicitationFailure("type_error", f"{field} must be a list of strings")
    if len(val) > max_items:
        raise VocabularyElicitationFailure("bound_error", f"{field} exceeds max_items={max_items}")
    return [_require_text(item, f"{field}[{i}]", max_len=max_len) for i, item in enumerate(val)]


def _require_clean_id_list(val: Any, field: str, *, max_items: int = 1000) -> list[str]:
    items = _require_str_list(val, field, max_items=max_items, max_len=128)
    return [_require_clean_id(item, f"{field}[{i}]") for i, item in enumerate(items)]


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


_OUTER_PUNCT_STRIP = ".,;:!?'\"()[]{}"
_LABEL_STOPWORDS: frozenset[str] = frozenset(
    {"a", "an", "the", "of", "and", "or", "in", "for", "to", "by", "on", "at", "with", "is", "are", "as", "from"}
)
_TERM_ID_MENTION_RE = re.compile(r"(?<![a-z0-9_\-])term-[a-z0-9][a-z0-9_.\-]*(?![a-z0-9_\-])", re.IGNORECASE)
_SPAN_ID_MENTION_RE = re.compile(r"(?<![a-z0-9_\-])span-[a-z0-9][a-z0-9_.\-]*(?![a-z0-9_\-])", re.IGNORECASE)


def _surface_reconcile_key(text: str) -> str:
    s = _pg_normalize_surface(text)
    s = s.strip(_OUTER_PUNCT_STRIP).strip()
    return re.sub(r"\s+", " ", s)


def _stem_token(tok: str) -> str:
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def _label_content_tokens(text: str) -> set[str]:
    norm = _pg_normalize_surface(text)
    toks = re.findall(r"[a-z0-9]+", norm)
    return {_stem_token(t) for t in toks if t not in _LABEL_STOPWORDS}


def _is_degenerate_label_or_surface(text: str) -> bool:
    if _pg_is_degenerate_text(text):
        return True
    nk = _norm_key(text)
    return nk in _EVIDENCE_BY_LABEL_SET


def _mentions_id(text: str, ident: str) -> bool:
    return re.search(rf"(?<![a-z0-9_\-]){re.escape(ident)}(?![a-z0-9_\-])", text, re.IGNORECASE) is not None


def parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_text(val, field, max_len=64)
    if not _ISO_UTC_RE.match(s):
        raise VocabularyElicitationFailure("timestamp_error", f"{field} must be ISO-8601 UTC ending in 'Z'")
    try:
        return datetime.fromisoformat(s[:-1] + "+00:00").astimezone(timezone.utc)
    except ValueError as exc:
        raise VocabularyElicitationFailure("timestamp_error", f"{field} invalid timestamp: {exc}") from exc


def compute_description_digest(text: str) -> str:
    s = _require_text(text, "description.text", max_len=32768, allow_empty=True)
    norm = re.sub(r"\s+", " ", s.replace("\r\n", "\n").replace("\r", "\n")).strip()
    return f"sha256:{_sha256_hex(norm)}"


def _is_degenerate_digest(digest: str) -> bool:
    if not _SHA256_RE.match(digest):
        return True
    hx = digest.split(":", 1)[1]
    return len(set(hx)) <= 2


def scan_secret_shapes(text: str) -> list[str]:
    """Delegate secret-shape scanning to shared ``_compose.secret_shape_guard``."""
    return _shared_scan_secret_shapes(text)


def semantic_text_key(text: str) -> str:
    norm = _pg_normalize_surface(text)
    norm = re.sub(r"[^a-z0-9\s]", "", norm)
    return re.sub(r"\s+", " ", norm).strip()


def _check_finite_num(val: Any) -> bool:
    return not (isinstance(val, float) and (math.isnan(val) or math.isinf(val)))


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """Validate policy strictly; None returns bounded declared defaults."""
    if policy is None:
        return dict(DEFAULT_POLICY), True
    pol = _require_mapping(policy, "policy")
    _reject_unknown_keys(pol, _ALLOWED_POLICY_KEYS, "policy")
    if "schema" in pol and pol["schema"] != POLICY_SCHEMA:
        raise VocabularyElicitationFailure("policy_error", f"policy.schema must be {POLICY_SCHEMA!r}")

    for k, v in pol.items():
        if not _check_finite_num(v):
            raise VocabularyElicitationFailure("policy_error", f"policy.{k} must be finite")

    for req_true in (
        "require_explicit_pick",
        "require_span_provenance",
        "require_ambiguity_queue",
        "require_denominator_check",
    ):
        val = pol.get(req_true, True)
        if _require_strict_bool(val, f"policy.{req_true}") is not True:
            raise VocabularyElicitationFailure("policy_error", f"policy.{req_true} cannot be weakened below true")

    for req_false in ("allow_auto_adopt", "allow_label_equivalence", "allow_rules_only_ontology"):
        val = pol.get(req_false, False)
        if _require_strict_bool(val, f"policy.{req_false}") is not False:
            raise VocabularyElicitationFailure("policy_error", f"policy.{req_false} cannot be weakened to true")

    min_fanout = _require_strict_int(pol.get("min_ambiguity_fanout", 2), "policy.min_ambiguity_fanout", lo=2, hi=2)
    max_spans = _require_strict_int(pol.get("max_spans", 500), "policy.max_spans", lo=1, hi=_MAX_COUNT_CEILING)
    max_concepts = _require_strict_int(pol.get("max_concepts", 500), "policy.max_concepts", lo=1, hi=_MAX_COUNT_CEILING)
    max_candidates = _require_strict_int(pol.get("max_candidates", 1000), "policy.max_candidates", lo=1, hi=_MAX_COUNT_CEILING)
    max_vocabs = _require_strict_int(pol.get("max_vocabularies", 100), "policy.max_vocabularies", lo=1, hi=_MAX_COUNT_CEILING)
    max_ambig = _require_strict_int(pol.get("max_ambiguous_items", 500), "policy.max_ambiguous_items", lo=1, hi=_MAX_COUNT_CEILING)
    max_picks = _require_strict_int(pol.get("max_picks", 1000), "policy.max_picks", lo=1, hi=_MAX_COUNT_CEILING)
    max_age = _require_strict_int(
        pol.get("max_age_seconds", 86400),
        "policy.max_age_seconds",
        lo=_MIN_AGE_SECONDS_FLOOR,
        hi=_MAX_AGE_SECONDS_CEILING,
    )
    return (
        {
            "schema": POLICY_SCHEMA,
            "require_explicit_pick": True,
            "allow_auto_adopt": False,
            "require_span_provenance": True,
            "require_ambiguity_queue": True,
            "require_denominator_check": True,
            "allow_label_equivalence": False,
            "allow_rules_only_ontology": False,
            "min_ambiguity_fanout": min_fanout,
            "max_spans": max_spans,
            "max_concepts": max_concepts,
            "max_candidates": max_candidates,
            "max_vocabularies": max_vocabs,
            "max_ambiguous_items": max_ambig,
            "max_picks": max_picks,
            "max_age_seconds": max_age,
        },
        False,
    )


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return _seal("velpl", dict(policy))


def compute_inventory_seal(record: Mapping[str, Any]) -> str:
    return _seal("velin", _strip_key(record, "inventory_seal"))


def compute_description_seal(record: Mapping[str, Any]) -> str:
    return _seal("velds", _strip_key(record, "description_seal"))


def compute_span_seal(record: Mapping[str, Any]) -> str:
    return _seal("velsp", _strip_key(record, "span_seal"))


def compute_concept_seal(record: Mapping[str, Any]) -> str:
    return _seal("velcn", _strip_key(record, "concept_seal"))


def compute_vocabulary_seal(record: Mapping[str, Any]) -> str:
    return _seal("velvb", _strip_key(record, "vocabulary_seal"))


def compute_candidate_seal(record: Mapping[str, Any]) -> str:
    return _seal("velcd", _strip_key(record, "candidate_seal"))


def compute_ambiguous_seal(record: Mapping[str, Any]) -> str:
    return _seal("velaq", _strip_key(record, "ambiguous_seal"))


def compute_pick_seal(record: Mapping[str, Any]) -> str:
    return _seal("velpk", _strip_key(record, "pick_seal"))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return _seal("velrp", _strip_key(report, "evaluation_seal"))


def build_inventory_record(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_description_id: str | None = None,
    expected_span_ids: Sequence[str] = (),
    expected_concept_ids: Sequence[str] = (),
    expected_vocabulary_ids: Sequence[str] = (),
    expected_candidate_ids: Sequence[str] = (),
    expected_ambiguous_ids: Sequence[str] = (),
    expected_pick_ids: Sequence[str] = (),
    declared_span_count: int | None = None,
    declared_concept_count: int | None = None,
    declared_vocabulary_count: int | None = None,
    declared_candidate_count: int | None = None,
    declared_ambiguous_count: int | None = None,
    declared_pick_count: int | None = None,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    sp = sorted(set(_require_clean_id_list(list(expected_span_ids), "expected_span_ids")))
    cn = sorted(set(_require_clean_id_list(list(expected_concept_ids), "expected_concept_ids")))
    vb = sorted(set(_require_clean_id_list(list(expected_vocabulary_ids), "expected_vocabulary_ids")))
    cd = sorted(set(_require_clean_id_list(list(expected_candidate_ids), "expected_candidate_ids")))
    aq = sorted(set(_require_clean_id_list(list(expected_ambiguous_ids), "expected_ambiguous_ids")))
    pk = sorted(set(_require_clean_id_list(list(expected_pick_ids), "expected_pick_ids")))
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_description_id": _require_opt_clean_id(expected_description_id, "expected_description_id"),
        "expected_span_ids": sp,
        "expected_concept_ids": cn,
        "expected_vocabulary_ids": vb,
        "expected_candidate_ids": cd,
        "expected_ambiguous_ids": aq,
        "expected_pick_ids": pk,
        "declared_span_count": _require_strict_int(len(sp) if declared_span_count is None else declared_span_count, "declared_span_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_concept_count": _require_strict_int(len(cn) if declared_concept_count is None else declared_concept_count, "declared_concept_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_vocabulary_count": _require_strict_int(len(vb) if declared_vocabulary_count is None else declared_vocabulary_count, "declared_vocabulary_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_candidate_count": _require_strict_int(len(cd) if declared_candidate_count is None else declared_candidate_count, "declared_candidate_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_ambiguous_count": _require_strict_int(len(aq) if declared_ambiguous_count is None else declared_ambiguous_count, "declared_ambiguous_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_pick_count": _require_strict_int(len(pk) if declared_pick_count is None else declared_pick_count, "declared_pick_count", lo=0, hi=_MAX_COUNT_CEILING),
        "inventory_label": _require_opt_text(inventory_label, "inventory_label", max_len=128),
    }
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_description_record(
    *,
    description_id: str,
    run_id: str,
    text: str,
    recorded_at_utc: str,
    description_digest: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    no_vocabulary_fits_claimed: bool = False,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    body = _require_text(text, "text", max_len=32768, allow_empty=True)
    rec: dict[str, Any] = {
        "schema": DESCRIPTION_SCHEMA,
        "description_id": _require_clean_id(description_id, "description_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "text": body,
        "description_digest": compute_description_digest(body) if description_digest is None else _require_text(description_digest, "description_digest", max_len=80),
        "recorded_at_utc": recorded_at_utc,
        "declared_label": _require_opt_text(declared_label, "declared_label", max_len=128),
        "declared_scope": _require_opt_text(declared_scope, "declared_scope", max_len=64),
        "no_vocabulary_fits_claimed": _require_strict_bool(no_vocabulary_fits_claimed, "no_vocabulary_fits_claimed"),
    }
    rec["description_seal"] = compute_description_seal(rec)
    return rec


def build_span_record(
    *,
    span_id: str,
    run_id: str,
    description_id: str,
    description_digest: str,
    start_offset: int,
    end_offset: int,
    span_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SPAN_SCHEMA,
        "span_id": _require_clean_id(span_id, "span_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "description_id": _require_clean_id(description_id, "description_id"),
        "description_digest": _require_text(description_digest, "description_digest", max_len=80),
        "start_offset": _require_strict_int(start_offset, "start_offset", lo=0, hi=32768),
        "end_offset": _require_strict_int(end_offset, "end_offset", lo=0, hi=32768),
        "span_text": _require_text(span_text, "span_text", max_len=1024),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["span_seal"] = compute_span_seal(rec)
    return rec


def build_concept_record(
    *,
    concept_id: str,
    run_id: str,
    span_id: str,
    description_digest: str,
    label: str,
    recorded_at_utc: str,
    explicitly_unmatched: bool = False,
    unmatched_rationale: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CONCEPT_SCHEMA,
        "concept_id": _require_clean_id(concept_id, "concept_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "span_id": _require_clean_id(span_id, "span_id"),
        "description_digest": _require_text(description_digest, "description_digest", max_len=80),
        "label": _require_text(label, "label", max_len=256),
        "explicitly_unmatched": _require_strict_bool(explicitly_unmatched, "explicitly_unmatched"),
        "unmatched_rationale": _require_opt_text(unmatched_rationale, "unmatched_rationale", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["concept_seal"] = compute_concept_seal(rec)
    return rec


def build_vocabulary_record(
    *,
    vocabulary_id: str,
    run_id: str,
    vocabulary_name: str,
    recorded_at_utc: str,
    term_ids: Sequence[str] = (),
    rule_ids: Sequence[str] = (),
    record_kind: str = "vocabulary_data",
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": VOCABULARY_SCHEMA,
        "vocabulary_id": _require_clean_id(vocabulary_id, "vocabulary_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "vocabulary_name": _require_text(vocabulary_name, "vocabulary_name", max_len=128),
        "record_kind": _require_text(record_kind, "record_kind", max_len=64),
        "term_ids": sorted(set(_require_clean_id_list(list(term_ids), "term_ids"))),
        "rule_ids": sorted(set(_require_clean_id_list(list(rule_ids), "rule_ids"))),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["vocabulary_seal"] = compute_vocabulary_seal(rec)
    return rec


def build_candidate_record(
    *,
    candidate_id: str,
    run_id: str,
    span_id: str,
    concept_id: str,
    vocabulary_id: str,
    term_id: str,
    surface_text: str,
    description_digest: str,
    recorded_at_utc: str,
    proposer_role: str = "proposer",
    auto_adopted: bool = False,
    claimed_status: str = "candidate",
    label_equivalence_claimed: bool = False,
    rationale_text: str = "Candidate term proposed from span provenance.",
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CANDIDATE_SCHEMA,
        "candidate_id": _require_clean_id(candidate_id, "candidate_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "span_id": _require_clean_id(span_id, "span_id"),
        "concept_id": _require_clean_id(concept_id, "concept_id"),
        "vocabulary_id": _require_clean_id(vocabulary_id, "vocabulary_id"),
        "term_id": _require_clean_id(term_id, "term_id"),
        "surface_text": _require_text(surface_text, "surface_text", max_len=256),
        "description_digest": _require_text(description_digest, "description_digest", max_len=80),
        "proposer_role": _require_text(proposer_role, "proposer_role", max_len=64),
        "auto_adopted": _require_strict_bool(auto_adopted, "auto_adopted"),
        "claimed_status": _require_text(claimed_status, "claimed_status", max_len=64),
        "label_equivalence_claimed": _require_strict_bool(label_equivalence_claimed, "label_equivalence_claimed"),
        "rationale_text": _require_text(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["candidate_seal"] = compute_candidate_seal(rec)
    return rec


def build_ambiguous_item_record(
    *,
    ambiguous_id: str,
    run_id: str,
    concept_id: str,
    candidate_ids: Sequence[str],
    vocabulary_ids: Sequence[str],
    description_digest: str,
    recorded_at_utc: str,
    resolution_status: str = "queued",
    resolution_rationale: str | None = None,
    resolved_pick_id: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": AMBIGUOUS_SCHEMA,
        "ambiguous_id": _require_clean_id(ambiguous_id, "ambiguous_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "concept_id": _require_clean_id(concept_id, "concept_id"),
        "candidate_ids": sorted(set(_require_clean_id_list(list(candidate_ids), "candidate_ids"))),
        "vocabulary_ids": sorted(set(_require_clean_id_list(list(vocabulary_ids), "vocabulary_ids"))),
        "description_digest": _require_text(description_digest, "description_digest", max_len=80),
        "resolution_status": _require_text(resolution_status, "resolution_status", max_len=64),
        "resolution_rationale": _require_opt_text(resolution_rationale, "resolution_rationale", max_len=512),
        "resolved_pick_id": _require_opt_clean_id(resolved_pick_id, "resolved_pick_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["ambiguous_seal"] = compute_ambiguous_seal(rec)
    return rec


def build_pick_record(
    *,
    pick_id: str,
    run_id: str,
    candidate_id: str,
    concept_id: str,
    vocabulary_id: str,
    term_id: str,
    description_digest: str,
    recorded_at_utc: str,
    picker_role: str = "human_picker",
    decision: str = "adopt",
    rationale_text: str = "Human picker adopted term from vocabulary provenance.",
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": PICK_SCHEMA,
        "pick_id": _require_clean_id(pick_id, "pick_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "candidate_id": _require_clean_id(candidate_id, "candidate_id"),
        "concept_id": _require_clean_id(concept_id, "concept_id"),
        "vocabulary_id": _require_clean_id(vocabulary_id, "vocabulary_id"),
        "term_id": _require_clean_id(term_id, "term_id"),
        "picker_role": _require_text(picker_role, "picker_role", max_len=64),
        "decision": _require_text(decision, "decision", max_len=64),
        "rationale_text": _require_text(rationale_text, "rationale_text", max_len=512),
        "description_digest": _require_text(description_digest, "description_digest", max_len=80),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["pick_seal"] = compute_pick_seal(rec)
    return rec


def _check_seal(obj: Mapping[str, Any], seal_key: str, compute_fn: Any) -> tuple[bool, bool]:
    if seal_key not in obj or obj[seal_key] is None:
        return True, False
    raw_seal = _require_text(obj[seal_key], seal_key, max_len=96)
    return False, (raw_seal != compute_fn(obj))


def _validate_inventory(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, "inventory")
    _reject_unknown_keys(m, _ALLOWED_INVENTORY_KEYS, "inventory")
    if m.get("schema") != INVENTORY_SCHEMA:
        raise VocabularyElicitationFailure("schema_error", f"inventory.schema must be {INVENTORY_SCHEMA!r}")
    unsealed, forged = _check_seal(m, "inventory_seal", compute_inventory_seal)
    rec = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(m.get("inventory_id"), "inventory.inventory_id"),
        "run_id": _require_clean_id(m.get("run_id"), "inventory.run_id"),
        "recorded_at_utc": _require_text(m.get("recorded_at_utc"), "inventory.recorded_at_utc", max_len=64),
        "expected_description_id": _require_opt_clean_id(m.get("expected_description_id"), "inventory.expected_description_id"),
        "expected_span_ids": _require_clean_id_list(m.get("expected_span_ids", []), "inventory.expected_span_ids"),
        "expected_concept_ids": _require_clean_id_list(m.get("expected_concept_ids", []), "inventory.expected_concept_ids"),
        "expected_vocabulary_ids": _require_clean_id_list(m.get("expected_vocabulary_ids", []), "inventory.expected_vocabulary_ids"),
        "expected_candidate_ids": _require_clean_id_list(m.get("expected_candidate_ids", []), "inventory.expected_candidate_ids"),
        "expected_ambiguous_ids": _require_clean_id_list(m.get("expected_ambiguous_ids", []), "inventory.expected_ambiguous_ids"),
        "expected_pick_ids": _require_clean_id_list(m.get("expected_pick_ids", []), "inventory.expected_pick_ids"),
        "declared_span_count": _require_strict_int(m.get("declared_span_count"), "inventory.declared_span_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_concept_count": _require_strict_int(m.get("declared_concept_count"), "inventory.declared_concept_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_vocabulary_count": _require_strict_int(m.get("declared_vocabulary_count"), "inventory.declared_vocabulary_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_candidate_count": _require_strict_int(m.get("declared_candidate_count"), "inventory.declared_candidate_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_ambiguous_count": _require_strict_int(m.get("declared_ambiguous_count"), "inventory.declared_ambiguous_count", lo=0, hi=_MAX_COUNT_CEILING),
        "declared_pick_count": _require_strict_int(m.get("declared_pick_count"), "inventory.declared_pick_count", lo=0, hi=_MAX_COUNT_CEILING),
        "inventory_label": _require_opt_text(m.get("inventory_label"), "inventory.inventory_label", max_len=128),
    }
    parse_iso_utc(rec["recorded_at_utc"], "inventory.recorded_at_utc")
    return rec, unsealed, forged


def _validate_description(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, "description")
    _reject_unknown_keys(m, _ALLOWED_DESCRIPTION_KEYS, "description")
    if m.get("schema") != DESCRIPTION_SCHEMA:
        raise VocabularyElicitationFailure("schema_error", f"description.schema must be {DESCRIPTION_SCHEMA!r}")
    unsealed, forged = _check_seal(m, "description_seal", compute_description_seal)
    rec = {
        "schema": DESCRIPTION_SCHEMA,
        "description_id": _require_clean_id(m.get("description_id"), "description.description_id"),
        "run_id": _require_clean_id(m.get("run_id"), "description.run_id"),
        "text": _require_text(m.get("text"), "description.text", max_len=32768, allow_empty=True),
        "description_digest": _require_text(m.get("description_digest"), "description.description_digest", max_len=80),
        "recorded_at_utc": _require_text(m.get("recorded_at_utc"), "description.recorded_at_utc", max_len=64),
        "declared_label": _require_opt_text(m.get("declared_label"), "description.declared_label", max_len=128),
        "declared_scope": _require_opt_text(m.get("declared_scope"), "description.declared_scope", max_len=64),
        "no_vocabulary_fits_claimed": _require_strict_bool(m.get("no_vocabulary_fits_claimed", False), "description.no_vocabulary_fits_claimed"),
    }
    parse_iso_utc(rec["recorded_at_utc"], "description.recorded_at_utc")
    return rec, unsealed, forged


def _validate_span(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"spans[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_SPAN_KEYS, f"spans[{idx}]")
    if m.get("schema") != SPAN_SCHEMA:
        raise VocabularyElicitationFailure("schema_error", f"spans[{idx}].schema must be {SPAN_SCHEMA!r}")
    unsealed, forged = _check_seal(m, "span_seal", compute_span_seal)
    rec = {
        "schema": SPAN_SCHEMA,
        "span_id": _require_clean_id(m.get("span_id"), f"spans[{idx}].span_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"spans[{idx}].run_id"),
        "description_id": _require_clean_id(m.get("description_id"), f"spans[{idx}].description_id"),
        "description_digest": _require_text(m.get("description_digest"), f"spans[{idx}].description_digest", max_len=80),
        "start_offset": _require_strict_int(m.get("start_offset"), f"spans[{idx}].start_offset", lo=0, hi=32768),
        "end_offset": _require_strict_int(m.get("end_offset"), f"spans[{idx}].end_offset", lo=0, hi=32768),
        "span_text": _require_text(m.get("span_text"), f"spans[{idx}].span_text", max_len=1024),
        "recorded_at_utc": _require_text(m.get("recorded_at_utc"), f"spans[{idx}].recorded_at_utc", max_len=64),
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"spans[{idx}].expected_present"),
    }
    parse_iso_utc(rec["recorded_at_utc"], f"spans[{idx}].recorded_at_utc")
    return rec, unsealed, forged


def _validate_concept(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"concepts[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_CONCEPT_KEYS, f"concepts[{idx}]")
    if m.get("schema") != CONCEPT_SCHEMA:
        raise VocabularyElicitationFailure("schema_error", f"concepts[{idx}].schema must be {CONCEPT_SCHEMA!r}")
    unsealed, forged = _check_seal(m, "concept_seal", compute_concept_seal)
    rec = {
        "schema": CONCEPT_SCHEMA,
        "concept_id": _require_clean_id(m.get("concept_id"), f"concepts[{idx}].concept_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"concepts[{idx}].run_id"),
        "span_id": _require_clean_id(m.get("span_id"), f"concepts[{idx}].span_id"),
        "description_digest": _require_text(m.get("description_digest"), f"concepts[{idx}].description_digest", max_len=80),
        "label": _require_text(m.get("label"), f"concepts[{idx}].label", max_len=256),
        "explicitly_unmatched": _require_strict_bool(m.get("explicitly_unmatched", False), f"concepts[{idx}].explicitly_unmatched"),
        "unmatched_rationale": _require_opt_text(m.get("unmatched_rationale"), f"concepts[{idx}].unmatched_rationale", max_len=512),
        "recorded_at_utc": _require_text(m.get("recorded_at_utc"), f"concepts[{idx}].recorded_at_utc", max_len=64),
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"concepts[{idx}].expected_present"),
    }
    parse_iso_utc(rec["recorded_at_utc"], f"concepts[{idx}].recorded_at_utc")
    return rec, unsealed, forged


def _validate_vocabulary(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"vocabularies[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_VOCABULARY_KEYS, f"vocabularies[{idx}]")
    if m.get("schema") != VOCABULARY_SCHEMA:
        raise VocabularyElicitationFailure("schema_error", f"vocabularies[{idx}].schema must be {VOCABULARY_SCHEMA!r}")
    unsealed, forged = _check_seal(m, "vocabulary_seal", compute_vocabulary_seal)
    rec = {
        "schema": VOCABULARY_SCHEMA,
        "vocabulary_id": _require_clean_id(m.get("vocabulary_id"), f"vocabularies[{idx}].vocabulary_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"vocabularies[{idx}].run_id"),
        "vocabulary_name": _require_text(m.get("vocabulary_name"), f"vocabularies[{idx}].vocabulary_name", max_len=128),
        "record_kind": _require_text(m.get("record_kind", "vocabulary_data"), f"vocabularies[{idx}].record_kind", max_len=64),
        "term_ids": _require_clean_id_list(m.get("term_ids", []), f"vocabularies[{idx}].term_ids"),
        "rule_ids": _require_clean_id_list(m.get("rule_ids", []), f"vocabularies[{idx}].rule_ids"),
        "recorded_at_utc": _require_text(m.get("recorded_at_utc"), f"vocabularies[{idx}].recorded_at_utc", max_len=64),
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"vocabularies[{idx}].expected_present"),
    }
    parse_iso_utc(rec["recorded_at_utc"], f"vocabularies[{idx}].recorded_at_utc")
    return rec, unsealed, forged


def _validate_candidate(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"candidate_terms[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_CANDIDATE_KEYS, f"candidate_terms[{idx}]")
    if m.get("schema") != CANDIDATE_SCHEMA:
        raise VocabularyElicitationFailure("schema_error", f"candidate_terms[{idx}].schema must be {CANDIDATE_SCHEMA!r}")
    unsealed, forged = _check_seal(m, "candidate_seal", compute_candidate_seal)
    rec = {
        "schema": CANDIDATE_SCHEMA,
        "candidate_id": _require_clean_id(m.get("candidate_id"), f"candidate_terms[{idx}].candidate_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"candidate_terms[{idx}].run_id"),
        "span_id": _require_clean_id(m.get("span_id"), f"candidate_terms[{idx}].span_id"),
        "concept_id": _require_clean_id(m.get("concept_id"), f"candidate_terms[{idx}].concept_id"),
        "vocabulary_id": _require_clean_id(m.get("vocabulary_id"), f"candidate_terms[{idx}].vocabulary_id"),
        "term_id": _require_clean_id(m.get("term_id"), f"candidate_terms[{idx}].term_id"),
        "surface_text": _require_text(m.get("surface_text"), f"candidate_terms[{idx}].surface_text", max_len=256),
        "description_digest": _require_text(m.get("description_digest"), f"candidate_terms[{idx}].description_digest", max_len=80),
        "proposer_role": _require_text(m.get("proposer_role", "proposer"), f"candidate_terms[{idx}].proposer_role", max_len=64),
        "auto_adopted": _require_strict_bool(m.get("auto_adopted", False), f"candidate_terms[{idx}].auto_adopted"),
        "claimed_status": _require_text(m.get("claimed_status", "candidate"), f"candidate_terms[{idx}].claimed_status", max_len=64),
        "label_equivalence_claimed": _require_strict_bool(
            m.get("label_equivalence_claimed", False), f"candidate_terms[{idx}].label_equivalence_claimed"
        ),
        "rationale_text": _require_text(m.get("rationale_text", "Candidate term proposed from span provenance."), f"candidate_terms[{idx}].rationale_text", max_len=512),
        "recorded_at_utc": _require_text(m.get("recorded_at_utc"), f"candidate_terms[{idx}].recorded_at_utc", max_len=64),
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"candidate_terms[{idx}].expected_present"),
    }
    parse_iso_utc(rec["recorded_at_utc"], f"candidate_terms[{idx}].recorded_at_utc")
    return rec, unsealed, forged


def _validate_ambiguous(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"ambiguous_queue[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_AMBIGUOUS_KEYS, f"ambiguous_queue[{idx}]")
    if m.get("schema") != AMBIGUOUS_SCHEMA:
        raise VocabularyElicitationFailure("schema_error", f"ambiguous_queue[{idx}].schema must be {AMBIGUOUS_SCHEMA!r}")
    unsealed, forged = _check_seal(m, "ambiguous_seal", compute_ambiguous_seal)
    rec = {
        "schema": AMBIGUOUS_SCHEMA,
        "ambiguous_id": _require_clean_id(m.get("ambiguous_id"), f"ambiguous_queue[{idx}].ambiguous_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"ambiguous_queue[{idx}].run_id"),
        "concept_id": _require_clean_id(m.get("concept_id"), f"ambiguous_queue[{idx}].concept_id"),
        "candidate_ids": _require_clean_id_list(m.get("candidate_ids", []), f"ambiguous_queue[{idx}].candidate_ids"),
        "vocabulary_ids": _require_clean_id_list(m.get("vocabulary_ids", []), f"ambiguous_queue[{idx}].vocabulary_ids"),
        "description_digest": _require_text(m.get("description_digest"), f"ambiguous_queue[{idx}].description_digest", max_len=80),
        "resolution_status": _require_text(m.get("resolution_status", "queued"), f"ambiguous_queue[{idx}].resolution_status", max_len=64),
        "resolution_rationale": _require_opt_text(m.get("resolution_rationale"), f"ambiguous_queue[{idx}].resolution_rationale", max_len=512),
        "resolved_pick_id": _require_opt_clean_id(m.get("resolved_pick_id"), f"ambiguous_queue[{idx}].resolved_pick_id"),
        "recorded_at_utc": _require_text(m.get("recorded_at_utc"), f"ambiguous_queue[{idx}].recorded_at_utc", max_len=64),
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"ambiguous_queue[{idx}].expected_present"),
    }
    parse_iso_utc(rec["recorded_at_utc"], f"ambiguous_queue[{idx}].recorded_at_utc")
    return rec, unsealed, forged


def _validate_pick(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"pick_records[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_PICK_KEYS, f"pick_records[{idx}]")
    if m.get("schema") != PICK_SCHEMA:
        raise VocabularyElicitationFailure("schema_error", f"pick_records[{idx}].schema must be {PICK_SCHEMA!r}")
    unsealed, forged = _check_seal(m, "pick_seal", compute_pick_seal)
    rec = {
        "schema": PICK_SCHEMA,
        "pick_id": _require_clean_id(m.get("pick_id"), f"pick_records[{idx}].pick_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"pick_records[{idx}].run_id"),
        "candidate_id": _require_clean_id(m.get("candidate_id"), f"pick_records[{idx}].candidate_id"),
        "concept_id": _require_clean_id(m.get("concept_id"), f"pick_records[{idx}].concept_id"),
        "vocabulary_id": _require_clean_id(m.get("vocabulary_id"), f"pick_records[{idx}].vocabulary_id"),
        "term_id": _require_clean_id(m.get("term_id"), f"pick_records[{idx}].term_id"),
        "picker_role": _require_text(m.get("picker_role", "human_picker"), f"pick_records[{idx}].picker_role", max_len=64),
        "decision": _require_text(m.get("decision", "adopt"), f"pick_records[{idx}].decision", max_len=64),
        "rationale_text": _require_text(m.get("rationale_text", ""), f"pick_records[{idx}].rationale_text", max_len=512),
        "description_digest": _require_text(m.get("description_digest"), f"pick_records[{idx}].description_digest", max_len=80),
        "recorded_at_utc": _require_text(m.get("recorded_at_utc"), f"pick_records[{idx}].recorded_at_utc", max_len=64),
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"pick_records[{idx}].expected_present"),
    }
    parse_iso_utc(rec["recorded_at_utc"], f"pick_records[{idx}].recorded_at_utc")
    return rec, unsealed, forged


def evaluate_vocabulary_elicitation(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    description: Mapping[str, Any] | None = None,
    spans: Sequence[Mapping[str, Any]] | None = None,
    concepts: Sequence[Mapping[str, Any]] | None = None,
    vocabularies: Sequence[Mapping[str, Any]] | None = None,
    candidate_terms: Sequence[Mapping[str, Any]] | None = None,
    ambiguous_queue: Sequence[Mapping[str, Any]] | None = None,
    pick_records: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate vocabulary-first elicitation from domain description with strict provenance and seals."""
    eff_policy, policy_defaulted = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)
    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_node = _require_opt_clean_id(node_id, "node_id")
    eff_label = _require_opt_text(declared_label, "declared_label", max_len=128)
    eff_scope = _require_opt_text(declared_scope, "declared_scope", max_len=64)

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []
    if policy_defaulted:
        caveats.append("policy_defaulted_to_bounded_defaults")

    secret_hit_count = 0
    if eff_label is not None:
        if scan_secret_shapes(eff_label):
            secret_hit_count += 1
            eff_label = _REDACTED_LABEL
            refusals.append("secret_shaped_content_refused")
            contradictions.append("secret_shaped_declared_label")
        elif _IDENTIFIER_RE.search(eff_label):
            eff_label = _REDACTED_LABEL
            refusals.append("identifier_label_refused")
            contradictions.append("identifier_label_redacted:declared_label")
    if eff_scope is not None:
        if scan_secret_shapes(eff_scope):
            secret_hit_count += 1
            eff_scope = _REDACTED_LABEL
            refusals.append("secret_shaped_content_refused")
            contradictions.append("secret_shaped_declared_scope")
        elif _IDENTIFIER_RE.search(eff_scope):
            eff_scope = _REDACTED_LABEL
            refusals.append("identifier_label_refused")
            contradictions.append("identifier_label_redacted:declared_scope")

    eff_label_norm = _norm_key(eff_label) if eff_label else None
    is_whole_claim = bool(eff_scope and is_fleet_whole_scope(eff_scope))

    if surface is not None:
        surface = _require_text(surface, "surface", max_len=64)
        if surface in DE_SCOPED_SURFACES:
            raise VocabularyElicitationFailure("unsupported_surface", f"de-scoped surface {surface!r} is parked pending a bounds decision")
        if surface not in WIRED_SURFACES:
            raise VocabularyElicitationFailure("unsupported_surface", f"unknown surface {surface!r}")

    as_of_dt: datetime | None = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    if reference_policy is not None:
        ref_pol, _ = validate_policy(reference_policy)
        if (
            eff_policy["max_concepts"] < ref_pol["max_concepts"]
            or eff_policy["max_age_seconds"] > ref_pol["max_age_seconds"]
            or eff_policy["min_ambiguity_fanout"] > ref_pol["min_ambiguity_fanout"]
        ):
            refusals.append("policy_weakened_vs_reference_refused")
            contradictions.append("policy_weakened_vs_reference")

    stale_elicitation = False
    unsealed_record_count = 0
    out_of_inventory_count = 0
    ambiguous_polarity_count = 0
    missing_gate_count = 0
    duplicate_count = 0
    ghost_count = 0

    def _check_freshness(ts_str: str, label: str) -> bool:
        nonlocal stale_elicitation
        if as_of_dt is None:
            return False
        dt = parse_iso_utc(ts_str, label)
        age = (as_of_dt - dt).total_seconds()
        if age < 0:
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_timestamp:{label}")
            return False
        if age > eff_policy["max_age_seconds"]:
            stale_elicitation = True
            reasons.append("stale_record_timestamp")
            caveats.append(f"stale_timestamp:{label}")
            return True
        return False

    def _scan_text_field(val: str, tag: str) -> bool:
        nonlocal secret_hit_count
        if scan_secret_shapes(val):
            secret_hit_count += 1
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shaped:{tag}")
            return True
        return False

    # 1. Inventory & reference inventory checks.
    expected_desc_id: str | None = None
    expected_span_ids: set[str] = set()
    expected_concept_ids: set[str] = set()
    expected_vocab_ids: set[str] = set()
    expected_candidate_ids: set[str] = set()
    expected_ambig_ids: set[str] = set()
    expected_pick_ids: set[str] = set()
    declared_counts: dict[str, int | None] = {
        "spans": None,
        "concepts": None,
        "vocabularies": None,
        "candidates": None,
        "ambiguous": None,
        "picks": None,
    }

    if inventory is None:
        missing_gate_count += 1
        reasons.append("missing_inventory")
    else:
        inv, inv_unsealed, inv_forged = _validate_inventory(inventory)
        if inv_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_inventory_record")
        if inv_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_inventory_seal")
        if eff_rid is not None and inv["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_inventory")
        _check_freshness(inv["recorded_at_utc"], "inventory.recorded_at_utc")
        if inv["inventory_label"] is not None:
            _scan_text_field(inv["inventory_label"], "inventory_label")
            if _IDENTIFIER_RE.search(inv["inventory_label"]):
                refusals.append("identifier_label_refused")
                contradictions.append("identifier_label_redacted:inventory")
        expected_desc_id = inv["expected_description_id"]
        expected_span_ids = set(inv["expected_span_ids"])
        expected_concept_ids = set(inv["expected_concept_ids"])
        expected_vocab_ids = set(inv["expected_vocabulary_ids"])
        expected_candidate_ids = set(inv["expected_candidate_ids"])
        expected_ambig_ids = set(inv["expected_ambiguous_ids"])
        expected_pick_ids = set(inv["expected_pick_ids"])
        declared_counts = {
            "spans": inv["declared_span_count"],
            "concepts": inv["declared_concept_count"],
            "vocabularies": inv["declared_vocabulary_count"],
            "candidates": inv["declared_candidate_count"],
            "ambiguous": inv["declared_ambiguous_count"],
            "picks": inv["declared_pick_count"],
        }
        if (
            inv["inventory_label"] is not None
            and not expected_span_ids
            and not expected_concept_ids
            and not expected_vocab_ids
            and inv["declared_concept_count"] == 0
        ):
            missing_gate_count += 1
            reasons.append("label_only_inventory_unverified")
        for label_k, dec_v, exp_set in (
            ("span", inv["declared_span_count"], expected_span_ids),
            ("concept", inv["declared_concept_count"], expected_concept_ids),
            ("vocabulary", inv["declared_vocabulary_count"], expected_vocab_ids),
            ("candidate", inv["declared_candidate_count"], expected_candidate_ids),
            ("ambiguous", inv["declared_ambiguous_count"], expected_ambig_ids),
            ("pick", inv["declared_pick_count"], expected_pick_ids),
        ):
            if dec_v != len(exp_set):
                reasons.append(f"inventory_declared_{label_k}_count_mismatch")
                caveats.append(f"declared_{label_k}:{dec_v}!=len:{len(exp_set)}")

    if reference_inventory is not None:
        ref_inv, _, ref_forged = _validate_inventory(reference_inventory)
        if ref_forged:
            refusals.append("forged_reference_inventory_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        if inventory is not None:
            if (
                expected_span_ids < set(ref_inv["expected_span_ids"])
                or expected_concept_ids < set(ref_inv["expected_concept_ids"])
                or expected_vocab_ids < set(ref_inv["expected_vocabulary_ids"])
            ):
                refusals.append("inventory_weakened_refused")
                contradictions.append("inventory_shrunk_vs_reference")
                if is_whole_claim:
                    refusals.append("subset_presented_whole_refused")
                    contradictions.append("whole_scope_subset_vs_reference")
    elif is_whole_claim:
        missing_gate_count += 1
        reasons.append("whole_scope_missing_reference_inventory")

    # 2. Domain description validation & digest binding.
    desc_rec: dict[str, Any] | None = None
    active_desc_id = "unknown"
    active_desc_digest = ""
    active_desc_text = ""
    no_vocab_fits_claimed = False
    if description is None:
        missing_gate_count += 1
        reasons.append("missing_description")
    else:
        dr, dr_unsealed, dr_forged = _validate_description(description)
        desc_rec = dr
        if dr_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_description_record")
        if dr_forged:
            refusals.append("forged_description_seal_refused")
            contradictions.append("forged_description_seal")
        if eff_rid is not None and dr["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_description")
        _check_freshness(dr["recorded_at_utc"], "description.recorded_at_utc")
        active_desc_id = dr["description_id"]
        active_desc_text = dr["text"]
        if expected_desc_id is not None and active_desc_id != expected_desc_id:
            reasons.append("description_id_inventory_mismatch")
        _scan_text_field(dr["text"], "description.text")
        if dr["declared_label"] is not None:
            if not _scan_text_field(dr["declared_label"], "description.declared_label"):
                if _IDENTIFIER_RE.search(dr["declared_label"]):
                    refusals.append("identifier_label_refused")
                    contradictions.append("identifier_label_redacted:description.declared_label")
                elif eff_label_norm is None:
                    eff_label_norm = _norm_key(dr["declared_label"])
        if dr["declared_scope"] is not None:
            if not _scan_text_field(dr["declared_scope"], "description.declared_scope"):
                if _IDENTIFIER_RE.search(dr["declared_scope"]):
                    refusals.append("identifier_label_refused")
                    contradictions.append("identifier_label_redacted:description.declared_scope")
                elif is_fleet_whole_scope(dr["declared_scope"]):
                    is_whole_claim = True
                    if reference_inventory is None:
                        missing_gate_count += 1
                        reasons.append("whole_scope_missing_reference_inventory")
        no_vocab_fits_claimed = bool(dr["no_vocabulary_fits_claimed"])
        _, _, d_unk_enc = decode_obfuscated_variants(dr["text"])
        if d_unk_enc:
            reasons.append("encoded_or_obfuscated_content_unknown")
            caveats.append("unknown_encoding_description")
        if not dr["text"].strip():
            missing_gate_count += 1
            reasons.append("empty_description_text")
        elif _pg_is_degenerate_text(dr["text"]):
            reasons.append("degenerate_description_text")
        computed_digest = compute_description_digest(dr["text"])
        if _is_degenerate_digest(dr["description_digest"]) or dr["description_digest"] != computed_digest:
            stale_elicitation = True
            active_desc_digest = computed_digest
            reasons.append("description_digest_mismatch")
            caveats.append("edited_description_invalidates_prior_candidates")
            if eff_label_norm in FAVOURABLE_LABELS:
                refusals.append("stale_description_digest_refused")
                contradictions.append("edited_description_claimed_current")
        else:
            active_desc_digest = dr["description_digest"]

    # Check evidence-by-label shortcut.
    if eff_label_norm in _EVIDENCE_BY_LABEL_SET:
        refusals.append("evidence_by_label_refused")
        contradictions.append(f"evidence_by_label:{eff_label_norm}")

    # 3. Description spans validation (offset & digest provenance).
    raw_spans_seq = [] if spans is None else list(spans)
    if spans is None:
        missing_gate_count += 1
        reasons.append("missing_spans")
    elif len(raw_spans_seq) > eff_policy["max_spans"]:
        raise VocabularyElicitationFailure("bound_error", f"spans exceeds max_spans={eff_policy['max_spans']}")

    span_map: dict[str, dict[str, Any]] = {}
    span_sem_seen: dict[tuple[int, int, str], str] = {}
    for sp, sp_unsealed, sp_forged in sorted(
        (_validate_span(s, i) for i, s in enumerate(raw_spans_seq)),
        key=lambda t: t[0]["span_id"],
    ):
        sid = sp["span_id"]
        if sp_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_span_record")
        if sp_forged:
            refusals.append("forged_span_seal_refused")
            contradictions.append(f"forged_span_seal:{sid}")
        if eff_rid is not None and sp["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_span:{sid}")
        _check_freshness(sp["recorded_at_utc"], f"span.{sid}.recorded_at_utc")
        _scan_text_field(sp["span_text"], f"span:{sid}")
        if sid in span_map:
            duplicate_count += 1
            refusals.append("duplicate_span_refused")
            contradictions.append(f"duplicate_span:{sid}")
            continue
        sem_sp = (sp["start_offset"], sp["end_offset"], semantic_text_key(sp["span_text"]))
        if sem_sp in span_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_span_refused")
            contradictions.append(f"duplicate_span_range:{sid}:{span_sem_seen[sem_sp]}")
            continue
        span_sem_seen[sem_sp] = sid
        if desc_rec is not None:
            if sp["description_id"] != active_desc_id:
                refusals.append("cross_description_span_refused")
                contradictions.append(f"span_description_id_mismatch:{sid}")
            if sp["description_digest"] != active_desc_digest:
                stale_elicitation = True
                reasons.append("stale_span_description_digest")
                caveats.append(f"stale_span:{sid}")
            if sp["end_offset"] <= sp["start_offset"] or sp["end_offset"] > len(active_desc_text):
                refusals.append("invalid_span_offset_refused")
                contradictions.append(f"span_offset_out_of_bounds:{sid}")
            elif active_desc_text[sp["start_offset"] : sp["end_offset"]] != sp["span_text"]:
                refusals.append("span_text_mismatch_refused")
                contradictions.append(f"span_text_slice_mismatch:{sid}")
        if not sp["expected_present"] or (expected_span_ids and sid not in expected_span_ids):
            ghost_count += 1
            reasons.append("ghost_span_unresolved")
            caveats.append(f"ghost_span:{sid}")
        span_map[sid] = sp

    if expected_span_ids and set(span_map.keys()) != expected_span_ids:
        reasons.append("span_inventory_mismatch")

    # 4. Vocabularies validation (ontologies are data, rules are edges).
    raw_vocabs_seq = [] if vocabularies is None else list(vocabularies)
    if vocabularies is None:
        missing_gate_count += 1
        reasons.append("missing_vocabularies")
    elif len(raw_vocabs_seq) > eff_policy["max_vocabularies"]:
        raise VocabularyElicitationFailure("bound_error", f"vocabularies exceeds max_vocabularies={eff_policy['max_vocabularies']}")

    vocab_map: dict[str, dict[str, Any]] = {}
    vocab_terms: dict[str, set[str]] = {}
    for vb, vb_unsealed, vb_forged in sorted(
        (_validate_vocabulary(v, i) for i, v in enumerate(raw_vocabs_seq)),
        key=lambda t: t[0]["vocabulary_id"],
    ):
        vid = vb["vocabulary_id"]
        if vb_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_vocabulary_record")
        if vb_forged:
            refusals.append("forged_vocabulary_seal_refused")
            contradictions.append(f"forged_vocabulary_seal:{vid}")
        if eff_rid is not None and vb["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_vocabulary:{vid}")
        _check_freshness(vb["recorded_at_utc"], f"vocabulary.{vid}.recorded_at_utc")
        _scan_text_field(vb["vocabulary_name"], f"vocabulary:{vid}")
        if vb["record_kind"] not in ONTOLOGY_RECORD_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_record_kind_refused")
            contradictions.append(f"unknown_vocabulary_kind:{vid}")
        # Ontologies are data; rules are edges — rules-only definitions are malformed.
        if vb["record_kind"] == "rules_only" or (vb["rule_ids"] and not vb["term_ids"]):
            refusals.append("rules_only_ontology_malformed_refused")
            contradictions.append(f"rules_only_ontology:{vid}")
        if vid in vocab_map:
            duplicate_count += 1
            refusals.append("duplicate_vocabulary_refused")
            contradictions.append(f"duplicate_vocabulary:{vid}")
            continue
        if not vb["expected_present"] or (expected_vocab_ids and vid not in expected_vocab_ids):
            ghost_count += 1
            reasons.append("ghost_vocabulary_unresolved")
            caveats.append(f"ghost_vocabulary:{vid}")
        vocab_map[vid] = vb
        vocab_terms[vid] = set(vb["term_ids"])

    if expected_vocab_ids and set(vocab_map.keys()) != expected_vocab_ids:
        reasons.append("vocabulary_inventory_mismatch")

    # 5. Concepts validation (deduped by ID and semantic span+label).
    raw_concepts_seq = [] if concepts is None else list(concepts)
    if concepts is None:
        missing_gate_count += 1
        reasons.append("missing_concepts")
    elif len(raw_concepts_seq) > eff_policy["max_concepts"]:
        raise VocabularyElicitationFailure("bound_error", f"concepts exceeds max_concepts={eff_policy['max_concepts']}")

    concept_map: dict[str, dict[str, Any]] = {}
    concept_sem_seen: dict[tuple[str, str], str] = {}
    for cn, cn_unsealed, cn_forged in sorted(
        (_validate_concept(c, i) for i, c in enumerate(raw_concepts_seq)),
        key=lambda t: t[0]["concept_id"],
    ):
        cid = cn["concept_id"]
        if cn_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_concept_record")
        if cn_forged:
            refusals.append("forged_concept_seal_refused")
            contradictions.append(f"forged_concept_seal:{cid}")
        if eff_rid is not None and cn["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_concept:{cid}")
        _check_freshness(cn["recorded_at_utc"], f"concept.{cid}.recorded_at_utc")
        _scan_text_field(cn["label"], f"concept:{cid}")
        if _is_degenerate_label_or_surface(cn["label"]) or not _label_content_tokens(cn["label"]):
            refusals.append("degenerate_concept_label_refused")
            contradictions.append(f"degenerate_concept_label:{cid}")
        if cn["unmatched_rationale"] is not None:
            _scan_text_field(cn["unmatched_rationale"], f"concept_unmatched:{cid}")
        if cid in concept_map:
            duplicate_count += 1
            refusals.append("duplicate_concept_refused")
            contradictions.append(f"duplicate_concept:{cid}")
            continue
        sem_cn = (cn["span_id"], semantic_text_key(cn["label"]))
        if sem_cn in concept_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_concept_refused")
            contradictions.append(f"duplicate_semantic_concept:{cid}:{concept_sem_seen[sem_cn]}")
            continue
        concept_sem_seen[sem_cn] = cid
        if cn["span_id"] not in span_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_span_refused")
            contradictions.append(f"concept_unknown_span:{cid}:{cn['span_id']}")
        if desc_rec is not None and cn["description_digest"] != active_desc_digest:
            stale_elicitation = True
            reasons.append("stale_concept_description_digest")
            caveats.append(f"stale_concept:{cid}")
        if not cn["expected_present"] or (expected_concept_ids and cid not in expected_concept_ids):
            ghost_count += 1
            reasons.append("ghost_concept_unresolved")
            caveats.append(f"ghost_concept:{cid}")
        concept_map[cid] = cn

    if expected_concept_ids and set(concept_map.keys()) != expected_concept_ids:
        reasons.append("concept_inventory_mismatch")
        if (expected_concept_ids - set(concept_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_concepts")

    # 6. Candidate terms validation (proposer output is data only).
    raw_cands_seq = [] if candidate_terms is None else list(candidate_terms)
    if candidate_terms is None:
        missing_gate_count += 1
        reasons.append("missing_candidate_terms")
    elif len(raw_cands_seq) > eff_policy["max_candidates"]:
        raise VocabularyElicitationFailure("bound_error", f"candidate_terms exceeds max_candidates={eff_policy['max_candidates']}")

    cand_map: dict[str, dict[str, Any]] = {}
    cand_pair_seen: dict[tuple[str, str, str], str] = {}
    cands_by_concept: dict[str, list[dict[str, Any]]] = {cid: [] for cid in concept_map}
    vocab_term_pairs_by_concept: dict[str, set[tuple[str, str]]] = {cid: set() for cid in concept_map}

    for cd, cd_unsealed, cd_forged in sorted(
        (_validate_candidate(c, i) for i, c in enumerate(raw_cands_seq)),
        key=lambda t: t[0]["candidate_id"],
    ):
        cdid = cd["candidate_id"]
        if cd_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_candidate_record")
        if cd_forged:
            refusals.append("forged_candidate_seal_refused")
            contradictions.append(f"forged_candidate_seal:{cdid}")
        if eff_rid is not None and cd["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_candidate:{cdid}")
        _check_freshness(cd["recorded_at_utc"], f"candidate.{cdid}.recorded_at_utc")
        _scan_text_field(cd["surface_text"], f"candidate:{cdid}")
        _scan_text_field(cd["rationale_text"], f"candidate_rationale:{cdid}")
        if _is_degenerate_label_or_surface(cd["surface_text"]):
            refusals.append("degenerate_candidate_surface_refused")
            contradictions.append(f"degenerate_candidate_surface:{cdid}")
        elif cd["span_id"] in span_map:
            sp_txt = span_map[cd["span_id"]]["span_text"]
            if _surface_reconcile_key(cd["surface_text"]) != _surface_reconcile_key(sp_txt):
                refusals.append("candidate_surface_span_mismatch_refused")
                contradictions.append(f"candidate_surface_mismatch:{cdid}:{cd['span_id']}")
        if cdid in cand_map:
            duplicate_count += 1
            refusals.append("duplicate_candidate_refused")
            contradictions.append(f"duplicate_candidate:{cdid}")
            continue
        pair_k = (cd["concept_id"], cd["vocabulary_id"], cd["term_id"])
        if pair_k in cand_pair_seen:
            duplicate_count += 1
            refusals.append("duplicate_candidate_refused")
            contradictions.append(f"duplicate_candidate_term_pair:{cdid}:{cand_pair_seen[pair_k]}")
            continue
        cand_pair_seen[pair_k] = cdid
        if _norm_key(cd["proposer_role"]) not in PROPOSER_ROLES:
            refusals.append("invalid_proposer_role_refused")
            contradictions.append(f"role_swap_candidate:{cdid}:{cd['proposer_role']}")
        if cd["auto_adopted"]:
            refusals.append("auto_adopt_without_pick_refused")
            contradictions.append(f"candidate_auto_adopted:{cdid}")
        if _norm_key(cd["claimed_status"]) in ("adopted", "approved", "accepted", "picked"):
            refusals.append("auto_adopt_without_pick_refused")
            contradictions.append(f"candidate_claimed_adopted:{cdid}")
        if cd["label_equivalence_claimed"]:
            refusals.append("label_match_equivalence_refused")
            contradictions.append(f"label_equivalence_claimed:{cdid}")
        if cd["span_id"] not in span_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_span_refused")
            contradictions.append(f"candidate_unknown_span:{cdid}:{cd['span_id']}")
        if cd["concept_id"] not in concept_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_concept_refused")
            contradictions.append(f"candidate_unknown_concept:{cdid}:{cd['concept_id']}")
        if cd["vocabulary_id"] not in vocab_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_vocabulary_refused")
            contradictions.append(f"candidate_unknown_vocab:{cdid}:{cd['vocabulary_id']}")
        elif cd["term_id"] not in vocab_terms[cd["vocabulary_id"]]:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_refused")
            contradictions.append(f"candidate_unknown_term:{cdid}:{cd['vocabulary_id']}:{cd['term_id']}")
        if desc_rec is not None and cd["description_digest"] != active_desc_digest:
            stale_elicitation = True
            reasons.append("stale_candidate_description_digest")
            caveats.append(f"stale_candidate:{cdid}")
        c_pol = analyze_closed_polarity(cd["rationale_text"], role="generic")
        if c_pol.polarity == "degenerate":
            refusals.append("degenerate_candidate_rationale_refused")
            contradictions.append(f"degenerate_candidate_rationale:{cdid}")
        elif c_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_candidate_polarity")
            caveats.append(f"candidate_polarity_shape:{cdid}:{c_pol.shape}")
        if not cd["expected_present"] or (expected_candidate_ids and cdid not in expected_candidate_ids):
            ghost_count += 1
            reasons.append("ghost_candidate_unresolved")
            caveats.append(f"ghost_candidate:{cdid}")
        cand_map[cdid] = cd
        if cd["concept_id"] in cands_by_concept:
            cands_by_concept[cd["concept_id"]].append(cd)
            vocab_term_pairs_by_concept[cd["concept_id"]].add((cd["vocabulary_id"], cd["term_id"]))

    if expected_candidate_ids and set(cand_map.keys()) != expected_candidate_ids:
        reasons.append("candidate_inventory_mismatch")

    # Concept label binding check: non-degenerate label must bind to cited span/valid candidate terms.
    for _cid, _cn in concept_map.items():
        if _cn["span_id"] not in span_map:
            continue
        _cands = cands_by_concept.get(_cid, [])
        if _cn["explicitly_unmatched"] and not _cands:
            continue
        _lbl_toks = _label_content_tokens(_cn["label"])
        if not _lbl_toks:
            continue
        _anchor_toks = _label_content_tokens(span_map[_cn["span_id"]]["span_text"])
        for _cd in _cands:
            if _cd["vocabulary_id"] in vocab_terms and _cd["term_id"] in vocab_terms[_cd["vocabulary_id"]]:
                _anchor_toks |= {
                    t
                    for t in _label_content_tokens(_cd["term_id"])
                    if t != "term" and not t.isdigit()
                }
        if not _lbl_toks.issubset(_anchor_toks):
            refusals.append("concept_label_span_mismatch_refused")
            contradictions.append(f"concept_label_mismatch:{_cid}:{_cn['span_id']}")

    # 7. Pick records validation (adoption requires explicit human pick with affirmed polarity).
    raw_picks_seq = [] if pick_records is None else list(pick_records)
    if pick_records is None:
        missing_gate_count += 1
        reasons.append("missing_pick_records")
    elif len(raw_picks_seq) > eff_policy["max_picks"]:
        raise VocabularyElicitationFailure("bound_error", f"pick_records exceeds max_picks={eff_policy['max_picks']}")

    pick_map: dict[str, dict[str, Any]] = {}
    valid_adopt_picks_by_concept: dict[str, list[dict[str, Any]]] = {cid: [] for cid in concept_map}
    pick_audits: list[dict[str, Any]] = []
    for pk, pk_unsealed, pk_forged in sorted(
        (_validate_pick(p, i) for i, p in enumerate(raw_picks_seq)),
        key=lambda t: t[0]["pick_id"],
    ):
        pkid = pk["pick_id"]
        if pk_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_pick_record")
        if pk_forged:
            refusals.append("forged_pick_seal_refused")
            contradictions.append(f"forged_pick_seal:{pkid}")
        if eff_rid is not None and pk["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_pick:{pkid}")
        _check_freshness(pk["recorded_at_utc"], f"pick.{pkid}.recorded_at_utc")
        _scan_text_field(pk["rationale_text"], f"pick_rationale:{pkid}")
        if pkid in pick_map:
            duplicate_count += 1
            refusals.append("duplicate_pick_refused")
            contradictions.append(f"duplicate_pick:{pkid}")
            continue
        pick_map[pkid] = pk

        p_status = "valid_pick"
        if _norm_key(pk["picker_role"]) not in HUMAN_PICKER_ROLES:
            refusals.append("proposer_cannot_pick_refused")
            contradictions.append(f"role_swap_pick:{pkid}:{pk['picker_role']}")
            p_status = "blocked_role_swap"
        if pk["decision"] not in PICK_DECISIONS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_pick_decision_refused")
            contradictions.append(f"unknown_pick_decision:{pkid}:{pk['decision']}")
            p_status = "blocked_unknown_decision"
        if pk["candidate_id"] not in cand_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_candidate_refused")
            contradictions.append(f"pick_unknown_candidate:{pkid}:{pk['candidate_id']}")
            p_status = "blocked_missing_candidate"
        else:
            cand = cand_map[pk["candidate_id"]]
            if (
                pk["concept_id"] != cand["concept_id"]
                or pk["vocabulary_id"] != cand["vocabulary_id"]
                or pk["term_id"] != cand["term_id"]
            ):
                refusals.append("pick_candidate_binding_mismatch_refused")
                contradictions.append(f"pick_candidate_mismatch:{pkid}")
                p_status = "blocked_binding_mismatch"
            cand_dt = parse_iso_utc(cand["recorded_at_utc"], f"candidate.{cand['candidate_id']}.recorded_at_utc")
            pick_dt = parse_iso_utc(pk["recorded_at_utc"], f"pick.{pkid}.recorded_at_utc")
            if pick_dt <= cand_dt:
                refusals.append("pick_before_candidate_refused")
                contradictions.append(f"pick_timestamp_order:{pkid}:{pk['candidate_id']}")
                p_status = "blocked_timestamp_order"
        if desc_rec is not None and pk["description_digest"] != active_desc_digest:
            stale_elicitation = True
            reasons.append("stale_pick_description_digest")
            caveats.append(f"stale_pick:{pkid}")
            p_status = "stale_pick"
        p_pol = analyze_closed_polarity(pk["rationale_text"], role="generic")
        if p_pol.polarity == "degenerate":
            refusals.append("degenerate_pick_rationale_refused")
            contradictions.append(f"degenerate_pick_rationale:{pkid}")
            p_status = "blocked_degenerate_rationale"
        elif p_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_pick_polarity")
            caveats.append(f"pick_polarity_shape:{pkid}:{p_pol.shape}")
            if pk["decision"] == "adopt":
                p_status = "unknown_pick_polarity"
        elif p_pol.polarity == "negated" and pk["decision"] == "adopt":
            refusals.append("negated_pick_adoption_refused")
            contradictions.append(f"negated_pick_adopt:{pkid}")
            p_status = "blocked_negated_adopt"
        if pk["candidate_id"] in cand_map:
            cand = cand_map[pk["candidate_id"]]
            known_term_ids: set[str] = {t for ts in vocab_terms.values() for t in ts}
            known_term_ids |= {c["term_id"] for c in cand_map.values()}
            mentioned_terms = {t.lower() for t in _TERM_ID_MENTION_RE.findall(pk["rationale_text"])}
            for kt in known_term_ids:
                if _mentions_id(pk["rationale_text"], kt):
                    mentioned_terms.add(kt.lower())
            wrong_terms = sorted(t for t in mentioned_terms if t != pk["term_id"].lower())
            mentioned_spans = {s.lower() for s in _SPAN_ID_MENTION_RE.findall(pk["rationale_text"])}
            for ks in span_map:
                if _mentions_id(pk["rationale_text"], ks):
                    mentioned_spans.add(ks.lower())
            wrong_spans = sorted(s for s in mentioned_spans if s != cand["span_id"].lower())
            if wrong_terms or wrong_spans:
                refusals.append("pick_rationale_binding_mismatch_refused")
                contradictions.append(f"pick_rationale_wrong_ref:{pkid}")
                p_status = "blocked_rationale_mismatch"
            elif (
                pk["decision"] == "adopt"
                and p_pol.polarity == "affirmed"
                and (
                    not _mentions_id(pk["rationale_text"], pk["term_id"])
                    or not _mentions_id(pk["rationale_text"], cand["span_id"])
                )
            ):
                refusals.append("pick_rationale_unbound_refused")
                contradictions.append(f"pick_rationale_missing_ref:{pkid}")
                p_status = "blocked_rationale_unbound"
        if not pk["expected_present"] or (expected_pick_ids and pkid not in expected_pick_ids):
            ghost_count += 1
            reasons.append("ghost_pick_unresolved")
            caveats.append(f"ghost_pick:{pkid}")

        if pk["decision"] == "adopt" and p_status == "valid_pick" and pk["concept_id"] in valid_adopt_picks_by_concept:
            valid_adopt_picks_by_concept[pk["concept_id"]].append(pk)
        pick_audits.append(
            {
                "pick_id": pkid,
                "candidate_id": pk["candidate_id"],
                "concept_id": pk["concept_id"],
                "vocabulary_id": pk["vocabulary_id"],
                "term_id": pk["term_id"],
                "picker_role": pk["picker_role"],
                "decision": pk["decision"],
                "status": p_status,
                "absence_claimable": False,
            }
        )

    if expected_pick_ids and set(pick_map.keys()) != expected_pick_ids:
        reasons.append("pick_inventory_mismatch")

    # 8. Ambiguous queue validation (derived fanout >= 2 must be queued).
    raw_ambig_seq = [] if ambiguous_queue is None else list(ambiguous_queue)
    if ambiguous_queue is None:
        missing_gate_count += 1
        reasons.append("missing_ambiguous_queue")
    elif len(raw_ambig_seq) > eff_policy["max_ambiguous_items"]:
        raise VocabularyElicitationFailure("bound_error", f"ambiguous_queue exceeds max_ambiguous_items={eff_policy['max_ambiguous_items']}")

    ambig_map: dict[str, dict[str, Any]] = {}
    ambig_by_concept: dict[str, dict[str, Any]] = {}
    ambiguous_audits: list[dict[str, Any]] = []
    resolved_ambig_concepts: set[str] = set()
    unresolved_ambig_concepts: set[str] = set()

    derived_ambig_concepts = {
        cid
        for cid, pairs in vocab_term_pairs_by_concept.items()
        if len(pairs) >= eff_policy["min_ambiguity_fanout"]
    }

    for aq, aq_unsealed, aq_forged in sorted(
        (_validate_ambiguous(a, i) for i, a in enumerate(raw_ambig_seq)),
        key=lambda t: t[0]["ambiguous_id"],
    ):
        aqid = aq["ambiguous_id"]
        cid = aq["concept_id"]
        if aq_unsealed:
            unsealed_record_count += 1
            reasons.append("unsealed_ambiguous_record")
        if aq_forged:
            refusals.append("forged_ambiguous_seal_refused")
            contradictions.append(f"forged_ambiguous_seal:{aqid}")
        if eff_rid is not None and aq["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_ambiguous:{aqid}")
        _check_freshness(aq["recorded_at_utc"], f"ambiguous.{aqid}.recorded_at_utc")
        if aq["resolution_rationale"] is not None:
            _scan_text_field(aq["resolution_rationale"], f"ambiguous_rationale:{aqid}")
        if aqid in ambig_map:
            duplicate_count += 1
            refusals.append("duplicate_ambiguous_item_refused")
            contradictions.append(f"duplicate_ambiguous_item:{aqid}")
            continue
        if cid in ambig_by_concept:
            duplicate_count += 1
            refusals.append("duplicate_ambiguous_item_refused")
            contradictions.append(f"duplicate_ambiguous_concept:{cid}")
            continue
        if cid not in concept_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_concept_refused")
            contradictions.append(f"ambiguous_unknown_concept:{aqid}:{cid}")
        if aq["resolution_status"] not in AMBIGUITY_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_ambiguity_status_refused")
            contradictions.append(f"unknown_ambiguity_status:{aqid}:{aq['resolution_status']}")
        if desc_rec is not None and aq["description_digest"] != active_desc_digest:
            stale_elicitation = True
            reasons.append("stale_ambiguous_description_digest")
            caveats.append(f"stale_ambiguous:{aqid}")
        if not aq["expected_present"] or (expected_ambig_ids and aqid not in expected_ambig_ids):
            ghost_count += 1
            reasons.append("ghost_ambiguous_unresolved")
            caveats.append(f"ghost_ambiguous:{aqid}")

        a_status = aq["resolution_status"]
        if a_status == "resolved":
            rpid = aq["resolved_pick_id"]
            if rpid is None or rpid not in pick_map or pick_map[rpid]["concept_id"] != cid or pick_map[rpid]["decision"] != "adopt":
                refusals.append("ambiguous_resolved_without_pick_refused")
                contradictions.append(f"ambiguous_resolved_without_valid_pick:{aqid}")
                a_status = "blocked_unresolved"
            elif aq["resolution_rationale"] is None:
                reasons.append("ambiguous_resolution_missing_rationale")
                a_status = "unknown_polarity"
            else:
                ar_pol = analyze_closed_polarity(aq["resolution_rationale"], role="generic")
                if ar_pol.polarity == "negated":
                    refusals.append("negated_ambiguity_resolution_refused")
                    contradictions.append(f"negated_ambiguity_resolution:{aqid}")
                    a_status = "blocked_negated_resolution"
                elif ar_pol.polarity != "affirmed":
                    ambiguous_polarity_count += 1
                    reasons.append("ambiguous_resolution_polarity")
                    caveats.append(f"ambiguous_resolution_shape:{aqid}:{ar_pol.shape}")
                    a_status = "unknown_polarity"
            if a_status == "resolved":
                resolved_ambig_concepts.add(cid)
            else:
                unresolved_ambig_concepts.add(cid)
        else:
            unresolved_ambig_concepts.add(cid)
        ambig_map[aqid] = aq
        ambig_by_concept[cid] = aq
        ambiguous_audits.append(
            {
                "ambiguous_id": aqid,
                "concept_id": cid,
                "candidate_ids": list(aq["candidate_ids"]),
                "resolution_status": a_status,
                "resolved_pick_id": aq["resolved_pick_id"],
                "absence_claimable": False,
            }
        )

    if expected_ambig_ids and set(ambig_map.keys()) != expected_ambig_ids:
        reasons.append("ambiguous_inventory_mismatch")

    # Any concept whose candidates span >= 2 distinct (vocab, term) pairs MUST be queued.
    for cid in sorted(derived_ambig_concepts):
        if cid not in ambig_by_concept:
            refusals.append("untracked_ambiguity_refused")
            contradictions.append(f"ambiguous_concept_not_queued:{cid}")
            unresolved_ambig_concepts.add(cid)

    # 9. Empty candidate set & "no vocabulary fits" refusal.
    empty_candidates = len(cand_map) == 0
    if no_vocab_fits_claimed and empty_candidates:
        refusals.append("empty_candidates_claimed_no_fit_refused")
        contradictions.append("empty_candidates_claimed_no_vocabulary_fits")
    if empty_candidates and eff_label_norm in FAVOURABLE_LABELS:
        refusals.append("empty_candidates_claimed_complete_refused")
        contradictions.append("empty_candidates_claimed_favourable")

    # 10. Per-concept accounting (every concept accounted as adopted | candidate | unmatched | unknown).
    concept_audits: list[dict[str, Any]] = []
    candidate_audits: list[dict[str, Any]] = []
    adopted_terms: list[str] = []
    unpicked_cands: list[str] = []
    unmatched_ids: list[str] = []
    unknown_ids: list[str] = []
    concept_status_counts: dict[str, int] = {"adopted": 0, "candidate": 0, "unmatched": 0, "unknown": 0}
    adopted_cand_ids: set[str] = set()

    for cid in sorted(concept_map.keys()):
        cn = concept_map[cid]
        c_cands = cands_by_concept.get(cid, [])
        c_picks = valid_adopt_picks_by_concept.get(cid, [])
        if len(c_picks) > 1:
            refusals.append("conflicting_pick_refused")
            contradictions.append(f"multiple_adopt_picks:{cid}")
            c_status = "unknown"
        elif cid in derived_ambig_concepts and cid not in resolved_ambig_concepts:
            if c_picks:
                refusals.append("ambiguous_term_auto_adopted_refused")
                contradictions.append(f"ambiguous_concept_adopted_while_unresolved:{cid}")
            c_status = "candidate"
            reasons.append("unresolved_ambiguous_concept")
        elif len(c_picks) == 1:
            if stale_elicitation:
                c_status = "unknown"
            else:
                c_status = "adopted"
                pk = c_picks[0]
                adopted_cand_ids.add(pk["candidate_id"])
                adopted_terms.append(f"{cid}:{pk['vocabulary_id']}:{pk['term_id']}")
        elif c_cands:
            c_status = "candidate"
            reasons.append("unpicked_candidate_terms_remain")
        elif cn["explicitly_unmatched"]:
            if cn["unmatched_rationale"] is None:
                c_status = "unknown"
                reasons.append("unmatched_missing_rationale")
            else:
                um_pol = analyze_closed_polarity(cn["unmatched_rationale"], role="generic")
                if um_pol.polarity not in ("affirmed", "negated"):
                    ambiguous_polarity_count += 1
                    reasons.append("ambiguous_unmatched_rationale")
                    c_status = "unknown"
                else:
                    c_status = "unmatched"
                    reasons.append("unmatched_concept_present")
        else:
            c_status = "unknown"
            reasons.append("concept_without_candidate_or_unmatched_review")

        concept_status_counts[c_status] += 1
        if c_status == "unmatched":
            unmatched_ids.append(cid)
        elif c_status == "unknown":
            unknown_ids.append(cid)
        concept_audits.append(
            {
                "concept_id": cid,
                "span_id": cn["span_id"],
                "candidate_count": len(c_cands),
                "is_ambiguous": cid in derived_ambig_concepts,
                "status": c_status,
                "absence_claimable": False,
            }
        )

    for cdid in sorted(cand_map.keys()):
        cd = cand_map[cdid]
        if cdid in adopted_cand_ids:
            st = "adopted"
        elif cd["concept_id"] in derived_ambig_concepts and cd["concept_id"] not in resolved_ambig_concepts:
            st = "ambiguous_candidate"
            unpicked_cands.append(cdid)
        else:
            st = "candidate"
            unpicked_cands.append(cdid)
        candidate_audits.append(
            {
                "candidate_id": cdid,
                "concept_id": cd["concept_id"],
                "span_id": cd["span_id"],
                "vocabulary_id": cd["vocabulary_id"],
                "term_id": cd["term_id"],
                "proposer_role": cd["proposer_role"],
                "status": st,
                "absence_claimable": False,
            }
        )

    refusals = sorted(set(refusals))
    reasons = sorted(set(reasons))
    contradictions = sorted(set(contradictions))
    caveats = sorted(set(caveats))

    # Verdict precedence (fail closed).
    if refusals:
        verdict = "blocked_vocabulary_elicitation_violation"
        claim_blocked = True
        partial = False
        complete_elicited = False
    elif empty_candidates:
        verdict = "unknown_empty_candidates"
        claim_blocked = False
        partial = False
        complete_elicited = False
    elif stale_elicitation:
        verdict = "unknown_stale_elicitation"
        claim_blocked = False
        partial = False
        complete_elicited = False
    elif (
        missing_gate_count > 0
        or unsealed_record_count > 0
        or ambiguous_polarity_count > 0
        or bool(unknown_ids)
        or "label_only_inventory_unverified" in reasons
        or "encoded_or_obfuscated_content_unknown" in reasons
        or "degenerate_description_text" in reasons
    ):
        verdict = "unknown_incomplete"
        claim_blocked = False
        partial = False
        complete_elicited = False
    elif (
        concept_status_counts["candidate"] > 0
        or concept_status_counts["unmatched"] > 0
        or bool(unresolved_ambig_concepts)
        or ghost_count > 0
        or bool(reasons)
    ):
        verdict = "elicitation_partial"
        claim_blocked = False
        partial = True
        complete_elicited = False
    else:
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["vocabulary_elicitation"],
            {
                "inventory": inventory,
                "description": description,
                "spans": spans,
                "concepts": concepts,
                "vocabularies": vocabularies,
                "candidate_terms": candidate_terms,
                "pick_records": pick_records,
            },
            inventory=inventory if isinstance(inventory, Mapping) else None,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_findings = _rbg_guard_complete(
            surface="vocabulary_elicitation",
            candidate_verdict="elicitation_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["vocabulary_elicitation"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_vocabulary_elicitation_violation",
        )
        if _rbg_findings:
            for _rf in _rbg_findings:
                reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
                if _rf.severity == "block":
                    refusals.append(f"record_binding_{_rf.reason}")
                    contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
                else:
                    caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            claim_blocked = verdict.startswith("blocked_")
            partial = not claim_blocked
            complete_elicited = False
        else:
            claim_blocked = False
            partial = False
            complete_elicited = True

    denominator = {
        "total_spans": len(span_map),
        "declared_span_count": declared_counts["spans"],
        "total_concepts": len(concept_map),
        "declared_concept_count": declared_counts["concepts"],
        "total_vocabularies": len(vocab_map),
        "declared_vocabulary_count": declared_counts["vocabularies"],
        "total_candidates": len(cand_map),
        "declared_candidate_count": declared_counts["candidates"],
        "total_ambiguous_items": len(ambig_map),
        "declared_ambiguous_count": declared_counts["ambiguous"],
        "derived_ambiguous_concept_count": len(derived_ambig_concepts),
        "unresolved_ambiguous_count": len(unresolved_ambig_concepts),
        "total_picks": len(pick_map),
        "declared_pick_count": declared_counts["picks"],
        "adopted_concept_count": concept_status_counts["adopted"],
        "candidate_concept_count": concept_status_counts["candidate"],
        "unmatched_concept_count": concept_status_counts["unmatched"],
        "unknown_concept_count": concept_status_counts["unknown"],
        "duplicate_count": duplicate_count,
        "ghost_count": ghost_count,
        "unsealed_record_count": unsealed_record_count,
        "out_of_inventory_count": out_of_inventory_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
        "secret_hit_count": secret_hit_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or (desc_rec["run_id"] if desc_rec else "unknown"),
        "surface": surface or "unset",
        "node_id": eff_node or "unset",
        "as_of_utc": as_of_utc,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "complete_elicited": complete_elicited,
        "empty_candidates": empty_candidates,
        "stale_elicitation": stale_elicitation,
        "description_id": active_desc_id,
        "description_digest": active_desc_digest or "unknown",
        "declared_label": eff_label,
        "declared_scope": eff_scope,
        "policy_hash": policy_hash,
        "policy_defaulted": policy_defaulted,
        "policy": eff_policy,
        "denominator": denominator,
        "concept_status_counts": concept_status_counts,
        "adopted_terms": sorted(adopted_terms),
        "candidate_terms_unpicked": sorted(unpicked_cands),
        "ambiguous_queue_ids": sorted(ambig_map.keys()),
        "unmatched_concept_ids": sorted(unmatched_ids),
        "unknown_concept_ids": sorted(unknown_ids),
        "concept_audits": concept_audits,
        "candidate_audits": candidate_audits,
        "ambiguous_audits": ambiguous_audits,
        "pick_audits": pick_audits,
        "refusals": refusals,
        "reasons": reasons,
        "contradictions": contradictions,
        "caveats": caveats,
        "limitations": list(DETECTOR_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise VocabularyElicitationFailure("type_error", "report must be a mapping")
    _reject_unknown_keys(report, _ALLOWED_REPORT_KEYS, "report")
    if report.get("schema") != EVALUATION_SCHEMA:
        raise VocabularyElicitationFailure("schema_error", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if "evaluation_seal" not in report or type(report["evaluation_seal"]) is not str:
        raise VocabularyElicitationFailure("seal_error", "report missing strict string evaluation_seal")
    if report["evaluation_seal"] != compute_evaluation_seal(report):
        raise VocabularyElicitationFailure("seal_mismatch", "report evaluation_seal does not match recomputed seal")
    if report.get("absence_claimable") is not False:
        raise VocabularyElicitationFailure("invariant_error", "absence_claimable must be strictly false")

    denom = _require_mapping(report.get("denominator"), "report.denominator")
    c_audits = report.get("concept_audits")
    cd_audits = report.get("candidate_audits")
    aq_audits = report.get("ambiguous_audits")
    pk_audits = report.get("pick_audits")
    refusals = report.get("refusals")
    reasons = report.get("reasons")
    contradictions = report.get("contradictions")
    if not (
        isinstance(c_audits, list)
        and isinstance(cd_audits, list)
        and isinstance(aq_audits, list)
        and isinstance(pk_audits, list)
        and isinstance(refusals, list)
        and isinstance(reasons, list)
        and isinstance(contradictions, list)
    ):
        raise VocabularyElicitationFailure("type_error", "audit/finding lists must be lists")

    # Cross-check summary counts against per-item audit records even without source records.
    actual_adopted = sum(1 for a in c_audits if a.get("status") == "adopted")
    actual_cand = sum(1 for a in c_audits if a.get("status") == "candidate")
    actual_unmatched = sum(1 for a in c_audits if a.get("status") == "unmatched")
    actual_unknown = sum(1 for a in c_audits if a.get("status") == "unknown")
    if (
        denom.get("total_concepts") != len(c_audits)
        or denom.get("total_candidates") != len(cd_audits)
        or denom.get("total_ambiguous_items") != len(aq_audits)
        or denom.get("total_picks") != len(pk_audits)
        or denom.get("adopted_concept_count") != actual_adopted
        or denom.get("candidate_concept_count") != actual_cand
        or denom.get("unmatched_concept_count") != actual_unmatched
        or denom.get("unknown_concept_count") != actual_unknown
    ):
        raise VocabularyElicitationFailure("rederivation_mismatch", "report denominator disagrees with per-item audits")

    verdict = report.get("verdict")
    complete_elicited = report.get("complete_elicited")
    partial = report.get("partial")
    claim_blocked = report.get("claim_blocked")
    if verdict == "elicitation_complete_verified":
        if (
            complete_elicited is not True
            or partial is not False
            or claim_blocked is not False
            or report.get("empty_candidates") is not False
            or report.get("stale_elicitation") is not False
            or bool(refusals)
            or bool(reasons)
            or bool(contradictions)
            or actual_cand != 0
            or actual_unmatched != 0
            or actual_unknown != 0
            or denom.get("total_concepts", 0) == 0
            or denom.get("total_candidates", 0) == 0
            or denom.get("total_picks", 0) == 0
            or any(
                denom.get(k, 0) != 0
                for k in (
                    "unresolved_ambiguous_count",
                    "duplicate_count",
                    "ghost_count",
                    "unsealed_record_count",
                    "out_of_inventory_count",
                    "ambiguous_polarity_count",
                    "secret_hit_count",
                )
            )
            or any(a.get("status") != "adopted" for a in c_audits)
            or any(a.get("resolution_status") != "resolved" for a in aq_audits)
        ):
            raise VocabularyElicitationFailure(
                "rederivation_mismatch",
                "elicitation_complete_verified contradicts summary flags, counts, or per-item audit records",
            )
    elif verdict == "elicitation_partial":
        if complete_elicited is not False or partial is not True or claim_blocked is not False or bool(refusals):
            raise VocabularyElicitationFailure(
                "rederivation_mismatch",
                "elicitation_partial must set complete_elicited=false, partial=true, claim_blocked=false, and no refusals",
            )
    elif verdict == "blocked_vocabulary_elicitation_violation":
        if complete_elicited is not False or partial is not False or claim_blocked is not True or not refusals:
            raise VocabularyElicitationFailure(
                "rederivation_mismatch",
                "blocked_vocabulary_elicitation_violation must set complete_elicited=false, partial=false, claim_blocked=true, and non-empty refusals",
            )
    elif verdict in ("unknown_empty_candidates", "unknown_stale_elicitation", "unknown_incomplete"):
        if complete_elicited is not False or partial is not False or claim_blocked is not False or bool(refusals):
            raise VocabularyElicitationFailure(
                "rederivation_mismatch",
                f"{verdict!r} must set complete_elicited=false, partial=false, claim_blocked=false, and no refusals",
            )
    else:
        raise VocabularyElicitationFailure("rederivation_mismatch", f"unknown report verdict: {verdict!r}")


def verify_vocabulary_elicitation(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    description: Mapping[str, Any] | None = None,
    spans: Sequence[Mapping[str, Any]] | None = None,
    concepts: Sequence[Mapping[str, Any]] | None = None,
    vocabularies: Sequence[Mapping[str, Any]] | None = None,
    candidate_terms: Sequence[Mapping[str, Any]] | None = None,
    ambiguous_queue: Sequence[Mapping[str, Any]] | None = None,
    pick_records: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, internal audit consistency, and re-derive when source records are supplied."""
    _verify_report_internal_consistency(report)
    if (
        inventory is None
        and reference_inventory is None
        and description is None
        and spans is None
        and concepts is None
        and vocabularies is None
        and candidate_terms is None
        and ambiguous_queue is None
        and pick_records is None
    ):
        for field, expected in (("run_id", run_id), ("surface", surface), ("node_id", node_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report.get(field) != expected:
                raise VocabularyElicitationFailure("replay_mismatch", f"{field} mismatch")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "no_source_records_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    expected = evaluate_vocabulary_elicitation(
        run_id=run_id if run_id is not None else (None if report["run_id"] == "unknown" else report["run_id"]),
        surface=surface if surface is not None else (None if report["surface"] == "unset" else report["surface"]),
        node_id=node_id if node_id is not None else (None if report["node_id"] == "unset" else report["node_id"]),
        inventory=inventory,
        reference_inventory=reference_inventory,
        description=description,
        spans=spans,
        concepts=concepts,
        vocabularies=vocabularies,
        candidate_terms=candidate_terms,
        ambiguous_queue=ambiguous_queue,
        pick_records=pick_records,
        as_of_utc=as_of_utc if as_of_utc is not None else report["as_of_utc"],
        policy=(policy if policy is not None else (None if report["policy_defaulted"] else report["policy"])),
        reference_policy=reference_policy,
        declared_label=declared_label if declared_label is not None else report["declared_label"],
        declared_scope=declared_scope if declared_scope is not None else report["declared_scope"],
    )
    if report["evaluation_seal"] != expected["evaluation_seal"] or canonical_json(dict(report)) != canonical_json(expected):
        raise VocabularyElicitationFailure(
            "rederivation_mismatch",
            f"report disagrees with re-derived evaluation (reported={report['verdict']!r}, expected={expected['verdict']!r})",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(report: Mapping[str, Any], *, verify_source: Mapping[str, Any] | None) -> str:
    if verify_source is None:
        return str(verify_vocabulary_elicitation(report)["verification_mode"])
    if not isinstance(verify_source, Mapping):
        raise VocabularyElicitationFailure("type_error", "verify_source must be a mapping")
    return str(verify_vocabulary_elicitation(report, **verify_source)["verification_mode"])


def export_vocabulary_elicitation_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export verified elicitation verdicts, counts, adopted terms, and refusals as KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    source_verified = export_verification == "source_rederived"
    subj = f"vocabulary_elicitation:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "vel_run_id", str(report["run_id"]))
    _add(subj, "vel_surface", str(report["surface"]))
    _add(subj, "vel_verdict", str(report["verdict"]))
    _add(subj, "vel_description_digest", str(report["description_digest"]))
    _add(subj, "vel_complete_elicited", str(bool(report["complete_elicited"]) and source_verified).lower())
    _add(subj, "vel_claim_blocked", str(report["claim_blocked"]).lower())
    _add(subj, "vel_empty_candidates", str(report["empty_candidates"]).lower())
    _add(subj, "vel_stale_elicitation", str(report["stale_elicitation"]).lower())
    _add(subj, "vel_export_verification", export_verification)
    _add(subj, "vel_absence_claimable", "false")
    _add(subj, "vel_evaluation_seal", str(report["evaluation_seal"]))
    for k in (
        "total_spans",
        "total_concepts",
        "total_vocabularies",
        "total_candidates",
        "total_ambiguous_items",
        "total_picks",
        "adopted_concept_count",
        "candidate_concept_count",
        "unmatched_concept_count",
        "unknown_concept_count",
        "unresolved_ambiguous_count",
    ):
        _add(subj, f"vel_{k}", str(report["denominator"][k]))
    for item in report["adopted_terms"]:
        _add(subj, "vel_adopted_term", item)
    for cdid in report["candidate_terms_unpicked"]:
        _add(subj, "vel_unpicked_candidate", cdid)
    for aqid in report["ambiguous_queue_ids"]:
        _add(subj, "vel_ambiguous_queue_item", aqid)
    for r in report["refusals"]:
        _add(subj, "vel_refusal", r)
    return {
        "schema": "compose_core.vocabulary_elicitation_kg_export/1",
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triple_count": len(triples),
        "triples": triples,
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
    source_verified = mode == "source_rederived"
    return {
        "surface": surface,
        "run_id": report["run_id"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        # Seal-only / no-source projections never emit a favourable promotion flag.
        "complete_elicited": bool(report["complete_elicited"]) if source_verified else False,
        "empty_candidates": report["empty_candidates"],
        "stale_elicitation": report["stale_elicitation"],
        "description_digest": report["description_digest"],
        "evaluation_seal": report["evaluation_seal"],
        "verification_mode": mode,
        "source_binding_verified": source_verified,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="portal_hub", verify_source=verify_source)
    base["elicitation_complete_gate_passed"] = (
        bool(base["source_binding_verified"])
        and bool(base["complete_elicited"])
        and not report["empty_candidates"]
        and not report["stale_elicitation"]
    )
    base["adopted_concept_count"] = report["denominator"]["adopted_concept_count"]
    base["candidate_concept_count"] = report["denominator"]["candidate_concept_count"]
    base["unmatched_concept_count"] = report["denominator"]["unmatched_concept_count"]
    base["unknown_concept_count"] = report["denominator"]["unknown_concept_count"]
    return base


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="model_gateway", verify_source=verify_source)
    base["must_require_human_pick"] = report["denominator"]["candidate_concept_count"] > 0
    base["must_surface_ambiguity_queue"] = report["denominator"]["unresolved_ambiguous_count"] > 0
    base["must_quarantine_unverified"] = bool(report["claim_blocked"]) or bool(report["stale_elicitation"])
    base["candidate_terms_unpicked"] = list(report["candidate_terms_unpicked"])
    return base


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    base = _project_common(report, surface="policy_compile", verify_source=verify_source)
    base["policy_hash"] = report["policy_hash"]
    base["refusal_count"] = len(report["refusals"])
    base["duplicate_count"] = report["denominator"]["duplicate_count"]
    base["secret_hit_count"] = report["denominator"]["secret_hit_count"]
    base["out_of_inventory_count"] = report["denominator"]["out_of_inventory_count"]
    return base
