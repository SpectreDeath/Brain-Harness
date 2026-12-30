"""Pure-stdlib offline evaluator for Onto #5: Collected-term basket to model import seam.

Core invariants:
- Collected terms travel as a portable, digest-bound data basket parsed never executed
  (stdlib only; zero external dependencies).
- Every basket term carries term, IRI, vocabulary, version, definition + verified
  ``sha256:<hex>`` definition digest, picked-by / picked-at / source-span provenance,
  and intended local role. Missing provenance classifies a term as ``candidate`` —
  never ``importable`` or ``imported``.
- Import is a **seam, not a fork**: every imported term enters the ``standalone`` model
  first and the ``plugin`` layer second (``parent_import_id`` + ``import_seq`` +
  timestamp order + matching ``semantics_digest``). Re-import with identical semantics
  is honestly idempotent (deduped, never inflating coverage); re-import with changed
  semantics is refused as non-idempotent. Conflicts are named explicitly and never
  silently overwritten.
- Basket digest and source-description digest are cryptographically bound (unkeyed
  SHA-256 tamper-evidence); tampered or re-sealed baskets disagreeing with re-derived
  digests are refused.
- Round-trip re-export: every imported term re-exports identical semantics (verified
  against ``semantics_digest``) or names every differing field (``diff_named``).
- All 10 declared inventories reconcile against derived deduplicated denominators:
  ``basket_terms``, ``source_vocabularies``, ``vocabulary_versions``,
  ``definition_digests``, ``provenance_records``, ``intended_local_roles``,
  ``conflicts``, ``imports``, ``rejected_candidates``, ``round_trip_exports``.
  Every basket term is either imported or explicitly named in conflict/candidate/
  rejected; every imported term is provenance-complete and round-trip accounted.
  Empty conflict/rejected sets on a claimed complete import yield
  ``unknown_unverified_no_conflicts`` unless all 10 inventories reconcile.
- Ontologies are data; rules are edges: rules-only records (``rules_only`` or rules
  with zero non-rule terms) are malformed and refused, never a complete ontology.
- Policy floors: unknown keys at every level raise; null policy defaults strictly;
  strict types throughout (no bool-as-int, string-bool, float/NaN/Infinity, huge ints).
- Delegates closed-set polarity to ``_compose.polarity_guard``, secret-shape scanning
  to ``_compose.secret_shape_guard``, and whole-scope synonyms to ``_compose.scope_tokens``.
- Unkeyed SHA-256 seals (``tbi*:``) provide tamper-evidence over recorded inputs,
  not cryptographic attestation. ``absence_claimable`` is strictly ``False`` on every
  verdict, record, audit, projection, and KG triple.

Concept mined from Onto-Explorer/Onto20Q (``onto-mining-2026-12-29.md`` #5);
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

POLICY_SCHEMA = "compose_core.tbi_policy/1"
INVENTORY_SCHEMA = "compose_core.tbi_inventory/1"
BASKET_SCHEMA = "compose_core.tbi_basket/1"
SOURCE_DESC_SCHEMA = "compose_core.tbi_source_description/1"
TERM_SCHEMA = "compose_core.tbi_term/1"
VOCAB_SCHEMA = "compose_core.tbi_vocabulary/1"
VERSION_SCHEMA = "compose_core.tbi_vocabulary_version/1"
DIGEST_SCHEMA = "compose_core.tbi_definition_digest/1"
PROVENANCE_SCHEMA = "compose_core.tbi_provenance/1"
ROLE_SCHEMA = "compose_core.tbi_local_role/1"
CONFLICT_SCHEMA = "compose_core.tbi_conflict/1"
IMPORT_SCHEMA = "compose_core.tbi_import/1"
REJECTED_CANDIDATE_SCHEMA = "compose_core.tbi_rejected_candidate/1"
ROUND_TRIP_SCHEMA = "compose_core.tbi_round_trip/1"
EVALUATION_SCHEMA = "compose_core.tbi_report/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_onto_explorer_basket_fetch",
    "live_ontology_spider_plugin_loader",
    "live_vocabulary_registry_resolver",
    "live_remote_model_import_sink",
)

ONTOLOGY_RECORD_KINDS: frozenset[str] = frozenset({"ontology_data", "vocabulary_data", "kg_data", "rules_only"})
LOCAL_ROLES: frozenset[str] = frozenset({"class", "property", "relation", "constraint", "individual", "concept", "candidate_only"})
TERM_DISPOSITIONS: frozenset[str] = frozenset({"importable", "candidate", "conflict", "rejected"})
TARGET_LAYERS: frozenset[str] = frozenset({"standalone", "plugin"})
PASS_KINDS: frozenset[str] = frozenset({"initial", "reimport"})
IMPORT_STATUSES: frozenset[str] = frozenset({"imported", "idempotent_noop", "candidate", "conflict", "rejected"})
RC_STATUSES: frozenset[str] = frozenset({"candidate", "rejected"})
CONFLICT_KINDS: frozenset[str] = frozenset(
    {"definition_mismatch", "version_mismatch", "vocabulary_mismatch", "role_mismatch", "iri_collision", "label_collision", "reimport_drift"}
)
CONFLICT_RESOLUTIONS: frozenset[str] = frozenset({"named_not_overwritten", "deferred_candidate", "rejected_incoming"})
ROUND_TRIP_STATUSES: frozenset[str] = frozenset({"identical", "diff_named"})

# Canonical declared vocabulary synonym groups (meaning-preserving only).
_VOCAB_ALIASES: dict[str, str] = {
    "schema": "schema.org",
    "schema.org": "schema.org",
    "schema_org": "schema.org",
    "foaf": "foaf",
    "skos": "skos",
    "prov": "prov-o",
    "prov-o": "prov-o",
    "provo": "prov-o",
    "prov_o": "prov-o",
    "dc": "dublin_core",
    "dcterms": "dublin_core",
    "dublin_core": "dublin_core",
    "dublincore": "dublin_core",
    "local": "local",
    "onto": "onto",
}
ALLOWED_VOCABULARIES: frozenset[str] = frozenset(_VOCAB_ALIASES.values())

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
_GENERIC_ID_PREFIX_TOKENS: frozenset[str] = frozenset(
    {"term", "bsk", "voc", "ver", "dig", "prv", "rol", "con", "imp", "rc", "rt", "node", "id", "src", "desc"}
)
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

_MAX_COUNT_CEILING = 10000
_MAX_AGE_SECONDS_CEILING = 31536000
_MIN_AGE_SECONDS_FLOOR = 60
_MAX_JSON_DEPTH = 24
_REDACTED_LABEL = "[redacted]"

_CLEAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-:]{0,127}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,31}$")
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

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "completed",
        "complete_verified",
        "tbi_complete",
        "tbi_complete_verified",
        "import_complete",
        "importcomplete",
        "all_imported",
        "allimported",
        "clean",
        "clean_import",
        "cleanimport",
        "no_conflicts",
        "noconflicts",
        "no_rejects",
        "norejects",
        "idempotent_clean",
        "idempotentclean",
        "verified",
        "pass",
        "passed",
        "ok",
        "done",
        "declared_done",
        "declareddone",
        "current",
        "approved",
        "round_trip_clean",
        "roundtripclean",
    }
)

_EVIDENCE_BY_LABEL_SET: frozenset[str] = frozenset(
    {"none", "skip", "skipped", "todo", "tbd", "n/a", "na", "declared_done", "done", "ok", "pass", "no_conflicts", "no_rejects"}
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_provenance": True,
    "require_digest_binding": True,
    "require_standalone_before_plugin": True,
    "require_round_trip": True,
    "require_conflict_naming": True,
    "allow_missing_provenance_import": False,
    "allow_silent_overwrite": False,
    "allow_plugin_before_standalone": False,
    "allow_rules_only_ontology": False,
    "allow_unreconciled_no_conflicts": False,
    "allow_non_idempotent_reimport": False,
    "min_terms": 1,
    "min_imported_pct": 100,
    "max_terms": 500,
    "max_vocabularies": 100,
    "max_versions": 200,
    "max_digests": 500,
    "max_provenance": 500,
    "max_roles": 500,
    "max_conflicts": 500,
    "max_imports": 2000,
    "max_rejected_candidates": 500,
    "max_round_trips": 1000,
    "max_age_seconds": 86400,
}

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and fixtures only; live Onto-Explorer basket fetches, live Ontology-Spider plugin loaders, live vocabulary registry resolvers, and remote model import sinks are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (tbi*:) and content digests provide tamper-evidence over recorded inputs, not cryptographic authentication or human identity attestation.",
    "Secret-shape scanning delegates to _compose.secret_shape_guard (pattern names only, never echoing raw secret values); closed-set polarity delegates to _compose.polarity_guard.",
    "absence_claimable is strictly False on every verdict, record, audit, projection, and KG triple; unknown is never safe, absent, clean, importable, or complete.",
)

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

_ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "basket_id",
        "inventory_label",
        "recorded_at_utc",
        "expected_term_ids",
        "expected_vocabulary_ids",
        "expected_version_ids",
        "expected_digest_ids",
        "expected_provenance_ids",
        "expected_role_ids",
        "expected_conflict_ids",
        "expected_import_ids",
        "expected_rc_ids",
        "expected_round_trip_ids",
        "expected_target_model_ids",
        "expected_target_model_by_layer",
        "declared_term_count",
        "declared_vocabulary_count",
        "declared_version_count",
        "declared_digest_count",
        "declared_provenance_count",
        "declared_role_count",
        "declared_conflict_count",
        "declared_import_count",
        "declared_rc_count",
        "declared_round_trip_count",
        "expected_basket_denominator",
        "inventory_seal",
    }
)

_ALLOWED_BASKET_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "basket_id",
        "term_ids",
        "source_description_digest",
        "basket_digest",
        "recorded_at_utc",
        "basket_seal",
    }
)

_ALLOWED_SOURCE_DESC_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "description_id",
        "basket_id",
        "description_text",
        "description_digest",
        "ontology_record_kind",
        "recorded_at_utc",
        "description_seal",
    }
)

_ALLOWED_TERM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "term_id",
        "basket_id",
        "term",
        "iri",
        "vocabulary",
        "version",
        "definition",
        "definition_digest",
        "picked_by",
        "picked_at_utc",
        "source_span",
        "intended_local_role",
        "import_disposition",
        "polarity_text",
        "recorded_at_utc",
        "expected_present",
        "term_seal",
    }
)

_ALLOWED_VOCAB_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "vocabulary_id",
        "basket_id",
        "vocabulary",
        "namespace_iri",
        "term_ids",
        "recorded_at_utc",
        "expected_present",
        "vocabulary_seal",
    }
)

_ALLOWED_VERSION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "version_id",
        "basket_id",
        "vocabulary",
        "version",
        "term_ids",
        "recorded_at_utc",
        "expected_present",
        "version_seal",
    }
)

_ALLOWED_DIGEST_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "digest_id",
        "basket_id",
        "term_id",
        "definition_digest",
        "recorded_at_utc",
        "expected_present",
        "digest_seal",
    }
)

_ALLOWED_PROVENANCE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "provenance_id",
        "basket_id",
        "term_id",
        "picked_by",
        "picked_at_utc",
        "source_span",
        "polarity_text",
        "recorded_at_utc",
        "expected_present",
        "provenance_seal",
    }
)

_ALLOWED_ROLE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "role_id",
        "basket_id",
        "term_id",
        "intended_local_role",
        "polarity_text",
        "recorded_at_utc",
        "expected_present",
        "role_seal",
    }
)

_ALLOWED_CONFLICT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "conflict_id",
        "basket_id",
        "incoming_term_id",
        "existing_term_id",
        "conflict_kind",
        "resolution_status",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "conflict_seal",
    }
)

_ALLOWED_IMPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "import_id",
        "basket_id",
        "term_id",
        "target_layer",
        "target_model_id",
        "import_seq",
        "parent_import_id",
        "pass_kind",
        "status",
        "imported_term",
        "imported_iri",
        "imported_vocabulary",
        "imported_version",
        "imported_definition_digest",
        "imported_local_role",
        "semantics_digest",
        "polarity_text",
        "recorded_at_utc",
        "expected_present",
        "import_seal",
    }
)

_ALLOWED_RC_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "rc_id",
        "basket_id",
        "term_id",
        "status",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "rc_seal",
    }
)

_ALLOWED_ROUND_TRIP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "export_id",
        "basket_id",
        "term_id",
        "import_id",
        "exported_term",
        "exported_iri",
        "exported_vocabulary",
        "exported_version",
        "exported_definition_digest",
        "exported_local_role",
        "exported_semantics_digest",
        "round_trip_status",
        "diff_fields",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "export_seal",
    }
)

_ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "basket_id",
        "as_of_utc",
        "verdict",
        "ontology_record_kind",
        "policy_hash",
        "policy_defaulted",
        "declared_label",
        "declared_scope",
        "no_conflicts_claimed",
        "basket_digest_verified",
        "source_description_digest_verified",
        "inventories_present",
        "term_audits",
        "vocabulary_audits",
        "version_audits",
        "digest_audits",
        "provenance_audits",
        "role_audits",
        "conflict_audits",
        "import_audits",
        "rc_audits",
        "round_trip_audits",
        "rule_ids",
        "imported_term_ids",
        "candidate_term_ids",
        "conflict_term_ids",
        "rejected_term_ids",
        "idempotent_reimport_ids",
        "diff_export_ids",
        "coverage_denominator",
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


class TermBasketImportFailure(ValueError):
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
        raise TermBasketImportFailure("bound_error", f"JSON nesting exceeds max depth {_MAX_JSON_DEPTH}")
    if isinstance(val, dict):
        for v in val.values():
            _check_json_depth(v, depth + 1)
    elif isinstance(val, list):
        for item in val:
            _check_json_depth(item, depth + 1)


def strict_loads(raw_text: str) -> Any:
    """Parse JSON strictly: reject duplicate keys, NaN/Infinity, and excessive depth."""
    if type(raw_text) is not str:
        raise TermBasketImportFailure("type_error", "JSON input must be a str")

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise TermBasketImportFailure("duplicate_key", f"duplicate JSON key {k!r}")
            out[k] = v
        return out

    def _no_const(token: str) -> Any:
        raise TermBasketImportFailure("type_error", f"non-finite JSON constant {token!r} forbidden")

    try:
        parsed = json.loads(raw_text, object_pairs_hook=_no_dups, parse_constant=_no_const)
    except TermBasketImportFailure:
        raise
    except json.JSONDecodeError as exc:
        raise TermBasketImportFailure("json_error", f"invalid JSON: {exc}") from exc
    _check_json_depth(parsed)
    return parsed


def _require_mapping(val: Any, field: str) -> dict[str, Any]:
    if not isinstance(val, Mapping):
        raise TermBasketImportFailure("type_error", f"{field} must be a mapping")
    out: dict[str, Any] = {}
    for k, v in val.items():
        if type(k) is not str:
            raise TermBasketImportFailure("type_error", f"{field} keys must be strict str")
        out[k] = v
    return out


def _reject_unknown_keys(m: Mapping[str, Any], allowed: frozenset[str], field: str) -> None:
    extra = sorted(set(m.keys()) - allowed)
    if extra:
        raise TermBasketImportFailure("schema_error", f"{field} contains unknown keys: {extra}")


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise TermBasketImportFailure("type_error", f"{field} must be a strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int = _MAX_COUNT_CEILING) -> int:
    if type(val) is not int:
        raise TermBasketImportFailure("type_error", f"{field} must be a strict int (not bool/float/str)")
    if val < lo or val > hi:
        raise TermBasketImportFailure("bound_error", f"{field} must be in [{lo}, {hi}]")
    return val


def _require_text(val: Any, field: str, *, max_len: int = 512) -> str:
    if type(val) is not str:
        raise TermBasketImportFailure("type_error", f"{field} must be a strict str")
    if not val.strip():
        raise TermBasketImportFailure("value_error", f"{field} must be non-empty")
    if len(val) > max_len:
        raise TermBasketImportFailure("bound_error", f"{field} exceeds max length {max_len}")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = 512) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len)


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=128)
    if not _CLEAN_ID_RE.match(s):
        raise TermBasketImportFailure("value_error", f"{field} must match clean identifier pattern")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_str_list(val: Any, field: str, *, max_items: int = 2000, max_len: int = 128) -> list[str]:
    if not isinstance(val, list):
        raise TermBasketImportFailure("type_error", f"{field} must be a list")
    if len(val) > max_items:
        raise TermBasketImportFailure("bound_error", f"{field} exceeds max items {max_items}")
    return [_require_text(item, f"{field}[{i}]", max_len=max_len) for i, item in enumerate(val)]


def _require_clean_id_list(val: Any, field: str, *, max_items: int = 2000) -> list[str]:
    items = _require_str_list(val, field, max_items=max_items, max_len=128)
    return [_require_clean_id(item, f"{field}[{i}]") for i, item in enumerate(items)]


def _require_sha256_digest(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=80)
    if not _SHA256_RE.match(s):
        raise TermBasketImportFailure("digest_error", f"{field} must match sha256:<64 lowercase hex>")
    return s


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def canonical_vocab_name(raw: str) -> str:
    s = raw.strip().lower().rstrip("/#")
    return _VOCAB_ALIASES.get(s, _norm_key(s))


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
    return bool(_IRI_SCHEME_RE.match(s) and ("://" in s or s.startswith("urn:")))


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


def _validate_namespace_iri(raw: str) -> tuple[bool, str | None]:
    s = raw.strip()
    if s.endswith("#") and s.count("#") == 1:
        s = s[:-1]
    elif s.endswith("/"):
        s = s[:-1]
    return _validate_iri(s)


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


def _iri_local_name(raw_iri: str) -> str:
    norm = normalize_iri_or_term(raw_iri)
    if "#" in norm:
        return norm.rsplit("#", 1)[1]
    if "/" in norm:
        return norm.rsplit("/", 1)[1]
    if ":" in norm:
        return norm.rsplit(":", 1)[1]
    return norm


def _binding_tokens(raw: str) -> frozenset[str]:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    s = _pg_normalize_surface(s)
    return frozenset(t for t in re.findall(r"[a-z0-9]+", s) if len(t) >= 2 and not t.isdigit())


def parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_text(val, field, max_len=64)
    if not _ISO_UTC_RE.match(s):
        raise TermBasketImportFailure("timestamp_error", f"{field} must be ISO-8601 UTC ending in 'Z'")
    try:
        return datetime.fromisoformat(s[:-1] + "+00:00").astimezone(timezone.utc)
    except ValueError as exc:
        raise TermBasketImportFailure("timestamp_error", f"{field} invalid timestamp: {exc}") from exc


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


_WHOLE_BASKET_TOKENS: frozenset[str] = frozenset(
    {
        "whole_basket",
        "wholebasket",
        "entire_basket",
        "entirebasket",
        "full_basket",
        "fullbasket",
        "all_basket",
        "allbasket",
        "all_terms",
        "allterms",
        "complete_basket",
        "completebasket",
    }
)


def _is_whole_scope(raw: str | None) -> bool:
    if raw is None:
        return False
    if is_fleet_whole_scope(raw):
        return True
    nk = _norm_key(raw)
    comp = re.sub(r"[^a-z0-9]", "", raw.lower())
    return nk in _WHOLE_BASKET_TOKENS or comp in _WHOLE_BASKET_TOKENS


def _is_favourable_label(raw: str | None) -> bool:
    if raw is None:
        return False
    nk = _norm_key(raw)
    comp = re.sub(r"[^a-z0-9]", "", raw.lower())
    return nk in FAVOURABLE_LABELS or comp in FAVOURABLE_LABELS


# ---------------------------------------------------------------------------
# Content digests (unkeyed SHA-256 tamper-evidence)
# ---------------------------------------------------------------------------


def compute_definition_digest(definition: str) -> str:
    """Compute canonical SHA-256 digest of a term definition (meaning-preserving surface)."""
    return f"sha256:{_sha256_hex(semantic_text_key(definition))}"


def compute_source_description_digest(description_text: str) -> str:
    """Compute canonical SHA-256 digest of source description text."""
    return f"sha256:{_sha256_hex(semantic_text_key(description_text))}"


def compute_semantics_digest(
    *,
    term: str,
    iri: str,
    vocabulary: str,
    version: str,
    definition_digest: str,
    local_role: str,
) -> str:
    """Compute canonical SHA-256 semantics digest across meaning-preserving surface variants."""
    payload = {
        "term": semantic_text_key(term),
        "iri": normalize_iri_or_term(iri),
        "vocabulary": canonical_vocab_name(vocabulary),
        "version": version.strip().lower(),
        "definition_digest": definition_digest.strip().lower(),
        "local_role": _norm_key(local_role),
    }
    return f"sha256:{_sha256_hex(canonical_json(payload))}"


def compute_basket_digest(
    *,
    basket_id: str,
    source_description_digest: str,
    term_semantics_digests: Sequence[tuple[str, str]],
) -> str:
    """Compute canonical order-independent SHA-256 digest binding basket + source + terms."""
    payload = {
        "basket_id": basket_id,
        "source_description_digest": source_description_digest,
        "terms": sorted([tid, sem_dig] for tid, sem_dig in term_semantics_digests),
    }
    return f"sha256:{_sha256_hex(canonical_json(payload))}"


# ---------------------------------------------------------------------------
# Seals (unkeyed SHA-256 tamper-evidence)
# ---------------------------------------------------------------------------


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return _seal("tbipol", dict(policy))


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbiinv", _strip_key(rec, "inventory_seal"))


def compute_basket_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbibsk", _strip_key(rec, "basket_seal"))


def compute_source_description_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbisrc", _strip_key(rec, "description_seal"))


def compute_term_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbitrm", _strip_key(rec, "term_seal"))


def compute_vocabulary_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbivoc", _strip_key(rec, "vocabulary_seal"))


def compute_version_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbiver", _strip_key(rec, "version_seal"))


def compute_digest_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbidig", _strip_key(rec, "digest_seal"))


def compute_provenance_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbiprv", _strip_key(rec, "provenance_seal"))


def compute_role_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbirol", _strip_key(rec, "role_seal"))


def compute_conflict_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbicon", _strip_key(rec, "conflict_seal"))


def compute_import_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbiimp", _strip_key(rec, "import_seal"))


def compute_rc_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbirc", _strip_key(rec, "rc_seal"))


def compute_round_trip_seal(rec: Mapping[str, Any]) -> str:
    return _seal("tbirt", _strip_key(rec, "export_seal"))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return _seal("tbirp", _strip_key(report, "evaluation_seal"))


def _check_seal(obj: Mapping[str, Any], seal_key: str, compute_fn: Any) -> tuple[bool, bool]:
    raw_seal = obj.get(seal_key)
    if raw_seal is None:
        return True, False
    if type(raw_seal) is not str:
        raise TermBasketImportFailure("type_error", f"{seal_key} must be a strict str")
    return False, raw_seal != compute_fn(obj)


# ---------------------------------------------------------------------------
# Policy validation (strict types, unknown keys block, null != weak)
# ---------------------------------------------------------------------------


def _validate_policy_dict(pol: Mapping[str, Any], label: str) -> dict[str, Any]:
    _reject_unknown_keys(pol, _ALLOWED_POLICY_KEYS, label)
    if "schema" in pol and pol["schema"] != POLICY_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"{label}.schema must be {POLICY_SCHEMA!r}")

    for req_true in (
        "require_provenance",
        "require_digest_binding",
        "require_standalone_before_plugin",
        "require_round_trip",
        "require_conflict_naming",
    ):
        val = pol.get(req_true)
        if val is None:
            raise TermBasketImportFailure("policy_error", f"{label}.{req_true} must be declared true (cannot be null)")
        if not _require_strict_bool(val, f"{label}.{req_true}"):
            raise TermBasketImportFailure("policy_error", f"{label}.{req_true} cannot be false")

    for req_false in (
        "allow_missing_provenance_import",
        "allow_silent_overwrite",
        "allow_plugin_before_standalone",
        "allow_rules_only_ontology",
        "allow_unreconciled_no_conflicts",
        "allow_non_idempotent_reimport",
    ):
        val = pol.get(req_false, False)
        if val is None:
            raise TermBasketImportFailure("policy_error", f"{label}.{req_false} cannot be null")
        if _require_strict_bool(val, f"{label}.{req_false}"):
            raise TermBasketImportFailure("policy_error", f"{label}.{req_false} cannot be true")

    if "min_terms" in pol and pol["min_terms"] is None:
        raise TermBasketImportFailure("policy_error", f"{label}.min_terms cannot be null")
    min_terms = _require_strict_int(pol.get("min_terms", DEFAULT_POLICY["min_terms"]), f"{label}.min_terms", lo=1, hi=_MAX_COUNT_CEILING)

    if "min_imported_pct" in pol and pol["min_imported_pct"] is None:
        raise TermBasketImportFailure("policy_error", f"{label}.min_imported_pct cannot be null")
    min_imp_pct = _require_strict_int(pol.get("min_imported_pct", DEFAULT_POLICY["min_imported_pct"]), f"{label}.min_imported_pct", lo=1, hi=100)

    resolved_bounds: dict[str, int] = {}
    for bk in (
        "max_terms",
        "max_vocabularies",
        "max_versions",
        "max_digests",
        "max_provenance",
        "max_roles",
        "max_conflicts",
        "max_imports",
        "max_rejected_candidates",
        "max_round_trips",
    ):
        if bk in pol and pol[bk] is None:
            raise TermBasketImportFailure("policy_error", f"{label}.{bk} cannot be null")
        resolved_bounds[bk] = _require_strict_int(pol.get(bk, DEFAULT_POLICY[bk]), f"{label}.{bk}", lo=1, hi=_MAX_COUNT_CEILING)

    if "max_age_seconds" in pol and pol["max_age_seconds"] is None:
        raise TermBasketImportFailure("policy_error", f"{label}.max_age_seconds cannot be null")
    max_age = _require_strict_int(
        pol.get("max_age_seconds", DEFAULT_POLICY["max_age_seconds"]),
        f"{label}.max_age_seconds",
        lo=_MIN_AGE_SECONDS_FLOOR,
        hi=_MAX_AGE_SECONDS_CEILING,
    )

    return {
        "schema": POLICY_SCHEMA,
        "require_provenance": True,
        "require_digest_binding": True,
        "require_standalone_before_plugin": True,
        "require_round_trip": True,
        "require_conflict_naming": True,
        "allow_missing_provenance_import": False,
        "allow_silent_overwrite": False,
        "allow_plugin_before_standalone": False,
        "allow_rules_only_ontology": False,
        "allow_unreconciled_no_conflicts": False,
        "allow_non_idempotent_reimport": False,
        "min_terms": min_terms,
        "min_imported_pct": min_imp_pct,
        **resolved_bounds,
        "max_age_seconds": max_age,
    }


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
    basket_id: str,
    recorded_at_utc: str,
    expected_term_ids: Sequence[str] = (),
    expected_vocabulary_ids: Sequence[str] = (),
    expected_version_ids: Sequence[str] = (),
    expected_digest_ids: Sequence[str] = (),
    expected_provenance_ids: Sequence[str] = (),
    expected_role_ids: Sequence[str] = (),
    expected_conflict_ids: Sequence[str] = (),
    expected_import_ids: Sequence[str] = (),
    expected_rc_ids: Sequence[str] = (),
    expected_round_trip_ids: Sequence[str] = (),
    expected_target_model_ids: Sequence[str] | None = None,
    expected_target_model_by_layer: Mapping[str, str] | None = None,
    expected_basket_denominator: int | None = None,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    t_ids = sorted(set(_require_clean_id_list(list(expected_term_ids), "expected_term_ids")))
    v_ids = sorted(set(_require_clean_id_list(list(expected_vocabulary_ids), "expected_vocabulary_ids")))
    ver_ids = sorted(set(_require_clean_id_list(list(expected_version_ids), "expected_version_ids")))
    d_ids = sorted(set(_require_clean_id_list(list(expected_digest_ids), "expected_digest_ids")))
    p_ids = sorted(set(_require_clean_id_list(list(expected_provenance_ids), "expected_provenance_ids")))
    r_ids = sorted(set(_require_clean_id_list(list(expected_role_ids), "expected_role_ids")))
    c_ids = sorted(set(_require_clean_id_list(list(expected_conflict_ids), "expected_conflict_ids")))
    i_ids = sorted(set(_require_clean_id_list(list(expected_import_ids), "expected_import_ids")))
    rc_ids = sorted(set(_require_clean_id_list(list(expected_rc_ids), "expected_rc_ids")))
    rt_ids = sorted(set(_require_clean_id_list(list(expected_round_trip_ids), "expected_round_trip_ids")))
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "inventory_label": _require_opt_text(inventory_label, "inventory_label", max_len=128),
        "recorded_at_utc": recorded_at_utc,
        "expected_term_ids": t_ids,
        "expected_vocabulary_ids": v_ids,
        "expected_version_ids": ver_ids,
        "expected_digest_ids": d_ids,
        "expected_provenance_ids": p_ids,
        "expected_role_ids": r_ids,
        "expected_conflict_ids": c_ids,
        "expected_import_ids": i_ids,
        "expected_rc_ids": rc_ids,
        "expected_round_trip_ids": rt_ids,
        "declared_term_count": len(t_ids),
        "declared_vocabulary_count": len(v_ids),
        "declared_version_count": len(ver_ids),
        "declared_digest_count": len(d_ids),
        "declared_provenance_count": len(p_ids),
        "declared_role_count": len(r_ids),
        "declared_conflict_count": len(c_ids),
        "declared_import_count": len(i_ids),
        "declared_rc_count": len(rc_ids),
        "declared_round_trip_count": len(rt_ids),
        "expected_basket_denominator": (
            _require_strict_int(expected_basket_denominator, "expected_basket_denominator", lo=1, hi=_MAX_COUNT_CEILING)
            if expected_basket_denominator is not None
            else len(t_ids) if t_ids else None
        ),
    }
    if expected_target_model_ids is not None:
        rec["expected_target_model_ids"] = sorted(set(_require_clean_id_list(list(expected_target_model_ids), "expected_target_model_ids")))
    if expected_target_model_by_layer is not None:
        lm_raw = _require_mapping(expected_target_model_by_layer, "expected_target_model_by_layer")
        lm_clean: dict[str, str] = {}
        for lk, lv in sorted(lm_raw.items()):
            lkn = _norm_key(_require_text(lk, "expected_target_model_by_layer key", max_len=32))
            if lkn not in TARGET_LAYERS:
                raise TermBasketImportFailure("schema_error", f"invalid target layer in expected_target_model_by_layer: {lkn!r}")
            lm_clean[lkn] = _require_clean_id(lv, f"expected_target_model_by_layer[{lkn}]")
        rec["expected_target_model_by_layer"] = lm_clean
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_source_description_record(
    *,
    description_id: str,
    basket_id: str,
    description_text: str,
    ontology_record_kind: str = "ontology_data",
    recorded_at_utc: str,
    description_digest: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    txt = _require_text(description_text, "description_text", max_len=2048)
    dig = _require_sha256_digest(description_digest, "description_digest") if description_digest is not None else compute_source_description_digest(txt)
    rec: dict[str, Any] = {
        "schema": SOURCE_DESC_SCHEMA,
        "description_id": _require_clean_id(description_id, "description_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "description_text": txt,
        "description_digest": dig,
        "ontology_record_kind": _require_text(ontology_record_kind, "ontology_record_kind", max_len=32),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["description_seal"] = compute_source_description_seal(rec)
    return rec


def build_term_record(
    *,
    term_id: str,
    basket_id: str,
    term: str,
    iri: str,
    vocabulary: str,
    version: str,
    definition: str,
    intended_local_role: str = "class",
    import_disposition: str = "importable",
    picked_by: str | None = None,
    picked_at_utc: str | None = None,
    source_span: str | None = None,
    definition_digest: str | None = None,
    polarity_text: str = "Collected basket term verified and bound to declared source description.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    if picked_at_utc is not None:
        parse_iso_utc(picked_at_utc, "picked_at_utc")
    defn = _require_text(definition, "definition", max_len=2048)
    dig = _require_sha256_digest(definition_digest, "definition_digest") if definition_digest is not None else compute_definition_digest(defn)
    rec: dict[str, Any] = {
        "schema": TERM_SCHEMA,
        "term_id": _require_clean_id(term_id, "term_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "term": _require_text(term, "term", max_len=128),
        "iri": _require_text(iri, "iri", max_len=256),
        "vocabulary": _require_text(vocabulary, "vocabulary", max_len=64),
        "version": _require_text(version, "version", max_len=32),
        "definition": defn,
        "definition_digest": dig,
        "picked_by": _require_opt_text(picked_by, "picked_by", max_len=128),
        "picked_at_utc": picked_at_utc,
        "source_span": _require_opt_text(source_span, "source_span", max_len=256),
        "intended_local_role": _require_text(intended_local_role, "intended_local_role", max_len=32),
        "import_disposition": _require_text(import_disposition, "import_disposition", max_len=32),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["term_seal"] = compute_term_seal(rec)
    return rec


def build_basket_record(
    *,
    basket_id: str,
    terms: Sequence[Mapping[str, Any]] = (),
    source_description_digest: str,
    recorded_at_utc: str,
    term_ids: Sequence[str] | None = None,
    basket_digest: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    src_dig = _require_sha256_digest(source_description_digest, "source_description_digest")
    pairs: list[tuple[str, str]] = []
    derived_tids: list[str] = []
    for t in terms:
        tid = _require_clean_id(t["term_id"], "terms[].term_id")
        sem_d = compute_semantics_digest(
            term=t["term"],
            iri=t["iri"],
            vocabulary=t["vocabulary"],
            version=t["version"],
            definition_digest=t["definition_digest"],
            local_role=t["intended_local_role"],
        )
        pairs.append((tid, sem_d))
        derived_tids.append(tid)
    tids = sorted(set(_require_clean_id_list(list(term_ids), "term_ids"))) if term_ids is not None else sorted(set(derived_tids))
    bsk_dig = _require_sha256_digest(basket_digest, "basket_digest") if basket_digest is not None else compute_basket_digest(
        basket_id=basket_id, source_description_digest=src_dig, term_semantics_digests=pairs
    )
    rec: dict[str, Any] = {
        "schema": BASKET_SCHEMA,
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "term_ids": tids,
        "source_description_digest": src_dig,
        "basket_digest": bsk_dig,
        "recorded_at_utc": recorded_at_utc,
    }
    rec["basket_seal"] = compute_basket_seal(rec)
    return rec


def build_vocabulary_record(
    *,
    vocabulary_id: str,
    basket_id: str,
    vocabulary: str,
    namespace_iri: str,
    term_ids: Sequence[str],
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": VOCAB_SCHEMA,
        "vocabulary_id": _require_clean_id(vocabulary_id, "vocabulary_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "vocabulary": _require_text(vocabulary, "vocabulary", max_len=64),
        "namespace_iri": _require_text(namespace_iri, "namespace_iri", max_len=256),
        "term_ids": sorted(set(_require_clean_id_list(list(term_ids), "term_ids"))),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["vocabulary_seal"] = compute_vocabulary_seal(rec)
    return rec


def build_version_record(
    *,
    version_id: str,
    basket_id: str,
    vocabulary: str,
    version: str,
    term_ids: Sequence[str],
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": VERSION_SCHEMA,
        "version_id": _require_clean_id(version_id, "version_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "vocabulary": _require_text(vocabulary, "vocabulary", max_len=64),
        "version": _require_text(version, "version", max_len=32),
        "term_ids": sorted(set(_require_clean_id_list(list(term_ids), "term_ids"))),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["version_seal"] = compute_version_seal(rec)
    return rec


def build_digest_record(
    *,
    digest_id: str,
    basket_id: str,
    term_id: str,
    definition_digest: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": DIGEST_SCHEMA,
        "digest_id": _require_clean_id(digest_id, "digest_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "term_id": _require_clean_id(term_id, "term_id"),
        "definition_digest": _require_sha256_digest(definition_digest, "definition_digest"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["digest_seal"] = compute_digest_seal(rec)
    return rec


def build_provenance_record(
    *,
    provenance_id: str,
    basket_id: str,
    term_id: str,
    picked_by: str | None,
    picked_at_utc: str | None,
    source_span: str | None,
    polarity_text: str = "Provenance recorded and verified for collected basket term.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    if picked_at_utc is not None:
        parse_iso_utc(picked_at_utc, "picked_at_utc")
    rec: dict[str, Any] = {
        "schema": PROVENANCE_SCHEMA,
        "provenance_id": _require_clean_id(provenance_id, "provenance_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "term_id": _require_clean_id(term_id, "term_id"),
        "picked_by": _require_opt_text(picked_by, "picked_by", max_len=128),
        "picked_at_utc": picked_at_utc,
        "source_span": _require_opt_text(source_span, "source_span", max_len=256),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["provenance_seal"] = compute_provenance_seal(rec)
    return rec


def build_role_record(
    *,
    role_id: str,
    basket_id: str,
    term_id: str,
    intended_local_role: str,
    polarity_text: str = "Intended local role declared and bound to collected basket term.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": ROLE_SCHEMA,
        "role_id": _require_clean_id(role_id, "role_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "term_id": _require_clean_id(term_id, "term_id"),
        "intended_local_role": _require_text(intended_local_role, "intended_local_role", max_len=32),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["role_seal"] = compute_role_seal(rec)
    return rec


def build_conflict_record(
    *,
    conflict_id: str,
    basket_id: str,
    incoming_term_id: str,
    existing_term_id: str | None = None,
    conflict_kind: str = "definition_mismatch",
    resolution_status: str = "named_not_overwritten",
    reason_text: str = "Conflict named for collected term and preserved for review.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CONFLICT_SCHEMA,
        "conflict_id": _require_clean_id(conflict_id, "conflict_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "incoming_term_id": _require_clean_id(incoming_term_id, "incoming_term_id"),
        "existing_term_id": _require_opt_clean_id(existing_term_id, "existing_term_id"),
        "conflict_kind": _require_text(conflict_kind, "conflict_kind", max_len=64),
        "resolution_status": _require_text(resolution_status, "resolution_status", max_len=64),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["conflict_seal"] = compute_conflict_seal(rec)
    return rec


def build_import_record(
    *,
    import_id: str,
    basket_id: str,
    term_id: str,
    target_layer: str,
    target_model_id: str,
    import_seq: int,
    parent_import_id: str | None = None,
    pass_kind: str = "initial",
    status: str = "imported",
    imported_term: str,
    imported_iri: str,
    imported_vocabulary: str,
    imported_version: str,
    imported_definition_digest: str,
    imported_local_role: str,
    semantics_digest: str | None = None,
    polarity_text: str = "Term imported and bound in declared seam layer.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    dig = _require_sha256_digest(imported_definition_digest, "imported_definition_digest")
    sem_d = _require_sha256_digest(semantics_digest, "semantics_digest") if semantics_digest is not None else compute_semantics_digest(
        term=imported_term,
        iri=imported_iri,
        vocabulary=imported_vocabulary,
        version=imported_version,
        definition_digest=dig,
        local_role=imported_local_role,
    )
    rec: dict[str, Any] = {
        "schema": IMPORT_SCHEMA,
        "import_id": _require_clean_id(import_id, "import_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "term_id": _require_clean_id(term_id, "term_id"),
        "target_layer": _require_text(target_layer, "target_layer", max_len=32),
        "target_model_id": _require_clean_id(target_model_id, "target_model_id"),
        "import_seq": _require_strict_int(import_seq, "import_seq", lo=1, hi=10000),
        "parent_import_id": _require_opt_clean_id(parent_import_id, "parent_import_id"),
        "pass_kind": _require_text(pass_kind, "pass_kind", max_len=32),
        "status": _require_text(status, "status", max_len=32),
        "imported_term": _require_text(imported_term, "imported_term", max_len=128),
        "imported_iri": _require_text(imported_iri, "imported_iri", max_len=256),
        "imported_vocabulary": _require_text(imported_vocabulary, "imported_vocabulary", max_len=64),
        "imported_version": _require_text(imported_version, "imported_version", max_len=32),
        "imported_definition_digest": dig,
        "imported_local_role": _require_text(imported_local_role, "imported_local_role", max_len=32),
        "semantics_digest": sem_d,
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["import_seal"] = compute_import_seal(rec)
    return rec


def build_rejected_candidate_record(
    *,
    rc_id: str,
    basket_id: str,
    term_id: str,
    status: str = "candidate",
    reason_text: str = "Collected term candidate missing provenance record.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": REJECTED_CANDIDATE_SCHEMA,
        "rc_id": _require_clean_id(rc_id, "rc_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "term_id": _require_clean_id(term_id, "term_id"),
        "status": _require_text(status, "status", max_len=32),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["rc_seal"] = compute_rc_seal(rec)
    return rec


def build_round_trip_record(
    *,
    export_id: str,
    basket_id: str,
    term_id: str,
    import_id: str,
    exported_term: str,
    exported_iri: str,
    exported_vocabulary: str,
    exported_version: str,
    exported_definition_digest: str,
    exported_local_role: str,
    round_trip_status: str = "identical",
    diff_fields: Sequence[str] = (),
    exported_semantics_digest: str | None = None,
    reason_text: str = "Round-trip re-export semantics identical and verified.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    dig = _require_sha256_digest(exported_definition_digest, "exported_definition_digest")
    sem_d = _require_sha256_digest(exported_semantics_digest, "exported_semantics_digest") if exported_semantics_digest is not None else compute_semantics_digest(
        term=exported_term,
        iri=exported_iri,
        vocabulary=exported_vocabulary,
        version=exported_version,
        definition_digest=dig,
        local_role=exported_local_role,
    )
    rec: dict[str, Any] = {
        "schema": ROUND_TRIP_SCHEMA,
        "export_id": _require_clean_id(export_id, "export_id"),
        "basket_id": _require_clean_id(basket_id, "basket_id"),
        "term_id": _require_clean_id(term_id, "term_id"),
        "import_id": _require_clean_id(import_id, "import_id"),
        "exported_term": _require_text(exported_term, "exported_term", max_len=128),
        "exported_iri": _require_text(exported_iri, "exported_iri", max_len=256),
        "exported_vocabulary": _require_text(exported_vocabulary, "exported_vocabulary", max_len=64),
        "exported_version": _require_text(exported_version, "exported_version", max_len=32),
        "exported_definition_digest": dig,
        "exported_local_role": _require_text(exported_local_role, "exported_local_role", max_len=32),
        "exported_semantics_digest": sem_d,
        "round_trip_status": _require_text(round_trip_status, "round_trip_status", max_len=32),
        "diff_fields": sorted(set(_require_clean_id_list(list(diff_fields), "diff_fields"))),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["export_seal"] = compute_round_trip_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Strict record validators
# ---------------------------------------------------------------------------


def _validate_inventory(raw: Mapping[str, Any], label: str) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, label)
    _reject_unknown_keys(m, _ALLOWED_INVENTORY_KEYS, label)
    if m.get("schema") != INVENTORY_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"{label}.schema must be {INVENTORY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{label}.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(m.get("inventory_id"), f"{label}.inventory_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"{label}.basket_id"),
        "inventory_label": _require_opt_text(m.get("inventory_label"), f"{label}.inventory_label", max_len=128),
        "recorded_at_utc": m["recorded_at_utc"],
    }
    for ek in (
        "expected_term_ids",
        "expected_vocabulary_ids",
        "expected_version_ids",
        "expected_digest_ids",
        "expected_provenance_ids",
        "expected_role_ids",
        "expected_conflict_ids",
        "expected_import_ids",
        "expected_rc_ids",
        "expected_round_trip_ids",
    ):
        rec[ek] = _require_clean_id_list(m.get(ek, []), f"{label}.{ek}")
    for ck in (
        "declared_term_count",
        "declared_vocabulary_count",
        "declared_version_count",
        "declared_digest_count",
        "declared_provenance_count",
        "declared_role_count",
        "declared_conflict_count",
        "declared_import_count",
        "declared_rc_count",
        "declared_round_trip_count",
    ):
        rec[ck] = _require_strict_int(m.get(ck, 0), f"{label}.{ck}", lo=0, hi=_MAX_COUNT_CEILING)
    bd = m.get("expected_basket_denominator")
    rec["expected_basket_denominator"] = (
        _require_strict_int(bd, f"{label}.expected_basket_denominator", lo=1, hi=_MAX_COUNT_CEILING) if bd is not None else None
    )
    if "expected_target_model_ids" in m and m["expected_target_model_ids"] is not None:
        rec["expected_target_model_ids"] = sorted(
            set(_require_clean_id_list(m["expected_target_model_ids"], f"{label}.expected_target_model_ids"))
        )
    if "expected_target_model_by_layer" in m and m["expected_target_model_by_layer"] is not None:
        lm_raw = _require_mapping(m["expected_target_model_by_layer"], f"{label}.expected_target_model_by_layer")
        lm_clean: dict[str, str] = {}
        for lk, lv in sorted(lm_raw.items()):
            lkn = _norm_key(_require_text(lk, f"{label}.expected_target_model_by_layer key", max_len=32))
            if lkn not in TARGET_LAYERS:
                raise TermBasketImportFailure("schema_error", f"invalid target layer in {label}.expected_target_model_by_layer: {lkn!r}")
            lm_clean[lkn] = _require_clean_id(lv, f"{label}.expected_target_model_by_layer[{lkn}]")
        rec["expected_target_model_by_layer"] = lm_clean
    unsealed, forged = _check_seal(m, "inventory_seal", compute_inventory_seal)
    return rec, unsealed, forged


def _validate_basket(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool, int]:
    m = _require_mapping(raw, "basket")
    _reject_unknown_keys(m, _ALLOWED_BASKET_KEYS, "basket")
    if m.get("schema") != BASKET_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"basket.schema must be {BASKET_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), "basket.recorded_at_utc")
    raw_tids = _require_clean_id_list(m.get("term_ids", []), "basket.term_ids")
    uniq_tids = sorted(set(raw_tids))
    rec = {
        "schema": BASKET_SCHEMA,
        "basket_id": _require_clean_id(m.get("basket_id"), "basket.basket_id"),
        "term_ids": uniq_tids,
        "source_description_digest": _require_sha256_digest(m.get("source_description_digest"), "basket.source_description_digest"),
        "basket_digest": _require_sha256_digest(m.get("basket_digest"), "basket.basket_digest"),
        "recorded_at_utc": m["recorded_at_utc"],
    }
    unsealed, forged = _check_seal(m, "basket_seal", compute_basket_seal)
    return rec, unsealed, forged, len(raw_tids) - len(uniq_tids)


def _validate_source_desc(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, "source_description")
    _reject_unknown_keys(m, _ALLOWED_SOURCE_DESC_KEYS, "source_description")
    if m.get("schema") != SOURCE_DESC_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"source_description.schema must be {SOURCE_DESC_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), "source_description.recorded_at_utc")
    rec = {
        "schema": SOURCE_DESC_SCHEMA,
        "description_id": _require_clean_id(m.get("description_id"), "source_description.description_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), "source_description.basket_id"),
        "description_text": _require_text(m.get("description_text"), "source_description.description_text", max_len=2048),
        "description_digest": _require_sha256_digest(m.get("description_digest"), "source_description.description_digest"),
        "ontology_record_kind": _require_text(m.get("ontology_record_kind", "ontology_data"), "source_description.ontology_record_kind", max_len=32),
        "recorded_at_utc": m["recorded_at_utc"],
    }
    unsealed, forged = _check_seal(m, "description_seal", compute_source_description_seal)
    return rec, unsealed, forged


def _validate_term(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"basket_terms[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_TERM_KEYS, f"basket_terms[{idx}]")
    if m.get("schema") != TERM_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"basket_terms[{idx}].schema must be {TERM_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"basket_terms[{idx}].recorded_at_utc")
    picked_at = m.get("picked_at_utc")
    if picked_at is not None:
        parse_iso_utc(picked_at, f"basket_terms[{idx}].picked_at_utc")
    rec = {
        "schema": TERM_SCHEMA,
        "term_id": _require_clean_id(m.get("term_id"), f"basket_terms[{idx}].term_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"basket_terms[{idx}].basket_id"),
        "term": _require_text(m.get("term"), f"basket_terms[{idx}].term", max_len=128),
        "iri": _require_text(m.get("iri"), f"basket_terms[{idx}].iri", max_len=256),
        "vocabulary": _require_text(m.get("vocabulary"), f"basket_terms[{idx}].vocabulary", max_len=64),
        "version": _require_text(m.get("version"), f"basket_terms[{idx}].version", max_len=32),
        "definition": _require_text(m.get("definition"), f"basket_terms[{idx}].definition", max_len=2048),
        "definition_digest": _require_sha256_digest(m.get("definition_digest"), f"basket_terms[{idx}].definition_digest"),
        "picked_by": _require_opt_text(m.get("picked_by"), f"basket_terms[{idx}].picked_by", max_len=128),
        "picked_at_utc": picked_at,
        "source_span": _require_opt_text(m.get("source_span"), f"basket_terms[{idx}].source_span", max_len=256),
        "intended_local_role": _require_text(m.get("intended_local_role"), f"basket_terms[{idx}].intended_local_role", max_len=32),
        "import_disposition": _require_text(m.get("import_disposition"), f"basket_terms[{idx}].import_disposition", max_len=32),
        "polarity_text": _require_text(m.get("polarity_text"), f"basket_terms[{idx}].polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"basket_terms[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "term_seal", compute_term_seal)
    return rec, unsealed, forged


def _validate_vocab(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"source_vocabularies[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_VOCAB_KEYS, f"source_vocabularies[{idx}]")
    if m.get("schema") != VOCAB_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"source_vocabularies[{idx}].schema must be {VOCAB_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"source_vocabularies[{idx}].recorded_at_utc")
    rec = {
        "schema": VOCAB_SCHEMA,
        "vocabulary_id": _require_clean_id(m.get("vocabulary_id"), f"source_vocabularies[{idx}].vocabulary_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"source_vocabularies[{idx}].basket_id"),
        "vocabulary": _require_text(m.get("vocabulary"), f"source_vocabularies[{idx}].vocabulary", max_len=64),
        "namespace_iri": _require_text(m.get("namespace_iri"), f"source_vocabularies[{idx}].namespace_iri", max_len=256),
        "term_ids": sorted(set(_require_clean_id_list(m.get("term_ids", []), f"source_vocabularies[{idx}].term_ids"))),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"source_vocabularies[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "vocabulary_seal", compute_vocabulary_seal)
    return rec, unsealed, forged


def _validate_version(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"vocabulary_versions[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_VERSION_KEYS, f"vocabulary_versions[{idx}]")
    if m.get("schema") != VERSION_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"vocabulary_versions[{idx}].schema must be {VERSION_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"vocabulary_versions[{idx}].recorded_at_utc")
    rec = {
        "schema": VERSION_SCHEMA,
        "version_id": _require_clean_id(m.get("version_id"), f"vocabulary_versions[{idx}].version_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"vocabulary_versions[{idx}].basket_id"),
        "vocabulary": _require_text(m.get("vocabulary"), f"vocabulary_versions[{idx}].vocabulary", max_len=64),
        "version": _require_text(m.get("version"), f"vocabulary_versions[{idx}].version", max_len=32),
        "term_ids": sorted(set(_require_clean_id_list(m.get("term_ids", []), f"vocabulary_versions[{idx}].term_ids"))),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"vocabulary_versions[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "version_seal", compute_version_seal)
    return rec, unsealed, forged


def _validate_digest(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"definition_digests[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_DIGEST_KEYS, f"definition_digests[{idx}]")
    if m.get("schema") != DIGEST_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"definition_digests[{idx}].schema must be {DIGEST_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"definition_digests[{idx}].recorded_at_utc")
    rec = {
        "schema": DIGEST_SCHEMA,
        "digest_id": _require_clean_id(m.get("digest_id"), f"definition_digests[{idx}].digest_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"definition_digests[{idx}].basket_id"),
        "term_id": _require_clean_id(m.get("term_id"), f"definition_digests[{idx}].term_id"),
        "definition_digest": _require_sha256_digest(m.get("definition_digest"), f"definition_digests[{idx}].definition_digest"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"definition_digests[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "digest_seal", compute_digest_seal)
    return rec, unsealed, forged


def _validate_provenance(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"provenance_records[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_PROVENANCE_KEYS, f"provenance_records[{idx}]")
    if m.get("schema") != PROVENANCE_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"provenance_records[{idx}].schema must be {PROVENANCE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"provenance_records[{idx}].recorded_at_utc")
    picked_at = m.get("picked_at_utc")
    if picked_at is not None:
        parse_iso_utc(picked_at, f"provenance_records[{idx}].picked_at_utc")
    rec = {
        "schema": PROVENANCE_SCHEMA,
        "provenance_id": _require_clean_id(m.get("provenance_id"), f"provenance_records[{idx}].provenance_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"provenance_records[{idx}].basket_id"),
        "term_id": _require_clean_id(m.get("term_id"), f"provenance_records[{idx}].term_id"),
        "picked_by": _require_opt_text(m.get("picked_by"), f"provenance_records[{idx}].picked_by", max_len=128),
        "picked_at_utc": picked_at,
        "source_span": _require_opt_text(m.get("source_span"), f"provenance_records[{idx}].source_span", max_len=256),
        "polarity_text": _require_text(m.get("polarity_text"), f"provenance_records[{idx}].polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"provenance_records[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "provenance_seal", compute_provenance_seal)
    return rec, unsealed, forged


def _validate_role(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"intended_local_roles[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_ROLE_KEYS, f"intended_local_roles[{idx}]")
    if m.get("schema") != ROLE_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"intended_local_roles[{idx}].schema must be {ROLE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"intended_local_roles[{idx}].recorded_at_utc")
    rec = {
        "schema": ROLE_SCHEMA,
        "role_id": _require_clean_id(m.get("role_id"), f"intended_local_roles[{idx}].role_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"intended_local_roles[{idx}].basket_id"),
        "term_id": _require_clean_id(m.get("term_id"), f"intended_local_roles[{idx}].term_id"),
        "intended_local_role": _require_text(m.get("intended_local_role"), f"intended_local_roles[{idx}].intended_local_role", max_len=32),
        "polarity_text": _require_text(m.get("polarity_text"), f"intended_local_roles[{idx}].polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"intended_local_roles[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "role_seal", compute_role_seal)
    return rec, unsealed, forged


def _validate_conflict(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"conflicts[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_CONFLICT_KEYS, f"conflicts[{idx}]")
    if m.get("schema") != CONFLICT_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"conflicts[{idx}].schema must be {CONFLICT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"conflicts[{idx}].recorded_at_utc")
    rec = {
        "schema": CONFLICT_SCHEMA,
        "conflict_id": _require_clean_id(m.get("conflict_id"), f"conflicts[{idx}].conflict_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"conflicts[{idx}].basket_id"),
        "incoming_term_id": _require_clean_id(m.get("incoming_term_id"), f"conflicts[{idx}].incoming_term_id"),
        "existing_term_id": _require_opt_clean_id(m.get("existing_term_id"), f"conflicts[{idx}].existing_term_id"),
        "conflict_kind": _require_text(m.get("conflict_kind"), f"conflicts[{idx}].conflict_kind", max_len=64),
        "resolution_status": _require_text(m.get("resolution_status"), f"conflicts[{idx}].resolution_status", max_len=64),
        "reason_text": _require_text(m.get("reason_text"), f"conflicts[{idx}].reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"conflicts[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "conflict_seal", compute_conflict_seal)
    return rec, unsealed, forged


def _validate_import(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"imports[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_IMPORT_KEYS, f"imports[{idx}]")
    if m.get("schema") != IMPORT_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"imports[{idx}].schema must be {IMPORT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"imports[{idx}].recorded_at_utc")
    rec = {
        "schema": IMPORT_SCHEMA,
        "import_id": _require_clean_id(m.get("import_id"), f"imports[{idx}].import_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"imports[{idx}].basket_id"),
        "term_id": _require_clean_id(m.get("term_id"), f"imports[{idx}].term_id"),
        "target_layer": _require_text(m.get("target_layer"), f"imports[{idx}].target_layer", max_len=32),
        "target_model_id": _require_clean_id(m.get("target_model_id"), f"imports[{idx}].target_model_id"),
        "import_seq": _require_strict_int(m.get("import_seq"), f"imports[{idx}].import_seq", lo=1, hi=10000),
        "parent_import_id": _require_opt_clean_id(m.get("parent_import_id"), f"imports[{idx}].parent_import_id"),
        "pass_kind": _require_text(m.get("pass_kind"), f"imports[{idx}].pass_kind", max_len=32),
        "status": _require_text(m.get("status"), f"imports[{idx}].status", max_len=32),
        "imported_term": _require_text(m.get("imported_term"), f"imports[{idx}].imported_term", max_len=128),
        "imported_iri": _require_text(m.get("imported_iri"), f"imports[{idx}].imported_iri", max_len=256),
        "imported_vocabulary": _require_text(m.get("imported_vocabulary"), f"imports[{idx}].imported_vocabulary", max_len=64),
        "imported_version": _require_text(m.get("imported_version"), f"imports[{idx}].imported_version", max_len=32),
        "imported_definition_digest": _require_sha256_digest(m.get("imported_definition_digest"), f"imports[{idx}].imported_definition_digest"),
        "imported_local_role": _require_text(m.get("imported_local_role"), f"imports[{idx}].imported_local_role", max_len=32),
        "semantics_digest": _require_sha256_digest(m.get("semantics_digest"), f"imports[{idx}].semantics_digest"),
        "polarity_text": _require_text(m.get("polarity_text"), f"imports[{idx}].polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"imports[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "import_seal", compute_import_seal)
    return rec, unsealed, forged


def _validate_rc(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"rejected_candidates[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_RC_KEYS, f"rejected_candidates[{idx}]")
    if m.get("schema") != REJECTED_CANDIDATE_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"rejected_candidates[{idx}].schema must be {REJECTED_CANDIDATE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"rejected_candidates[{idx}].recorded_at_utc")
    rec = {
        "schema": REJECTED_CANDIDATE_SCHEMA,
        "rc_id": _require_clean_id(m.get("rc_id"), f"rejected_candidates[{idx}].rc_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"rejected_candidates[{idx}].basket_id"),
        "term_id": _require_clean_id(m.get("term_id"), f"rejected_candidates[{idx}].term_id"),
        "status": _require_text(m.get("status"), f"rejected_candidates[{idx}].status", max_len=32),
        "reason_text": _require_text(m.get("reason_text"), f"rejected_candidates[{idx}].reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"rejected_candidates[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "rc_seal", compute_rc_seal)
    return rec, unsealed, forged


def _validate_round_trip(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"round_trip_exports[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_ROUND_TRIP_KEYS, f"round_trip_exports[{idx}]")
    if m.get("schema") != ROUND_TRIP_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"round_trip_exports[{idx}].schema must be {ROUND_TRIP_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"round_trip_exports[{idx}].recorded_at_utc")
    rec = {
        "schema": ROUND_TRIP_SCHEMA,
        "export_id": _require_clean_id(m.get("export_id"), f"round_trip_exports[{idx}].export_id"),
        "basket_id": _require_clean_id(m.get("basket_id"), f"round_trip_exports[{idx}].basket_id"),
        "term_id": _require_clean_id(m.get("term_id"), f"round_trip_exports[{idx}].term_id"),
        "import_id": _require_clean_id(m.get("import_id"), f"round_trip_exports[{idx}].import_id"),
        "exported_term": _require_text(m.get("exported_term"), f"round_trip_exports[{idx}].exported_term", max_len=128),
        "exported_iri": _require_text(m.get("exported_iri"), f"round_trip_exports[{idx}].exported_iri", max_len=256),
        "exported_vocabulary": _require_text(m.get("exported_vocabulary"), f"round_trip_exports[{idx}].exported_vocabulary", max_len=64),
        "exported_version": _require_text(m.get("exported_version"), f"round_trip_exports[{idx}].exported_version", max_len=32),
        "exported_definition_digest": _require_sha256_digest(m.get("exported_definition_digest"), f"round_trip_exports[{idx}].exported_definition_digest"),
        "exported_local_role": _require_text(m.get("exported_local_role"), f"round_trip_exports[{idx}].exported_local_role", max_len=32),
        "exported_semantics_digest": _require_sha256_digest(m.get("exported_semantics_digest"), f"round_trip_exports[{idx}].exported_semantics_digest"),
        "round_trip_status": _require_text(m.get("round_trip_status"), f"round_trip_exports[{idx}].round_trip_status", max_len=32),
        "diff_fields": sorted(set(_require_clean_id_list(m.get("diff_fields", []), f"round_trip_exports[{idx}].diff_fields"))),
        "reason_text": _require_text(m.get("reason_text"), f"round_trip_exports[{idx}].reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"round_trip_exports[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "export_seal", compute_round_trip_seal)
    return rec, unsealed, forged


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_term_basket_import(
    *,
    basket_id: str | None = None,
    as_of_utc: str | None = None,
    ontology_record_kind: str = "ontology_data",
    rule_ids: Sequence[str] | None = None,
    basket: Mapping[str, Any] | None = None,
    source_description: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    basket_terms: Sequence[Mapping[str, Any]] | None = None,
    source_vocabularies: Sequence[Mapping[str, Any]] | None = None,
    vocabulary_versions: Sequence[Mapping[str, Any]] | None = None,
    definition_digests: Sequence[Mapping[str, Any]] | None = None,
    provenance_records: Sequence[Mapping[str, Any]] | None = None,
    intended_local_roles: Sequence[Mapping[str, Any]] | None = None,
    conflicts: Sequence[Mapping[str, Any]] | None = None,
    imports: Sequence[Mapping[str, Any]] | None = None,
    rejected_candidates: Sequence[Mapping[str, Any]] | None = None,
    round_trip_exports: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    no_conflicts_claimed: bool = False,
) -> dict[str, Any]:
    """Evaluate Onto #5 collected-term basket to model import seam from offline records."""
    eff_policy, policy_defaulted = validate_policy(policy)
    if reference_policy is not None:
        ref_pol = _validate_policy_dict(_require_mapping(reference_policy, "reference_policy"), "reference_policy")
        for fk in ("min_terms", "min_imported_pct"):
            if eff_policy[fk] < ref_pol[fk]:
                raise TermBasketImportFailure("policy_error", f"policy.{fk} weaker than reference_policy")
        if eff_policy["max_age_seconds"] > ref_pol["max_age_seconds"]:
            raise TermBasketImportFailure("policy_error", "policy.max_age_seconds weaker than reference_policy")

    eff_bid = _require_opt_clean_id(basket_id, "basket_id")
    eff_as_of_str = _require_opt_text(as_of_utc, "as_of_utc", max_len=64)
    as_of_dt = parse_iso_utc(eff_as_of_str, "as_of_utc") if eff_as_of_str is not None else None
    eff_kind = _norm_key(_require_text(ontology_record_kind, "ontology_record_kind", max_len=32))
    eff_no_conflicts = _require_strict_bool(no_conflicts_claimed, "no_conflicts_claimed")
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
    basket_digest_verified = False
    source_desc_digest_verified = False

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
    is_whole_claim = _is_whole_scope(declared_scope)
    if is_whole_claim and reference_inventory is None:
        reasons.append("whole_scope_missing_reference_inventory")

    if eff_kind not in ONTOLOGY_RECORD_KINDS:
        out_of_inventory_count += 1
        refusals.append("out_of_inventory_ontology_kind_refused")
        contradictions.append(f"invalid_ontology_kind:{eff_kind}")

    # 0. Source description & basket envelope.
    src_rec: dict[str, Any] | None = None
    if source_description is None:
        missing_inv_count += 1
        reasons.append("missing_source_description")
    else:
        src_rec, sd_unsealed, sd_forged = _validate_source_desc(source_description)
        if sd_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_source_description")
        if sd_forged:
            refusals.append("forged_source_description_seal_refused")
            contradictions.append("forged_source_description_seal")
        if eff_bid is not None and src_rec["basket_id"] != eff_bid:
            refusals.append("cross_basket_record_refused")
            contradictions.append("cross_basket_source_description")
        elif eff_bid is None:
            eff_bid = src_rec["basket_id"]
        _check_freshness(src_rec["recorded_at_utc"], "source_description.recorded_at_utc")
        _scan_text(src_rec["description_text"], "source_description_text")
        if _norm_key(src_rec["ontology_record_kind"]) == "rules_only":
            refusals.append("rules_only_ontology_malformed_refused")
            contradictions.append("rules_only_source_description")
        derived_sd_dig = compute_source_description_digest(src_rec["description_text"])
        if src_rec["description_digest"] != derived_sd_dig:
            refusals.append("source_description_digest_mismatch_refused")
            contradictions.append("source_description_digest_mismatch")
        else:
            source_desc_digest_verified = True
        sd_pol = analyze_closed_polarity(src_rec["description_text"], role="generic", strict_affirmed=True)
        if _is_degenerate_value(src_rec["description_text"]) or sd_pol.polarity == "degenerate":
            refusals.append("degenerate_source_description_refused")
            contradictions.append("degenerate_source_description")
        elif sd_pol.polarity == "negated":
            refusals.append("negated_source_description_refused")
            contradictions.append("negated_source_description")
        elif sd_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_source_description_polarity")
            caveats.append(f"source_description_polarity:{sd_pol.shape}")

    bsk_rec: dict[str, Any] | None = None
    if basket is None:
        missing_inv_count += 1
        reasons.append("missing_basket")
    else:
        bsk_rec, bsk_unsealed, bsk_forged, bsk_dups = _validate_basket(basket)
        if bsk_dups > 0:
            duplicate_count += bsk_dups
            refusals.append("duplicate_basket_term_id_refused")
            contradictions.append("duplicate_basket_term_ids")
        if bsk_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_basket_record")
        if bsk_forged:
            refusals.append("forged_basket_seal_refused")
            contradictions.append("forged_basket_seal")
        if eff_bid is not None and bsk_rec["basket_id"] != eff_bid:
            refusals.append("cross_basket_record_refused")
            contradictions.append("cross_basket_envelope")
        elif eff_bid is None:
            eff_bid = bsk_rec["basket_id"]
        _check_freshness(bsk_rec["recorded_at_utc"], "basket.recorded_at_utc")
        if src_rec is not None and bsk_rec["source_description_digest"] != src_rec["description_digest"]:
            refusals.append("source_description_digest_mismatch_refused")
            contradictions.append("basket_source_digest_mismatch")

    def _check_basket_owner(rec_bid: str, tag: str) -> bool:
        if eff_bid is None:
            return True
        if rec_bid != eff_bid:
            refusals.append("cross_basket_record_refused")
            contradictions.append(f"cross_basket:{tag}")
            return False
        return True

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
        _check_basket_owner(inv_rec["basket_id"], "inventory")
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
                ("expected_vocabulary_ids", "inventory_weakened_dropped_vocabularies_refused"),
                ("expected_version_ids", "inventory_weakened_dropped_versions_refused"),
                ("expected_digest_ids", "inventory_weakened_dropped_digests_refused"),
                ("expected_provenance_ids", "inventory_weakened_dropped_provenance_refused"),
                ("expected_role_ids", "inventory_weakened_dropped_roles_refused"),
                ("expected_conflict_ids", "inventory_weakened_dropped_conflicts_refused"),
                ("expected_import_ids", "inventory_weakened_dropped_imports_refused"),
                ("expected_rc_ids", "inventory_weakened_dropped_rc_refused"),
                ("expected_round_trip_ids", "inventory_weakened_dropped_round_trips_refused"),
            ):
                if set(ref_inv_rec[exp_key]) - set(inv_rec[exp_key]):
                    refusals.append(ref_tag)
                    contradictions.append(f"weakened_{exp_key}_vs_reference")
            if ref_inv_rec["expected_basket_denominator"] is not None and inv_rec["expected_basket_denominator"] is not None:
                if inv_rec["expected_basket_denominator"] < ref_inv_rec["expected_basket_denominator"]:
                    refusals.append("basket_denominator_weakened_refused")
                    contradictions.append("basket_denominator_shrunk_vs_reference")
            if ref_inv_rec.get("expected_target_model_ids"):
                if set(ref_inv_rec["expected_target_model_ids"]) - set(inv_rec.get("expected_target_model_ids") or ()):
                    refusals.append("inventory_weakened_dropped_target_models_refused")
                    contradictions.append("weakened_expected_target_model_ids_vs_reference")
            if ref_inv_rec.get("expected_target_model_by_layer"):
                inv_lmap = inv_rec.get("expected_target_model_by_layer") or {}
                for lk, lv in ref_inv_rec["expected_target_model_by_layer"].items():
                    if inv_lmap.get(lk) != lv:
                        refusals.append("inventory_weakened_dropped_target_models_refused")
                        contradictions.append(f"weakened_expected_target_model_layer_vs_reference:{lk}")

    exp_term = set(inv_rec["expected_term_ids"]) if inv_rec else set()
    exp_voc = set(inv_rec["expected_vocabulary_ids"]) if inv_rec else set()
    exp_ver = set(inv_rec["expected_version_ids"]) if inv_rec else set()
    exp_dig = set(inv_rec["expected_digest_ids"]) if inv_rec else set()
    exp_prv = set(inv_rec["expected_provenance_ids"]) if inv_rec else set()
    exp_rol = set(inv_rec["expected_role_ids"]) if inv_rec else set()
    exp_con = set(inv_rec["expected_conflict_ids"]) if inv_rec else set()
    exp_imp = set(inv_rec["expected_import_ids"]) if inv_rec else set()
    exp_rc = set(inv_rec["expected_rc_ids"]) if inv_rec else set()
    exp_rt = set(inv_rec["expected_round_trip_ids"]) if inv_rec else set()
    exp_target_models = set(inv_rec.get("expected_target_model_ids") or ()) if inv_rec else set()
    exp_target_model_by_layer: dict[str, str] = dict(inv_rec.get("expected_target_model_by_layer") or {}) if inv_rec else {}

    if inv_rec is not None and not exp_term and _is_favourable_label(inv_rec["inventory_label"]):
        reasons.append("label_only_inventory_unverified")

    # 2. Basket terms (deduped by term_id and exact semantic tuple).
    raw_terms = [] if basket_terms is None else list(basket_terms)
    if basket_terms is None:
        missing_inv_count += 1
        reasons.append("missing_basket_terms")
    elif len(raw_terms) > eff_policy["max_terms"]:
        raise TermBasketImportFailure("bound_error", f"basket_terms exceeds max_terms={eff_policy['max_terms']}")

    term_map: dict[str, dict[str, Any]] = {}
    term_sem_map: dict[str, str] = {}
    term_sem_seen: dict[str, str] = {}
    term_iri_terms: dict[str, list[str]] = {}
    term_lbl_terms: dict[str, list[str]] = {}
    term_audits: list[dict[str, Any]] = []
    missing_prov_term_ids: set[str] = set()
    valid_term_ids: set[str] = set()
    term_digest_ok_ids: set[str] = set()

    for trec, t_unsealed, t_forged in sorted((_validate_term(x, i) for i, x in enumerate(raw_terms)), key=lambda x: x[0]["term_id"]):
        tid = trec["term_id"]
        t_status = "valid_importable"
        if t_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_term_record")
        if t_forged:
            refusals.append("forged_term_seal_refused")
            contradictions.append(f"forged_term_seal:{tid}")
            t_status = "blocked_forged"
        if not _check_basket_owner(trec["basket_id"], f"term:{tid}"):
            t_status = "blocked_cross_basket"
        _check_freshness(trec["recorded_at_utc"], f"term.{tid}.recorded_at_utc")
        clean_term_lbl = _scan_text(trec["term"], f"term_label:{tid}")
        _scan_text(trec["definition"], f"term_definition:{tid}")
        _scan_text(trec["picked_by"], f"term_picked_by:{tid}")
        _scan_text(trec["source_span"], f"term_source_span:{tid}")
        _scan_text(trec["polarity_text"], f"term_polarity:{tid}")

        if tid in term_map:
            duplicate_count += 1
            refusals.append("duplicate_term_refused")
            contradictions.append(f"duplicate_term:{tid}")
            continue

        iri_ok, iri_err = _validate_iri(trec["iri"])
        if not iri_ok:
            refusals.append("invalid_or_evil_iri_refused")
            contradictions.append(f"invalid_term_iri:{tid}:{iri_err}")
            t_status = "blocked_invalid_iri"
        vocab_k = canonical_vocab_name(trec["vocabulary"])
        if vocab_k not in ALLOWED_VOCABULARIES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_vocabulary_refused")
            contradictions.append(f"invalid_term_vocabulary:{tid}")
            t_status = "blocked_invalid_vocab"
        if not _VERSION_RE.match(trec["version"].strip()) or _is_degenerate_value(trec["version"]):
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_version_refused")
            contradictions.append(f"invalid_term_version:{tid}")
            t_status = "blocked_invalid_version"
        role_k = _norm_key(trec["intended_local_role"])
        if role_k not in LOCAL_ROLES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_role_refused")
            contradictions.append(f"invalid_term_role:{tid}")
            t_status = "blocked_invalid_role"
        disp_k = _norm_key(trec["import_disposition"])
        if disp_k not in TERM_DISPOSITIONS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_disposition_refused")
            contradictions.append(f"invalid_term_disposition:{tid}")
            t_status = "blocked_invalid_disposition"

        # Definition digest verification.
        calc_def_dig = compute_definition_digest(trec["definition"])
        if trec["definition_digest"] != calc_def_dig:
            refusals.append("definition_digest_mismatch_refused")
            contradictions.append(f"term_definition_digest_mismatch:{tid}")
            t_status = "blocked_digest_mismatch"
        else:
            term_digest_ok_ids.add(tid)

        sem_dig = compute_semantics_digest(
            term=trec["term"],
            iri=trec["iri"],
            vocabulary=trec["vocabulary"],
            version=trec["version"],
            definition_digest=trec["definition_digest"],
            local_role=trec["intended_local_role"],
        )
        if sem_dig in term_sem_seen:
            duplicate_count += 1
            refusals.append("duplicate_term_refused")
            contradictions.append(f"duplicate_term_semantics:{tid}:{term_sem_seen[sem_dig]}")
            continue
        term_sem_seen[sem_dig] = tid
        term_sem_map[tid] = sem_dig

        if iri_ok:
            norm_iri = normalize_iri_or_term(trec["iri"])
            term_iri_terms.setdefault(norm_iri, []).append(tid)
        lbl_key = semantic_text_key(trec["term"])
        if lbl_key:
            term_lbl_terms.setdefault(lbl_key, []).append(tid)

        # Label/definition sanity & binding.
        if _looks_like_iri_or_curie(trec["term"]):
            refusals.append("label_iri_swap_refused")
            contradictions.append(f"term_label_is_iri:{tid}")
            t_status = "blocked_unbound_label"
        elif _is_degenerate_value(trec["term"]) or _is_degenerate_value(trec["definition"]):
            refusals.append("degenerate_term_refused")
            contradictions.append(f"degenerate_term:{tid}")
            t_status = "blocked_degenerate"
        else:
            lbl_toks = _binding_tokens(trec["term"])
            id_toks = _binding_tokens(tid) - _GENERIC_ID_PREFIX_TOKENS
            iri_toks = _binding_tokens(_iri_local_name(trec["iri"])) if iri_ok else frozenset()
            if not lbl_toks or not (lbl_toks & (id_toks | iri_toks)):
                refusals.append("term_label_binding_mismatch_refused")
                contradictions.append(f"term_label_unbound:{tid}")
                t_status = "blocked_unbound_label"
            def_decoded, _, def_unk_enc = decode_obfuscated_variants(trec["definition"])
            def_cands = [trec["definition"]] + def_decoded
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
                def_toks = _binding_tokens(trec["definition"])
                if not (def_toks & (lbl_toks | id_toks | iri_toks | _ONTOLOGY_DEF_HEADWORDS)):
                    refusals.append("term_definition_unbound_refused")
                    contradictions.append(f"term_definition_unbound:{tid}")
                    t_status = "blocked_unbound_definition"

        # Closed-set polarity on term polarity_text.
        t_pol = analyze_closed_polarity(trec["polarity_text"], role="generic", strict_affirmed=True)
        if t_pol.polarity == "degenerate":
            refusals.append("degenerate_term_refused")
            contradictions.append(f"degenerate_term_polarity:{tid}")
            t_status = "blocked_degenerate"
        elif t_pol.polarity == "negated":
            refusals.append("negated_term_polarity_refused")
            contradictions.append(f"negated_term_polarity:{tid}")
            t_status = "blocked_negated"
        elif t_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_term_polarity")
            caveats.append(f"term_polarity:{tid}:{t_pol.shape}")
            if t_status == "valid_importable":
                t_status = "unknown_polarity"

        # Missing provenance check -> candidate, never importable!
        prov_missing = (
            trec["picked_by"] is None
            or _is_degenerate_value(trec["picked_by"])
            or trec["picked_at_utc"] is None
            or trec["source_span"] is None
            or _is_degenerate_value(trec["source_span"])
        )
        if prov_missing:
            missing_prov_term_ids.add(tid)
            reasons.append("missing_term_provenance")
            if disp_k == "importable":
                refusals.append("missing_provenance_import_refused")
                contradictions.append(f"missing_provenance_claimed_importable:{tid}")
                t_status = "blocked_missing_provenance"
            elif t_status == "valid_importable":
                t_status = "candidate_missing_provenance"
        else:
            p_dt = parse_iso_utc(trec["picked_at_utc"], f"term.{tid}.picked_at_utc")
            r_dt = parse_iso_utc(trec["recorded_at_utc"], f"term.{tid}.recorded_at_utc")
            if r_dt < p_dt:
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"term_recorded_before_picked:{tid}")
                t_status = "blocked_timestamp_order"
            if disp_k == "candidate" and t_status == "valid_importable":
                t_status = "candidate"
            elif disp_k == "conflict" and t_status == "valid_importable":
                t_status = "conflict"
            elif disp_k == "rejected" and t_status == "valid_importable":
                t_status = "rejected"

        if not trec["expected_present"] or (exp_term and tid not in exp_term):
            ghost_count += 1
            reasons.append("ghost_term_unresolved")
            caveats.append(f"ghost_term:{tid}")

        if t_status == "valid_importable":
            valid_term_ids.add(tid)
        term_map[tid] = trec
        term_audits.append(
            {
                "term_id": tid,
                "term": clean_term_lbl,
                "vocabulary": vocab_k,
                "version": trec["version"],
                "intended_local_role": role_k,
                "disposition_declared": disp_k,
                "provenance_complete": not prov_missing,
                "definition_digest_verified": tid in term_digest_ok_ids,
                "semantics_digest": sem_dig,
                "polarity": t_pol.polarity,
                "status": t_status,
                "absence_claimable": False,
            }
        )

    # Rules-only ontology refusal (ontologies are data; rules are edges).
    if eff_kind == "rules_only" or (not term_map and eff_rule_ids) or (
        eff_rule_ids and all(_norm_key(t["intended_local_role"]) == "constraint" for t in term_map.values())
    ):
        refusals.append("rules_only_ontology_malformed_refused")
        contradictions.append("rules_only_record")

    # Verify basket digest & term_ids reconciliation against actual basket_terms.
    if bsk_rec is not None:
        if set(bsk_rec["term_ids"]) != set(term_map.keys()):
            refusals.append("basket_term_inventory_mismatch_refused")
            contradictions.append("basket_term_ids_mismatch")
        expected_bsk_dig = compute_basket_digest(
            basket_id=bsk_rec["basket_id"],
            source_description_digest=bsk_rec["source_description_digest"],
            term_semantics_digests=[(tid, term_sem_map[tid]) for tid in sorted(term_sem_map)],
        )
        if bsk_rec["basket_digest"] != expected_bsk_dig:
            refusals.append("basket_digest_mismatch_refused")
            contradictions.append("basket_digest_mismatch")
        else:
            basket_digest_verified = True

    if exp_term and set(term_map.keys()) != exp_term:
        reasons.append("term_inventory_mismatch")
        if (exp_term - set(term_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_terms")

    # 3. Source vocabularies inventory.
    raw_voc = [] if source_vocabularies is None else list(source_vocabularies)
    if source_vocabularies is None:
        missing_inv_count += 1
        reasons.append("missing_source_vocabularies")
    elif len(raw_voc) > eff_policy["max_vocabularies"]:
        raise TermBasketImportFailure("bound_error", f"source_vocabularies exceeds max_vocabularies={eff_policy['max_vocabularies']}")

    voc_map: dict[str, dict[str, Any]] = {}
    voc_names_seen: set[str] = set()
    voc_audits: list[dict[str, Any]] = []
    for vrec, v_unsealed, v_forged in sorted((_validate_vocab(x, i) for i, x in enumerate(raw_voc)), key=lambda x: x[0]["vocabulary_id"]):
        vid = vrec["vocabulary_id"]
        v_status = "valid_reconciled"
        if v_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_vocabulary_record")
        if v_forged:
            refusals.append("forged_vocabulary_seal_refused")
            contradictions.append(f"forged_vocabulary_seal:{vid}")
            v_status = "blocked_forged"
        if not _check_basket_owner(vrec["basket_id"], f"vocab:{vid}"):
            v_status = "blocked_cross_basket"
        _check_freshness(vrec["recorded_at_utc"], f"vocab.{vid}.recorded_at_utc")
        if vid in voc_map:
            duplicate_count += 1
            refusals.append("duplicate_vocabulary_refused")
            contradictions.append(f"duplicate_vocabulary:{vid}")
            continue
        vk = canonical_vocab_name(vrec["vocabulary"])
        if vk not in ALLOWED_VOCABULARIES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_vocabulary_refused")
            contradictions.append(f"invalid_vocabulary_entry:{vid}")
            v_status = "blocked_invalid_vocab"
        elif vk in voc_names_seen:
            duplicate_count += 1
            refusals.append("duplicate_vocabulary_refused")
            contradictions.append(f"duplicate_vocabulary_name:{vid}:{vk}")
            continue
        else:
            voc_names_seen.add(vk)
        ns_ok, _ = _validate_namespace_iri(vrec["namespace_iri"])
        if not ns_ok:
            refusals.append("invalid_or_evil_iri_refused")
            contradictions.append(f"invalid_vocabulary_ns:{vid}")
            v_status = "blocked_invalid_iri"
        for tid_ref in vrec["term_ids"]:
            if tid_ref not in term_map:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_term_ref_refused")
                contradictions.append(f"vocab_unknown_term:{vid}:{tid_ref}")
                v_status = "blocked_unknown_term"
            elif canonical_vocab_name(term_map[tid_ref]["vocabulary"]) != vk:
                refusals.append("vocabulary_term_mismatch_refused")
                contradictions.append(f"vocab_term_mismatch:{vid}:{tid_ref}")
                v_status = "blocked_mismatch"
        if not vrec["expected_present"] or (exp_voc and vid not in exp_voc):
            ghost_count += 1
            reasons.append("ghost_vocabulary_unresolved")
            caveats.append(f"ghost_vocabulary:{vid}")
        voc_map[vid] = vrec
        voc_audits.append(
            {
                "vocabulary_id": vid,
                "vocabulary": vk,
                "term_count": len(vrec["term_ids"]),
                "status": v_status,
                "absence_claimable": False,
            }
        )

    needed_vocabs = {canonical_vocab_name(t["vocabulary"]) for t in term_map.values() if canonical_vocab_name(t["vocabulary"]) in ALLOWED_VOCABULARIES}
    if needed_vocabs - voc_names_seen:
        reasons.append("vocabulary_inventory_mismatch")
    if exp_voc and set(voc_map.keys()) != exp_voc:
        reasons.append("vocabulary_inventory_mismatch")

    # 4. Vocabulary versions inventory.
    raw_ver = [] if vocabulary_versions is None else list(vocabulary_versions)
    if vocabulary_versions is None:
        missing_inv_count += 1
        reasons.append("missing_vocabulary_versions")
    elif len(raw_ver) > eff_policy["max_versions"]:
        raise TermBasketImportFailure("bound_error", f"vocabulary_versions exceeds max_versions={eff_policy['max_versions']}")

    ver_map: dict[str, dict[str, Any]] = {}
    ver_pairs_seen: set[tuple[str, str]] = set()
    ver_audits: list[dict[str, Any]] = []
    for vrrec, vr_unsealed, vr_forged in sorted((_validate_version(x, i) for i, x in enumerate(raw_ver)), key=lambda x: x[0]["version_id"]):
        vrid = vrrec["version_id"]
        vr_status = "valid_reconciled"
        if vr_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_version_record")
        if vr_forged:
            refusals.append("forged_version_seal_refused")
            contradictions.append(f"forged_version_seal:{vrid}")
            vr_status = "blocked_forged"
        if not _check_basket_owner(vrrec["basket_id"], f"version:{vrid}"):
            vr_status = "blocked_cross_basket"
        _check_freshness(vrrec["recorded_at_utc"], f"version.{vrid}.recorded_at_utc")
        if vrid in ver_map:
            duplicate_count += 1
            refusals.append("duplicate_version_refused")
            contradictions.append(f"duplicate_version:{vrid}")
            continue
        vk = canonical_vocab_name(vrrec["vocabulary"])
        vv = vrrec["version"].strip().lower()
        if vk not in ALLOWED_VOCABULARIES or not _VERSION_RE.match(vrrec["version"].strip()) or _is_degenerate_value(vrrec["version"]):
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_version_refused")
            contradictions.append(f"invalid_version_entry:{vrid}")
            vr_status = "blocked_invalid_version"
        elif (vk, vv) in ver_pairs_seen:
            duplicate_count += 1
            refusals.append("duplicate_version_refused")
            contradictions.append(f"duplicate_version_pair:{vrid}")
            continue
        else:
            ver_pairs_seen.add((vk, vv))
        for tid_ref in vrrec["term_ids"]:
            if tid_ref not in term_map:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_term_ref_refused")
                contradictions.append(f"version_unknown_term:{vrid}:{tid_ref}")
                vr_status = "blocked_unknown_term"
            elif canonical_vocab_name(term_map[tid_ref]["vocabulary"]) != vk or term_map[tid_ref]["version"].strip().lower() != vv:
                refusals.append("version_term_mismatch_refused")
                contradictions.append(f"version_term_mismatch:{vrid}:{tid_ref}")
                vr_status = "blocked_mismatch"
        if not vrrec["expected_present"] or (exp_ver and vrid not in exp_ver):
            ghost_count += 1
            reasons.append("ghost_version_unresolved")
            caveats.append(f"ghost_version:{vrid}")
        ver_map[vrid] = vrrec
        ver_audits.append(
            {
                "version_id": vrid,
                "vocabulary": vk,
                "version": vrrec["version"],
                "term_count": len(vrrec["term_ids"]),
                "status": vr_status,
                "absence_claimable": False,
            }
        )

    needed_ver_pairs = {(canonical_vocab_name(t["vocabulary"]), t["version"].strip().lower()) for t in term_map.values()}
    if needed_ver_pairs - ver_pairs_seen:
        reasons.append("version_inventory_mismatch")
    if exp_ver and set(ver_map.keys()) != exp_ver:
        reasons.append("version_inventory_mismatch")

    # 5. Definition digests inventory.
    raw_dig = [] if definition_digests is None else list(definition_digests)
    if definition_digests is None:
        missing_inv_count += 1
        reasons.append("missing_definition_digests")
    elif len(raw_dig) > eff_policy["max_digests"]:
        raise TermBasketImportFailure("bound_error", f"definition_digests exceeds max_digests={eff_policy['max_digests']}")

    dig_map: dict[str, dict[str, Any]] = {}
    dig_term_seen: dict[str, str] = {}
    dig_audits: list[dict[str, Any]] = []
    for drec, d_unsealed, d_forged in sorted((_validate_digest(x, i) for i, x in enumerate(raw_dig)), key=lambda x: x[0]["digest_id"]):
        did = drec["digest_id"]
        d_status = "valid_matched"
        if d_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_digest_record")
        if d_forged:
            refusals.append("forged_digest_seal_refused")
            contradictions.append(f"forged_digest_seal:{did}")
            d_status = "blocked_forged"
        if not _check_basket_owner(drec["basket_id"], f"digest:{did}"):
            d_status = "blocked_cross_basket"
        _check_freshness(drec["recorded_at_utc"], f"digest.{did}.recorded_at_utc")
        if did in dig_map:
            duplicate_count += 1
            refusals.append("duplicate_digest_refused")
            contradictions.append(f"duplicate_digest:{did}")
            continue
        tid_d = drec["term_id"]
        if tid_d in dig_term_seen:
            duplicate_count += 1
            refusals.append("duplicate_digest_refused")
            contradictions.append(f"duplicate_digest_for_term:{did}:{dig_term_seen[tid_d]}")
            continue
        dig_term_seen[tid_d] = did
        tobj = term_map.get(tid_d)
        if tobj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_ref_refused")
            contradictions.append(f"digest_unknown_term:{did}")
            d_status = "blocked_unknown_term"
        elif drec["definition_digest"] != tobj["definition_digest"] or drec["definition_digest"] != compute_definition_digest(tobj["definition"]):
            refusals.append("definition_digest_mismatch_refused")
            contradictions.append(f"digest_inventory_mismatch:{did}:{tid_d}")
            d_status = "blocked_digest_mismatch"
        if not drec["expected_present"] or (exp_dig and did not in exp_dig):
            ghost_count += 1
            reasons.append("ghost_digest_unresolved")
            caveats.append(f"ghost_digest:{did}")
        dig_map[did] = drec
        dig_audits.append(
            {
                "digest_id": did,
                "term_id": tid_d,
                "definition_digest": drec["definition_digest"],
                "status": d_status,
                "absence_claimable": False,
            }
        )

    if set(term_map.keys()) - set(dig_term_seen.keys()):
        reasons.append("digest_inventory_mismatch")
    if exp_dig and set(dig_map.keys()) != exp_dig:
        reasons.append("digest_inventory_mismatch")

    # 6. Provenance records inventory.
    raw_prv = [] if provenance_records is None else list(provenance_records)
    if provenance_records is None:
        missing_inv_count += 1
        reasons.append("missing_provenance_records")
    elif len(raw_prv) > eff_policy["max_provenance"]:
        raise TermBasketImportFailure("bound_error", f"provenance_records exceeds max_provenance={eff_policy['max_provenance']}")

    prv_map: dict[str, dict[str, Any]] = {}
    prv_term_seen: dict[str, str] = {}
    prv_audits: list[dict[str, Any]] = []
    valid_prov_term_ids: set[str] = set()
    for prec, p_unsealed, p_forged in sorted((_validate_provenance(x, i) for i, x in enumerate(raw_prv)), key=lambda x: x[0]["provenance_id"]):
        pid = prec["provenance_id"]
        p_status = "valid_complete"
        if p_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_provenance_record")
        if p_forged:
            refusals.append("forged_provenance_seal_refused")
            contradictions.append(f"forged_provenance_seal:{pid}")
            p_status = "blocked_forged"
        if not _check_basket_owner(prec["basket_id"], f"provenance:{pid}"):
            p_status = "blocked_cross_basket"
        _check_freshness(prec["recorded_at_utc"], f"provenance.{pid}.recorded_at_utc")
        _scan_text(prec["picked_by"], f"prov_picked_by:{pid}")
        _scan_text(prec["source_span"], f"prov_source_span:{pid}")
        _scan_text(prec["polarity_text"], f"prov_polarity:{pid}")
        if pid in prv_map:
            duplicate_count += 1
            refusals.append("duplicate_provenance_refused")
            contradictions.append(f"duplicate_provenance:{pid}")
            continue
        tid_p = prec["term_id"]
        if tid_p in prv_term_seen:
            duplicate_count += 1
            refusals.append("duplicate_provenance_refused")
            contradictions.append(f"duplicate_provenance_for_term:{pid}:{prv_term_seen[tid_p]}")
            continue
        prv_term_seen[tid_p] = pid
        tobj = term_map.get(tid_p)
        if tobj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_ref_refused")
            contradictions.append(f"provenance_unknown_term:{pid}")
            p_status = "blocked_unknown_term"
        p_pol = analyze_closed_polarity(prec["polarity_text"], role="generic", strict_affirmed=True)
        if p_pol.polarity == "degenerate":
            refusals.append("degenerate_provenance_refused")
            contradictions.append(f"degenerate_provenance_polarity:{pid}")
            p_status = "blocked_degenerate"
        elif p_pol.polarity == "negated":
            refusals.append("negated_provenance_refused")
            contradictions.append(f"negated_provenance:{pid}")
            p_status = "blocked_negated"
        elif p_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_provenance_polarity")
            caveats.append(f"provenance_polarity:{pid}:{p_pol.shape}")
            if p_status == "valid_complete":
                p_status = "unknown_polarity"
        p_incomplete = (
            prec["picked_by"] is None
            or _is_degenerate_value(prec["picked_by"])
            or prec["picked_at_utc"] is None
            or prec["source_span"] is None
            or _is_degenerate_value(prec["source_span"])
        )
        if p_incomplete:
            missing_prov_term_ids.add(tid_p)
            reasons.append("missing_term_provenance")
            if p_status == "valid_complete":
                p_status = "incomplete_missing_provenance"
        elif tobj is not None:
            # Reconcile picker/source_span/picked_at against term record (catches picker<->source role swap!).
            if (
                tobj["picked_by"] is not None
                and semantic_text_key(prec["picked_by"]) != semantic_text_key(tobj["picked_by"])
            ) or (
                tobj["source_span"] is not None
                and semantic_text_key(prec["source_span"]) != semantic_text_key(tobj["source_span"])
            ) or (
                tobj["picked_at_utc"] is not None
                and prec["picked_at_utc"] != tobj["picked_at_utc"]
            ):
                refusals.append("provenance_role_mismatch_refused")
                contradictions.append(f"provenance_mismatch_vs_term:{pid}:{tid_p}")
                p_status = "blocked_mismatch"
        if not prec["expected_present"] or (exp_prv and pid not in exp_prv):
            ghost_count += 1
            reasons.append("ghost_provenance_unresolved")
            caveats.append(f"ghost_provenance:{pid}")
        if p_status == "valid_complete" and tid_p not in missing_prov_term_ids:
            valid_prov_term_ids.add(tid_p)
        prv_map[pid] = prec
        prv_audits.append(
            {
                "provenance_id": pid,
                "term_id": tid_p,
                "provenance_complete": not p_incomplete,
                "polarity": p_pol.polarity,
                "status": p_status,
                "absence_claimable": False,
            }
        )

    if exp_prv and set(prv_map.keys()) != exp_prv:
        reasons.append("provenance_inventory_mismatch")

    # 7. Intended local roles inventory.
    raw_rol = [] if intended_local_roles is None else list(intended_local_roles)
    if intended_local_roles is None:
        missing_inv_count += 1
        reasons.append("missing_intended_local_roles")
    elif len(raw_rol) > eff_policy["max_roles"]:
        raise TermBasketImportFailure("bound_error", f"intended_local_roles exceeds max_roles={eff_policy['max_roles']}")

    rol_map: dict[str, dict[str, Any]] = {}
    rol_term_seen: dict[str, str] = {}
    rol_audits: list[dict[str, Any]] = []
    for rrec, r_unsealed, r_forged in sorted((_validate_role(x, i) for i, x in enumerate(raw_rol)), key=lambda x: x[0]["role_id"]):
        rid = rrec["role_id"]
        r_status = "valid_matched"
        if r_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_role_record")
        if r_forged:
            refusals.append("forged_role_seal_refused")
            contradictions.append(f"forged_role_seal:{rid}")
            r_status = "blocked_forged"
        if not _check_basket_owner(rrec["basket_id"], f"role:{rid}"):
            r_status = "blocked_cross_basket"
        _check_freshness(rrec["recorded_at_utc"], f"role.{rid}.recorded_at_utc")
        _scan_text(rrec["polarity_text"], f"role_polarity:{rid}")
        if rid in rol_map:
            duplicate_count += 1
            refusals.append("duplicate_role_refused")
            contradictions.append(f"duplicate_role:{rid}")
            continue
        tid_r = rrec["term_id"]
        if tid_r in rol_term_seen:
            duplicate_count += 1
            refusals.append("duplicate_role_refused")
            contradictions.append(f"duplicate_role_for_term:{rid}:{rol_term_seen[tid_r]}")
            continue
        rol_term_seen[tid_r] = rid
        rk = _norm_key(rrec["intended_local_role"])
        if rk not in LOCAL_ROLES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_role_refused")
            contradictions.append(f"invalid_role_entry:{rid}")
            r_status = "blocked_invalid_role"
        tobj = term_map.get(tid_r)
        if tobj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_ref_refused")
            contradictions.append(f"role_unknown_term:{rid}")
            r_status = "blocked_unknown_term"
        elif rk != _norm_key(tobj["intended_local_role"]):
            refusals.append("local_role_mismatch_refused")
            contradictions.append(f"role_mismatch_vs_term:{rid}:{tid_r}")
            r_status = "blocked_mismatch"
        r_pol = analyze_closed_polarity(rrec["polarity_text"], role="generic", strict_affirmed=True)
        if r_pol.polarity == "degenerate":
            refusals.append("degenerate_role_refused")
            contradictions.append(f"degenerate_role_polarity:{rid}")
            r_status = "blocked_degenerate"
        elif r_pol.polarity == "negated":
            refusals.append("negated_role_refused")
            contradictions.append(f"negated_role_polarity:{rid}")
            r_status = "blocked_negated"
        elif r_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_role_polarity")
            caveats.append(f"role_polarity:{rid}:{r_pol.shape}")
            if r_status == "valid_matched":
                r_status = "unknown_polarity"
        if not rrec["expected_present"] or (exp_rol and rid not in exp_rol):
            ghost_count += 1
            reasons.append("ghost_role_unresolved")
            caveats.append(f"ghost_role:{rid}")
        rol_map[rid] = rrec
        rol_audits.append(
            {
                "role_id": rid,
                "term_id": tid_r,
                "intended_local_role": rk,
                "polarity": r_pol.polarity,
                "status": r_status,
                "absence_claimable": False,
            }
        )

    if set(term_map.keys()) - set(rol_term_seen.keys()):
        reasons.append("role_inventory_mismatch")
    if exp_rol and set(rol_map.keys()) != exp_rol:
        reasons.append("role_inventory_mismatch")

    # 8. Conflicts inventory (named, never silently overwritten).
    raw_con = [] if conflicts is None else list(conflicts)
    if conflicts is None:
        missing_inv_count += 1
        reasons.append("missing_conflicts")
    elif len(raw_con) > eff_policy["max_conflicts"]:
        raise TermBasketImportFailure("bound_error", f"conflicts exceeds max_conflicts={eff_policy['max_conflicts']}")

    con_map: dict[str, dict[str, Any]] = {}
    con_audits: list[dict[str, Any]] = []
    conflict_term_ids: set[str] = set()
    for crec, c_unsealed, c_forged in sorted((_validate_conflict(x, i) for i, x in enumerate(raw_con)), key=lambda x: x[0]["conflict_id"]):
        cid = crec["conflict_id"]
        c_status = "named_not_overwritten"
        if c_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_conflict_record")
        if c_forged:
            refusals.append("forged_conflict_seal_refused")
            contradictions.append(f"forged_conflict_seal:{cid}")
            c_status = "blocked_forged"
        if not _check_basket_owner(crec["basket_id"], f"conflict:{cid}"):
            c_status = "blocked_cross_basket"
        _check_freshness(crec["recorded_at_utc"], f"conflict.{cid}.recorded_at_utc")
        _scan_text(crec["reason_text"], f"conflict_reason:{cid}")
        if cid in con_map:
            duplicate_count += 1
            refusals.append("duplicate_conflict_refused")
            contradictions.append(f"duplicate_conflict:{cid}")
            continue
        ck = _norm_key(crec["conflict_kind"])
        if ck not in CONFLICT_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_conflict_kind_refused")
            contradictions.append(f"invalid_conflict_kind:{cid}")
            c_status = "blocked_invalid_kind"
        res_k = _norm_key(crec["resolution_status"])
        if res_k not in CONFLICT_RESOLUTIONS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_conflict_resolution_refused")
            contradictions.append(f"invalid_conflict_resolution:{cid}")
            c_status = "blocked_invalid_resolution"
        in_tid = crec["incoming_term_id"]
        if in_tid not in term_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_ref_refused")
            contradictions.append(f"conflict_unknown_term:{cid}:{in_tid}")
            c_status = "blocked_unknown_term"
        else:
            conflict_term_ids.add(in_tid)
        ex_tid = crec["existing_term_id"]
        if ex_tid is not None and ex_tid not in term_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_ref_refused")
            contradictions.append(f"conflict_unknown_existing_term:{cid}:{ex_tid}")
            c_status = "blocked_unknown_term"
        c_pol = analyze_closed_polarity(crec["reason_text"], role="generic")
        if c_pol.polarity == "degenerate":
            refusals.append("degenerate_conflict_refused")
            contradictions.append(f"degenerate_conflict_reason:{cid}")
            c_status = "blocked_degenerate"
        elif c_pol.polarity == "negated":
            refusals.append("negated_conflict_refused")
            contradictions.append(f"negated_conflict_reason:{cid}")
            c_status = "blocked_negated"
        elif c_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_conflict_polarity")
            caveats.append(f"conflict_polarity:{cid}:{c_pol.shape}")
            if c_status == "named_not_overwritten":
                c_status = "unknown_polarity"
        if not crec["expected_present"] or (exp_con and cid not in exp_con):
            ghost_count += 1
            reasons.append("ghost_conflict_unresolved")
            caveats.append(f"ghost_conflict:{cid}")
        con_map[cid] = crec
        con_audits.append(
            {
                "conflict_id": cid,
                "incoming_term_id": in_tid,
                "existing_term_id": ex_tid,
                "conflict_kind": ck,
                "resolution_status": res_k,
                "polarity": c_pol.polarity,
                "status": c_status,
                "absence_claimable": False,
            }
        )

    # Detect un-named IRI or label collisions across basket terms (silent overwrite protection).
    for group_kind, groups in (("iri_collision", term_iri_terms), ("label_collision", term_lbl_terms)):
        for _, tids in groups.items():
            if len(tids) > 1:
                sem_set = {term_sem_map[t] for t in tids}
                if len(sem_set) > 1:
                    for t in tids:
                        if t not in conflict_term_ids:
                            refusals.append("silent_overwrite_refused")
                            contradictions.append(f"unnamed_{group_kind}:{t}")

    if exp_con and set(con_map.keys()) != exp_con:
        reasons.append("conflict_inventory_mismatch")

    # 9. Rejected / candidate inventory.
    raw_rc = [] if rejected_candidates is None else list(rejected_candidates)
    if rejected_candidates is None:
        missing_inv_count += 1
        reasons.append("missing_rejected_candidates")
    elif len(raw_rc) > eff_policy["max_rejected_candidates"]:
        raise TermBasketImportFailure("bound_error", f"rejected_candidates exceeds max_rejected_candidates={eff_policy['max_rejected_candidates']}")

    rc_map: dict[str, dict[str, Any]] = {}
    rc_term_seen: dict[str, str] = {}
    rc_audits: list[dict[str, Any]] = []
    candidate_term_ids: set[str] = set()
    rejected_term_ids: set[str] = set()
    for rcrec, rc_unsealed, rc_forged in sorted((_validate_rc(x, i) for i, x in enumerate(raw_rc)), key=lambda x: x[0]["rc_id"]):
        rcid = rcrec["rc_id"]
        rc_st = _norm_key(rcrec["status"])
        rc_audit_status = rc_st
        if rc_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_rc_record")
        if rc_forged:
            refusals.append("forged_rc_seal_refused")
            contradictions.append(f"forged_rc_seal:{rcid}")
            rc_audit_status = "blocked_forged"
        if not _check_basket_owner(rcrec["basket_id"], f"rc:{rcid}"):
            rc_audit_status = "blocked_cross_basket"
        _check_freshness(rcrec["recorded_at_utc"], f"rc.{rcid}.recorded_at_utc")
        _scan_text(rcrec["reason_text"], f"rc_reason:{rcid}")
        if rcid in rc_map:
            duplicate_count += 1
            refusals.append("duplicate_rc_refused")
            contradictions.append(f"duplicate_rc:{rcid}")
            continue
        tid_rc = rcrec["term_id"]
        if tid_rc in rc_term_seen:
            duplicate_count += 1
            refusals.append("duplicate_rc_refused")
            contradictions.append(f"duplicate_rc_for_term:{rcid}:{rc_term_seen[tid_rc]}")
            continue
        rc_term_seen[tid_rc] = rcid
        if rc_st not in RC_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_rc_status_refused")
            contradictions.append(f"invalid_rc_status:{rcid}")
            rc_audit_status = "blocked_invalid_status"
        if tid_rc not in term_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_ref_refused")
            contradictions.append(f"rc_unknown_term:{rcid}")
            rc_audit_status = "blocked_unknown_term"
        else:
            if rc_st == "candidate":
                candidate_term_ids.add(tid_rc)
            elif rc_st == "rejected":
                rejected_term_ids.add(tid_rc)
        rc_pol = analyze_closed_polarity(rcrec["reason_text"], role="generic")
        if rc_pol.polarity == "degenerate":
            refusals.append("degenerate_rc_refused")
            contradictions.append(f"degenerate_rc_reason:{rcid}")
            rc_audit_status = "blocked_degenerate"
        elif rc_pol.polarity == "negated":
            refusals.append("negated_rc_refused")
            contradictions.append(f"negated_rc_reason:{rcid}")
            rc_audit_status = "blocked_negated"
        elif rc_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_rc_polarity")
            caveats.append(f"rc_polarity:{rcid}:{rc_pol.shape}")
            if rc_audit_status in RC_STATUSES:
                rc_audit_status = "unknown_polarity"
        if not rcrec["expected_present"] or (exp_rc and rcid not in exp_rc):
            ghost_count += 1
            reasons.append("ghost_rc_unresolved")
            caveats.append(f"ghost_rc:{rcid}")
        rc_map[rcid] = rcrec
        rc_audits.append(
            {
                "rc_id": rcid,
                "term_id": tid_rc,
                "declared_status": rc_st,
                "polarity": rc_pol.polarity,
                "status": rc_audit_status,
                "absence_claimable": False,
            }
        )

    if exp_rc and set(rc_map.keys()) != exp_rc:
        reasons.append("rc_inventory_mismatch")

    # 10. Imports inventory (seam: standalone first, plugin second; re-import idempotent).
    raw_imp = [] if imports is None else list(imports)
    if imports is None:
        missing_inv_count += 1
        reasons.append("missing_imports")
    elif len(raw_imp) > eff_policy["max_imports"]:
        raise TermBasketImportFailure("bound_error", f"imports exceeds max_imports={eff_policy['max_imports']}")

    imp_map: dict[str, dict[str, Any]] = {}
    imp_audits: list[dict[str, Any]] = []
    standalone_initial_by_term: dict[str, dict[str, Any]] = {}
    plugin_initial_by_term: dict[str, dict[str, Any]] = {}
    seen_initial_layer: set[tuple[str, str]] = set()
    idempotent_reimport_ids: list[str] = []
    imported_term_ids: set[str] = set()
    layer_target_models: dict[str, str] = {}

    if raw_imp and not exp_target_models and not exp_target_model_by_layer:
        reasons.append("missing_declared_target_model_inventory")

    for irec, i_unsealed, i_forged in sorted(
        (_validate_import(x, i) for i, x in enumerate(raw_imp)),
        key=lambda x: (x[0]["import_seq"], x[0]["import_id"]),
    ):
        iid = irec["import_id"]
        layer = _norm_key(irec["target_layer"])
        pkind = _norm_key(irec["pass_kind"])
        ist = _norm_key(irec["status"])
        tmid = irec["target_model_id"]
        i_status = "imported_valid"
        if i_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_import_record")
        if i_forged:
            refusals.append("forged_import_seal_refused")
            contradictions.append(f"forged_import_seal:{iid}")
            i_status = "blocked_forged"
        if not _check_basket_owner(irec["basket_id"], f"import:{iid}"):
            i_status = "blocked_cross_basket"
        _check_freshness(irec["recorded_at_utc"], f"import.{iid}.recorded_at_utc")
        _scan_text(irec["imported_term"], f"import_term:{iid}")
        _scan_text(irec["polarity_text"], f"import_polarity:{iid}")
        _scan_text(tmid, f"import_target_model:{iid}")
        if iid in imp_map:
            duplicate_count += 1
            refusals.append("duplicate_import_refused")
            contradictions.append(f"duplicate_import:{iid}")
            continue
        if _is_degenerate_value(tmid):
            out_of_inventory_count += 1
            refusals.append("unbound_target_model_refused")
            contradictions.append(f"degenerate_target_model:{iid}")
            i_status = "blocked_unbound_target"
        elif exp_target_models and tmid not in exp_target_models:
            out_of_inventory_count += 1
            refusals.append("unbound_target_model_refused")
            contradictions.append(f"unbound_target_model:{iid}")
            i_status = "blocked_unbound_target"
        if layer in exp_target_model_by_layer and tmid != exp_target_model_by_layer[layer]:
            out_of_inventory_count += 1
            refusals.append("mismatched_target_model_refused")
            contradictions.append(f"mismatched_layer_target_model:{iid}:{layer}")
            i_status = "blocked_mismatched_target"
        if layer in TARGET_LAYERS:
            prev_lmid = layer_target_models.get(layer)
            if prev_lmid is None:
                layer_target_models[layer] = tmid
            elif prev_lmid != tmid:
                refusals.append("mismatched_target_model_refused")
                contradictions.append(f"layer_target_model_mismatch:{iid}:{layer}")
                i_status = "blocked_mismatched_target"
            other_layer = "plugin" if layer == "standalone" else "standalone"
            if layer_target_models.get(other_layer) == tmid:
                refusals.append("mismatched_target_model_refused")
                contradictions.append(f"seam_shared_target_model:{iid}")
                i_status = "blocked_mismatched_target"
        if layer not in TARGET_LAYERS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_layer_refused")
            contradictions.append(f"invalid_import_layer:{iid}")
            i_status = "blocked_invalid_layer"
        if pkind not in PASS_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_pass_kind_refused")
            contradictions.append(f"invalid_pass_kind:{iid}")
            i_status = "blocked_invalid_pass_kind"
        if ist not in IMPORT_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_import_status_refused")
            contradictions.append(f"invalid_import_status:{iid}")
            i_status = "blocked_invalid_status"

        tid_i = irec["term_id"]
        tobj = term_map.get(tid_i)
        if tobj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_ref_refused")
            contradictions.append(f"import_unknown_term:{iid}:{tid_i}")
            i_status = "blocked_unknown_term"
        elif tobj["picked_at_utc"] is not None:
            imp_dt = parse_iso_utc(irec["recorded_at_utc"], f"import.{iid}.recorded_at_utc")
            pick_dt = parse_iso_utc(tobj["picked_at_utc"], f"term.{tid_i}.picked_at_utc")
            if imp_dt < pick_dt:
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"import_before_pick:{iid}:{tid_i}")
                i_status = "blocked_timestamp_order"

        # Re-derive semantics digest strictly.
        calc_sem = compute_semantics_digest(
            term=irec["imported_term"],
            iri=irec["imported_iri"],
            vocabulary=irec["imported_vocabulary"],
            version=irec["imported_version"],
            definition_digest=irec["imported_definition_digest"],
            local_role=irec["imported_local_role"],
        )
        if irec["semantics_digest"] != calc_sem:
            refusals.append("semantics_digest_mismatch_refused")
            contradictions.append(f"import_semantics_digest_mismatch:{iid}")
            i_status = "blocked_digest_mismatch"

        i_pol = analyze_closed_polarity(irec["polarity_text"], role="generic", strict_affirmed=True)
        if i_pol.polarity == "degenerate":
            refusals.append("degenerate_import_refused")
            contradictions.append(f"degenerate_import_polarity:{iid}")
            i_status = "blocked_degenerate"
        elif i_pol.polarity == "negated":
            refusals.append("negated_import_refused")
            contradictions.append(f"negated_import:{iid}")
            i_status = "blocked_negated"
        elif i_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_import_polarity")
            caveats.append(f"import_polarity:{iid}:{i_pol.shape}")
            if i_status == "imported_valid":
                i_status = "unknown_polarity"

        # Check provenance completeness & conflict/rejected contradictions for imported terms.
        if ist in ("imported", "idempotent_noop") and tobj is not None:
            if tid_i in missing_prov_term_ids or tid_i not in valid_prov_term_ids:
                refusals.append("missing_provenance_import_refused")
                contradictions.append(f"imported_without_provenance:{iid}:{tid_i}")
                i_status = "blocked_missing_provenance"
            if tid_i in conflict_term_ids:
                refusals.append("conflict_claimed_clean_refused")
                contradictions.append(f"conflict_term_imported:{iid}:{tid_i}")
                i_status = "blocked_conflict_imported"
            if tid_i in rejected_term_ids:
                refusals.append("rejected_term_imported_refused")
                contradictions.append(f"rejected_term_imported:{iid}:{tid_i}")
                i_status = "blocked_rejected_imported"
            if _norm_key(tobj["import_disposition"]) != "importable":
                refusals.append("disposition_import_contradiction_refused")
                contradictions.append(f"non_importable_term_imported:{iid}:{tid_i}")
                i_status = "blocked_disposition_contradiction"
            if pkind == "initial" and calc_sem != term_sem_map.get(tid_i):
                refusals.append("import_semantics_drift_refused")
                contradictions.append(f"import_differs_from_basket_term:{iid}:{tid_i}")
                i_status = "blocked_semantics_drift"

        # Seam order (standalone first, plugin second) & re-import idempotence.
        if pkind == "initial" and ist == "imported":
            if (tid_i, layer) in seen_initial_layer:
                duplicate_count += 1
                refusals.append("duplicate_import_refused")
                contradictions.append(f"duplicate_initial_import:{iid}:{tid_i}:{layer}")
                continue
            seen_initial_layer.add((tid_i, layer))
            if layer == "standalone":
                if irec["parent_import_id"] is not None:
                    refusals.append("seam_order_violation_refused")
                    contradictions.append(f"standalone_initial_has_parent:{iid}")
                    i_status = "blocked_seam_order"
                elif i_status == "imported_valid":
                    standalone_initial_by_term[tid_i] = irec
            elif layer == "plugin":
                par_id = irec["parent_import_id"]
                sa = standalone_initial_by_term.get(tid_i)
                if sa is None or par_id != sa["import_id"]:
                    refusals.append("plugin_before_standalone_refused")
                    contradictions.append(f"plugin_missing_standalone_parent:{iid}:{tid_i}")
                    i_status = "blocked_seam_order"
                else:
                    p_dt = parse_iso_utc(irec["recorded_at_utc"], f"import.{iid}.recorded_at_utc")
                    sa_dt = parse_iso_utc(sa["recorded_at_utc"], f"import.{sa['import_id']}.recorded_at_utc")
                    if irec["import_seq"] <= sa["import_seq"] or p_dt <= sa_dt:
                        refusals.append("plugin_before_standalone_refused")
                        contradictions.append(f"plugin_order_before_standalone:{iid}:{tid_i}")
                        i_status = "blocked_seam_order"
                    elif irec["semantics_digest"] != sa["semantics_digest"]:
                        refusals.append("import_semantics_drift_refused")
                        contradictions.append(f"plugin_semantics_differ_from_standalone:{iid}:{tid_i}")
                        i_status = "blocked_semantics_drift"
                    elif i_status == "imported_valid":
                        plugin_initial_by_term[tid_i] = irec
        elif pkind == "reimport":
            par_id = irec["parent_import_id"]
            par = imp_map.get(par_id) if par_id is not None else None
            if par is None or par["term_id"] != tid_i or _norm_key(par["target_layer"]) != layer:
                refusals.append("non_idempotent_reimport_refused")
                contradictions.append(f"reimport_missing_parent:{iid}")
                i_status = "blocked_non_idempotent"
            else:
                r_dt = parse_iso_utc(irec["recorded_at_utc"], f"import.{iid}.recorded_at_utc")
                par_dt = parse_iso_utc(par["recorded_at_utc"], f"import.{par['import_id']}.recorded_at_utc")
                if irec["import_seq"] <= par["import_seq"] or r_dt <= par_dt:
                    refusals.append("timestamp_order_violation_refused")
                    contradictions.append(f"reimport_before_parent:{iid}")
                    i_status = "blocked_timestamp_order"
                elif tmid != par["target_model_id"]:
                    refusals.append("mismatched_target_model_refused")
                    contradictions.append(f"reimport_target_model_mismatch:{iid}")
                    i_status = "blocked_mismatched_target"
                elif calc_sem != par["semantics_digest"] or calc_sem != term_sem_map.get(tid_i):
                    refusals.append("non_idempotent_reimport_refused")
                    contradictions.append(f"reimport_changed_semantics:{iid}:{tid_i}")
                    i_status = "blocked_non_idempotent"
                elif ist != "idempotent_noop":
                    refusals.append("non_idempotent_reimport_refused")
                    contradictions.append(f"reimport_not_marked_idempotent_noop:{iid}")
                    i_status = "blocked_non_idempotent"
                elif i_status == "imported_valid":
                    i_status = "idempotent_noop"
                    idempotent_reimport_ids.append(iid)
        elif ist == "idempotent_noop":
            refusals.append("non_idempotent_reimport_refused")
            contradictions.append(f"initial_marked_idempotent_noop:{iid}")
            i_status = "blocked_non_idempotent"
        elif ist in ("candidate", "conflict", "rejected"):
            i_status = ist

        if not irec["expected_present"] or (exp_imp and iid not in exp_imp):
            ghost_count += 1
            reasons.append("ghost_import_unresolved")
            caveats.append(f"ghost_import:{iid}")

        imp_map[iid] = irec
        imp_audits.append(
            {
                "import_id": iid,
                "term_id": tid_i,
                "target_layer": layer,
                "pass_kind": pkind,
                "import_seq": irec["import_seq"],
                "declared_status": ist,
                "semantics_digest": irec["semantics_digest"],
                "polarity": i_pol.polarity,
                "status": i_status,
                "absence_claimable": False,
            }
        )

    for tid_k in sorted(standalone_initial_by_term):
        if tid_k in plugin_initial_by_term and tid_k in valid_term_ids and tid_k in valid_prov_term_ids:
            imported_term_ids.add(tid_k)
        elif tid_k not in plugin_initial_by_term:
            reasons.append("incomplete_seam_missing_plugin_import")

    if exp_imp and set(imp_map.keys()) != exp_imp:
        reasons.append("import_inventory_mismatch")

    # 11. Round-trip re-export inventory.
    raw_rt = [] if round_trip_exports is None else list(round_trip_exports)
    if round_trip_exports is None:
        missing_inv_count += 1
        reasons.append("missing_round_trip_exports")
    elif len(raw_rt) > eff_policy["max_round_trips"]:
        raise TermBasketImportFailure("bound_error", f"round_trip_exports exceeds max_round_trips={eff_policy['max_round_trips']}")

    rt_map: dict[str, dict[str, Any]] = {}
    rt_term_seen: dict[str, str] = {}
    rt_audits: list[dict[str, Any]] = []
    rt_identical_terms: set[str] = set()
    diff_export_ids: list[str] = []
    for rtrec, rt_unsealed, rt_forged in sorted((_validate_round_trip(x, i) for i, x in enumerate(raw_rt)), key=lambda x: x[0]["export_id"]):
        eid = rtrec["export_id"]
        rst = _norm_key(rtrec["round_trip_status"])
        rt_status = "identical_verified" if rst == "identical" else "diff_named"
        if rt_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_round_trip_record")
        if rt_forged:
            refusals.append("forged_round_trip_seal_refused")
            contradictions.append(f"forged_round_trip_seal:{eid}")
            rt_status = "blocked_forged"
        if not _check_basket_owner(rtrec["basket_id"], f"round_trip:{eid}"):
            rt_status = "blocked_cross_basket"
        _check_freshness(rtrec["recorded_at_utc"], f"round_trip.{eid}.recorded_at_utc")
        _scan_text(rtrec["exported_term"], f"rt_term:{eid}")
        _scan_text(rtrec["reason_text"], f"rt_reason:{eid}")
        if eid in rt_map:
            duplicate_count += 1
            refusals.append("duplicate_round_trip_refused")
            contradictions.append(f"duplicate_round_trip:{eid}")
            continue
        tid_rt = rtrec["term_id"]
        if tid_rt in rt_term_seen:
            duplicate_count += 1
            refusals.append("duplicate_round_trip_refused")
            contradictions.append(f"duplicate_round_trip_for_term:{eid}:{rt_term_seen[tid_rt]}")
            continue
        rt_term_seen[tid_rt] = eid
        if rst not in ROUND_TRIP_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_round_trip_status_refused")
            contradictions.append(f"invalid_round_trip_status:{eid}")
            rt_status = "blocked_invalid_status"
        calc_exp_sem = compute_semantics_digest(
            term=rtrec["exported_term"],
            iri=rtrec["exported_iri"],
            vocabulary=rtrec["exported_vocabulary"],
            version=rtrec["exported_version"],
            definition_digest=rtrec["exported_definition_digest"],
            local_role=rtrec["exported_local_role"],
        )
        if rtrec["exported_semantics_digest"] != calc_exp_sem:
            refusals.append("semantics_digest_mismatch_refused")
            contradictions.append(f"round_trip_semantics_digest_mismatch:{eid}")
            rt_status = "blocked_digest_mismatch"
        imp_ref = imp_map.get(rtrec["import_id"])
        if imp_ref is None or imp_ref["term_id"] != tid_rt:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_import_ref_refused")
            contradictions.append(f"round_trip_unknown_import:{eid}")
            rt_status = "blocked_unknown_import"
        else:
            e_dt = parse_iso_utc(rtrec["recorded_at_utc"], f"round_trip.{eid}.recorded_at_utc")
            im_dt = parse_iso_utc(imp_ref["recorded_at_utc"], f"import.{imp_ref['import_id']}.recorded_at_utc")
            if e_dt < im_dt:
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"round_trip_before_import:{eid}")
                rt_status = "blocked_timestamp_order"
            actual_diffs: list[str] = []
            if semantic_text_key(rtrec["exported_term"]) != semantic_text_key(imp_ref["imported_term"]):
                actual_diffs.append("term")
            if normalize_iri_or_term(rtrec["exported_iri"]) != normalize_iri_or_term(imp_ref["imported_iri"]):
                actual_diffs.append("iri")
            if canonical_vocab_name(rtrec["exported_vocabulary"]) != canonical_vocab_name(imp_ref["imported_vocabulary"]):
                actual_diffs.append("vocabulary")
            if rtrec["exported_version"].strip().lower() != imp_ref["imported_version"].strip().lower():
                actual_diffs.append("version")
            if rtrec["exported_definition_digest"] != imp_ref["imported_definition_digest"]:
                actual_diffs.append("definition_digest")
            if _norm_key(rtrec["exported_local_role"]) != _norm_key(imp_ref["imported_local_role"]):
                actual_diffs.append("local_role")
            if actual_diffs:
                if rst == "identical":
                    refusals.append("round_trip_semantics_mismatch_refused")
                    contradictions.append(f"round_trip_claimed_identical_with_diff:{eid}")
                    rt_status = "blocked_semantics_mismatch"
                elif set(rtrec["diff_fields"]) != set(actual_diffs):
                    refusals.append("round_trip_diff_unnamed_refused")
                    contradictions.append(f"round_trip_diff_fields_mismatch:{eid}")
                    rt_status = "blocked_diff_mismatch"
                else:
                    diff_export_ids.append(eid)
                    reasons.append("round_trip_diff_named")
            else:
                if rst == "diff_named" or rtrec["diff_fields"]:
                    refusals.append("round_trip_semantics_mismatch_refused")
                    contradictions.append(f"round_trip_diff_claimed_when_identical:{eid}")
                    rt_status = "blocked_contradiction"
                elif rt_status == "identical_verified":
                    rt_identical_terms.add(tid_rt)
        rt_pol = analyze_closed_polarity(rtrec["reason_text"], role="generic")
        if rt_pol.polarity == "degenerate":
            refusals.append("degenerate_round_trip_refused")
            contradictions.append(f"degenerate_round_trip_reason:{eid}")
            rt_status = "blocked_degenerate"
        elif rt_pol.polarity == "negated":
            refusals.append("negated_round_trip_refused")
            contradictions.append(f"negated_round_trip:{eid}")
            rt_status = "blocked_negated"
        elif rt_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_round_trip_polarity")
            caveats.append(f"round_trip_polarity:{eid}:{rt_pol.shape}")
            if rt_status in ("identical_verified", "diff_named"):
                rt_status = "unknown_polarity"
        if not rtrec["expected_present"] or (exp_rt and eid not in exp_rt):
            ghost_count += 1
            reasons.append("ghost_round_trip_unresolved")
            caveats.append(f"ghost_round_trip:{eid}")
        rt_map[eid] = rtrec
        rt_audits.append(
            {
                "export_id": eid,
                "term_id": tid_rt,
                "import_id": rtrec["import_id"],
                "round_trip_status": rst,
                "diff_fields": list(rtrec["diff_fields"]),
                "exported_semantics_digest": rtrec["exported_semantics_digest"],
                "polarity": rt_pol.polarity,
                "status": rt_status,
                "absence_claimable": False,
            }
        )

    for tid_im in sorted(imported_term_ids):
        if tid_im not in rt_term_seen:
            reasons.append("missing_round_trip_export_gap")

    if exp_rt and set(rt_map.keys()) != exp_rt:
        reasons.append("round_trip_inventory_mismatch")

    # 12. Partition & coverage denominator reconciliation.
    accounted_terms = imported_term_ids | conflict_term_ids | candidate_term_ids | rejected_term_ids
    unaccounted_terms = sorted(set(term_map.keys()) - accounted_terms)
    if unaccounted_terms:
        reasons.append("unaccounted_basket_term_gap")

    total_terms = len(term_map)
    imported_count = len(imported_term_ids)
    imported_pct = (imported_count * 100 // total_terms) if total_terms > 0 else 0

    if inv_rec is not None:
        checks = (
            ("declared_term_count", len(term_map), "term_count_mismatch"),
            ("declared_vocabulary_count", len(voc_map), "vocabulary_count_mismatch"),
            ("declared_version_count", len(ver_map), "version_count_mismatch"),
            ("declared_digest_count", len(dig_map), "digest_count_mismatch"),
            ("declared_provenance_count", len(prv_map), "provenance_count_mismatch"),
            ("declared_role_count", len(rol_map), "role_count_mismatch"),
            ("declared_conflict_count", len(con_map), "conflict_count_mismatch"),
            ("declared_import_count", len(imp_map), "import_count_mismatch"),
            ("declared_rc_count", len(rc_map), "rc_count_mismatch"),
            ("declared_round_trip_count", len(rt_map), "round_trip_count_mismatch"),
        )
        for key, actual, tag in checks:
            if inv_rec[key] != actual:
                reasons.append(tag)
                if inv_rec[key] < actual or is_whole_claim:
                    refusals.append("denominator_mismatch_refused")
                    contradictions.append(f"{tag}:{inv_rec[key]}!={actual}")
        if inv_rec["expected_basket_denominator"] is not None and total_terms != inv_rec["expected_basket_denominator"]:
            reasons.append("basket_denominator_mismatch")
            if total_terms < inv_rec["expected_basket_denominator"] and is_whole_claim:
                refusals.append("subset_presented_whole_refused")
                contradictions.append("whole_scope_shrunk_basket")

    if total_terms < eff_policy["min_terms"]:
        reasons.append("below_min_terms_floor")

    has_conflicts_or_rc = bool(con_map or rc_map or conflict_term_ids or candidate_term_ids or rejected_term_ids or diff_export_ids)
    has_missing_prov = bool(missing_prov_term_ids)
    has_any_mismatch = any(r.endswith("_inventory_mismatch") or r.endswith("_count_mismatch") or r == "basket_denominator_mismatch" for r in reasons)

    # Empty conflicts / rejected set honesty check.
    unverified_no_conflicts = False
    if eff_no_conflicts or (_is_favourable_label(clean_decl_label) and not has_conflicts_or_rc):
        if has_conflicts_or_rc:
            refusals.append("false_no_conflicts_claim_refused")
            contradictions.append("claimed_no_conflicts_with_conflicts_present")
        elif (
            inv_rec is None
            or bsk_rec is None
            or src_rec is None
            or missing_inv_count > 0
            or total_terms == 0
            or has_any_mismatch
            or unaccounted_terms
        ):
            unverified_no_conflicts = True
            reasons.append("unknown_unverified_no_conflicts")

    # Label-vs-shape contradiction + stale presented current.
    if stale_detected and _is_favourable_label(clean_decl_label):
        refusals.append("stale_audit_presented_current_refused")
        contradictions.append("stale_presented_current")
    if _is_favourable_label(clean_decl_label) and (
        has_conflicts_or_rc or has_missing_prov or unaccounted_terms or total_terms == 0 or not basket_digest_verified or not source_desc_digest_verified
    ):
        refusals.append("favourable_label_contradicts_shape_refused")
        contradictions.append("declared_label_contradicts_basket")

    # 13. Verdict strictly from shape.
    if refusals:
        verdict = "blocked_tbi_violation"
    elif unverified_no_conflicts:
        verdict = "unknown_unverified_no_conflicts"
    elif total_terms == 0:
        verdict = "unknown_empty_basket"
        if "empty_basket_terms" not in reasons:
            reasons.append("empty_basket_terms")
    elif stale_detected:
        verdict = "unknown_stale_audit"
    elif (
        missing_inv_count > 0
        or "whole_scope_missing_reference_inventory" in reasons
        or "label_only_inventory_unverified" in reasons
        or "missing_declared_target_model_inventory" in reasons
        or unsealed_count > 0
    ):
        verdict = "unknown_incomplete"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif has_missing_prov:
        verdict = "unknown_missing_provenance"
    elif (
        has_conflicts_or_rc
        or unaccounted_terms
        or has_any_mismatch
        or ghost_count > 0
        or "missing_round_trip_export_gap" in reasons
        or "incomplete_seam_missing_plugin_import" in reasons
        or imported_pct < eff_policy["min_imported_pct"]
        or len(rt_identical_terms) != len(imported_term_ids)
    ):
        verdict = "tbi_partial_conflict"
    else:
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["term_basket_import"],
            {
                "inventory": inventory,
                "source_vocabularies": source_vocabularies,
                "basket_terms": basket_terms,
                "provenance_records": provenance_records,
            },
            inventory=inventory if isinstance(inventory, Mapping) else None,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_findings = _rbg_guard_complete(
            surface="term_basket_import",
            candidate_verdict="tbi_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["term_basket_import"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_tbi_violation",
        )
        for _rf in _rbg_findings:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    coverage_denominator = {
        "total_terms": total_terms,
        "imported_terms": imported_count,
        "conflict_terms": len(conflict_term_ids),
        "candidate_terms": len(candidate_term_ids),
        "rejected_terms": len(rejected_term_ids),
        "unaccounted_terms": len(unaccounted_terms),
        "imported_pct": imported_pct,
        "round_trip_identical_count": len(rt_identical_terms),
        "round_trip_diff_count": len(diff_export_ids),
        "idempotent_reimport_count": len(idempotent_reimport_ids),
    }
    denominator = {
        "term_count": len(term_map),
        "vocabulary_count": len(voc_map),
        "version_count": len(ver_map),
        "digest_count": len(dig_map),
        "provenance_count": len(prv_map),
        "role_count": len(rol_map),
        "conflict_count": len(con_map),
        "import_count": len(imp_map),
        "rc_count": len(rc_map),
        "round_trip_count": len(rt_map),
        "rule_count": len(eff_rule_ids),
        "duplicate_count": duplicate_count,
        "ghost_count": ghost_count,
        "out_of_inventory_count": out_of_inventory_count,
        "unsealed_count": unsealed_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "basket_id": eff_bid or "basket-unknown",
        "as_of_utc": eff_as_of_str,
        "verdict": verdict,
        "ontology_record_kind": eff_kind,
        "policy_hash": compute_policy_hash(eff_policy),
        "policy_defaulted": policy_defaulted,
        "declared_label": clean_decl_label,
        "declared_scope": clean_decl_scope,
        "no_conflicts_claimed": eff_no_conflicts,
        "basket_digest_verified": basket_digest_verified,
        "source_description_digest_verified": source_desc_digest_verified,
        "inventories_present": {
            "basket": bsk_rec is not None,
            "source_description": src_rec is not None,
            "inventory": inv_rec is not None,
            "basket_terms": basket_terms is not None,
            "source_vocabularies": source_vocabularies is not None,
            "vocabulary_versions": vocabulary_versions is not None,
            "definition_digests": definition_digests is not None,
            "provenance_records": provenance_records is not None,
            "intended_local_roles": intended_local_roles is not None,
            "conflicts": conflicts is not None,
            "imports": imports is not None,
            "rejected_candidates": rejected_candidates is not None,
            "round_trip_exports": round_trip_exports is not None,
        },
        "term_audits": term_audits,
        "vocabulary_audits": voc_audits,
        "version_audits": ver_audits,
        "digest_audits": dig_audits,
        "provenance_audits": prv_audits,
        "role_audits": rol_audits,
        "conflict_audits": con_audits,
        "import_audits": imp_audits,
        "rc_audits": rc_audits,
        "round_trip_audits": rt_audits,
        "rule_ids": eff_rule_ids,
        "imported_term_ids": sorted(imported_term_ids),
        "candidate_term_ids": sorted(candidate_term_ids),
        "conflict_term_ids": sorted(conflict_term_ids),
        "rejected_term_ids": sorted(rejected_term_ids),
        "idempotent_reimport_ids": sorted(idempotent_reimport_ids),
        "diff_export_ids": sorted(diff_export_ids),
        "coverage_denominator": coverage_denominator,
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


def verify_tbi_report(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal, per-item consistency, hygiene, and re-derive if source supplied."""
    rep = _require_mapping(report, "report")
    _reject_unknown_keys(rep, _ALLOWED_REPORT_KEYS, "report")
    if rep.get("schema") != EVALUATION_SCHEMA:
        raise TermBasketImportFailure("schema_error", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if rep.get("absence_claimable") is not False:
        raise TermBasketImportFailure("tamper_error", "absence_claimable must be strictly False")
    raw_seal = rep.get("evaluation_seal")
    if type(raw_seal) is not str or not raw_seal.startswith("tbirp:"):
        raise TermBasketImportFailure("tamper_error", "missing or invalid evaluation_seal")
    if raw_seal != compute_evaluation_seal(rep):
        raise TermBasketImportFailure("tamper_error", "evaluation_seal mismatch (forged report)")

    # Refuse unredacted identifier/secret shapes on any report surface field.
    for fld in ("declared_label", "declared_scope"):
        fval = rep.get(fld)
        if isinstance(fval, str) and (scan_secret_shapes(fval) or _has_identifier_shape(fval)):
            raise TermBasketImportFailure("tamper_error", f"unredacted identifier or secret shape in report.{fld}")
    for ta in rep.get("term_audits") or []:
        if isinstance(ta, Mapping):
            tval = ta.get("term")
            if isinstance(tval, str) and (scan_secret_shapes(tval) or _has_identifier_shape(tval)):
                raise TermBasketImportFailure("tamper_error", "unredacted identifier or secret shape in term_audits.term")

    denom = _require_mapping(rep.get("denominator"), "report.denominator")
    cov = _require_mapping(rep.get("coverage_denominator"), "report.coverage_denominator")
    lists = {
        "term_count": rep.get("term_audits"),
        "vocabulary_count": rep.get("vocabulary_audits"),
        "version_count": rep.get("version_audits"),
        "digest_count": rep.get("digest_audits"),
        "provenance_count": rep.get("provenance_audits"),
        "role_count": rep.get("role_audits"),
        "conflict_count": rep.get("conflict_audits"),
        "import_count": rep.get("import_audits"),
        "rc_count": rep.get("rc_audits"),
        "round_trip_count": rep.get("round_trip_audits"),
    }
    if not all(isinstance(v, list) for v in lists.values()):
        raise TermBasketImportFailure("schema_error", "report audit arrays must be lists")
    for k, arr in lists.items():
        if denom.get(k) != len(arr):  # type: ignore[arg-type]
            raise TermBasketImportFailure("tamper_error", f"report denominator.{k} disagrees with per-item audit list")

    if rep.get("verdict") == "tbi_complete_verified":
        valid_per_item: dict[str, frozenset[str]] = {
            "term_audits": frozenset({"valid_importable"}),
            "vocabulary_audits": frozenset({"valid_reconciled"}),
            "version_audits": frozenset({"valid_reconciled"}),
            "digest_audits": frozenset({"valid_matched"}),
            "provenance_audits": frozenset({"valid_complete"}),
            "role_audits": frozenset({"valid_matched"}),
            "conflict_audits": frozenset({"named_not_overwritten"}),
            "import_audits": frozenset({"imported_valid", "idempotent_noop"}),
            "rc_audits": frozenset({"candidate", "rejected"}),
            "round_trip_audits": frozenset({"identical_verified"}),
        }
        bad_item = False
        for lk, ok_states in valid_per_item.items():
            for item in rep.get(lk, []):  # type: ignore[union-attr]
                if not isinstance(item, Mapping) or item.get("status") not in ok_states:
                    bad_item = True
                    break
            if bad_item:
                break
        bad_denom = any(
            denom.get(dk, 0) != 0
            for dk in (
                "conflict_count",
                "rc_count",
                "duplicate_count",
                "ghost_count",
                "out_of_inventory_count",
                "unsealed_count",
                "ambiguous_polarity_count",
            )
        )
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
                or r in (
                    "stale_audit_record",
                    "whole_scope_missing_reference_inventory",
                    "label_only_inventory_unverified",
                    "empty_basket_terms",
                    "unknown_unverified_no_conflicts",
                    "round_trip_diff_named",
                    "below_min_terms_floor",
                    "incomplete_seam_missing_plugin_import",
                )
            )
        ]
        if (
            rep.get("refusals")
            or rep.get("conflict_term_ids")
            or rep.get("candidate_term_ids")
            or rep.get("rejected_term_ids")
            or rep.get("diff_export_ids")
            or not rep.get("basket_digest_verified")
            or not rep.get("source_description_digest_verified")
            or cov.get("total_terms", 0) <= 0
            or cov.get("imported_terms") != cov.get("total_terms")
            or cov.get("round_trip_identical_count") != cov.get("total_terms")
            or bad_item
            or bad_denom
            or bad_reasons
        ):
            raise TermBasketImportFailure("tamper_error", "complete verdict contradicts per-item audit state")

    if verify_source is not None:
        src = _require_mapping(verify_source, "verify_source")
        rederived = evaluate_term_basket_import(**src)
        if (
            rederived["evaluation_seal"] != raw_seal
            or rederived["verdict"] != rep.get("verdict")
            or rederived["coverage_denominator"] != cov
            or rederived["denominator"] != denom
        ):
            raise TermBasketImportFailure("tamper_error", "supplied report disagrees with source-rederived evaluation")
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


def export_tbi_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export verified Onto #5 term-basket import seam verdicts and counts as KG triples."""
    chk = verify_tbi_report(report, verify_source=verify_source)
    rep = chk["report"]
    subj = f"tbi_basket:{rep['basket_id']}"
    cov = rep["coverage_denominator"]
    denom = rep["denominator"]
    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "tbi_verdict", "object": str(rep["verdict"])},
        {"subject": subj, "predicate": "tbi_total_terms", "object": str(cov["total_terms"])},
        {"subject": subj, "predicate": "tbi_imported_terms", "object": str(cov["imported_terms"])},
        {"subject": subj, "predicate": "tbi_conflict_terms", "object": str(cov["conflict_terms"])},
        {"subject": subj, "predicate": "tbi_candidate_terms", "object": str(cov["candidate_terms"])},
        {"subject": subj, "predicate": "tbi_rejected_terms", "object": str(cov["rejected_terms"])},
        {"subject": subj, "predicate": "tbi_unaccounted_terms", "object": str(cov["unaccounted_terms"])},
        {"subject": subj, "predicate": "tbi_imported_pct", "object": str(cov["imported_pct"])},
        {"subject": subj, "predicate": "tbi_round_trip_identical_count", "object": str(cov["round_trip_identical_count"])},
        {"subject": subj, "predicate": "tbi_round_trip_diff_count", "object": str(cov["round_trip_diff_count"])},
        {"subject": subj, "predicate": "tbi_idempotent_reimport_count", "object": str(cov["idempotent_reimport_count"])},
        {"subject": subj, "predicate": "tbi_basket_digest_verified", "object": "true" if rep["basket_digest_verified"] else "false"},
        {"subject": subj, "predicate": "tbi_source_digest_verified", "object": "true" if rep["source_description_digest_verified"] else "false"},
        {"subject": subj, "predicate": "tbi_conflict_count", "object": str(denom["conflict_count"])},
        {"subject": subj, "predicate": "tbi_export_verification", "object": chk["export_verification"]},
        {"subject": subj, "predicate": "tbi_source_binding_verified", "object": "true" if chk["source_binding_verified"] else "false"},
        {"subject": subj, "predicate": "tbi_policy_hash", "object": str(rep["policy_hash"])},
        {"subject": subj, "predicate": "tbi_absence_claimable", "object": "false"},
    ]
    for tid in rep["conflict_term_ids"]:
        triples.append({"subject": subj, "predicate": "tbi_conflict_term", "object": tid})
    for r in rep["refusals"]:
        triples.append({"subject": subj, "predicate": "tbi_refusal", "object": r})
    return {
        "schema": "compose_core.tbi_kg_triples/1",
        "basket_id": rep["basket_id"],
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
        "basket_id": rep["basket_id"],
        "verdict": rep["verdict"],
        "coverage_denominator": dict(rep["coverage_denominator"]),
        "basket_digest_verified": bool(rep["basket_digest_verified"]),
        "source_description_digest_verified": bool(rep["source_description_digest_verified"]),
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
    chk = verify_tbi_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "portal_hub")
    base["import_complete_verified"] = bool(chk["source_binding_verified"] and rep["verdict"] == "tbi_complete_verified")
    base["conflict_count"] = rep["denominator"]["conflict_count"]
    base["candidate_count"] = len(rep["candidate_term_ids"])
    return base


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_tbi_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "model_gateway")
    base["must_surface_conflict_notice"] = bool(rep["conflict_term_ids"] or rep["diff_export_ids"])
    base["must_quarantine_unverified"] = bool(
        not chk["source_binding_verified"]
        or rep["verdict"] in (
            "blocked_tbi_violation",
            "unknown_missing_provenance",
            "unknown_unverified_no_conflicts",
            "unknown_empty_basket",
            "unknown_stale_audit",
            "unknown_incomplete",
            "unknown_polarity",
        )
    )
    return base


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_tbi_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "policy_compile")
    base["policy_hash"] = rep["policy_hash"]
    base["policy_defaulted"] = rep["policy_defaulted"]
    base["refusal_count"] = len(rep["refusals"])
    base["conflict_count"] = rep["denominator"]["conflict_count"]
    base["secret_shape_hit_count"] = len(rep["secret_shape_hits"])
    return base
