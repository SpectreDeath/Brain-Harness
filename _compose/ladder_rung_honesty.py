"""Pure-stdlib offline evaluator for Onto #3: Ladder rung honesty (glossary to guardrail).

Core invariants:
- Actual ladder rung is strictly derived from record shape, never from claimed label:
  * ``none`` (0): zero valid terms.
  * ``glossary`` (1): valid classified non-degenerate terms (with optional synonym groups).
  * ``taxonomy`` (2): ``glossary`` complete + valid typed ``broader``/``narrower``
    relations (non-ghost endpoints, acyclic, no self-loop or direction contradiction).
  * ``ontology`` (3): ``taxonomy`` complete + valid typed properties + valid
    affirmed constraints (ontologies are data; rules are edges).
  * ``kg`` (4): ``ontology`` complete + valid class-bound instances + every instance
    bound to valid affirmed provenance records.
  * ``guardrail`` (5): ``kg`` complete + valid guardrail checks where every claimed
    check is actually ``enforced=True`` with affirmed non-degenerate evidence
    (never ``declared_only`` or negated).
- Rules-only definitions (``ontology_record_kind == "rules_only"`` or zero terms with
  non-empty ``rule_ids``) are malformed and refused, never a complete ontology.
- Promotion between rungs requires complete denominators (every term classified,
  every relation typed, every property typed, every instance provenance-bound,
  every claimed check enforced); gaps yield ``ladder_rung_partial``.
- Demotion: removing constraints or instances lowers ``actual_rung`` automatically.
  A stale higher ``claimed_rung`` is refused (``stale_higher_rung_label_refused``).
  Lowering ``claimed_rung`` below ``actual_rung`` or below ``reference_inventory``
  to dodge gaps is refused (``rung_downgrade_weakening_refused`` /
  ``claimed_rung_hides_higher_shape_refused``).
- All 8 declared inventories (``terms``, ``synonyms``, ``taxonomy_relations``,
  ``typed_properties``, ``constraints``, ``instances``, ``provenance_records``,
  ``guardrail_checks``) reconcile against derived deduplicated denominators;
  duplicate/ghost padding never manufactures rung coverage; whole-scope claims
  require ``reference_inventory``.
- Empty gap set on a claimed complete rung (``no_gaps_claimed=True`` or favourable
  label) yields ``unknown_unverified_no_gaps`` unless all 8 inventories reconcile.
- Delegates closed-set polarity to ``_compose.polarity_guard``, secret-shape scanning
  to ``_compose.secret_shape_guard``, and whole-scope synonyms to ``_compose.scope_tokens``.
- Unkeyed SHA-256 seals (``lrh*:``) provide tamper-evidence over recorded inputs,
  not cryptographic attestation. ``absence_claimable`` is strictly ``False`` on every
  verdict, record, audit, projection, and KG triple.

Concept mined from Onto-Explorer/Onto20Q (``onto-mining-2026-12-29.md`` #3);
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

POLICY_SCHEMA = "compose_core.ladder_rung_policy/1"
INVENTORY_SCHEMA = "compose_core.ladder_rung_inventory/1"
TERM_SCHEMA = "compose_core.ladder_rung_term/1"
SYNONYM_SCHEMA = "compose_core.ladder_rung_synonym/1"
RELATION_SCHEMA = "compose_core.ladder_rung_taxonomy_relation/1"
PROPERTY_SCHEMA = "compose_core.ladder_rung_typed_property/1"
CONSTRAINT_SCHEMA = "compose_core.ladder_rung_constraint/1"
INSTANCE_SCHEMA = "compose_core.ladder_rung_instance/1"
PROVENANCE_SCHEMA = "compose_core.ladder_rung_provenance/1"
CHECK_SCHEMA = "compose_core.ladder_rung_guardrail_check/1"
EVALUATION_SCHEMA = "compose_core.ladder_rung_report/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_ontology_reasoner_engine",
    "live_shacl_sparql_validator",
    "live_kg_store_connector",
    "live_guardrail_runtime_enforcer",
)

RUNG_ORDER: tuple[str, ...] = ("none", "glossary", "taxonomy", "ontology", "kg", "guardrail")
RUNG_RANKS: dict[str, int] = {name: idx for idx, name in enumerate(RUNG_ORDER)}
CLAIMABLE_RUNGS: frozenset[str] = frozenset(RUNG_ORDER[1:])

ONTOLOGY_RECORD_KINDS: frozenset[str] = frozenset({"vocabulary_data", "ontology_data", "kg_data", "rules_only"})
TERM_CLASSES: frozenset[str] = frozenset({"class", "concept", "term"})
TERM_CLASSIFICATIONS: frozenset[str] = frozenset({"classified", "unclassified", "unknown"})
RELATION_TYPES: frozenset[str] = frozenset({"broader", "narrower"})
ENFORCEMENT_STATUSES: frozenset[str] = frozenset({"enforced", "declared_only", "disabled", "unknown"})
CONSTRAINT_KINDS: frozenset[str] = frozenset(
    {"cardinality", "domain_range", "uniqueness", "value_range", "ordering", "immutability", "non_empty", "custom_data_constraint"}
)
CHECK_KINDS: frozenset[str] = frozenset(
    {"schema_door", "shacl_ledger", "sparql_ledger", "swrl_ledger", "invariant_check", "provenance_check"}
)
VALUE_TYPES: frozenset[str] = frozenset(
    {"str", "int", "float", "bool", "datetime", "iri", "entity_ref", "enum", "list", "object"}
)

_MAX_COUNT_CEILING = 10000
_MAX_AGE_SECONDS_CEILING = 31536000
_MIN_AGE_SECONDS_FLOOR = 60
_MAX_JSON_DEPTH = 24
_REDACTED_LABEL = "[redacted]"

_CLEAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-:]{0,127}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_IDENTIFIER_RE = re.compile(
    r"(?:\b(?:user|acct|account|cust|customer|client|patient|person|emp|employee)[_\-\s][A-Za-z0-9]{2,}\b"
    r"|\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b)",
    re.IGNORECASE,
)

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
_MAX_RUNG_FOR_RECORD_KIND: dict[str, int] = {
    "vocabulary_data": RUNG_RANKS["taxonomy"],
    "ontology_data": RUNG_RANKS["ontology"],
    "kg_data": RUNG_RANKS["guardrail"],
}
_DEGENERATE_DIGEST_PATTERNS: tuple[str, ...] = ("0" * 64, "f" * 64)
_DEGENERATE_DIGEST_REPEATS: tuple[str, ...] = ("0000", "ffff", "deadbeef", "cafebabe", "12345678", "0123456789abcdef")
_GENERIC_ID_PREFIX_TOKENS: frozenset[str] = frozenset({"term", "cls", "class", "concept", "node", "id", "prop", "rel", "con", "inst", "chk", "syn", "prv"})
_ONTOLOGY_DEF_HEADWORDS: frozenset[str] = frozenset(
    {
        "entity", "individual", "human", "actor", "agent", "person", "event", "concept", "object",
        "item", "resource", "process", "record", "records", "domain", "bounded", "represented",
        "capable", "performing", "action", "actions", "class", "category", "collection", "structure",
        "artifact", "system", "document", "role", "state", "attribute", "relation", "property",
        "organization", "group", "place", "location", "time", "date", "period", "quantity",
        "measure", "unit", "identifier", "code", "label", "term", "value", "entry", "member",
        "participant", "subject", "source", "dataset", "component", "service", "policy", "rule",
        "constraint", "provenance", "activity", "occurrence", "status", "type", "model",
    }
)
_HEDGE_PUNCT_RE = re.compile(r"[?~±]")
_IRI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_BAD_IRI_CHAR_RE = re.compile(r"[\s\\<>\"{}|^`%@]|\x7f|[\x00-\x1f]")

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "completed",
        "complete_verified",
        "ladder_rung_complete",
        "ladder_rung_complete_verified",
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
        "no_conflicts",
        "noconflicts",
        "guardrail_ready",
        "guardrailready",
        "full_guardrail",
        "fullguardrail",
        "at_rung",
        "atrung",
        "current",
        "approved",
    }
)

_EVIDENCE_BY_LABEL_SET: frozenset[str] = frozenset(
    {"none", "skip", "skipped", "todo", "tbd", "n/a", "na", "declared_done", "done", "ok", "pass", "no_gaps", "no_conflicts"}
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_classified_terms": True,
    "require_typed_relations": True,
    "require_typed_properties": True,
    "require_instance_provenance": True,
    "require_enforced_guardrails": True,
    "allow_rules_only_ontology": False,
    "allow_declared_only_guardrail": False,
    "allow_untyped_relation_promotion": False,
    "allow_stale_rung_label": False,
    "min_terms_for_glossary": 1,
    "min_relations_for_taxonomy": 1,
    "min_properties_for_ontology": 1,
    "min_constraints_for_ontology": 1,
    "min_instances_for_kg": 1,
    "min_checks_for_guardrail": 1,
    "max_terms": 500,
    "max_synonyms": 1000,
    "max_relations": 1000,
    "max_properties": 500,
    "max_constraints": 500,
    "max_instances": 1000,
    "max_provenance_records": 1000,
    "max_guardrail_checks": 500,
    "max_age_seconds": 86400,
}

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and fixtures only; live ontology reasoner engines, SHACL/SPARQL validators, KG store connectors, and guardrail runtime enforcers are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (lrh*:) provide tamper-evidence over recorded inputs, not cryptographic authentication or human identity attestation.",
    "Secret-shape scanning delegates to _compose.secret_shape_guard (pattern names only, never echoing raw secret values); closed-set polarity delegates to _compose.polarity_guard.",
    "Ontologies are data and rules are edges: rules-only records are malformed and refused, never treated as a complete ontology.",
    "Rung derivation checks declared structural shape and recorded enforcement/provenance flags; it does not execute live inference or verify external runtime enforcement.",
    "absence_claimable is strictly false on every verdict, record, audit, projection, and KG triple.",
)

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
_ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "expected_term_ids",
        "expected_synonym_ids",
        "expected_relation_ids",
        "expected_property_ids",
        "expected_constraint_ids",
        "expected_instance_ids",
        "expected_provenance_ids",
        "expected_check_ids",
        "declared_term_count",
        "declared_synonym_count",
        "declared_relation_count",
        "declared_property_count",
        "declared_constraint_count",
        "declared_instance_count",
        "declared_provenance_count",
        "declared_check_count",
        "expected_min_rung",
        "inventory_label",
        "inventory_seal",
    }
)
_ALLOWED_TERM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "term_id",
        "run_id",
        "iri",
        "label",
        "definition",
        "term_class",
        "classification",
        "synonym_group",
        "recorded_at_utc",
        "expected_present",
        "term_seal",
    }
)
_ALLOWED_SYNONYM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "synonym_id",
        "run_id",
        "term_id",
        "synonym_label",
        "synonym_group",
        "recorded_at_utc",
        "expected_present",
        "synonym_seal",
    }
)
_ALLOWED_RELATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "relation_id",
        "run_id",
        "relation_type",
        "subject_term_id",
        "object_term_id",
        "typed",
        "rationale_text",
        "recorded_at_utc",
        "expected_present",
        "relation_seal",
    }
)
_ALLOWED_PROPERTY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "property_id",
        "run_id",
        "name",
        "domain_term_id",
        "range_type",
        "value_type",
        "typed",
        "recorded_at_utc",
        "expected_present",
        "property_seal",
    }
)
_ALLOWED_CONSTRAINT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "constraint_id",
        "run_id",
        "target_id",
        "constraint_kind",
        "expression",
        "polarity_text",
        "recorded_at_utc",
        "expected_present",
        "constraint_seal",
    }
)
_ALLOWED_INSTANCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "instance_id",
        "run_id",
        "class_term_id",
        "label",
        "properties_map",
        "provenance_ids",
        "recorded_at_utc",
        "expected_present",
        "instance_seal",
    }
)
_ALLOWED_PROVENANCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "provenance_id",
        "run_id",
        "instance_id",
        "source_ref",
        "source_digest",
        "note_text",
        "recorded_at_utc",
        "expected_present",
        "provenance_seal",
    }
)
_ALLOWED_CHECK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "check_id",
        "run_id",
        "constraint_id",
        "check_kind",
        "enforced",
        "enforcement_status",
        "evidence_text",
        "recorded_at_utc",
        "expected_present",
        "check_seal",
    }
)
_ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "as_of_utc",
        "verdict",
        "actual_rung",
        "actual_rung_rank",
        "claimed_rung",
        "previous_rung",
        "demoted",
        "ontology_record_kind",
        "policy_hash",
        "policy_defaulted",
        "declared_label",
        "declared_scope",
        "no_gaps_claimed",
        "inventories_present",
        "rung_satisfaction",
        "term_audits",
        "synonym_audits",
        "relation_audits",
        "property_audits",
        "constraint_audits",
        "instance_audits",
        "provenance_audits",
        "check_audits",
        "rule_ids",
        "gap_ids",
        "unclassified_term_ids",
        "untyped_relation_ids",
        "untyped_property_ids",
        "invalid_constraint_ids",
        "unbound_instance_ids",
        "unenforced_check_ids",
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


class LadderRungFailure(ValueError):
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
        raise LadderRungFailure("bound_error", f"JSON nesting exceeds max depth {_MAX_JSON_DEPTH}")
    if isinstance(val, dict):
        for v in val.values():
            _check_json_depth(v, depth + 1)
    elif isinstance(val, list):
        for item in val:
            _check_json_depth(item, depth + 1)


def strict_loads(raw_text: str) -> Any:
    """Parse JSON strictly: reject duplicate keys, NaN/Infinity, and excessive depth."""
    if type(raw_text) is not str:
        raise LadderRungFailure("type_error", "JSON input must be a str")

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise LadderRungFailure("duplicate_key", f"duplicate JSON key {k!r}")
            out[k] = v
        return out

    def _no_const(token: str) -> Any:
        raise LadderRungFailure("type_error", f"non-finite JSON constant {token!r} forbidden")

    try:
        parsed = json.loads(raw_text, object_pairs_hook=_no_dups, parse_constant=_no_const)
    except LadderRungFailure:
        raise
    except json.JSONDecodeError as exc:
        raise LadderRungFailure("json_error", f"invalid JSON: {exc}") from exc
    _check_json_depth(parsed)
    return parsed


def _require_mapping(val: Any, field: str) -> dict[str, Any]:
    if not isinstance(val, Mapping):
        raise LadderRungFailure("type_error", f"{field} must be a mapping")
    out: dict[str, Any] = {}
    for k, v in val.items():
        if type(k) is not str:
            raise LadderRungFailure("type_error", f"{field} keys must be strict str")
        out[k] = v
    return out


def _reject_unknown_keys(m: Mapping[str, Any], allowed: frozenset[str], field: str) -> None:
    extra = sorted(set(m.keys()) - allowed)
    if extra:
        raise LadderRungFailure("unknown_key", f"{field} has unknown key(s): {extra}")


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise LadderRungFailure("type_error", f"{field} must be a strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int = _MAX_COUNT_CEILING) -> int:
    if type(val) is not int:
        raise LadderRungFailure("type_error", f"{field} must be a strict int (bool/float/str forbidden)")
    if val < lo or val > hi:
        raise LadderRungFailure("bound_error", f"{field} must be within [{lo}, {hi}]")
    return val


def _require_text(val: Any, field: str, *, max_len: int = 1024, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise LadderRungFailure("type_error", f"{field} must be a strict str")
    if "\x00" in val:
        raise LadderRungFailure("value_error", f"{field} contains NUL byte")
    if len(val) > max_len:
        raise LadderRungFailure("bound_error", f"{field} exceeds max length {max_len}")
    if not allow_empty and not val.strip():
        raise LadderRungFailure("value_error", f"{field} must be non-empty")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = 1024) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len)


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=128)
    if not _CLEAN_ID_RE.match(s):
        raise LadderRungFailure("value_error", f"{field} has invalid identifier shape: {s!r}")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_str_list(val: Any, field: str, *, max_items: int = 1000, max_len: int = 256) -> list[str]:
    if not isinstance(val, list):
        raise LadderRungFailure("type_error", f"{field} must be a list of strings")
    if len(val) > max_items:
        raise LadderRungFailure("bound_error", f"{field} exceeds max_items={max_items}")
    return [_require_text(item, f"{field}[{i}]", max_len=max_len) for i, item in enumerate(val)]


def _require_clean_id_list(val: Any, field: str, *, max_items: int = 1000) -> list[str]:
    items = _require_str_list(val, field, max_items=max_items, max_len=128)
    return [_require_clean_id(item, f"{field}[{i}]") for i, item in enumerate(items)]


def _require_scalar_map(val: Any, field: str) -> dict[str, Any]:
    m = _require_mapping(val, field)
    if len(m) > 128:
        raise LadderRungFailure("bound_error", f"{field} exceeds max 128 keys")
    out: dict[str, Any] = {}
    for k, v in sorted(m.items()):
        _require_text(k, f"{field}.{k}", max_len=128)
        if v is None or type(v) is bool or type(v) is int or type(v) is str:
            if type(v) is int and (v < -10**18 or v > 10**18):
                raise LadderRungFailure("bound_error", f"{field}.{k} integer out of bounds")
            if type(v) is str and len(v) > 512:
                raise LadderRungFailure("bound_error", f"{field}.{k} string exceeds max length")
            out[k] = v
        else:
            raise LadderRungFailure("type_error", f"{field}.{k} must be str, int, bool, or null")
    return out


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
    """Extract lowercase alphanumeric tokens, splitting camelCase and separators."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    s = _pg_normalize_surface(s)
    toks = re.findall(r"[a-z0-9]+", s)
    return frozenset(t for t in toks if len(t) >= 2 and not t.isdigit())


def _iri_local_name(raw_iri: str) -> str:
    norm = normalize_iri_or_term(raw_iri)
    if "#" in norm:
        return norm.rsplit("#", 1)[1]
    if "/" in norm:
        return norm.rsplit("/", 1)[1]
    if ":" in norm:
        return norm.rsplit(":", 1)[1]
    return norm


def _is_degenerate_sha256_digest(digest: str) -> bool:
    if not _SHA256_RE.match(digest):
        return True
    hex_part = digest.split(":", 1)[1]
    if hex_part in _DEGENERATE_DIGEST_PATTERNS:
        return True
    for pat in _DEGENERATE_DIGEST_REPEATS:
        if (pat * (64 // len(pat) + 1))[:64] == hex_part:
            return True
    return False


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
        raise LadderRungFailure("timestamp_error", f"{field} must be ISO-8601 UTC ending in 'Z'")
    try:
        return datetime.fromisoformat(s[:-1] + "+00:00").astimezone(timezone.utc)
    except ValueError as exc:
        raise LadderRungFailure("timestamp_error", f"{field} invalid timestamp: {exc}") from exc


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


def redact_identifiers(text: str | None) -> str | None:
    if text is None:
        return None
    if scan_secret_shapes(text) or _has_identifier_shape(text):
        return _REDACTED_LABEL
    return text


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
        raise LadderRungFailure("type_error", f"{seal_key} must be a strict str")
    return False, raw_seal != compute_fn(obj)


# ---------------------------------------------------------------------------
# Policy validation (strict types, unknown keys block, null != weak)
# ---------------------------------------------------------------------------


def _validate_policy_dict(pol: Mapping[str, Any], label: str) -> dict[str, Any]:
    _reject_unknown_keys(pol, _ALLOWED_POLICY_KEYS, label)
    if "schema" in pol and pol["schema"] != POLICY_SCHEMA:
        raise LadderRungFailure("schema_error", f"{label}.schema must be {POLICY_SCHEMA!r}")

    for req_true in (
        "require_classified_terms",
        "require_typed_relations",
        "require_typed_properties",
        "require_instance_provenance",
        "require_enforced_guardrails",
    ):
        val = pol.get(req_true)
        if val is None:
            raise LadderRungFailure("policy_error", f"{label}.{req_true} must be declared true (cannot be null)")
        if not _require_strict_bool(val, f"{label}.{req_true}"):
            raise LadderRungFailure("policy_error", f"{label}.{req_true} cannot be false")

    for req_false in (
        "allow_rules_only_ontology",
        "allow_declared_only_guardrail",
        "allow_untyped_relation_promotion",
        "allow_stale_rung_label",
    ):
        val = pol.get(req_false, False)
        if val is None:
            raise LadderRungFailure("policy_error", f"{label}.{req_false} cannot be null")
        if _require_strict_bool(val, f"{label}.{req_false}"):
            raise LadderRungFailure("policy_error", f"{label}.{req_false} cannot be true")

    floor_keys = (
        "min_terms_for_glossary",
        "min_relations_for_taxonomy",
        "min_properties_for_ontology",
        "min_constraints_for_ontology",
        "min_instances_for_kg",
        "min_checks_for_guardrail",
    )
    resolved_floors: dict[str, int] = {}
    for fk in floor_keys:
        if fk in pol and pol[fk] is None:
            raise LadderRungFailure("policy_error", f"{label}.{fk} cannot be null")
        resolved_floors[fk] = _require_strict_int(pol.get(fk, DEFAULT_POLICY[fk]), f"{label}.{fk}", lo=1, hi=_MAX_COUNT_CEILING)

    bound_keys = (
        "max_terms",
        "max_synonyms",
        "max_relations",
        "max_properties",
        "max_constraints",
        "max_instances",
        "max_provenance_records",
        "max_guardrail_checks",
    )
    resolved_bounds: dict[str, int] = {}
    for bk in bound_keys:
        if bk in pol and pol[bk] is None:
            raise LadderRungFailure("policy_error", f"{label}.{bk} cannot be null")
        resolved_bounds[bk] = _require_strict_int(pol.get(bk, DEFAULT_POLICY[bk]), f"{label}.{bk}", lo=1, hi=_MAX_COUNT_CEILING)

    if "max_age_seconds" in pol and pol["max_age_seconds"] is None:
        raise LadderRungFailure("policy_error", f"{label}.max_age_seconds cannot be null")
    max_age = _require_strict_int(
        pol.get("max_age_seconds", DEFAULT_POLICY["max_age_seconds"]),
        f"{label}.max_age_seconds",
        lo=_MIN_AGE_SECONDS_FLOOR,
        hi=_MAX_AGE_SECONDS_CEILING,
    )

    return {
        "schema": POLICY_SCHEMA,
        "require_classified_terms": True,
        "require_typed_relations": True,
        "require_typed_properties": True,
        "require_instance_provenance": True,
        "require_enforced_guardrails": True,
        "allow_rules_only_ontology": False,
        "allow_declared_only_guardrail": False,
        "allow_untyped_relation_promotion": False,
        "allow_stale_rung_label": False,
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
    return _seal("lrhpl", policy)


def compute_inventory_seal(record: Mapping[str, Any]) -> str:
    return _seal("lrhin", _strip_key(record, "inventory_seal"))


def compute_term_seal(record: Mapping[str, Any]) -> str:
    return _seal("lrhtm", _strip_key(record, "term_seal"))


def compute_synonym_seal(record: Mapping[str, Any]) -> str:
    return _seal("lrhsyn", _strip_key(record, "synonym_seal"))


def compute_relation_seal(record: Mapping[str, Any]) -> str:
    return _seal("lrhrel", _strip_key(record, "relation_seal"))


def compute_property_seal(record: Mapping[str, Any]) -> str:
    return _seal("lrhprp", _strip_key(record, "property_seal"))


def compute_constraint_seal(record: Mapping[str, Any]) -> str:
    return _seal("lrhcon", _strip_key(record, "constraint_seal"))


def compute_instance_seal(record: Mapping[str, Any]) -> str:
    return _seal("lrhins", _strip_key(record, "instance_seal"))


def compute_provenance_seal(record: Mapping[str, Any]) -> str:
    return _seal("lrhprv", _strip_key(record, "provenance_seal"))


def compute_check_seal(record: Mapping[str, Any]) -> str:
    return _seal("lrhchk", _strip_key(record, "check_seal"))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return _seal("lrhrp", _strip_key(report, "evaluation_seal"))


# ---------------------------------------------------------------------------
# Deterministic sealed record builders
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_term_ids: Sequence[str],
    expected_synonym_ids: Sequence[str] = (),
    expected_relation_ids: Sequence[str] = (),
    expected_property_ids: Sequence[str] = (),
    expected_constraint_ids: Sequence[str] = (),
    expected_instance_ids: Sequence[str] = (),
    expected_provenance_ids: Sequence[str] = (),
    expected_check_ids: Sequence[str] = (),
    declared_term_count: int | None = None,
    declared_synonym_count: int | None = None,
    declared_relation_count: int | None = None,
    declared_property_count: int | None = None,
    declared_constraint_count: int | None = None,
    declared_instance_count: int | None = None,
    declared_provenance_count: int | None = None,
    declared_check_count: int | None = None,
    expected_min_rung: str | None = None,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    t_ids = sorted(set(_require_clean_id_list(list(expected_term_ids), "expected_term_ids")))
    s_ids = sorted(set(_require_clean_id_list(list(expected_synonym_ids), "expected_synonym_ids")))
    r_ids = sorted(set(_require_clean_id_list(list(expected_relation_ids), "expected_relation_ids")))
    p_ids = sorted(set(_require_clean_id_list(list(expected_property_ids), "expected_property_ids")))
    c_ids = sorted(set(_require_clean_id_list(list(expected_constraint_ids), "expected_constraint_ids")))
    i_ids = sorted(set(_require_clean_id_list(list(expected_instance_ids), "expected_instance_ids")))
    pv_ids = sorted(set(_require_clean_id_list(list(expected_provenance_ids), "expected_provenance_ids")))
    ck_ids = sorted(set(_require_clean_id_list(list(expected_check_ids), "expected_check_ids")))
    if expected_min_rung is not None and _norm_key(expected_min_rung) not in CLAIMABLE_RUNGS:
        raise LadderRungFailure("value_error", f"invalid expected_min_rung: {expected_min_rung!r}")
    rec = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_term_ids": t_ids,
        "expected_synonym_ids": s_ids,
        "expected_relation_ids": r_ids,
        "expected_property_ids": p_ids,
        "expected_constraint_ids": c_ids,
        "expected_instance_ids": i_ids,
        "expected_provenance_ids": pv_ids,
        "expected_check_ids": ck_ids,
        "declared_term_count": len(t_ids) if declared_term_count is None else _require_strict_int(declared_term_count, "declared_term_count"),
        "declared_synonym_count": len(s_ids) if declared_synonym_count is None else _require_strict_int(declared_synonym_count, "declared_synonym_count"),
        "declared_relation_count": len(r_ids) if declared_relation_count is None else _require_strict_int(declared_relation_count, "declared_relation_count"),
        "declared_property_count": len(p_ids) if declared_property_count is None else _require_strict_int(declared_property_count, "declared_property_count"),
        "declared_constraint_count": len(c_ids) if declared_constraint_count is None else _require_strict_int(declared_constraint_count, "declared_constraint_count"),
        "declared_instance_count": len(i_ids) if declared_instance_count is None else _require_strict_int(declared_instance_count, "declared_instance_count"),
        "declared_provenance_count": len(pv_ids) if declared_provenance_count is None else _require_strict_int(declared_provenance_count, "declared_provenance_count"),
        "declared_check_count": len(ck_ids) if declared_check_count is None else _require_strict_int(declared_check_count, "declared_check_count"),
        "expected_min_rung": _norm_key(expected_min_rung) if expected_min_rung is not None else None,
        "inventory_label": _require_opt_text(inventory_label, "inventory_label", max_len=128),
    }
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_term_record(
    *,
    term_id: str,
    run_id: str,
    iri: str,
    label: str,
    definition: str,
    term_class: str = "class",
    classification: str = "classified",
    synonym_group: str | None = None,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": TERM_SCHEMA,
        "term_id": _require_clean_id(term_id, "term_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "iri": _require_text(iri, "iri", max_len=256),
        "label": _require_text(label, "label", max_len=256),
        "definition": _require_text(definition, "definition", max_len=2048),
        "term_class": _require_text(term_class, "term_class", max_len=32),
        "classification": _require_text(classification, "classification", max_len=32),
        "synonym_group": _require_opt_clean_id(synonym_group, "synonym_group"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["term_seal"] = compute_term_seal(rec)
    return rec


def build_synonym_record(
    *,
    synonym_id: str,
    run_id: str,
    term_id: str,
    synonym_label: str,
    synonym_group: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": SYNONYM_SCHEMA,
        "synonym_id": _require_clean_id(synonym_id, "synonym_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "term_id": _require_clean_id(term_id, "term_id"),
        "synonym_label": _require_text(synonym_label, "synonym_label", max_len=256),
        "synonym_group": _require_clean_id(synonym_group, "synonym_group"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["synonym_seal"] = compute_synonym_seal(rec)
    return rec


def build_relation_record(
    *,
    relation_id: str,
    run_id: str,
    relation_type: str,
    subject_term_id: str,
    object_term_id: str,
    typed: bool = True,
    rationale_text: str = "Taxonomy link confirmed typed and valid in declared hierarchy.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": RELATION_SCHEMA,
        "relation_id": _require_clean_id(relation_id, "relation_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "relation_type": _require_text(relation_type, "relation_type", max_len=32),
        "subject_term_id": _require_clean_id(subject_term_id, "subject_term_id"),
        "object_term_id": _require_clean_id(object_term_id, "object_term_id"),
        "typed": _require_strict_bool(typed, "typed"),
        "rationale_text": _require_text(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["relation_seal"] = compute_relation_seal(rec)
    return rec


def build_property_record(
    *,
    property_id: str,
    run_id: str,
    name: str,
    domain_term_id: str,
    range_type: str,
    value_type: str = "str",
    typed: bool = True,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": PROPERTY_SCHEMA,
        "property_id": _require_clean_id(property_id, "property_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "name": _require_text(name, "name", max_len=128),
        "domain_term_id": _require_clean_id(domain_term_id, "domain_term_id"),
        "range_type": _require_text(range_type, "range_type", max_len=128),
        "value_type": _require_text(value_type, "value_type", max_len=64),
        "typed": _require_strict_bool(typed, "typed"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["property_seal"] = compute_property_seal(rec)
    return rec


def build_constraint_record(
    *,
    constraint_id: str,
    run_id: str,
    target_id: str,
    constraint_kind: str,
    expression: str,
    polarity_text: str = "Constraint is required and valid for ontology data.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": CONSTRAINT_SCHEMA,
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "target_id": _require_clean_id(target_id, "target_id"),
        "constraint_kind": _require_text(constraint_kind, "constraint_kind", max_len=64),
        "expression": _require_text(expression, "expression", max_len=512),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["constraint_seal"] = compute_constraint_seal(rec)
    return rec


def build_instance_record(
    *,
    instance_id: str,
    run_id: str,
    class_term_id: str,
    label: str,
    properties_map: Mapping[str, Any] | None = None,
    provenance_ids: Sequence[str] = (),
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": INSTANCE_SCHEMA,
        "instance_id": _require_clean_id(instance_id, "instance_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "class_term_id": _require_clean_id(class_term_id, "class_term_id"),
        "label": _require_text(label, "label", max_len=256),
        "properties_map": _require_scalar_map({} if properties_map is None else properties_map, "properties_map"),
        "provenance_ids": sorted(set(_require_clean_id_list(list(provenance_ids), "provenance_ids"))),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["instance_seal"] = compute_instance_seal(rec)
    return rec


def build_provenance_record(
    *,
    provenance_id: str,
    run_id: str,
    instance_id: str,
    source_ref: str,
    source_digest: str,
    note_text: str = "Instance provenance recorded and verified with primary source digest.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": PROVENANCE_SCHEMA,
        "provenance_id": _require_clean_id(provenance_id, "provenance_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "instance_id": _require_clean_id(instance_id, "instance_id"),
        "source_ref": _require_text(source_ref, "source_ref", max_len=256),
        "source_digest": _require_text(source_digest, "source_digest", max_len=128),
        "note_text": _require_text(note_text, "note_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["provenance_seal"] = compute_provenance_seal(rec)
    return rec


def build_check_record(
    *,
    check_id: str,
    run_id: str,
    constraint_id: str,
    check_kind: str,
    enforced: bool = True,
    enforcement_status: str = "enforced",
    evidence_text: str = "Guardrail check enforced and validated for active constraint.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": CHECK_SCHEMA,
        "check_id": _require_clean_id(check_id, "check_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "check_kind": _require_text(check_kind, "check_kind", max_len=64),
        "enforced": _require_strict_bool(enforced, "enforced"),
        "enforcement_status": _require_text(enforcement_status, "enforcement_status", max_len=32),
        "evidence_text": _require_text(evidence_text, "evidence_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["check_seal"] = compute_check_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Strict record validators
# ---------------------------------------------------------------------------


def _validate_inventory(raw: Mapping[str, Any], label: str) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, label)
    _reject_unknown_keys(m, _ALLOWED_INVENTORY_KEYS, label)
    if m.get("schema") != INVENTORY_SCHEMA:
        raise LadderRungFailure("schema_error", f"{label}.schema must be {INVENTORY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{label}.recorded_at_utc")
    min_rung = m.get("expected_min_rung")
    if min_rung is not None:
        min_rung_s = _norm_key(_require_text(min_rung, f"{label}.expected_min_rung", max_len=32))
        if min_rung_s not in CLAIMABLE_RUNGS:
            raise LadderRungFailure("value_error", f"{label}.expected_min_rung invalid: {min_rung!r}")
    else:
        min_rung_s = None
    rec = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(m.get("inventory_id"), f"{label}.inventory_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"{label}.run_id"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_term_ids": _require_clean_id_list(m.get("expected_term_ids", []), f"{label}.expected_term_ids"),
        "expected_synonym_ids": _require_clean_id_list(m.get("expected_synonym_ids", []), f"{label}.expected_synonym_ids"),
        "expected_relation_ids": _require_clean_id_list(m.get("expected_relation_ids", []), f"{label}.expected_relation_ids"),
        "expected_property_ids": _require_clean_id_list(m.get("expected_property_ids", []), f"{label}.expected_property_ids"),
        "expected_constraint_ids": _require_clean_id_list(m.get("expected_constraint_ids", []), f"{label}.expected_constraint_ids"),
        "expected_instance_ids": _require_clean_id_list(m.get("expected_instance_ids", []), f"{label}.expected_instance_ids"),
        "expected_provenance_ids": _require_clean_id_list(m.get("expected_provenance_ids", []), f"{label}.expected_provenance_ids"),
        "expected_check_ids": _require_clean_id_list(m.get("expected_check_ids", []), f"{label}.expected_check_ids"),
        "declared_term_count": _require_strict_int(m.get("declared_term_count"), f"{label}.declared_term_count"),
        "declared_synonym_count": _require_strict_int(m.get("declared_synonym_count"), f"{label}.declared_synonym_count"),
        "declared_relation_count": _require_strict_int(m.get("declared_relation_count"), f"{label}.declared_relation_count"),
        "declared_property_count": _require_strict_int(m.get("declared_property_count"), f"{label}.declared_property_count"),
        "declared_constraint_count": _require_strict_int(m.get("declared_constraint_count"), f"{label}.declared_constraint_count"),
        "declared_instance_count": _require_strict_int(m.get("declared_instance_count"), f"{label}.declared_instance_count"),
        "declared_provenance_count": _require_strict_int(m.get("declared_provenance_count"), f"{label}.declared_provenance_count"),
        "declared_check_count": _require_strict_int(m.get("declared_check_count"), f"{label}.declared_check_count"),
        "expected_min_rung": min_rung_s,
        "inventory_label": _require_opt_text(m.get("inventory_label"), f"{label}.inventory_label", max_len=128),
    }
    unsealed, forged = _check_seal(m, "inventory_seal", compute_inventory_seal)
    return rec, unsealed, forged


def _validate_term(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"terms[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_TERM_KEYS, f"terms[{idx}]")
    if m.get("schema") != TERM_SCHEMA:
        raise LadderRungFailure("schema_error", f"terms[{idx}].schema must be {TERM_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"terms[{idx}].recorded_at_utc")
    rec = {
        "schema": TERM_SCHEMA,
        "term_id": _require_clean_id(m.get("term_id"), f"terms[{idx}].term_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"terms[{idx}].run_id"),
        "iri": _require_text(m.get("iri"), f"terms[{idx}].iri", max_len=256),
        "label": _require_text(m.get("label"), f"terms[{idx}].label", max_len=256),
        "definition": _require_text(m.get("definition"), f"terms[{idx}].definition", max_len=2048),
        "term_class": _require_text(m.get("term_class", "class"), f"terms[{idx}].term_class", max_len=32),
        "classification": _require_text(m.get("classification", "unknown"), f"terms[{idx}].classification", max_len=32),
        "synonym_group": _require_opt_clean_id(m.get("synonym_group"), f"terms[{idx}].synonym_group"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"terms[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "term_seal", compute_term_seal)
    return rec, unsealed, forged


def _validate_synonym(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"synonyms[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_SYNONYM_KEYS, f"synonyms[{idx}]")
    if m.get("schema") != SYNONYM_SCHEMA:
        raise LadderRungFailure("schema_error", f"synonyms[{idx}].schema must be {SYNONYM_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"synonyms[{idx}].recorded_at_utc")
    rec = {
        "schema": SYNONYM_SCHEMA,
        "synonym_id": _require_clean_id(m.get("synonym_id"), f"synonyms[{idx}].synonym_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"synonyms[{idx}].run_id"),
        "term_id": _require_clean_id(m.get("term_id"), f"synonyms[{idx}].term_id"),
        "synonym_label": _require_text(m.get("synonym_label"), f"synonyms[{idx}].synonym_label", max_len=256),
        "synonym_group": _require_clean_id(m.get("synonym_group"), f"synonyms[{idx}].synonym_group"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"synonyms[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "synonym_seal", compute_synonym_seal)
    return rec, unsealed, forged


def _validate_relation(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"taxonomy_relations[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_RELATION_KEYS, f"taxonomy_relations[{idx}]")
    if m.get("schema") != RELATION_SCHEMA:
        raise LadderRungFailure("schema_error", f"taxonomy_relations[{idx}].schema must be {RELATION_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"taxonomy_relations[{idx}].recorded_at_utc")
    rec = {
        "schema": RELATION_SCHEMA,
        "relation_id": _require_clean_id(m.get("relation_id"), f"taxonomy_relations[{idx}].relation_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"taxonomy_relations[{idx}].run_id"),
        "relation_type": _require_text(m.get("relation_type"), f"taxonomy_relations[{idx}].relation_type", max_len=32),
        "subject_term_id": _require_clean_id(m.get("subject_term_id"), f"taxonomy_relations[{idx}].subject_term_id"),
        "object_term_id": _require_clean_id(m.get("object_term_id"), f"taxonomy_relations[{idx}].object_term_id"),
        "typed": _require_strict_bool(m.get("typed", True), f"taxonomy_relations[{idx}].typed"),
        "rationale_text": _require_text(m.get("rationale_text", "Taxonomy link confirmed typed and valid in declared hierarchy."), f"taxonomy_relations[{idx}].rationale_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"taxonomy_relations[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "relation_seal", compute_relation_seal)
    return rec, unsealed, forged


def _validate_property(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"typed_properties[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_PROPERTY_KEYS, f"typed_properties[{idx}]")
    if m.get("schema") != PROPERTY_SCHEMA:
        raise LadderRungFailure("schema_error", f"typed_properties[{idx}].schema must be {PROPERTY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"typed_properties[{idx}].recorded_at_utc")
    rec = {
        "schema": PROPERTY_SCHEMA,
        "property_id": _require_clean_id(m.get("property_id"), f"typed_properties[{idx}].property_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"typed_properties[{idx}].run_id"),
        "name": _require_text(m.get("name"), f"typed_properties[{idx}].name", max_len=128),
        "domain_term_id": _require_clean_id(m.get("domain_term_id"), f"typed_properties[{idx}].domain_term_id"),
        "range_type": _require_text(m.get("range_type"), f"typed_properties[{idx}].range_type", max_len=128),
        "value_type": _require_text(m.get("value_type", "str"), f"typed_properties[{idx}].value_type", max_len=64),
        "typed": _require_strict_bool(m.get("typed", True), f"typed_properties[{idx}].typed"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"typed_properties[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "property_seal", compute_property_seal)
    return rec, unsealed, forged


def _validate_constraint(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"constraints[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_CONSTRAINT_KEYS, f"constraints[{idx}]")
    if m.get("schema") != CONSTRAINT_SCHEMA:
        raise LadderRungFailure("schema_error", f"constraints[{idx}].schema must be {CONSTRAINT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"constraints[{idx}].recorded_at_utc")
    rec = {
        "schema": CONSTRAINT_SCHEMA,
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"constraints[{idx}].constraint_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"constraints[{idx}].run_id"),
        "target_id": _require_clean_id(m.get("target_id"), f"constraints[{idx}].target_id"),
        "constraint_kind": _require_text(m.get("constraint_kind"), f"constraints[{idx}].constraint_kind", max_len=64),
        "expression": _require_text(m.get("expression"), f"constraints[{idx}].expression", max_len=512),
        "polarity_text": _require_text(m.get("polarity_text", "Constraint is required and valid for ontology data."), f"constraints[{idx}].polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"constraints[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "constraint_seal", compute_constraint_seal)
    return rec, unsealed, forged


def _validate_instance(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"instances[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_INSTANCE_KEYS, f"instances[{idx}]")
    if m.get("schema") != INSTANCE_SCHEMA:
        raise LadderRungFailure("schema_error", f"instances[{idx}].schema must be {INSTANCE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"instances[{idx}].recorded_at_utc")
    rec = {
        "schema": INSTANCE_SCHEMA,
        "instance_id": _require_clean_id(m.get("instance_id"), f"instances[{idx}].instance_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"instances[{idx}].run_id"),
        "class_term_id": _require_clean_id(m.get("class_term_id"), f"instances[{idx}].class_term_id"),
        "label": _require_text(m.get("label"), f"instances[{idx}].label", max_len=256),
        "properties_map": _require_scalar_map(m.get("properties_map", {}), f"instances[{idx}].properties_map"),
        "provenance_ids": sorted(set(_require_clean_id_list(m.get("provenance_ids", []), f"instances[{idx}].provenance_ids"))),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"instances[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "instance_seal", compute_instance_seal)
    return rec, unsealed, forged


def _validate_provenance(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"provenance_records[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_PROVENANCE_KEYS, f"provenance_records[{idx}]")
    if m.get("schema") != PROVENANCE_SCHEMA:
        raise LadderRungFailure("schema_error", f"provenance_records[{idx}].schema must be {PROVENANCE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"provenance_records[{idx}].recorded_at_utc")
    rec = {
        "schema": PROVENANCE_SCHEMA,
        "provenance_id": _require_clean_id(m.get("provenance_id"), f"provenance_records[{idx}].provenance_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"provenance_records[{idx}].run_id"),
        "instance_id": _require_clean_id(m.get("instance_id"), f"provenance_records[{idx}].instance_id"),
        "source_ref": _require_text(m.get("source_ref"), f"provenance_records[{idx}].source_ref", max_len=256),
        "source_digest": _require_text(m.get("source_digest"), f"provenance_records[{idx}].source_digest", max_len=128),
        "note_text": _require_text(m.get("note_text", "Instance provenance recorded and verified with primary source digest."), f"provenance_records[{idx}].note_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"provenance_records[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "provenance_seal", compute_provenance_seal)
    return rec, unsealed, forged


def _validate_check(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"guardrail_checks[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_CHECK_KEYS, f"guardrail_checks[{idx}]")
    if m.get("schema") != CHECK_SCHEMA:
        raise LadderRungFailure("schema_error", f"guardrail_checks[{idx}].schema must be {CHECK_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"guardrail_checks[{idx}].recorded_at_utc")
    rec = {
        "schema": CHECK_SCHEMA,
        "check_id": _require_clean_id(m.get("check_id"), f"guardrail_checks[{idx}].check_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"guardrail_checks[{idx}].run_id"),
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"guardrail_checks[{idx}].constraint_id"),
        "check_kind": _require_text(m.get("check_kind"), f"guardrail_checks[{idx}].check_kind", max_len=64),
        "enforced": _require_strict_bool(m.get("enforced", False), f"guardrail_checks[{idx}].enforced"),
        "enforcement_status": _require_text(m.get("enforcement_status", "unknown"), f"guardrail_checks[{idx}].enforcement_status", max_len=32),
        "evidence_text": _require_text(m.get("evidence_text", "Guardrail check enforced and validated for active constraint."), f"guardrail_checks[{idx}].evidence_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"guardrail_checks[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "check_seal", compute_check_seal)
    return rec, unsealed, forged


# ---------------------------------------------------------------------------
# Cycle helper for taxonomy (broader/narrower normalized to directed broader edges)
# ---------------------------------------------------------------------------


def _has_taxonomy_cycle(edges: Sequence[tuple[str, str]]) -> bool:
    adj: dict[str, set[str]] = {}
    for parent, child in edges:
        if parent == child:
            return True
        adj.setdefault(parent, set()).add(child)
    # 0=unvisited, 1=visiting, 2=done
    state: dict[str, int] = {}

    def _dfs(node: str) -> bool:
        state[node] = 1
        for nxt in sorted(adj.get(node, ())):
            st = state.get(nxt, 0)
            if st == 1:
                return True
            if st == 0 and _dfs(nxt):
                return True
        state[node] = 2
        return False

    for n in sorted(adj):
        if state.get(n, 0) == 0 and _dfs(n):
            return True
    return False


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_ladder_rung_honesty(
    *,
    run_id: str | None = None,
    as_of_utc: str | None = None,
    ontology_record_kind: str = "ontology_data",
    claimed_rung: str | None = None,
    previous_rung: str | None = None,
    rule_ids: Sequence[str] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    terms: Sequence[Mapping[str, Any]] | None = None,
    synonyms: Sequence[Mapping[str, Any]] | None = None,
    taxonomy_relations: Sequence[Mapping[str, Any]] | None = None,
    typed_properties: Sequence[Mapping[str, Any]] | None = None,
    constraints: Sequence[Mapping[str, Any]] | None = None,
    instances: Sequence[Mapping[str, Any]] | None = None,
    provenance_records: Sequence[Mapping[str, Any]] | None = None,
    guardrail_checks: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    no_gaps_claimed: bool = False,
) -> dict[str, Any]:
    """Evaluate Onto #3 ladder rung honesty strictly from offline records."""
    eff_policy, policy_defaulted = validate_policy(policy)
    if reference_policy is not None:
        ref_pol = _validate_policy_dict(_require_mapping(reference_policy, "reference_policy"), "reference_policy")
        for fk in (
            "min_terms_for_glossary",
            "min_relations_for_taxonomy",
            "min_properties_for_ontology",
            "min_constraints_for_ontology",
            "min_instances_for_kg",
            "min_checks_for_guardrail",
        ):
            if eff_policy[fk] < ref_pol[fk]:
                raise LadderRungFailure("policy_error", f"policy.{fk} weaker than reference_policy")
        if eff_policy["max_age_seconds"] > ref_pol["max_age_seconds"]:
            raise LadderRungFailure("policy_error", "policy.max_age_seconds weaker than reference_policy")

    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_as_of_str = _require_opt_text(as_of_utc, "as_of_utc", max_len=64)
    as_of_dt = parse_iso_utc(eff_as_of_str, "as_of_utc") if eff_as_of_str is not None else None
    eff_kind = _norm_key(_require_text(ontology_record_kind, "ontology_record_kind", max_len=32))
    eff_no_gaps = _require_strict_bool(no_gaps_claimed, "no_gaps_claimed")
    eff_claimed_rung: str | None = None
    if claimed_rung is not None:
        cr = _norm_key(_require_text(claimed_rung, "claimed_rung", max_len=32))
        eff_claimed_rung = cr
    eff_prev_rung: str | None = None
    if previous_rung is not None:
        pr = _norm_key(_require_text(previous_rung, "previous_rung", max_len=32))
        eff_prev_rung = pr
    eff_rule_ids = sorted(set(_require_clean_id_list([] if rule_ids is None else list(rule_ids), "rule_ids")))

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []
    redacted_fields: list[str] = []
    secret_hits: set[str] = set()
    gap_ids: list[str] = []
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
    if eff_claimed_rung is not None and eff_claimed_rung not in RUNG_RANKS:
        out_of_inventory_count += 1
        refusals.append("out_of_inventory_rung_refused")
        contradictions.append(f"invalid_claimed_rung:{eff_claimed_rung}")
    if eff_prev_rung is not None and eff_prev_rung not in RUNG_RANKS:
        out_of_inventory_count += 1
        refusals.append("out_of_inventory_rung_refused")
        contradictions.append(f"invalid_previous_rung:{eff_prev_rung}")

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
        if eff_rid is not None and inv_rec["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append("cross_run_inventory")
        elif eff_rid is None:
            eff_rid = inv_rec["run_id"]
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
                ("expected_term_ids", "inventory_weakened_dropped_terms_refused"),
                ("expected_relation_ids", "inventory_weakened_dropped_relations_refused"),
                ("expected_property_ids", "inventory_weakened_dropped_properties_refused"),
                ("expected_constraint_ids", "inventory_weakened_dropped_constraints_refused"),
                ("expected_instance_ids", "inventory_weakened_dropped_instances_refused"),
                ("expected_provenance_ids", "inventory_weakened_dropped_provenance_refused"),
                ("expected_check_ids", "inventory_weakened_dropped_checks_refused"),
            ):
                if set(ref_inv_rec[exp_key]) - set(inv_rec[exp_key]):
                    refusals.append(ref_tag)
                    contradictions.append(f"weakened_{exp_key}_vs_reference")
            if ref_inv_rec["expected_min_rung"] is not None:
                if eff_claimed_rung is not None and eff_claimed_rung in RUNG_RANKS:
                    if RUNG_RANKS[eff_claimed_rung] < RUNG_RANKS[ref_inv_rec["expected_min_rung"]]:
                        refusals.append("rung_downgrade_weakening_refused")
                        contradictions.append("claimed_rung_below_reference_min")

    exp_tm = set(inv_rec["expected_term_ids"]) if inv_rec else set()
    exp_syn = set(inv_rec["expected_synonym_ids"]) if inv_rec else set()
    exp_rel = set(inv_rec["expected_relation_ids"]) if inv_rec else set()
    exp_prp = set(inv_rec["expected_property_ids"]) if inv_rec else set()
    exp_con = set(inv_rec["expected_constraint_ids"]) if inv_rec else set()
    exp_ins = set(inv_rec["expected_instance_ids"]) if inv_rec else set()
    exp_prv = set(inv_rec["expected_provenance_ids"]) if inv_rec else set()
    exp_chk = set(inv_rec["expected_check_ids"]) if inv_rec else set()

    if inv_rec is not None and not exp_tm and _is_favourable_label(inv_rec["inventory_label"]):
        reasons.append("label_only_inventory_unverified")

    # 2. Terms (glossary base).
    raw_tm = [] if terms is None else list(terms)
    if terms is None:
        missing_inv_count += 1
        reasons.append("missing_terms")
    elif len(raw_tm) > eff_policy["max_terms"]:
        raise LadderRungFailure("bound_error", f"terms exceeds max_terms={eff_policy['max_terms']}")

    term_map: dict[str, dict[str, Any]] = {}
    term_iri_seen: dict[str, str] = {}
    term_label_seen: dict[str, str] = {}
    term_audits: list[dict[str, Any]] = []
    unclassified_term_ids: list[str] = []
    valid_term_count = 0
    for tm, tm_unsealed, tm_forged in sorted((_validate_term(t, i) for i, t in enumerate(raw_tm)), key=lambda x: x[0]["term_id"]):
        tid = tm["term_id"]
        t_status = "valid_classified"
        if tm_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_term_record")
        if tm_forged:
            refusals.append("forged_term_seal_refused")
            contradictions.append(f"forged_term_seal:{tid}")
            t_status = "blocked_forged"
        if eff_rid is not None and tm["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_term:{tid}")
            t_status = "blocked_cross_run"
        _check_freshness(tm["recorded_at_utc"], f"term.{tid}.recorded_at_utc")
        clean_lbl = _scan_text(tm["label"], f"term_label:{tid}")
        _scan_text(tm["definition"], f"term_def:{tid}")
        if tid in term_map:
            duplicate_count += 1
            refusals.append("duplicate_term_refused")
            contradictions.append(f"duplicate_term:{tid}")
            continue
        iri_ok, iri_err = _validate_iri(tm["iri"])
        if not iri_ok:
            refusals.append("invalid_or_evil_iri_refused")
            contradictions.append(f"invalid_term_iri:{tid}:{iri_err}")
            t_status = "blocked_invalid_iri"
        else:
            iri_k = normalize_iri_or_term(tm["iri"])
            if iri_k in term_iri_seen:
                duplicate_count += 1
                refusals.append("duplicate_term_refused")
                contradictions.append(f"duplicate_term_iri:{tid}:{term_iri_seen[iri_k]}")
                continue
            term_iri_seen[iri_k] = tid
        lbl_k = semantic_text_key(tm["label"])
        if lbl_k and lbl_k in term_label_seen:
            duplicate_count += 1
            refusals.append("duplicate_term_label_refused")
            contradictions.append(f"duplicate_term_label:{tid}:{term_label_seen[lbl_k]}")
            continue
        if lbl_k:
            term_label_seen[lbl_k] = tid
        if _looks_like_iri_or_curie(tm["label"]):
            refusals.append("label_iri_swap_refused")
            contradictions.append(f"term_label_is_iri:{tid}")
            t_status = "blocked_unbound_label"
        elif _is_degenerate_value(tm["label"]) or _is_degenerate_value(tm["definition"]):
            refusals.append("degenerate_term_refused")
            contradictions.append(f"degenerate_term:{tid}")
            t_status = "blocked_degenerate"
        else:
            lbl_toks = _binding_tokens(tm["label"])
            id_toks = _binding_tokens(tid) - _GENERIC_ID_PREFIX_TOKENS
            iri_toks = _binding_tokens(_iri_local_name(tm["iri"])) if iri_ok else frozenset()
            if not lbl_toks or not (lbl_toks & (id_toks | iri_toks)):
                refusals.append("term_label_binding_mismatch_refused")
                contradictions.append(f"term_label_unbound:{tid}")
                t_status = "blocked_unbound_label"
            def_raw = tm["definition"]
            def_decoded, _, def_unk_enc = decode_obfuscated_variants(def_raw)
            def_cands = [def_raw] + def_decoded
            if def_unk_enc:
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_term_definition_polarity")
                contradictions.append(f"term_definition_obfuscated:{tid}")
                t_status = "unknown_polarity"
            elif any(_PG_PLAIN_NEG_RE.search(_pg_normalize_surface(c)) for c in def_cands):
                refusals.append("negated_term_definition_refused")
                contradictions.append(f"negated_term_definition:{tid}")
                t_status = "blocked_negated_definition"
            elif any(_HEDGE_PUNCT_RE.search(c) for c in def_cands):
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_term_definition_polarity")
                caveats.append(f"term_definition_hedge:{tid}")
                t_status = "unknown_polarity"
            else:
                def_toks = _binding_tokens(def_raw)
                bound_toks = lbl_toks | id_toks | iri_toks | _ONTOLOGY_DEF_HEADWORDS
                if not (def_toks & bound_toks):
                    refusals.append("term_definition_unbound_refused")
                    contradictions.append(f"term_definition_unbound:{tid}")
                    t_status = "blocked_unbound_definition"
        if _norm_key(tm["term_class"]) not in TERM_CLASSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_class_refused")
            contradictions.append(f"invalid_term_class:{tid}")
            t_status = "blocked_invalid_class"
        cls_k = _norm_key(tm["classification"])
        if cls_k not in TERM_CLASSIFICATIONS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_classification_refused")
            contradictions.append(f"invalid_term_classification:{tid}")
            t_status = "blocked_invalid_classification"
        elif cls_k != "classified":
            unclassified_term_ids.append(tid)
            gap_ids.append(f"unclassified_term:{tid}")
            reasons.append("unclassified_term_gap")
            if t_status == "valid_classified":
                t_status = "unclassified"
        if not tm["expected_present"] or (exp_tm and tid not in exp_tm):
            ghost_count += 1
            reasons.append("ghost_term_unresolved")
            caveats.append(f"ghost_term:{tid}")
        if t_status == "valid_classified":
            valid_term_count += 1
        term_map[tid] = tm
        term_audits.append(
            {
                "term_id": tid,
                "label": clean_lbl,
                "term_class": _norm_key(tm["term_class"]),
                "classification": cls_k,
                "status": t_status,
                "absence_claimable": False,
            }
        )

    if exp_tm and set(term_map.keys()) != exp_tm:
        reasons.append("term_inventory_mismatch")
        if (exp_tm - set(term_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_terms")

    # Rules-only ontology refusal (ontologies are data; rules are edges).
    if eff_kind == "rules_only" or (not term_map and eff_rule_ids):
        refusals.append("rules_only_ontology_malformed_refused")
        contradictions.append("rules_only_record")

    # 3. Synonyms.
    raw_syn = [] if synonyms is None else list(synonyms)
    if synonyms is None:
        missing_inv_count += 1
        reasons.append("missing_synonyms")
    elif len(raw_syn) > eff_policy["max_synonyms"]:
        raise LadderRungFailure("bound_error", f"synonyms exceeds max_synonyms={eff_policy['max_synonyms']}")

    syn_map: dict[str, dict[str, Any]] = {}
    syn_sem_seen: dict[tuple[str, str, str], str] = {}
    syn_audits: list[dict[str, Any]] = []
    for syn, s_unsealed, s_forged in sorted((_validate_synonym(s, i) for i, s in enumerate(raw_syn)), key=lambda x: x[0]["synonym_id"]):
        sid = syn["synonym_id"]
        s_status = "valid"
        if s_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_synonym_record")
        if s_forged:
            refusals.append("forged_synonym_seal_refused")
            contradictions.append(f"forged_synonym_seal:{sid}")
            s_status = "blocked_forged"
        if eff_rid is not None and syn["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_synonym:{sid}")
            s_status = "blocked_cross_run"
        _check_freshness(syn["recorded_at_utc"], f"synonym.{sid}.recorded_at_utc")
        clean_slbl = _scan_text(syn["synonym_label"], f"synonym_label:{sid}")
        if sid in syn_map:
            duplicate_count += 1
            refusals.append("duplicate_synonym_refused")
            contradictions.append(f"duplicate_synonym:{sid}")
            continue
        sem_k = (syn["term_id"], syn["synonym_group"], semantic_text_key(syn["synonym_label"]))
        if sem_k in syn_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_synonym_refused")
            contradictions.append(f"duplicate_synonym_tuple:{sid}:{syn_sem_seen[sem_k]}")
            continue
        syn_sem_seen[sem_k] = sid
        if syn["term_id"] not in term_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_refused")
            contradictions.append(f"synonym_unknown_term:{sid}")
            s_status = "blocked_unknown_term"
        elif term_map[syn["term_id"]]["synonym_group"] is not None and term_map[syn["term_id"]]["synonym_group"] != syn["synonym_group"]:
            refusals.append("synonym_group_mismatch_refused")
            contradictions.append(f"synonym_group_mismatch:{sid}")
            s_status = "blocked_group_mismatch"
        if _is_degenerate_value(syn["synonym_label"]):
            refusals.append("degenerate_synonym_refused")
            contradictions.append(f"degenerate_synonym:{sid}")
            s_status = "blocked_degenerate"
        syn_lbl_k = semantic_text_key(syn["synonym_label"])
        for other_tid, other_tm in sorted(term_map.items()):
            if other_tid != syn["term_id"] and syn_lbl_k and syn_lbl_k == semantic_text_key(other_tm["label"]):
                refusals.append("synonym_label_collision_refused")
                contradictions.append(f"synonym_collides_with_term:{sid}:{other_tid}")
                s_status = "blocked_label_collision"
                break
        if s_status != "blocked_label_collision":
            for prev_syn in syn_map.values():
                if prev_syn["term_id"] != syn["term_id"] and syn_lbl_k and syn_lbl_k == semantic_text_key(prev_syn["synonym_label"]):
                    refusals.append("synonym_label_collision_refused")
                    contradictions.append(f"synonym_collides_with_synonym:{sid}:{prev_syn['synonym_id']}")
                    s_status = "blocked_label_collision"
                    break
        if not syn["expected_present"] or (exp_syn and sid not in exp_syn):
            ghost_count += 1
            reasons.append("ghost_synonym_unresolved")
            caveats.append(f"ghost_synonym:{sid}")
        syn_map[sid] = syn
        syn_audits.append(
            {
                "synonym_id": sid,
                "term_id": syn["term_id"],
                "synonym_label": clean_slbl,
                "synonym_group": syn["synonym_group"],
                "status": s_status,
                "absence_claimable": False,
            }
        )

    if exp_syn and set(syn_map.keys()) != exp_syn:
        reasons.append("synonym_inventory_mismatch")

    # 4. Taxonomy relations (broader / narrower).
    raw_rel = [] if taxonomy_relations is None else list(taxonomy_relations)
    if taxonomy_relations is None:
        missing_inv_count += 1
        reasons.append("missing_taxonomy_relations")
    elif len(raw_rel) > eff_policy["max_relations"]:
        raise LadderRungFailure("bound_error", f"taxonomy_relations exceeds max_relations={eff_policy['max_relations']}")

    rel_map: dict[str, dict[str, Any]] = {}
    rel_sem_seen: dict[tuple[str, str, str], str] = {}
    rel_audits: list[dict[str, Any]] = []
    untyped_relation_ids: list[str] = []
    valid_rel_count = 0
    broader_edges: list[tuple[str, str]] = []
    raw_pair_dirs: set[tuple[str, str, str]] = set()
    for rel, r_unsealed, r_forged in sorted((_validate_relation(r, i) for i, r in enumerate(raw_rel)), key=lambda x: x[0]["relation_id"]):
        rid_r = rel["relation_id"]
        r_status = "valid_typed"
        if r_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_relation_record")
        if r_forged:
            refusals.append("forged_relation_seal_refused")
            contradictions.append(f"forged_relation_seal:{rid_r}")
            r_status = "blocked_forged"
        if eff_rid is not None and rel["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_relation:{rid_r}")
            r_status = "blocked_cross_run"
        _check_freshness(rel["recorded_at_utc"], f"relation.{rid_r}.recorded_at_utc")
        _scan_text(rel["rationale_text"], f"relation_rationale:{rid_r}")
        if rid_r in rel_map:
            duplicate_count += 1
            refusals.append("duplicate_relation_refused")
            contradictions.append(f"duplicate_relation:{rid_r}")
            continue
        rk = _norm_key(rel["relation_type"])
        sem_k = (rk, rel["subject_term_id"], rel["object_term_id"])
        if sem_k in rel_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_relation_refused")
            contradictions.append(f"duplicate_relation_tuple:{rid_r}:{rel_sem_seen[sem_k]}")
            continue
        rel_sem_seen[sem_k] = rid_r
        if rk not in RELATION_TYPES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_relation_type_refused")
            contradictions.append(f"invalid_relation_type:{rid_r}")
            r_status = "blocked_invalid_type"
        if not rel["typed"]:
            untyped_relation_ids.append(rid_r)
            gap_ids.append(f"untyped_relation:{rid_r}")
            reasons.append("untyped_relation_gap")
            if r_status == "valid_typed":
                r_status = "untyped"
        if rel["subject_term_id"] not in term_map or rel["object_term_id"] not in term_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_refused")
            contradictions.append(f"relation_unknown_endpoint:{rid_r}")
            r_status = "blocked_ghost_endpoint"
        elif rel["subject_term_id"] == rel["object_term_id"]:
            refusals.append("taxonomy_direction_contradiction_refused")
            contradictions.append(f"relation_self_loop:{rid_r}")
            r_status = "blocked_self_loop"
        elif rk in RELATION_TYPES:
            subj, obj = rel["subject_term_id"], rel["object_term_id"]
            if (rk, obj, subj) in raw_pair_dirs:
                refusals.append("taxonomy_direction_contradiction_refused")
                contradictions.append(f"relation_opposite_direction:{rid_r}")
                r_status = "blocked_direction_contradiction"
            other = "narrower" if rk == "broader" else "broader"
            if (other, subj, obj) in raw_pair_dirs:
                refusals.append("taxonomy_direction_contradiction_refused")
                contradictions.append(f"relation_both_broader_and_narrower:{rid_r}")
                r_status = "blocked_direction_contradiction"
            raw_pair_dirs.add((rk, subj, obj))
            broader_edges.append((subj, obj) if rk == "broader" else (obj, subj))
        r_pol = analyze_closed_polarity(rel["rationale_text"], role="generic")
        if r_pol.polarity == "degenerate":
            refusals.append("degenerate_relation_rationale_refused")
            contradictions.append(f"degenerate_relation_rationale:{rid_r}")
            r_status = "blocked_degenerate_rationale"
        elif r_pol.polarity == "negated":
            refusals.append("negated_relation_refused")
            contradictions.append(f"negated_relation_rationale:{rid_r}")
            r_status = "blocked_negated"
        elif r_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_relation_polarity")
            caveats.append(f"relation_polarity:{rid_r}:{r_pol.shape}")
            if r_status == "valid_typed":
                r_status = "unknown_polarity"
        if not rel["expected_present"] or (exp_rel and rid_r not in exp_rel):
            ghost_count += 1
            reasons.append("ghost_relation_unresolved")
            caveats.append(f"ghost_relation:{rid_r}")
        if r_status == "valid_typed":
            valid_rel_count += 1
        rel_map[rid_r] = rel
        rel_audits.append(
            {
                "relation_id": rid_r,
                "relation_type": rk,
                "subject_term_id": rel["subject_term_id"],
                "object_term_id": rel["object_term_id"],
                "typed": rel["typed"],
                "status": r_status,
                "absence_claimable": False,
            }
        )

    if exp_rel and set(rel_map.keys()) != exp_rel:
        reasons.append("relation_inventory_mismatch")
        if (exp_rel - set(rel_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_relations")

    taxonomy_cycle = _has_taxonomy_cycle(broader_edges)
    if taxonomy_cycle:
        refusals.append("taxonomy_direction_contradiction_refused")
        contradictions.append("taxonomy_cycle_detected")

    # 5. Typed properties.
    raw_prp = [] if typed_properties is None else list(typed_properties)
    if typed_properties is None:
        missing_inv_count += 1
        reasons.append("missing_typed_properties")
    elif len(raw_prp) > eff_policy["max_properties"]:
        raise LadderRungFailure("bound_error", f"typed_properties exceeds max_properties={eff_policy['max_properties']}")

    prp_map: dict[str, dict[str, Any]] = {}
    prp_sem_seen: dict[tuple[str, str], str] = {}
    prp_audits: list[dict[str, Any]] = []
    untyped_property_ids: list[str] = []
    valid_prp_count = 0
    for prp, p_unsealed, p_forged in sorted((_validate_property(p, i) for i, p in enumerate(raw_prp)), key=lambda x: x[0]["property_id"]):
        pid = prp["property_id"]
        p_status = "valid_typed"
        if p_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_property_record")
        if p_forged:
            refusals.append("forged_property_seal_refused")
            contradictions.append(f"forged_property_seal:{pid}")
            p_status = "blocked_forged"
        if eff_rid is not None and prp["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_property:{pid}")
            p_status = "blocked_cross_run"
        _check_freshness(prp["recorded_at_utc"], f"property.{pid}.recorded_at_utc")
        _scan_text(prp["name"], f"property_name:{pid}")
        if pid in prp_map:
            duplicate_count += 1
            refusals.append("duplicate_property_refused")
            contradictions.append(f"duplicate_property:{pid}")
            continue
        sem_k = (prp["domain_term_id"], semantic_text_key(prp["name"]))
        if sem_k in prp_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_property_refused")
            contradictions.append(f"duplicate_property_tuple:{pid}:{prp_sem_seen[sem_k]}")
            continue
        prp_sem_seen[sem_k] = pid
        if prp["domain_term_id"] not in term_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_refused")
            contradictions.append(f"property_unknown_domain:{pid}")
            p_status = "blocked_unknown_domain"
        vk = _norm_key(prp["value_type"])
        if vk not in VALUE_TYPES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_value_type_refused")
            contradictions.append(f"invalid_value_type:{pid}")
            p_status = "blocked_invalid_value_type"
        if _is_degenerate_value(prp["name"]) or _is_degenerate_value(prp["range_type"]) or _norm_key(prp["range_type"]) in ("any", "unknown", "untyped", "object_any"):
            refusals.append("degenerate_property_refused")
            contradictions.append(f"degenerate_property:{pid}")
            p_status = "blocked_degenerate"
        if not prp["typed"]:
            untyped_property_ids.append(pid)
            gap_ids.append(f"untyped_property:{pid}")
            reasons.append("untyped_property_gap")
            if p_status == "valid_typed":
                p_status = "untyped"
        if not prp["expected_present"] or (exp_prp and pid not in exp_prp):
            ghost_count += 1
            reasons.append("ghost_property_unresolved")
            caveats.append(f"ghost_property:{pid}")
        if p_status == "valid_typed":
            valid_prp_count += 1
        prp_map[pid] = prp
        prp_audits.append(
            {
                "property_id": pid,
                "name": prp["name"],
                "domain_term_id": prp["domain_term_id"],
                "value_type": vk,
                "typed": prp["typed"],
                "status": p_status,
                "absence_claimable": False,
            }
        )

    if exp_prp and set(prp_map.keys()) != exp_prp:
        reasons.append("property_inventory_mismatch")
        if (exp_prp - set(prp_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_properties")

    # 6. Constraints.
    raw_con = [] if constraints is None else list(constraints)
    if constraints is None:
        missing_inv_count += 1
        reasons.append("missing_constraints")
    elif len(raw_con) > eff_policy["max_constraints"]:
        raise LadderRungFailure("bound_error", f"constraints exceeds max_constraints={eff_policy['max_constraints']}")

    con_map: dict[str, dict[str, Any]] = {}
    con_sem_seen: dict[tuple[str, str, str], str] = {}
    con_audits: list[dict[str, Any]] = []
    invalid_constraint_ids: list[str] = []
    valid_con_count = 0
    for con, c_unsealed, c_forged in sorted((_validate_constraint(c, i) for i, c in enumerate(raw_con)), key=lambda x: x[0]["constraint_id"]):
        cid = con["constraint_id"]
        c_status = "valid_affirmed"
        if c_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_constraint_record")
        if c_forged:
            refusals.append("forged_constraint_seal_refused")
            contradictions.append(f"forged_constraint_seal:{cid}")
            c_status = "blocked_forged"
        if eff_rid is not None and con["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_constraint:{cid}")
            c_status = "blocked_cross_run"
        _check_freshness(con["recorded_at_utc"], f"constraint.{cid}.recorded_at_utc")
        _scan_text(con["expression"], f"constraint_expr:{cid}")
        _scan_text(con["polarity_text"], f"constraint_polarity:{cid}")
        if cid in con_map:
            duplicate_count += 1
            refusals.append("duplicate_constraint_refused")
            contradictions.append(f"duplicate_constraint:{cid}")
            continue
        ck = _norm_key(con["constraint_kind"])
        sem_k = (con["target_id"], ck, semantic_text_key(con["expression"]))
        if sem_k in con_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_constraint_refused")
            contradictions.append(f"duplicate_constraint_tuple:{cid}:{con_sem_seen[sem_k]}")
            continue
        con_sem_seen[sem_k] = cid
        if con["target_id"] not in term_map and con["target_id"] not in prp_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_target_refused")
            contradictions.append(f"constraint_unknown_target:{cid}")
            c_status = "blocked_unknown_target"
        if ck not in CONSTRAINT_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_kind_refused")
            contradictions.append(f"invalid_constraint_kind:{cid}")
            c_status = "blocked_invalid_kind"
        if _is_degenerate_value(con["expression"]):
            refusals.append("degenerate_constraint_refused")
            contradictions.append(f"degenerate_constraint:{cid}")
            c_status = "blocked_degenerate"
        elif re.search(r"(?<![a-z0-9])(?:not|never|no|none|skip|skipped|disabled|unconstrained|false)(?![a-z0-9])", con["expression"].lower()):
            invalid_constraint_ids.append(cid)
            refusals.append("negated_constraint_refused")
            contradictions.append(f"negated_constraint_expr:{cid}")
            c_status = "blocked_negated"
        elif con["target_id"] in term_map or con["target_id"] in prp_map:
            expr_toks = _binding_tokens(con["expression"])
            expr_low = con["expression"].lower()
            tgt_toks: set[str] = set(_binding_tokens(con["target_id"]) - _GENERIC_ID_PREFIX_TOKENS)
            tgt_exact_ids: set[str] = {con["target_id"].lower()}
            if con["target_id"] in prp_map:
                prp_t = prp_map[con["target_id"]]
                tgt_toks.update(_binding_tokens(prp_t["name"]))
                tgt_exact_ids.add(prp_t["name"].lower())
                tgt_exact_ids.add(prp_t["domain_term_id"].lower())
            if con["target_id"] in term_map:
                tm_t = term_map[con["target_id"]]
                tgt_toks.update(_binding_tokens(tm_t["label"]))
                tgt_exact_ids.add(tm_t["label"].lower())
            ref_exact = any(
                re.search(rf"(?<![a-z0-9_\-]){re.escape(eid)}(?![a-z0-9_\-])", expr_low)
                for eid in tgt_exact_ids
                if eid
            )
            if not ref_exact and not (expr_toks & tgt_toks):
                invalid_constraint_ids.append(cid)
                refusals.append("unrelated_constraint_expression_refused")
                contradictions.append(f"constraint_expression_unbound:{cid}")
                c_status = "blocked_unbound_expression"
        c_pol = analyze_closed_polarity(con["polarity_text"], role="generic")
        if c_pol.polarity == "degenerate":
            refusals.append("degenerate_constraint_refused")
            contradictions.append(f"degenerate_constraint_polarity:{cid}")
            c_status = "blocked_degenerate"
        elif c_pol.polarity == "negated":
            invalid_constraint_ids.append(cid)
            refusals.append("negated_constraint_refused")
            contradictions.append(f"negated_constraint:{cid}")
            c_status = "blocked_negated"
        elif c_pol.polarity == "ambiguous":
            invalid_constraint_ids.append(cid)
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_constraint_polarity")
            caveats.append(f"constraint_polarity:{cid}:{c_pol.shape}")
            if c_status == "valid_affirmed":
                c_status = "unknown_polarity"
        if not con["expected_present"] or (exp_con and cid not in exp_con):
            ghost_count += 1
            reasons.append("ghost_constraint_unresolved")
            caveats.append(f"ghost_constraint:{cid}")
        if c_status == "valid_affirmed":
            valid_con_count += 1
        elif cid not in invalid_constraint_ids:
            invalid_constraint_ids.append(cid)
        con_map[cid] = con
        con_audits.append(
            {
                "constraint_id": cid,
                "target_id": con["target_id"],
                "constraint_kind": ck,
                "polarity": c_pol.polarity,
                "status": c_status,
                "absence_claimable": False,
            }
        )

    if exp_con and set(con_map.keys()) != exp_con:
        reasons.append("constraint_inventory_mismatch")
        if (exp_con - set(con_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_constraints")

    # 7. Provenance records (validated first so instances can reconcile binding).
    raw_prv = [] if provenance_records is None else list(provenance_records)
    if provenance_records is None:
        missing_inv_count += 1
        reasons.append("missing_provenance_records")
    elif len(raw_prv) > eff_policy["max_provenance_records"]:
        raise LadderRungFailure("bound_error", f"provenance_records exceeds max_provenance_records={eff_policy['max_provenance_records']}")

    prv_map: dict[str, dict[str, Any]] = {}
    prv_sem_seen: dict[tuple[str, str, str], str] = {}
    prv_audits: list[dict[str, Any]] = []
    valid_prv_ids: set[str] = set()
    for prv, pv_unsealed, pv_forged in sorted((_validate_provenance(pv, i) for i, pv in enumerate(raw_prv)), key=lambda x: x[0]["provenance_id"]):
        pvid = prv["provenance_id"]
        pv_status = "valid_affirmed"
        if pv_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_provenance_record")
        if pv_forged:
            refusals.append("forged_provenance_seal_refused")
            contradictions.append(f"forged_provenance_seal:{pvid}")
            pv_status = "blocked_forged"
        if eff_rid is not None and prv["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_provenance:{pvid}")
            pv_status = "blocked_cross_run"
        _check_freshness(prv["recorded_at_utc"], f"provenance.{pvid}.recorded_at_utc")
        _scan_text(prv["source_ref"], f"provenance_source:{pvid}")
        _scan_text(prv["note_text"], f"provenance_note:{pvid}")
        if pvid in prv_map:
            duplicate_count += 1
            refusals.append("duplicate_provenance_refused")
            contradictions.append(f"duplicate_provenance:{pvid}")
            continue
        sem_k = (prv["instance_id"], semantic_text_key(prv["source_ref"]), prv["source_digest"].lower())
        if sem_k in prv_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_provenance_refused")
            contradictions.append(f"duplicate_provenance_tuple:{pvid}:{prv_sem_seen[sem_k]}")
            continue
        prv_sem_seen[sem_k] = pvid
        if _is_degenerate_value(prv["source_ref"]) or _is_degenerate_sha256_digest(prv["source_digest"]):
            refusals.append("invalid_provenance_digest_refused")
            contradictions.append(f"invalid_provenance_digest:{pvid}")
            pv_status = "blocked_invalid_digest"
        pv_pol = analyze_closed_polarity(prv["note_text"], role="generic")
        if pv_pol.polarity == "degenerate":
            refusals.append("degenerate_provenance_refused")
            contradictions.append(f"degenerate_provenance_note:{pvid}")
            pv_status = "blocked_degenerate"
        elif pv_pol.polarity == "negated":
            refusals.append("negated_provenance_refused")
            contradictions.append(f"negated_provenance:{pvid}")
            pv_status = "blocked_negated"
        elif pv_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_provenance_polarity")
            caveats.append(f"provenance_polarity:{pvid}:{pv_pol.shape}")
            if pv_status == "valid_affirmed":
                pv_status = "unknown_polarity"
        if not prv["expected_present"] or (exp_prv and pvid not in exp_prv):
            ghost_count += 1
            reasons.append("ghost_provenance_unresolved")
            caveats.append(f"ghost_provenance:{pvid}")
        if pv_status == "valid_affirmed":
            valid_prv_ids.add(pvid)
        prv_map[pvid] = prv
        prv_audits.append(
            {
                "provenance_id": pvid,
                "instance_id": prv["instance_id"],
                "polarity": pv_pol.polarity,
                "status": pv_status,
                "absence_claimable": False,
            }
        )

    if exp_prv and set(prv_map.keys()) != exp_prv:
        reasons.append("provenance_inventory_mismatch")

    # Build ancestor closure per term from taxonomy edges so subclass instances inherit domain properties.
    # broader_edges stores (parent, child).
    _parent_map: dict[str, set[str]] = {}
    for _parent, _child in broader_edges:
        _parent_map.setdefault(_child, set()).add(_parent)

    def _term_ancestors(tid: str) -> set[str]:
        seen: set[str] = {tid}
        stack = [tid]
        while stack:
            cur = stack.pop()
            for par in _parent_map.get(cur, ()):
                if par not in seen:
                    seen.add(par)
                    stack.append(par)
        return seen

    declared_props_by_name: dict[str, list[dict[str, Any]]] = {}
    for _p in prp_map.values():
        declared_props_by_name.setdefault(_norm_key(_p["name"]), []).append(_p)

    # 8. Instances (KG facts).
    raw_ins = [] if instances is None else list(instances)
    if instances is None:
        missing_inv_count += 1
        reasons.append("missing_instances")
    elif len(raw_ins) > eff_policy["max_instances"]:
        raise LadderRungFailure("bound_error", f"instances exceeds max_instances={eff_policy['max_instances']}")

    ins_map: dict[str, dict[str, Any]] = {}
    ins_sem_seen: dict[tuple[str, str], str] = {}
    ins_audits: list[dict[str, Any]] = []
    unbound_instance_ids: list[str] = []
    valid_ins_count = 0
    for ins, i_unsealed, i_forged in sorted((_validate_instance(x, i) for i, x in enumerate(raw_ins)), key=lambda x: x[0]["instance_id"]):
        iid = ins["instance_id"]
        i_status = "valid_provenance_bound"
        if i_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_instance_record")
        if i_forged:
            refusals.append("forged_instance_seal_refused")
            contradictions.append(f"forged_instance_seal:{iid}")
            i_status = "blocked_forged"
        if eff_rid is not None and ins["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_instance:{iid}")
            i_status = "blocked_cross_run"
        _check_freshness(ins["recorded_at_utc"], f"instance.{iid}.recorded_at_utc")
        clean_ilbl = _scan_text(ins["label"], f"instance_label:{iid}")
        for pk, pv in ins["properties_map"].items():
            if type(pv) is str:
                _scan_text(pv, f"instance_prop:{iid}:{pk}")
        if iid in ins_map:
            duplicate_count += 1
            refusals.append("duplicate_instance_refused")
            contradictions.append(f"duplicate_instance:{iid}")
            continue
        sem_k = (ins["class_term_id"], semantic_text_key(ins["label"]))
        if sem_k in ins_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_instance_refused")
            contradictions.append(f"duplicate_instance_tuple:{iid}:{ins_sem_seen[sem_k]}")
            continue
        ins_sem_seen[sem_k] = iid
        if ins["class_term_id"] not in term_map:
            out_of_inventory_count += 1
            refusals.append("instance_class_role_swap_refused")
            contradictions.append(f"instance_unknown_class:{iid}")
            i_status = "blocked_unknown_class"
        if _is_degenerate_value(ins["label"]):
            refusals.append("degenerate_instance_refused")
            contradictions.append(f"degenerate_instance:{iid}")
            i_status = "blocked_degenerate"
        if not ins["properties_map"]:
            refusals.append("empty_instance_properties_refused")
            contradictions.append(f"instance_empty_properties:{iid}")
            i_status = "blocked_empty_properties"
        else:
            allowed_domains = _term_ancestors(ins["class_term_id"])
            for pk, pv in sorted(ins["properties_map"].items()):
                matches = declared_props_by_name.get(_norm_key(pk), [])
                domain_matches = [m for m in matches if m["domain_term_id"] in allowed_domains]
                if not domain_matches:
                    refusals.append("undeclared_instance_property_refused")
                    contradictions.append(f"instance_undeclared_property:{iid}:{pk}")
                    i_status = "blocked_undeclared_property"
                elif pv is not None:
                    vtypes = {_norm_key(m["value_type"]) for m in domain_matches}
                    bad_vt = (
                        ("str" in vtypes and type(pv) is not str and not (vtypes - {"str"}))
                        or ("int" in vtypes and type(pv) is not int and not (vtypes - {"int"}))
                        or ("bool" in vtypes and type(pv) is not bool and not (vtypes - {"bool"}))
                    )
                    if bad_vt:
                        refusals.append("instance_property_type_mismatch_refused")
                        contradictions.append(f"instance_property_type_mismatch:{iid}:{pk}")
                        i_status = "blocked_property_type_mismatch"
        bound_prvs = [
            pvid for pvid in ins["provenance_ids"]
            if pvid in valid_prv_ids and prv_map[pvid]["instance_id"] == iid
        ]
        ins_dt = parse_iso_utc(ins["recorded_at_utc"], f"instance.{iid}.recorded_at_utc")
        for pvid in bound_prvs:
            prv_dt = parse_iso_utc(prv_map[pvid]["recorded_at_utc"], f"provenance.{pvid}.recorded_at_utc")
            if ins_dt < prv_dt:
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"instance_before_provenance:{iid}:{pvid}")
                i_status = "blocked_timestamp_order"
        unknown_prvs = [pvid for pvid in ins["provenance_ids"] if pvid not in prv_map]
        if unknown_prvs:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_provenance_refused")
            contradictions.append(f"instance_unknown_provenance:{iid}")
            i_status = "blocked_unknown_provenance"
        if not ins["provenance_ids"] or not bound_prvs:
            unbound_instance_ids.append(iid)
            gap_ids.append(f"unbound_instance:{iid}")
            reasons.append("instance_missing_provenance_gap")
            if i_status == "valid_provenance_bound":
                i_status = "unbound_provenance"
        if not ins["expected_present"] or (exp_ins and iid not in exp_ins):
            ghost_count += 1
            reasons.append("ghost_instance_unresolved")
            caveats.append(f"ghost_instance:{iid}")
        if i_status == "valid_provenance_bound":
            valid_ins_count += 1
        ins_map[iid] = ins
        ins_audits.append(
            {
                "instance_id": iid,
                "class_term_id": ins["class_term_id"],
                "label": clean_ilbl,
                "valid_provenance_count": len(bound_prvs),
                "status": i_status,
                "absence_claimable": False,
            }
        )

    # Check orphan provenance records pointing to nonexistent instance.
    for pvid in sorted(prv_map):
        if prv_map[pvid]["instance_id"] not in ins_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_instance_refused")
            contradictions.append(f"provenance_unknown_instance:{pvid}")

    if exp_ins and set(ins_map.keys()) != exp_ins:
        reasons.append("instance_inventory_mismatch")
        if (exp_ins - set(ins_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_instances")

    # 9. Guardrail checks.
    raw_chk = [] if guardrail_checks is None else list(guardrail_checks)
    if guardrail_checks is None:
        missing_inv_count += 1
        reasons.append("missing_guardrail_checks")
    elif len(raw_chk) > eff_policy["max_guardrail_checks"]:
        raise LadderRungFailure("bound_error", f"guardrail_checks exceeds max_guardrail_checks={eff_policy['max_guardrail_checks']}")

    chk_map: dict[str, dict[str, Any]] = {}
    chk_sem_seen: dict[tuple[str, str], str] = {}
    chk_audits: list[dict[str, Any]] = []
    unenforced_check_ids: list[str] = []
    valid_chk_count = 0
    for chk, k_unsealed, k_forged in sorted((_validate_check(k, i) for i, k in enumerate(raw_chk)), key=lambda x: x[0]["check_id"]):
        kid = chk["check_id"]
        k_status = "enforced_verified"
        if k_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_check_record")
        if k_forged:
            refusals.append("forged_check_seal_refused")
            contradictions.append(f"forged_check_seal:{kid}")
            k_status = "blocked_forged"
        if eff_rid is not None and chk["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_check:{kid}")
            k_status = "blocked_cross_run"
        _check_freshness(chk["recorded_at_utc"], f"check.{kid}.recorded_at_utc")
        _scan_text(chk["evidence_text"], f"check_evidence:{kid}")
        if kid in chk_map:
            duplicate_count += 1
            refusals.append("duplicate_check_refused")
            contradictions.append(f"duplicate_check:{kid}")
            continue
        ckind = _norm_key(chk["check_kind"])
        sem_k = (chk["constraint_id"], ckind)
        if sem_k in chk_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_check_refused")
            contradictions.append(f"duplicate_check_tuple:{kid}:{chk_sem_seen[sem_k]}")
            continue
        chk_sem_seen[sem_k] = kid
        if ckind not in CHECK_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_check_kind_refused")
            contradictions.append(f"invalid_check_kind:{kid}")
            k_status = "blocked_invalid_kind"
        if chk["constraint_id"] not in con_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_refused")
            contradictions.append(f"check_unknown_constraint:{kid}")
            k_status = "blocked_unknown_constraint"
        elif chk["constraint_id"] in invalid_constraint_ids:
            refusals.append("check_on_invalid_constraint_refused")
            contradictions.append(f"check_targets_invalid_constraint:{kid}")
            k_status = "blocked_invalid_constraint"
        else:
            chk_dt = parse_iso_utc(chk["recorded_at_utc"], f"check.{kid}.recorded_at_utc")
            con_dt = parse_iso_utc(con_map[chk["constraint_id"]]["recorded_at_utc"], f"constraint.{chk['constraint_id']}.recorded_at_utc")
            if chk_dt < con_dt:
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"check_before_constraint:{kid}:{chk['constraint_id']}")
                k_status = "blocked_timestamp_order"
                if kid not in unenforced_check_ids:
                    unenforced_check_ids.append(kid)
        enf_st = _norm_key(chk["enforcement_status"])
        if enf_st not in ENFORCEMENT_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_enforcement_status_refused")
            contradictions.append(f"invalid_enforcement_status:{kid}")
            k_status = "blocked_invalid_status"
        if not chk["enforced"] or enf_st != "enforced":
            unenforced_check_ids.append(kid)
            gap_ids.append(f"unenforced_check:{kid}")
            reasons.append("declared_only_or_unenforced_check_gap")
            if k_status == "enforced_verified":
                k_status = "declared_only" if enf_st == "declared_only" else "unenforced"
        k_pol = analyze_closed_polarity(chk["evidence_text"], role="generic")
        if k_pol.polarity == "degenerate":
            refusals.append("degenerate_check_evidence_refused")
            contradictions.append(f"degenerate_check_evidence:{kid}")
            k_status = "blocked_degenerate"
            if kid not in unenforced_check_ids:
                unenforced_check_ids.append(kid)
        elif k_pol.polarity == "negated":
            refusals.append("negated_check_evidence_refused")
            contradictions.append(f"negated_check_evidence:{kid}")
            k_status = "blocked_negated"
            if kid not in unenforced_check_ids:
                unenforced_check_ids.append(kid)
        elif k_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_check_polarity")
            caveats.append(f"check_polarity:{kid}:{k_pol.shape}")
            if k_status == "enforced_verified":
                k_status = "unknown_polarity"
            if kid not in unenforced_check_ids:
                unenforced_check_ids.append(kid)
        if not chk["expected_present"] or (exp_chk and kid not in exp_chk):
            ghost_count += 1
            reasons.append("ghost_check_unresolved")
            caveats.append(f"ghost_check:{kid}")
        if k_status == "enforced_verified":
            valid_chk_count += 1
        chk_map[kid] = chk
        chk_audits.append(
            {
                "check_id": kid,
                "constraint_id": chk["constraint_id"],
                "check_kind": ckind,
                "enforced": chk["enforced"],
                "enforcement_status": enf_st,
                "polarity": k_pol.polarity,
                "status": k_status,
                "absence_claimable": False,
            }
        )

    if exp_chk and set(chk_map.keys()) != exp_chk:
        reasons.append("check_inventory_mismatch")
        if (exp_chk - set(chk_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_checks")

    # 10. Derive actual ladder rung strictly from shape (cumulative denominators).
    glossary_ok = (
        bool(term_map)
        and len(term_map) >= eff_policy["min_terms_for_glossary"]
        and valid_term_count == len(term_map)
        and not unclassified_term_ids
    )
    taxonomy_ok = (
        glossary_ok
        and bool(rel_map)
        and len(rel_map) >= eff_policy["min_relations_for_taxonomy"]
        and valid_rel_count == len(rel_map)
        and not untyped_relation_ids
        and not taxonomy_cycle
    )
    ontology_ok = (
        taxonomy_ok
        and bool(prp_map)
        and len(prp_map) >= eff_policy["min_properties_for_ontology"]
        and valid_prp_count == len(prp_map)
        and not untyped_property_ids
        and bool(con_map)
        and len(con_map) >= eff_policy["min_constraints_for_ontology"]
        and valid_con_count == len(con_map)
        and not invalid_constraint_ids
    )
    kg_ok = (
        ontology_ok
        and bool(ins_map)
        and len(ins_map) >= eff_policy["min_instances_for_kg"]
        and valid_ins_count == len(ins_map)
        and not unbound_instance_ids
    )
    guardrail_ok = (
        kg_ok
        and bool(chk_map)
        and len(chk_map) >= eff_policy["min_checks_for_guardrail"]
        and valid_chk_count == len(chk_map)
        and not unenforced_check_ids
    )

    rung_satisfaction = {
        "glossary": glossary_ok,
        "taxonomy": taxonomy_ok,
        "ontology": ontology_ok,
        "kg": kg_ok,
        "guardrail": guardrail_ok,
    }
    if guardrail_ok:
        actual_rung = "guardrail"
    elif kg_ok:
        actual_rung = "kg"
    elif ontology_ok:
        actual_rung = "ontology"
    elif taxonomy_ok:
        actual_rung = "taxonomy"
    elif glossary_ok:
        actual_rung = "glossary"
    else:
        actual_rung = "none"
    actual_rank = RUNG_RANKS[actual_rung]

    # 11. Declared count reconciliation across all 8 inventories.
    if inv_rec is not None:
        checks = (
            ("declared_term_count", len(term_map), "term_count_mismatch"),
            ("declared_synonym_count", len(syn_map), "synonym_count_mismatch"),
            ("declared_relation_count", len(rel_map), "relation_count_mismatch"),
            ("declared_property_count", len(prp_map), "property_count_mismatch"),
            ("declared_constraint_count", len(con_map), "constraint_count_mismatch"),
            ("declared_instance_count", len(ins_map), "instance_count_mismatch"),
            ("declared_provenance_count", len(prv_map), "provenance_count_mismatch"),
            ("declared_check_count", len(chk_map), "check_count_mismatch"),
        )
        for key, actual, tag in checks:
            if inv_rec[key] != actual:
                reasons.append(tag)
                if inv_rec[key] < actual or is_whole_claim:
                    refusals.append("denominator_mismatch_refused")
                    contradictions.append(f"{tag}:{inv_rec[key]}!={actual}")

    # 12. Rung claim vs derived shape & demotion honesty.
    demoted = False
    if eff_prev_rung is not None and eff_prev_rung in RUNG_RANKS:
        if actual_rank < RUNG_RANKS[eff_prev_rung]:
            demoted = True
            reasons.append(f"demoted_from_{eff_prev_rung}_to_{actual_rung}")

    if eff_claimed_rung is not None and eff_claimed_rung in RUNG_RANKS:
        claimed_rank = RUNG_RANKS[eff_claimed_rung]
        if claimed_rank > actual_rank:
            refusals.append("stale_higher_rung_label_refused")
            contradictions.append(f"claimed_{eff_claimed_rung}_actual_{actual_rung}")
        elif claimed_rank < actual_rank:
            refusals.append("claimed_rung_hides_higher_shape_refused")
            contradictions.append(f"underclaimed_{eff_claimed_rung}_actual_{actual_rung}")
    if inv_rec is not None and inv_rec["expected_min_rung"] is not None:
        if actual_rank < RUNG_RANKS[inv_rec["expected_min_rung"]]:
            refusals.append("unmet_expected_min_rung_refused")
            contradictions.append(f"actual_{actual_rung}_below_inventory_min_{inv_rec['expected_min_rung']}")
    if eff_kind in _MAX_RUNG_FOR_RECORD_KIND:
        max_kind_rank = _MAX_RUNG_FOR_RECORD_KIND[eff_kind]
        if actual_rank > max_kind_rank or (
            eff_claimed_rung is not None and eff_claimed_rung in RUNG_RANKS and RUNG_RANKS[eff_claimed_rung] > max_kind_rank
        ):
            refusals.append("record_kind_rung_contradiction_refused")
            contradictions.append(f"record_kind_{eff_kind}_contradicts_rung_{eff_claimed_rung or actual_rung}")
    if ref_inv_rec is not None and ref_inv_rec["expected_min_rung"] is not None:
        if actual_rank < RUNG_RANKS[ref_inv_rec["expected_min_rung"]]:
            refusals.append("rung_downgrade_weakening_refused")
            contradictions.append("actual_rung_below_reference_min")

    # Empty gap set honesty check.
    unverified_no_gaps = False
    has_any_gap = bool(gap_ids)
    if eff_no_gaps or (_is_favourable_label(clean_decl_label) and not has_any_gap):
        if has_any_gap:
            refusals.append("false_no_gaps_claim_refused")
            contradictions.append("claimed_no_gaps_with_open_gaps")
        elif (
            inv_rec is None
            or missing_inv_count > 0
            or not term_map
            or any(r.endswith("_inventory_mismatch") or r.endswith("_count_mismatch") for r in reasons)
        ):
            unverified_no_gaps = True
            reasons.append("unknown_unverified_no_gaps")

    # Label-vs-shape contradiction + stale presented current.
    if stale_detected and _is_favourable_label(clean_decl_label):
        refusals.append("stale_audit_presented_current_refused")
        contradictions.append("stale_presented_current")
    if _is_favourable_label(clean_decl_label) and (
        has_any_gap or actual_rung == "none" or (eff_claimed_rung is not None and eff_claimed_rung != actual_rung)
    ):
        refusals.append("favourable_label_contradicts_shape_refused")
        contradictions.append("declared_label_contradicts_rung")

    # 13. Determine verdict strictly from shape.
    has_mismatch = any(r.endswith("_inventory_mismatch") or r.endswith("_count_mismatch") for r in reasons)
    if refusals:
        verdict = "blocked_ladder_rung_violation"
    elif unverified_no_gaps:
        verdict = "unknown_unverified_no_gaps"
    elif not term_map:
        verdict = "unknown_empty_model"
        if "empty_terms" not in reasons:
            reasons.append("empty_terms")
    elif stale_detected:
        verdict = "unknown_stale_audit"
    elif (
        missing_inv_count > 0
        or "whole_scope_missing_reference_inventory" in reasons
        or "label_only_inventory_unverified" in reasons
        or unsealed_count > 0
    ):
        verdict = "unknown_incomplete"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif has_any_gap or has_mismatch or ghost_count > 0:
        verdict = "ladder_rung_partial"
    elif demoted:
        verdict = "ladder_rung_demoted"
    else:
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["ladder_rung_honesty"],
            {
                "inventory": inventory,
                "terms": terms,
                "synonyms": synonyms,
                "taxonomy_relations": taxonomy_relations,
                "typed_properties": typed_properties,
                "constraints": constraints,
                "instances": instances,
                "provenance_records": provenance_records,
                "guardrail_checks": guardrail_checks,
            },
            inventory=inventory if isinstance(inventory, Mapping) else None,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_findings = _rbg_guard_complete(
            surface="ladder_rung_honesty",
            candidate_verdict="ladder_rung_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["ladder_rung_honesty"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_ladder_rung_violation",
        )
        for _rf in _rbg_findings:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    denominator = {
        "term_count": len(term_map),
        "valid_term_count": valid_term_count,
        "synonym_count": len(syn_map),
        "relation_count": len(rel_map),
        "valid_relation_count": valid_rel_count,
        "property_count": len(prp_map),
        "valid_property_count": valid_prp_count,
        "constraint_count": len(con_map),
        "valid_constraint_count": valid_con_count,
        "instance_count": len(ins_map),
        "valid_instance_count": valid_ins_count,
        "provenance_count": len(prv_map),
        "valid_provenance_count": len(valid_prv_ids),
        "check_count": len(chk_map),
        "enforced_check_count": valid_chk_count,
        "rule_count": len(eff_rule_ids),
        "gap_count": len(gap_ids),
        "duplicate_count": duplicate_count,
        "ghost_count": ghost_count,
        "out_of_inventory_count": out_of_inventory_count,
        "unsealed_count": unsealed_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "run-unknown",
        "as_of_utc": eff_as_of_str,
        "verdict": verdict,
        "actual_rung": actual_rung,
        "actual_rung_rank": actual_rank,
        "claimed_rung": eff_claimed_rung,
        "previous_rung": eff_prev_rung,
        "demoted": demoted,
        "ontology_record_kind": eff_kind,
        "policy_hash": compute_policy_hash(eff_policy),
        "policy_defaulted": policy_defaulted,
        "declared_label": clean_decl_label,
        "declared_scope": clean_decl_scope,
        "no_gaps_claimed": eff_no_gaps,
        "inventories_present": {
            "inventory": inv_rec is not None,
            "terms": terms is not None,
            "synonyms": synonyms is not None,
            "taxonomy_relations": taxonomy_relations is not None,
            "typed_properties": typed_properties is not None,
            "constraints": constraints is not None,
            "instances": instances is not None,
            "provenance_records": provenance_records is not None,
            "guardrail_checks": guardrail_checks is not None,
        },
        "rung_satisfaction": rung_satisfaction,
        "term_audits": term_audits,
        "synonym_audits": syn_audits,
        "relation_audits": rel_audits,
        "property_audits": prp_audits,
        "constraint_audits": con_audits,
        "instance_audits": ins_audits,
        "provenance_audits": prv_audits,
        "check_audits": chk_audits,
        "rule_ids": eff_rule_ids,
        "gap_ids": sorted(set(gap_ids)),
        "unclassified_term_ids": sorted(unclassified_term_ids),
        "untyped_relation_ids": sorted(untyped_relation_ids),
        "untyped_property_ids": sorted(untyped_property_ids),
        "invalid_constraint_ids": sorted(set(invalid_constraint_ids)),
        "unbound_instance_ids": sorted(unbound_instance_ids),
        "unenforced_check_ids": sorted(set(unenforced_check_ids)),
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


def verify_ladder_rung_report(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal, shape, and summary consistency; re-derive if ``verify_source`` is supplied."""
    rep = _require_mapping(report, "report")
    _reject_unknown_keys(rep, _ALLOWED_REPORT_KEYS, "report")
    if rep.get("schema") != EVALUATION_SCHEMA:
        raise LadderRungFailure("schema_error", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if rep.get("absence_claimable") is not False:
        raise LadderRungFailure("tamper_error", "absence_claimable must be strictly False")
    raw_seal = rep.get("evaluation_seal")
    if type(raw_seal) is not str or not raw_seal.startswith("lrhrp:"):
        raise LadderRungFailure("tamper_error", "missing or invalid evaluation_seal")
    if raw_seal != compute_evaluation_seal(rep):
        raise LadderRungFailure("tamper_error", "evaluation_seal mismatch (forged report)")

    denom = _require_mapping(rep.get("denominator"), "report.denominator")
    lists = {
        "term_count": rep.get("term_audits"),
        "synonym_count": rep.get("synonym_audits"),
        "relation_count": rep.get("relation_audits"),
        "property_count": rep.get("property_audits"),
        "constraint_count": rep.get("constraint_audits"),
        "instance_count": rep.get("instance_audits"),
        "provenance_count": rep.get("provenance_audits"),
        "check_count": rep.get("check_audits"),
    }
    if not all(isinstance(v, list) for v in lists.values()):
        raise LadderRungFailure("schema_error", "report audit arrays must be lists")
    for k, arr in lists.items():
        if denom.get(k) != len(arr):  # type: ignore[arg-type]
            raise LadderRungFailure("tamper_error", f"report denominator.{k} disagrees with per-item audit list")

    actual_rung = rep.get("actual_rung")
    if actual_rung not in RUNG_RANKS or rep.get("actual_rung_rank") != RUNG_RANKS[actual_rung]:
        raise LadderRungFailure("tamper_error", "report actual_rung/rank inconsistent")

    if rep.get("verdict") == "ladder_rung_complete_verified":
        bad_audit_status = False
        _valid_per_item: dict[str, frozenset[str]] = {
            "term_audits": frozenset({"valid_classified"}),
            "synonym_audits": frozenset({"valid"}),
            "relation_audits": frozenset({"valid_typed"}),
            "property_audits": frozenset({"valid_typed"}),
            "constraint_audits": frozenset({"valid_affirmed"}),
            "instance_audits": frozenset({"valid_provenance_bound"}),
            "provenance_audits": frozenset({"valid_affirmed"}),
            "check_audits": frozenset({"enforced_verified"}),
        }
        for lk, ok_states in _valid_per_item.items():
            for item in rep.get(lk, []):  # type: ignore[union-attr]
                if not isinstance(item, Mapping) or item.get("status") not in ok_states:
                    bad_audit_status = True
                    break
            if bad_audit_status:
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
                or r.startswith("demoted_")
                or r in ("stale_audit_record", "whole_scope_missing_reference_inventory", "label_only_inventory_unverified", "empty_terms", "unknown_unverified_no_gaps")
            )
        ]
        bad_denom = any(
            denom.get(dk, 0) != 0
            for dk in ("gap_count", "duplicate_count", "ghost_count", "out_of_inventory_count", "unsealed_count", "ambiguous_polarity_count")
        )
        if (
            rep.get("refusals")
            or rep.get("gap_ids")
            or rep.get("unclassified_term_ids")
            or rep.get("untyped_relation_ids")
            or rep.get("untyped_property_ids")
            or rep.get("invalid_constraint_ids")
            or rep.get("unbound_instance_ids")
            or rep.get("unenforced_check_ids")
            or rep.get("demoted") is True
            or bad_audit_status
            or bad_reasons
            or bad_denom
            or actual_rung == "none"
            or (rep.get("claimed_rung") is not None and rep.get("claimed_rung") != actual_rung)
        ):
            raise LadderRungFailure("tamper_error", "complete verdict contradicts per-item audit state")

    if verify_source is not None:
        src = _require_mapping(verify_source, "verify_source")
        rederived = evaluate_ladder_rung_honesty(**src)
        if (
            rederived["evaluation_seal"] != raw_seal
            or rederived["verdict"] != rep.get("verdict")
            or rederived["actual_rung"] != actual_rung
            or rederived["denominator"] != denom
        ):
            raise LadderRungFailure("tamper_error", "supplied report disagrees with source-rederived evaluation")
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


def export_ladder_rung_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export verified Onto #3 ladder rung verdicts and counts as KG triples."""
    chk = verify_ladder_rung_report(report, verify_source=verify_source)
    rep = chk["report"]
    subj = f"ladder_rung:{rep['run_id']}"
    denom = rep["denominator"]
    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "lrh_verdict", "object": str(rep["verdict"])},
        {"subject": subj, "predicate": "lrh_actual_rung", "object": str(rep["actual_rung"])},
        {"subject": subj, "predicate": "lrh_actual_rung_rank", "object": str(rep["actual_rung_rank"])},
        {"subject": subj, "predicate": "lrh_claimed_rung", "object": str(rep["claimed_rung"] or "none")},
        {"subject": subj, "predicate": "lrh_demoted", "object": "true" if rep["demoted"] else "false"},
        {"subject": subj, "predicate": "lrh_export_verification", "object": chk["export_verification"]},
        {"subject": subj, "predicate": "lrh_source_binding_verified", "object": "true" if chk["source_binding_verified"] else "false"},
        {"subject": subj, "predicate": "lrh_term_count", "object": str(denom["term_count"])},
        {"subject": subj, "predicate": "lrh_relation_count", "object": str(denom["relation_count"])},
        {"subject": subj, "predicate": "lrh_property_count", "object": str(denom["property_count"])},
        {"subject": subj, "predicate": "lrh_constraint_count", "object": str(denom["constraint_count"])},
        {"subject": subj, "predicate": "lrh_instance_count", "object": str(denom["instance_count"])},
        {"subject": subj, "predicate": "lrh_provenance_count", "object": str(denom["provenance_count"])},
        {"subject": subj, "predicate": "lrh_check_count", "object": str(denom["check_count"])},
        {"subject": subj, "predicate": "lrh_enforced_check_count", "object": str(denom["enforced_check_count"])},
        {"subject": subj, "predicate": "lrh_gap_count", "object": str(denom["gap_count"])},
        {"subject": subj, "predicate": "lrh_policy_hash", "object": str(rep["policy_hash"])},
        {"subject": subj, "predicate": "lrh_absence_claimable", "object": "false"},
    ]
    for gid in rep["gap_ids"]:
        triples.append({"subject": subj, "predicate": "lrh_gap", "object": gid})
    for r in rep["refusals"]:
        triples.append({"subject": subj, "predicate": "lrh_refusal", "object": r})
    return {
        "schema": "compose_core.ladder_rung_kg_triples/1",
        "run_id": rep["run_id"],
        "verdict": rep["verdict"],
        "actual_rung": rep["actual_rung"],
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
        "run_id": rep["run_id"],
        "verdict": rep["verdict"],
        "actual_rung": rep["actual_rung"],
        "claimed_rung": rep["claimed_rung"],
        "demoted": rep["demoted"],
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
    chk = verify_ladder_rung_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "portal_hub")
    base["rung_promotion_verified"] = bool(chk["source_binding_verified"] and rep["verdict"] == "ladder_rung_complete_verified")
    base["gap_count"] = rep["denominator"]["gap_count"]
    base["enforced_check_count"] = rep["denominator"]["enforced_check_count"]
    return base


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_ladder_rung_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "model_gateway")
    base["must_surface_rung_demotion"] = bool(rep["demoted"])
    base["must_surface_gap_notice"] = bool(rep["gap_ids"])
    base["must_quarantine_unverified"] = bool(
        not chk["source_binding_verified"]
        or rep["verdict"] in (
            "blocked_ladder_rung_violation",
            "unknown_incomplete",
            "unknown_unverified_no_gaps",
            "unknown_empty_model",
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
    chk = verify_ladder_rung_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "policy_compile")
    base["policy_hash"] = rep["policy_hash"]
    base["policy_defaulted"] = rep["policy_defaulted"]
    base["refusal_count"] = len(rep["refusals"])
    base["unenforced_check_count"] = len(rep["unenforced_check_ids"])
    base["unbound_instance_count"] = len(rep["unbound_instance_ids"])
    base["secret_shape_hit_count"] = len(rep["secret_shape_hits"])
    return base
