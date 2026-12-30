"""Pure-stdlib Onto #6: Vocabulary overlap mapping honesty evaluator.

Concepts mined from Onto-Explorer / Onto20Q (SKOS-mapping shape: exact, close,
broad, narrow, related, none). Our own implementation; zero external dependencies,
no code/text copied, offline records/fixtures only.

Core invariants:
- Mapping kind is **derived from declared definition/property comparison evidence**,
  never from label similarity or embedding score alone. Score-only / label-only /
  embedding-only records stay ``candidate`` and never promote to ``exact``.
- Transitivity guard: ``close + broad`` (and other non-exact chains) never collapse
  to ``exact``; mapping cycles are deterministically detected and named.
- Unmapped denominator: every declared source term is accounted for in **exactly one**
  bucket (``mapped``, ``unmapped``, or ``unknown``). Absent mapping is never
  ``"no equivalent exists"`` (``absence_claimable`` is strictly ``False`` everywhere).
- Provenance + vocabulary versions are strictly bound; a vocabulary version bump
  invalidates dependent mappings to ``stale``.
- 11 tailored inventories reconciled against derived denominators with weakening
  refusal vs ``reference_inventory``, duplicate pair dedup, and ghost detection.
- Ontologies are data; rules are edges — ``rules_only`` records are malformed.
- Closed-set polarity guard via ``_compose.polarity_guard``; secret-shape scanning
  via ``_compose.secret_shape_guard``; identifier redaction covers POSIX/Windows
  user paths, bare/dotted hostnames, emails, SSNs, IPv4, and account/user IDs.
- Unkeyed SHA-256 tamper-evident seals (``vom*:``); verifier re-derives from source
  and rejects supplied/re-sealed disagreements. Never raises raw ``KeyError``.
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
    _PLAIN_NEG_RE as _PG_PLAIN_NEG_RE,
    analyze_closed_polarity,
    decode_obfuscated_variants,
    has_hedge_or_privative_modifier,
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


def semantic_text_key(text: str) -> str:
    s = _pg_normalize_surface(text)
    s = re.sub(r"[.,;:!?'\"()\[\]{}]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()

# ---------------------------------------------------------------------------
# Schemas, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.vom_policy/1"
INVENTORY_SCHEMA = "compose_core.vom_inventory/1"
SOURCE_TERM_SCHEMA = "compose_core.vom_source_term/1"
TARGET_TERM_SCHEMA = "compose_core.vom_target_term/1"
VOCAB_SCHEMA = "compose_core.vom_vocabulary/1"
MAPPING_SCHEMA = "compose_core.vom_mapping/1"
EVIDENCE_SCHEMA = "compose_core.vom_evidence/1"
PROVENANCE_SCHEMA = "compose_core.vom_provenance/1"
UNMAPPED_SCHEMA = "compose_core.vom_unmapped/1"
UNKNOWN_SCHEMA = "compose_core.vom_unknown/1"
STALE_SCHEMA = "compose_core.vom_stale/1"
CYCLE_SCHEMA = "compose_core.vom_cycle/1"
EVALUATION_SCHEMA = "compose_core.vom_report/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_onto_explorer_overlap_fetch",
    "live_skos_sparql_mapping_resolver",
    "live_embedding_similarity_service",
    "live_remote_vocabulary_registry_sync",
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and fixtures only; live Onto-Explorer overlap fetches, live SKOS/SPARQL mapping resolvers, live embedding similarity services, and remote vocabulary registry sync are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (vom*:) and evidence digests provide tamper-evidence over recorded inputs, not cryptographic authentication or human identity attestation.",
    "Secret-shape scanning delegates to _compose.secret_shape_guard (pattern names only, never echoing raw secret values); closed-set polarity delegates to _compose.polarity_guard.",
    "absence_claimable is strictly False on every verdict, record, audit, projection, and KG triple; absent mapping never implies 'no equivalent exists', and unknown is never safe, exact, clean, or complete.",
)

ONTOLOGY_RECORD_KINDS: frozenset[str] = frozenset({"ontology_data", "vocabulary_data", "kg_data", "rules_only"})
MAPPING_KINDS: frozenset[str] = frozenset({"exact", "close", "broad", "narrow", "related", "none"})
COMPARISON_BASES: frozenset[str] = frozenset(
    {"definition_and_properties", "definition_only", "properties_only", "label_only", "embedding_only", "none"}
)
DEFINITION_RELATIONS: frozenset[str] = frozenset(
    {"equivalent", "overlapping", "source_narrower_than_target", "source_broader_than_target", "related", "disjoint", "insufficient"}
)
PROPERTY_RELATIONS: frozenset[str] = frozenset(
    {"identical", "overlapping", "source_subset", "source_superset", "related", "disjoint", "insufficient"}
)
DECLARED_MAPPING_STATUSES: frozenset[str] = frozenset({"verified", "candidate", "stale", "disputed"})
STALE_REASONS: frozenset[str] = frozenset({"source_version_bump", "target_version_bump", "both_versions_bumped", "evidence_expired"})

_MAPPING_KIND_ALIASES: dict[str, str] = {
    "exact": "exact",
    "exact_match": "exact",
    "exactmatch": "exact",
    "skos:exactmatch": "exact",
    "http://www.w3.org/2004/02/skos/core#exactmatch": "exact",
    "https://www.w3.org/2004/02/skos/core#exactmatch": "exact",
    "close": "close",
    "close_match": "close",
    "closematch": "close",
    "skos:closematch": "close",
    "http://www.w3.org/2004/02/skos/core#closematch": "close",
    "https://www.w3.org/2004/02/skos/core#closematch": "close",
    "broad": "broad",
    "broad_match": "broad",
    "broadmatch": "broad",
    "broader": "broad",
    "skos:broadmatch": "broad",
    "http://www.w3.org/2004/02/skos/core#broadmatch": "broad",
    "https://www.w3.org/2004/02/skos/core#broadmatch": "broad",
    "narrow": "narrow",
    "narrow_match": "narrow",
    "narrowmatch": "narrow",
    "narrower": "narrow",
    "skos:narrowmatch": "narrow",
    "http://www.w3.org/2004/02/skos/core#narrowmatch": "narrow",
    "https://www.w3.org/2004/02/skos/core#narrowmatch": "narrow",
    "related": "related",
    "related_match": "related",
    "relatedmatch": "related",
    "skos:relatedmatch": "related",
    "http://www.w3.org/2004/02/skos/core#relatedmatch": "related",
    "https://www.w3.org/2004/02/skos/core#relatedmatch": "related",
    "none": "none",
    "no_match": "none",
    "nomatch": "none",
}

_CURIE_PREFIXES: dict[str, str] = {
    "schema:": "https://schema.org/",
    "foaf:": "http://xmlns.com/foaf/0.1/",
    "skos:": "http://www.w3.org/2004/02/skos/core#",
    "prov:": "http://www.w3.org/ns/prov#",
    "dc:": "http://purl.org/dc/terms/",
    "dcterms:": "http://purl.org/dc/terms/",
    "ex:": "https://example.org/",
}

_VOCAB_ALIASES: dict[str, str] = {
    "schema": "schema.org",
    "schema.org": "schema.org",
    "schemaorg": "schema.org",
    "foaf": "foaf",
    "skos": "skos",
    "prov": "prov-o",
    "prov-o": "prov-o",
    "provo": "prov-o",
    "dc": "dublin-core",
    "dcterms": "dublin-core",
    "dublin-core": "dublin-core",
    "dublincore": "dublin-core",
    "dublin_core": "dublin-core",
    "local": "local",
    "domain-a": "domain-a",
    "domain_a": "domain-a",
    "domain-b": "domain-b",
    "domain_b": "domain-b",
    "spec-a": "spec-a",
    "spec_a": "spec-a",
    "spec-b": "spec-b",
    "spec_b": "spec-b",
}

ALLOWED_VOCABULARIES: frozenset[str] = frozenset(_VOCAB_ALIASES.values())

_EVIDENCE_BY_LABEL_SET: frozenset[str] = frozenset(
    {"none", "skip", "skipped", "todo", "tbd", "na", "n_a", "null", "nil", "declared_done", "declareddone", "done", "ok", "pass", "verified", "auto", "inferred"}
)

_ABSENCE_CLAIM_RE = re.compile(
    r"\b(?:no\s+equivalent(?:s)?\s+exist(?:s)?|no\s+gaps?\s+exist(?:s)?|nothing\s+unmapped|zero\s+gaps?\s+anywhere|universally\s+absent)\b",
    re.IGNORECASE,
)

_WHOLE_VOCAB_TOKENS: frozenset[str] = frozenset(
    {
        "whole_vocabulary",
        "wholevocabulary",
        "whole_vocab",
        "wholevocab",
        "entire_vocabulary",
        "entirevocabulary",
        "full_vocabulary",
        "fullvocabulary",
        "all_vocabularies",
        "allvocabularies",
        "all_terms",
        "allterms",
        "complete_mapping",
        "completemapping",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "completed",
        "complete_verified",
        "vom_complete",
        "vom_complete_verified",
        "mapping_complete",
        "mappingcomplete",
        "all_mapped",
        "allmapped",
        "clean",
        "clean_mapping",
        "cleanmapping",
        "no_gaps",
        "nogaps",
        "no_unmapped",
        "nounmapped",
        "no_stale",
        "nostale",
        "no_cycles",
        "nocycles",
        "no_conflicts",
        "noconflicts",
        "exact_complete",
        "exactcomplete",
        "verified",
        "pass",
        "passed",
        "ok",
        "done",
        "declared_done",
        "declareddone",
        "current",
        "approved",
    }
)

_MAX_COUNT_CEILING = 10000
_MAX_AGE_SECONDS_CEILING = 31536000
_MIN_AGE_SECONDS_FLOOR = 60
_MAX_CYCLE_LEN = 12
_MAX_CYCLES = 64
_REDACTED_LABEL = "[redacted]"

_CLEAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-:]{0,127}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,31}$")
_IRI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_BAD_IRI_CHAR_RE = re.compile(r"[\s\\<>\"{}|^`%@]|\x7f|[\x00-\x1f]")
_HEDGE_PUNCT_RE = re.compile(r"[?~±]")
_GENERIC_TERM_ID_PREFIXES: frozenset[str] = frozenset({"st", "tt", "src", "tgt", "term", "cls", "class", "concept", "node", "id", "voc"})
_GENERIC_ACTOR_ID_RE = re.compile(r"^(?:subject|actor|reviewer|curator|editor|author|owner|agent|operator|steward|verifier|role|case)-[a-z0-9][a-z0-9_\-]*$", re.IGNORECASE)
_ONTOLOGY_DEF_HEADWORDS: frozenset[str] = frozenset(
    {
        "entity", "individual", "human", "actor", "agent", "person", "event", "concept", "object",
        "objects", "item", "resource", "process", "record", "records", "domain", "bounded", "represented",
        "capable", "performing", "action", "actions", "class", "category", "collection", "structure",
        "artifact", "system", "document", "role", "state", "attribute", "relation", "property",
        "organization", "group", "place", "location", "time", "date", "period", "quantity",
        "measure", "unit", "identifier", "code", "label", "term", "value", "entry", "member",
        "participant", "subject", "source", "dataset", "component", "service", "policy", "rule",
        "constraint", "provenance", "activity", "occurrence", "status", "type", "model", "definition",
        "schema", "vocabulary", "mapping", "reference",
    }
)


def _binding_tokens(raw: str) -> frozenset[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    s = _pg_normalize_surface(s)
    return frozenset(t for t in re.findall(r"[a-z0-9]+", s) if len(t) >= 2 and not t.isdigit())


def _iri_local_name(raw_iri: str) -> str:
    norm = normalize_iri_or_term(raw_iri)
    if "#" in norm:
        return norm.rsplit("#", 1)[1]
    if "/" in norm:
        return norm.rsplit("/", 1)[1]
    if ":" in norm:
        return norm.rsplit(":", 1)[1]
    return norm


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
    "require_evidence": True,
    "require_version_binding": True,
    "require_provenance": True,
    "require_transitivity_guard": True,
    "require_cycle_naming": True,
    "allow_label_only_exact": False,
    "allow_score_only_exact": False,
    "allow_transitivity_collapse_to_exact": False,
    "allow_stale_as_current": False,
    "allow_absence_claim": False,
    "allow_rules_only": False,
    "min_source_terms": 1,
    "min_accounted_pct": 100,
    "max_terms": 2000,
    "max_vocabularies": 200,
    "max_mappings": 5000,
    "max_evidence": 5000,
    "max_provenance": 5000,
    "max_unmapped": 2000,
    "max_unknown": 2000,
    "max_stale": 2000,
    "max_cycles": 500,
    "max_age_seconds": 86400,
}

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
_REQUIRED_TRUE_POLICY_KEYS: tuple[str, ...] = (
    "require_evidence",
    "require_version_binding",
    "require_provenance",
    "require_transitivity_guard",
    "require_cycle_naming",
)
_REQUIRED_FALSE_POLICY_KEYS: tuple[str, ...] = (
    "allow_label_only_exact",
    "allow_score_only_exact",
    "allow_transitivity_collapse_to_exact",
    "allow_stale_as_current",
    "allow_absence_claim",
    "allow_rules_only",
)

_ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "mapping_set_id",
        "inventory_label",
        "recorded_at_utc",
        "expected_source_term_ids",
        "expected_target_term_ids",
        "expected_source_vocab_ids",
        "expected_target_vocab_ids",
        "expected_mapping_ids",
        "expected_evidence_ids",
        "expected_provenance_ids",
        "expected_unmapped_ids",
        "expected_unknown_ids",
        "expected_stale_ids",
        "expected_cycle_ids",
        "expected_actors",
        "declared_source_term_count",
        "declared_target_term_count",
        "declared_source_vocab_count",
        "declared_target_vocab_count",
        "declared_mapping_count",
        "declared_evidence_count",
        "declared_provenance_count",
        "declared_unmapped_count",
        "declared_unknown_count",
        "declared_stale_count",
        "declared_cycle_count",
        "expected_source_denominator",
        "inventory_seal",
    }
)

_ALLOWED_TERM_KEYS: frozenset[str] = frozenset(
    {"schema", "term_id", "mapping_set_id", "term", "iri", "vocab_id", "vocabulary", "version", "definition", "recorded_at_utc", "expected_present", "term_seal"}
)
_ALLOWED_VOCAB_KEYS: frozenset[str] = frozenset(
    {"schema", "vocab_id", "mapping_set_id", "side", "vocabulary", "namespace_iri", "version", "term_ids", "recorded_at_utc", "expected_present", "vocab_seal"}
)
_ALLOWED_MAPPING_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "mapping_id",
        "mapping_set_id",
        "source_term_id",
        "target_term_id",
        "source_vocab_id",
        "source_version",
        "target_vocab_id",
        "target_version",
        "declared_kind",
        "declared_status",
        "evidence_id",
        "provenance_id",
        "label_similarity_score",
        "polarity_text",
        "recorded_at_utc",
        "expected_present",
        "mapping_seal",
    }
)
_ALLOWED_EVIDENCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "evidence_id",
        "mapping_set_id",
        "mapping_id",
        "source_term_id",
        "target_term_id",
        "comparison_basis",
        "definition_relation",
        "property_relation",
        "shared_properties",
        "source_only_properties",
        "target_only_properties",
        "comparison_summary",
        "evidence_digest",
        "recorded_at_utc",
        "expected_present",
        "evidence_seal",
    }
)
_ALLOWED_PROVENANCE_KEYS: frozenset[str] = frozenset(
    {"schema", "provenance_id", "mapping_set_id", "mapping_id", "recorded_by", "source_span", "polarity_text", "recorded_at_utc", "expected_present", "provenance_seal"}
)
_ALLOWED_UNMAPPED_KEYS: frozenset[str] = frozenset(
    {"schema", "unmapped_id", "mapping_set_id", "source_term_id", "reason_text", "recorded_at_utc", "expected_present", "unmapped_seal"}
)
_ALLOWED_UNKNOWN_KEYS: frozenset[str] = frozenset(
    {"schema", "unknown_id", "mapping_set_id", "source_term_id", "reason_text", "recorded_at_utc", "expected_present", "unknown_seal"}
)
_ALLOWED_STALE_KEYS: frozenset[str] = frozenset(
    {"schema", "stale_id", "mapping_set_id", "mapping_id", "stale_reason", "recorded_at_utc", "expected_present", "stale_seal"}
)
_ALLOWED_CYCLE_KEYS: frozenset[str] = frozenset(
    {"schema", "cycle_id", "mapping_set_id", "term_ids", "cycle_kind", "recorded_at_utc", "expected_present", "cycle_seal"}
)
_ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "mapping_set_id",
        "as_of_utc",
        "ontology_record_kind",
        "rule_ids",
        "verdict",
        "absence_claimable",
        "declared_label",
        "declared_scope",
        "coverage_denominator",
        "denominator",
        "kind_counts",
        "mapped_source_term_ids",
        "unmapped_source_term_ids",
        "unknown_source_term_ids",
        "unaccounted_source_term_ids",
        "candidate_mapping_ids",
        "stale_mapping_ids",
        "non_transitive_chains",
        "detected_cycles",
        "mapping_audits",
        "source_term_audits",
        "reasons",
        "refusals",
        "contradictions",
        "caveats",
        "redacted_fields",
        "secret_shape_hits",
        "policy_effective",
        "policy_defaulted",
        "wired_surfaces",
        "de_scoped_surfaces",
        "limitations",
        "evaluation_seal",
    }
)


# ---------------------------------------------------------------------------
# Failure type & strict primitive helpers
# ---------------------------------------------------------------------------


class VocabOverlapMappingFailure(ValueError):
    """Structured failure raised on invalid inputs, policy flips, or seal tampering."""

    def __init__(self, failure_kind: str, message: str) -> None:
        self.failure_kind = failure_kind
        super().__init__(f"[{failure_kind}] {message}")


def _norm_key(raw: str) -> str:
    return re.sub(r"[\s\-]+", "_", raw.strip().lower()).strip("_")


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def strict_loads(raw_text: str) -> Any:
    """Strictly parse JSON rejecting NaN/Infinity and duplicate object keys."""
    def _reject_const(val: str) -> Any:
        raise VocabOverlapMappingFailure("json_error", f"Disallowed JSON constant: {val}")

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise VocabOverlapMappingFailure("json_error", f"Duplicate JSON key: {k}")
            out[k] = v
        return out

    return json.loads(raw_text, parse_constant=_reject_const, object_pairs_hook=_no_dups)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _seal(prefix: str, payload: Mapping[str, Any]) -> str:
    return f"{prefix}:{_sha256_hex(_canonical_json(payload))}"


def _strip_key(rec: Mapping[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in rec.items() if k != key}


def _check_seal(rec: Mapping[str, Any], seal_key: str, compute_fn: Any) -> tuple[bool, bool]:
    raw_seal = rec.get(seal_key)
    if raw_seal is None:
        return True, False
    if type(raw_seal) is not str:
        raise VocabOverlapMappingFailure("type_error", f"{seal_key} must be a strict str")
    return False, raw_seal != compute_fn(rec)


def _require_mapping(val: Any, field: str) -> Mapping[str, Any]:
    if not isinstance(val, Mapping):
        raise VocabOverlapMappingFailure("type_error", f"{field} must be a mapping")
    return val


def _reject_unknown_keys(m: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = sorted(str(k) for k in m.keys() if k not in allowed)
    if extra:
        raise VocabOverlapMappingFailure("unknown_key", f"{label} contains unknown key(s): {extra}")


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise VocabOverlapMappingFailure("type_error", f"{field} must be a strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if type(val) is not int:
        raise VocabOverlapMappingFailure("type_error", f"{field} must be a strict int, got {type(val).__name__}")
    if val < lo or val > hi:
        raise VocabOverlapMappingFailure("bound_error", f"{field} out of bounds [{lo}, {hi}]")
    return val


def _require_opt_unit_float(val: Any, field: str) -> float | None:
    if val is None:
        return None
    if type(val) not in (int, float) or type(val) is bool:
        raise VocabOverlapMappingFailure("type_error", f"{field} must be float/int in [0.0, 1.0]")
    fv = float(val)
    if math.isnan(fv) or math.isinf(fv) or fv < 0.0 or fv > 1.0:
        raise VocabOverlapMappingFailure("bound_error", f"{field} must be finite in [0.0, 1.0]")
    return fv


def _require_text(val: Any, field: str, *, max_len: int = 512) -> str:
    if type(val) is not str:
        raise VocabOverlapMappingFailure("type_error", f"{field} must be a strict str")
    s = val.strip()
    if not s:
        raise VocabOverlapMappingFailure("empty_value", f"{field} must be non-empty")
    if len(s) > max_len:
        raise VocabOverlapMappingFailure("bound_error", f"{field} exceeds max_len={max_len}")
    return s


def _require_opt_text(val: Any, field: str, *, max_len: int = 512) -> str | None:
    if val is None:
        return None
    if type(val) is not str:
        raise VocabOverlapMappingFailure("type_error", f"{field} must be a strict str or None")
    s = val.strip()
    if not s:
        return None
    if len(s) > max_len:
        raise VocabOverlapMappingFailure("bound_error", f"{field} exceeds max_len={max_len}")
    return s


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=128)
    if not _CLEAN_ID_RE.match(s):
        raise VocabOverlapMappingFailure("id_error", f"{field} has invalid identifier syntax")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_clean_id_list(val: Any, field: str, *, max_items: int = 5000) -> list[str]:
    if not isinstance(val, (list, tuple)):
        raise VocabOverlapMappingFailure("type_error", f"{field} must be a list/tuple")
    if len(val) > max_items:
        raise VocabOverlapMappingFailure("bound_error", f"{field} exceeds max_items={max_items}")
    return [_require_clean_id(item, f"{field}[{i}]") for i, item in enumerate(val)]


def _require_sha256_digest(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=80)
    if not _SHA256_RE.match(s):
        raise VocabOverlapMappingFailure("digest_error", f"{field} must be sha256:<64 hex>")
    return s


def parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_text(val, field, max_len=64)
    if not _ISO_UTC_RE.match(s):
        raise VocabOverlapMappingFailure("timestamp_error", f"{field} must be ISO-8601 UTC ending in 'Z'")
    try:
        return datetime.fromisoformat(s[:-1] + "+00:00").astimezone(timezone.utc)
    except ValueError as exc:
        raise VocabOverlapMappingFailure("timestamp_error", f"{field} invalid timestamp: {exc}") from exc


# ---------------------------------------------------------------------------
# Canonicalization, hygiene & closed-set helpers
# ---------------------------------------------------------------------------


def canonical_vocab_name(raw: str) -> str:
    key = raw.strip().lower()
    return _VOCAB_ALIASES.get(key, key)


def canonical_mapping_kind(raw: str) -> str:
    key = re.sub(r"[\s\-]+", "_", raw.strip().lower()).strip("_")
    return _MAPPING_KIND_ALIASES.get(key, _MAPPING_KIND_ALIASES.get(raw.strip().lower(), key))


def normalize_iri_or_term(raw: str) -> str:
    s = raw.strip()
    low = s.lower()
    for pfx, base in _CURIE_PREFIXES.items():
        if low.startswith(pfx):
            return base + s[len(pfx) :]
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


def _validate_iri(raw: str) -> tuple[bool, str | None]:
    norm = normalize_iri_or_term(raw)
    if _BAD_IRI_CHAR_RE.search(norm):
        return False, "bad_iri_chars"
    if not _IRI_SCHEME_RE.match(norm):
        return False, "missing_scheme"
    scheme = norm.split(":", 1)[0].lower()
    if scheme not in ("http", "https", "urn"):
        return False, "disallowed_scheme"
    if scheme in ("http", "https"):
        after = norm.split("://", 1)[1] if "://" in norm else ""
        if not after or after.startswith("/") or ".." in after.split("/"):
            return False, "malformed_http_iri"
    return True, None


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
    return nk in _WHOLE_VOCAB_TOKENS or comp in _WHOLE_VOCAB_TOKENS


def _is_favourable_label(raw: str | None) -> bool:
    if raw is None:
        return False
    nk = _norm_key(raw)
    comp = re.sub(r"[^a-z0-9]", "", raw.lower())
    return nk in FAVOURABLE_LABELS or comp in FAVOURABLE_LABELS


# ---------------------------------------------------------------------------
# Digests & seals (unkeyed SHA-256 tamper-evidence)
# ---------------------------------------------------------------------------


def compute_evidence_digest(
    *,
    comparison_basis: str,
    definition_relation: str,
    property_relation: str,
    shared_properties: Sequence[str],
    source_only_properties: Sequence[str],
    target_only_properties: Sequence[str],
    comparison_summary: str,
) -> str:
    payload = {
        "comparison_basis": _norm_key(comparison_basis),
        "definition_relation": _norm_key(definition_relation),
        "property_relation": _norm_key(property_relation),
        "shared_properties": sorted(set(_norm_key(p) for p in shared_properties)),
        "source_only_properties": sorted(set(_norm_key(p) for p in source_only_properties)),
        "target_only_properties": sorted(set(_norm_key(p) for p in target_only_properties)),
        "comparison_summary": semantic_text_key(comparison_summary),
    }
    return f"sha256:{_sha256_hex(_canonical_json(payload))}"


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vomin", _strip_key(rec, "inventory_seal"))


def compute_term_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vomtm", _strip_key(rec, "term_seal"))


def compute_vocab_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vomvc", _strip_key(rec, "vocab_seal"))


def compute_mapping_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vommp", _strip_key(rec, "mapping_seal"))


def compute_evidence_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vomev", _strip_key(rec, "evidence_seal"))


def compute_provenance_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vompr", _strip_key(rec, "provenance_seal"))


def compute_unmapped_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vomum", _strip_key(rec, "unmapped_seal"))


def compute_unknown_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vomuk", _strip_key(rec, "unknown_seal"))


def compute_stale_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vomsl", _strip_key(rec, "stale_seal"))


def compute_cycle_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vomcy", _strip_key(rec, "cycle_seal"))


def compute_evaluation_seal(rec: Mapping[str, Any]) -> str:
    return _seal("vomrp", _strip_key(rec, "evaluation_seal"))


# ---------------------------------------------------------------------------
# Policy validation (strict types, unknown keys block, null != weak)
# ---------------------------------------------------------------------------


def _validate_policy_dict(pol: Mapping[str, Any], label: str) -> dict[str, Any]:
    _reject_unknown_keys(pol, _ALLOWED_POLICY_KEYS, label)
    if "schema" in pol and pol["schema"] != POLICY_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{label}.schema must be {POLICY_SCHEMA!r}")
    for rk in _REQUIRED_TRUE_POLICY_KEYS:
        if rk in pol:
            v = _require_strict_bool(pol[rk], f"{label}.{rk}")
            if not v:
                raise VocabOverlapMappingFailure("policy_error", f"{label}.{rk} cannot be disabled")
    for fk in _REQUIRED_FALSE_POLICY_KEYS:
        if fk in pol:
            v = _require_strict_bool(pol[fk], f"{label}.{fk}")
            if v:
                raise VocabOverlapMappingFailure("policy_error", f"{label}.{fk} cannot be enabled")
    out = dict(DEFAULT_POLICY)
    out["min_source_terms"] = _require_strict_int(pol.get("min_source_terms", DEFAULT_POLICY["min_source_terms"]), f"{label}.min_source_terms", lo=1, hi=_MAX_COUNT_CEILING)
    out["min_accounted_pct"] = _require_strict_int(pol.get("min_accounted_pct", DEFAULT_POLICY["min_accounted_pct"]), f"{label}.min_accounted_pct", lo=1, hi=100)
    for bk in ("max_terms", "max_vocabularies", "max_mappings", "max_evidence", "max_provenance", "max_unmapped", "max_unknown", "max_stale", "max_cycles"):
        out[bk] = _require_strict_int(pol.get(bk, DEFAULT_POLICY[bk]), f"{label}.{bk}", lo=1, hi=_MAX_COUNT_CEILING)
    out["max_age_seconds"] = _require_strict_int(pol.get("max_age_seconds", DEFAULT_POLICY["max_age_seconds"]), f"{label}.max_age_seconds", lo=_MIN_AGE_SECONDS_FLOOR, hi=_MAX_AGE_SECONDS_CEILING)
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
    mapping_set_id: str,
    recorded_at_utc: str,
    expected_source_term_ids: Sequence[str] = (),
    expected_target_term_ids: Sequence[str] = (),
    expected_source_vocab_ids: Sequence[str] = (),
    expected_target_vocab_ids: Sequence[str] = (),
    expected_mapping_ids: Sequence[str] = (),
    expected_evidence_ids: Sequence[str] = (),
    expected_provenance_ids: Sequence[str] = (),
    expected_unmapped_ids: Sequence[str] = (),
    expected_unknown_ids: Sequence[str] = (),
    expected_stale_ids: Sequence[str] = (),
    expected_cycle_ids: Sequence[str] = (),
    expected_actors: Sequence[str] | None = None,
    expected_source_denominator: int | None = None,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    st_ids = sorted(set(_require_clean_id_list(list(expected_source_term_ids), "expected_source_term_ids")))
    tt_ids = sorted(set(_require_clean_id_list(list(expected_target_term_ids), "expected_target_term_ids")))
    sv_ids = sorted(set(_require_clean_id_list(list(expected_source_vocab_ids), "expected_source_vocab_ids")))
    tv_ids = sorted(set(_require_clean_id_list(list(expected_target_vocab_ids), "expected_target_vocab_ids")))
    mp_ids = sorted(set(_require_clean_id_list(list(expected_mapping_ids), "expected_mapping_ids")))
    ev_ids = sorted(set(_require_clean_id_list(list(expected_evidence_ids), "expected_evidence_ids")))
    pr_ids = sorted(set(_require_clean_id_list(list(expected_provenance_ids), "expected_provenance_ids")))
    um_ids = sorted(set(_require_clean_id_list(list(expected_unmapped_ids), "expected_unmapped_ids")))
    uk_ids = sorted(set(_require_clean_id_list(list(expected_unknown_ids), "expected_unknown_ids")))
    sl_ids = sorted(set(_require_clean_id_list(list(expected_stale_ids), "expected_stale_ids")))
    cy_ids = sorted(set(_require_clean_id_list(list(expected_cycle_ids), "expected_cycle_ids")))
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "inventory_label": _require_opt_text(inventory_label, "inventory_label", max_len=128),
        "recorded_at_utc": recorded_at_utc,
        "expected_source_term_ids": st_ids,
        "expected_target_term_ids": tt_ids,
        "expected_source_vocab_ids": sv_ids,
        "expected_target_vocab_ids": tv_ids,
        "expected_mapping_ids": mp_ids,
        "expected_evidence_ids": ev_ids,
        "expected_provenance_ids": pr_ids,
        "expected_unmapped_ids": um_ids,
        "expected_unknown_ids": uk_ids,
        "expected_stale_ids": sl_ids,
        "expected_cycle_ids": cy_ids,
        "declared_source_term_count": len(st_ids),
        "declared_target_term_count": len(tt_ids),
        "declared_source_vocab_count": len(sv_ids),
        "declared_target_vocab_count": len(tv_ids),
        "declared_mapping_count": len(mp_ids),
        "declared_evidence_count": len(ev_ids),
        "declared_provenance_count": len(pr_ids),
        "declared_unmapped_count": len(um_ids),
        "declared_unknown_count": len(uk_ids),
        "declared_stale_count": len(sl_ids),
        "declared_cycle_count": len(cy_ids),
        "expected_source_denominator": (
            _require_strict_int(expected_source_denominator, "expected_source_denominator", lo=1, hi=_MAX_COUNT_CEILING)
            if expected_source_denominator is not None
            else len(st_ids) if st_ids else None
        ),
    }
    if expected_actors is not None:
        rec["expected_actors"] = sorted(set(_require_clean_id_list(list(expected_actors), "expected_actors")))
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_term_record(
    *,
    side: str,
    term_id: str,
    mapping_set_id: str,
    term: str,
    iri: str,
    vocab_id: str,
    vocabulary: str,
    version: str,
    definition: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    schema = SOURCE_TERM_SCHEMA if side == "source" else TARGET_TERM_SCHEMA if side == "target" else None
    if schema is None:
        raise VocabOverlapMappingFailure("schema_error", f"side must be 'source' or 'target', got {side!r}")
    rec: dict[str, Any] = {
        "schema": schema,
        "term_id": _require_clean_id(term_id, "term_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "term": _require_text(term, "term", max_len=128),
        "iri": _require_text(iri, "iri", max_len=256),
        "vocab_id": _require_clean_id(vocab_id, "vocab_id"),
        "vocabulary": _require_text(vocabulary, "vocabulary", max_len=64),
        "version": _require_text(version, "version", max_len=32),
        "definition": _require_text(definition, "definition", max_len=1024),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["term_seal"] = compute_term_seal(rec)
    return rec


def build_vocab_record(
    *,
    vocab_id: str,
    mapping_set_id: str,
    side: str,
    vocabulary: str,
    namespace_iri: str,
    version: str,
    term_ids: Sequence[str],
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    if side not in ("source", "target"):
        raise VocabOverlapMappingFailure("schema_error", f"side must be 'source' or 'target', got {side!r}")
    rec: dict[str, Any] = {
        "schema": VOCAB_SCHEMA,
        "vocab_id": _require_clean_id(vocab_id, "vocab_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "side": side,
        "vocabulary": _require_text(vocabulary, "vocabulary", max_len=64),
        "namespace_iri": _require_text(namespace_iri, "namespace_iri", max_len=256),
        "version": _require_text(version, "version", max_len=32),
        "term_ids": sorted(set(_require_clean_id_list(list(term_ids), "term_ids"))),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["vocab_seal"] = compute_vocab_seal(rec)
    return rec


def build_evidence_record(
    *,
    evidence_id: str,
    mapping_set_id: str,
    mapping_id: str,
    source_term_id: str,
    target_term_id: str,
    comparison_basis: str = "definition_and_properties",
    definition_relation: str = "equivalent",
    property_relation: str = "identical",
    shared_properties: Sequence[str] = (),
    source_only_properties: Sequence[str] = (),
    target_only_properties: Sequence[str] = (),
    comparison_summary: str = "Definition and property comparison verified for declared mapping.",
    evidence_digest: str | None = None,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    sh = sorted(set(_require_clean_id_list(list(shared_properties), "shared_properties")))
    so = sorted(set(_require_clean_id_list(list(source_only_properties), "source_only_properties")))
    to = sorted(set(_require_clean_id_list(list(target_only_properties), "target_only_properties")))
    summary = _require_text(comparison_summary, "comparison_summary", max_len=512)
    dig = (
        _require_sha256_digest(evidence_digest, "evidence_digest")
        if evidence_digest is not None
        else compute_evidence_digest(
            comparison_basis=comparison_basis,
            definition_relation=definition_relation,
            property_relation=property_relation,
            shared_properties=sh,
            source_only_properties=so,
            target_only_properties=to,
            comparison_summary=summary,
        )
    )
    rec: dict[str, Any] = {
        "schema": EVIDENCE_SCHEMA,
        "evidence_id": _require_clean_id(evidence_id, "evidence_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "mapping_id": _require_clean_id(mapping_id, "mapping_id"),
        "source_term_id": _require_clean_id(source_term_id, "source_term_id"),
        "target_term_id": _require_clean_id(target_term_id, "target_term_id"),
        "comparison_basis": _require_text(comparison_basis, "comparison_basis", max_len=48),
        "definition_relation": _require_text(definition_relation, "definition_relation", max_len=48),
        "property_relation": _require_text(property_relation, "property_relation", max_len=48),
        "shared_properties": sh,
        "source_only_properties": so,
        "target_only_properties": to,
        "comparison_summary": summary,
        "evidence_digest": dig,
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["evidence_seal"] = compute_evidence_seal(rec)
    return rec


def build_provenance_record(
    *,
    provenance_id: str,
    mapping_set_id: str,
    mapping_id: str,
    recorded_by: str | None,
    source_span: str | None,
    polarity_text: str = "Mapping provenance verified and bound to declared vocabulary versions.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": PROVENANCE_SCHEMA,
        "provenance_id": _require_clean_id(provenance_id, "provenance_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "mapping_id": _require_clean_id(mapping_id, "mapping_id"),
        "recorded_by": _require_opt_text(recorded_by, "recorded_by", max_len=128),
        "source_span": _require_opt_text(source_span, "source_span", max_len=256),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["provenance_seal"] = compute_provenance_seal(rec)
    return rec


def build_mapping_record(
    *,
    mapping_id: str,
    mapping_set_id: str,
    source_term_id: str,
    target_term_id: str,
    source_vocab_id: str,
    source_version: str,
    target_vocab_id: str,
    target_version: str,
    declared_kind: str,
    declared_status: str = "verified",
    evidence_id: str | None,
    provenance_id: str | None,
    label_similarity_score: float | None = None,
    polarity_text: str = "Vocabulary mapping verified from declared definition and property comparison.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": MAPPING_SCHEMA,
        "mapping_id": _require_clean_id(mapping_id, "mapping_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "source_term_id": _require_clean_id(source_term_id, "source_term_id"),
        "target_term_id": _require_clean_id(target_term_id, "target_term_id"),
        "source_vocab_id": _require_clean_id(source_vocab_id, "source_vocab_id"),
        "source_version": _require_text(source_version, "source_version", max_len=32),
        "target_vocab_id": _require_clean_id(target_vocab_id, "target_vocab_id"),
        "target_version": _require_text(target_version, "target_version", max_len=32),
        "declared_kind": _require_text(declared_kind, "declared_kind", max_len=128),
        "declared_status": _require_text(declared_status, "declared_status", max_len=32),
        "evidence_id": _require_opt_clean_id(evidence_id, "evidence_id"),
        "provenance_id": _require_opt_clean_id(provenance_id, "provenance_id"),
        "label_similarity_score": _require_opt_unit_float(label_similarity_score, "label_similarity_score"),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["mapping_seal"] = compute_mapping_seal(rec)
    return rec


def build_unmapped_record(
    *,
    unmapped_id: str,
    mapping_set_id: str,
    source_term_id: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": UNMAPPED_SCHEMA,
        "unmapped_id": _require_clean_id(unmapped_id, "unmapped_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "source_term_id": _require_clean_id(source_term_id, "source_term_id"),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["unmapped_seal"] = compute_unmapped_seal(rec)
    return rec


def build_unknown_record(
    *,
    unknown_id: str,
    mapping_set_id: str,
    source_term_id: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": UNKNOWN_SCHEMA,
        "unknown_id": _require_clean_id(unknown_id, "unknown_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "source_term_id": _require_clean_id(source_term_id, "source_term_id"),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["unknown_seal"] = compute_unknown_seal(rec)
    return rec


def build_stale_record(
    *,
    stale_id: str,
    mapping_set_id: str,
    mapping_id: str,
    stale_reason: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": STALE_SCHEMA,
        "stale_id": _require_clean_id(stale_id, "stale_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "mapping_id": _require_clean_id(mapping_id, "mapping_id"),
        "stale_reason": _require_text(stale_reason, "stale_reason", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["stale_seal"] = compute_stale_seal(rec)
    return rec


def build_cycle_record(
    *,
    cycle_id: str,
    mapping_set_id: str,
    term_ids: Sequence[str],
    cycle_kind: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CYCLE_SCHEMA,
        "cycle_id": _require_clean_id(cycle_id, "cycle_id"),
        "mapping_set_id": _require_clean_id(mapping_set_id, "mapping_set_id"),
        "term_ids": _require_clean_id_list(list(term_ids), "term_ids"),
        "cycle_kind": _require_text(cycle_kind, "cycle_kind", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["cycle_seal"] = compute_cycle_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Strict validators
# ---------------------------------------------------------------------------


def _validate_inventory(raw: Mapping[str, Any], label: str) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, label)
    _reject_unknown_keys(m, _ALLOWED_INVENTORY_KEYS, label)
    if m.get("schema") != INVENTORY_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{label}.schema must be {INVENTORY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{label}.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(m.get("inventory_id"), f"{label}.inventory_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{label}.mapping_set_id"),
        "inventory_label": _require_opt_text(m.get("inventory_label"), f"{label}.inventory_label", max_len=128),
        "recorded_at_utc": m["recorded_at_utc"],
    }
    for ek in (
        "expected_source_term_ids",
        "expected_target_term_ids",
        "expected_source_vocab_ids",
        "expected_target_vocab_ids",
        "expected_mapping_ids",
        "expected_evidence_ids",
        "expected_provenance_ids",
        "expected_unmapped_ids",
        "expected_unknown_ids",
        "expected_stale_ids",
        "expected_cycle_ids",
    ):
        rec[ek] = _require_clean_id_list(m.get(ek, []), f"{label}.{ek}")
    for ck in (
        "declared_source_term_count",
        "declared_target_term_count",
        "declared_source_vocab_count",
        "declared_target_vocab_count",
        "declared_mapping_count",
        "declared_evidence_count",
        "declared_provenance_count",
        "declared_unmapped_count",
        "declared_unknown_count",
        "declared_stale_count",
        "declared_cycle_count",
    ):
        rec[ck] = _require_strict_int(m.get(ck, 0), f"{label}.{ck}", lo=0, hi=_MAX_COUNT_CEILING)
    sd = m.get("expected_source_denominator")
    rec["expected_source_denominator"] = (
        _require_strict_int(sd, f"{label}.expected_source_denominator", lo=1, hi=_MAX_COUNT_CEILING) if sd is not None else None
    )
    if "expected_actors" in m:
        rec["expected_actors"] = _require_clean_id_list(m.get("expected_actors"), f"{label}.expected_actors")
    unsealed, forged = _check_seal(m, "inventory_seal", compute_inventory_seal)
    return rec, unsealed, forged


def _validate_term(raw: Mapping[str, Any], side: str, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"{side}_terms[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_TERM_KEYS, lbl)
    exp_schema = SOURCE_TERM_SCHEMA if side == "source" else TARGET_TERM_SCHEMA
    if m.get("schema") != exp_schema:
        raise VocabOverlapMappingFailure("schema_error", f"{lbl}.schema must be {exp_schema!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": exp_schema,
        "term_id": _require_clean_id(m.get("term_id"), f"{lbl}.term_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{lbl}.mapping_set_id"),
        "term": _require_text(m.get("term"), f"{lbl}.term", max_len=128),
        "iri": _require_text(m.get("iri"), f"{lbl}.iri", max_len=256),
        "vocab_id": _require_clean_id(m.get("vocab_id"), f"{lbl}.vocab_id"),
        "vocabulary": _require_text(m.get("vocabulary"), f"{lbl}.vocabulary", max_len=64),
        "version": _require_text(m.get("version"), f"{lbl}.version", max_len=32),
        "definition": _require_text(m.get("definition"), f"{lbl}.definition", max_len=1024),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "term_seal", compute_term_seal)
    return rec, unsealed, forged


def _validate_vocab(raw: Mapping[str, Any], side: str, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"{side}_vocabularies[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_VOCAB_KEYS, lbl)
    if m.get("schema") != VOCAB_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{lbl}.schema must be {VOCAB_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    v_side = _require_text(m.get("side"), f"{lbl}.side", max_len=16)
    rec = {
        "schema": VOCAB_SCHEMA,
        "vocab_id": _require_clean_id(m.get("vocab_id"), f"{lbl}.vocab_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{lbl}.mapping_set_id"),
        "side": v_side,
        "vocabulary": _require_text(m.get("vocabulary"), f"{lbl}.vocabulary", max_len=64),
        "namespace_iri": _require_text(m.get("namespace_iri"), f"{lbl}.namespace_iri", max_len=256),
        "version": _require_text(m.get("version"), f"{lbl}.version", max_len=32),
        "term_ids": _require_clean_id_list(m.get("term_ids", []), f"{lbl}.term_ids"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "vocab_seal", compute_vocab_seal)
    return rec, unsealed, forged


def _validate_mapping(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"mappings[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_MAPPING_KEYS, lbl)
    if m.get("schema") != MAPPING_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{lbl}.schema must be {MAPPING_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": MAPPING_SCHEMA,
        "mapping_id": _require_clean_id(m.get("mapping_id"), f"{lbl}.mapping_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{lbl}.mapping_set_id"),
        "source_term_id": _require_clean_id(m.get("source_term_id"), f"{lbl}.source_term_id"),
        "target_term_id": _require_clean_id(m.get("target_term_id"), f"{lbl}.target_term_id"),
        "source_vocab_id": _require_clean_id(m.get("source_vocab_id"), f"{lbl}.source_vocab_id"),
        "source_version": _require_text(m.get("source_version"), f"{lbl}.source_version", max_len=32),
        "target_vocab_id": _require_clean_id(m.get("target_vocab_id"), f"{lbl}.target_vocab_id"),
        "target_version": _require_text(m.get("target_version"), f"{lbl}.target_version", max_len=32),
        "declared_kind": _require_text(m.get("declared_kind"), f"{lbl}.declared_kind", max_len=128),
        "declared_status": _require_text(m.get("declared_status"), f"{lbl}.declared_status", max_len=32),
        "evidence_id": _require_opt_clean_id(m.get("evidence_id"), f"{lbl}.evidence_id"),
        "provenance_id": _require_opt_clean_id(m.get("provenance_id"), f"{lbl}.provenance_id"),
        "label_similarity_score": _require_opt_unit_float(m.get("label_similarity_score"), f"{lbl}.label_similarity_score"),
        "polarity_text": _require_text(m.get("polarity_text"), f"{lbl}.polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "mapping_seal", compute_mapping_seal)
    return rec, unsealed, forged


def _validate_evidence(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"evidence_records[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_EVIDENCE_KEYS, lbl)
    if m.get("schema") != EVIDENCE_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{lbl}.schema must be {EVIDENCE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": EVIDENCE_SCHEMA,
        "evidence_id": _require_clean_id(m.get("evidence_id"), f"{lbl}.evidence_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{lbl}.mapping_set_id"),
        "mapping_id": _require_clean_id(m.get("mapping_id"), f"{lbl}.mapping_id"),
        "source_term_id": _require_clean_id(m.get("source_term_id"), f"{lbl}.source_term_id"),
        "target_term_id": _require_clean_id(m.get("target_term_id"), f"{lbl}.target_term_id"),
        "comparison_basis": _require_text(m.get("comparison_basis"), f"{lbl}.comparison_basis", max_len=48),
        "definition_relation": _require_text(m.get("definition_relation"), f"{lbl}.definition_relation", max_len=48),
        "property_relation": _require_text(m.get("property_relation"), f"{lbl}.property_relation", max_len=48),
        "shared_properties": _require_clean_id_list(m.get("shared_properties", []), f"{lbl}.shared_properties"),
        "source_only_properties": _require_clean_id_list(m.get("source_only_properties", []), f"{lbl}.source_only_properties"),
        "target_only_properties": _require_clean_id_list(m.get("target_only_properties", []), f"{lbl}.target_only_properties"),
        "comparison_summary": _require_text(m.get("comparison_summary"), f"{lbl}.comparison_summary", max_len=512),
        "evidence_digest": _require_sha256_digest(m.get("evidence_digest"), f"{lbl}.evidence_digest"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "evidence_seal", compute_evidence_seal)
    return rec, unsealed, forged


def _validate_provenance(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"provenance_records[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_PROVENANCE_KEYS, lbl)
    if m.get("schema") != PROVENANCE_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{lbl}.schema must be {PROVENANCE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": PROVENANCE_SCHEMA,
        "provenance_id": _require_clean_id(m.get("provenance_id"), f"{lbl}.provenance_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{lbl}.mapping_set_id"),
        "mapping_id": _require_clean_id(m.get("mapping_id"), f"{lbl}.mapping_id"),
        "recorded_by": _require_opt_text(m.get("recorded_by"), f"{lbl}.recorded_by", max_len=128),
        "source_span": _require_opt_text(m.get("source_span"), f"{lbl}.source_span", max_len=256),
        "polarity_text": _require_text(m.get("polarity_text"), f"{lbl}.polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "provenance_seal", compute_provenance_seal)
    return rec, unsealed, forged


def _validate_unmapped(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"unmapped_terms[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_UNMAPPED_KEYS, lbl)
    if m.get("schema") != UNMAPPED_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{lbl}.schema must be {UNMAPPED_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": UNMAPPED_SCHEMA,
        "unmapped_id": _require_clean_id(m.get("unmapped_id"), f"{lbl}.unmapped_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{lbl}.mapping_set_id"),
        "source_term_id": _require_clean_id(m.get("source_term_id"), f"{lbl}.source_term_id"),
        "reason_text": _require_text(m.get("reason_text"), f"{lbl}.reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "unmapped_seal", compute_unmapped_seal)
    return rec, unsealed, forged


def _validate_unknown(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"unknown_terms[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_UNKNOWN_KEYS, lbl)
    if m.get("schema") != UNKNOWN_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{lbl}.schema must be {UNKNOWN_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": UNKNOWN_SCHEMA,
        "unknown_id": _require_clean_id(m.get("unknown_id"), f"{lbl}.unknown_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{lbl}.mapping_set_id"),
        "source_term_id": _require_clean_id(m.get("source_term_id"), f"{lbl}.source_term_id"),
        "reason_text": _require_text(m.get("reason_text"), f"{lbl}.reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "unknown_seal", compute_unknown_seal)
    return rec, unsealed, forged


def _validate_stale(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"stale_records[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_STALE_KEYS, lbl)
    if m.get("schema") != STALE_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{lbl}.schema must be {STALE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": STALE_SCHEMA,
        "stale_id": _require_clean_id(m.get("stale_id"), f"{lbl}.stale_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{lbl}.mapping_set_id"),
        "mapping_id": _require_clean_id(m.get("mapping_id"), f"{lbl}.mapping_id"),
        "stale_reason": _require_text(m.get("stale_reason"), f"{lbl}.stale_reason", max_len=64),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "stale_seal", compute_stale_seal)
    return rec, unsealed, forged


def _validate_cycle(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"cycle_records[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_CYCLE_KEYS, lbl)
    if m.get("schema") != CYCLE_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"{lbl}.schema must be {CYCLE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": CYCLE_SCHEMA,
        "cycle_id": _require_clean_id(m.get("cycle_id"), f"{lbl}.cycle_id"),
        "mapping_set_id": _require_clean_id(m.get("mapping_set_id"), f"{lbl}.mapping_set_id"),
        "term_ids": _require_clean_id_list(m.get("term_ids", []), f"{lbl}.term_ids"),
        "cycle_kind": _require_text(m.get("cycle_kind"), f"{lbl}.cycle_kind", max_len=64),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "cycle_seal", compute_cycle_seal)
    return rec, unsealed, forged


# ---------------------------------------------------------------------------
# Mapping-kind derivation, transitivity & cycle analysis
# ---------------------------------------------------------------------------


def _derive_mapping_kind(ev: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Derive SKOS mapping kind strictly from declared definition/property comparison evidence."""
    basis = _norm_key(ev["comparison_basis"])
    drel = _norm_key(ev["definition_relation"])
    prel = _norm_key(ev["property_relation"])
    so = ev["source_only_properties"]
    to = ev["target_only_properties"]

    if basis in ("label_only", "embedding_only", "none"):
        return None, f"insufficient_basis:{basis}"
    if drel == "insufficient" or prel == "insufficient":
        return None, "insufficient_comparison_relation"
    if basis != "definition_and_properties":
        # Partial comparison cannot establish exact equivalence.
        if drel == "equivalent" or prel == "identical":
            return None, "partial_basis_cannot_prove_exact"
    if drel == "equivalent" and prel == "identical":
        if so or to:
            return None, "equivalent_with_unilateral_properties"
        return "exact", None
    if drel == "source_narrower_than_target":
        if prel in ("source_subset", "overlapping", "identical"):
            return "broad", None
        return None, "def_prop_direction_contradiction"
    if drel == "source_broader_than_target":
        if prel in ("source_superset", "overlapping", "identical"):
            return "narrow", None
        return None, "def_prop_direction_contradiction"
    if drel == "overlapping":
        if prel in ("overlapping", "identical", "source_subset", "source_superset"):
            return "close", None
        return None, "def_prop_relation_contradiction"
    if drel == "related":
        if prel in ("related", "overlapping", "disjoint"):
            return "related", None
        return None, "def_prop_relation_contradiction"
    if drel == "disjoint":
        if prel == "disjoint":
            return "none", None
        return None, "def_prop_disjoint_contradiction"
    return None, "unrecognized_comparison_shape"


def _canonical_cycle_tuple(nodes: Sequence[str]) -> tuple[str, ...]:
    if not nodes:
        return ()
    rotations = [tuple(nodes[i:]) + tuple(nodes[:i]) for i in range(len(nodes))]
    return min(rotations)


def _detect_cycles_and_chains(edges: Sequence[tuple[str, str, str, str]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[tuple[str, str], list[list[str]]]]:
    """Detect directed elementary cycles and non-exact 2-hop chains deterministically.

    Each edge is ``(src_term_id, tgt_term_id, kind, mapping_id)``.
    """
    adj: dict[str, list[tuple[str, str, str]]] = {}
    for s, t, k, mid in sorted(edges):
        if k == "none":
            continue
        adj.setdefault(s, []).append((t, k, mid))

    # 1. Detect elementary directed cycles (bounded).
    found_cycles: dict[tuple[str, ...], list[str]] = {}
    nodes = sorted(adj.keys())

    def _dfs(start: str, curr: str, path: list[str], kinds: list[str]) -> None:
        if len(found_cycles) >= _MAX_CYCLES:
            return
        for nxt, k, _ in adj.get(curr, ()):
            if nxt == start:
                canon = _canonical_cycle_tuple(path)
                if canon not in found_cycles:
                    found_cycles[canon] = list(kinds) + [k]
            elif nxt > start and nxt not in path and len(path) < _MAX_CYCLE_LEN:
                path.append(nxt)
                kinds.append(k)
                _dfs(start, nxt, path, kinds)
                path.pop()
                kinds.pop()

    for n in nodes:
        _dfs(n, n, [n], [])

    cycle_records: list[dict[str, Any]] = []
    for canon in sorted(found_cycles.keys()):
        ks = sorted(set(found_cycles[canon]))
        ckind = "self_loop" if len(canon) == 1 else "multi_hop_cycle"
        cid = "cyc-" + _sha256_hex("|".join(canon))[:10]
        cycle_records.append(
            {
                "cycle_id": cid,
                "term_ids": list(canon),
                "kinds": ks,
                "cycle_kind": ckind,
            }
        )

    # 2. Detect 2-hop (and chained) non-exact paths for transitivity guard.
    chains: list[dict[str, Any]] = []
    non_exact_pairs: dict[tuple[str, str], list[list[str]]] = {}
    seen_chains: set[tuple[str, str, str, str, str]] = set()
    for a in nodes:
        for b, k1, m1 in adj.get(a, ()):
            if b == a:
                continue
            for c, k2, m2 in adj.get(b, ()):
                if c == a or c == b:
                    continue
                if k1 == "exact" and k2 == "exact":
                    continue
                key = (a, b, c, k1, k2)
                if key in seen_chains:
                    continue
                seen_chains.add(key)
                non_exact_pairs.setdefault((a, c), []).append([k1, k2])
                chains.append(
                    {
                        "chain_id": "chn-" + _sha256_hex(f"{a}|{b}|{c}|{k1}|{k2}")[:10],
                        "path": [a, b, c],
                        "mapping_ids": [m1, m2],
                        "kinds": [k1, k2],
                        "collapsed_to_exact": False,
                    }
                )
    chains.sort(key=lambda x: (x["path"], x["kinds"]))
    return cycle_records, chains, non_exact_pairs


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_vocab_overlap_mapping(
    *,
    mapping_set_id: str | None = None,
    as_of_utc: str | None = None,
    ontology_record_kind: str = "ontology_data",
    rule_ids: Sequence[str] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    source_terms: Sequence[Mapping[str, Any]] | None = None,
    target_terms: Sequence[Mapping[str, Any]] | None = None,
    source_vocabularies: Sequence[Mapping[str, Any]] | None = None,
    target_vocabularies: Sequence[Mapping[str, Any]] | None = None,
    mappings: Sequence[Mapping[str, Any]] | None = None,
    evidence_records: Sequence[Mapping[str, Any]] | None = None,
    provenance_records: Sequence[Mapping[str, Any]] | None = None,
    unmapped_terms: Sequence[Mapping[str, Any]] | None = None,
    unknown_terms: Sequence[Mapping[str, Any]] | None = None,
    stale_records: Sequence[Mapping[str, Any]] | None = None,
    cycle_records: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    no_gaps_claimed: bool = False,
) -> dict[str, Any]:
    """Evaluate Onto #6 vocabulary overlap mapping honesty from offline records."""
    eff_policy, policy_defaulted = validate_policy(policy)
    if reference_policy is not None:
        ref_pol = _validate_policy_dict(_require_mapping(reference_policy, "reference_policy"), "reference_policy")
        for fk in ("min_source_terms", "min_accounted_pct"):
            if eff_policy[fk] < ref_pol[fk]:
                raise VocabOverlapMappingFailure("policy_error", f"policy.{fk} weaker than reference_policy")
        if eff_policy["max_age_seconds"] > ref_pol["max_age_seconds"]:
            raise VocabOverlapMappingFailure("policy_error", "policy.max_age_seconds weaker than reference_policy")

    eff_msid = _require_opt_clean_id(mapping_set_id, "mapping_set_id")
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
        if age < 0:
            refusals.append("future_timestamp_refused")
            contradictions.append(f"future_timestamp:{tag}")
        elif age > eff_policy["max_age_seconds"]:
            stale_detected = True
            reasons.append("stale_record_age_exceeded")

    def _check_owner(rec_msid: str, tag: str) -> bool:
        nonlocal eff_msid
        if eff_msid is None:
            eff_msid = rec_msid
            return True
        if rec_msid != eff_msid:
            refusals.append("cross_mapping_set_record_refused")
            contradictions.append(f"cross_mapping_set:{tag}")
            return False
        return True

    clean_decl_label = _scan_text(_require_opt_text(declared_label, "declared_label", max_len=128), "declared_label")
    clean_decl_scope = _scan_text(_require_opt_text(declared_scope, "declared_scope", max_len=128), "declared_scope")
    is_whole_claim = _is_whole_scope(clean_decl_scope)

    # Ontology data vs rules-only check.
    if eff_kind not in ONTOLOGY_RECORD_KINDS:
        out_of_inventory_count += 1
        refusals.append("out_of_inventory_ontology_kind_refused")
        contradictions.append("invalid_ontology_record_kind")
    elif eff_kind == "rules_only":
        refusals.append("rules_only_ontology_malformed_refused")
        contradictions.append("rules_only_ontology_malformed")

    # 1. Inventory & reference_inventory (weakening protection).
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
        _check_owner(inv_rec["mapping_set_id"], "inventory")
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
                ("expected_source_term_ids", "inventory_weakened_dropped_source_terms_refused"),
                ("expected_target_term_ids", "inventory_weakened_dropped_target_terms_refused"),
                ("expected_source_vocab_ids", "inventory_weakened_dropped_source_vocabs_refused"),
                ("expected_target_vocab_ids", "inventory_weakened_dropped_target_vocabs_refused"),
                ("expected_mapping_ids", "inventory_weakened_dropped_mappings_refused"),
                ("expected_evidence_ids", "inventory_weakened_dropped_evidence_refused"),
                ("expected_provenance_ids", "inventory_weakened_dropped_provenance_refused"),
                ("expected_unmapped_ids", "inventory_weakened_dropped_unmapped_refused"),
                ("expected_unknown_ids", "inventory_weakened_dropped_unknown_refused"),
                ("expected_stale_ids", "inventory_weakened_dropped_stale_refused"),
                ("expected_cycle_ids", "inventory_weakened_dropped_cycles_refused"),
            ):
                if set(ref_inv_rec[exp_key]) - set(inv_rec[exp_key]):
                    refusals.append(ref_tag)
                    contradictions.append(f"weakened_{exp_key}_vs_reference")
            if ref_inv_rec["expected_source_denominator"] is not None and inv_rec["expected_source_denominator"] is not None:
                if inv_rec["expected_source_denominator"] < ref_inv_rec["expected_source_denominator"]:
                    refusals.append("source_denominator_weakened_refused")
                    contradictions.append("source_denominator_shrunk_vs_reference")
    elif is_whole_claim:
        reasons.append("whole_scope_missing_reference_inventory")

    exp_st = set(inv_rec["expected_source_term_ids"]) if inv_rec else set()
    exp_tt = set(inv_rec["expected_target_term_ids"]) if inv_rec else set()
    exp_sv = set(inv_rec["expected_source_vocab_ids"]) if inv_rec else set()
    exp_tv = set(inv_rec["expected_target_vocab_ids"]) if inv_rec else set()
    exp_mp = set(inv_rec["expected_mapping_ids"]) if inv_rec else set()
    exp_ev = set(inv_rec["expected_evidence_ids"]) if inv_rec else set()
    exp_pr = set(inv_rec["expected_provenance_ids"]) if inv_rec else set()
    exp_um = set(inv_rec["expected_unmapped_ids"]) if inv_rec else set()
    exp_uk = set(inv_rec["expected_unknown_ids"]) if inv_rec else set()
    exp_sl = set(inv_rec["expected_stale_ids"]) if inv_rec else set()
    exp_cy = set(inv_rec["expected_cycle_ids"]) if inv_rec else set()
    exp_actors = set(inv_rec["expected_actors"]) if (inv_rec is not None and "expected_actors" in inv_rec) else None

    if inv_rec is not None and not exp_st and _is_favourable_label(inv_rec["inventory_label"]):
        reasons.append("label_only_inventory_unverified")

    # 2. Source & target vocabularies.
    def _load_vocabs(raw_seq: Sequence[Mapping[str, Any]] | None, side: str, exp_set: set[str]) -> dict[str, dict[str, Any]]:
        nonlocal missing_inv_count, unsealed_count, duplicate_count, ghost_count, out_of_inventory_count, stale_detected
        if raw_seq is None:
            missing_inv_count += 1
            reasons.append(f"missing_{side}_vocabularies")
            return {}
        items = list(raw_seq)
        if len(items) > eff_policy["max_vocabularies"]:
            raise VocabOverlapMappingFailure("bound_error", f"{side}_vocabularies exceeds max_vocabularies")
        vmap: dict[str, dict[str, Any]] = {}
        for vrec, v_unsealed, v_forged in sorted((_validate_vocab(x, side, i) for i, x in enumerate(items)), key=lambda x: x[0]["vocab_id"]):
            vid = vrec["vocab_id"]
            if v_unsealed:
                unsealed_count += 1
                reasons.append(f"unsealed_{side}_vocab_record")
            if v_forged:
                refusals.append("forged_vocab_seal_refused")
                contradictions.append(f"forged_{side}_vocab_seal:{vid}")
            _check_owner(vrec["mapping_set_id"], f"{side}_vocab:{vid}")
            _check_freshness(vrec["recorded_at_utc"], f"{side}_vocab.{vid}.recorded_at_utc")
            _scan_text(vrec["vocabulary"], f"{side}_vocab_name:{vid}")
            if vid in vmap:
                duplicate_count += 1
                refusals.append("duplicate_vocab_refused")
                contradictions.append(f"duplicate_{side}_vocab:{vid}")
                continue
            if vrec["side"] != side:
                refusals.append("vocab_side_mismatch_refused")
                contradictions.append(f"vocab_side_mismatch:{vid}:{vrec['side']}!={side}")
            iri_ok, iri_err = _validate_iri(vrec["namespace_iri"])
            if not iri_ok:
                refusals.append("invalid_or_evil_iri_refused")
                contradictions.append(f"invalid_vocab_namespace:{vid}:{iri_err}")
            if canonical_vocab_name(vrec["vocabulary"]) not in ALLOWED_VOCABULARIES:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_vocabulary_refused")
                contradictions.append(f"invalid_vocabulary:{vid}")
            if not _VERSION_RE.match(vrec["version"].strip()) or _is_degenerate_value(vrec["version"]):
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_version_refused")
                contradictions.append(f"invalid_vocab_version:{vid}")
            if not vrec["expected_present"] or (exp_set and vid not in exp_set):
                ghost_count += 1
                reasons.append(f"ghost_{side}_vocab_unresolved")
                caveats.append(f"ghost_{side}_vocab:{vid}")
            vmap[vid] = vrec
        if exp_set and set(vmap.keys()) != exp_set:
            reasons.append(f"{side}_vocab_inventory_mismatch")
        return vmap

    src_vocabs = _load_vocabs(source_vocabularies, "source", exp_sv)
    tgt_vocabs = _load_vocabs(target_vocabularies, "target", exp_tv)

    # 3. Source & target terms.
    def _load_terms(
        raw_seq: Sequence[Mapping[str, Any]] | None,
        side: str,
        exp_set: set[str],
        vmap: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        nonlocal missing_inv_count, unsealed_count, duplicate_count, ghost_count, out_of_inventory_count, stale_detected
        if raw_seq is None:
            missing_inv_count += 1
            reasons.append(f"missing_{side}_terms")
            return {}, []
        items = list(raw_seq)
        if len(items) > eff_policy["max_terms"]:
            raise VocabOverlapMappingFailure("bound_error", f"{side}_terms exceeds max_terms")
        tmap: dict[str, dict[str, Any]] = {}
        audits: list[dict[str, Any]] = []
        for trec, t_unsealed, t_forged in sorted((_validate_term(x, side, i) for i, x in enumerate(items)), key=lambda x: x[0]["term_id"]):
            tid = trec["term_id"]
            if t_unsealed:
                unsealed_count += 1
                reasons.append(f"unsealed_{side}_term_record")
            if t_forged:
                refusals.append("forged_term_seal_refused")
                contradictions.append(f"forged_{side}_term_seal:{tid}")
            _check_owner(trec["mapping_set_id"], f"{side}_term:{tid}")
            _check_freshness(trec["recorded_at_utc"], f"{side}_term.{tid}.recorded_at_utc")
            clean_lbl = _scan_text(trec["term"], f"{side}_term_label:{tid}")
            _scan_text(trec["definition"], f"{side}_term_def:{tid}")
            if tid in tmap:
                duplicate_count += 1
                refusals.append("duplicate_term_refused")
                contradictions.append(f"duplicate_{side}_term:{tid}")
                continue
            iri_ok, iri_err = _validate_iri(trec["iri"])
            if not iri_ok:
                refusals.append("invalid_or_evil_iri_refused")
                contradictions.append(f"invalid_{side}_term_iri:{tid}:{iri_err}")
            vrec = vmap.get(trec["vocab_id"])
            if vrec is None:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_vocabulary_refused")
                contradictions.append(f"{side}_term_unknown_vocab:{tid}")
            else:
                if canonical_vocab_name(trec["vocabulary"]) != canonical_vocab_name(vrec["vocabulary"]):
                    refusals.append("vocabulary_mismatch_refused")
                    contradictions.append(f"{side}_term_vocab_name_mismatch:{tid}")
                if trec["version"].strip().lower() != vrec["version"].strip().lower():
                    stale_detected = True
                    reasons.append(f"{side}_term_version_mismatch")
                if not normalize_iri_or_term(trec["iri"]).startswith(normalize_iri_or_term(vrec["namespace_iri"])):
                    refusals.append("invalid_or_evil_iri_refused")
                    contradictions.append(f"{side}_term_namespace_mismatch:{tid}")
            if not trec["expected_present"] or (exp_set and tid not in exp_set):
                ghost_count += 1
                reasons.append(f"ghost_{side}_term_unresolved")
                caveats.append(f"ghost_{side}_term:{tid}")
            # Whole-record binding on term label, definition, IRI, term_id, and vocab membership.
            lbl_raw = trec["term"]
            def_raw = trec["definition"]
            lbl_cands = [lbl_raw] + decode_obfuscated_variants(lbl_raw)[0]
            def_cands = [def_raw] + decode_obfuscated_variants(def_raw)[0]
            if _is_degenerate_value(lbl_raw):
                refusals.append("degenerate_term_label_refused")
                contradictions.append(f"degenerate_{side}_term_label:{tid}")
            elif any(_PG_PLAIN_NEG_RE.search(_pg_normalize_surface(c)) for c in lbl_cands):
                refusals.append("negated_term_label_refused")
                contradictions.append(f"negated_{side}_term_label:{tid}")
            else:
                lbl_mod = next((has_hedge_or_privative_modifier(c) for c in lbl_cands if has_hedge_or_privative_modifier(c) is not None), None)
                if lbl_mod is not None:
                    ambiguous_polarity_count += 1
                    reasons.append("ambiguous_term_label_polarity")
                    caveats.append(f"{side}_term_label_modifier:{tid}:{lbl_mod}")
            lbl_toks = _binding_tokens(lbl_raw)
            iri_toks = _binding_tokens(_iri_local_name(trec["iri"]))
            if lbl_toks and iri_toks and not (lbl_toks & iri_toks):
                refusals.append("term_label_iri_mismatch_refused")
                contradictions.append(f"{side}_term_label_iri_mismatch:{tid}")
            id_toks = _binding_tokens(tid) - _GENERIC_TERM_ID_PREFIXES
            if lbl_toks and id_toks and all(len(t) >= 3 for t in id_toks) and not (lbl_toks & id_toks):
                refusals.append("term_id_label_mismatch_refused")
                contradictions.append(f"{side}_term_id_label_mismatch:{tid}")
            if vrec is not None and vrec["term_ids"] and tid not in vrec["term_ids"]:
                refusals.append("term_missing_from_vocab_inventory_refused")
                contradictions.append(f"{side}_term_not_in_vocab_term_ids:{tid}")
            if _is_degenerate_value(def_raw):
                refusals.append("degenerate_term_definition_refused")
                contradictions.append(f"degenerate_{side}_term_definition:{tid}")
            elif any(_PG_PLAIN_NEG_RE.search(_pg_normalize_surface(c)) for c in def_cands):
                refusals.append("negated_term_definition_refused")
                contradictions.append(f"negated_{side}_term_definition:{tid}")
            else:
                def_mod = next((has_hedge_or_privative_modifier(c) for c in def_cands if has_hedge_or_privative_modifier(c) is not None), None)
                if def_mod is not None:
                    ambiguous_polarity_count += 1
                    reasons.append("ambiguous_term_definition_polarity")
                    caveats.append(f"{side}_term_def_modifier:{tid}:{def_mod}")
                def_toks = _binding_tokens(def_raw)
                if not (def_toks & _ONTOLOGY_DEF_HEADWORDS):
                    refusals.append("unrelated_term_definition_refused")
                    contradictions.append(f"unrelated_{side}_term_definition:{tid}")
            tmap[tid] = trec
            if side == "source":
                audits.append({"term_id": tid, "term": clean_lbl, "vocab_id": trec["vocab_id"], "version": trec["version"], "bucket": "pending", "absence_claimable": False})
        if exp_set and set(tmap.keys()) != exp_set:
            reasons.append(f"{side}_term_inventory_mismatch")
        return tmap, audits

    src_terms, src_term_audits = _load_terms(source_terms, "source", exp_st, src_vocabs)
    tgt_terms, _ = _load_terms(target_terms, "target", exp_tt, tgt_vocabs)

    # 4. Evidence records.
    raw_ev = [] if evidence_records is None else list(evidence_records)
    if evidence_records is None:
        missing_inv_count += 1
        reasons.append("missing_evidence_records")
    elif len(raw_ev) > eff_policy["max_evidence"]:
        raise VocabOverlapMappingFailure("bound_error", "evidence_records exceeds max_evidence")
    ev_map: dict[str, dict[str, Any]] = {}
    ev_digest_bad: set[str] = set()
    ev_forged_set: set[str] = set()
    ev_ambig_set: set[str] = set()
    for erec, e_unsealed, e_forged in sorted((_validate_evidence(x, i) for i, x in enumerate(raw_ev)), key=lambda x: x[0]["evidence_id"]):
        eid = erec["evidence_id"]
        if e_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_evidence_record")
        if e_forged:
            ev_forged_set.add(eid)
            refusals.append("forged_evidence_seal_refused")
            contradictions.append(f"forged_evidence_seal:{eid}")
        _check_owner(erec["mapping_set_id"], f"evidence:{eid}")
        _check_freshness(erec["recorded_at_utc"], f"evidence.{eid}.recorded_at_utc")
        _scan_text(erec["comparison_summary"], f"evidence_summary:{eid}")
        if eid in ev_map:
            duplicate_count += 1
            refusals.append("duplicate_evidence_refused")
            contradictions.append(f"duplicate_evidence:{eid}")
            continue
        calc_dig = compute_evidence_digest(
            comparison_basis=erec["comparison_basis"],
            definition_relation=erec["definition_relation"],
            property_relation=erec["property_relation"],
            shared_properties=erec["shared_properties"],
            source_only_properties=erec["source_only_properties"],
            target_only_properties=erec["target_only_properties"],
            comparison_summary=erec["comparison_summary"],
        )
        if erec["evidence_digest"] != calc_dig:
            ev_digest_bad.add(eid)
            refusals.append("evidence_digest_mismatch_refused")
            contradictions.append(f"evidence_digest_mismatch:{eid}")
        epol = analyze_closed_polarity(erec["comparison_summary"], role="generic", strict_affirmed=True)
        if epol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            ev_ambig_set.add(eid)
            reasons.append("ambiguous_evidence_polarity")
            caveats.append(f"evidence_polarity:{eid}:{epol.shape}")
        elif epol.polarity == "degenerate":
            refusals.append("degenerate_evidence_refused")
            contradictions.append(f"degenerate_evidence_summary:{eid}")
        elif epol.polarity == "negated":
            refusals.append("negated_evidence_refused")
            contradictions.append(f"negated_evidence_summary:{eid}")
        if _norm_key(erec["comparison_basis"]) not in COMPARISON_BASES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_comparison_basis_refused")
            contradictions.append(f"invalid_comparison_basis:{eid}")
        if _norm_key(erec["definition_relation"]) not in DEFINITION_RELATIONS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_relation_refused")
            contradictions.append(f"invalid_definition_relation:{eid}")
        if _norm_key(erec["property_relation"]) not in PROPERTY_RELATIONS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_relation_refused")
            contradictions.append(f"invalid_property_relation:{eid}")
        if not erec["expected_present"] or (exp_ev and eid not in exp_ev):
            ghost_count += 1
            reasons.append("ghost_evidence_unresolved")
            caveats.append(f"ghost_evidence:{eid}")
        ev_map[eid] = erec
    if exp_ev and set(ev_map.keys()) != exp_ev:
        reasons.append("evidence_inventory_mismatch")

    # 5. Provenance records.
    raw_pr = [] if provenance_records is None else list(provenance_records)
    if provenance_records is None:
        missing_inv_count += 1
        reasons.append("missing_provenance_records")
    elif len(raw_pr) > eff_policy["max_provenance"]:
        raise VocabOverlapMappingFailure("bound_error", "provenance_records exceeds max_provenance")
    prv_map: dict[str, dict[str, Any]] = {}
    valid_prv_ids: set[str] = set()
    for prec, p_unsealed, p_forged in sorted((_validate_provenance(x, i) for i, x in enumerate(raw_pr)), key=lambda x: x[0]["provenance_id"]):
        pid = prec["provenance_id"]
        p_ok = True
        if p_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_provenance_record")
        if p_forged:
            p_ok = False
            refusals.append("forged_provenance_seal_refused")
            contradictions.append(f"forged_provenance_seal:{pid}")
        _check_owner(prec["mapping_set_id"], f"provenance:{pid}")
        _check_freshness(prec["recorded_at_utc"], f"provenance.{pid}.recorded_at_utc")
        _scan_text(prec["recorded_by"], f"provenance_by:{pid}")
        _scan_text(prec["source_span"], f"provenance_span:{pid}")
        _scan_text(prec["polarity_text"], f"provenance_polarity:{pid}")
        if pid in prv_map:
            duplicate_count += 1
            refusals.append("duplicate_provenance_refused")
            contradictions.append(f"duplicate_provenance:{pid}")
            continue
        if prec["recorded_by"] is None or _is_degenerate_value(prec["recorded_by"]) or prec["source_span"] is None or _is_degenerate_value(prec["source_span"]):
            p_ok = False
            reasons.append("incomplete_mapping_provenance")
        elif exp_actors is not None:
            if prec["recorded_by"] not in exp_actors:
                p_ok = False
                refusals.append("unknown_provenance_actor_refused")
                contradictions.append(f"unbound_provenance_actor:{pid}")
        elif not _GENERIC_ACTOR_ID_RE.match(prec["recorded_by"].strip()):
            p_ok = False
            reasons.append("unbound_provenance_actor")
            caveats.append(f"unbound_provenance_actor:{pid}")
        ppol = analyze_closed_polarity(prec["polarity_text"], role="generic", strict_affirmed=True)
        if ppol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            p_ok = False
            reasons.append("ambiguous_provenance_polarity")
            caveats.append(f"provenance_polarity:{pid}:{ppol.shape}")
        elif ppol.polarity in ("negated", "degenerate"):
            p_ok = False
            refusals.append("invalid_provenance_polarity_refused")
            contradictions.append(f"invalid_provenance_polarity:{pid}:{ppol.polarity}")
        if not prec["expected_present"] or (exp_pr and pid not in exp_pr):
            ghost_count += 1
            reasons.append("ghost_provenance_unresolved")
            caveats.append(f"ghost_provenance:{pid}")
        prv_map[pid] = prec
        if p_ok:
            valid_prv_ids.add(pid)
    if exp_pr and set(prv_map.keys()) != exp_pr:
        reasons.append("provenance_inventory_mismatch")

    # 6. Stale records inventory.
    raw_sl = [] if stale_records is None else list(stale_records)
    if stale_records is None:
        missing_inv_count += 1
        reasons.append("missing_stale_records")
    elif len(raw_sl) > eff_policy["max_stale"]:
        raise VocabOverlapMappingFailure("bound_error", "stale_records exceeds max_stale")
    stale_map: dict[str, dict[str, Any]] = {}
    declared_stale_mapping_ids: set[str] = set()
    for srec, s_unsealed, s_forged in sorted((_validate_stale(x, i) for i, x in enumerate(raw_sl)), key=lambda x: x[0]["stale_id"]):
        sid = srec["stale_id"]
        if s_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_stale_record")
        if s_forged:
            refusals.append("forged_stale_seal_refused")
            contradictions.append(f"forged_stale_seal:{sid}")
        _check_owner(srec["mapping_set_id"], f"stale:{sid}")
        _check_freshness(srec["recorded_at_utc"], f"stale.{sid}.recorded_at_utc")
        if sid in stale_map:
            duplicate_count += 1
            refusals.append("duplicate_stale_refused")
            contradictions.append(f"duplicate_stale:{sid}")
            continue
        if _norm_key(srec["stale_reason"]) not in STALE_REASONS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_stale_reason_refused")
            contradictions.append(f"invalid_stale_reason:{sid}")
        if not srec["expected_present"] or (exp_sl and sid not in exp_sl):
            ghost_count += 1
            reasons.append("ghost_stale_unresolved")
            caveats.append(f"ghost_stale:{sid}")
        stale_map[sid] = srec
        declared_stale_mapping_ids.add(srec["mapping_id"])
    if exp_sl and set(stale_map.keys()) != exp_sl:
        reasons.append("stale_inventory_mismatch")

    # 7. Mappings inventory (derive kind, guard score-only, version-bump invalidation, pair dedup).
    raw_mp = [] if mappings is None else list(mappings)
    if mappings is None:
        missing_inv_count += 1
        reasons.append("missing_mappings")
    elif len(raw_mp) > eff_policy["max_mappings"]:
        raise VocabOverlapMappingFailure("bound_error", "mappings exceeds max_mappings")

    mp_map: dict[str, dict[str, Any]] = {}
    seen_pairs: dict[tuple[str, str], str] = {}
    mapping_audits: list[dict[str, Any]] = []
    kind_counts: dict[str, int] = {k: 0 for k in sorted(MAPPING_KINDS)}
    mapped_source_terms: set[str] = set()
    disjoint_source_terms: set[str] = set()
    derived_unknown_source_terms: set[str] = set()
    candidate_mapping_ids: list[str] = []
    stale_mapping_ids: list[str] = []
    active_edges: list[tuple[str, str, str, str]] = []
    direct_exact_pairs: set[tuple[str, str]] = set()

    for mrec, m_unsealed, m_forged in sorted((_validate_mapping(x, i) for i, x in enumerate(raw_mp)), key=lambda x: x[0]["mapping_id"]):
        mid = mrec["mapping_id"]
        src_tid = mrec["source_term_id"]
        tgt_tid = mrec["target_term_id"]
        decl_kind = canonical_mapping_kind(mrec["declared_kind"])
        decl_status = _norm_key(mrec["declared_status"])
        m_status = "verified"
        derived_kind: str | None = None
        if m_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_mapping_record")
        if m_forged:
            refusals.append("forged_mapping_seal_refused")
            contradictions.append(f"forged_mapping_seal:{mid}")
            m_status = "blocked_forged"
        if not _check_owner(mrec["mapping_set_id"], f"mapping:{mid}"):
            m_status = "blocked_cross_set"
        _check_freshness(mrec["recorded_at_utc"], f"mapping.{mid}.recorded_at_utc")
        _scan_text(mrec["polarity_text"], f"mapping_polarity:{mid}")
        if mid in mp_map:
            duplicate_count += 1
            refusals.append("duplicate_mapping_refused")
            contradictions.append(f"duplicate_mapping:{mid}")
            continue
        pair_key = (src_tid, tgt_tid)
        if pair_key in seen_pairs:
            duplicate_count += 1
            refusals.append("duplicate_mapping_pair_refused")
            contradictions.append(f"duplicate_mapping_pair:{mid}:{seen_pairs[pair_key]}")
            continue
        seen_pairs[pair_key] = mid

        if decl_kind not in MAPPING_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_mapping_kind_refused")
            contradictions.append(f"invalid_mapping_kind:{mid}")
            m_status = "blocked_invalid_kind"
        if decl_status not in DECLARED_MAPPING_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_mapping_status_refused")
            contradictions.append(f"invalid_mapping_status:{mid}")
            m_status = "blocked_invalid_status"

        st_obj = src_terms.get(src_tid)
        tt_obj = tgt_terms.get(tgt_tid)
        if st_obj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_source_term_ref_refused")
            contradictions.append(f"mapping_unknown_source_term:{mid}:{src_tid}")
            m_status = "blocked_unknown_term"
        if tt_obj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_target_term_ref_refused")
            contradictions.append(f"mapping_unknown_target_term:{mid}:{tgt_tid}")
            m_status = "blocked_unknown_term"
        if st_obj is not None or tt_obj is not None:
            map_dt = parse_iso_utc(mrec["recorded_at_utc"], f"mapping.{mid}.recorded_at_utc")
            if st_obj is not None and map_dt < parse_iso_utc(st_obj["recorded_at_utc"], f"source_term.{src_tid}.recorded_at_utc"):
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"mapping_before_source_term:{mid}:{src_tid}")
                m_status = "blocked_timestamp_order"
            if tt_obj is not None and map_dt < parse_iso_utc(tt_obj["recorded_at_utc"], f"target_term.{tgt_tid}.recorded_at_utc"):
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"mapping_before_target_term:{mid}:{tgt_tid}")
                m_status = "blocked_timestamp_order"

        sv_obj = src_vocabs.get(mrec["source_vocab_id"])
        tv_obj = tgt_vocabs.get(mrec["target_vocab_id"])
        is_stale_ver = False
        if sv_obj is None or tv_obj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_vocabulary_refused")
            contradictions.append(f"mapping_unknown_vocab:{mid}")
            m_status = "blocked_unknown_vocab"
        else:
            if mrec["source_version"].strip().lower() != sv_obj["version"].strip().lower():
                is_stale_ver = True
            if mrec["target_version"].strip().lower() != tv_obj["version"].strip().lower():
                is_stale_ver = True
            if st_obj is not None and st_obj["vocab_id"] != mrec["source_vocab_id"]:
                refusals.append("vocabulary_mismatch_refused")
                contradictions.append(f"mapping_source_vocab_mismatch:{mid}")
                m_status = "blocked_vocab_mismatch"
            if tt_obj is not None and tt_obj["vocab_id"] != mrec["target_vocab_id"]:
                refusals.append("vocabulary_mismatch_refused")
                contradictions.append(f"mapping_target_vocab_mismatch:{mid}")
                m_status = "blocked_vocab_mismatch"

        if is_stale_ver:
            stale_detected = True
            stale_mapping_ids.append(mid)
            reasons.append("version_bump_invalidated_mapping")
            if decl_status == "verified" or mid not in declared_stale_mapping_ids:
                refusals.append("stale_mapping_presented_current_refused")
                contradictions.append(f"stale_mapping_claimed_current:{mid}")
                m_status = "blocked_stale_claimed_current"
            else:
                m_status = "stale_invalidated"

        # Closed-set polarity check on mapping text.
        mpol = analyze_closed_polarity(mrec["polarity_text"], role="generic", strict_affirmed=True)
        if mpol.polarity == "degenerate":
            refusals.append("degenerate_mapping_refused")
            contradictions.append(f"degenerate_mapping_polarity:{mid}")
            m_status = "blocked_degenerate"
        elif mpol.polarity == "negated":
            if decl_kind == "exact" or decl_status == "verified":
                refusals.append("negated_mapping_refused")
                contradictions.append(f"negated_mapping_claimed_verified:{mid}")
                m_status = "blocked_negated"
            else:
                m_status = "unknown_negated"
        elif mpol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_mapping_polarity")
            caveats.append(f"mapping_polarity:{mid}:{mpol.shape}")
            if m_status == "verified":
                m_status = "unknown_polarity"

        # Provenance binding.
        pid = mrec["provenance_id"]
        if pid is None or pid not in valid_prv_ids or prv_map[pid]["mapping_id"] != mid:
            reasons.append("missing_mapping_provenance")
            if decl_kind == "exact" and decl_status == "verified":
                refusals.append("missing_provenance_exact_refused")
                contradictions.append(f"exact_without_provenance:{mid}")
                m_status = "blocked_missing_provenance"
            elif m_status == "verified":
                m_status = "candidate_missing_provenance"

        # Evidence binding & derived mapping kind (never score/label alone!).
        ev_id = mrec["evidence_id"]
        ev_obj = ev_map.get(ev_id) if ev_id is not None else None
        if ev_obj is None:
            reasons.append("missing_mapping_evidence")
            candidate_mapping_ids.append(mid)
            if decl_kind == "exact":
                refusals.append("label_only_exact_refused")
                contradictions.append(f"exact_without_evidence:{mid}")
                m_status = "blocked_missing_evidence"
            elif m_status == "verified":
                m_status = "candidate_missing_evidence"
        elif ev_id in ev_forged_set or ev_id in ev_digest_bad:
            m_status = "blocked_evidence_tampered"
        elif ev_obj["mapping_id"] != mid:
            refusals.append("evidence_mapping_mismatch_refused")
            contradictions.append(f"evidence_wrong_mapping:{mid}:{ev_id}")
            m_status = "blocked_evidence_mismatch"
        elif ev_obj["source_term_id"] != src_tid or ev_obj["target_term_id"] != tgt_tid:
            refusals.append("mapping_role_swap_refused")
            contradictions.append(f"evidence_source_target_swap:{mid}:{ev_id}")
            m_status = "blocked_role_swap"
        else:
            dk, d_err = _derive_mapping_kind(ev_obj)
            if dk is None:
                candidate_mapping_ids.append(mid)
                if d_err and d_err.startswith("insufficient_basis:"):
                    reasons.append("score_or_label_only_candidate")
                    if decl_kind == "exact":
                        refusals.append("score_only_exact_refused")
                        contradictions.append(f"score_only_claimed_exact:{mid}:{d_err}")
                        m_status = "blocked_score_only_exact"
                    elif m_status == "verified":
                        m_status = "candidate_score_only"
                else:
                    refusals.append("mapping_evidence_contradiction_refused")
                    contradictions.append(f"evidence_contradiction:{mid}:{d_err}")
                    m_status = "blocked_evidence_contradiction"
            else:
                derived_kind = dk
                if ev_id in ev_ambig_set:
                    if m_status == "verified":
                        m_status = "unknown_polarity"
                elif decl_kind != derived_kind:
                    if (decl_kind == "broad" and derived_kind == "narrow") or (decl_kind == "narrow" and derived_kind == "broad"):
                        refusals.append("mapping_direction_reversal_refused")
                        contradictions.append(f"direction_reversal:{mid}:declared={decl_kind}:derived={derived_kind}")
                    elif decl_kind == "exact":
                        refusals.append("exact_claimed_on_non_exact_refused")
                        contradictions.append(f"exact_on_{derived_kind}:{mid}")
                    else:
                        refusals.append("mapping_kind_contradiction_refused")
                        contradictions.append(f"kind_mismatch:{mid}:declared={decl_kind}:derived={derived_kind}")
                    m_status = "blocked_kind_contradiction"

        if not mrec["expected_present"] or (exp_mp and mid not in exp_mp):
            ghost_count += 1
            reasons.append("ghost_mapping_unresolved")
            caveats.append(f"ghost_mapping:{mid}")

        if derived_kind is not None and m_status == "verified":
            kind_counts[derived_kind] += 1
            if derived_kind == "exact":
                direct_exact_pairs.add((src_tid, tgt_tid))
            if derived_kind == "none":
                disjoint_source_terms.add(src_tid)
            else:
                mapped_source_terms.add(src_tid)
                active_edges.append((src_tid, tgt_tid, derived_kind, mid))
        elif derived_kind is not None and m_status == "stale_invalidated":
            derived_unknown_source_terms.add(src_tid)
        elif m_status.startswith(("candidate_", "unknown_")) and st_obj is not None:
            derived_unknown_source_terms.add(src_tid)

        mp_map[mid] = mrec
        mapping_audits.append(
            {
                "mapping_id": mid,
                "source_term_id": src_tid,
                "target_term_id": tgt_tid,
                "declared_kind": decl_kind,
                "derived_kind": derived_kind,
                "declared_status": decl_status,
                "label_similarity_score": mrec["label_similarity_score"],
                "polarity": mpol.polarity,
                "stale": is_stale_ver,
                "status": m_status,
                "absence_claimable": False,
            }
        )

    if exp_mp and set(mp_map.keys()) != exp_mp:
        reasons.append("mapping_inventory_mismatch")

    # 8. Transitivity guard & cycle detection/naming.
    detected_cycles, non_transitive_chains, non_exact_chain_pairs = _detect_cycles_and_chains(active_edges)
    # Refuse any mapping declaring exact between endpoints linked only by a non-exact chain.
    for mid, mrec in sorted(mp_map.items()):
        pair = (mrec["source_term_id"], mrec["target_term_id"])
        decl_kind = canonical_mapping_kind(mrec["declared_kind"])
        if decl_kind == "exact" and pair in non_exact_chain_pairs and pair not in direct_exact_pairs:
            refusals.append("transitivity_collapse_to_exact_refused")
            contradictions.append(f"transitivity_collapse_to_exact:{mid}:{pair[0]}->{pair[1]}")

    raw_cy = [] if cycle_records is None else list(cycle_records)
    if cycle_records is None:
        missing_inv_count += 1
        reasons.append("missing_cycle_records")
    elif len(raw_cy) > eff_policy["max_cycles"]:
        raise VocabOverlapMappingFailure("bound_error", "cycle_records exceeds max_cycles")
    cy_map: dict[str, dict[str, Any]] = {}
    declared_cycle_tuples: set[tuple[str, ...]] = set()
    for crec, c_unsealed, c_forged in sorted((_validate_cycle(x, i) for i, x in enumerate(raw_cy)), key=lambda x: x[0]["cycle_id"]):
        cid = crec["cycle_id"]
        if c_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_cycle_record")
        if c_forged:
            refusals.append("forged_cycle_seal_refused")
            contradictions.append(f"forged_cycle_seal:{cid}")
        _check_owner(crec["mapping_set_id"], f"cycle:{cid}")
        _check_freshness(crec["recorded_at_utc"], f"cycle.{cid}.recorded_at_utc")
        if cid in cy_map:
            duplicate_count += 1
            refusals.append("duplicate_cycle_refused")
            contradictions.append(f"duplicate_cycle:{cid}")
            continue
        if not crec["expected_present"] or (exp_cy and cid not in exp_cy):
            ghost_count += 1
            reasons.append("ghost_cycle_unresolved")
            caveats.append(f"ghost_cycle:{cid}")
        cy_map[cid] = crec
        declared_cycle_tuples.add(_canonical_cycle_tuple(crec["term_ids"]))
    if exp_cy and set(cy_map.keys()) != exp_cy:
        reasons.append("cycle_inventory_mismatch")
    for dcyc in detected_cycles:
        if _canonical_cycle_tuple(dcyc["term_ids"]) not in declared_cycle_tuples:
            reasons.append("undeclared_mapping_cycle")
            if eff_no_gaps or _is_favourable_label(clean_decl_label):
                refusals.append("undeclared_mapping_cycle_refused")
                contradictions.append(f"undeclared_cycle:{dcyc['cycle_id']}")

    # 9. Unmapped & unknown inventories.
    raw_um = [] if unmapped_terms is None else list(unmapped_terms)
    if unmapped_terms is None:
        missing_inv_count += 1
        reasons.append("missing_unmapped_terms")
    elif len(raw_um) > eff_policy["max_unmapped"]:
        raise VocabOverlapMappingFailure("bound_error", "unmapped_terms exceeds max_unmapped")
    um_map: dict[str, dict[str, Any]] = {}
    unmapped_source_terms: set[str] = set()
    for urec, u_unsealed, u_forged in sorted((_validate_unmapped(x, i) for i, x in enumerate(raw_um)), key=lambda x: x[0]["unmapped_id"]):
        uid = urec["unmapped_id"]
        if u_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_unmapped_record")
        if u_forged:
            refusals.append("forged_unmapped_seal_refused")
            contradictions.append(f"forged_unmapped_seal:{uid}")
        _check_owner(urec["mapping_set_id"], f"unmapped:{uid}")
        _check_freshness(urec["recorded_at_utc"], f"unmapped.{uid}.recorded_at_utc")
        _scan_text(urec["reason_text"], f"unmapped_reason:{uid}")
        if uid in um_map:
            duplicate_count += 1
            refusals.append("duplicate_unmapped_refused")
            contradictions.append(f"duplicate_unmapped:{uid}")
            continue
        if urec["source_term_id"] not in src_terms:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_source_term_ref_refused")
            contradictions.append(f"unmapped_unknown_source_term:{uid}")
        if not urec["expected_present"] or (exp_um and uid not in exp_um):
            ghost_count += 1
            reasons.append("ghost_unmapped_unresolved")
            caveats.append(f"ghost_unmapped:{uid}")
        um_map[uid] = urec
        unmapped_source_terms.add(urec["source_term_id"])
    if exp_um and set(um_map.keys()) != exp_um:
        reasons.append("unmapped_inventory_mismatch")

    raw_uk = [] if unknown_terms is None else list(unknown_terms)
    if unknown_terms is None:
        missing_inv_count += 1
        reasons.append("missing_unknown_terms")
    elif len(raw_uk) > eff_policy["max_unknown"]:
        raise VocabOverlapMappingFailure("bound_error", "unknown_terms exceeds max_unknown")
    uk_map: dict[str, dict[str, Any]] = {}
    declared_unknown_source_terms: set[str] = set()
    for krec, k_unsealed, k_forged in sorted((_validate_unknown(x, i) for i, x in enumerate(raw_uk)), key=lambda x: x[0]["unknown_id"]):
        kid = krec["unknown_id"]
        if k_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_unknown_record")
        if k_forged:
            refusals.append("forged_unknown_seal_refused")
            contradictions.append(f"forged_unknown_seal:{kid}")
        _check_owner(krec["mapping_set_id"], f"unknown:{kid}")
        _check_freshness(krec["recorded_at_utc"], f"unknown.{kid}.recorded_at_utc")
        _scan_text(krec["reason_text"], f"unknown_reason:{kid}")
        if kid in uk_map:
            duplicate_count += 1
            refusals.append("duplicate_unknown_refused")
            contradictions.append(f"duplicate_unknown:{kid}")
            continue
        if krec["source_term_id"] not in src_terms:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_source_term_ref_refused")
            contradictions.append(f"unknown_unknown_source_term:{kid}")
        if not krec["expected_present"] or (exp_uk and kid not in exp_uk):
            ghost_count += 1
            reasons.append("ghost_unknown_unresolved")
            caveats.append(f"ghost_unknown:{kid}")
        uk_map[kid] = krec
        declared_unknown_source_terms.add(krec["source_term_id"])
    if exp_uk and set(uk_map.keys()) != exp_uk:
        reasons.append("unknown_inventory_mismatch")

    # 10. Partition every source term into EXACTLY ONE bucket: mapped | unmapped | unknown.
    all_unmapped = (unmapped_source_terms | disjoint_source_terms) & set(src_terms.keys())
    all_unknown = (declared_unknown_source_terms | derived_unknown_source_terms) & set(src_terms.keys())
    all_mapped = mapped_source_terms & set(src_terms.keys())
    for tid in sorted(src_terms.keys()):
        buckets = []
        if tid in all_mapped:
            buckets.append("mapped")
        if tid in all_unmapped:
            buckets.append("unmapped")
        if tid in all_unknown:
            buckets.append("unknown")
        if len(buckets) > 1:
            refusals.append("double_counted_source_term_refused")
            contradictions.append(f"source_term_multi_bucket:{tid}:{','.join(buckets)}")
        # Check unknown->unmapped dodge (term has candidate/missing-evidence mapping AND placed in unmapped).
        if tid in unmapped_source_terms and tid in derived_unknown_source_terms:
            refusals.append("unknown_reclassified_as_unmapped_refused")
            contradictions.append(f"unknown_reclassified_unmapped:{tid}")

    accounted_terms = all_mapped | all_unmapped | all_unknown
    unaccounted_terms = sorted(set(src_terms.keys()) - accounted_terms)
    for ta in src_term_audits:
        tid = ta["term_id"]
        if tid in all_mapped:
            ta["bucket"] = "mapped"
        elif tid in all_unmapped:
            ta["bucket"] = "unmapped"
        elif tid in all_unknown:
            ta["bucket"] = "unknown"
        else:
            ta["bucket"] = "unaccounted"

    total_source = len(src_terms)
    accounted_pct = int((len(accounted_terms) * 100) // total_source) if total_source > 0 else 0

    # 11. Declared count vs present reconciliation (both directions).
    if inv_rec is not None:
        count_checks = [
            ("declared_source_term_count", len(src_terms), "source_term_count_mismatch"),
            ("declared_target_term_count", len(tgt_terms), "target_term_count_mismatch"),
            ("declared_source_vocab_count", len(src_vocabs), "source_vocab_count_mismatch"),
            ("declared_target_vocab_count", len(tgt_vocabs), "target_vocab_count_mismatch"),
            ("declared_mapping_count", len(mp_map), "mapping_count_mismatch"),
            ("declared_evidence_count", len(ev_map), "evidence_count_mismatch"),
            ("declared_provenance_count", len(prv_map), "provenance_count_mismatch"),
            ("declared_unmapped_count", len(um_map), "unmapped_count_mismatch"),
            ("declared_unknown_count", len(uk_map), "unknown_count_mismatch"),
            ("declared_stale_count", len(stale_map), "stale_count_mismatch"),
            ("declared_cycle_count", len(cy_map), "cycle_count_mismatch"),
        ]
        for key, actual, tag in count_checks:
            if inv_rec[key] != actual:
                reasons.append(tag)
                if inv_rec[key] < actual or is_whole_claim:
                    refusals.append("denominator_mismatch_refused")
                    contradictions.append(f"{tag}:{inv_rec[key]}!={actual}")
        if inv_rec["expected_source_denominator"] is not None and total_source != inv_rec["expected_source_denominator"]:
            reasons.append("source_denominator_mismatch")
            if total_source < inv_rec["expected_source_denominator"] and is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append("whole_scope_shrunk_source_terms")

    if total_source < eff_policy["min_source_terms"]:
        reasons.append("below_min_source_terms_floor")

    has_gaps = bool(all_unmapped or all_unknown or unaccounted_terms or candidate_mapping_ids or stale_mapping_ids)
    has_any_mismatch = any(r.endswith("_inventory_mismatch") or r.endswith("_count_mismatch") or r == "source_denominator_mismatch" for r in reasons)

    # Empty unmapped/unknown/conflict set on claimed complete mapping -> unknown unless denominator reconciles.
    unverified_no_gaps = False
    if eff_no_gaps or (_is_favourable_label(clean_decl_label) and not has_gaps):
        if has_gaps or detected_cycles:
            if eff_no_gaps:
                refusals.append("false_no_gaps_claim_refused")
                contradictions.append("claimed_no_gaps_with_gaps_or_cycles_present")
        elif inv_rec is None or missing_inv_count > 0 or total_source == 0 or has_any_mismatch or unaccounted_terms:
            unverified_no_gaps = True
            reasons.append("unknown_unverified_no_gaps")

    if stale_detected and _is_favourable_label(clean_decl_label):
        refusals.append("stale_mapping_presented_current_refused")
        contradictions.append("stale_presented_current")
    if _is_favourable_label(clean_decl_label) and (has_gaps or total_source == 0 or unsealed_count > 0 or "undeclared_mapping_cycle" in reasons):
        refusals.append("favourable_label_contradicts_shape_refused")
        contradictions.append("declared_label_contradicts_mapping")

    # 12. Verdict strictly from shape.
    if refusals:
        verdict = "blocked_vom_violation"
    elif unverified_no_gaps:
        verdict = "unknown_unverified_no_gaps"
    elif total_source == 0:
        verdict = "unknown_empty_source_terms"
        if "empty_source_terms" not in reasons:
            reasons.append("empty_source_terms")
    elif stale_detected:
        verdict = "unknown_stale_mapping"
    elif (
        missing_inv_count > 0
        or "whole_scope_missing_reference_inventory" in reasons
        or "label_only_inventory_unverified" in reasons
        or unsealed_count > 0
    ):
        verdict = "unknown_incomplete"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif candidate_mapping_ids or "missing_mapping_provenance" in reasons or "incomplete_mapping_provenance" in reasons:
        verdict = "unknown_missing_evidence"
    elif (
        all_unmapped
        or all_unknown
        or unaccounted_terms
        or has_any_mismatch
        or ghost_count > 0
        or "undeclared_mapping_cycle" in reasons
        or accounted_pct < eff_policy["min_accounted_pct"]
    ):
        verdict = "vom_partial_unmapped"
    else:
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["vocab_overlap_mapping"],
            {
                "inventory": inventory,
                "source_vocabularies": source_vocabularies,
                "target_vocabularies": target_vocabularies,
                "source_terms": source_terms,
                "target_terms": target_terms,
                "evidence_records": evidence_records,
                "provenance_records": provenance_records,
                "mappings": mappings,
            },
            inventory=inventory if isinstance(inventory, Mapping) else None,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_findings = _rbg_guard_complete(
            surface="vocab_overlap_mapping",
            candidate_verdict="vom_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["vocab_overlap_mapping"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_vom_violation",
        )
        for _rf in _rbg_findings:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    coverage_denominator = {
        "total_source_terms": total_source,
        "mapped_source_terms": len(all_mapped),
        "unmapped_source_terms": len(all_unmapped),
        "unknown_source_terms": len(all_unknown),
        "unaccounted_source_terms": len(unaccounted_terms),
        "accounted_pct": accounted_pct,
        "candidate_mapping_count": len(sorted(set(candidate_mapping_ids))),
        "stale_mapping_count": len(sorted(set(stale_mapping_ids))),
        "non_transitive_chain_count": len(non_transitive_chains),
        "detected_cycle_count": len(detected_cycles),
    }
    denominator = {
        "source_term_count": len(src_terms),
        "target_term_count": len(tgt_terms),
        "source_vocab_count": len(src_vocabs),
        "target_vocab_count": len(tgt_vocabs),
        "mapping_count": len(mp_map),
        "evidence_count": len(ev_map),
        "provenance_count": len(prv_map),
        "unmapped_count": len(um_map),
        "unknown_count": len(uk_map),
        "stale_count": len(stale_map),
        "cycle_count": len(cy_map),
        "rule_count": len(eff_rule_ids),
        "duplicate_count": duplicate_count,
        "ghost_count": ghost_count,
        "out_of_inventory_count": out_of_inventory_count,
        "unsealed_count": unsealed_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "mapping_set_id": eff_msid or "unset",
        "as_of_utc": eff_as_of_str,
        "ontology_record_kind": eff_kind,
        "rule_ids": eff_rule_ids,
        "verdict": verdict,
        "absence_claimable": False,
        "declared_label": clean_decl_label,
        "declared_scope": clean_decl_scope,
        "coverage_denominator": coverage_denominator,
        "denominator": denominator,
        "kind_counts": kind_counts,
        "mapped_source_term_ids": sorted(all_mapped),
        "unmapped_source_term_ids": sorted(all_unmapped),
        "unknown_source_term_ids": sorted(all_unknown),
        "unaccounted_source_term_ids": unaccounted_terms,
        "candidate_mapping_ids": sorted(set(candidate_mapping_ids)),
        "stale_mapping_ids": sorted(set(stale_mapping_ids)),
        "non_transitive_chains": non_transitive_chains,
        "detected_cycles": detected_cycles,
        "mapping_audits": mapping_audits,
        "source_term_audits": src_term_audits,
        "reasons": sorted(set(reasons)),
        "refusals": sorted(set(refusals)),
        "contradictions": sorted(set(contradictions)),
        "caveats": sorted(set(caveats)),
        "redacted_fields": sorted(set(redacted_fields)),
        "secret_shape_hits": sorted(secret_hits),
        "policy_effective": eff_policy,
        "policy_defaulted": policy_defaulted,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "limitations": list(DETECTOR_LIMITATIONS),
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


# ---------------------------------------------------------------------------
# Verifier, KG export, and surface projections
# ---------------------------------------------------------------------------


def verify_vom_report(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal, hygiene, per-item consistency, and optionally re-derive from source."""
    rep = _require_mapping(report, "report")
    _reject_unknown_keys(rep, _ALLOWED_REPORT_KEYS, "report")
    if rep.get("schema") != EVALUATION_SCHEMA:
        raise VocabOverlapMappingFailure("schema_error", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if rep.get("absence_claimable") is not False:
        raise VocabOverlapMappingFailure("tamper_error", "absence_claimable must be strictly False")
    raw_seal = rep.get("evaluation_seal")
    if type(raw_seal) is not str or not raw_seal.startswith("vomrp:"):
        raise VocabOverlapMappingFailure("tamper_error", "missing or invalid evaluation_seal")
    if raw_seal != compute_evaluation_seal(rep):
        raise VocabOverlapMappingFailure("tamper_error", "evaluation_seal mismatch (forged report)")

    # Refuse unredacted identifier/secret shapes on report surface fields.
    for fld in ("declared_label", "declared_scope"):
        fval = rep.get(fld)
        if isinstance(fval, str) and (scan_secret_shapes(fval) or _has_identifier_shape(fval)):
            raise VocabOverlapMappingFailure("tamper_error", f"unredacted identifier or secret shape in report.{fld}")
    for sa in rep.get("source_term_audits") or []:
        if isinstance(sa, Mapping):
            tval = sa.get("term")
            if isinstance(tval, str) and (scan_secret_shapes(tval) or _has_identifier_shape(tval)):
                raise VocabOverlapMappingFailure("tamper_error", "unredacted identifier or secret shape in source_term_audits.term")

    cov = _require_mapping(rep.get("coverage_denominator"), "report.coverage_denominator")
    denom = _require_mapping(rep.get("denominator"), "report.denominator")
    src_audits = rep.get("source_term_audits") or []
    mp_audits = rep.get("mapping_audits") or []
    if cov.get("total_source_terms") != len(src_audits) or denom.get("source_term_count") != len(src_audits):
        raise VocabOverlapMappingFailure("tamper_error", "source_term_count disagrees with source_term_audits")
    if denom.get("mapping_count") != len(mp_audits):
        raise VocabOverlapMappingFailure("tamper_error", "mapping_count disagrees with mapping_audits")
    if cov.get("mapped_source_terms") != len(rep.get("mapped_source_term_ids") or []):
        raise VocabOverlapMappingFailure("tamper_error", "mapped_source_terms disagrees with mapped_source_term_ids")
    if cov.get("unmapped_source_terms") != len(rep.get("unmapped_source_term_ids") or []):
        raise VocabOverlapMappingFailure("tamper_error", "unmapped_source_terms disagrees with unmapped_source_term_ids")
    if cov.get("unknown_source_terms") != len(rep.get("unknown_source_term_ids") or []):
        raise VocabOverlapMappingFailure("tamper_error", "unknown_source_terms disagrees with unknown_source_term_ids")
    if cov.get("unaccounted_source_terms") != len(rep.get("unaccounted_source_term_ids") or []):
        raise VocabOverlapMappingFailure("tamper_error", "unaccounted_source_terms disagrees with unaccounted_source_term_ids")
    if cov.get("detected_cycle_count") != len(rep.get("detected_cycles") or []):
        raise VocabOverlapMappingFailure("tamper_error", "detected_cycle_count disagrees with detected_cycles")
    if cov.get("non_transitive_chain_count") != len(rep.get("non_transitive_chains") or []):
        raise VocabOverlapMappingFailure("tamper_error", "non_transitive_chain_count disagrees with non_transitive_chains")

    if rep.get("verdict") == "vom_complete_verified":
        if rep.get("refusals") or rep.get("contradictions") or rep.get("unaccounted_source_term_ids"):
            raise VocabOverlapMappingFailure("tamper_error", "vom_complete_verified contradicts refusals/contradictions/unaccounted")
        if rep.get("unmapped_source_term_ids") or rep.get("unknown_source_term_ids") or rep.get("stale_mapping_ids") or rep.get("candidate_mapping_ids"):
            raise VocabOverlapMappingFailure("tamper_error", "vom_complete_verified contradicts unmapped/unknown/stale/candidate")
        if denom.get("unsealed_count", 0) > 0 or denom.get("duplicate_count", 0) > 0 or denom.get("ghost_count", 0) > 0:
            raise VocabOverlapMappingFailure("tamper_error", "vom_complete_verified contradicts unsealed/duplicate/ghost count")
        if cov.get("total_source_terms", 0) < 1:
            raise VocabOverlapMappingFailure("tamper_error", "vom_complete_verified cannot have zero source terms")

    if verify_source is not None:
        src = _require_mapping(verify_source, "verify_source")
        rederived = evaluate_vocab_overlap_mapping(**src)
        if rederived["evaluation_seal"] != raw_seal:
            raise VocabOverlapMappingFailure("tamper_error", "report disagrees with source-rederived evaluation")
        return {"verified": True, "mode": "source_rederived", "verdict": rederived["verdict"], "evaluation_seal": raw_seal}

    return {"verified": True, "mode": "seal_only", "verdict": rep["verdict"], "evaluation_seal": raw_seal}


def export_vom_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export verified Onto #6 verdicts and derived counts verbatim as KG triples."""
    v = verify_vom_report(report, verify_source=verify_source)
    msid = str(report["mapping_set_id"])
    subj = f"vom_set:{msid}"
    cov = report["coverage_denominator"]
    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "vom_verdict", "object": str(report["verdict"])},
        {"subject": subj, "predicate": "vom_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "vom_export_verification", "object": v["mode"]},
        {"subject": subj, "predicate": "vom_total_source_terms", "object": str(cov["total_source_terms"])},
        {"subject": subj, "predicate": "vom_mapped_source_terms", "object": str(cov["mapped_source_terms"])},
        {"subject": subj, "predicate": "vom_unmapped_source_terms", "object": str(cov["unmapped_source_terms"])},
        {"subject": subj, "predicate": "vom_unknown_source_terms", "object": str(cov["unknown_source_terms"])},
        {"subject": subj, "predicate": "vom_detected_cycles", "object": str(cov["detected_cycle_count"])},
        {"subject": subj, "predicate": "vom_non_transitive_chains", "object": str(cov["non_transitive_chain_count"])},
    ]
    if report.get("declared_label") is not None:
        triples.append({"subject": subj, "predicate": "vom_declared_label", "object": str(report["declared_label"])})
    for k, c in sorted(report["kind_counts"].items()):
        triples.append({"subject": subj, "predicate": f"vom_kind_count_{k}", "object": str(c)})
    for tid in report["unmapped_source_term_ids"]:
        triples.append({"subject": subj, "predicate": "vom_unmapped_term", "object": str(tid)})
    for tid in report["unknown_source_term_ids"]:
        triples.append({"subject": subj, "predicate": "vom_unknown_term", "object": str(tid)})
    for mid in report["stale_mapping_ids"]:
        triples.append({"subject": subj, "predicate": "vom_stale_mapping", "object": str(mid)})
    for cyc in report["detected_cycles"]:
        triples.append({"subject": subj, "predicate": "vom_cycle", "object": str(cyc["cycle_id"])})
    for ref in report["refusals"]:
        triples.append({"subject": subj, "predicate": "vom_refusal", "object": str(ref)})
    return {
        "schema": "kg_triples/1",
        "mapping_set_id": msid,
        "export_verification": v["mode"],
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    v = verify_vom_report(report, verify_source=verify_source)
    return {
        "surface": "portal_hub",
        "mapping_set_id": report["mapping_set_id"],
        "verdict": report["verdict"],
        "declared_label": report["declared_label"],
        "export_verification": v["mode"],
        "mapping_complete_verified": report["verdict"] == "vom_complete_verified",
        "coverage_denominator": dict(report["coverage_denominator"]),
        "kind_counts": dict(report["kind_counts"]),
        "absence_claimable": False,
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    v = verify_vom_report(report, verify_source=verify_source)
    vd = report["verdict"]
    return {
        "surface": "model_gateway",
        "mapping_set_id": report["mapping_set_id"],
        "verdict": vd,
        "declared_label": report["declared_label"],
        "export_verification": v["mode"],
        "must_quarantine_unverified": vd.startswith(("blocked_", "unknown_")),
        "must_surface_unmapped_notice": bool(report["unmapped_source_term_ids"] or report["unknown_source_term_ids"] or report["stale_mapping_ids"]),
        "detected_cycle_count": report["coverage_denominator"]["detected_cycle_count"],
        "absence_claimable": False,
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    v = verify_vom_report(report, verify_source=verify_source)
    return {
        "surface": "policy_compile",
        "mapping_set_id": report["mapping_set_id"],
        "verdict": report["verdict"],
        "declared_label": report["declared_label"],
        "export_verification": v["mode"],
        "refusal_count": len(report["refusals"]),
        "refusals": list(report["refusals"]),
        "policy_defaulted": bool(report["policy_defaulted"]),
        "absence_claimable": False,
    }
