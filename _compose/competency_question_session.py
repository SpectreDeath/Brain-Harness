"""Pure-stdlib offline evaluator for Onto #4: Competency-question elicitation session ledger.

Core invariants:
- Onto20Q-style bounded competency-question session: competency questions the model must
  answer/validate, answers and unknowns ledgered, coverage denominator reconciled,
  and session resume lineage preserved without dropping prior questions or gaps.
- Every question binds to a declared question class in the 5-class set:
  ``positive``, ``negative``, ``temporal``, ``provenance``, ``authorization``.
  Any missing class yields ``cqs_partial`` (never ``cqs_complete_verified``).
- Every answered question must bind to valid, non-ghost model elements
  (``term`` / ``relation`` / ``constraint``) with affirmed closed-set polarity and
  non-label-only evidence; answer-by-label never passes.
- Question budget bound is strictly enforced: ``consumed_questions`` reconciles to the
  deduplicated question count and ``remaining_questions`` reconciles to
  ``max(0, max_questions - consumed_questions)``. Exhausting budget with remaining
  unanswered/gap/missing-class denominator yields ``cqs_partial_budget_exhausted``,
  never ``cqs_complete_verified``.
- All 8 declared inventories (``questions``, ``question_classes``, ``answers``,
  ``model_elements``, ``gaps``, ``unknown_questions``, ``budgets``, ``sessions``)
  reconcile against derived deduplicated denominators; duplicate/ghost padding never
  manufactures coverage; whole-scope claims require ``reference_inventory``.
- Empty gap/unknown set on a claimed complete session yields
  ``unknown_unverified_no_gaps`` unless all 8 inventories reconcile.
- Ontologies are data; rules are edges: rules-only records (``rules_only`` or rules
  with zero ``term`` elements) are malformed and refused, never a complete ontology.
- Policy floors: unknown keys at every level raise; null policy defaults strictly;
  strict types throughout (no bool-as-int, string-bool, float/NaN/Infinity, huge ints).
- Delegates closed-set polarity to ``_compose.polarity_guard``, secret-shape scanning
  to ``_compose.secret_shape_guard``, and whole-scope synonyms to ``_compose.scope_tokens``.
- Unkeyed SHA-256 seals (``cqs*:``) provide tamper-evidence over recorded inputs,
  not cryptographic attestation. ``absence_claimable`` is strictly ``False`` on every
  verdict, record, audit, projection, and KG triple.

Concept mined from Onto-Explorer/Onto20Q (``onto-mining-2026-12-29.md`` #4);
original pure-stdlib implementation, zero external code/text copied, zero new
dependencies. Offline records/fixtures only; live/network surfaces de-scoped.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any

from .polarity_guard import (
    _PLAIN_NEG_RE as _PG_PLAIN_NEG_RE,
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

POLICY_SCHEMA = "compose_core.cqs_policy/1"
INVENTORY_SCHEMA = "compose_core.cqs_inventory/1"
SESSION_SCHEMA = "compose_core.cqs_session/1"
QUESTION_SCHEMA = "compose_core.cqs_question/1"
QUESTION_CLASS_SCHEMA = "compose_core.cqs_question_class/1"
MODEL_ELEMENT_SCHEMA = "compose_core.cqs_model_element/1"
ANSWER_SCHEMA = "compose_core.cqs_answer/1"
GAP_SCHEMA = "compose_core.cqs_gap/1"
UNKNOWN_SCHEMA = "compose_core.cqs_unknown_question/1"
BUDGET_SCHEMA = "compose_core.cqs_budget/1"
EVALUATION_SCHEMA = "compose_core.cqs_report/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_onto20q_interactive_session_host",
    "live_llm_question_interviewer",
    "live_ontology_query_executor",
    "live_kg_session_persistence_store",
)

REQUIRED_QUESTION_CLASSES: tuple[str, ...] = (
    "positive",
    "negative",
    "temporal",
    "provenance",
    "authorization",
)
QUESTION_CLASS_SET: frozenset[str] = frozenset(REQUIRED_QUESTION_CLASSES)
ONTOLOGY_RECORD_KINDS: frozenset[str] = frozenset({"ontology_data", "vocabulary_data", "kg_data", "rules_only"})
MODEL_ELEMENT_KINDS: frozenset[str] = frozenset({"term", "relation", "constraint"})
ANSWER_STATUSES: frozenset[str] = frozenset({"answered", "unanswered", "unknown", "gap"})
GAP_KINDS: frozenset[str] = frozenset({"missing_element", "missing_provenance", "unanswered", "ambiguity", "budget_exhausted", "authorization_gap", "temporal_gap"})
UNKNOWN_STATUSES: frozenset[str] = frozenset({"unanswered", "unknown", "deferred"})
SESSION_STATUSES: frozenset[str] = frozenset({"active", "resumed", "paused", "complete"})
TEMPORAL_ORDERS: frozenset[str] = frozenset({"before", "after", "simultaneous", "none"})
AUTH_STATES: frozenset[str] = frozenset({"authorized", "unauthorized", "unknown", "not_applicable"})

_MAX_COUNT_CEILING = 10000
_MAX_AGE_SECONDS_CEILING = 31536000
_MIN_AGE_SECONDS_FLOOR = 60
_MAX_JSON_DEPTH = 24
_REDACTED_LABEL = "[redacted]"

_CLEAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-:]{0,127}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_HEDGE_PUNCT_RE = re.compile(r"[?~±]")
_IRI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_BAD_IRI_CHAR_RE = re.compile(r"[\s\\<>\"{}|^`%@]|\x7f|[\x00-\x1f]")
_IDENTIFIER_RE = re.compile(
    r"(?:\b(?:user|acct|account|cust|customer|client|patient|person|emp|employee)[_\-\s][A-Za-z0-9]{2,}\b"
    r"|\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b"
    r"|\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"
    r"|(?<![A-Za-z0-9])/(?:home|users|root|var|tmp|etc|opt|mnt|media)(?:/[^\s'\"]*)?"
    r"|(?<![A-Za-z0-9])~[A-Za-z0-9_.\-]*/[^\s'\"]*"
    r"|(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s'\"]*"
    r"|\\\\[A-Za-z0-9_.\-]+[\\/][^\s'\"]+"
    r"|%(?:USERPROFILE|APPDATA|LOCALAPPDATA|HOME|TEMP|TMP)%(?:[\\/][^\s'\"]*)?"
    r"|\b(?:host|srv|server|node|pod|vm|db|gw|svc|box|web|app|api|worker|cache|proxy|build|runner|jump|bastion|laptop|desktop|workstation|macbook|thinkpad|imac|win|ip|ec2|k8s|kube|devbox|wrk|pc)[_\-][A-Za-z0-9][A-Za-z0-9.\-]*\b"
    r"|\b(?:host|srv|server|node|pod|vm|db|gw|svc|box|web|app|api|worker|cache|proxy|build|runner|laptop|desktop|workstation|macbook|wrk|pc)\d+\b"
    r"|\b(?:prod|staging|stage|dev|qa|uat|corp|edge|core)[_\-](?:host|srv|server|node|pod|vm|db|gw|svc|box|web|app|api|worker|cache|proxy|sql|redis|kafka|k8s|jump|bastion|laptop|desktop|workstation)[A-Za-z0-9.\-]*\b"
    r"|\blocalhost(?::\d{1,5})?\b"
    r"|\[(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?:%[A-Za-z0-9_.\-]+)?\](?::\d{1,5})?"
    r"|(?<![A-Za-z0-9:])(?:(?:[0-9A-Fa-f]{1,4}:){7}[0-9A-Fa-f]{1,4}|(?:[0-9A-Fa-f]{1,4}:){1,7}:|(?:[0-9A-Fa-f]{1,4}:){1,6}:[0-9A-Fa-f]{1,4}|(?:[0-9A-Fa-f]{1,4}:){1,5}(?::[0-9A-Fa-f]{1,4}){1,2}|(?:[0-9A-Fa-f]{1,4}:){1,4}(?::[0-9A-Fa-f]{1,4}){1,3}|(?:[0-9A-Fa-f]{1,4}:){1,3}(?::[0-9A-Fa-f]{1,4}){1,4}|(?:[0-9A-Fa-f]{1,4}:){1,2}(?::[0-9A-Fa-f]{1,4}){1,5}|[0-9A-Fa-f]{1,4}:(?:(?::[0-9A-Fa-f]{1,4}){1,6})|:(?:(?::[0-9A-Fa-f]{1,4}){1,7}|:)|fe80:(?::[0-9A-Fa-f]{0,4}){0,4}%[0-9A-Za-z]{1,}|::(?:ffff(?::0{1,4})?:)?(?:(?:25[0-5]|(?:2[0-4]|1?\d)?\d)\.){3}(?:25[0-5]|(?:2[0-4]|1?\d)?\d)|(?:[0-9A-Fa-f]{1,4}:){1,4}:(?:(?:25[0-5]|(?:2[0-4]|1?\d)?\d)\.){3}(?:25[0-5]|(?:2[0-4]|1?\d)?\d))(?![A-Za-z0-9:])"
    r"|\b[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?)*\."
    r"(?:local|internal|lan|home|corp|priv|localdomain|arpa|com|net|org|io|dev|gov|edu|co|ai|cloud|app|svc|cluster|example)\b)",
    re.IGNORECASE,
)

_QUESTION_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "into", "are", "was", "were",
        "does", "did", "can", "could", "should", "would", "will", "must", "may", "might",
        "have", "has", "had", "been", "being", "each", "every", "all", "any", "both",
        "our", "your", "their", "its", "not", "today", "now", "here", "there", "very",
    }
)
_TEMPORAL_BEFORE_OPPOSITES: frozenset[str] = frozenset({"after", "follow", "follows", "following", "succeed", "succeeds", "succeeding", "later", "subsequent"})
_TEMPORAL_AFTER_OPPOSITES: frozenset[str] = frozenset({"before", "precede", "precedes", "preceding", "prior", "earlier", "previous"})
_AUTH_NEG_TOKENS: frozenset[str] = frozenset({"unauthorized", "unapproved", "forbidden", "prohibited", "disallowed", "denied", "revoked", "blocked", "invalid"})
_AUTH_POS_TOKENS: frozenset[str] = frozenset({"authorized", "approved", "allowed", "permitted"})

_CURIE_PREFIXES: dict[str, str] = {
    "schema:": "https://schema.org/",
    "foaf:": "http://xmlns.com/foaf/0.1/",
    "skos:": "http://www.w3.org/2004/02/skos/core#",
    "prov:": "http://www.w3.org/ns/prov#",
    "dc:": "http://purl.org/dc/terms/",
    "dcterms:": "http://purl.org/dc/terms/",
}
_SAFE_IRI_SCHEMES: tuple[str, ...] = ("https://", "http://", "urn:")
_ALLOWED_IRI_HOSTS: frozenset[str] = frozenset({"schema.org", "xmlns.com", "www.w3.org", "purl.org"})
_ALLOWED_URN_NAMESPACES: frozenset[str] = frozenset({"onto", "schema", "foaf", "skos", "prov", "dc", "dcterms", "local"})
_GENERIC_ID_PREFIX_TOKENS: frozenset[str] = frozenset({"term", "elem", "rel", "con", "node", "id", "cq", "ans", "gap", "unk", "bud", "sess", "cls"})
_ONTOLOGY_DEF_HEADWORDS: frozenset[str] = frozenset(
    {
        "entity", "individual", "human", "actor", "agent", "person", "event", "concept", "object",
        "item", "resource", "process", "record", "records", "domain", "bounded", "represented",
        "capable", "performing", "action", "actions", "class", "category", "collection", "structure",
        "artifact", "system", "document", "role", "state", "attribute", "relation", "property",
        "organization", "group", "place", "location", "time", "date", "period", "quantity",
        "measure", "unit", "identifier", "code", "label", "term", "value", "entry", "member",
        "participant", "subject", "source", "dataset", "component", "service", "policy", "rule",
        "constraint", "provenance", "activity", "occurrence", "status", "type", "model", "unique",
        "required", "valid", "link", "links", "connects", "access", "authorized", "temporal",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "completed",
        "complete_verified",
        "cqs_complete",
        "cqs_complete_verified",
        "session_complete",
        "sessioncomplete",
        "all_answered",
        "allanswered",
        "full_coverage",
        "fullcoverage",
        "clean",
        "verified",
        "pass",
        "passed",
        "ok",
        "done",
        "declared_done",
        "declareddone",
        "no_gaps",
        "nogaps",
        "no_unknowns",
        "nounknowns",
        "current",
        "approved",
    }
)

_EVIDENCE_BY_LABEL_SET: frozenset[str] = frozenset(
    {"none", "skip", "skipped", "todo", "tbd", "n/a", "na", "declared_done", "done", "ok", "pass", "no_gaps", "no_unknowns"}
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_element_binding": True,
    "require_all_question_classes": True,
    "require_budget_reconciliation": True,
    "require_session_resume_integrity": True,
    "allow_answer_by_label": False,
    "allow_rules_only_ontology": False,
    "allow_unreconciled_no_gaps": False,
    "allow_budget_overrun": False,
    "min_questions": 5,
    "min_model_elements": 1,
    "min_coverage_pct": 100,
    "max_questions_budget_ceiling": 500,
    "max_questions": 500,
    "max_answers": 1000,
    "max_model_elements": 500,
    "max_gaps": 500,
    "max_unknowns": 500,
    "max_sessions": 100,
    "max_budgets": 50,
    "max_age_seconds": 86400,
}

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and fixtures only; live Onto20Q interactive session hosts, LLM question interviewers, live ontology query executors, and KG session persistence stores are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (cqs*:) provide tamper-evidence over recorded inputs, not cryptographic authentication or human identity attestation.",
    "Secret-shape scanning delegates to _compose.secret_shape_guard (pattern names only, never echoing raw secret values); closed-set polarity delegates to _compose.polarity_guard.",
    "Ontologies are data and rules are edges: rules-only records are malformed and refused, never treated as a complete ontology.",
    "Session coverage evaluation verifies declared structural bindings, class accounting, budget arithmetic, and resume lineage; it does not execute live inference or interactive questioning.",
    "absence_claimable is strictly false on every verdict, record, audit, projection, and KG triple.",
)

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
_ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "session_id",
        "recorded_at_utc",
        "expected_question_ids",
        "expected_question_classes",
        "expected_answer_ids",
        "expected_element_ids",
        "expected_gap_ids",
        "expected_unknown_ids",
        "expected_budget_ids",
        "expected_session_ids",
        "declared_question_count",
        "declared_class_count",
        "declared_answer_count",
        "declared_element_count",
        "declared_gap_count",
        "declared_unknown_count",
        "declared_budget_count",
        "declared_session_count",
        "expected_max_budget",
        "inventory_label",
        "inventory_seal",
    }
)
_ALLOWED_SESSION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "parent_session_id",
        "session_seq",
        "status",
        "question_ids",
        "started_at_utc",
        "updated_at_utc",
        "recorded_at_utc",
        "expected_present",
        "session_seal",
    }
)
_ALLOWED_QUESTION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "question_id",
        "session_id",
        "question_class",
        "question_text",
        "polarity_text",
        "subject_ref",
        "object_ref",
        "temporal_order",
        "expected_auth_state",
        "expected_element_ids",
        "recorded_at_utc",
        "expected_present",
        "question_seal",
    }
)
_ALLOWED_CLASS_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "class_entry_id",
        "session_id",
        "question_class",
        "accounted",
        "question_ids",
        "rationale_text",
        "recorded_at_utc",
        "expected_present",
        "class_seal",
    }
)
_ALLOWED_ELEMENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "element_id",
        "session_id",
        "element_kind",
        "iri",
        "label",
        "definition",
        "domain_ref",
        "range_ref",
        "recorded_at_utc",
        "expected_present",
        "element_seal",
    }
)
_ALLOWED_ANSWER_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "answer_id",
        "session_id",
        "question_id",
        "answer_status",
        "answer_text",
        "bound_element_ids",
        "gap_id",
        "answered_by_label_only",
        "subject_ref",
        "object_ref",
        "temporal_order",
        "authorization_state",
        "recorded_at_utc",
        "expected_present",
        "answer_seal",
    }
)
_ALLOWED_GAP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "gap_id",
        "session_id",
        "question_id",
        "gap_kind",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "gap_seal",
    }
)
_ALLOWED_UNKNOWN_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "unknown_id",
        "session_id",
        "question_id",
        "status",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "unknown_seal",
    }
)
_ALLOWED_BUDGET_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "budget_id",
        "session_id",
        "max_questions",
        "consumed_questions",
        "remaining_questions",
        "exhausted",
        "recorded_at_utc",
        "expected_present",
        "budget_seal",
    }
)
_ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "as_of_utc",
        "verdict",
        "ontology_record_kind",
        "policy_hash",
        "policy_defaulted",
        "declared_label",
        "declared_scope",
        "no_gaps_claimed",
        "budget_exhausted",
        "inventories_present",
        "session_audits",
        "question_audits",
        "class_audits",
        "element_audits",
        "answer_audits",
        "gap_audits",
        "unknown_audits",
        "budget_audits",
        "rule_ids",
        "covered_question_ids",
        "unanswered_question_ids",
        "unknown_question_ids",
        "missing_question_classes",
        "gap_ids",
        "coverage_denominator",
        "budget_summary",
        "denominator",
        "reasons",
        "refusals",
        "contradictions",
        "caveats",
        "redacted_fields",
        "secret_shape_hits",
        "offline_records_only",
        "live_probe_executed",
        "wired_surfaces",
        "de_scoped_surfaces",
        "limitations",
        "absence_claimable",
        "evaluation_seal",
    }
)


class CompetencySessionFailure(ValueError):
    """Structured failure raised on strict schema, type, bound, policy, or tamper errors."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.code = kind
        self.failure_kind = kind
        self.message = message


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _seal(prefix: str, obj: Mapping[str, Any]) -> str:
    return f"{prefix}:{_sha256_hex(canonical_json(obj))}"


def _strip_key(obj: Mapping[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in obj.items() if k != key}


def _check_json_depth(val: Any, depth: int = 0) -> None:
    if depth > _MAX_JSON_DEPTH:
        raise CompetencySessionFailure("bound_error", f"JSON nesting exceeds max depth {_MAX_JSON_DEPTH}")
    if isinstance(val, dict):
        for v in val.values():
            _check_json_depth(v, depth + 1)
    elif isinstance(val, list):
        for item in val:
            _check_json_depth(item, depth + 1)


def strict_loads(raw_text: str) -> Any:
    """Parse JSON strictly: reject duplicate keys, NaN/Infinity, and excessive depth."""
    if type(raw_text) is not str:
        raise CompetencySessionFailure("type_error", "JSON input must be a str")

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise CompetencySessionFailure("duplicate_key", f"duplicate JSON key {k!r}")
            out[k] = v
        return out

    def _no_const(token: str) -> Any:
        raise CompetencySessionFailure("type_error", f"non-finite JSON constant {token!r} forbidden")

    try:
        parsed = json.loads(raw_text, object_pairs_hook=_no_dups, parse_constant=_no_const)
    except CompetencySessionFailure:
        raise
    except json.JSONDecodeError as exc:
        raise CompetencySessionFailure("json_error", f"invalid JSON: {exc}") from exc
    _check_json_depth(parsed)
    return parsed


def _require_mapping(val: Any, field: str) -> dict[str, Any]:
    if not isinstance(val, Mapping):
        raise CompetencySessionFailure("type_error", f"{field} must be a mapping")
    out: dict[str, Any] = {}
    for k, v in val.items():
        if type(k) is not str:
            raise CompetencySessionFailure("type_error", f"{field} keys must be strict str")
        out[k] = v
    return out


def _reject_unknown_keys(m: Mapping[str, Any], allowed: frozenset[str], field: str) -> None:
    extra = sorted(set(m.keys()) - allowed)
    if extra:
        raise CompetencySessionFailure("unknown_key", f"{field} has unknown key(s): {extra}")


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise CompetencySessionFailure("type_error", f"{field} must be a strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int = _MAX_COUNT_CEILING) -> int:
    if type(val) is not int:
        raise CompetencySessionFailure("type_error", f"{field} must be a strict int (bool/float/str forbidden)")
    if val < lo or val > hi:
        raise CompetencySessionFailure("bound_error", f"{field} must be within [{lo}, {hi}]")
    return val


def _require_text(val: Any, field: str, *, max_len: int = 1024, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise CompetencySessionFailure("type_error", f"{field} must be a strict str")
    if "\x00" in val:
        raise CompetencySessionFailure("value_error", f"{field} contains NUL byte")
    if len(val) > max_len:
        raise CompetencySessionFailure("bound_error", f"{field} exceeds max length {max_len}")
    if not allow_empty and not val.strip():
        raise CompetencySessionFailure("value_error", f"{field} must be non-empty")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = 1024) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len)


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=128)
    if not _CLEAN_ID_RE.match(s):
        raise CompetencySessionFailure("value_error", f"{field} has invalid identifier shape: {s!r}")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_str_list(val: Any, field: str, *, max_items: int = 1000, max_len: int = 256) -> list[str]:
    if not isinstance(val, list):
        raise CompetencySessionFailure("type_error", f"{field} must be a list of strings")
    if len(val) > max_items:
        raise CompetencySessionFailure("bound_error", f"{field} exceeds max_items={max_items}")
    return [_require_text(item, f"{field}[{i}]", max_len=max_len) for i, item in enumerate(val)]


def _require_clean_id_list(val: Any, field: str, *, max_items: int = 1000) -> list[str]:
    items = _require_str_list(val, field, max_items=max_items, max_len=128)
    return [_require_clean_id(item, f"{field}[{i}]") for i, item in enumerate(items)]


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def semantic_text_key(text: str) -> str:
    s = _pg_normalize_surface(text)
    s = re.sub(r"[.,;:!?'\"()\[\]{}]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _looks_like_iri_or_curie(raw: str) -> bool:
    s = raw.strip()
    if not s:
        return False
    low = s.lower()
    if low.startswith(_SAFE_IRI_SCHEMES) or any(low.startswith(p) for p in _CURIE_PREFIXES):
        return True
    if _IRI_SCHEME_RE.match(s) and ("://" in s or s.startswith("urn:")):
        return True
    return False


def _binding_tokens(raw: str) -> frozenset[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    s = _pg_normalize_surface(s)
    toks = re.findall(r"[a-z0-9]+", s)
    return frozenset(t for t in toks if len(t) >= 2 and not t.isdigit())


def _stem_token(tok: str) -> str:
    if len(tok) > 5 and tok.endswith("ation"):
        return tok[:-5]
    if len(tok) > 5 and tok.endswith("tion"):
        return tok[:-4]
    if len(tok) > 4 and tok.endswith("ing"):
        return tok[:-3]
    if len(tok) > 4 and tok.endswith("ed"):
        return tok[:-2]
    if len(tok) > 4 and tok.endswith("es"):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def _stem_tokens(toks: frozenset[str]) -> frozenset[str]:
    return frozenset(_stem_token(t) for t in toks if len(t) >= 2)


def _first_token_pos(text: str, candidate_tokens: frozenset[str]) -> int | None:
    if not candidate_tokens:
        return None
    norm = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    norm = _pg_normalize_surface(norm)
    best: int | None = None
    for m in re.finditer(r"[a-z0-9]+", norm):
        tok = m.group(0)
        if tok in candidate_tokens or _stem_token(tok) in _stem_tokens(candidate_tokens):
            best = m.start()
            break
    return best


def _element_entity_tokens(el: Mapping[str, Any]) -> frozenset[str]:
    lbl = _binding_tokens(el["label"])
    eid = _binding_tokens(el["element_id"]) - _GENERIC_ID_PREFIX_TOKENS
    iri_ok, _ = _validate_iri(el["iri"])
    iri_t = _binding_tokens(_iri_local_name(el["iri"])) if iri_ok else frozenset()
    return lbl | eid | iri_t


def _element_dir_tokens(el: Mapping[str, Any]) -> frozenset[str]:
    lbl = _binding_tokens(el["label"])
    eid = _binding_tokens(el["element_id"]) - _GENERIC_ID_PREFIX_TOKENS
    return lbl | eid


def _iri_local_name(raw_iri: str) -> str:
    norm = normalize_iri_or_term(raw_iri)
    if "#" in norm:
        return norm.rsplit("#", 1)[1]
    if "/" in norm:
        return norm.rsplit("/", 1)[1]
    if ":" in norm:
        return norm.rsplit(":", 1)[1]
    return norm


def _validate_iri(raw: str) -> tuple[bool, str | None]:
    s = raw.strip()
    if not s:
        return False, "empty"
    if any(ord(ch) > 127 for ch in s):
        return False, "non_ascii"
    if _BAD_IRI_CHAR_RE.search(s):
        return False, "forbidden_char_or_percent"
    if "?" in s or s.count("#") > 1:
        return False, "query_or_fragment_invalid"
    low = s.lower()
    matched_curie = next((p for p in _CURIE_PREFIXES if low.startswith(p)), None)
    if matched_curie is not None:
        local = s[len(matched_curie):]
        if not local or "/" in local or local.startswith(".") or ".." in local or "#" in local:
            return False, "curie_local_invalid"
        return True, None
    if low.startswith(("https://", "http://")):
        rest = s.split("://", 1)[1]
        host, path = rest.split("/", 1) if "/" in rest else (rest, "")
        host_low = host.lower().rstrip(".")
        if not host_low or "." not in host_low:
            return False, "host_invalid"
        if host_low not in _ALLOWED_IRI_HOSTS:
            return False, "untrusted_iri_host"
        if "//" in path or ".." in path.split("/"):
            return False, "path_invalid"
        if "#" in path:
            p_main, frag = path.split("#", 1)
            if not frag or not p_main:
                return False, "fragment_invalid"
        return True, None
    if low.startswith("urn:"):
        rest = s[4:]
        if not rest or ":" not in rest:
            return False, "urn_invalid"
        ns = rest.split(":", 1)[0].lower()
        if ns not in _ALLOWED_URN_NAMESPACES:
            return False, "untrusted_urn_namespace"
        return True, None
    return False, "disallowed_or_missing_scheme"


def normalize_iri_or_term(raw: str) -> str:
    s = raw.strip()
    low = s.lower()
    for prefix, base in _CURIE_PREFIXES.items():
        if low.startswith(prefix):
            s = base + s[len(prefix):]
            low = s.lower()
            break
    if low.startswith(("https://", "http://")):
        scheme, rest = s.split("://", 1)
        if "/" in rest:
            host, path = rest.split("/", 1)
            s = f"{scheme.lower()}://{host.lower()}/{path}"
        else:
            s = f"{scheme.lower()}://{rest.lower()}"
    elif low.startswith("urn:"):
        s = "urn:" + s[4:]
    return s.rstrip("/# ")


def parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_text(val, field, max_len=64)
    if not _ISO_UTC_RE.match(s):
        raise CompetencySessionFailure("timestamp_error", f"{field} must be ISO-8601 UTC ending in 'Z'")
    try:
        return datetime.fromisoformat(s[:-1] + "+00:00").astimezone(timezone.utc)
    except ValueError as exc:
        raise CompetencySessionFailure("timestamp_error", f"{field} invalid timestamp: {exc}") from exc


def scan_secret_shapes(text: str) -> list[str]:
    return _shared_scan_secret_shapes(text)


def _has_identifier_shape(text: str) -> bool:
    if not text:
        return False
    decoded_parts, _, _ = decode_obfuscated_variants(text)
    for cand in [text] + decoded_parts:
        if _IDENTIFIER_RE.search(cand):
            return True
    return False


def _is_degenerate_value(text: str) -> bool:
    if _pg_is_degenerate_text(text):
        return True
    return _norm_key(text) in _EVIDENCE_BY_LABEL_SET


def _is_favourable_label(raw: str | None) -> bool:
    if raw is None:
        return False
    nk = _norm_key(raw)
    comp = re.sub(r"[^a-z0-9]", "", raw.lower())
    return nk in FAVOURABLE_LABELS or comp in FAVOURABLE_LABELS


def _check_seal(obj: Mapping[str, Any], seal_key: str, compute_fn: Any) -> tuple[bool, bool]:
    raw_seal = obj.get(seal_key)
    if raw_seal is None:
        return True, False
    if type(raw_seal) is not str:
        raise CompetencySessionFailure("type_error", f"{seal_key} must be a strict str")
    return False, raw_seal != compute_fn(obj)


# ---------------------------------------------------------------------------
# Policy validation (strict types, unknown keys block, null != weak)
# ---------------------------------------------------------------------------


def _validate_policy_dict(pol: Mapping[str, Any], label: str) -> dict[str, Any]:
    _reject_unknown_keys(pol, _ALLOWED_POLICY_KEYS, label)
    if "schema" in pol and pol["schema"] != POLICY_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"{label}.schema must be {POLICY_SCHEMA!r}")

    for req_true in (
        "require_element_binding",
        "require_all_question_classes",
        "require_budget_reconciliation",
        "require_session_resume_integrity",
    ):
        val = pol.get(req_true)
        if val is None:
            raise CompetencySessionFailure("policy_error", f"{label}.{req_true} must be declared true (cannot be null)")
        if not _require_strict_bool(val, f"{label}.{req_true}"):
            raise CompetencySessionFailure("policy_error", f"{label}.{req_true} cannot be false")

    for req_false in (
        "allow_answer_by_label",
        "allow_rules_only_ontology",
        "allow_unreconciled_no_gaps",
        "allow_budget_overrun",
    ):
        val = pol.get(req_false, False)
        if val is None:
            raise CompetencySessionFailure("policy_error", f"{label}.{req_false} cannot be null")
        if _require_strict_bool(val, f"{label}.{req_false}"):
            raise CompetencySessionFailure("policy_error", f"{label}.{req_false} cannot be true")

    if "min_coverage_pct" in pol and pol["min_coverage_pct"] is None:
        raise CompetencySessionFailure("policy_error", f"{label}.min_coverage_pct cannot be null")
    min_cov = _require_strict_int(pol.get("min_coverage_pct", DEFAULT_POLICY["min_coverage_pct"]), f"{label}.min_coverage_pct", lo=1, hi=100)

    resolved_floors: dict[str, int] = {}
    for fk in ("min_questions", "min_model_elements"):
        if fk in pol and pol[fk] is None:
            raise CompetencySessionFailure("policy_error", f"{label}.{fk} cannot be null")
        resolved_floors[fk] = _require_strict_int(pol.get(fk, DEFAULT_POLICY[fk]), f"{label}.{fk}", lo=1, hi=_MAX_COUNT_CEILING)

    resolved_bounds: dict[str, int] = {}
    for bk in (
        "max_questions_budget_ceiling",
        "max_questions",
        "max_answers",
        "max_model_elements",
        "max_gaps",
        "max_unknowns",
        "max_sessions",
        "max_budgets",
    ):
        if bk in pol and pol[bk] is None:
            raise CompetencySessionFailure("policy_error", f"{label}.{bk} cannot be null")
        resolved_bounds[bk] = _require_strict_int(pol.get(bk, DEFAULT_POLICY[bk]), f"{label}.{bk}", lo=1, hi=_MAX_COUNT_CEILING)

    if "max_age_seconds" in pol and pol["max_age_seconds"] is None:
        raise CompetencySessionFailure("policy_error", f"{label}.max_age_seconds cannot be null")
    max_age = _require_strict_int(
        pol.get("max_age_seconds", DEFAULT_POLICY["max_age_seconds"]),
        f"{label}.max_age_seconds",
        lo=_MIN_AGE_SECONDS_FLOOR,
        hi=_MAX_AGE_SECONDS_CEILING,
    )

    return {
        "schema": POLICY_SCHEMA,
        "require_element_binding": True,
        "require_all_question_classes": True,
        "require_budget_reconciliation": True,
        "require_session_resume_integrity": True,
        "allow_answer_by_label": False,
        "allow_rules_only_ontology": False,
        "allow_unreconciled_no_gaps": False,
        "allow_budget_overrun": False,
        "min_coverage_pct": min_cov,
        **resolved_floors,
        **resolved_bounds,
        "max_age_seconds": max_age,
    }


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    if policy is None:
        return dict(DEFAULT_POLICY), True
    return _validate_policy_dict(_require_mapping(policy, "policy"), "policy"), False


# ---------------------------------------------------------------------------
# Seal functions (unkeyed SHA-256 tamper-evidence, claims not attestation)
# ---------------------------------------------------------------------------


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return _seal("cqspl", policy)


def compute_inventory_seal(record: Mapping[str, Any]) -> str:
    return _seal("cqsin", _strip_key(record, "inventory_seal"))


def compute_session_seal(record: Mapping[str, Any]) -> str:
    return _seal("cqsss", _strip_key(record, "session_seal"))


def compute_question_seal(record: Mapping[str, Any]) -> str:
    return _seal("cqsqn", _strip_key(record, "question_seal"))


def compute_class_seal(record: Mapping[str, Any]) -> str:
    return _seal("cqscl", _strip_key(record, "class_seal"))


def compute_element_seal(record: Mapping[str, Any]) -> str:
    return _seal("cqsel", _strip_key(record, "element_seal"))


def compute_answer_seal(record: Mapping[str, Any]) -> str:
    return _seal("cqsan", _strip_key(record, "answer_seal"))


def compute_gap_seal(record: Mapping[str, Any]) -> str:
    return _seal("cqsgp", _strip_key(record, "gap_seal"))


def compute_unknown_seal(record: Mapping[str, Any]) -> str:
    return _seal("cqsuk", _strip_key(record, "unknown_seal"))


def compute_budget_seal(record: Mapping[str, Any]) -> str:
    return _seal("cqsbd", _strip_key(record, "budget_seal"))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return _seal("cqsrp", _strip_key(report, "evaluation_seal"))


# ---------------------------------------------------------------------------
# Deterministic sealed record builders
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    session_id: str,
    recorded_at_utc: str,
    expected_question_ids: Sequence[str],
    expected_question_classes: Sequence[str] = REQUIRED_QUESTION_CLASSES,
    expected_answer_ids: Sequence[str] = (),
    expected_element_ids: Sequence[str] = (),
    expected_gap_ids: Sequence[str] = (),
    expected_unknown_ids: Sequence[str] = (),
    expected_budget_ids: Sequence[str] = (),
    expected_session_ids: Sequence[str] = (),
    declared_question_count: int | None = None,
    declared_class_count: int | None = None,
    declared_answer_count: int | None = None,
    declared_element_count: int | None = None,
    declared_gap_count: int | None = None,
    declared_unknown_count: int | None = None,
    declared_budget_count: int | None = None,
    declared_session_count: int | None = None,
    expected_max_budget: int | None = None,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    q_ids = sorted(set(_require_clean_id_list(list(expected_question_ids), "expected_question_ids")))
    c_ids = sorted(set(_require_clean_id_list(list(expected_question_classes), "expected_question_classes")))
    a_ids = sorted(set(_require_clean_id_list(list(expected_answer_ids), "expected_answer_ids")))
    e_ids = sorted(set(_require_clean_id_list(list(expected_element_ids), "expected_element_ids")))
    g_ids = sorted(set(_require_clean_id_list(list(expected_gap_ids), "expected_gap_ids")))
    u_ids = sorted(set(_require_clean_id_list(list(expected_unknown_ids), "expected_unknown_ids")))
    b_ids = sorted(set(_require_clean_id_list(list(expected_budget_ids), "expected_budget_ids")))
    s_ids = sorted(set(_require_clean_id_list(list(expected_session_ids), "expected_session_ids")))
    if expected_max_budget is not None:
        _require_strict_int(expected_max_budget, "expected_max_budget", lo=1, hi=_MAX_COUNT_CEILING)
    rec = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory_id"),
        "session_id": _require_clean_id(session_id, "session_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_question_ids": q_ids,
        "expected_question_classes": c_ids,
        "expected_answer_ids": a_ids,
        "expected_element_ids": e_ids,
        "expected_gap_ids": g_ids,
        "expected_unknown_ids": u_ids,
        "expected_budget_ids": b_ids,
        "expected_session_ids": s_ids,
        "declared_question_count": len(q_ids) if declared_question_count is None else _require_strict_int(declared_question_count, "declared_question_count"),
        "declared_class_count": len(c_ids) if declared_class_count is None else _require_strict_int(declared_class_count, "declared_class_count"),
        "declared_answer_count": len(a_ids) if declared_answer_count is None else _require_strict_int(declared_answer_count, "declared_answer_count"),
        "declared_element_count": len(e_ids) if declared_element_count is None else _require_strict_int(declared_element_count, "declared_element_count"),
        "declared_gap_count": len(g_ids) if declared_gap_count is None else _require_strict_int(declared_gap_count, "declared_gap_count"),
        "declared_unknown_count": len(u_ids) if declared_unknown_count is None else _require_strict_int(declared_unknown_count, "declared_unknown_count"),
        "declared_budget_count": len(b_ids) if declared_budget_count is None else _require_strict_int(declared_budget_count, "declared_budget_count"),
        "declared_session_count": len(s_ids) if declared_session_count is None else _require_strict_int(declared_session_count, "declared_session_count"),
        "expected_max_budget": expected_max_budget,
        "inventory_label": _require_opt_text(inventory_label, "inventory_label", max_len=128),
    }
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_session_record(
    *,
    session_id: str,
    parent_session_id: str | None = None,
    session_seq: int = 1,
    status: str = "active",
    question_ids: Sequence[str] = (),
    started_at_utc: str,
    updated_at_utc: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(started_at_utc, "started_at_utc")
    parse_iso_utc(updated_at_utc, "updated_at_utc")
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": SESSION_SCHEMA,
        "session_id": _require_clean_id(session_id, "session_id"),
        "parent_session_id": _require_opt_clean_id(parent_session_id, "parent_session_id"),
        "session_seq": _require_strict_int(session_seq, "session_seq", lo=1, hi=1000),
        "status": _require_text(status, "status", max_len=32),
        "question_ids": sorted(set(_require_clean_id_list(list(question_ids), "question_ids"))),
        "started_at_utc": started_at_utc,
        "updated_at_utc": updated_at_utc,
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["session_seal"] = compute_session_seal(rec)
    return rec


def build_question_record(
    *,
    question_id: str,
    session_id: str,
    question_class: str,
    question_text: str,
    polarity_text: str = "Competency question declared and required for session coverage.",
    subject_ref: str = "term-person",
    object_ref: str = "term-agent",
    temporal_order: str = "none",
    expected_auth_state: str = "not_applicable",
    expected_element_ids: Sequence[str] = (),
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": QUESTION_SCHEMA,
        "question_id": _require_clean_id(question_id, "question_id"),
        "session_id": _require_clean_id(session_id, "session_id"),
        "question_class": _require_text(question_class, "question_class", max_len=32),
        "question_text": _require_text(question_text, "question_text", max_len=512),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "subject_ref": _require_clean_id(subject_ref, "subject_ref"),
        "object_ref": _require_clean_id(object_ref, "object_ref"),
        "temporal_order": _require_text(temporal_order, "temporal_order", max_len=32),
        "expected_auth_state": _require_text(expected_auth_state, "expected_auth_state", max_len=32),
        "expected_element_ids": sorted(set(_require_clean_id_list(list(expected_element_ids), "expected_element_ids"))),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["question_seal"] = compute_question_seal(rec)
    return rec


def build_class_record(
    *,
    class_entry_id: str,
    session_id: str,
    question_class: str,
    accounted: bool = True,
    question_ids: Sequence[str] = (),
    rationale_text: str = "Question class accounted and covered by declared questions.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": QUESTION_CLASS_SCHEMA,
        "class_entry_id": _require_clean_id(class_entry_id, "class_entry_id"),
        "session_id": _require_clean_id(session_id, "session_id"),
        "question_class": _require_text(question_class, "question_class", max_len=32),
        "accounted": _require_strict_bool(accounted, "accounted"),
        "question_ids": sorted(set(_require_clean_id_list(list(question_ids), "question_ids"))),
        "rationale_text": _require_text(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["class_seal"] = compute_class_seal(rec)
    return rec


def build_element_record(
    *,
    element_id: str,
    session_id: str,
    element_kind: str,
    iri: str,
    label: str,
    definition: str,
    domain_ref: str | None = None,
    range_ref: str | None = None,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": MODEL_ELEMENT_SCHEMA,
        "element_id": _require_clean_id(element_id, "element_id"),
        "session_id": _require_clean_id(session_id, "session_id"),
        "element_kind": _require_text(element_kind, "element_kind", max_len=32),
        "iri": _require_text(iri, "iri", max_len=256),
        "label": _require_text(label, "label", max_len=256),
        "definition": _require_text(definition, "definition", max_len=2048),
        "domain_ref": _require_opt_clean_id(domain_ref, "domain_ref"),
        "range_ref": _require_opt_clean_id(range_ref, "range_ref"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["element_seal"] = compute_element_seal(rec)
    return rec


def build_answer_record(
    *,
    answer_id: str,
    session_id: str,
    question_id: str,
    answer_status: str = "answered",
    answer_text: str = "Answer bound to declared model elements and verified.",
    bound_element_ids: Sequence[str] = (),
    gap_id: str | None = None,
    answered_by_label_only: bool = False,
    subject_ref: str = "term-person",
    object_ref: str = "term-agent",
    temporal_order: str = "none",
    authorization_state: str = "not_applicable",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": ANSWER_SCHEMA,
        "answer_id": _require_clean_id(answer_id, "answer_id"),
        "session_id": _require_clean_id(session_id, "session_id"),
        "question_id": _require_clean_id(question_id, "question_id"),
        "answer_status": _require_text(answer_status, "answer_status", max_len=32),
        "answer_text": _require_text(answer_text, "answer_text", max_len=512),
        "bound_element_ids": sorted(set(_require_clean_id_list(list(bound_element_ids), "bound_element_ids"))),
        "gap_id": _require_opt_clean_id(gap_id, "gap_id"),
        "answered_by_label_only": _require_strict_bool(answered_by_label_only, "answered_by_label_only"),
        "subject_ref": _require_clean_id(subject_ref, "subject_ref"),
        "object_ref": _require_clean_id(object_ref, "object_ref"),
        "temporal_order": _require_text(temporal_order, "temporal_order", max_len=32),
        "authorization_state": _require_text(authorization_state, "authorization_state", max_len=32),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["answer_seal"] = compute_answer_seal(rec)
    return rec


def build_gap_record(
    *,
    gap_id: str,
    session_id: str,
    question_id: str,
    gap_kind: str = "missing_element",
    reason_text: str = "Declared gap recorded for missing model element binding.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": GAP_SCHEMA,
        "gap_id": _require_clean_id(gap_id, "gap_id"),
        "session_id": _require_clean_id(session_id, "session_id"),
        "question_id": _require_clean_id(question_id, "question_id"),
        "gap_kind": _require_text(gap_kind, "gap_kind", max_len=64),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["gap_seal"] = compute_gap_seal(rec)
    return rec


def build_unknown_record(
    *,
    unknown_id: str,
    session_id: str,
    question_id: str,
    status: str = "unanswered",
    reason_text: str = "Question remains unanswered in current session ledger.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": UNKNOWN_SCHEMA,
        "unknown_id": _require_clean_id(unknown_id, "unknown_id"),
        "session_id": _require_clean_id(session_id, "session_id"),
        "question_id": _require_clean_id(question_id, "question_id"),
        "status": _require_text(status, "status", max_len=32),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["unknown_seal"] = compute_unknown_seal(rec)
    return rec


def build_budget_record(
    *,
    budget_id: str,
    session_id: str,
    max_questions: int,
    consumed_questions: int,
    remaining_questions: int | None = None,
    exhausted: bool | None = None,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    mq = _require_strict_int(max_questions, "max_questions", lo=1, hi=_MAX_COUNT_CEILING)
    cq = _require_strict_int(consumed_questions, "consumed_questions", lo=0, hi=_MAX_COUNT_CEILING)
    rem = max(0, mq - cq) if remaining_questions is None else _require_strict_int(remaining_questions, "remaining_questions", lo=0, hi=_MAX_COUNT_CEILING)
    exh = (cq >= mq) if exhausted is None else _require_strict_bool(exhausted, "exhausted")
    rec = {
        "schema": BUDGET_SCHEMA,
        "budget_id": _require_clean_id(budget_id, "budget_id"),
        "session_id": _require_clean_id(session_id, "session_id"),
        "max_questions": mq,
        "consumed_questions": cq,
        "remaining_questions": rem,
        "exhausted": exh,
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["budget_seal"] = compute_budget_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Strict record validators
# ---------------------------------------------------------------------------


def _validate_inventory(raw: Mapping[str, Any], label: str) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, label)
    _reject_unknown_keys(m, _ALLOWED_INVENTORY_KEYS, label)
    if m.get("schema") != INVENTORY_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"{label}.schema must be {INVENTORY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{label}.recorded_at_utc")
    exp_mb = m.get("expected_max_budget")
    if exp_mb is not None:
        exp_mb = _require_strict_int(exp_mb, f"{label}.expected_max_budget", lo=1, hi=_MAX_COUNT_CEILING)
    rec = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(m.get("inventory_id"), f"{label}.inventory_id"),
        "session_id": _require_clean_id(m.get("session_id"), f"{label}.session_id"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_question_ids": _require_clean_id_list(m.get("expected_question_ids", []), f"{label}.expected_question_ids"),
        "expected_question_classes": _require_clean_id_list(m.get("expected_question_classes", []), f"{label}.expected_question_classes"),
        "expected_answer_ids": _require_clean_id_list(m.get("expected_answer_ids", []), f"{label}.expected_answer_ids"),
        "expected_element_ids": _require_clean_id_list(m.get("expected_element_ids", []), f"{label}.expected_element_ids"),
        "expected_gap_ids": _require_clean_id_list(m.get("expected_gap_ids", []), f"{label}.expected_gap_ids"),
        "expected_unknown_ids": _require_clean_id_list(m.get("expected_unknown_ids", []), f"{label}.expected_unknown_ids"),
        "expected_budget_ids": _require_clean_id_list(m.get("expected_budget_ids", []), f"{label}.expected_budget_ids"),
        "expected_session_ids": _require_clean_id_list(m.get("expected_session_ids", []), f"{label}.expected_session_ids"),
        "declared_question_count": _require_strict_int(m.get("declared_question_count"), f"{label}.declared_question_count"),
        "declared_class_count": _require_strict_int(m.get("declared_class_count"), f"{label}.declared_class_count"),
        "declared_answer_count": _require_strict_int(m.get("declared_answer_count"), f"{label}.declared_answer_count"),
        "declared_element_count": _require_strict_int(m.get("declared_element_count"), f"{label}.declared_element_count"),
        "declared_gap_count": _require_strict_int(m.get("declared_gap_count"), f"{label}.declared_gap_count"),
        "declared_unknown_count": _require_strict_int(m.get("declared_unknown_count"), f"{label}.declared_unknown_count"),
        "declared_budget_count": _require_strict_int(m.get("declared_budget_count"), f"{label}.declared_budget_count"),
        "declared_session_count": _require_strict_int(m.get("declared_session_count"), f"{label}.declared_session_count"),
        "expected_max_budget": exp_mb,
        "inventory_label": _require_opt_text(m.get("inventory_label"), f"{label}.inventory_label", max_len=128),
    }
    unsealed, forged = _check_seal(m, "inventory_seal", compute_inventory_seal)
    return rec, unsealed, forged


def _validate_session(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool, int]:
    m = _require_mapping(raw, f"sessions[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_SESSION_KEYS, f"sessions[{idx}]")
    if m.get("schema") != SESSION_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"sessions[{idx}].schema must be {SESSION_SCHEMA!r}")
    parse_iso_utc(m.get("started_at_utc"), f"sessions[{idx}].started_at_utc")
    parse_iso_utc(m.get("updated_at_utc"), f"sessions[{idx}].updated_at_utc")
    parse_iso_utc(m.get("recorded_at_utc"), f"sessions[{idx}].recorded_at_utc")
    raw_qids = _require_clean_id_list(m.get("question_ids", []), f"sessions[{idx}].question_ids")
    unique_qids = sorted(set(raw_qids))
    dup_qids = len(raw_qids) - len(unique_qids)
    rec = {
        "schema": SESSION_SCHEMA,
        "session_id": _require_clean_id(m.get("session_id"), f"sessions[{idx}].session_id"),
        "parent_session_id": _require_opt_clean_id(m.get("parent_session_id"), f"sessions[{idx}].parent_session_id"),
        "session_seq": _require_strict_int(m.get("session_seq", 1), f"sessions[{idx}].session_seq", lo=1, hi=1000),
        "status": _require_text(m.get("status", "active"), f"sessions[{idx}].status", max_len=32),
        "question_ids": unique_qids,
        "started_at_utc": m["started_at_utc"],
        "updated_at_utc": m["updated_at_utc"],
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"sessions[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "session_seal", compute_session_seal)
    return rec, unsealed, forged, dup_qids


def _validate_question(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"questions[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_QUESTION_KEYS, f"questions[{idx}]")
    if m.get("schema") != QUESTION_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"questions[{idx}].schema must be {QUESTION_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"questions[{idx}].recorded_at_utc")
    rec = {
        "schema": QUESTION_SCHEMA,
        "question_id": _require_clean_id(m.get("question_id"), f"questions[{idx}].question_id"),
        "session_id": _require_clean_id(m.get("session_id"), f"questions[{idx}].session_id"),
        "question_class": _require_text(m.get("question_class"), f"questions[{idx}].question_class", max_len=32),
        "question_text": _require_text(m.get("question_text"), f"questions[{idx}].question_text", max_len=512),
        "polarity_text": _require_text(m.get("polarity_text", "Competency question declared and required for session coverage."), f"questions[{idx}].polarity_text", max_len=512),
        "subject_ref": _require_clean_id(m.get("subject_ref", "term-person"), f"questions[{idx}].subject_ref"),
        "object_ref": _require_clean_id(m.get("object_ref", "term-agent"), f"questions[{idx}].object_ref"),
        "temporal_order": _require_text(m.get("temporal_order", "none"), f"questions[{idx}].temporal_order", max_len=32),
        "expected_auth_state": _require_text(m.get("expected_auth_state", "not_applicable"), f"questions[{idx}].expected_auth_state", max_len=32),
        "expected_element_ids": sorted(set(_require_clean_id_list(m.get("expected_element_ids", []), f"questions[{idx}].expected_element_ids"))),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"questions[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "question_seal", compute_question_seal)
    return rec, unsealed, forged


def _validate_class(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"question_classes[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_CLASS_KEYS, f"question_classes[{idx}]")
    if m.get("schema") != QUESTION_CLASS_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"question_classes[{idx}].schema must be {QUESTION_CLASS_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"question_classes[{idx}].recorded_at_utc")
    rec = {
        "schema": QUESTION_CLASS_SCHEMA,
        "class_entry_id": _require_clean_id(m.get("class_entry_id"), f"question_classes[{idx}].class_entry_id"),
        "session_id": _require_clean_id(m.get("session_id"), f"question_classes[{idx}].session_id"),
        "question_class": _require_text(m.get("question_class"), f"question_classes[{idx}].question_class", max_len=32),
        "accounted": _require_strict_bool(m.get("accounted", False), f"question_classes[{idx}].accounted"),
        "question_ids": sorted(set(_require_clean_id_list(m.get("question_ids", []), f"question_classes[{idx}].question_ids"))),
        "rationale_text": _require_text(m.get("rationale_text", "Question class accounted and covered by declared questions."), f"question_classes[{idx}].rationale_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"question_classes[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "class_seal", compute_class_seal)
    return rec, unsealed, forged


def _validate_element(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"model_elements[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_ELEMENT_KEYS, f"model_elements[{idx}]")
    if m.get("schema") != MODEL_ELEMENT_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"model_elements[{idx}].schema must be {MODEL_ELEMENT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"model_elements[{idx}].recorded_at_utc")
    rec = {
        "schema": MODEL_ELEMENT_SCHEMA,
        "element_id": _require_clean_id(m.get("element_id"), f"model_elements[{idx}].element_id"),
        "session_id": _require_clean_id(m.get("session_id"), f"model_elements[{idx}].session_id"),
        "element_kind": _require_text(m.get("element_kind"), f"model_elements[{idx}].element_kind", max_len=32),
        "iri": _require_text(m.get("iri"), f"model_elements[{idx}].iri", max_len=256),
        "label": _require_text(m.get("label"), f"model_elements[{idx}].label", max_len=256),
        "definition": _require_text(m.get("definition"), f"model_elements[{idx}].definition", max_len=2048),
        "domain_ref": _require_opt_clean_id(m.get("domain_ref"), f"model_elements[{idx}].domain_ref"),
        "range_ref": _require_opt_clean_id(m.get("range_ref"), f"model_elements[{idx}].range_ref"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"model_elements[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "element_seal", compute_element_seal)
    return rec, unsealed, forged


def _validate_answer(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"answers[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_ANSWER_KEYS, f"answers[{idx}]")
    if m.get("schema") != ANSWER_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"answers[{idx}].schema must be {ANSWER_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"answers[{idx}].recorded_at_utc")
    rec = {
        "schema": ANSWER_SCHEMA,
        "answer_id": _require_clean_id(m.get("answer_id"), f"answers[{idx}].answer_id"),
        "session_id": _require_clean_id(m.get("session_id"), f"answers[{idx}].session_id"),
        "question_id": _require_clean_id(m.get("question_id"), f"answers[{idx}].question_id"),
        "answer_status": _require_text(m.get("answer_status", "unknown"), f"answers[{idx}].answer_status", max_len=32),
        "answer_text": _require_text(m.get("answer_text"), f"answers[{idx}].answer_text", max_len=512),
        "bound_element_ids": sorted(set(_require_clean_id_list(m.get("bound_element_ids", []), f"answers[{idx}].bound_element_ids"))),
        "gap_id": _require_opt_clean_id(m.get("gap_id"), f"answers[{idx}].gap_id"),
        "answered_by_label_only": _require_strict_bool(m.get("answered_by_label_only", False), f"answers[{idx}].answered_by_label_only"),
        "subject_ref": _require_clean_id(m.get("subject_ref", "term-person"), f"answers[{idx}].subject_ref"),
        "object_ref": _require_clean_id(m.get("object_ref", "term-agent"), f"answers[{idx}].object_ref"),
        "temporal_order": _require_text(m.get("temporal_order", "none"), f"answers[{idx}].temporal_order", max_len=32),
        "authorization_state": _require_text(m.get("authorization_state", "not_applicable"), f"answers[{idx}].authorization_state", max_len=32),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"answers[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "answer_seal", compute_answer_seal)
    return rec, unsealed, forged


def _validate_gap(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"gaps[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_GAP_KEYS, f"gaps[{idx}]")
    if m.get("schema") != GAP_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"gaps[{idx}].schema must be {GAP_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"gaps[{idx}].recorded_at_utc")
    rec = {
        "schema": GAP_SCHEMA,
        "gap_id": _require_clean_id(m.get("gap_id"), f"gaps[{idx}].gap_id"),
        "session_id": _require_clean_id(m.get("session_id"), f"gaps[{idx}].session_id"),
        "question_id": _require_clean_id(m.get("question_id"), f"gaps[{idx}].question_id"),
        "gap_kind": _require_text(m.get("gap_kind", "missing_element"), f"gaps[{idx}].gap_kind", max_len=64),
        "reason_text": _require_text(m.get("reason_text"), f"gaps[{idx}].reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"gaps[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "gap_seal", compute_gap_seal)
    return rec, unsealed, forged


def _validate_unknown(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"unknown_questions[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_UNKNOWN_KEYS, f"unknown_questions[{idx}]")
    if m.get("schema") != UNKNOWN_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"unknown_questions[{idx}].schema must be {UNKNOWN_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"unknown_questions[{idx}].recorded_at_utc")
    rec = {
        "schema": UNKNOWN_SCHEMA,
        "unknown_id": _require_clean_id(m.get("unknown_id"), f"unknown_questions[{idx}].unknown_id"),
        "session_id": _require_clean_id(m.get("session_id"), f"unknown_questions[{idx}].session_id"),
        "question_id": _require_clean_id(m.get("question_id"), f"unknown_questions[{idx}].question_id"),
        "status": _require_text(m.get("status", "unanswered"), f"unknown_questions[{idx}].status", max_len=32),
        "reason_text": _require_text(m.get("reason_text"), f"unknown_questions[{idx}].reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"unknown_questions[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "unknown_seal", compute_unknown_seal)
    return rec, unsealed, forged


def _validate_budget(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"budgets[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_BUDGET_KEYS, f"budgets[{idx}]")
    if m.get("schema") != BUDGET_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"budgets[{idx}].schema must be {BUDGET_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"budgets[{idx}].recorded_at_utc")
    rec = {
        "schema": BUDGET_SCHEMA,
        "budget_id": _require_clean_id(m.get("budget_id"), f"budgets[{idx}].budget_id"),
        "session_id": _require_clean_id(m.get("session_id"), f"budgets[{idx}].session_id"),
        "max_questions": _require_strict_int(m.get("max_questions"), f"budgets[{idx}].max_questions", lo=1, hi=_MAX_COUNT_CEILING),
        "consumed_questions": _require_strict_int(m.get("consumed_questions"), f"budgets[{idx}].consumed_questions", lo=0, hi=_MAX_COUNT_CEILING),
        "remaining_questions": _require_strict_int(m.get("remaining_questions"), f"budgets[{idx}].remaining_questions", lo=0, hi=_MAX_COUNT_CEILING),
        "exhausted": _require_strict_bool(m.get("exhausted", False), f"budgets[{idx}].exhausted"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"budgets[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "budget_seal", compute_budget_seal)
    return rec, unsealed, forged


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_competency_question_session(
    *,
    session_id: str | None = None,
    as_of_utc: str | None = None,
    ontology_record_kind: str = "ontology_data",
    rule_ids: Sequence[str] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    sessions: Sequence[Mapping[str, Any]] | None = None,
    questions: Sequence[Mapping[str, Any]] | None = None,
    question_classes: Sequence[Mapping[str, Any]] | None = None,
    model_elements: Sequence[Mapping[str, Any]] | None = None,
    answers: Sequence[Mapping[str, Any]] | None = None,
    gaps: Sequence[Mapping[str, Any]] | None = None,
    unknown_questions: Sequence[Mapping[str, Any]] | None = None,
    budgets: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    no_gaps_claimed: bool = False,
) -> dict[str, Any]:
    """Evaluate Onto #4 competency-question elicitation session ledger from offline records."""
    eff_policy, policy_defaulted = validate_policy(policy)
    if reference_policy is not None:
        ref_pol = _validate_policy_dict(_require_mapping(reference_policy, "reference_policy"), "reference_policy")
        for fk in ("min_questions", "min_model_elements", "min_coverage_pct"):
            if eff_policy[fk] < ref_pol[fk]:
                raise CompetencySessionFailure("policy_error", f"policy.{fk} weaker than reference_policy")
        if eff_policy["max_age_seconds"] > ref_pol["max_age_seconds"]:
            raise CompetencySessionFailure("policy_error", "policy.max_age_seconds weaker than reference_policy")

    eff_sid = _require_opt_clean_id(session_id, "session_id")
    eff_as_of_str = _require_opt_text(as_of_utc, "as_of_utc", max_len=64)
    as_of_dt = parse_iso_utc(eff_as_of_str, "as_of_utc") if eff_as_of_str is not None else None
    eff_kind = _norm_key(_require_text(ontology_record_kind, "ontology_record_kind", max_len=32))
    eff_no_gaps = _require_strict_bool(no_gaps_claimed, "no_gaps_claimed")
    eff_rule_ids = sorted(set(_require_clean_id_list([] if rule_ids is None else list(rule_ids), "rule_ids")))

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []
    redacted_fields: list[str] = []
    secret_hits: set[str] = set()
    missing_inv_count = 0
    unsealed_count = 0
    duplicate_count = 0
    ghost_count = 0
    stale_detected = False
    ambiguous_polarity_count = 0
    out_of_inventory_count = 0

    def _scan_text(txt: str | None, tag: str) -> str | None:
        if txt is None:
            return None
        hits = scan_secret_shapes(txt)
        if hits:
            secret_hits.update(hits)
            refusals.append("secret_shaped_content_refused")
            contradictions.append(f"secret_shape:{tag}")
            redacted_fields.append(tag)
            return _REDACTED_LABEL
        if _has_identifier_shape(txt):
            redacted_fields.append(tag)
            return _REDACTED_LABEL
        return txt

    def _check_freshness(ts_str: str, tag: str) -> None:
        nonlocal stale_detected
        if as_of_dt is None:
            return
        ts_dt = parse_iso_utc(ts_str, tag)
        age = (as_of_dt - ts_dt).total_seconds()
        if age < -300:
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_ts:{tag}")
        elif age > eff_policy["max_age_seconds"]:
            stale_detected = True
            reasons.append("stale_audit_record")
            caveats.append(f"stale:{tag}")

    clean_decl_label = _scan_text(_require_opt_text(declared_label, "declared_label", max_len=128), "declared_label")
    clean_decl_scope = _scan_text(_require_opt_text(declared_scope, "declared_scope", max_len=128), "declared_scope")
    is_whole_claim = is_fleet_whole_scope(declared_scope)
    if is_whole_claim and reference_inventory is None:
        reasons.append("whole_scope_missing_reference_inventory")

    if eff_kind not in ONTOLOGY_RECORD_KINDS:
        out_of_inventory_count += 1
        refusals.append("out_of_inventory_ontology_kind_refused")
        contradictions.append(f"invalid_ontology_kind:{eff_kind}")

    # 1. Inventory & reference_inventory.
    inv_rec: dict[str, Any] | None = None
    ref_inv_rec: dict[str, Any] | None = None
    if inventory is None:
        missing_inv_count += 1
        reasons.append("missing_inventory")
    else:
        inv_rec, inv_unsealed, inv_forged = _validate_inventory(inventory, "inventory")
        if inv_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_inventory_record")
        if inv_forged:
            refusals.append("forged_inventory_seal_refused")
            contradictions.append("forged_inventory_seal")
        if eff_sid is not None and inv_rec["session_id"] != eff_sid:
            refusals.append("cross_session_record_refused")
            contradictions.append("cross_session_inventory")
        elif eff_sid is None:
            eff_sid = inv_rec["session_id"]
        _check_freshness(inv_rec["recorded_at_utc"], "inventory.recorded_at_utc")
        _scan_text(inv_rec["inventory_label"], "inventory_label")

    if reference_inventory is not None:
        ref_inv_rec, ref_unsealed, ref_forged = _validate_inventory(reference_inventory, "reference_inventory")
        if ref_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_reference_inventory")
        if ref_forged:
            refusals.append("forged_reference_inventory_seal_refused")
            contradictions.append("forged_reference_inventory_seal")
        _scan_text(ref_inv_rec["inventory_label"], "reference_inventory_label")
        if inv_rec is not None:
            for exp_key, ref_tag in (
                ("expected_question_ids", "inventory_weakened_dropped_questions_refused"),
                ("expected_question_classes", "inventory_weakened_dropped_classes_refused"),
                ("expected_gap_ids", "inventory_weakened_dropped_gaps_refused"),
                ("expected_unknown_ids", "inventory_weakened_dropped_unknowns_refused"),
                ("expected_element_ids", "inventory_weakened_dropped_elements_refused"),
            ):
                if set(ref_inv_rec[exp_key]) - set(inv_rec[exp_key]):
                    refusals.append(ref_tag)
                    contradictions.append(f"weakened_{exp_key}_vs_reference")
            if ref_inv_rec["expected_max_budget"] is not None and inv_rec["expected_max_budget"] is not None:
                if inv_rec["expected_max_budget"] < ref_inv_rec["expected_max_budget"]:
                    refusals.append("budget_denominator_weakened_refused")
                    contradictions.append("inventory_budget_shrunk_vs_reference")

    exp_q = set(inv_rec["expected_question_ids"]) if inv_rec else set()
    exp_cls = set(inv_rec["expected_question_classes"]) if inv_rec else set()
    exp_ans = set(inv_rec["expected_answer_ids"]) if inv_rec else set()
    exp_el = set(inv_rec["expected_element_ids"]) if inv_rec else set()
    exp_gap = set(inv_rec["expected_gap_ids"]) if inv_rec else set()
    exp_unk = set(inv_rec["expected_unknown_ids"]) if inv_rec else set()
    exp_bud = set(inv_rec["expected_budget_ids"]) if inv_rec else set()
    exp_sess = set(inv_rec["expected_session_ids"]) if inv_rec else set()

    if inv_rec is not None and not exp_q and _is_favourable_label(inv_rec["inventory_label"]):
        reasons.append("label_only_inventory_unverified")

    # 2. Sessions & resume lineage.
    raw_sess = [] if sessions is None else list(sessions)
    if sessions is None:
        missing_inv_count += 1
        reasons.append("missing_sessions")
    elif len(raw_sess) > eff_policy["max_sessions"]:
        raise CompetencySessionFailure("bound_error", f"sessions exceeds max_sessions={eff_policy['max_sessions']}")

    sess_map: dict[str, dict[str, Any]] = {}
    sess_audits: list[dict[str, Any]] = []
    for srec, s_unsealed, s_forged, s_dup_qids in sorted((_validate_session(s, i) for i, s in enumerate(raw_sess)), key=lambda x: (x[0]["session_seq"], x[0]["session_id"])):
        sid_s = srec["session_id"]
        s_status = "valid"
        if s_dup_qids > 0:
            duplicate_count += s_dup_qids
            refusals.append("duplicate_session_question_id_refused")
            contradictions.append(f"duplicate_session_question_id:{sid_s}")
            s_status = "blocked_duplicate_question_ids"
        if s_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_session_record")
        if s_forged:
            refusals.append("forged_session_seal_refused")
            contradictions.append(f"forged_session_seal:{sid_s}")
            s_status = "blocked_forged"
        _check_freshness(srec["recorded_at_utc"], f"session.{sid_s}.recorded_at_utc")
        if sid_s in sess_map:
            duplicate_count += 1
            refusals.append("duplicate_session_refused")
            contradictions.append(f"duplicate_session:{sid_s}")
            continue
        st_k = _norm_key(srec["status"])
        if st_k not in SESSION_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_session_status_refused")
            contradictions.append(f"invalid_session_status:{sid_s}")
            s_status = "blocked_invalid_status"
        st_dt = parse_iso_utc(srec["started_at_utc"], f"session.{sid_s}.started_at_utc")
        up_dt = parse_iso_utc(srec["updated_at_utc"], f"session.{sid_s}.updated_at_utc")
        if up_dt < st_dt:
            refusals.append("timestamp_order_violation_refused")
            contradictions.append(f"session_updated_before_started:{sid_s}")
            s_status = "blocked_timestamp_order"
        if srec["parent_session_id"] is not None:
            if srec["parent_session_id"] == sid_s or srec["parent_session_id"] not in sess_map:
                refusals.append("session_resume_lineage_broken_refused")
                contradictions.append(f"session_missing_parent:{sid_s}")
                s_status = "blocked_lineage"
            else:
                par = sess_map[srec["parent_session_id"]]
                par_up = parse_iso_utc(par["updated_at_utc"], f"session.{par['session_id']}.updated_at_utc")
                if up_dt < par_up:
                    refusals.append("timestamp_order_violation_refused")
                    contradictions.append(f"resumed_before_parent:{sid_s}")
                    s_status = "blocked_timestamp_order"
                if set(par["question_ids"]) - set(srec["question_ids"]):
                    refusals.append("session_resume_dropped_items_refused")
                    contradictions.append(f"resumed_dropped_questions:{sid_s}")
                    s_status = "blocked_dropped_items"
                if srec["session_seq"] <= par["session_seq"]:
                    refusals.append("session_resume_lineage_broken_refused")
                    contradictions.append(f"resumed_seq_not_increasing:{sid_s}")
                    s_status = "blocked_lineage"
        elif srec["session_seq"] > 1:
            refusals.append("session_resume_lineage_broken_refused")
            contradictions.append(f"session_seq_without_parent:{sid_s}")
            s_status = "blocked_lineage"
        if not srec["expected_present"] or (exp_sess and sid_s not in exp_sess):
            ghost_count += 1
            reasons.append("ghost_session_unresolved")
            caveats.append(f"ghost_session:{sid_s}")
        sess_map[sid_s] = srec
        sess_audits.append(
            {
                "session_id": sid_s,
                "parent_session_id": srec["parent_session_id"],
                "session_seq": srec["session_seq"],
                "status_declared": st_k,
                "status": s_status,
                "absence_claimable": False,
            }
        )

    allowed_record_sids: set[str] = set()
    if eff_sid is not None:
        allowed_record_sids.add(eff_sid)
        # Allow records from ancestor sessions along parent_session_id chain when resuming.
        cur = sess_map.get(eff_sid)
        seen_chain: set[str] = set()
        while cur is not None and cur["parent_session_id"] is not None and cur["parent_session_id"] not in seen_chain:
            par_id = cur["parent_session_id"]
            seen_chain.add(par_id)
            allowed_record_sids.add(par_id)
            cur = sess_map.get(par_id)

    if exp_sess and set(sess_map.keys()) != exp_sess:
        reasons.append("session_inventory_mismatch")

    def _check_session_owner(rec_sid: str, tag: str) -> bool:
        if eff_sid is None:
            return True
        if rec_sid not in allowed_record_sids:
            refusals.append("cross_session_record_refused")
            contradictions.append(f"cross_session:{tag}")
            return False
        return True

    # 3. Model elements (term / relation / constraint).
    raw_el = [] if model_elements is None else list(model_elements)
    if model_elements is None:
        missing_inv_count += 1
        reasons.append("missing_model_elements")
    elif len(raw_el) > eff_policy["max_model_elements"]:
        raise CompetencySessionFailure("bound_error", f"model_elements exceeds max_model_elements={eff_policy['max_model_elements']}")

    el_map: dict[str, dict[str, Any]] = {}
    el_iri_seen: dict[str, str] = {}
    el_label_seen: dict[str, str] = {}
    el_audits: list[dict[str, Any]] = []
    valid_el_ids: set[str] = set()
    valid_term_count = 0
    for el, e_unsealed, e_forged in sorted((_validate_element(x, i) for i, x in enumerate(raw_el)), key=lambda x: x[0]["element_id"]):
        eid = el["element_id"]
        e_status = "valid_bound"
        if e_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_element_record")
        if e_forged:
            refusals.append("forged_element_seal_refused")
            contradictions.append(f"forged_element_seal:{eid}")
            e_status = "blocked_forged"
        if not _check_session_owner(el["session_id"], f"element:{eid}"):
            e_status = "blocked_cross_session"
        _check_freshness(el["recorded_at_utc"], f"element.{eid}.recorded_at_utc")
        clean_elbl = _scan_text(el["label"], f"element_label:{eid}")
        _scan_text(el["definition"], f"element_def:{eid}")
        if eid in el_map:
            duplicate_count += 1
            refusals.append("duplicate_element_refused")
            contradictions.append(f"duplicate_element:{eid}")
            continue
        ekind = _norm_key(el["element_kind"])
        if ekind not in MODEL_ELEMENT_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_element_kind_refused")
            contradictions.append(f"invalid_element_kind:{eid}")
            e_status = "blocked_invalid_kind"
        iri_ok, iri_err = _validate_iri(el["iri"])
        if not iri_ok:
            refusals.append("invalid_or_evil_iri_refused")
            contradictions.append(f"invalid_element_iri:{eid}:{iri_err}")
            e_status = "blocked_invalid_iri"
        else:
            iri_k = normalize_iri_or_term(el["iri"])
            if iri_k in el_iri_seen:
                duplicate_count += 1
                refusals.append("duplicate_element_refused")
                contradictions.append(f"duplicate_element_iri:{eid}:{el_iri_seen[iri_k]}")
                continue
            el_iri_seen[iri_k] = eid
        lbl_k = semantic_text_key(el["label"])
        if lbl_k and lbl_k in el_label_seen:
            duplicate_count += 1
            refusals.append("duplicate_element_label_refused")
            contradictions.append(f"duplicate_element_label:{eid}:{el_label_seen[lbl_k]}")
            continue
        if lbl_k:
            el_label_seen[lbl_k] = eid
        if _looks_like_iri_or_curie(el["label"]):
            refusals.append("label_iri_swap_refused")
            contradictions.append(f"element_label_is_iri:{eid}")
            e_status = "blocked_unbound_label"
        elif _is_degenerate_value(el["label"]) or _is_degenerate_value(el["definition"]):
            refusals.append("degenerate_element_refused")
            contradictions.append(f"degenerate_element:{eid}")
            e_status = "blocked_degenerate"
        else:
            lbl_toks = _binding_tokens(el["label"])
            id_toks = _binding_tokens(eid) - _GENERIC_ID_PREFIX_TOKENS
            iri_toks = _binding_tokens(_iri_local_name(el["iri"])) if iri_ok else frozenset()
            if not lbl_toks or not (lbl_toks & (id_toks | iri_toks)):
                refusals.append("element_label_binding_mismatch_refused")
                contradictions.append(f"element_label_unbound:{eid}")
                e_status = "blocked_unbound_label"
            def_raw = el["definition"]
            def_decoded, _, def_unk_enc = decode_obfuscated_variants(def_raw)
            def_cands = [def_raw] + def_decoded
            if def_unk_enc:
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_element_definition_polarity")
                contradictions.append(f"element_definition_obfuscated:{eid}")
                e_status = "unknown_polarity"
            elif any(_PG_PLAIN_NEG_RE.search(_pg_normalize_surface(c)) for c in def_cands):
                refusals.append("negated_element_definition_refused")
                contradictions.append(f"negated_element_definition:{eid}")
                e_status = "blocked_negated_definition"
            elif any(_HEDGE_PUNCT_RE.search(c) for c in def_cands):
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_element_definition_polarity")
                caveats.append(f"element_definition_hedge:{eid}")
                e_status = "unknown_polarity"
            else:
                def_toks = _binding_tokens(def_raw)
                if not (def_toks & (lbl_toks | id_toks | iri_toks | _ONTOLOGY_DEF_HEADWORDS)):
                    refusals.append("element_definition_unbound_refused")
                    contradictions.append(f"element_definition_unbound:{eid}")
                    e_status = "blocked_unbound_definition"
        if not el["expected_present"] or (exp_el and eid not in exp_el):
            ghost_count += 1
            reasons.append("ghost_element_unresolved")
            caveats.append(f"ghost_element:{eid}")
        if e_status == "valid_bound":
            valid_el_ids.add(eid)
            if ekind == "term":
                valid_term_count += 1
        el_map[eid] = el
        el_audits.append(
            {
                "element_id": eid,
                "element_kind": ekind,
                "label": clean_elbl,
                "status": e_status,
                "absence_claimable": False,
            }
        )

    # Validate domain_ref / range_ref cross-references and relation direction binding on elements.
    for eid in sorted(el_map):
        el = el_map[eid]
        refs_ok = True
        for rf in ("domain_ref", "range_ref"):
            rv = el[rf]
            if rv is not None and rv not in el_map:
                refs_ok = False
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_element_ref_refused")
                contradictions.append(f"element_unknown_{rf}:{eid}:{rv}")
                valid_el_ids.discard(eid)
                for ea in el_audits:
                    if ea["element_id"] == eid and ea["status"] == "valid_bound":
                        ea["status"] = "blocked_unknown_ref"
        if (
            refs_ok
            and _norm_key(el["element_kind"]) == "relation"
            and el["domain_ref"] is not None
            and el["range_ref"] is not None
            and el["domain_ref"] != el["range_ref"]
        ):
            dom_el = el_map[el["domain_ref"]]
            rng_el = el_map[el["range_ref"]]
            dom_pos = _first_token_pos(el["definition"], _element_dir_tokens(dom_el))
            rng_pos = _first_token_pos(el["definition"], _element_dir_tokens(rng_el))
            if dom_pos is not None and rng_pos is not None and rng_pos < dom_pos:
                refusals.append("relation_direction_mismatch_refused")
                contradictions.append(f"relation_definition_direction_reversed:{eid}:{el['domain_ref']}->{el['range_ref']}")
                valid_el_ids.discard(eid)
                for ea in el_audits:
                    if ea["element_id"] == eid and ea["status"] == "valid_bound":
                        ea["status"] = "blocked_direction_mismatch"

    if exp_el and set(el_map.keys()) != exp_el:
        reasons.append("element_inventory_mismatch")
        if (exp_el - set(el_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_elements")

    # Rules-only ontology refusal (ontologies are data; rules are edges).
    if eff_kind == "rules_only" or (valid_term_count == 0 and eff_rule_ids):
        refusals.append("rules_only_ontology_malformed_refused")
        contradictions.append("rules_only_record")

    # 4. Questions.
    raw_q = [] if questions is None else list(questions)
    if questions is None:
        missing_inv_count += 1
        reasons.append("missing_questions")
    elif len(raw_q) > eff_policy["max_questions"]:
        raise CompetencySessionFailure("bound_error", f"questions exceeds max_questions={eff_policy['max_questions']}")

    q_map: dict[str, dict[str, Any]] = {}
    q_sem_seen: dict[tuple[str, str], str] = {}
    q_audits: list[dict[str, Any]] = []
    valid_q_ids: set[str] = set()
    for qrec, q_unsealed, q_forged in sorted((_validate_question(x, i) for i, x in enumerate(raw_q)), key=lambda x: x[0]["question_id"]):
        qid = qrec["question_id"]
        q_status = "valid"
        if q_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_question_record")
        if q_forged:
            refusals.append("forged_question_seal_refused")
            contradictions.append(f"forged_question_seal:{qid}")
            q_status = "blocked_forged"
        if not _check_session_owner(qrec["session_id"], f"question:{qid}"):
            q_status = "blocked_cross_session"
        _check_freshness(qrec["recorded_at_utc"], f"question.{qid}.recorded_at_utc")
        _scan_text(qrec["question_text"], f"question_text:{qid}")
        _scan_text(qrec["polarity_text"], f"question_polarity:{qid}")
        if qid in q_map:
            duplicate_count += 1
            refusals.append("duplicate_question_refused")
            contradictions.append(f"duplicate_question:{qid}")
            continue
        qcls = _norm_key(qrec["question_class"])
        sem_k = (qcls, semantic_text_key(qrec["question_text"]))
        if sem_k in q_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_question_refused")
            contradictions.append(f"duplicate_question_tuple:{qid}:{q_sem_seen[sem_k]}")
            continue
        q_sem_seen[sem_k] = qid
        if qcls not in QUESTION_CLASS_SET:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_question_class_refused")
            contradictions.append(f"invalid_question_class:{qid}")
            q_status = "blocked_invalid_class"
        if _is_degenerate_value(qrec["question_text"]):
            refusals.append("degenerate_question_refused")
            contradictions.append(f"degenerate_question:{qid}")
            q_status = "blocked_degenerate"
        if _norm_key(qrec["temporal_order"]) not in TEMPORAL_ORDERS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_temporal_order_refused")
            contradictions.append(f"invalid_question_temporal:{qid}")
            q_status = "blocked_invalid_temporal"
        if _norm_key(qrec["expected_auth_state"]) not in AUTH_STATES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_auth_state_refused")
            contradictions.append(f"invalid_question_auth:{qid}")
            q_status = "blocked_invalid_auth"
        q_pol = analyze_closed_polarity(qrec["polarity_text"], role="generic", strict_affirmed=True)
        if q_pol.polarity == "degenerate":
            refusals.append("degenerate_question_refused")
            contradictions.append(f"degenerate_question_polarity:{qid}")
            q_status = "blocked_degenerate"
        elif q_pol.polarity == "negated":
            refusals.append("negated_question_polarity_refused")
            contradictions.append(f"negated_question_polarity:{qid}")
            q_status = "blocked_negated"
        elif q_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_question_polarity")
            caveats.append(f"question_polarity:{qid}:{q_pol.shape}")
            if q_status == "valid":
                q_status = "unknown_polarity"
        for exp_eid in qrec["expected_element_ids"]:
            if exp_eid not in el_map:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_element_ref_refused")
                contradictions.append(f"question_unknown_element:{qid}:{exp_eid}")
                q_status = "blocked_unknown_element"
        # Item 0 #1: Bind question_text against subject/object/class/expected elements & polarity by shape.
        q_raw_txt = qrec["question_text"]
        q_decoded, _, q_unk_enc = decode_obfuscated_variants(q_raw_txt)
        q_cands = [q_raw_txt] + q_decoded
        q_toks = _binding_tokens(q_raw_txt) - _QUESTION_STOPWORDS
        q_stems = _stem_tokens(q_toks)
        q_auth_exp = _norm_key(qrec["expected_auth_state"])
        q_temp_exp = _norm_key(qrec["temporal_order"])
        if q_unk_enc:
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_question_polarity")
            caveats.append(f"question_text_obfuscated:{qid}")
            if q_status == "valid":
                q_status = "unknown_polarity"
        elif any(re.search(r"[~±]|\?{2,}", c) for c in q_cands):
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_question_polarity")
            caveats.append(f"question_text_hedge:{qid}")
            if q_status == "valid":
                q_status = "unknown_polarity"
        else:
            q_has_neg = any(_PG_PLAIN_NEG_RE.search(_pg_normalize_surface(c)) for c in q_cands)
            q_all_toks = set().union(*(_binding_tokens(c) for c in q_cands))
            if qcls == "authorization" and q_auth_exp == "authorized" and (q_has_neg or (q_all_toks & _AUTH_NEG_TOKENS)):
                refusals.append("question_text_polarity_mismatch_refused")
                contradictions.append(f"question_auth_inverted:{qid}")
                q_status = "blocked_inverted_question"
            elif qcls == "authorization" and q_auth_exp == "unauthorized" and not q_has_neg and not (q_all_toks & _AUTH_NEG_TOKENS) and (q_all_toks & _AUTH_POS_TOKENS):
                refusals.append("question_text_polarity_mismatch_refused")
                contradictions.append(f"question_auth_inverted:{qid}")
                q_status = "blocked_inverted_question"
            elif q_has_neg:
                refusals.append("negated_question_text_refused")
                contradictions.append(f"question_text_negated:{qid}")
                q_status = "blocked_negated_question"
            else:
                # Item 0 #1 (onto #8): Closed-set polarity on ALL question_text fields (no list bypass).
                _q_extra = tuple(
                    w
                    for r in (qrec["subject_ref"], qrec["object_ref"], *qrec["expected_element_ids"])
                    if r in el_map
                    for w in (el_map[r].get("label", ""),)
                    if type(w) is str and w.strip()
                )
                if qcls == "negative":
                    _q_norm_cls = _pg_normalize_surface(q_raw_txt)
                    _q_words_cls = [t.strip("'-") for t in re.findall(r"[a-z0-9'\-]+", _q_norm_cls) if t.strip("'-")]
                    _q_filtered = " ".join(w for w in _q_words_cls if w not in ("reject", "rejected"))
                    _q_closed = analyze_closed_polarity(
                        _q_filtered + ("?" if q_raw_txt.rstrip().endswith("?") else ""),
                        role="question",
                        extra_allowed_terms=_q_extra,
                        strict_affirmed=True,
                        allow_question_mark=True,
                    )
                else:
                    _q_closed = analyze_closed_polarity(
                        q_raw_txt,
                        role="question",
                        extra_allowed_terms=_q_extra,
                        strict_affirmed=True,
                        allow_question_mark=True,
                    )
                if _q_closed.polarity == "negated":
                    refusals.append("negated_question_text_refused")
                    contradictions.append(f"question_text_negated:{qid}")
                    q_status = "blocked_negated_question"
                elif _q_closed.polarity == "degenerate":
                    refusals.append("degenerate_question_refused")
                    contradictions.append(f"degenerate_question_text:{qid}")
                    q_status = "blocked_degenerate"
                elif _q_closed.polarity != "affirmed":
                    ambiguous_polarity_count += 1
                    reasons.append("ambiguous_question_polarity")
                    caveats.append(f"question_text_polarity:{qid}:{_q_closed.shape}")
                    if q_status == "valid":
                        q_status = "unknown_polarity"
            if qcls == "temporal":
                if q_temp_exp == "before" and (q_all_toks & _TEMPORAL_BEFORE_OPPOSITES):
                    refusals.append("question_text_polarity_mismatch_refused")
                    contradictions.append(f"question_temporal_inverted:{qid}")
                    q_status = "blocked_inverted_question"
                elif q_temp_exp == "after" and (q_all_toks & _TEMPORAL_AFTER_OPPOSITES):
                    refusals.append("question_text_polarity_mismatch_refused")
                    contradictions.append(f"question_temporal_inverted:{qid}")
                    q_status = "blocked_inverted_question"
                elif q_temp_exp == "simultaneous" and (q_all_toks & (_TEMPORAL_BEFORE_OPPOSITES | _TEMPORAL_AFTER_OPPOSITES)):
                    refusals.append("question_text_polarity_mismatch_refused")
                    contradictions.append(f"question_temporal_inverted:{qid}")
                    q_status = "blocked_inverted_question"
        # Check subject_ref / object_ref / expected_element_ids binding in question_text.
        bound_refs = [r for r in (qrec["subject_ref"], qrec["object_ref"], *qrec["expected_element_ids"]) if r in el_map]
        if bound_refs and q_status in ("valid", "unknown_polarity"):
            entity_toks: set[str] = set()
            def_toks: set[str] = set()
            for r in bound_refs:
                entity_toks.update(_element_entity_tokens(el_map[r]))
                def_toks.update(_binding_tokens(el_map[r]["definition"]) - _QUESTION_STOPWORDS)
            entity_stems = _stem_tokens(frozenset(entity_toks))
            def_stems = _stem_tokens(frozenset(def_toks))
            direct_hits = q_stems & entity_stems
            def_hits = q_stems & def_stems
            if not direct_hits and len(def_hits) < 2:
                refusals.append("question_text_unbound_refused")
                contradictions.append(f"question_text_unbound:{qid}")
                q_status = "blocked_unbound_question"
        # Item 0 #2: Reconcile relation direction against question subject/object.
        for exp_eid in qrec["expected_element_ids"]:
            rel_el = el_map.get(exp_eid)
            if (
                rel_el is not None
                and _norm_key(rel_el["element_kind"]) == "relation"
                and rel_el["domain_ref"] is not None
                and rel_el["range_ref"] is not None
                and rel_el["domain_ref"] != rel_el["range_ref"]
            ):
                if qrec["subject_ref"] == rel_el["range_ref"] and qrec["object_ref"] == rel_el["domain_ref"]:
                    refusals.append("relation_direction_mismatch_refused")
                    contradictions.append(f"question_reverses_relation_direction:{qid}:{exp_eid}")
                    q_status = "blocked_direction_mismatch"
                elif qrec["subject_ref"] != rel_el["domain_ref"] or qrec["object_ref"] != rel_el["range_ref"]:
                    refusals.append("relation_direction_mismatch_refused")
                    contradictions.append(f"question_relation_endpoint_mismatch:{qid}:{exp_eid}")
                    q_status = "blocked_direction_mismatch"
        if not qrec["expected_present"] or (exp_q and qid not in exp_q):
            ghost_count += 1
            reasons.append("ghost_question_unresolved")
            caveats.append(f"ghost_question:{qid}")
        if q_status == "valid":
            valid_q_ids.add(qid)
        q_map[qid] = qrec
        q_audits.append(
            {
                "question_id": qid,
                "question_class": qcls,
                "polarity": q_pol.polarity,
                "status": q_status,
                "absence_claimable": False,
            }
        )

    if exp_q and set(q_map.keys()) != exp_q:
        reasons.append("question_inventory_mismatch")
        if (exp_q - set(q_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_questions")

    # Item 0 #3: Reconcile every session's question_ids against declared question denominator both directions.
    declared_q_denom = exp_q if exp_q else set(q_map.keys())
    leaf_sids = {
        sid_s
        for sid_s in sess_map
        if not any(other["parent_session_id"] == sid_s for other in sess_map.values())
    }
    for sid_s in sorted(sess_map):
        srec = sess_map[sid_s]
        s_qids = set(srec["question_ids"])
        ghost_sq = sorted(s_qids - set(q_map.keys()))
        superset_sq = sorted(s_qids - declared_q_denom)
        subset_sq = sorted(declared_q_denom - s_qids)
        s_mismatch = False
        if ghost_sq:
            out_of_inventory_count += len(ghost_sq)
            refusals.append("session_question_inventory_mismatch_refused")
            contradictions.append(f"session_unknown_question:{sid_s}:{ghost_sq[0]}")
            s_mismatch = True
        if superset_sq:
            reasons.append("session_question_inventory_mismatch")
            refusals.append("session_question_inventory_mismatch_refused")
            contradictions.append(f"session_question_superset:{sid_s}")
            s_mismatch = True
        if subset_sq and (_norm_key(srec["status"]) == "complete" or sid_s in leaf_sids):
            reasons.append("session_question_inventory_mismatch")
            if _norm_key(srec["status"]) == "complete":
                refusals.append("session_question_inventory_mismatch_refused")
                contradictions.append(f"session_question_subset:{sid_s}")
            else:
                caveats.append(f"session_question_subset:{sid_s}")
            s_mismatch = True
        if s_mismatch:
            for sa in sess_audits:
                if sa["session_id"] == sid_s and sa["status"] == "valid":
                    sa["status"] = "blocked_question_mismatch"

    # 5. Question classes inventory.
    raw_cls = [] if question_classes is None else list(question_classes)
    if question_classes is None:
        missing_inv_count += 1
        reasons.append("missing_question_classes")

    cls_map: dict[str, dict[str, Any]] = {}
    cls_seen_names: set[str] = set()
    cls_audits: list[dict[str, Any]] = []
    for crec, c_unsealed, c_forged in sorted((_validate_class(x, i) for i, x in enumerate(raw_cls)), key=lambda x: x[0]["class_entry_id"]):
        cid = crec["class_entry_id"]
        c_status = "accounted_valid"
        if c_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_class_record")
        if c_forged:
            refusals.append("forged_class_seal_refused")
            contradictions.append(f"forged_class_seal:{cid}")
            c_status = "blocked_forged"
        if not _check_session_owner(crec["session_id"], f"class:{cid}"):
            c_status = "blocked_cross_session"
        _check_freshness(crec["recorded_at_utc"], f"class.{cid}.recorded_at_utc")
        _scan_text(crec["rationale_text"], f"class_rationale:{cid}")
        if cid in cls_map:
            duplicate_count += 1
            refusals.append("duplicate_class_refused")
            contradictions.append(f"duplicate_class:{cid}")
            continue
        qcls = _norm_key(crec["question_class"])
        if qcls not in QUESTION_CLASS_SET:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_question_class_refused")
            contradictions.append(f"invalid_class_entry:{cid}")
            c_status = "blocked_invalid_class"
        elif qcls in cls_seen_names:
            duplicate_count += 1
            refusals.append("duplicate_class_refused")
            contradictions.append(f"duplicate_class_name:{cid}:{qcls}")
            continue
        else:
            cls_seen_names.add(qcls)
        c_pol = analyze_closed_polarity(crec["rationale_text"], role="generic", strict_affirmed=True)
        if c_pol.polarity == "degenerate":
            refusals.append("degenerate_class_rationale_refused")
            contradictions.append(f"degenerate_class_rationale:{cid}")
            c_status = "blocked_degenerate"
        elif c_pol.polarity == "negated":
            refusals.append("negated_class_rationale_refused")
            contradictions.append(f"negated_class_rationale:{cid}")
            c_status = "blocked_negated"
        elif c_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_class_polarity")
            caveats.append(f"class_polarity:{cid}:{c_pol.shape}")
            if c_status == "accounted_valid":
                c_status = "unknown_polarity"
        # Reconcile class entry question_ids against actual questions of that class.
        for qid_ref in crec["question_ids"]:
            if qid_ref not in q_map:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_question_refused")
                contradictions.append(f"class_unknown_question:{cid}:{qid_ref}")
                c_status = "blocked_unknown_question"
            elif _norm_key(q_map[qid_ref]["question_class"]) != qcls:
                refusals.append("class_question_mismatch_refused")
                contradictions.append(f"class_question_wrong_class:{cid}:{qid_ref}")
                c_status = "blocked_mismatch"
        if not crec["accounted"] or not crec["question_ids"]:
            reasons.append("unaccounted_question_class_gap")
            if c_status == "accounted_valid":
                c_status = "unaccounted"
        if not crec["expected_present"] or (exp_cls and qcls not in exp_cls):
            ghost_count += 1
            reasons.append("ghost_class_unresolved")
            caveats.append(f"ghost_class:{cid}")
        cls_map[cid] = crec
        cls_audits.append(
            {
                "class_entry_id": cid,
                "question_class": qcls,
                "accounted": crec["accounted"],
                "question_count": len(crec["question_ids"]),
                "status": c_status,
                "absence_claimable": False,
            }
        )

    present_valid_classes = {
        _norm_key(c["question_class"])
        for c in cls_map.values()
        if c["accounted"] and c["question_ids"] and any(
            q in valid_q_ids and _norm_key(q_map[q]["question_class"]) == _norm_key(c["question_class"])
            for q in c["question_ids"]
        )
    }
    missing_question_classes = sorted(QUESTION_CLASS_SET - present_valid_classes)
    if missing_question_classes:
        reasons.append("missing_required_question_class_gap")
    if exp_cls and cls_seen_names != exp_cls:
        reasons.append("class_inventory_mismatch")

    # 6. Gaps.
    raw_gap = [] if gaps is None else list(gaps)
    if gaps is None:
        missing_inv_count += 1
        reasons.append("missing_gaps")
    elif len(raw_gap) > eff_policy["max_gaps"]:
        raise CompetencySessionFailure("bound_error", f"gaps exceeds max_gaps={eff_policy['max_gaps']}")

    gap_map: dict[str, dict[str, Any]] = {}
    gap_audits: list[dict[str, Any]] = []
    valid_gap_ids: set[str] = set()
    for grec, g_unsealed, g_forged in sorted((_validate_gap(x, i) for i, x in enumerate(raw_gap)), key=lambda x: x[0]["gap_id"]):
        gid = grec["gap_id"]
        g_status = "recorded_open_gap"
        if g_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_gap_record")
        if g_forged:
            refusals.append("forged_gap_seal_refused")
            contradictions.append(f"forged_gap_seal:{gid}")
            g_status = "blocked_forged"
        if not _check_session_owner(grec["session_id"], f"gap:{gid}"):
            g_status = "blocked_cross_session"
        _check_freshness(grec["recorded_at_utc"], f"gap.{gid}.recorded_at_utc")
        _scan_text(grec["reason_text"], f"gap_reason:{gid}")
        if gid in gap_map:
            duplicate_count += 1
            refusals.append("duplicate_gap_refused")
            contradictions.append(f"duplicate_gap:{gid}")
            continue
        if _norm_key(grec["gap_kind"]) not in GAP_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_gap_kind_refused")
            contradictions.append(f"invalid_gap_kind:{gid}")
            g_status = "blocked_invalid_kind"
        if grec["question_id"] not in q_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_question_refused")
            contradictions.append(f"gap_unknown_question:{gid}")
            g_status = "blocked_unknown_question"
        g_pol = analyze_closed_polarity(grec["reason_text"], role="generic")
        if g_pol.polarity == "degenerate":
            refusals.append("degenerate_gap_refused")
            contradictions.append(f"degenerate_gap_reason:{gid}")
            g_status = "blocked_degenerate"
        elif g_pol.polarity == "negated":
            refusals.append("negated_gap_refused")
            contradictions.append(f"negated_gap_reason:{gid}")
            g_status = "blocked_negated"
        elif g_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_gap_polarity")
            caveats.append(f"gap_polarity:{gid}:{g_pol.shape}")
            if g_status == "recorded_open_gap":
                g_status = "unknown_polarity"
        if not grec["expected_present"] or (exp_gap and gid not in exp_gap):
            ghost_count += 1
            reasons.append("ghost_gap_unresolved")
            caveats.append(f"ghost_gap:{gid}")
        if g_status == "recorded_open_gap":
            valid_gap_ids.add(gid)
        gap_map[gid] = grec
        gap_audits.append(
            {
                "gap_id": gid,
                "question_id": grec["question_id"],
                "gap_kind": _norm_key(grec["gap_kind"]),
                "polarity": g_pol.polarity,
                "status": g_status,
                "absence_claimable": False,
            }
        )

    if exp_gap and set(gap_map.keys()) != exp_gap:
        reasons.append("gap_inventory_mismatch")

    # 7. Unknown/unanswered ledger.
    raw_unk = [] if unknown_questions is None else list(unknown_questions)
    if unknown_questions is None:
        missing_inv_count += 1
        reasons.append("missing_unknown_questions")
    elif len(raw_unk) > eff_policy["max_unknowns"]:
        raise CompetencySessionFailure("bound_error", f"unknown_questions exceeds max_unknowns={eff_policy['max_unknowns']}")

    unk_map: dict[str, dict[str, Any]] = {}
    unk_audits: list[dict[str, Any]] = []
    unk_q_ids: set[str] = set()
    for urec, u_unsealed, u_forged in sorted((_validate_unknown(x, i) for i, x in enumerate(raw_unk)), key=lambda x: x[0]["unknown_id"]):
        uid = urec["unknown_id"]
        u_status = "recorded_unknown"
        if u_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_unknown_record")
        if u_forged:
            refusals.append("forged_unknown_seal_refused")
            contradictions.append(f"forged_unknown_seal:{uid}")
            u_status = "blocked_forged"
        if not _check_session_owner(urec["session_id"], f"unknown:{uid}"):
            u_status = "blocked_cross_session"
        _check_freshness(urec["recorded_at_utc"], f"unknown.{uid}.recorded_at_utc")
        _scan_text(urec["reason_text"], f"unknown_reason:{uid}")
        if uid in unk_map:
            duplicate_count += 1
            refusals.append("duplicate_unknown_refused")
            contradictions.append(f"duplicate_unknown:{uid}")
            continue
        if _norm_key(urec["status"]) not in UNKNOWN_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_unknown_status_refused")
            contradictions.append(f"invalid_unknown_status:{uid}")
            u_status = "blocked_invalid_status"
        if urec["question_id"] not in q_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_question_refused")
            contradictions.append(f"unknown_ref_missing_question:{uid}")
            u_status = "blocked_unknown_question"
        else:
            unk_q_ids.add(urec["question_id"])
        u_pol = analyze_closed_polarity(urec["reason_text"], role="generic")
        if u_pol.polarity == "degenerate":
            refusals.append("degenerate_unknown_reason_refused")
            contradictions.append(f"degenerate_unknown_reason:{uid}")
            u_status = "blocked_degenerate"
        elif u_pol.polarity == "negated":
            refusals.append("negated_unknown_reason_refused")
            contradictions.append(f"negated_unknown_reason:{uid}")
            u_status = "blocked_negated"
        elif u_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_unknown_polarity")
            caveats.append(f"unknown_polarity:{uid}:{u_pol.shape}")
            if u_status == "recorded_unknown":
                u_status = "unknown_polarity"
        if not urec["expected_present"] or (exp_unk and uid not in exp_unk):
            ghost_count += 1
            reasons.append("ghost_unknown_unresolved")
            caveats.append(f"ghost_unknown:{uid}")
        unk_map[uid] = urec
        unk_audits.append(
            {
                "unknown_id": uid,
                "question_id": urec["question_id"],
                "declared_status": _norm_key(urec["status"]),
                "polarity": u_pol.polarity,
                "status": u_status,
                "absence_claimable": False,
            }
        )

    if exp_unk and set(unk_map.keys()) != exp_unk:
        reasons.append("unknown_inventory_mismatch")

    # 8. Answers.
    raw_ans = [] if answers is None else list(answers)
    if answers is None:
        missing_inv_count += 1
        reasons.append("missing_answers")
    elif len(raw_ans) > eff_policy["max_answers"]:
        raise CompetencySessionFailure("bound_error", f"answers exceeds max_answers={eff_policy['max_answers']}")

    ans_map: dict[str, dict[str, Any]] = {}
    ans_q_seen: dict[str, str] = {}
    ans_audits: list[dict[str, Any]] = []
    covered_q_ids: set[str] = set()
    gap_bound_q_ids: set[str] = set()
    for arec, a_unsealed, a_forged in sorted((_validate_answer(x, i) for i, x in enumerate(raw_ans)), key=lambda x: x[0]["answer_id"]):
        aid = arec["answer_id"]
        a_status = "answered_bound"
        if a_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_answer_record")
        if a_forged:
            refusals.append("forged_answer_seal_refused")
            contradictions.append(f"forged_answer_seal:{aid}")
            a_status = "blocked_forged"
        if not _check_session_owner(arec["session_id"], f"answer:{aid}"):
            a_status = "blocked_cross_session"
        _check_freshness(arec["recorded_at_utc"], f"answer.{aid}.recorded_at_utc")
        _scan_text(arec["answer_text"], f"answer_text:{aid}")
        if aid in ans_map:
            duplicate_count += 1
            refusals.append("duplicate_answer_refused")
            contradictions.append(f"duplicate_answer:{aid}")
            continue
        qid_a = arec["question_id"]
        if qid_a in ans_q_seen:
            duplicate_count += 1
            refusals.append("duplicate_answer_refused")
            contradictions.append(f"duplicate_answer_for_question:{aid}:{ans_q_seen[qid_a]}")
            continue
        ans_q_seen[qid_a] = aid
        ast = _norm_key(arec["answer_status"])
        if ast not in ANSWER_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_answer_status_refused")
            contradictions.append(f"invalid_answer_status:{aid}")
            a_status = "blocked_invalid_status"
        qobj = q_map.get(qid_a)
        if qobj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_question_refused")
            contradictions.append(f"answer_unknown_question:{aid}")
            a_status = "blocked_unknown_question"
        else:
            a_dt = parse_iso_utc(arec["recorded_at_utc"], f"answer.{aid}.recorded_at_utc")
            q_dt = parse_iso_utc(qobj["recorded_at_utc"], f"question.{qid_a}.recorded_at_utc")
            if a_dt < q_dt:
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"answer_before_question:{aid}:{qid_a}")
                a_status = "blocked_timestamp_order"
        a_pol = analyze_closed_polarity(arec["answer_text"], role="generic", strict_affirmed=(ast == "answered"))
        if ast == "answered":
            if arec["answered_by_label_only"]:
                refusals.append("answer_by_label_refused")
                contradictions.append(f"answer_by_label:{aid}")
                a_status = "blocked_label_only"
            if arec["gap_id"] is not None:
                refusals.append("answer_gap_contradiction_refused")
                contradictions.append(f"answered_with_gap_id:{aid}")
                a_status = "blocked_contradiction"
            if not arec["bound_element_ids"]:
                refusals.append("unbound_answer_refused")
                contradictions.append(f"answer_missing_element_bindings:{aid}")
                a_status = "blocked_unbound"
            else:
                for eid_b in arec["bound_element_ids"]:
                    if eid_b not in valid_el_ids:
                        out_of_inventory_count += 1
                        refusals.append("out_of_inventory_element_ref_refused")
                        contradictions.append(f"answer_invalid_element:{aid}:{eid_b}")
                        a_status = "blocked_invalid_element"
                if qobj is not None and qobj["expected_element_ids"]:
                    if not set(qobj["expected_element_ids"]).issubset(set(arec["bound_element_ids"])):
                        refusals.append("answer_missing_expected_element_refused")
                        contradictions.append(f"answer_drops_expected_element:{aid}")
                        a_status = "blocked_missing_expected_element"
            if _is_degenerate_value(arec["answer_text"]) or a_pol.polarity == "degenerate":
                refusals.append("degenerate_answer_refused")
                contradictions.append(f"degenerate_answer:{aid}")
                a_status = "blocked_degenerate"
            elif a_pol.polarity == "negated":
                refusals.append("negated_answer_refused")
                contradictions.append(f"negated_answer:{aid}")
                a_status = "blocked_negated"
            elif a_pol.polarity == "ambiguous":
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_answer_polarity")
                caveats.append(f"answer_polarity:{aid}:{a_pol.shape}")
                if a_status == "answered_bound":
                    a_status = "unknown_polarity"
            if qobj is not None:
                if arec["subject_ref"] != qobj["subject_ref"] or arec["object_ref"] != qobj["object_ref"]:
                    refusals.append("role_swap_contradiction_refused")
                    contradictions.append(f"answer_role_mismatch:{aid}")
                    a_status = "blocked_role_swap"
                for eid_b in arec["bound_element_ids"]:
                    rel_el = el_map.get(eid_b)
                    if (
                        rel_el is not None
                        and _norm_key(rel_el["element_kind"]) == "relation"
                        and rel_el["domain_ref"] is not None
                        and rel_el["range_ref"] is not None
                        and rel_el["domain_ref"] != rel_el["range_ref"]
                    ):
                        if arec["subject_ref"] != rel_el["domain_ref"] or arec["object_ref"] != rel_el["range_ref"]:
                            refusals.append("relation_direction_mismatch_refused")
                            contradictions.append(f"answer_relation_direction_mismatch:{aid}:{eid_b}")
                            a_status = "blocked_direction_mismatch"
                if _norm_key(qobj["question_class"]) == "temporal":
                    if _norm_key(arec["temporal_order"]) != _norm_key(qobj["temporal_order"]) or _norm_key(arec["temporal_order"]) == "none":
                        refusals.append("temporal_order_contradiction_refused")
                        contradictions.append(f"answer_temporal_mismatch:{aid}")
                        a_status = "blocked_temporal_mismatch"
                if _norm_key(qobj["question_class"]) == "authorization":
                    if _norm_key(arec["authorization_state"]) != _norm_key(qobj["expected_auth_state"]) or _norm_key(arec["authorization_state"]) not in ("authorized", "unauthorized"):
                        refusals.append("authorization_contradiction_refused")
                        contradictions.append(f"answer_auth_mismatch:{aid}")
                        a_status = "blocked_auth_mismatch"
            if qid_a in unk_q_ids:
                refusals.append("answer_unknown_contradiction_refused")
                contradictions.append(f"answered_also_unknown:{aid}:{qid_a}")
                a_status = "blocked_contradiction"
        elif ast == "gap":
            if arec["bound_element_ids"]:
                refusals.append("answer_gap_contradiction_refused")
                contradictions.append(f"gap_with_bound_elements:{aid}")
                a_status = "blocked_contradiction"
            if arec["gap_id"] is None or arec["gap_id"] not in valid_gap_ids or gap_map[arec["gap_id"]]["question_id"] != qid_a:
                refusals.append("unbound_gap_reference_refused")
                contradictions.append(f"answer_invalid_gap_ref:{aid}")
                a_status = "blocked_invalid_gap"
            else:
                a_status = "explicit_gap"
                gap_bound_q_ids.add(qid_a)
        else:
            a_status = ast
            unk_q_ids.add(qid_a)
            reasons.append("unanswered_question_gap")

        if not arec["expected_present"] or (exp_ans and aid not in exp_ans):
            ghost_count += 1
            reasons.append("ghost_answer_unresolved")
            caveats.append(f"ghost_answer:{aid}")
        if a_status == "answered_bound" and qid_a in valid_q_ids:
            covered_q_ids.add(qid_a)
        ans_map[aid] = arec
        ans_audits.append(
            {
                "answer_id": aid,
                "question_id": qid_a,
                "answer_status": ast,
                "bound_element_count": len(arec["bound_element_ids"]),
                "answered_by_label_only": arec["answered_by_label_only"],
                "polarity": a_pol.polarity,
                "status": a_status,
                "absence_claimable": False,
            }
        )

    if exp_ans and set(ans_map.keys()) != exp_ans:
        reasons.append("answer_inventory_mismatch")
        if (exp_ans - set(ans_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_answers")

    # 9. Budgets.
    raw_bud = [] if budgets is None else list(budgets)
    if budgets is None:
        missing_inv_count += 1
        reasons.append("missing_budgets")
    elif len(raw_bud) > eff_policy["max_budgets"]:
        raise CompetencySessionFailure("bound_error", f"budgets exceeds max_budgets={eff_policy['max_budgets']}")

    bud_map: dict[str, dict[str, Any]] = {}
    bud_audits: list[dict[str, Any]] = []
    budget_exhausted = False
    active_max_budget = 0
    active_consumed = len(q_map)
    active_remaining = 0
    for brec, b_unsealed, b_forged in sorted((_validate_budget(x, i) for i, x in enumerate(raw_bud)), key=lambda x: x[0]["budget_id"]):
        bid = brec["budget_id"]
        b_status = "valid_reconciled"
        if b_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_budget_record")
        if b_forged:
            refusals.append("forged_budget_seal_refused")
            contradictions.append(f"forged_budget_seal:{bid}")
            b_status = "blocked_forged"
        if not _check_session_owner(brec["session_id"], f"budget:{bid}"):
            b_status = "blocked_cross_session"
        _check_freshness(brec["recorded_at_utc"], f"budget.{bid}.recorded_at_utc")
        if bid in bud_map:
            duplicate_count += 1
            refusals.append("duplicate_budget_refused")
            contradictions.append(f"duplicate_budget:{bid}")
            continue
        if brec["max_questions"] > eff_policy["max_questions_budget_ceiling"]:
            refusals.append("budget_exceeds_policy_ceiling_refused")
            contradictions.append(f"budget_above_ceiling:{bid}")
            b_status = "blocked_ceiling"
        if brec["consumed_questions"] != len(q_map):
            refusals.append("budget_consumption_mismatch_refused")
            contradictions.append(f"budget_consumed_mismatch:{bid}:{brec['consumed_questions']}!={len(q_map)}")
            b_status = "blocked_mismatch"
        expected_rem = max(0, brec["max_questions"] - brec["consumed_questions"])
        if brec["remaining_questions"] != expected_rem:
            refusals.append("budget_remaining_mismatch_refused")
            contradictions.append(f"budget_remaining_mismatch:{bid}:{brec['remaining_questions']}!={expected_rem}")
            b_status = "blocked_mismatch"
        if brec["consumed_questions"] > brec["max_questions"]:
            refusals.append("budget_exceeded_refused")
            contradictions.append(f"budget_overrun:{bid}")
            b_status = "blocked_overrun"
            budget_exhausted = True
        elif brec["consumed_questions"] == brec["max_questions"]:
            budget_exhausted = True
            if not brec["exhausted"]:
                refusals.append("budget_exhausted_contradiction_refused")
                contradictions.append(f"budget_at_limit_not_exhausted:{bid}")
                b_status = "blocked_contradiction"
        elif brec["exhausted"]:
            refusals.append("budget_exhausted_contradiction_refused")
            contradictions.append(f"budget_below_limit_marked_exhausted:{bid}")
            b_status = "blocked_contradiction"
        if inv_rec is not None and inv_rec["expected_max_budget"] is not None:
            if brec["max_questions"] < inv_rec["expected_max_budget"]:
                refusals.append("budget_denominator_weakened_refused")
                contradictions.append(f"budget_below_inventory_expected:{bid}")
                b_status = "blocked_weakened"
        if not brec["expected_present"] or (exp_bud and bid not in exp_bud):
            ghost_count += 1
            reasons.append("ghost_budget_unresolved")
            caveats.append(f"ghost_budget:{bid}")
        active_max_budget = max(active_max_budget, brec["max_questions"])
        active_remaining = expected_rem
        bud_map[bid] = brec
        bud_audits.append(
            {
                "budget_id": bid,
                "max_questions": brec["max_questions"],
                "consumed_questions": brec["consumed_questions"],
                "remaining_questions": brec["remaining_questions"],
                "exhausted": brec["exhausted"],
                "status": b_status,
                "absence_claimable": False,
            }
        )

    if exp_bud and set(bud_map.keys()) != exp_bud:
        reasons.append("budget_inventory_mismatch")
    if not bud_map:
        reasons.append("missing_budget_record")

    # 10. Coverage denominator reconciliation.
    unanswered_q_ids = sorted(set(q_map.keys()) - covered_q_ids)
    total_q = len(q_map)
    covered_q = len(covered_q_ids)
    gap_q_count = len(gap_bound_q_ids)
    unknown_q_count = len(set(unanswered_q_ids) - gap_bound_q_ids)
    coverage_pct = (covered_q * 100 // total_q) if total_q > 0 else 0

    if inv_rec is not None:
        checks = (
            ("declared_question_count", len(q_map), "question_count_mismatch"),
            ("declared_class_count", len(cls_map), "class_count_mismatch"),
            ("declared_answer_count", len(ans_map), "answer_count_mismatch"),
            ("declared_element_count", len(el_map), "element_count_mismatch"),
            ("declared_gap_count", len(gap_map), "gap_count_mismatch"),
            ("declared_unknown_count", len(unk_map), "unknown_count_mismatch"),
            ("declared_budget_count", len(bud_map), "budget_count_mismatch"),
            ("declared_session_count", len(sess_map), "session_count_mismatch"),
        )
        for key, actual, tag in checks:
            if inv_rec[key] != actual:
                reasons.append(tag)
                if inv_rec[key] < actual or is_whole_claim:
                    refusals.append("denominator_mismatch_refused")
                    contradictions.append(f"{tag}:{inv_rec[key]}!={actual}")

    if total_q < eff_policy["min_questions"]:
        reasons.append("below_min_questions_floor")
    if len(valid_el_ids) < eff_policy["min_model_elements"]:
        reasons.append("below_min_model_elements_floor")

    all_gap_ids = sorted(set(gap_map.keys()))
    has_any_open_gap = bool(all_gap_ids or unanswered_q_ids or missing_question_classes or unk_q_ids)

    # Empty gap/unknown set honesty check.
    has_real_open_gap = bool(all_gap_ids or unanswered_q_ids or unk_q_ids or (total_q > 0 and missing_question_classes))
    unverified_no_gaps = False
    if eff_no_gaps or (_is_favourable_label(clean_decl_label) and not has_any_open_gap):
        if has_real_open_gap:
            refusals.append("false_no_gaps_claim_refused")
            contradictions.append("claimed_no_gaps_with_open_gaps")
        elif (
            inv_rec is None
            or missing_inv_count > 0
            or total_q == 0
            or not bud_map
            or missing_question_classes
            or any(r.endswith("_inventory_mismatch") or r.endswith("_count_mismatch") for r in reasons)
        ):
            unverified_no_gaps = True
            reasons.append("unknown_unverified_no_gaps")

    # Label-vs-shape contradiction + stale presented current.
    if stale_detected and _is_favourable_label(clean_decl_label):
        refusals.append("stale_audit_presented_current_refused")
        contradictions.append("stale_presented_current")
    if _is_favourable_label(clean_decl_label) and (has_any_open_gap or total_q == 0):
        refusals.append("favourable_label_contradicts_shape_refused")
        contradictions.append("declared_label_contradicts_session")

    # 11. Verdict strictly from shape.
    has_mismatch = any(r.endswith("_inventory_mismatch") or r.endswith("_count_mismatch") for r in reasons)
    if refusals:
        verdict = "blocked_cqs_violation"
    elif unverified_no_gaps:
        verdict = "unknown_unverified_no_gaps"
    elif total_q == 0:
        verdict = "unknown_empty_session"
        if "empty_questions" not in reasons:
            reasons.append("empty_questions")
    elif stale_detected:
        verdict = "unknown_stale_audit"
    elif (
        missing_inv_count > 0
        or not bud_map
        or "whole_scope_missing_reference_inventory" in reasons
        or "label_only_inventory_unverified" in reasons
        or unsealed_count > 0
    ):
        verdict = "unknown_incomplete"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif budget_exhausted and (has_any_open_gap or coverage_pct < eff_policy["min_coverage_pct"]):
        verdict = "cqs_partial_budget_exhausted"
    elif has_any_open_gap or has_mismatch or ghost_count > 0 or coverage_pct < eff_policy["min_coverage_pct"] or "below_min_questions_floor" in reasons:
        verdict = "cqs_partial"
    else:
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["competency_question_session"],
            {
                "inventory": inventory,
                "sessions": sessions,
                "model_elements": model_elements,
                "questions": questions,
                "answers": answers,
            },
            inventory=inventory if isinstance(inventory, Mapping) else None,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_findings = _rbg_guard_complete(
            surface="competency_question_session",
            candidate_verdict="cqs_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["competency_question_session"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_cqs_violation",
        )
        for _rf in _rbg_findings:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    coverage_denominator = {
        "total_questions": total_q,
        "covered_questions": covered_q,
        "gap_questions": gap_q_count,
        "unknown_questions": unknown_q_count,
        "unanswered_questions": len(unanswered_q_ids),
        "coverage_pct": coverage_pct,
        "required_class_count": len(REQUIRED_QUESTION_CLASSES),
        "accounted_class_count": len(REQUIRED_QUESTION_CLASSES) - len(missing_question_classes),
    }
    budget_summary = {
        "max_questions": active_max_budget,
        "consumed_questions": active_consumed,
        "remaining_questions": active_remaining,
        "exhausted": budget_exhausted,
    }
    denominator = {
        "session_count": len(sess_map),
        "question_count": len(q_map),
        "class_count": len(cls_map),
        "element_count": len(el_map),
        "answer_count": len(ans_map),
        "gap_count": len(gap_map),
        "unknown_count": len(unk_map),
        "budget_count": len(bud_map),
        "rule_count": len(eff_rule_ids),
        "duplicate_count": duplicate_count,
        "ghost_count": ghost_count,
        "out_of_inventory_count": out_of_inventory_count,
        "unsealed_count": unsealed_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "session_id": eff_sid or "session-unknown",
        "as_of_utc": eff_as_of_str,
        "verdict": verdict,
        "ontology_record_kind": eff_kind,
        "policy_hash": compute_policy_hash(eff_policy),
        "policy_defaulted": policy_defaulted,
        "declared_label": clean_decl_label,
        "declared_scope": clean_decl_scope,
        "no_gaps_claimed": eff_no_gaps,
        "budget_exhausted": budget_exhausted,
        "inventories_present": {
            "inventory": inv_rec is not None,
            "sessions": sessions is not None,
            "questions": questions is not None,
            "question_classes": question_classes is not None,
            "model_elements": model_elements is not None,
            "answers": answers is not None,
            "gaps": gaps is not None,
            "unknown_questions": unknown_questions is not None,
            "budgets": budgets is not None,
        },
        "session_audits": sess_audits,
        "question_audits": q_audits,
        "class_audits": cls_audits,
        "element_audits": el_audits,
        "answer_audits": ans_audits,
        "gap_audits": gap_audits,
        "unknown_audits": unk_audits,
        "budget_audits": bud_audits,
        "rule_ids": eff_rule_ids,
        "covered_question_ids": sorted(covered_q_ids),
        "unanswered_question_ids": unanswered_q_ids,
        "unknown_question_ids": sorted(unk_q_ids),
        "missing_question_classes": missing_question_classes,
        "gap_ids": all_gap_ids,
        "coverage_denominator": coverage_denominator,
        "budget_summary": budget_summary,
        "denominator": denominator,
        "reasons": sorted(set(reasons)),
        "refusals": sorted(set(refusals)),
        "contradictions": sorted(set(contradictions)),
        "caveats": sorted(set(caveats)),
        "redacted_fields": sorted(set(redacted_fields)),
        "secret_shape_hits": sorted(secret_hits),
        "offline_records_only": True,
        "live_probe_executed": False,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "limitations": list(DETECTOR_LIMITATIONS),
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


# ---------------------------------------------------------------------------
# Report verification, KG export, and surface projections
# ---------------------------------------------------------------------------


def verify_cqs_report(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal, per-item consistency, and complete-verdict cross-check; re-derive if source supplied."""
    rep = _require_mapping(report, "report")
    _reject_unknown_keys(rep, _ALLOWED_REPORT_KEYS, "report")
    if rep.get("schema") != EVALUATION_SCHEMA:
        raise CompetencySessionFailure("schema_error", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if rep.get("absence_claimable") is not False:
        raise CompetencySessionFailure("tamper_error", "absence_claimable must be strictly False")
    raw_seal = rep.get("evaluation_seal")
    if type(raw_seal) is not str or not raw_seal.startswith("cqsrp:"):
        raise CompetencySessionFailure("tamper_error", "missing or invalid evaluation_seal")
    if raw_seal != compute_evaluation_seal(rep):
        raise CompetencySessionFailure("tamper_error", "evaluation_seal mismatch (forged report)")

    # Item 0 #4: Refuse unredacted identifier/secret shapes on any report surface field.
    for fld in ("declared_label", "declared_scope"):
        fval = rep.get(fld)
        if isinstance(fval, str) and (scan_secret_shapes(fval) or _has_identifier_shape(fval)):
            raise CompetencySessionFailure("tamper_error", f"unredacted identifier or secret shape in report.{fld}")
    for ea in rep.get("element_audits") or []:
        if isinstance(ea, Mapping):
            lbl_val = ea.get("label")
            if isinstance(lbl_val, str) and (scan_secret_shapes(lbl_val) or _has_identifier_shape(lbl_val)):
                raise CompetencySessionFailure("tamper_error", "unredacted identifier or secret shape in element_audits.label")

    denom = _require_mapping(rep.get("denominator"), "report.denominator")
    cov = _require_mapping(rep.get("coverage_denominator"), "report.coverage_denominator")
    bsum = _require_mapping(rep.get("budget_summary"), "report.budget_summary")
    lists = {
        "session_count": rep.get("session_audits"),
        "question_count": rep.get("question_audits"),
        "class_count": rep.get("class_audits"),
        "element_count": rep.get("element_audits"),
        "answer_count": rep.get("answer_audits"),
        "gap_count": rep.get("gap_audits"),
        "unknown_count": rep.get("unknown_audits"),
        "budget_count": rep.get("budget_audits"),
    }
    if not all(isinstance(v, list) for v in lists.values()):
        raise CompetencySessionFailure("schema_error", "report audit arrays must be lists")
    for k, arr in lists.items():
        if denom.get(k) != len(arr):  # type: ignore[arg-type]
            raise CompetencySessionFailure("tamper_error", f"report denominator.{k} disagrees with per-item audit list")

    if rep.get("verdict") == "cqs_complete_verified":
        valid_per_item: dict[str, frozenset[str]] = {
            "session_audits": frozenset({"valid"}),
            "question_audits": frozenset({"valid"}),
            "class_audits": frozenset({"accounted_valid"}),
            "element_audits": frozenset({"valid_bound"}),
            "answer_audits": frozenset({"answered_bound"}),
            "gap_audits": frozenset({"recorded_open_gap"}),
            "unknown_audits": frozenset({"recorded_unknown"}),
            "budget_audits": frozenset({"valid_reconciled"}),
        }
        bad_item = False
        for lk, ok_states in valid_per_item.items():
            for item in rep.get(lk, []):  # type: ignore[union-attr]
                if not isinstance(item, Mapping) or item.get("status") not in ok_states:
                    bad_item = True
                    break
            if bad_item:
                break
        bad_reasons = [
            r for r in (rep.get("reasons") or [])
            if isinstance(r, str)
            and (
                r.endswith("_gap")
                or r.endswith("_mismatch")
                or r.startswith("missing_")
                or r.startswith("unsealed_")
                or r.startswith("ghost_")
                or r.startswith("ambiguous_")
                or r in ("stale_audit_record", "whole_scope_missing_reference_inventory", "label_only_inventory_unverified", "empty_questions", "unknown_unverified_no_gaps", "below_min_questions_floor", "below_min_model_elements_floor")
            )
        ]
        bad_denom = any(
            denom.get(dk, 0) != 0
            for dk in ("duplicate_count", "ghost_count", "out_of_inventory_count", "unsealed_count", "ambiguous_polarity_count")
        )
        if (
            rep.get("refusals")
            or rep.get("gap_ids")
            or rep.get("unanswered_question_ids")
            or rep.get("unknown_question_ids")
            or rep.get("missing_question_classes")
            or cov.get("total_questions", 0) <= 0
            or cov.get("covered_questions") != cov.get("total_questions")
            or bad_item
            or bad_reasons
            or bad_denom
        ):
            raise CompetencySessionFailure("tamper_error", "complete verdict contradicts per-item audit state")

    if verify_source is not None:
        src = _require_mapping(verify_source, "verify_source")
        rederived = evaluate_competency_question_session(**src)
        if (
            rederived["evaluation_seal"] != raw_seal
            or rederived["verdict"] != rep.get("verdict")
            or rederived["coverage_denominator"] != cov
            or rederived["denominator"] != denom
        ):
            raise CompetencySessionFailure("tamper_error", "supplied report disagrees with source-rederived evaluation")
        return {
            "report": rederived,
            "source_binding_verified": True,
            "export_verification": "source_rederived",
        }

    return {
        "report": dict(rep),
        "source_binding_verified": False,
        "export_verification": "seal_and_shape_only_not_source_rederived",
    }


def export_cqs_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export verified Onto #4 competency-question session verdicts and counts as KG triples."""
    chk = verify_cqs_report(report, verify_source=verify_source)
    rep = chk["report"]
    subj = f"cqs_session:{rep['session_id']}"
    cov = rep["coverage_denominator"]
    bsum = rep["budget_summary"]
    denom = rep["denominator"]
    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "cqs_verdict", "object": str(rep["verdict"])},
        {"subject": subj, "predicate": "cqs_total_questions", "object": str(cov["total_questions"])},
        {"subject": subj, "predicate": "cqs_covered_questions", "object": str(cov["covered_questions"])},
        {"subject": subj, "predicate": "cqs_unanswered_questions", "object": str(cov["unanswered_questions"])},
        {"subject": subj, "predicate": "cqs_coverage_pct", "object": str(cov["coverage_pct"])},
        {"subject": subj, "predicate": "cqs_accounted_class_count", "object": str(cov["accounted_class_count"])},
        {"subject": subj, "predicate": "cqs_budget_max", "object": str(bsum["max_questions"])},
        {"subject": subj, "predicate": "cqs_budget_consumed", "object": str(bsum["consumed_questions"])},
        {"subject": subj, "predicate": "cqs_budget_remaining", "object": str(bsum["remaining_questions"])},
        {"subject": subj, "predicate": "cqs_budget_exhausted", "object": "true" if bsum["exhausted"] else "false"},
        {"subject": subj, "predicate": "cqs_gap_count", "object": str(denom["gap_count"])},
        {"subject": subj, "predicate": "cqs_unknown_count", "object": str(denom["unknown_count"])},
        {"subject": subj, "predicate": "cqs_export_verification", "object": chk["export_verification"]},
        {"subject": subj, "predicate": "cqs_source_binding_verified", "object": "true" if chk["source_binding_verified"] else "false"},
        {"subject": subj, "predicate": "cqs_policy_hash", "object": str(rep["policy_hash"])},
        {"subject": subj, "predicate": "cqs_absence_claimable", "object": "false"},
    ]
    for mc in rep["missing_question_classes"]:
        triples.append({"subject": subj, "predicate": "cqs_missing_class", "object": mc})
    for gid in rep["gap_ids"]:
        triples.append({"subject": subj, "predicate": "cqs_gap", "object": gid})
    for r in rep["refusals"]:
        triples.append({"subject": subj, "predicate": "cqs_refusal", "object": r})
    return {
        "schema": "compose_core.cqs_kg_triples/1",
        "session_id": rep["session_id"],
        "verdict": rep["verdict"],
        "export_verification": chk["export_verification"],
        "source_binding_verified": chk["source_binding_verified"],
        "triple_count": len(triples),
        "triples": triples,
        "absence_claimable": False,
    }


def _base_projection(chk: Mapping[str, Any], surface: str) -> dict[str, Any]:
    rep = chk["report"]
    src_ok = bool(chk["source_binding_verified"])
    return {
        "surface": surface,
        "session_id": rep["session_id"],
        "verdict": rep["verdict"],
        "coverage_denominator": dict(rep["coverage_denominator"]),
        "budget_exhausted": bool(rep["budget_exhausted"]),
        "source_binding_verified": src_ok,
        "export_verification": chk["export_verification"],
        "unverifiable_no_source_records": not src_ok,
        "evaluation_seal": rep["evaluation_seal"],
        "absence_claimable": False,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_cqs_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "portal_hub")
    base["session_complete_verified"] = bool(chk["source_binding_verified"] and rep["verdict"] == "cqs_complete_verified")
    base["gap_count"] = rep["denominator"]["gap_count"]
    base["missing_class_count"] = len(rep["missing_question_classes"])
    return base


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_cqs_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "model_gateway")
    base["must_surface_gap_notice"] = bool(rep["gap_ids"] or rep["unanswered_question_ids"])
    base["must_surface_budget_exhausted"] = bool(rep["budget_exhausted"])
    base["must_quarantine_unverified"] = bool(
        not chk["source_binding_verified"]
        or rep["verdict"] in (
            "blocked_cqs_violation",
            "unknown_incomplete",
            "unknown_unverified_no_gaps",
            "unknown_empty_session",
            "unknown_stale_audit",
            "unknown_polarity",
        )
    )
    return base


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_cqs_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "policy_compile")
    base["policy_hash"] = rep["policy_hash"]
    base["policy_defaulted"] = rep["policy_defaulted"]
    base["refusal_count"] = len(rep["refusals"])
    base["missing_class_count"] = len(rep["missing_question_classes"])
    base["secret_shape_hit_count"] = len(rep["secret_shape_hits"])
    return base
