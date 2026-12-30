"""Pure-stdlib Onto #8: Relation-as-entity provenance evaluator (PROV-O shape).

Concept mined from Onto-Explorer / Onto20Q (relations as first-class entities
carrying PROV-O entity/activity/agent provenance, temporal validity, source,
inference derivation, retraction cascades, and temporal conflict honesty).
Our own implementation; zero external dependencies, no code/text copied, offline
records/fixtures only.

Core invariants:
- Every edge record is a first-class entity carrying subject/predicate/object,
  source, agent, activity, provenance_record, learned-at, valid-from/to or
  explicit unknown. Missing provenance demotes to partial/candidate; never
  presented as provenanced or complete.
- Inference-derived edges are labelled ``derived`` with bound ``rule_id`` and
  non-empty ``input_edge_ids`` (acyclic). Never presented as ``observed``.
- Retraction / supersession cascades transitively to every derived edge whose
  inputs include a retracted edge. A retracted edge never reads ``current``.
- Overlapping contradictory edges are named in ``temporal_conflicts``; newest
  never auto-wins.
- Provenance denominator spans ALL deduplicated edges. Duplicate records never
  manufacture provenance, corroboration, or coverage. Subset provenance never
  supports a whole-graph claim.
- 13 tailored inventories reconciled against derived denominators:
  ``edges``, ``terms``, ``sources``, ``agents``, ``activities``,
  ``provenance_records``, ``valid_times``, ``learned_times``,
  ``observed_edges``, ``derived_edges``, ``retractions``,
  ``temporal_conflicts``, ``provenance_denominator``.
- Empty conflict/unknown/retracted/missing-provenance set on a claimed complete
  provenance yields ``unknown_unverified_empty_set`` unless all inventories and
  denominators reconcile.
- Weakening vs ``reference_inventory`` or ``reference_policy`` is blocked
  (dropping edges/provenance/conflicts/retractions, reclassifying
  derived->observed or candidate->provenanced, shrinking edge denominator,
  lowering floors).
- Ontologies are data; rules are edges — ``rules_only`` records are malformed.
- Closed-set polarity via ``_compose.polarity_guard`` with ``strict_affirmed=True``;
  secret-shape scanning via ``_compose.secret_shape_guard``; whole-scope
  synonyms via ``_compose.scope_tokens``; identifier redaction covers IPv6,
  ``localhost:port``, home/Windows paths, hostnames, IPv4, email, SSN, and
  account/user IDs.
- Unkeyed SHA-256 tamper-evident seals (``rpe*:``); verifier re-derives verdicts
  and counts from source records. Seal-only (no-source) exports/projections
  cross-check all summaries against per-item audits and NEVER project
  ``rpe_complete_provenanced`` verbatim.
- ``absence_claimable`` is strictly ``False`` on every verdict, record, audit,
  projection, and KG triple.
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

# ---------------------------------------------------------------------------
# Schemas, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.rpe_policy/1"
INVENTORY_SCHEMA = "compose_core.rpe_inventory/1"
TERM_SCHEMA = "compose_core.rpe_term/1"
SOURCE_SCHEMA = "compose_core.rpe_source/1"
AGENT_SCHEMA = "compose_core.rpe_agent/1"
ACTIVITY_SCHEMA = "compose_core.rpe_activity/1"
PROVENANCE_RECORD_SCHEMA = "compose_core.rpe_provenance_record/1"
VALID_TIME_SCHEMA = "compose_core.rpe_valid_time/1"
LEARNED_TIME_SCHEMA = "compose_core.rpe_learned_time/1"
EDGE_SCHEMA = "compose_core.rpe_edge/1"
RETRACTION_SCHEMA = "compose_core.rpe_retraction/1"
TEMPORAL_CONFLICT_SCHEMA = "compose_core.rpe_temporal_conflict/1"
EVALUATION_SCHEMA = "compose_core.rpe_report/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_prov_o_sparql_store",
    "live_onto_explorer_edge_fetch",
    "live_temporal_stream_ingestor",
    "live_federated_retraction_broker",
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and fixtures only; live PROV-O SPARQL stores, live Onto-Explorer edge fetches, live temporal stream ingestors, and live federated retraction brokers are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (rpe*:) provide tamper-evidence over recorded inputs, not cryptographic authentication or human identity attestation.",
    "Secret-shape scanning delegates to _compose.secret_shape_guard (pattern names only, never echoing raw secret values); closed-set polarity delegates to _compose.polarity_guard with strict_affirmed=True on positive claim/provenance texts.",
    "absence_claimable is strictly False on every verdict, record, audit, projection, and KG triple; empty conflict/retraction/missing-provenance sets never prove universal provenance, and unknown is never safe, provenanced, observed, absent, unrestricted, or complete.",
)

ONTOLOGY_RECORD_KINDS: frozenset[str] = frozenset({"ontology_data", "vocabulary_data", "kg_data", "rules_only"})
TERM_ROLES: frozenset[str] = frozenset({"subject", "predicate", "object", "entity"})
EDGE_KINDS: frozenset[str] = frozenset({"observed", "derived", "candidate"})
LIFECYCLE_STATES: frozenset[str] = frozenset({"current", "retracted", "superseded"})
VALIDITY_MODES: frozenset[str] = frozenset({"bounded", "explicit_unknown", "expired"})
CONFLICT_DISPOSITIONS: frozenset[str] = frozenset({"named_unresolved", "deferred_review", "resolved_retracted"})
SOURCE_KINDS: frozenset[str] = frozenset({"primary_document", "structured_dataset", "curated_ledger", "sensor_record", "inference_engine"})
AGENT_KINDS: frozenset[str] = frozenset({"human_curator", "automated_extractor", "inference_rule_agent", "review_board"})
ACTIVITY_KINDS: frozenset[str] = frozenset({"extraction", "curation", "inference_derivation", "verification", "retraction_action"})

_EDGE_KIND_ALIASES: dict[str, str] = {
    "observed": "observed",
    "asserted": "observed",
    "direct_observed": "observed",
    "derived": "derived",
    "inferred": "derived",
    "entailed": "derived",
    "candidate": "candidate",
    "unprovenanced": "candidate",
}
_LIFECYCLE_ALIASES: dict[str, str] = {
    "current": "current",
    "active": "current",
    "retracted": "retracted",
    "withdrawn": "retracted",
    "superseded": "superseded",
    "replaced": "superseded",
}
_VALIDITY_MODE_ALIASES: dict[str, str] = {
    "bounded": "bounded",
    "interval": "bounded",
    "explicit_unknown": "explicit_unknown",
    "unknown": "explicit_unknown",
    "expired": "expired",
    "lapsed": "expired",
}

_EVIDENCE_BY_LABEL_SET: frozenset[str] = frozenset(
    {
        "none", "skip", "skipped", "todo", "tbd", "na", "n_a", "null", "nil",
        "declared_done", "declareddone", "done", "ok", "pass", "verified", "auto",
        "inferred", "no_conflicts", "all_provenanced", "nothing_retracted", "safe", "clean",
    }
)

_WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "whole_graph", "wholegraph", "entire_graph", "entiregraph", "full_graph", "fullgraph",
        "all_edges", "alledges", "all_relations", "allrelations", "whole_fleet", "wholefleet",
        "entire_fleet", "entirefleet", "whole_ontology", "wholeontology", "entire_ontology",
        "entireontology", "complete_graph", "completegraph", "all_provenance", "allprovenance",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete", "completed", "complete_verified", "complete_provenanced",
        "rpe_complete", "rpe_complete_provenanced", "all_provenanced", "allprovenanced",
        "all_edges_provenanced", "alledgesprovenanced", "provenanced", "observed",
        "clean", "clean_graph", "cleangraph", "no_conflicts", "noconflicts",
        "nothing_retracted", "nothingretracted", "no_gaps", "nogaps", "verified",
        "safe", "unrestricted", "pass", "passed", "ok", "done", "declared_done",
        "declareddone", "approved", "current",
    }
)

_ABSENCE_CLAIM_RE = re.compile(
    r"\b(?:no\s+conflicts?\s+exist(?:s)?|all\s+edges\s+provenanced|nothing\s+retracted|"
    r"zero\s+conflicts?\s+anywhere|universally\s+provenanced|provably\s+complete|absence\s+proven)\b",
    re.IGNORECASE,
)

# Extra factual domain words permitted inside strict closed-set polarity checks
# (strictly factual PROV-O / temporal nouns & verbs; NO hedges, modals, or minimizers).
_RPE_EXTRA_AFFIRMED_TERMS: tuple[str, ...] = (
    "agent", "agents", "activity", "activities", "learned", "validity",
    "interval", "bounded", "retracted", "retraction", "retractions",
    "cascaded", "cascade", "cascades", "supersedes", "superseded",
    "provenanced", "unprovenanced", "extractor", "extraction", "curation",
    "curator", "curated", "derivation", "asserted", "observation",
    "observations", "observed", "inferred", "entailed", "predicate",
    "predicates", "functional", "symmetric", "inverse", "directed",
    "timestamped", "time", "times", "start", "end", "overlap",
    "overlaps", "overlapping", "pair", "pairs", "newest", "oldest",
    "current", "historical", "lifecycle", "state", "linked", "links",
    "carries", "carrying", "attributed", "generated", "associated",
)

_MAX_COUNT_CEILING = 10000
_MAX_AGE_SECONDS_CEILING = 31536000
_MIN_AGE_SECONDS_FLOOR = 60
_REDACTED_LABEL = "[redacted]"

_CLEAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-:/#]{0,191}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_GENERIC_AGENT_ID_RE = re.compile(
    r"^(?:subject|agent|actor|reviewer|curator|editor|author|owner|operator|steward|verifier|extractor|rule|case)-[a-z0-9][a-z0-9_\-]*$",
    re.IGNORECASE,
)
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

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_full_prov_o": True,
    "require_temporal_validity": True,
    "require_derived_rule_binding": True,
    "require_retraction_cascade": True,
    "require_named_conflicts": True,
    "allow_candidate_as_provenanced": False,
    "allow_derived_as_observed": False,
    "allow_newest_auto_wins": False,
    "allow_retracted_as_current": False,
    "allow_subset_as_whole_graph": False,
    "allow_rules_only": False,
    "allow_absence_claim": False,
    "min_edges": 1,
    "min_provenance_denominator": 1,
    "max_edges": 5000,
    "max_terms": 5000,
    "max_sources": 2000,
    "max_agents": 2000,
    "max_activities": 2000,
    "max_provenance_records": 5000,
    "max_time_records": 5000,
    "max_retractions": 2000,
    "max_conflicts": 2000,
    "max_age_seconds": 86400,
}

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
_REQUIRED_TRUE_POLICY_KEYS: tuple[str, ...] = (
    "require_full_prov_o",
    "require_temporal_validity",
    "require_derived_rule_binding",
    "require_retraction_cascade",
    "require_named_conflicts",
)
_REQUIRED_FALSE_POLICY_KEYS: tuple[str, ...] = (
    "allow_candidate_as_provenanced",
    "allow_derived_as_observed",
    "allow_newest_auto_wins",
    "allow_retracted_as_current",
    "allow_subset_as_whole_graph",
    "allow_rules_only",
    "allow_absence_claim",
)

_ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "audit_id",
        "inventory_label",
        "recorded_at_utc",
        "expected_edge_ids",
        "expected_term_ids",
        "expected_source_ids",
        "expected_agent_ids",
        "expected_activity_ids",
        "expected_provenance_ids",
        "expected_valid_time_ids",
        "expected_learned_time_ids",
        "expected_observed_edge_ids",
        "expected_derived_edge_ids",
        "expected_retraction_ids",
        "expected_conflict_ids",
        "expected_provenance_denominator",
        "declared_edge_count",
        "declared_term_count",
        "declared_source_count",
        "declared_agent_count",
        "declared_activity_count",
        "declared_provenance_count",
        "declared_valid_time_count",
        "declared_learned_time_count",
        "declared_observed_edge_count",
        "declared_derived_edge_count",
        "declared_retraction_count",
        "declared_conflict_count",
        "edge_kind_map",
        "provenance_status_map",
        "functional_predicate_ids",
        "inventory_seal",
    }
)
_ALLOWED_TERM_KEYS: frozenset[str] = frozenset(
    {
        "schema", "term_id", "audit_id", "role", "label", "iri",
        "functional", "inverse_of", "recorded_at_utc", "expected_present", "term_seal",
    }
)
_ALLOWED_SOURCE_KEYS: frozenset[str] = frozenset(
    {
        "schema", "source_id", "audit_id", "source_kind", "label", "locator",
        "recorded_at_utc", "expected_present", "source_seal",
    }
)
_ALLOWED_AGENT_KEYS: frozenset[str] = frozenset(
    {
        "schema", "agent_id", "audit_id", "agent_kind", "label",
        "recorded_at_utc", "expected_present", "agent_seal",
    }
)
_ALLOWED_ACTIVITY_KEYS: frozenset[str] = frozenset(
    {
        "schema", "activity_id", "audit_id", "activity_kind", "agent_id", "label",
        "performed_at_utc", "expected_present", "activity_seal",
    }
)
_ALLOWED_PROVENANCE_RECORD_KEYS: frozenset[str] = frozenset(
    {
        "schema", "provenance_id", "audit_id", "edge_id", "source_id", "agent_id",
        "activity_id", "polarity_text", "recorded_at_utc", "expected_present",
        "provenance_seal",
    }
)
_ALLOWED_VALID_TIME_KEYS: frozenset[str] = frozenset(
    {
        "schema", "valid_time_id", "audit_id", "edge_id", "validity_mode",
        "valid_from_utc", "valid_to_utc", "recorded_at_utc", "expected_present",
        "valid_time_seal",
    }
)
_ALLOWED_LEARNED_TIME_KEYS: frozenset[str] = frozenset(
    {
        "schema", "learned_time_id", "audit_id", "edge_id", "learned_at_utc",
        "recorded_at_utc", "expected_present", "learned_time_seal",
    }
)
_ALLOWED_EDGE_KEYS: frozenset[str] = frozenset(
    {
        "schema", "edge_id", "audit_id", "subject_ref", "predicate_ref", "object_ref",
        "edge_kind", "presented_as_observed", "claimed_provenanced", "lifecycle_state",
        "source_id", "agent_id", "activity_id", "provenance_id",
        "valid_time_id", "learned_time_id", "learned_at_utc",
        "valid_from_utc", "valid_to_utc", "validity_mode",
        "rule_id", "input_edge_ids", "supersedes_edge_id",
        "polarity_text", "recorded_at_utc", "expected_present", "edge_seal",
    }
)
_ALLOWED_RETRACTION_KEYS: frozenset[str] = frozenset(
    {
        "schema", "retraction_id", "audit_id", "edge_id", "retracted_by_agent_id",
        "activity_id", "cascaded_from_edge_id", "reason_text",
        "retracted_at_utc", "expected_present", "retraction_seal",
    }
)
_ALLOWED_CONFLICT_KEYS: frozenset[str] = frozenset(
    {
        "schema", "conflict_id", "audit_id", "edge_id_a", "edge_id_b",
        "predicate_ref", "overlap_from_utc", "overlap_to_utc", "disposition",
        "newest_auto_wins", "winning_edge_id", "reason_text",
        "recorded_at_utc", "expected_present", "conflict_seal",
    }
)
_ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema", "audit_id", "as_of_utc", "ontology_record_kind", "rule_ids",
        "verdict", "absence_claimable", "declared_label", "declared_scope",
        "coverage_denominator", "denominator", "edge_kind_counts", "lifecycle_counts",
        "provenanced_edge_ids", "partial_edge_ids", "candidate_edge_ids",
        "unknown_validity_edge_ids", "expired_edge_ids", "retracted_edge_ids",
        "cascaded_retraction_edge_ids", "conflict_ids",
        "edge_audits", "retraction_audits", "conflict_audits",
        "reasons", "refusals", "contradictions", "caveats",
        "redacted_fields", "secret_hits", "policy_defaulted", "policy",
        "report_seal",
    }
)


class RelationProvenanceEntityFailure(ValueError):
    """Structured failure raised on schema, policy, bound, or tamper violations."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------------------
# Strict helpers, canonicalization, seals
# ---------------------------------------------------------------------------


def _norm_key(raw: str) -> str:
    return re.sub(r"[\s\-]+", "_", _pg_normalize_surface(raw)).strip("_")


def canonical_edge_kind(raw: str) -> str:
    nk = _norm_key(raw)
    return _EDGE_KIND_ALIASES.get(nk, nk)


def canonical_lifecycle_state(raw: str) -> str:
    nk = _norm_key(raw)
    return _LIFECYCLE_ALIASES.get(nk, nk)


def canonical_validity_mode(raw: str) -> str:
    nk = _norm_key(raw)
    return _VALIDITY_MODE_ALIASES.get(nk, nk)


def canonical_term_id(raw: str) -> str:
    """Normalize spelling/case/IRI variants for metamorphic equivalence checks."""
    s = raw.strip()
    if s.lower().startswith("urn:") or "://" in s:
        return s.lower().rstrip("/")
    return s.lower()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _seal(prefix: str, payload: Mapping[str, Any]) -> str:
    return f"{prefix}:{_sha256_hex(_canonical_json(payload))}"


def _strip_key(rec: Mapping[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in rec.items() if k != key}


def _require_mapping(val: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(val, Mapping):
        raise RelationProvenanceEntityFailure("schema_error", f"{label} must be a mapping")
    return val


def _reject_unknown_keys(m: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = sorted(str(k) for k in m.keys() if k not in allowed)
    if extra:
        raise RelationProvenanceEntityFailure("schema_error", f"{label} has unknown keys: {extra}")


def _require_strict_bool(val: Any, label: str) -> bool:
    if type(val) is not bool:
        raise RelationProvenanceEntityFailure("schema_error", f"{label} must be a strict bool")
    return val


def _require_strict_int(val: Any, label: str, *, lo: int, hi: int) -> int:
    if type(val) is not int:
        raise RelationProvenanceEntityFailure("bound_error", f"{label} must be a strict int")
    if val < lo or val > hi:
        raise RelationProvenanceEntityFailure("bound_error", f"{label} out of bounds [{lo}, {hi}]")
    return val


def _require_opt_strict_int(val: Any, label: str, *, lo: int, hi: int) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, label, lo=lo, hi=hi)


def _require_text(val: Any, label: str, *, max_len: int = 512) -> str:
    if type(val) is not str:
        raise RelationProvenanceEntityFailure("schema_error", f"{label} must be a string")
    if not val.strip():
        raise RelationProvenanceEntityFailure("schema_error", f"{label} must be non-empty")
    if len(val) > max_len:
        raise RelationProvenanceEntityFailure("bound_error", f"{label} exceeds max_len={max_len}")
    return val


def _require_opt_text(val: Any, label: str, *, max_len: int = 512) -> str | None:
    if val is None:
        return None
    return _require_text(val, label, max_len=max_len)


def _require_clean_id(val: Any, label: str) -> str:
    s = _require_text(val, label, max_len=192).strip()
    if not _CLEAN_ID_RE.match(s):
        raise RelationProvenanceEntityFailure("schema_error", f"{label} invalid identifier shape")
    return s


def _require_opt_clean_id(val: Any, label: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, label)


def _require_clean_id_list(val: Any, label: str, *, max_len: int = _MAX_COUNT_CEILING) -> list[str]:
    if not isinstance(val, (list, tuple)):
        raise RelationProvenanceEntityFailure("schema_error", f"{label} must be a sequence")
    if len(val) > max_len:
        raise RelationProvenanceEntityFailure("bound_error", f"{label} exceeds max_len={max_len}")
    return [_require_clean_id(x, f"{label}[{i}]") for i, x in enumerate(val)]


def _require_str_map(val: Any, label: str, *, max_len: int = _MAX_COUNT_CEILING) -> dict[str, str]:
    m = _require_mapping(val, label)
    if len(m) > max_len:
        raise RelationProvenanceEntityFailure("bound_error", f"{label} exceeds max_len={max_len}")
    return {
        _require_clean_id(k, f"{label}.key"): _require_text(v, f"{label}[{k}]", max_len=64)
        for k, v in m.items()
    }


def parse_iso_utc(raw: Any, label: str) -> datetime:
    if type(raw) is not str or not _ISO_UTC_RE.match(raw):
        raise RelationProvenanceEntityFailure("schema_error", f"{label} must be ISO-8601 UTC ending with Z")
    s = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise RelationProvenanceEntityFailure("schema_error", f"{label} invalid UTC timestamp") from exc
    return dt.astimezone(timezone.utc)


def _opt_parse_iso_utc(raw: Any, label: str) -> datetime | None:
    if raw is None:
        return None
    return parse_iso_utc(raw, label)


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


def _is_whole_scope(raw: str | None) -> bool:
    if raw is None:
        return False
    if is_fleet_whole_scope(raw):
        return True
    nk = _norm_key(raw)
    comp = re.sub(r"[^a-z0-9]", "", raw.lower())
    return nk in _WHOLE_SCOPE_TOKENS or comp in _WHOLE_SCOPE_TOKENS


def _is_favourable_label(raw: str | None) -> bool:
    if raw is None:
        return False
    nk = _norm_key(raw)
    comp = re.sub(r"[^a-z0-9]", "", raw.lower())
    return nk in FAVOURABLE_LABELS or comp in FAVOURABLE_LABELS


def _reject_float_or_nan(val: Any, label: str) -> None:
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        raise RelationProvenanceEntityFailure("bound_error", f"{label} must not be NaN/Infinity")


def _intervals_overlap(
    start_a: datetime | None,
    end_a: datetime | None,
    start_b: datetime | None,
    end_b: datetime | None,
) -> bool:
    """Return True when two valid-time intervals overlap (open ends treated conservatively as unbounded)."""
    if start_a is not None and end_b is not None and end_b < start_a:
        return False
    if start_b is not None and end_a is not None and end_a < start_b:
        return False
    return True


def _polarity_check(text: str) -> Any:
    return analyze_closed_polarity(
        text,
        role="generic",
        extra_allowed_terms=_RPE_EXTRA_AFFIRMED_TERMS,
        strict_affirmed=True,
    )


# ---------------------------------------------------------------------------
# Seal computers (unkeyed SHA-256 tamper-evidence)
# ---------------------------------------------------------------------------


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpeinv", _strip_key(rec, "inventory_seal"))


def compute_term_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpetrm", _strip_key(rec, "term_seal"))


def compute_source_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpesrc", _strip_key(rec, "source_seal"))


def compute_agent_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpeagt", _strip_key(rec, "agent_seal"))


def compute_activity_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpeact", _strip_key(rec, "activity_seal"))


def compute_provenance_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpeprv", _strip_key(rec, "provenance_seal"))


def compute_valid_time_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpevt", _strip_key(rec, "valid_time_seal"))


def compute_learned_time_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpelt", _strip_key(rec, "learned_time_seal"))


def compute_edge_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpeedg", _strip_key(rec, "edge_seal"))


def compute_retraction_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rperet", _strip_key(rec, "retraction_seal"))


def compute_conflict_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rpecnf", _strip_key(rec, "conflict_seal"))


def compute_report_seal(rec: Mapping[str, Any]) -> str:
    return _seal("rperp", _strip_key(rec, "report_seal"))


def _check_seal(rec: Mapping[str, Any], seal_key: str, fn: Any) -> tuple[bool, bool]:
    """Return ``(unsealed, forged)``. Never raises raw ``KeyError``."""
    if seal_key not in rec or rec[seal_key] is None:
        return True, False
    val = rec[seal_key]
    if type(val) is not str:
        return False, True
    return False, (val != fn(rec))


# ---------------------------------------------------------------------------
# Policy validation & floor enforcement
# ---------------------------------------------------------------------------


def _validate_policy_dict(pol: Mapping[str, Any], label: str) -> dict[str, Any]:
    _reject_unknown_keys(pol, _ALLOWED_POLICY_KEYS, label)
    if "schema" in pol and pol["schema"] != POLICY_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{label}.schema must be {POLICY_SCHEMA!r}")
    for rk in _REQUIRED_TRUE_POLICY_KEYS:
        if rk in pol and not _require_strict_bool(pol[rk], f"{label}.{rk}"):
            raise RelationProvenanceEntityFailure("policy_error", f"{label}.{rk} cannot be disabled")
    for fk in _REQUIRED_FALSE_POLICY_KEYS:
        if fk in pol and _require_strict_bool(pol[fk], f"{label}.{fk}"):
            raise RelationProvenanceEntityFailure("policy_error", f"{label}.{fk} cannot be enabled")
    out = dict(DEFAULT_POLICY)
    out["min_edges"] = _require_strict_int(pol.get("min_edges", DEFAULT_POLICY["min_edges"]), f"{label}.min_edges", lo=1, hi=_MAX_COUNT_CEILING)
    out["min_provenance_denominator"] = _require_strict_int(
        pol.get("min_provenance_denominator", DEFAULT_POLICY["min_provenance_denominator"]),
        f"{label}.min_provenance_denominator",
        lo=1,
        hi=_MAX_COUNT_CEILING,
    )
    for bk in (
        "max_edges", "max_terms", "max_sources", "max_agents", "max_activities",
        "max_provenance_records", "max_time_records", "max_retractions", "max_conflicts",
    ):
        raw_b = pol.get(bk, DEFAULT_POLICY[bk])
        _reject_float_or_nan(raw_b, f"{label}.{bk}")
        out[bk] = _require_strict_int(raw_b, f"{label}.{bk}", lo=1, hi=_MAX_COUNT_CEILING)
    raw_age = pol.get("max_age_seconds", DEFAULT_POLICY["max_age_seconds"])
    _reject_float_or_nan(raw_age, f"{label}.max_age_seconds")
    out["max_age_seconds"] = _require_strict_int(raw_age, f"{label}.max_age_seconds", lo=_MIN_AGE_SECONDS_FLOOR, hi=_MAX_AGE_SECONDS_CEILING)
    return out


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    if policy is None:
        return dict(DEFAULT_POLICY), True
    return _validate_policy_dict(_require_mapping(policy, "policy"), "policy"), False


# ---------------------------------------------------------------------------
# Record builders (sealed, deterministic, strict)
# ---------------------------------------------------------------------------


def build_inventory_record(
    *,
    inventory_id: str,
    audit_id: str,
    recorded_at_utc: str,
    expected_edge_ids: Sequence[str] = (),
    expected_term_ids: Sequence[str] = (),
    expected_source_ids: Sequence[str] = (),
    expected_agent_ids: Sequence[str] = (),
    expected_activity_ids: Sequence[str] = (),
    expected_provenance_ids: Sequence[str] = (),
    expected_valid_time_ids: Sequence[str] = (),
    expected_learned_time_ids: Sequence[str] = (),
    expected_observed_edge_ids: Sequence[str] = (),
    expected_derived_edge_ids: Sequence[str] = (),
    expected_retraction_ids: Sequence[str] = (),
    expected_conflict_ids: Sequence[str] = (),
    expected_provenance_denominator: int | None = None,
    edge_kind_map: Mapping[str, str] | None = None,
    provenance_status_map: Mapping[str, str] | None = None,
    functional_predicate_ids: Sequence[str] | None = None,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    edg_ids = sorted(set(_require_clean_id_list(list(expected_edge_ids), "expected_edge_ids")))
    trm_ids = sorted(set(_require_clean_id_list(list(expected_term_ids), "expected_term_ids")))
    src_ids = sorted(set(_require_clean_id_list(list(expected_source_ids), "expected_source_ids")))
    agt_ids = sorted(set(_require_clean_id_list(list(expected_agent_ids), "expected_agent_ids")))
    act_ids = sorted(set(_require_clean_id_list(list(expected_activity_ids), "expected_activity_ids")))
    prv_ids = sorted(set(_require_clean_id_list(list(expected_provenance_ids), "expected_provenance_ids")))
    vt_ids = sorted(set(_require_clean_id_list(list(expected_valid_time_ids), "expected_valid_time_ids")))
    lt_ids = sorted(set(_require_clean_id_list(list(expected_learned_time_ids), "expected_learned_time_ids")))
    obs_ids = sorted(set(_require_clean_id_list(list(expected_observed_edge_ids), "expected_observed_edge_ids")))
    der_ids = sorted(set(_require_clean_id_list(list(expected_derived_edge_ids), "expected_derived_edge_ids")))
    ret_ids = sorted(set(_require_clean_id_list(list(expected_retraction_ids), "expected_retraction_ids")))
    cnf_ids = sorted(set(_require_clean_id_list(list(expected_conflict_ids), "expected_conflict_ids")))
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "inventory_label": _require_opt_text(inventory_label, "inventory_label", max_len=128),
        "recorded_at_utc": recorded_at_utc,
        "expected_edge_ids": edg_ids,
        "expected_term_ids": trm_ids,
        "expected_source_ids": src_ids,
        "expected_agent_ids": agt_ids,
        "expected_activity_ids": act_ids,
        "expected_provenance_ids": prv_ids,
        "expected_valid_time_ids": vt_ids,
        "expected_learned_time_ids": lt_ids,
        "expected_observed_edge_ids": obs_ids,
        "expected_derived_edge_ids": der_ids,
        "expected_retraction_ids": ret_ids,
        "expected_conflict_ids": cnf_ids,
        "expected_provenance_denominator": (
            _require_strict_int(expected_provenance_denominator, "expected_provenance_denominator", lo=1, hi=_MAX_COUNT_CEILING)
            if expected_provenance_denominator is not None
            else (len(edg_ids) if edg_ids else None)
        ),
        "declared_edge_count": len(edg_ids),
        "declared_term_count": len(trm_ids),
        "declared_source_count": len(src_ids),
        "declared_agent_count": len(agt_ids),
        "declared_activity_count": len(act_ids),
        "declared_provenance_count": len(prv_ids),
        "declared_valid_time_count": len(vt_ids),
        "declared_learned_time_count": len(lt_ids),
        "declared_observed_edge_count": len(obs_ids),
        "declared_derived_edge_count": len(der_ids),
        "declared_retraction_count": len(ret_ids),
        "declared_conflict_count": len(cnf_ids),
    }
    if edge_kind_map is not None:
        rec["edge_kind_map"] = dict(sorted(_require_str_map(edge_kind_map, "edge_kind_map").items()))
    if provenance_status_map is not None:
        rec["provenance_status_map"] = dict(sorted(_require_str_map(provenance_status_map, "provenance_status_map").items()))
    if functional_predicate_ids is not None:
        rec["functional_predicate_ids"] = sorted(set(_require_clean_id_list(list(functional_predicate_ids), "functional_predicate_ids")))
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_term_record(
    *,
    term_id: str,
    audit_id: str,
    role: str,
    label: str,
    recorded_at_utc: str,
    iri: str | None = None,
    functional: bool = False,
    inverse_of: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": TERM_SCHEMA,
        "term_id": _require_clean_id(term_id, "term_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "role": _require_text(role, "role", max_len=32),
        "label": _require_text(label, "label", max_len=128),
        "iri": _require_opt_clean_id(iri, "iri"),
        "functional": _require_strict_bool(functional, "functional"),
        "inverse_of": _require_opt_clean_id(inverse_of, "inverse_of"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["term_seal"] = compute_term_seal(rec)
    return rec


def build_source_record(
    *,
    source_id: str,
    audit_id: str,
    source_kind: str,
    label: str,
    recorded_at_utc: str,
    locator: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": SOURCE_SCHEMA,
        "source_id": _require_clean_id(source_id, "source_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "source_kind": _require_text(source_kind, "source_kind", max_len=64),
        "label": _require_text(label, "label", max_len=128),
        "locator": _require_opt_text(locator, "locator", max_len=256),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["source_seal"] = compute_source_seal(rec)
    return rec


def build_agent_record(
    *,
    agent_id: str,
    audit_id: str,
    agent_kind: str,
    label: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": AGENT_SCHEMA,
        "agent_id": _require_clean_id(agent_id, "agent_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "agent_kind": _require_text(agent_kind, "agent_kind", max_len=64),
        "label": _require_text(label, "label", max_len=128),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["agent_seal"] = compute_agent_seal(rec)
    return rec


def build_activity_record(
    *,
    activity_id: str,
    audit_id: str,
    activity_kind: str,
    agent_id: str,
    label: str,
    performed_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(performed_at_utc, "performed_at_utc")
    rec: dict[str, Any] = {
        "schema": ACTIVITY_SCHEMA,
        "activity_id": _require_clean_id(activity_id, "activity_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "activity_kind": _require_text(activity_kind, "activity_kind", max_len=64),
        "agent_id": _require_clean_id(agent_id, "agent_id"),
        "label": _require_text(label, "label", max_len=128),
        "performed_at_utc": performed_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["activity_seal"] = compute_activity_seal(rec)
    return rec


def build_provenance_record(
    *,
    provenance_id: str,
    audit_id: str,
    edge_id: str,
    source_id: str,
    agent_id: str,
    activity_id: str,
    recorded_at_utc: str,
    polarity_text: str = "Edge provenance verified and bound to declared source, agent, and activity.",
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": PROVENANCE_RECORD_SCHEMA,
        "provenance_id": _require_clean_id(provenance_id, "provenance_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "edge_id": _require_clean_id(edge_id, "edge_id"),
        "source_id": _require_clean_id(source_id, "source_id"),
        "agent_id": _require_clean_id(agent_id, "agent_id"),
        "activity_id": _require_clean_id(activity_id, "activity_id"),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["provenance_seal"] = compute_provenance_seal(rec)
    return rec


def build_valid_time_record(
    *,
    valid_time_id: str,
    audit_id: str,
    edge_id: str,
    validity_mode: str,
    recorded_at_utc: str,
    valid_from_utc: str | None = None,
    valid_to_utc: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    _opt_parse_iso_utc(valid_from_utc, "valid_from_utc")
    _opt_parse_iso_utc(valid_to_utc, "valid_to_utc")
    rec: dict[str, Any] = {
        "schema": VALID_TIME_SCHEMA,
        "valid_time_id": _require_clean_id(valid_time_id, "valid_time_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "edge_id": _require_clean_id(edge_id, "edge_id"),
        "validity_mode": _require_text(validity_mode, "validity_mode", max_len=32),
        "valid_from_utc": valid_from_utc,
        "valid_to_utc": valid_to_utc,
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["valid_time_seal"] = compute_valid_time_seal(rec)
    return rec


def build_learned_time_record(
    *,
    learned_time_id: str,
    audit_id: str,
    edge_id: str,
    learned_at_utc: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(learned_at_utc, "learned_at_utc")
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": LEARNED_TIME_SCHEMA,
        "learned_time_id": _require_clean_id(learned_time_id, "learned_time_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "edge_id": _require_clean_id(edge_id, "edge_id"),
        "learned_at_utc": learned_at_utc,
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["learned_time_seal"] = compute_learned_time_seal(rec)
    return rec


def build_edge_record(
    *,
    edge_id: str,
    audit_id: str,
    subject_ref: str,
    predicate_ref: str,
    object_ref: str,
    edge_kind: str,
    lifecycle_state: str,
    recorded_at_utc: str,
    source_id: str | None = None,
    agent_id: str | None = None,
    activity_id: str | None = None,
    provenance_id: str | None = None,
    valid_time_id: str | None = None,
    learned_time_id: str | None = None,
    learned_at_utc: str | None = None,
    valid_from_utc: str | None = None,
    valid_to_utc: str | None = None,
    validity_mode: str = "bounded",
    rule_id: str | None = None,
    input_edge_ids: Sequence[str] = (),
    supersedes_edge_id: str | None = None,
    presented_as_observed: bool = False,
    claimed_provenanced: bool = False,
    polarity_text: str = "Relation edge verified and bound to declared provenance.",
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    _opt_parse_iso_utc(learned_at_utc, "learned_at_utc")
    _opt_parse_iso_utc(valid_from_utc, "valid_from_utc")
    _opt_parse_iso_utc(valid_to_utc, "valid_to_utc")
    rec: dict[str, Any] = {
        "schema": EDGE_SCHEMA,
        "edge_id": _require_clean_id(edge_id, "edge_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "subject_ref": _require_clean_id(subject_ref, "subject_ref"),
        "predicate_ref": _require_clean_id(predicate_ref, "predicate_ref"),
        "object_ref": _require_clean_id(object_ref, "object_ref"),
        "edge_kind": _require_text(edge_kind, "edge_kind", max_len=32),
        "presented_as_observed": _require_strict_bool(presented_as_observed, "presented_as_observed"),
        "claimed_provenanced": _require_strict_bool(claimed_provenanced, "claimed_provenanced"),
        "lifecycle_state": _require_text(lifecycle_state, "lifecycle_state", max_len=32),
        "source_id": _require_opt_clean_id(source_id, "source_id"),
        "agent_id": _require_opt_clean_id(agent_id, "agent_id"),
        "activity_id": _require_opt_clean_id(activity_id, "activity_id"),
        "provenance_id": _require_opt_clean_id(provenance_id, "provenance_id"),
        "valid_time_id": _require_opt_clean_id(valid_time_id, "valid_time_id"),
        "learned_time_id": _require_opt_clean_id(learned_time_id, "learned_time_id"),
        "learned_at_utc": learned_at_utc,
        "valid_from_utc": valid_from_utc,
        "valid_to_utc": valid_to_utc,
        "validity_mode": _require_text(validity_mode, "validity_mode", max_len=32),
        "rule_id": _require_opt_clean_id(rule_id, "rule_id"),
        "input_edge_ids": _require_clean_id_list(list(input_edge_ids), "input_edge_ids"),
        "supersedes_edge_id": _require_opt_clean_id(supersedes_edge_id, "supersedes_edge_id"),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["edge_seal"] = compute_edge_seal(rec)
    return rec


def build_retraction_record(
    *,
    retraction_id: str,
    audit_id: str,
    edge_id: str,
    retracted_by_agent_id: str,
    activity_id: str,
    reason_text: str,
    retracted_at_utc: str,
    cascaded_from_edge_id: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(retracted_at_utc, "retracted_at_utc")
    rec: dict[str, Any] = {
        "schema": RETRACTION_SCHEMA,
        "retraction_id": _require_clean_id(retraction_id, "retraction_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "edge_id": _require_clean_id(edge_id, "edge_id"),
        "retracted_by_agent_id": _require_clean_id(retracted_by_agent_id, "retracted_by_agent_id"),
        "activity_id": _require_clean_id(activity_id, "activity_id"),
        "cascaded_from_edge_id": _require_opt_clean_id(cascaded_from_edge_id, "cascaded_from_edge_id"),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "retracted_at_utc": retracted_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["retraction_seal"] = compute_retraction_seal(rec)
    return rec


def build_temporal_conflict_record(
    *,
    conflict_id: str,
    audit_id: str,
    edge_id_a: str,
    edge_id_b: str,
    predicate_ref: str,
    overlap_from_utc: str,
    overlap_to_utc: str,
    disposition: str,
    reason_text: str,
    recorded_at_utc: str,
    newest_auto_wins: bool = False,
    winning_edge_id: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(overlap_from_utc, "overlap_from_utc")
    parse_iso_utc(overlap_to_utc, "overlap_to_utc")
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": TEMPORAL_CONFLICT_SCHEMA,
        "conflict_id": _require_clean_id(conflict_id, "conflict_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "edge_id_a": _require_clean_id(edge_id_a, "edge_id_a"),
        "edge_id_b": _require_clean_id(edge_id_b, "edge_id_b"),
        "predicate_ref": _require_clean_id(predicate_ref, "predicate_ref"),
        "overlap_from_utc": overlap_from_utc,
        "overlap_to_utc": overlap_to_utc,
        "disposition": _require_text(disposition, "disposition", max_len=64),
        "newest_auto_wins": _require_strict_bool(newest_auto_wins, "newest_auto_wins"),
        "winning_edge_id": _require_opt_clean_id(winning_edge_id, "winning_edge_id"),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["conflict_seal"] = compute_conflict_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Strict validators
# ---------------------------------------------------------------------------


def _validate_inventory(raw: Any, label: str) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, label)
    _reject_unknown_keys(m, _ALLOWED_INVENTORY_KEYS, label)
    if m.get("schema") != INVENTORY_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{label}.schema must be {INVENTORY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{label}.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(m.get("inventory_id"), f"{label}.inventory_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{label}.audit_id"),
        "inventory_label": _require_opt_text(m.get("inventory_label"), f"{label}.inventory_label", max_len=128),
        "recorded_at_utc": m["recorded_at_utc"],
    }
    for ek in (
        "expected_edge_ids", "expected_term_ids", "expected_source_ids",
        "expected_agent_ids", "expected_activity_ids", "expected_provenance_ids",
        "expected_valid_time_ids", "expected_learned_time_ids",
        "expected_observed_edge_ids", "expected_derived_edge_ids",
        "expected_retraction_ids", "expected_conflict_ids",
    ):
        rec[ek] = _require_clean_id_list(m.get(ek, []), f"{label}.{ek}")
    for ck in (
        "declared_edge_count", "declared_term_count", "declared_source_count",
        "declared_agent_count", "declared_activity_count", "declared_provenance_count",
        "declared_valid_time_count", "declared_learned_time_count",
        "declared_observed_edge_count", "declared_derived_edge_count",
        "declared_retraction_count", "declared_conflict_count",
    ):
        rec[ck] = _require_strict_int(m.get(ck, 0), f"{label}.{ck}", lo=0, hi=_MAX_COUNT_CEILING)
    rec["expected_provenance_denominator"] = _require_opt_strict_int(
        m.get("expected_provenance_denominator"), f"{label}.expected_provenance_denominator", lo=1, hi=_MAX_COUNT_CEILING
    )
    if "edge_kind_map" in m:
        rec["edge_kind_map"] = _require_str_map(m.get("edge_kind_map"), f"{label}.edge_kind_map")
    if "provenance_status_map" in m:
        rec["provenance_status_map"] = _require_str_map(m.get("provenance_status_map"), f"{label}.provenance_status_map")
    if "functional_predicate_ids" in m:
        rec["functional_predicate_ids"] = _require_clean_id_list(m.get("functional_predicate_ids"), f"{label}.functional_predicate_ids")
    unsealed, forged = _check_seal(m, "inventory_seal", compute_inventory_seal)
    return rec, unsealed, forged


def _validate_term(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"terms[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_TERM_KEYS, lbl)
    if m.get("schema") != TERM_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {TERM_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": TERM_SCHEMA,
        "term_id": _require_clean_id(m.get("term_id"), f"{lbl}.term_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "role": _require_text(m.get("role"), f"{lbl}.role", max_len=32),
        "label": _require_text(m.get("label"), f"{lbl}.label", max_len=128),
        "iri": _require_opt_clean_id(m.get("iri"), f"{lbl}.iri"),
        "functional": _require_strict_bool(m.get("functional", False), f"{lbl}.functional"),
        "inverse_of": _require_opt_clean_id(m.get("inverse_of"), f"{lbl}.inverse_of"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "term_seal", compute_term_seal)
    return rec, unsealed, forged


def _validate_source(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"sources[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_SOURCE_KEYS, lbl)
    if m.get("schema") != SOURCE_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {SOURCE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": SOURCE_SCHEMA,
        "source_id": _require_clean_id(m.get("source_id"), f"{lbl}.source_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "source_kind": _require_text(m.get("source_kind"), f"{lbl}.source_kind", max_len=64),
        "label": _require_text(m.get("label"), f"{lbl}.label", max_len=128),
        "locator": _require_opt_text(m.get("locator"), f"{lbl}.locator", max_len=256),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "source_seal", compute_source_seal)
    return rec, unsealed, forged


def _validate_agent(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"agents[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_AGENT_KEYS, lbl)
    if m.get("schema") != AGENT_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {AGENT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": AGENT_SCHEMA,
        "agent_id": _require_clean_id(m.get("agent_id"), f"{lbl}.agent_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "agent_kind": _require_text(m.get("agent_kind"), f"{lbl}.agent_kind", max_len=64),
        "label": _require_text(m.get("label"), f"{lbl}.label", max_len=128),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "agent_seal", compute_agent_seal)
    return rec, unsealed, forged


def _validate_activity(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"activities[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_ACTIVITY_KEYS, lbl)
    if m.get("schema") != ACTIVITY_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {ACTIVITY_SCHEMA!r}")
    parse_iso_utc(m.get("performed_at_utc"), f"{lbl}.performed_at_utc")
    rec = {
        "schema": ACTIVITY_SCHEMA,
        "activity_id": _require_clean_id(m.get("activity_id"), f"{lbl}.activity_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "activity_kind": _require_text(m.get("activity_kind"), f"{lbl}.activity_kind", max_len=64),
        "agent_id": _require_clean_id(m.get("agent_id"), f"{lbl}.agent_id"),
        "label": _require_text(m.get("label"), f"{lbl}.label", max_len=128),
        "performed_at_utc": m["performed_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "activity_seal", compute_activity_seal)
    return rec, unsealed, forged


def _validate_provenance_record(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"provenance_records[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_PROVENANCE_RECORD_KEYS, lbl)
    if m.get("schema") != PROVENANCE_RECORD_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {PROVENANCE_RECORD_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": PROVENANCE_RECORD_SCHEMA,
        "provenance_id": _require_clean_id(m.get("provenance_id"), f"{lbl}.provenance_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "edge_id": _require_clean_id(m.get("edge_id"), f"{lbl}.edge_id"),
        "source_id": _require_clean_id(m.get("source_id"), f"{lbl}.source_id"),
        "agent_id": _require_clean_id(m.get("agent_id"), f"{lbl}.agent_id"),
        "activity_id": _require_clean_id(m.get("activity_id"), f"{lbl}.activity_id"),
        "polarity_text": _require_text(m.get("polarity_text"), f"{lbl}.polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "provenance_seal", compute_provenance_seal)
    return rec, unsealed, forged


def _validate_valid_time(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"valid_times[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_VALID_TIME_KEYS, lbl)
    if m.get("schema") != VALID_TIME_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {VALID_TIME_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    _opt_parse_iso_utc(m.get("valid_from_utc"), f"{lbl}.valid_from_utc")
    _opt_parse_iso_utc(m.get("valid_to_utc"), f"{lbl}.valid_to_utc")
    rec = {
        "schema": VALID_TIME_SCHEMA,
        "valid_time_id": _require_clean_id(m.get("valid_time_id"), f"{lbl}.valid_time_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "edge_id": _require_clean_id(m.get("edge_id"), f"{lbl}.edge_id"),
        "validity_mode": _require_text(m.get("validity_mode"), f"{lbl}.validity_mode", max_len=32),
        "valid_from_utc": m.get("valid_from_utc"),
        "valid_to_utc": m.get("valid_to_utc"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "valid_time_seal", compute_valid_time_seal)
    return rec, unsealed, forged


def _validate_learned_time(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"learned_times[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_LEARNED_TIME_KEYS, lbl)
    if m.get("schema") != LEARNED_TIME_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {LEARNED_TIME_SCHEMA!r}")
    parse_iso_utc(m.get("learned_at_utc"), f"{lbl}.learned_at_utc")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": LEARNED_TIME_SCHEMA,
        "learned_time_id": _require_clean_id(m.get("learned_time_id"), f"{lbl}.learned_time_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "edge_id": _require_clean_id(m.get("edge_id"), f"{lbl}.edge_id"),
        "learned_at_utc": m["learned_at_utc"],
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "learned_time_seal", compute_learned_time_seal)
    return rec, unsealed, forged


def _validate_edge(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"edges[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_EDGE_KEYS, lbl)
    if m.get("schema") != EDGE_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {EDGE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    _opt_parse_iso_utc(m.get("learned_at_utc"), f"{lbl}.learned_at_utc")
    _opt_parse_iso_utc(m.get("valid_from_utc"), f"{lbl}.valid_from_utc")
    _opt_parse_iso_utc(m.get("valid_to_utc"), f"{lbl}.valid_to_utc")
    rec = {
        "schema": EDGE_SCHEMA,
        "edge_id": _require_clean_id(m.get("edge_id"), f"{lbl}.edge_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "subject_ref": _require_clean_id(m.get("subject_ref"), f"{lbl}.subject_ref"),
        "predicate_ref": _require_clean_id(m.get("predicate_ref"), f"{lbl}.predicate_ref"),
        "object_ref": _require_clean_id(m.get("object_ref"), f"{lbl}.object_ref"),
        "edge_kind": _require_text(m.get("edge_kind"), f"{lbl}.edge_kind", max_len=32),
        "presented_as_observed": _require_strict_bool(m.get("presented_as_observed", False), f"{lbl}.presented_as_observed"),
        "claimed_provenanced": _require_strict_bool(m.get("claimed_provenanced", False), f"{lbl}.claimed_provenanced"),
        "lifecycle_state": _require_text(m.get("lifecycle_state"), f"{lbl}.lifecycle_state", max_len=32),
        "source_id": _require_opt_clean_id(m.get("source_id"), f"{lbl}.source_id"),
        "agent_id": _require_opt_clean_id(m.get("agent_id"), f"{lbl}.agent_id"),
        "activity_id": _require_opt_clean_id(m.get("activity_id"), f"{lbl}.activity_id"),
        "provenance_id": _require_opt_clean_id(m.get("provenance_id"), f"{lbl}.provenance_id"),
        "valid_time_id": _require_opt_clean_id(m.get("valid_time_id"), f"{lbl}.valid_time_id"),
        "learned_time_id": _require_opt_clean_id(m.get("learned_time_id"), f"{lbl}.learned_time_id"),
        "learned_at_utc": m.get("learned_at_utc"),
        "valid_from_utc": m.get("valid_from_utc"),
        "valid_to_utc": m.get("valid_to_utc"),
        "validity_mode": _require_text(m.get("validity_mode", "bounded"), f"{lbl}.validity_mode", max_len=32),
        "rule_id": _require_opt_clean_id(m.get("rule_id"), f"{lbl}.rule_id"),
        "input_edge_ids": _require_clean_id_list(m.get("input_edge_ids", []), f"{lbl}.input_edge_ids"),
        "supersedes_edge_id": _require_opt_clean_id(m.get("supersedes_edge_id"), f"{lbl}.supersedes_edge_id"),
        "polarity_text": _require_text(m.get("polarity_text"), f"{lbl}.polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "edge_seal", compute_edge_seal)
    return rec, unsealed, forged


def _validate_retraction(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"retractions[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_RETRACTION_KEYS, lbl)
    if m.get("schema") != RETRACTION_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {RETRACTION_SCHEMA!r}")
    parse_iso_utc(m.get("retracted_at_utc"), f"{lbl}.retracted_at_utc")
    rec = {
        "schema": RETRACTION_SCHEMA,
        "retraction_id": _require_clean_id(m.get("retraction_id"), f"{lbl}.retraction_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "edge_id": _require_clean_id(m.get("edge_id"), f"{lbl}.edge_id"),
        "retracted_by_agent_id": _require_clean_id(m.get("retracted_by_agent_id"), f"{lbl}.retracted_by_agent_id"),
        "activity_id": _require_clean_id(m.get("activity_id"), f"{lbl}.activity_id"),
        "cascaded_from_edge_id": _require_opt_clean_id(m.get("cascaded_from_edge_id"), f"{lbl}.cascaded_from_edge_id"),
        "reason_text": _require_text(m.get("reason_text"), f"{lbl}.reason_text", max_len=512),
        "retracted_at_utc": m["retracted_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "retraction_seal", compute_retraction_seal)
    return rec, unsealed, forged


def _validate_conflict(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"temporal_conflicts[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_CONFLICT_KEYS, lbl)
    if m.get("schema") != TEMPORAL_CONFLICT_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"{lbl}.schema must be {TEMPORAL_CONFLICT_SCHEMA!r}")
    parse_iso_utc(m.get("overlap_from_utc"), f"{lbl}.overlap_from_utc")
    parse_iso_utc(m.get("overlap_to_utc"), f"{lbl}.overlap_to_utc")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": TEMPORAL_CONFLICT_SCHEMA,
        "conflict_id": _require_clean_id(m.get("conflict_id"), f"{lbl}.conflict_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "edge_id_a": _require_clean_id(m.get("edge_id_a"), f"{lbl}.edge_id_a"),
        "edge_id_b": _require_clean_id(m.get("edge_id_b"), f"{lbl}.edge_id_b"),
        "predicate_ref": _require_clean_id(m.get("predicate_ref"), f"{lbl}.predicate_ref"),
        "overlap_from_utc": m["overlap_from_utc"],
        "overlap_to_utc": m["overlap_to_utc"],
        "disposition": _require_text(m.get("disposition"), f"{lbl}.disposition", max_len=64),
        "newest_auto_wins": _require_strict_bool(m.get("newest_auto_wins", False), f"{lbl}.newest_auto_wins"),
        "winning_edge_id": _require_opt_clean_id(m.get("winning_edge_id"), f"{lbl}.winning_edge_id"),
        "reason_text": _require_text(m.get("reason_text"), f"{lbl}.reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "conflict_seal", compute_conflict_seal)
    return rec, unsealed, forged


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_relation_provenance(
    *,
    audit_id: str | None = None,
    ontology_record_kind: str = "ontology_data",
    rule_ids: Sequence[str] = (),
    inventory: Mapping[str, Any] | None = None,
    terms: Sequence[Mapping[str, Any]] | None = None,
    sources: Sequence[Mapping[str, Any]] | None = None,
    agents: Sequence[Mapping[str, Any]] | None = None,
    activities: Sequence[Mapping[str, Any]] | None = None,
    provenance_records: Sequence[Mapping[str, Any]] | None = None,
    valid_times: Sequence[Mapping[str, Any]] | None = None,
    learned_times: Sequence[Mapping[str, Any]] | None = None,
    edges: Sequence[Mapping[str, Any]] | None = None,
    retractions: Sequence[Mapping[str, Any]] | None = None,
    temporal_conflicts: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    no_conflicts_claimed: bool = False,
) -> dict[str, Any]:
    eff_policy, policy_defaulted = validate_policy(policy)
    eff_no_cnf = _require_strict_bool(no_conflicts_claimed, "no_conflicts_claimed")
    eff_aid = _require_opt_clean_id(audit_id, "audit_id")
    eff_kind = _norm_key(_require_text(ontology_record_kind, "ontology_record_kind", max_len=64))
    eff_rule_ids = sorted(set(_require_clean_id_list(list(rule_ids), "rule_ids")))
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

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

    if reference_policy is not None:
        ref_pol, _ = validate_policy(reference_policy)
        for bk in ("min_edges", "min_provenance_denominator"):
            if eff_policy[bk] < ref_pol[bk]:
                refusals.append("policy_weakened_refused")
                contradictions.append(f"policy_floor_lowered:{bk}")
        if eff_policy["max_age_seconds"] > ref_pol["max_age_seconds"]:
            refusals.append("policy_weakened_refused")
            contradictions.append("policy_max_age_widened")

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
        if _ABSENCE_CLAIM_RE.search(txt):
            refusals.append("absence_claim_refused")
            contradictions.append(f"global_absence_claim:{tag}")
        return txt

    def _check_freshness(ts_str: str, tag: str) -> None:
        nonlocal stale_detected
        if as_of_dt is None:
            return
        dt = parse_iso_utc(ts_str, tag)
        age = (as_of_dt - dt).total_seconds()
        if age < -300:
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_ts:{tag}")
        elif age > eff_policy["max_age_seconds"]:
            stale_detected = True
            reasons.append("stale_record_age_exceeded")

    def _check_owner(rec_aid: str, tag: str) -> bool:
        nonlocal eff_aid
        if eff_aid is None:
            eff_aid = rec_aid
            return True
        if rec_aid != eff_aid:
            refusals.append("cross_audit_record_refused")
            contradictions.append(f"cross_audit:{tag}")
            return False
        return True

    clean_decl_label = _scan_text(_require_opt_text(declared_label, "declared_label", max_len=128), "declared_label")
    clean_decl_scope = _scan_text(_require_opt_text(declared_scope, "declared_scope", max_len=128), "declared_scope")
    is_whole_claim = _is_whole_scope(clean_decl_scope)

    if eff_kind not in ONTOLOGY_RECORD_KINDS:
        out_of_inventory_count += 1
        refusals.append("out_of_inventory_ontology_kind_refused")
        contradictions.append("invalid_ontology_record_kind")
    elif eff_kind == "rules_only":
        refusals.append("rules_only_ontology_malformed_refused")
        contradictions.append("rules_only_ontology_malformed")

    # 1. Inventory & reference_inventory weakening guard.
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
        _check_owner(inv_rec["audit_id"], "inventory")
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
                ("expected_edge_ids", "inventory_weakened_dropped_edges_refused"),
                ("expected_term_ids", "inventory_weakened_dropped_terms_refused"),
                ("expected_source_ids", "inventory_weakened_dropped_sources_refused"),
                ("expected_agent_ids", "inventory_weakened_dropped_agents_refused"),
                ("expected_activity_ids", "inventory_weakened_dropped_activities_refused"),
                ("expected_provenance_ids", "inventory_weakened_dropped_provenance_refused"),
                ("expected_valid_time_ids", "inventory_weakened_dropped_valid_times_refused"),
                ("expected_learned_time_ids", "inventory_weakened_dropped_learned_times_refused"),
                ("expected_observed_edge_ids", "inventory_weakened_dropped_observed_refused"),
                ("expected_derived_edge_ids", "inventory_weakened_dropped_derived_refused"),
                ("expected_retraction_ids", "inventory_weakened_dropped_retractions_refused"),
                ("expected_conflict_ids", "inventory_weakened_dropped_conflicts_refused"),
            ):
                if set(ref_inv_rec[exp_key]) - set(inv_rec[exp_key]):
                    refusals.append(ref_tag)
                    contradictions.append(f"weakened_{exp_key}_vs_reference")
            if ref_inv_rec["expected_provenance_denominator"] is not None:
                if (
                    inv_rec["expected_provenance_denominator"] is None
                    or inv_rec["expected_provenance_denominator"] < ref_inv_rec["expected_provenance_denominator"]
                ):
                    refusals.append("provenance_denominator_weakened_refused")
                    contradictions.append("provenance_denominator_shrunk_vs_reference")
            ref_ekm = ref_inv_rec.get("edge_kind_map") or {}
            cur_ekm = inv_rec.get("edge_kind_map") or {}
            for eid_k, ref_k in ref_ekm.items():
                cur_k = cur_ekm.get(eid_k)
                if cur_k is None:
                    refusals.append("inventory_weakened_dropped_edges_refused")
                    contradictions.append(f"dropped_edge_kind_map:{eid_k}")
                elif canonical_edge_kind(ref_k) == "derived" and canonical_edge_kind(cur_k) == "observed":
                    refusals.append("derived_presented_observed_refused")
                    contradictions.append(f"reclassified_derived_to_observed:{eid_k}")
            ref_psm = ref_inv_rec.get("provenance_status_map") or {}
            cur_psm = inv_rec.get("provenance_status_map") or {}
            for eid_p, ref_p in ref_psm.items():
                cur_p = cur_psm.get(eid_p)
                if _norm_key(ref_p) in ("candidate", "partial") and cur_p is not None and _norm_key(cur_p) == "provenanced":
                    refusals.append("candidate_claimed_provenanced_refused")
                    contradictions.append(f"reclassified_candidate_to_provenanced:{eid_p}")
    elif is_whole_claim:
        reasons.append("whole_scope_missing_reference_inventory")

    exp_edg = set(inv_rec["expected_edge_ids"]) if inv_rec else set()
    exp_trm = set(inv_rec["expected_term_ids"]) if inv_rec else set()
    exp_src = set(inv_rec["expected_source_ids"]) if inv_rec else set()
    exp_agt = set(inv_rec["expected_agent_ids"]) if inv_rec else set()
    exp_act = set(inv_rec["expected_activity_ids"]) if inv_rec else set()
    exp_prv = set(inv_rec["expected_provenance_ids"]) if inv_rec else set()
    exp_vt = set(inv_rec["expected_valid_time_ids"]) if inv_rec else set()
    exp_lt = set(inv_rec["expected_learned_time_ids"]) if inv_rec else set()
    exp_obs = set(inv_rec["expected_observed_edge_ids"]) if inv_rec else set()
    exp_der = set(inv_rec["expected_derived_edge_ids"]) if inv_rec else set()
    exp_ret = set(inv_rec["expected_retraction_ids"]) if inv_rec else set()
    exp_cnf = set(inv_rec["expected_conflict_ids"]) if inv_rec else set()
    func_preds: set[str] = set()
    if inv_rec is not None and "functional_predicate_ids" in inv_rec:
        func_preds.update(inv_rec["functional_predicate_ids"])
    if ref_inv_rec is not None and "functional_predicate_ids" in ref_inv_rec:
        func_preds.update(ref_inv_rec["functional_predicate_ids"])

    if inv_rec is not None and not exp_edg and _is_favourable_label(inv_rec["inventory_label"]):
        reasons.append("label_only_inventory_unverified")

    # 2. Terms inventory (subject / predicate / object).
    raw_trm = [] if terms is None else list(terms)
    if terms is None:
        missing_inv_count += 1
        reasons.append("missing_terms")
    elif len(raw_trm) > eff_policy["max_terms"]:
        raise RelationProvenanceEntityFailure("bound_error", "terms exceeds max_terms")
    trm_map: dict[str, dict[str, Any]] = {}
    trm_canon_map: dict[str, str] = {}
    for trec, t_unsealed, t_forged in sorted((_validate_term(x, i) for i, x in enumerate(raw_trm)), key=lambda x: x[0]["term_id"]):
        tid = trec["term_id"]
        if t_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_term_record")
        if t_forged:
            refusals.append("forged_term_seal_refused")
            contradictions.append(f"forged_term_seal:{tid}")
        _check_owner(trec["audit_id"], f"term:{tid}")
        _check_freshness(trec["recorded_at_utc"], f"term.{tid}.recorded_at_utc")
        _scan_text(trec["label"], f"term_label:{tid}")
        if tid in trm_map:
            duplicate_count += 1
            refusals.append("duplicate_term_refused")
            contradictions.append(f"duplicate_term:{tid}")
            continue
        if _norm_key(trec["role"]) not in TERM_ROLES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_role_refused")
            contradictions.append(f"invalid_term_role:{tid}")
        if _is_degenerate_value(trec["label"]):
            refusals.append("degenerate_term_refused")
            contradictions.append(f"degenerate_term_label:{tid}")
        if trec["functional"]:
            func_preds.add(tid)
        if not trec["expected_present"] or (exp_trm and tid not in exp_trm):
            ghost_count += 1
            reasons.append("ghost_term_unresolved")
            caveats.append(f"ghost_term:{tid}")
        trm_map[tid] = trec
        trm_canon_map[canonical_term_id(tid)] = tid
        if trec["iri"] is not None:
            trm_canon_map[canonical_term_id(trec["iri"])] = tid
    if exp_trm and set(trm_map.keys()) != exp_trm:
        reasons.append("term_inventory_mismatch")

    def _resolve_term(raw_ref: str) -> str | None:
        if raw_ref in trm_map:
            return raw_ref
        return trm_canon_map.get(canonical_term_id(raw_ref))

    # 3. Sources inventory.
    raw_src = [] if sources is None else list(sources)
    if sources is None:
        missing_inv_count += 1
        reasons.append("missing_sources")
    elif len(raw_src) > eff_policy["max_sources"]:
        raise RelationProvenanceEntityFailure("bound_error", "sources exceeds max_sources")
    src_map: dict[str, dict[str, Any]] = {}
    for srec, s_unsealed, s_forged in sorted((_validate_source(x, i) for i, x in enumerate(raw_src)), key=lambda x: x[0]["source_id"]):
        sid = srec["source_id"]
        if s_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_source_record")
        if s_forged:
            refusals.append("forged_source_seal_refused")
            contradictions.append(f"forged_source_seal:{sid}")
        _check_owner(srec["audit_id"], f"source:{sid}")
        _check_freshness(srec["recorded_at_utc"], f"source.{sid}.recorded_at_utc")
        _scan_text(srec["label"], f"source_label:{sid}")
        _scan_text(srec["locator"], f"source_locator:{sid}")
        if sid in src_map:
            duplicate_count += 1
            refusals.append("duplicate_source_refused")
            contradictions.append(f"duplicate_source:{sid}")
            continue
        if _norm_key(srec["source_kind"]) not in SOURCE_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_source_kind_refused")
            contradictions.append(f"invalid_source_kind:{sid}")
        if _is_degenerate_value(srec["label"]):
            refusals.append("degenerate_source_refused")
            contradictions.append(f"degenerate_source_label:{sid}")
        if not srec["expected_present"] or (exp_src and sid not in exp_src):
            ghost_count += 1
            reasons.append("ghost_source_unresolved")
            caveats.append(f"ghost_source:{sid}")
        src_map[sid] = srec
    if exp_src and set(src_map.keys()) != exp_src:
        reasons.append("source_inventory_mismatch")

    # 4. Agents inventory.
    raw_agt = [] if agents is None else list(agents)
    if agents is None:
        missing_inv_count += 1
        reasons.append("missing_agents")
    elif len(raw_agt) > eff_policy["max_agents"]:
        raise RelationProvenanceEntityFailure("bound_error", "agents exceeds max_agents")
    agt_map: dict[str, dict[str, Any]] = {}
    for arec, a_unsealed, a_forged in sorted((_validate_agent(x, i) for i, x in enumerate(raw_agt)), key=lambda x: x[0]["agent_id"]):
        aid = arec["agent_id"]
        if a_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_agent_record")
        if a_forged:
            refusals.append("forged_agent_seal_refused")
            contradictions.append(f"forged_agent_seal:{aid}")
        _check_owner(arec["audit_id"], f"agent:{aid}")
        _check_freshness(arec["recorded_at_utc"], f"agent.{aid}.recorded_at_utc")
        _scan_text(arec["label"], f"agent_label:{aid}")
        if aid in agt_map:
            duplicate_count += 1
            refusals.append("duplicate_agent_refused")
            contradictions.append(f"duplicate_agent:{aid}")
            continue
        if _norm_key(arec["agent_kind"]) not in AGENT_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_agent_kind_refused")
            contradictions.append(f"invalid_agent_kind:{aid}")
        if _is_degenerate_value(arec["label"]):
            refusals.append("degenerate_agent_refused")
            contradictions.append(f"degenerate_agent_label:{aid}")
        if not arec["expected_present"] or (exp_agt and aid not in exp_agt):
            ghost_count += 1
            reasons.append("ghost_agent_unresolved")
            caveats.append(f"ghost_agent:{aid}")
        agt_map[aid] = arec
    if exp_agt and set(agt_map.keys()) != exp_agt:
        reasons.append("agent_inventory_mismatch")

    # 5. Activities inventory.
    raw_act = [] if activities is None else list(activities)
    if activities is None:
        missing_inv_count += 1
        reasons.append("missing_activities")
    elif len(raw_act) > eff_policy["max_activities"]:
        raise RelationProvenanceEntityFailure("bound_error", "activities exceeds max_activities")
    act_map: dict[str, dict[str, Any]] = {}
    for acrec, ac_unsealed, ac_forged in sorted((_validate_activity(x, i) for i, x in enumerate(raw_act)), key=lambda x: x[0]["activity_id"]):
        acid = acrec["activity_id"]
        if ac_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_activity_record")
        if ac_forged:
            refusals.append("forged_activity_seal_refused")
            contradictions.append(f"forged_activity_seal:{acid}")
        _check_owner(acrec["audit_id"], f"activity:{acid}")
        _check_freshness(acrec["performed_at_utc"], f"activity.{acid}.performed_at_utc")
        _scan_text(acrec["label"], f"activity_label:{acid}")
        if acid in act_map:
            duplicate_count += 1
            refusals.append("duplicate_activity_refused")
            contradictions.append(f"duplicate_activity:{acid}")
            continue
        if _norm_key(acrec["activity_kind"]) not in ACTIVITY_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_activity_kind_refused")
            contradictions.append(f"invalid_activity_kind:{acid}")
        if acrec["agent_id"] not in agt_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_agent_ref_refused")
            contradictions.append(f"activity_unknown_agent:{acid}")
        if not acrec["expected_present"] or (exp_act and acid not in exp_act):
            ghost_count += 1
            reasons.append("ghost_activity_unresolved")
            caveats.append(f"ghost_activity:{acid}")
        act_map[acid] = acrec
    if exp_act and set(act_map.keys()) != exp_act:
        reasons.append("activity_inventory_mismatch")

    # 6. Provenance records inventory.
    raw_prv = [] if provenance_records is None else list(provenance_records)
    if provenance_records is None:
        missing_inv_count += 1
        reasons.append("missing_provenance_records")
    elif len(raw_prv) > eff_policy["max_provenance_records"]:
        raise RelationProvenanceEntityFailure("bound_error", "provenance_records exceeds max_provenance_records")
    prv_map: dict[str, dict[str, Any]] = {}
    prv_bad_ids: set[str] = set()
    for prec, p_unsealed, p_forged in sorted((_validate_provenance_record(x, i) for i, x in enumerate(raw_prv)), key=lambda x: x[0]["provenance_id"]):
        pid = prec["provenance_id"]
        if p_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_provenance_record")
        if p_forged:
            prv_bad_ids.add(pid)
            refusals.append("forged_provenance_seal_refused")
            contradictions.append(f"forged_provenance_seal:{pid}")
        _check_owner(prec["audit_id"], f"provenance:{pid}")
        _check_freshness(prec["recorded_at_utc"], f"provenance.{pid}.recorded_at_utc")
        _scan_text(prec["polarity_text"], f"provenance_polarity:{pid}")
        if pid in prv_map:
            duplicate_count += 1
            refusals.append("duplicate_provenance_refused")
            contradictions.append(f"duplicate_provenance:{pid}")
            continue
        if prec["source_id"] not in src_map:
            prv_bad_ids.add(pid)
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_source_ref_refused")
            contradictions.append(f"provenance_unknown_source:{pid}")
        if prec["agent_id"] not in agt_map:
            prv_bad_ids.add(pid)
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_agent_ref_refused")
            contradictions.append(f"provenance_unknown_agent:{pid}")
        if prec["activity_id"] not in act_map:
            prv_bad_ids.add(pid)
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_activity_ref_refused")
            contradictions.append(f"provenance_unknown_activity:{pid}")
        elif act_map[prec["activity_id"]]["agent_id"] != prec["agent_id"]:
            prv_bad_ids.add(pid)
            refusals.append("provenance_agent_activity_mismatch_refused")
            contradictions.append(f"provenance_agent_activity_mismatch:{pid}")
        if prec["source_id"] == prec["agent_id"]:
            prv_bad_ids.add(pid)
            refusals.append("role_swap_refused")
            contradictions.append(f"provenance_source_agent_collision:{pid}")
        ppol = _polarity_check(prec["polarity_text"])
        if ppol.polarity == "degenerate":
            prv_bad_ids.add(pid)
            refusals.append("degenerate_provenance_refused")
            contradictions.append(f"degenerate_provenance_polarity:{pid}")
        elif ppol.polarity == "negated":
            prv_bad_ids.add(pid)
            refusals.append("negated_provenance_refused")
            contradictions.append(f"negated_provenance_polarity:{pid}")
        elif ppol.polarity == "ambiguous":
            prv_bad_ids.add(pid)
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_provenance_polarity")
            caveats.append(f"provenance_polarity:{pid}:{ppol.shape}")
        if not prec["expected_present"] or (exp_prv and pid not in exp_prv):
            ghost_count += 1
            reasons.append("ghost_provenance_unresolved")
            caveats.append(f"ghost_provenance:{pid}")
        prv_map[pid] = prec
    if exp_prv and set(prv_map.keys()) != exp_prv:
        reasons.append("provenance_inventory_mismatch")

    # 7. Valid times inventory.
    raw_vt = [] if valid_times is None else list(valid_times)
    if valid_times is None:
        missing_inv_count += 1
        reasons.append("missing_valid_times")
    elif len(raw_vt) > eff_policy["max_time_records"]:
        raise RelationProvenanceEntityFailure("bound_error", "valid_times exceeds max_time_records")
    vt_map: dict[str, dict[str, Any]] = {}
    for vrec, v_unsealed, v_forged in sorted((_validate_valid_time(x, i) for i, x in enumerate(raw_vt)), key=lambda x: x[0]["valid_time_id"]):
        vid = vrec["valid_time_id"]
        if v_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_valid_time_record")
        if v_forged:
            refusals.append("forged_valid_time_seal_refused")
            contradictions.append(f"forged_valid_time_seal:{vid}")
        _check_owner(vrec["audit_id"], f"valid_time:{vid}")
        _check_freshness(vrec["recorded_at_utc"], f"valid_time.{vid}.recorded_at_utc")
        if vid in vt_map:
            duplicate_count += 1
            refusals.append("duplicate_valid_time_refused")
            contradictions.append(f"duplicate_valid_time:{vid}")
            continue
        vm = canonical_validity_mode(vrec["validity_mode"])
        if vm not in VALIDITY_MODES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_validity_mode_refused")
            contradictions.append(f"invalid_validity_mode:{vid}")
        vf = _opt_parse_iso_utc(vrec["valid_from_utc"], f"valid_time.{vid}.valid_from_utc")
        vt = _opt_parse_iso_utc(vrec["valid_to_utc"], f"valid_time.{vid}.valid_to_utc")
        if vf is not None and vt is not None and vt < vf:
            refusals.append("invalid_temporal_interval_refused")
            contradictions.append(f"valid_to_before_valid_from:{vid}")
        if not vrec["expected_present"] or (exp_vt and vid not in exp_vt):
            ghost_count += 1
            reasons.append("ghost_valid_time_unresolved")
            caveats.append(f"ghost_valid_time:{vid}")
        vt_map[vid] = vrec
    if exp_vt and set(vt_map.keys()) != exp_vt:
        reasons.append("valid_time_inventory_mismatch")

    # 8. Learned times inventory.
    raw_lt = [] if learned_times is None else list(learned_times)
    if learned_times is None:
        missing_inv_count += 1
        reasons.append("missing_learned_times")
    elif len(raw_lt) > eff_policy["max_time_records"]:
        raise RelationProvenanceEntityFailure("bound_error", "learned_times exceeds max_time_records")
    lt_map: dict[str, dict[str, Any]] = {}
    for lrec, l_unsealed, l_forged in sorted((_validate_learned_time(x, i) for i, x in enumerate(raw_lt)), key=lambda x: x[0]["learned_time_id"]):
        lid = lrec["learned_time_id"]
        if l_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_learned_time_record")
        if l_forged:
            refusals.append("forged_learned_time_seal_refused")
            contradictions.append(f"forged_learned_time_seal:{lid}")
        _check_owner(lrec["audit_id"], f"learned_time:{lid}")
        _check_freshness(lrec["recorded_at_utc"], f"learned_time.{lid}.recorded_at_utc")
        if lid in lt_map:
            duplicate_count += 1
            refusals.append("duplicate_learned_time_refused")
            contradictions.append(f"duplicate_learned_time:{lid}")
            continue
        if not lrec["expected_present"] or (exp_lt and lid not in exp_lt):
            ghost_count += 1
            reasons.append("ghost_learned_time_unresolved")
            caveats.append(f"ghost_learned_time:{lid}")
        lt_map[lid] = lrec
    if exp_lt and set(lt_map.keys()) != exp_lt:
        reasons.append("learned_time_inventory_mismatch")

    # 9. Edges inventory (relation-as-entity with full dedupe & PROV-O binding).
    raw_edg = [] if edges is None else list(edges)
    if edges is None:
        missing_inv_count += 1
        reasons.append("missing_edges")
    elif len(raw_edg) > eff_policy["max_edges"]:
        raise RelationProvenanceEntityFailure("bound_error", "edges exceeds max_edges")
    edg_map: dict[str, dict[str, Any]] = {}
    seen_triple_prov: set[tuple[Any, ...]] = set()
    edge_kind_counts: dict[str, int] = {k: 0 for k in sorted(EDGE_KINDS)}
    lifecycle_counts: dict[str, int] = {k: 0 for k in sorted(LIFECYCLE_STATES)}
    observed_ids: set[str] = set()
    derived_ids: set[str] = set()
    provenanced_ids: list[str] = []
    partial_ids: list[str] = []
    candidate_ids: list[str] = []
    unknown_validity_ids: list[str] = []
    expired_ids: list[str] = []
    retracted_ids: set[str] = set()

    for erec, e_unsealed, e_forged in sorted((_validate_edge(x, i) for i, x in enumerate(raw_edg)), key=lambda x: x[0]["edge_id"]):
        eid = erec["edge_id"]
        if e_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_edge_record")
        if e_forged:
            refusals.append("forged_edge_seal_refused")
            contradictions.append(f"forged_edge_seal:{eid}")
        _check_owner(erec["audit_id"], f"edge:{eid}")
        _check_freshness(erec["recorded_at_utc"], f"edge.{eid}.recorded_at_utc")
        _scan_text(erec["polarity_text"], f"edge_polarity:{eid}")
        if eid in edg_map:
            duplicate_count += 1
            refusals.append("duplicate_edge_refused")
            contradictions.append(f"duplicate_edge:{eid}")
            continue
        sig = (
            canonical_term_id(erec["subject_ref"]),
            canonical_term_id(erec["predicate_ref"]),
            canonical_term_id(erec["object_ref"]),
            erec["source_id"],
            erec["agent_id"],
            erec["activity_id"],
            erec["valid_from_utc"],
            erec["valid_to_utc"],
        )
        if sig in seen_triple_prov:
            duplicate_count += 1
            refusals.append("duplicate_edge_refused")
            contradictions.append(f"duplicate_edge_signature:{eid}")
            continue
        seen_triple_prov.add(sig)
        edg_map[eid] = erec

    if exp_edg and set(edg_map.keys()) != exp_edg:
        reasons.append("edge_inventory_mismatch")

    # 10. Retractions inventory (loaded before computing cascade closure).
    raw_ret = [] if retractions is None else list(retractions)
    if retractions is None:
        missing_inv_count += 1
        reasons.append("missing_retractions")
    elif len(raw_ret) > eff_policy["max_retractions"]:
        raise RelationProvenanceEntityFailure("bound_error", "retractions exceeds max_retractions")
    ret_map: dict[str, dict[str, Any]] = {}
    retracted_by_record: set[str] = set()
    retraction_audits: list[dict[str, Any]] = []
    for rrec, r_unsealed, r_forged in sorted((_validate_retraction(x, i) for i, x in enumerate(raw_ret)), key=lambda x: x[0]["retraction_id"]):
        rid = rrec["retraction_id"]
        if r_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_retraction_record")
        if r_forged:
            refusals.append("forged_retraction_seal_refused")
            contradictions.append(f"forged_retraction_seal:{rid}")
        _check_owner(rrec["audit_id"], f"retraction:{rid}")
        _check_freshness(rrec["retracted_at_utc"], f"retraction.{rid}.retracted_at_utc")
        _scan_text(rrec["reason_text"], f"retraction_reason:{rid}")
        if rid in ret_map:
            duplicate_count += 1
            refusals.append("duplicate_retraction_refused")
            contradictions.append(f"duplicate_retraction:{rid}")
            continue
        if rrec["edge_id"] not in edg_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_edge_ref_refused")
            contradictions.append(f"retraction_unknown_edge:{rid}")
        if rrec["retracted_by_agent_id"] not in agt_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_agent_ref_refused")
            contradictions.append(f"retraction_unknown_agent:{rid}")
        if rrec["activity_id"] not in act_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_activity_ref_refused")
            contradictions.append(f"retraction_unknown_activity:{rid}")
        if rrec["cascaded_from_edge_id"] is not None and rrec["cascaded_from_edge_id"] not in edg_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_edge_ref_refused")
            contradictions.append(f"retraction_unknown_cascade_source:{rid}")
        if not rrec["expected_present"] or (exp_ret and rid not in exp_ret):
            ghost_count += 1
            reasons.append("ghost_retraction_unresolved")
            caveats.append(f"ghost_retraction:{rid}")
        retracted_by_record.add(rrec["edge_id"])
        ret_map[rid] = rrec
        retraction_audits.append(
            {
                "retraction_id": rid,
                "edge_id": rrec["edge_id"],
                "retracted_by_agent_id": rrec["retracted_by_agent_id"],
                "activity_id": rrec["activity_id"],
                "cascaded_from_edge_id": rrec["cascaded_from_edge_id"],
                "absence_claimable": False,
            }
        )
    if exp_ret and set(ret_map.keys()) != exp_ret:
        reasons.append("retraction_inventory_mismatch")

    # Compute transitive retraction cascade closure over derived edges.
    seed_retracted: set[str] = set(retracted_by_record)
    for eid, erec in edg_map.items():
        if canonical_lifecycle_state(erec["lifecycle_state"]) in ("retracted", "superseded"):
            seed_retracted.add(eid)
    cascaded_required: set[str] = {
        rrec["edge_id"]
        for rrec in ret_map.values()
        if rrec["cascaded_from_edge_id"] is not None
    }
    changed = True
    while changed:
        changed = False
        all_ret = seed_retracted | cascaded_required
        for eid, erec in sorted(edg_map.items()):
            if eid in all_ret:
                continue
            if any(inp in all_ret for inp in erec["input_edge_ids"]):
                cascaded_required.add(eid)
                changed = True

    # Audit every edge record.
    edge_audits: list[dict[str, Any]] = []
    for eid in sorted(edg_map.keys()):
        erec = edg_map[eid]
        e_status = "provenanced"
        ek = canonical_edge_kind(erec["edge_kind"])
        lc = canonical_lifecycle_state(erec["lifecycle_state"])
        vm = canonical_validity_mode(erec["validity_mode"])

        if ek not in EDGE_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_edge_kind_refused")
            contradictions.append(f"invalid_edge_kind:{eid}")
            e_status = "blocked_invalid_kind"
        if lc not in LIFECYCLE_STATES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_lifecycle_refused")
            contradictions.append(f"invalid_lifecycle:{eid}")
            e_status = "blocked_invalid_lifecycle"
        if vm not in VALIDITY_MODES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_validity_mode_refused")
            contradictions.append(f"invalid_validity_mode:{eid}")
            e_status = "blocked_invalid_validity"

        # Resolve subject / predicate / object terms.
        s_tid = _resolve_term(erec["subject_ref"])
        p_tid = _resolve_term(erec["predicate_ref"])
        o_tid = _resolve_term(erec["object_ref"])
        if s_tid is None or p_tid is None or o_tid is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_ref_refused")
            contradictions.append(f"edge_unknown_term:{eid}")
            e_status = "blocked_unknown_term"
        else:
            s_role = _norm_key(trm_map[s_tid]["role"])
            p_role = _norm_key(trm_map[p_tid]["role"])
            o_role = _norm_key(trm_map[o_tid]["role"])
            if s_role == "object" or o_role == "subject":
                refusals.append("role_swap_refused")
                contradictions.append(f"edge_subject_object_swap:{eid}")
                e_status = "blocked_role_swap"
            if p_role != "predicate":
                refusals.append("role_swap_refused")
                contradictions.append(f"edge_non_predicate_term:{eid}")
                e_status = "blocked_role_swap"
        if inv_rec is not None and "edge_kind_map" in inv_rec and eid in inv_rec["edge_kind_map"]:
            if canonical_edge_kind(inv_rec["edge_kind_map"][eid]) != ek:
                if canonical_edge_kind(inv_rec["edge_kind_map"][eid]) == "derived" and ek == "observed":
                    refusals.append("derived_presented_observed_refused")
                    contradictions.append(f"edge_kind_swapped_derived_to_observed:{eid}")
                else:
                    refusals.append("edge_kind_mismatch_refused")
                    contradictions.append(f"edge_kind_mismatch:{eid}")
                e_status = "blocked_kind_mismatch"

        # Derived vs observed invariants.
        has_derivation = (erec["rule_id"] is not None) or bool(erec["input_edge_ids"])
        if ek == "derived":
            derived_ids.add(eid)
            if erec["presented_as_observed"]:
                refusals.append("derived_presented_observed_refused")
                contradictions.append(f"derived_presented_as_observed:{eid}")
                e_status = "blocked_derived_as_observed"
            if erec["rule_id"] is None or erec["rule_id"] not in eff_rule_ids:
                refusals.append("derived_edge_missing_rule_refused")
                contradictions.append(f"derived_missing_or_unbound_rule:{eid}")
                e_status = "blocked_unbound_derived"
            if not erec["input_edge_ids"]:
                refusals.append("derived_edge_missing_inputs_refused")
                contradictions.append(f"derived_missing_inputs:{eid}")
                e_status = "blocked_unbound_derived"
            else:
                for inp in erec["input_edge_ids"]:
                    if inp == eid:
                        refusals.append("derived_cycle_refused")
                        contradictions.append(f"derived_self_cycle:{eid}")
                        e_status = "blocked_cycle"
                    elif inp not in edg_map:
                        out_of_inventory_count += 1
                        refusals.append("out_of_inventory_edge_ref_refused")
                        contradictions.append(f"derived_unknown_input:{eid}:{inp}")
                        e_status = "blocked_unbound_derived"
        elif ek == "observed":
            observed_ids.add(eid)
            if has_derivation:
                refusals.append("derived_presented_observed_refused")
                contradictions.append(f"observed_edge_carries_derivation:{eid}")
                e_status = "blocked_derived_as_observed"

        # Cycle check over input_edge_ids.
        if ek == "derived" and erec["input_edge_ids"]:
            visited: set[str] = {eid}
            stack = list(erec["input_edge_ids"])
            while stack:
                cur = stack.pop()
                if cur == eid:
                    refusals.append("derived_cycle_refused")
                    contradictions.append(f"derived_input_cycle:{eid}")
                    e_status = "blocked_cycle"
                    break
                if cur in visited or cur not in edg_map:
                    continue
                visited.add(cur)
                stack.extend(edg_map[cur]["input_edge_ids"])

        # Retraction & cascade enforcement.
        if eid in retracted_by_record and lc == "current":
            refusals.append("retracted_edge_marked_current_refused")
            contradictions.append(f"retracted_edge_still_current:{eid}")
            e_status = "blocked_retracted_current"
        if eid in cascaded_required and lc == "current":
            refusals.append("retraction_cascade_missing_refused")
            contradictions.append(f"derived_edge_not_cascaded_retracted:{eid}")
            e_status = "blocked_missing_cascade"
        if lc in ("retracted", "superseded") or eid in retracted_by_record or eid in cascaded_required:
            retracted_ids.add(eid)

        # PROV-O binding check (source, agent, activity, provenance_record, learned_at).
        prov_missing: list[str] = []
        if erec["source_id"] is None:
            prov_missing.append("source_id")
        elif erec["source_id"] not in src_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_source_ref_refused")
            contradictions.append(f"edge_unknown_source:{eid}")
            prov_missing.append("source_id")
        if erec["agent_id"] is None:
            prov_missing.append("agent_id")
        elif erec["agent_id"] not in agt_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_agent_ref_refused")
            contradictions.append(f"edge_unknown_agent:{eid}")
            prov_missing.append("agent_id")
        if erec["activity_id"] is None:
            prov_missing.append("activity_id")
        elif erec["activity_id"] not in act_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_activity_ref_refused")
            contradictions.append(f"edge_unknown_activity:{eid}")
            prov_missing.append("activity_id")
        if erec["source_id"] is not None and erec["agent_id"] is not None and erec["source_id"] == erec["agent_id"]:
            refusals.append("role_swap_refused")
            contradictions.append(f"edge_source_agent_collision:{eid}")
            prov_missing.append("source_agent_role")
        if erec["provenance_id"] is None:
            prov_missing.append("provenance_id")
        elif erec["provenance_id"] not in prv_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_provenance_ref_refused")
            contradictions.append(f"edge_unknown_provenance:{eid}")
            prov_missing.append("provenance_id")
        else:
            pr = prv_map[erec["provenance_id"]]
            if pr["edge_id"] != eid or pr["source_id"] != erec["source_id"] or pr["agent_id"] != erec["agent_id"] or pr["activity_id"] != erec["activity_id"]:
                refusals.append("provenance_binding_mismatch_refused")
                contradictions.append(f"edge_provenance_binding_mismatch:{eid}")
                prov_missing.append("provenance_binding")
            if erec["provenance_id"] in prv_bad_ids:
                prov_missing.append("provenance_invalid")
        if erec["learned_at_utc"] is None:
            prov_missing.append("learned_at_utc")
        elif erec["learned_time_id"] is not None:
            lt_obj = lt_map.get(erec["learned_time_id"])
            if lt_obj is None:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_learned_time_ref_refused")
                contradictions.append(f"edge_unknown_learned_time:{eid}")
                prov_missing.append("learned_time_id")
            elif lt_obj["edge_id"] != eid or lt_obj["learned_at_utc"] != erec["learned_at_utc"]:
                refusals.append("learned_time_binding_mismatch_refused")
                contradictions.append(f"edge_learned_time_mismatch:{eid}")
                prov_missing.append("learned_time_binding")
        else:
            prov_missing.append("learned_time_id")

        # Valid-time check.
        vf = _opt_parse_iso_utc(erec["valid_from_utc"], f"edge.{eid}.valid_from_utc")
        vt = _opt_parse_iso_utc(erec["valid_to_utc"], f"edge.{eid}.valid_to_utc")
        if vf is not None and vt is not None and vt < vf:
            refusals.append("invalid_temporal_interval_refused")
            contradictions.append(f"edge_valid_to_before_valid_from:{eid}")
        if erec["valid_time_id"] is not None:
            vt_obj = vt_map.get(erec["valid_time_id"])
            if vt_obj is None:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_valid_time_ref_refused")
                contradictions.append(f"edge_unknown_valid_time:{eid}")
                prov_missing.append("valid_time_id")
            elif vt_obj["edge_id"] != eid or canonical_validity_mode(vt_obj["validity_mode"]) != vm or vt_obj["valid_from_utc"] != erec["valid_from_utc"] or vt_obj["valid_to_utc"] != erec["valid_to_utc"]:
                refusals.append("valid_time_binding_mismatch_refused")
                contradictions.append(f"edge_valid_time_mismatch:{eid}")
                prov_missing.append("valid_time_binding")
        elif vm == "bounded":
            prov_missing.append("valid_time_id")

        if vm == "explicit_unknown":
            unknown_validity_ids.append(eid)
        elif vm == "expired" or (vt is not None and as_of_dt is not None and vt < as_of_dt):
            expired_ids.append(eid)
            if lc == "current" and vm == "expired":
                refusals.append("expired_edge_marked_current_refused")
                contradictions.append(f"expired_edge_still_current:{eid}")
        elif vm == "bounded" and vf is None and vt is None:
            unknown_validity_ids.append(eid)

        # Edge polarity check (strict closed-set affirmed).
        epol = _polarity_check(erec["polarity_text"])
        if epol.polarity == "degenerate":
            refusals.append("degenerate_edge_polarity_refused")
            contradictions.append(f"degenerate_edge_polarity:{eid}")
            e_status = "blocked_degenerate"
        elif epol.polarity == "negated":
            if lc == "current" and not erec["claimed_provenanced"]:
                refusals.append("negated_edge_polarity_refused")
                contradictions.append(f"negated_current_edge:{eid}")
                e_status = "blocked_negated"
            elif erec["claimed_provenanced"]:
                refusals.append("negated_provenance_refused")
                contradictions.append(f"negated_edge_claimed_provenanced:{eid}")
                e_status = "blocked_negated"
        elif epol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_edge_polarity")
            caveats.append(f"edge_polarity:{eid}:{epol.shape}")
            if e_status == "provenanced":
                e_status = "unknown_polarity"

        # Classify provenance state: missing provenance = partial/candidate, NEVER provenanced.
        if prov_missing or ek == "candidate":
            if erec["claimed_provenanced"]:
                refusals.append("candidate_claimed_provenanced_refused")
                contradictions.append(f"unprovenanced_edge_claimed_provenanced:{eid}")
                e_status = "blocked_candidate_provenanced"
            if ek == "candidate" or (erec["source_id"] is None and erec["agent_id"] is None and erec["activity_id"] is None):
                candidate_ids.append(eid)
                if e_status == "provenanced":
                    e_status = "candidate"
            else:
                partial_ids.append(eid)
                if e_status == "provenanced":
                    e_status = "partial_missing_provenance"
            reasons.append("edge_missing_provenance")
        elif eid in unknown_validity_ids:
            if e_status == "provenanced":
                e_status = "unknown_temporal_validity"
            reasons.append("edge_temporal_validity_unknown")
        elif e_status == "provenanced":
            provenanced_ids.append(eid)

        if not erec["expected_present"] or (exp_edg and eid not in exp_edg):
            ghost_count += 1
            reasons.append("ghost_edge_unresolved")
            caveats.append(f"ghost_edge:{eid}")
        if ek in edge_kind_counts:
            edge_kind_counts[ek] += 1
        if lc in lifecycle_counts:
            lifecycle_counts[lc] += 1

        edge_audits.append(
            {
                "edge_id": eid,
                "subject_ref": erec["subject_ref"],
                "predicate_ref": erec["predicate_ref"],
                "object_ref": erec["object_ref"],
                "edge_kind": ek,
                "lifecycle_state": lc,
                "validity_mode": vm,
                "provenance_status": e_status,
                "missing_provenance_fields": sorted(set(prov_missing)),
                "polarity": epol.polarity,
                "absence_claimable": False,
            }
        )

    # Reconcile observed / derived inventories.
    if exp_obs and observed_ids != exp_obs:
        reasons.append("observed_edge_inventory_mismatch")
    if exp_der and derived_ids != exp_der:
        reasons.append("derived_edge_inventory_mismatch")

    # 11. Temporal conflicts inventory (newest never auto-wins; detect unnamed overlapping contradictions).
    raw_cnf = [] if temporal_conflicts is None else list(temporal_conflicts)
    if temporal_conflicts is None:
        missing_inv_count += 1
        reasons.append("missing_temporal_conflicts")
    elif len(raw_cnf) > eff_policy["max_conflicts"]:
        raise RelationProvenanceEntityFailure("bound_error", "temporal_conflicts exceeds max_conflicts")
    cnf_map: dict[str, dict[str, Any]] = {}
    named_conflict_pairs: set[tuple[str, str]] = set()
    conflict_audits: list[dict[str, Any]] = []
    for crec, c_unsealed, c_forged in sorted((_validate_conflict(x, i) for i, x in enumerate(raw_cnf)), key=lambda x: x[0]["conflict_id"]):
        cid = crec["conflict_id"]
        if c_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_conflict_record")
        if c_forged:
            refusals.append("forged_conflict_seal_refused")
            contradictions.append(f"forged_conflict_seal:{cid}")
        _check_owner(crec["audit_id"], f"conflict:{cid}")
        _check_freshness(crec["recorded_at_utc"], f"conflict.{cid}.recorded_at_utc")
        _scan_text(crec["reason_text"], f"conflict_reason:{cid}")
        if cid in cnf_map:
            duplicate_count += 1
            refusals.append("duplicate_conflict_refused")
            contradictions.append(f"duplicate_conflict:{cid}")
            continue
        disp = _norm_key(crec["disposition"])
        if disp not in CONFLICT_DISPOSITIONS:
            out_of_inventory_count += 1
            if "newest" in disp or "latest" in disp or "auto" in disp:
                refusals.append("newest_auto_wins_refused")
            else:
                refusals.append("out_of_inventory_conflict_disposition_refused")
            contradictions.append(f"invalid_conflict_disposition:{cid}")
        if crec["newest_auto_wins"] or crec["winning_edge_id"] is not None and disp != "resolved_retracted":
            refusals.append("newest_auto_wins_refused")
            contradictions.append(f"newest_auto_wins:{cid}")
        ea = edg_map.get(crec["edge_id_a"])
        eb = edg_map.get(crec["edge_id_b"])
        if ea is None or eb is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_edge_ref_refused")
            contradictions.append(f"conflict_unknown_edge:{cid}")
        elif disp == "resolved_retracted":
            # A conflict can only be resolved if one of the two edges is actually retracted/superseded.
            if crec["edge_id_a"] not in retracted_ids and crec["edge_id_b"] not in retracted_ids:
                refusals.append("false_conflict_resolution_refused")
                contradictions.append(f"conflict_marked_resolved_both_current:{cid}")
        if not crec["expected_present"] or (exp_cnf and cid not in exp_cnf):
            ghost_count += 1
            reasons.append("ghost_conflict_unresolved")
            caveats.append(f"ghost_conflict:{cid}")
        pair = tuple(sorted((crec["edge_id_a"], crec["edge_id_b"])))
        named_conflict_pairs.add((pair[0], pair[1]))
        cnf_map[cid] = crec
        conflict_audits.append(
            {
                "conflict_id": cid,
                "edge_id_a": crec["edge_id_a"],
                "edge_id_b": crec["edge_id_b"],
                "predicate_ref": crec["predicate_ref"],
                "disposition": disp,
                "newest_auto_wins": crec["newest_auto_wins"],
                "absence_claimable": False,
            }
        )
    if exp_cnf and set(cnf_map.keys()) != exp_cnf:
        reasons.append("conflict_inventory_mismatch")

    # Auto-detect overlapping contradictory current edges on functional predicates.
    current_edges = [edg_map[eid] for eid in sorted(edg_map.keys()) if eid not in retracted_ids]
    for i in range(len(current_edges)):
        for j in range(i + 1, len(current_edges)):
            ea = current_edges[i]
            eb = current_edges[j]
            p_res_a = _resolve_term(ea["predicate_ref"]) or ea["predicate_ref"]
            p_res_b = _resolve_term(eb["predicate_ref"]) or eb["predicate_ref"]
            if p_res_a != p_res_b or p_res_a not in func_preds:
                continue
            if canonical_term_id(ea["subject_ref"]) != canonical_term_id(eb["subject_ref"]):
                continue
            if canonical_term_id(ea["object_ref"]) == canonical_term_id(eb["object_ref"]):
                continue
            sa = _opt_parse_iso_utc(ea["valid_from_utc"], f"edge.{ea['edge_id']}.valid_from_utc")
            ea_end = _opt_parse_iso_utc(ea["valid_to_utc"], f"edge.{ea['edge_id']}.valid_to_utc")
            sb = _opt_parse_iso_utc(eb["valid_from_utc"], f"edge.{eb['edge_id']}.valid_from_utc")
            eb_end = _opt_parse_iso_utc(eb["valid_to_utc"], f"edge.{eb['edge_id']}.valid_to_utc")
            if _intervals_overlap(sa, ea_end, sb, eb_end):
                p_pair = tuple(sorted((ea["edge_id"], eb["edge_id"])))
                if (p_pair[0], p_pair[1]) not in named_conflict_pairs:
                    refusals.append("unnamed_temporal_conflict_refused")
                    contradictions.append(f"unnamed_temporal_conflict:{p_pair[0]}:{p_pair[1]}")

    # 12. Reconcile all 13 inventories & provenance denominator.
    if inv_rec is not None:
        for decl_k, act_cnt, rtag in (
            ("declared_edge_count", len(edg_map), "edge_count_mismatch"),
            ("declared_term_count", len(trm_map), "term_count_mismatch"),
            ("declared_source_count", len(src_map), "source_count_mismatch"),
            ("declared_agent_count", len(agt_map), "agent_count_mismatch"),
            ("declared_activity_count", len(act_map), "activity_count_mismatch"),
            ("declared_provenance_count", len(prv_map), "provenance_count_mismatch"),
            ("declared_valid_time_count", len(vt_map), "valid_time_count_mismatch"),
            ("declared_learned_time_count", len(lt_map), "learned_time_count_mismatch"),
            ("declared_observed_edge_count", len(observed_ids), "observed_edge_count_mismatch"),
            ("declared_derived_edge_count", len(derived_ids), "derived_edge_count_mismatch"),
            ("declared_retraction_count", len(ret_map), "retraction_count_mismatch"),
            ("declared_conflict_count", len(cnf_map), "conflict_count_mismatch"),
        ):
            if inv_rec[decl_k] != act_cnt:
                reasons.append(rtag)
        if inv_rec["expected_provenance_denominator"] is not None:
            if len(edg_map) != inv_rec["expected_provenance_denominator"]:
                reasons.append("provenance_denominator_mismatch")
                if len(edg_map) < inv_rec["expected_provenance_denominator"] and is_whole_claim:
                    refusals.append("subset_as_whole_graph_refused")
                    contradictions.append("whole_graph_shrunk_edge_denominator")

    total_edges = len(edg_map)
    if total_edges < eff_policy["min_edges"]:
        reasons.append("below_min_edges_floor")

    has_any_mismatch = any(
        r.endswith("_inventory_mismatch") or r.endswith("_count_mismatch") or r.endswith("_denominator_mismatch")
        for r in reasons
    )
    has_gaps = bool(partial_ids or candidate_ids or unknown_validity_ids or cnf_map or retracted_ids)

    # Empty conflict/retraction/missing-provenance set on claimed complete provenance => unknown unless reconciled.
    unverified_empty_set = False
    if eff_no_cnf or (_is_favourable_label(clean_decl_label) and not cnf_map and not ret_map and not partial_ids and not candidate_ids):
        if cnf_map:
            if eff_no_cnf:
                refusals.append("false_no_conflicts_claim_refused")
                contradictions.append("claimed_no_conflicts_with_conflicts_present")
        elif inv_rec is None or missing_inv_count > 0 or total_edges == 0 or has_any_mismatch:
            unverified_empty_set = True
            reasons.append("unknown_unverified_empty_set")

    if is_whole_claim and (partial_ids or candidate_ids or unknown_validity_ids or has_any_mismatch or total_edges == 0):
        refusals.append("subset_as_whole_graph_refused")
        contradictions.append("subset_provenance_claimed_whole_graph")

    if _is_favourable_label(clean_decl_label) and (has_gaps or total_edges == 0 or unsealed_count > 0 or has_any_mismatch):
        refusals.append("favourable_label_contradicts_shape_refused")
        contradictions.append("declared_label_contradicts_provenance")

    # 13. Verdict strictly from shape.
    if refusals:
        verdict = "blocked_rpe_violation"
    elif unverified_empty_set:
        verdict = "unknown_unverified_empty_set"
    elif total_edges == 0:
        verdict = "unknown_empty_edges"
        if "empty_edges" not in reasons:
            reasons.append("empty_edges")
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
    elif partial_ids or candidate_ids:
        verdict = "rpe_partial_missing_provenance"
    elif unknown_validity_ids:
        verdict = "unknown_temporal_validity"
    elif has_any_mismatch or ghost_count > 0 or any(c["disposition"] != "resolved_retracted" for c in conflict_audits):
        verdict = "rpe_partial_missing_provenance"
    else:
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["relation_provenance_entity"],
            {
                "inventory": inventory,
                "terms": terms,
                "sources": sources,
                "agents": agents,
                "activities": activities,
                "provenance_records": provenance_records,
                "edges": edges,
            },
            inventory=inventory if isinstance(inventory, Mapping) else None,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_findings = _rbg_guard_complete(
            surface="relation_provenance_entity",
            candidate_verdict="rpe_complete_provenanced",
            complete_verdicts=_RBG_CONTRACTS["relation_provenance_entity"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_rpe_violation",
        )
        for _rf in _rbg_findings:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    coverage_denominator = {
        "total_edges": total_edges,
        "provenanced_edges": len(provenanced_ids),
        "partial_edges": len(partial_ids),
        "candidate_edges": len(candidate_ids),
        "unknown_validity_edges": len(unknown_validity_ids),
        "expired_edges": len(expired_ids),
        "observed_edges": len(observed_ids),
        "derived_edges": len(derived_ids),
        "retracted_edges": len(retracted_ids),
        "cascaded_retraction_edges": len(cascaded_required),
        "temporal_conflict_count": len(cnf_map),
    }
    denominator = {
        "edge_count": len(edg_map),
        "term_count": len(trm_map),
        "source_count": len(src_map),
        "agent_count": len(agt_map),
        "activity_count": len(act_map),
        "provenance_count": len(prv_map),
        "valid_time_count": len(vt_map),
        "learned_time_count": len(lt_map),
        "observed_edge_count": len(observed_ids),
        "derived_edge_count": len(derived_ids),
        "retraction_count": len(ret_map),
        "conflict_count": len(cnf_map),
        "rule_count": len(eff_rule_ids),
        "duplicate_count": duplicate_count,
        "ghost_count": ghost_count,
        "out_of_inventory_count": out_of_inventory_count,
        "unsealed_count": unsealed_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "audit_id": eff_aid or "unset",
        "as_of_utc": as_of_utc,
        "ontology_record_kind": eff_kind,
        "rule_ids": eff_rule_ids,
        "verdict": verdict,
        "absence_claimable": False,
        "declared_label": clean_decl_label,
        "declared_scope": clean_decl_scope,
        "coverage_denominator": coverage_denominator,
        "denominator": denominator,
        "edge_kind_counts": edge_kind_counts,
        "lifecycle_counts": lifecycle_counts,
        "provenanced_edge_ids": sorted(provenanced_ids),
        "partial_edge_ids": sorted(partial_ids),
        "candidate_edge_ids": sorted(candidate_ids),
        "unknown_validity_edge_ids": sorted(unknown_validity_ids),
        "expired_edge_ids": sorted(expired_ids),
        "retracted_edge_ids": sorted(retracted_ids),
        "cascaded_retraction_edge_ids": sorted(cascaded_required),
        "conflict_ids": sorted(cnf_map.keys()),
        "edge_audits": edge_audits,
        "retraction_audits": retraction_audits,
        "conflict_audits": conflict_audits,
        "reasons": sorted(set(reasons)),
        "refusals": sorted(set(refusals)),
        "contradictions": sorted(set(contradictions)),
        "caveats": sorted(set(caveats)),
        "redacted_fields": sorted(set(redacted_fields)),
        "secret_hits": sorted(secret_hits),
        "policy_defaulted": policy_defaulted,
        "policy": eff_policy,
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Seal verification, KG export, and surface projections
# ---------------------------------------------------------------------------


def verify_report_seal(report: Mapping[str, Any]) -> bool:
    if not isinstance(report, Mapping):
        raise RelationProvenanceEntityFailure("schema_error", "report must be a mapping")
    seal = report.get("report_seal")
    if type(seal) is not str:
        raise RelationProvenanceEntityFailure("tamper_error", "report missing report_seal")
    try:
        expected = compute_report_seal(report)
    except Exception as exc:
        raise RelationProvenanceEntityFailure("tamper_error", "report seal computation failed") from exc
    return seal == expected


def _verify_and_mode(report: Mapping[str, Any], verify_source: Mapping[str, Any] | None) -> str:
    if not isinstance(report, Mapping):
        raise RelationProvenanceEntityFailure("schema_error", "report must be a mapping")
    _reject_unknown_keys(report, _ALLOWED_REPORT_KEYS, "report")
    if report.get("schema") != EVALUATION_SCHEMA:
        raise RelationProvenanceEntityFailure("schema_error", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if report.get("absence_claimable") is not False:
        raise RelationProvenanceEntityFailure("tamper_error", "absence_claimable must be strictly False")
    if not verify_report_seal(report):
        raise RelationProvenanceEntityFailure("tamper_error", "report_seal verification failed")
    for fld in ("declared_label", "declared_scope"):
        val = report.get(fld)
        if type(val) is str and val != _REDACTED_LABEL and (_has_identifier_shape(val) or scan_secret_shapes(val)):
            raise RelationProvenanceEntityFailure("tamper_error", f"unredacted identifier/secret in {fld}")
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise RelationProvenanceEntityFailure("schema_error", "verify_source must be a mapping")
        rederived = evaluate_relation_provenance(**dict(verify_source))
        if rederived != dict(report):
            raise RelationProvenanceEntityFailure("tamper_error", "report disagrees with source re-derivation")
        return "source_rederived"
    # Seal-only cross-check: summary counts, maps, and verdict MUST match per-item audit lists.
    denom = report.get("denominator")
    cov = report.get("coverage_denominator")
    if not isinstance(denom, Mapping) or not isinstance(cov, Mapping):
        raise RelationProvenanceEntityFailure("tamper_error", "report missing denominator/coverage_denominator")
    e_auds = report.get("edge_audits", ())
    r_auds = report.get("retraction_audits", ())
    c_auds = report.get("conflict_audits", ())
    if not all(isinstance(x, list) for x in (e_auds, r_auds, c_auds)):
        raise RelationProvenanceEntityFailure("tamper_error", "audit lists must be lists")
    if denom.get("edge_count") != len(e_auds):
        raise RelationProvenanceEntityFailure("tamper_error", "edge_count disagrees with edge_audits")
    if denom.get("retraction_count") != len(r_auds):
        raise RelationProvenanceEntityFailure("tamper_error", "retraction_count disagrees with retraction_audits")
    if denom.get("conflict_count") != len(c_auds):
        raise RelationProvenanceEntityFailure("tamper_error", "conflict_count disagrees with conflict_audits")
    if cov.get("total_edges") != len(e_auds):
        raise RelationProvenanceEntityFailure("tamper_error", "coverage total_edges disagrees with edge_audits")
    if cov.get("provenanced_edges") != len(report.get("provenanced_edge_ids", ())):
        raise RelationProvenanceEntityFailure("tamper_error", "coverage provenanced_edges mismatch")
    if cov.get("partial_edges") != len(report.get("partial_edge_ids", ())):
        raise RelationProvenanceEntityFailure("tamper_error", "coverage partial_edges mismatch")
    if cov.get("candidate_edges") != len(report.get("candidate_edge_ids", ())):
        raise RelationProvenanceEntityFailure("tamper_error", "coverage candidate_edges mismatch")
    if cov.get("temporal_conflict_count") != len(c_auds):
        raise RelationProvenanceEntityFailure("tamper_error", "coverage temporal_conflict_count mismatch")
    derived_ek: dict[str, int] = {k: 0 for k in sorted(EDGE_KINDS)}
    derived_lc: dict[str, int] = {k: 0 for k in sorted(LIFECYCLE_STATES)}
    for ea in e_auds:
        if isinstance(ea, Mapping):
            ek = ea.get("edge_kind")
            lc = ea.get("lifecycle_state")
            if ek in derived_ek:
                derived_ek[ek] += 1
            if lc in derived_lc:
                derived_lc[lc] += 1
    if dict(report.get("edge_kind_counts", {})) != derived_ek:
        raise RelationProvenanceEntityFailure("tamper_error", "edge_kind_counts disagrees with edge_audits")
    if dict(report.get("lifecycle_counts", {})) != derived_lc:
        raise RelationProvenanceEntityFailure("tamper_error", "lifecycle_counts disagrees with edge_audits")
    raw_v = str(report.get("verdict", ""))
    if raw_v == "rpe_complete_provenanced" or _is_favourable_label(raw_v):
        has_gap = (
            not e_auds
            or any(isinstance(x, Mapping) and x.get("provenance_status") != "provenanced" for x in e_auds)
            or bool(report.get("partial_edge_ids"))
            or bool(report.get("candidate_edge_ids"))
            or bool(report.get("unknown_validity_edge_ids"))
            or bool(report.get("refusals"))
            or bool(report.get("contradictions"))
            or any(isinstance(x, Mapping) and x.get("disposition") != "resolved_retracted" for x in c_auds)
        )
        if has_gap:
            raise RelationProvenanceEntityFailure("tamper_error", "seal-only report claims complete provenance contradicting per-item audits")
    return "seal_only"


def _projected_verdict(report: Mapping[str, Any], mode: str) -> str:
    raw_v = str(report["verdict"])
    if mode == "seal_only" and (raw_v == "rpe_complete_provenanced" or _is_favourable_label(raw_v)):
        return "unknown_unverified_seal_only"
    return raw_v


def export_rpe_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    mode = _verify_and_mode(report, verify_source)
    eff_verdict = _projected_verdict(report, mode)
    subj = f"rpe:{report['audit_id']}"
    cd = report["coverage_denominator"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "rpe_verdict", "object": eff_verdict},
        {"subject": subj, "predicate": "rpe_verification_mode", "object": mode},
        {"subject": subj, "predicate": "rpe_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "rpe_total_edges", "object": str(cd["total_edges"])},
        {"subject": subj, "predicate": "rpe_provenanced_edges", "object": str(cd["provenanced_edges"])},
        {"subject": subj, "predicate": "rpe_partial_edges", "object": str(cd["partial_edges"])},
        {"subject": subj, "predicate": "rpe_candidate_edges", "object": str(cd["candidate_edges"])},
        {"subject": subj, "predicate": "rpe_unknown_validity_edges", "object": str(cd["unknown_validity_edges"])},
        {"subject": subj, "predicate": "rpe_retracted_edges", "object": str(cd["retracted_edges"])},
        {"subject": subj, "predicate": "rpe_cascaded_retraction_edges", "object": str(cd["cascaded_retraction_edges"])},
        {"subject": subj, "predicate": "rpe_temporal_conflict_count", "object": str(cd["temporal_conflict_count"])},
    ]
    for ek, cnt in sorted(report["edge_kind_counts"].items()):
        triples.append({"subject": subj, "predicate": f"rpe_edge_kind_count_{ek}", "object": str(cnt)})
    if report.get("declared_label") is not None:
        triples.append({"subject": subj, "predicate": "rpe_declared_label", "object": str(report["declared_label"])})
    for t in triples:
        t["absence_claimable"] = False
    return {
        "schema": "compose_core.rpe_kg_export/1",
        "audit_id": report["audit_id"],
        "verdict": eff_verdict,
        "verification_mode": mode,
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    mode = _verify_and_mode(report, verify_source)
    eff_verdict = _projected_verdict(report, mode)
    return {
        "surface": "portal_hub",
        "audit_id": report["audit_id"],
        "verdict": eff_verdict,
        "verification_mode": mode,
        "absence_claimable": False,
        "rpe_complete_provenanced": (mode == "source_rederived" and report["verdict"] == "rpe_complete_provenanced"),
        "declared_label": report["declared_label"],
        "coverage_denominator": dict(report["coverage_denominator"]),
        "edge_kind_counts": dict(report["edge_kind_counts"]),
        "lifecycle_counts": dict(report["lifecycle_counts"]),
        "report_seal": report["report_seal"],
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    mode = _verify_and_mode(report, verify_source)
    eff_verdict = _projected_verdict(report, mode)
    return {
        "surface": "model_gateway",
        "audit_id": report["audit_id"],
        "verdict": eff_verdict,
        "verification_mode": mode,
        "absence_claimable": False,
        "allow_provenanced_use": (mode == "source_rederived" and report["verdict"] == "rpe_complete_provenanced"),
        "partial_edge_ids": list(report["partial_edge_ids"]),
        "candidate_edge_ids": list(report["candidate_edge_ids"]),
        "retracted_edge_ids": list(report["retracted_edge_ids"]),
        "conflict_ids": list(report["conflict_ids"]),
        "declared_label": report["declared_label"],
        "report_seal": report["report_seal"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    mode = _verify_and_mode(report, verify_source)
    eff_verdict = _projected_verdict(report, mode)
    return {
        "surface": "policy_compile",
        "audit_id": report["audit_id"],
        "verdict": eff_verdict,
        "verification_mode": mode,
        "absence_claimable": False,
        "compile_provenance_clean": (mode == "source_rederived" and report["verdict"] == "rpe_complete_provenanced"),
        "refusals": list(report["refusals"]),
        "edge_kind_counts": dict(report["edge_kind_counts"]),
        "cascaded_retraction_edge_ids": list(report["cascaded_retraction_edge_ids"]),
        "declared_label": report["declared_label"],
        "report_seal": report["report_seal"],
    }
