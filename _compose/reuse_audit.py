"""Pure-stdlib offline evaluator for Onto #2: Pick-and-roll reuse audit (borrow vs coin).

Core invariants:
- Every declared model term is classified ``borrowed`` / ``coined`` / ``unknown``
  with source ``vocabulary_id`` + non-empty ``version`` for borrowed terms.
  Coined terms beside an adequate borrowed term are flagged and require a
  non-degenerate, affirmed reason.
- Overlaps/conflicts (``same_label_different_definition``,
  ``same_definition_different_label``, ``broader_narrower_mismatch``) are
  derived from source/model definitions and reconciled against declared
  ``overlap_conflicts``; terms are never merged by label. An empty overlap set
  on a claimed complete audit yields ``unknown_unverified_no_conflicts`` unless
  all 7 inventories reconcile and complete definitions are present.
- Specialist-reach gate: reaching for a ``specialist`` vocabulary requires
  declared insufficiency evidence (``missing_property``, ``missing_relation``,
  or ``missing_constraint``) absent from the cited general term's definition,
  never a preference label. Negated insufficiency never justifies reach.
- Borrowed-term semantic drift: local redefinition of a borrowed term without
  renaming local and declaring a ``semantic_drifts`` record is blocked as a
  silent fork. Negated drift never clears a derived definition fork.
- Ontologies are data; rules are edges: rules-only records (zero terms with
  rules only) are malformed and refused, never a complete ontology.
- All 7 declared inventories (``model_terms``, ``source_vocabularies``,
  ``borrowed_terms``, ``coined_terms``, ``overlap_conflicts``,
  ``specialist_reaches``, ``semantic_drifts``) reconcile against derived
  deduplicated denominators; whole-scope claims require ``reference_inventory``.
- Delegates closed-set polarity to ``_compose.polarity_guard``, secret-shape
  scanning to ``_compose.secret_shape_guard``, and whole-scope synonyms to
  ``_compose.scope_tokens``.
- Unkeyed SHA-256 seals (``rau*:``) provide tamper-evidence over recorded
  inputs, not cryptographic attestation. ``absence_claimable`` is strictly
  ``False`` on every verdict, record, audit, projection, and KG triple.

Concept mined from Onto-Explorer/Onto20Q (``onto-mining-2026-12-29.md`` #2);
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

POLICY_SCHEMA = "compose_core.reuse_audit_policy/1"
INVENTORY_SCHEMA = "compose_core.reuse_audit_inventory/1"
VOCABULARY_SCHEMA = "compose_core.reuse_audit_vocabulary/1"
MODEL_TERM_SCHEMA = "compose_core.reuse_audit_model_term/1"
BORROWED_TERM_SCHEMA = "compose_core.reuse_audit_borrowed_term/1"
COINED_TERM_SCHEMA = "compose_core.reuse_audit_coined_term/1"
OVERLAP_SCHEMA = "compose_core.reuse_audit_overlap_conflict/1"
SPECIALIST_REACH_SCHEMA = "compose_core.reuse_audit_specialist_reach/1"
SEMANTIC_DRIFT_SCHEMA = "compose_core.reuse_audit_semantic_drift/1"
EVALUATION_SCHEMA = "compose_core.reuse_audit_report/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_vocabulary_registry_lookup",
    "live_llm_reuse_recommender",
    "live_ontology_diff_service",
    "live_embedding_overlap_matcher",
)

CLASSIFICATIONS: frozenset[str] = frozenset({"borrowed", "coined", "unknown"})
VOCABULARY_TIERS: frozenset[str] = frozenset({"general", "specialist"})
ONTOLOGY_RECORD_KINDS: frozenset[str] = frozenset({"vocabulary_data", "ontology_data", "rules_only"})
OVERLAP_KINDS: frozenset[str] = frozenset(
    {
        "same_label_different_definition",
        "same_definition_different_label",
        "broader_narrower_mismatch",
    }
)
INSUFFICIENCY_EVIDENCE_KINDS: frozenset[str] = frozenset(
    {"missing_property", "missing_relation", "missing_constraint"}
)
PREFERENCE_LABELS: frozenset[str] = frozenset(
    {
        "preferred",
        "preference",
        "cleaner",
        "nicer",
        "style",
        "convenience",
        "team_choice",
        "better_fit",
        "modern",
        "popular",
        "familiar",
        "aesthetic",
    }
)
BORROWER_ROLES: frozenset[str] = frozenset({"borrower"})
COINER_ROLES: frozenset[str] = frozenset({"coiner"})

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

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete",
        "completed",
        "complete_verified",
        "reuse_audit_complete",
        "reuse_audit_complete_verified",
        "clean",
        "verified",
        "pass",
        "passed",
        "ok",
        "done",
        "declared_done",
        "declareddone",
        "no_conflicts",
        "noconflicts",
        "no_drift",
        "nodrift",
        "all_borrowed",
        "allborrowed",
        "borrowed_adequate",
        "borrowedadequate",
        "current",
        "approved",
    }
)

_EVIDENCE_BY_LABEL_SET: frozenset[str] = frozenset(
    {"none", "skip", "skipped", "todo", "tbd", "n/a", "na", "declared_done", "done", "ok", "pass", "no_conflicts", "no_drift"}
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_version_for_borrowed": True,
    "require_overlap_reconciliation": True,
    "require_specialist_insufficiency": True,
    "block_silent_drift": True,
    "allow_label_merge": False,
    "allow_rules_only_ontology": False,
    "allow_preference_specialist_reach": False,
    "min_overlap_checks": 1,
    "min_drift_checks": 1,
    "max_model_terms": 500,
    "max_vocabularies": 100,
    "max_borrowed_terms": 500,
    "max_coined_terms": 500,
    "max_overlaps": 1000,
    "max_specialist_reaches": 500,
    "max_semantic_drifts": 500,
    "max_age_seconds": 86400,
}

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and fixtures only; live vocabulary registry lookups, LLM reuse recommenders, ontology diff services, and embedding overlap matchers are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (rau*:) provide tamper-evidence over recorded inputs, not cryptographic authentication or human identity attestation.",
    "Secret-shape scanning delegates to _compose.secret_shape_guard (pattern names only, never echoing raw secret values); closed-set polarity delegates to _compose.polarity_guard.",
    "Ontologies are data and rules are edges: rules-only records are malformed and refused, never treated as a complete ontology.",
    "Overlap detection compares normalized declared labels, definitions, and broader/narrower links; semantic synonymy beyond declared definitions requires human curation.",
    "Specialist-reach validation checks declared missing_property/missing_relation/missing_constraint against the general term's declared features; whether a domain truly needs that feature remains a domain judgment.",
    "absence_claimable is strictly false on every verdict, record, audit, projection, and KG triple.",
)

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
_ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "run_id",
        "recorded_at_utc",
        "expected_model_term_ids",
        "expected_vocabulary_ids",
        "expected_borrowed_term_ids",
        "expected_coined_term_ids",
        "expected_overlap_ids",
        "expected_specialist_reach_ids",
        "expected_semantic_drift_ids",
        "expected_coined_model_term_ids",
        "declared_model_term_count",
        "declared_vocabulary_count",
        "declared_borrowed_count",
        "declared_coined_count",
        "declared_overlap_count",
        "declared_specialist_reach_count",
        "declared_semantic_drift_count",
        "inventory_label",
        "inventory_seal",
    }
)
_ALLOWED_VOCAB_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "vocabulary_id",
        "run_id",
        "vocabulary_name",
        "version",
        "tier",
        "ontology_record_kind",
        "term_definitions",
        "rule_ids",
        "recorded_at_utc",
        "expected_present",
        "vocabulary_seal",
    }
)
_ALLOWED_TERM_DEF_KEYS: frozenset[str] = frozenset(
    {
        "iri",
        "label",
        "definition",
        "properties",
        "relations",
        "constraints",
        "broader_of",
        "narrower_of",
    }
)
_ALLOWED_MODEL_TERM_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "model_term_id",
        "run_id",
        "iri",
        "label",
        "definition",
        "claimed_classification",
        "properties",
        "relations",
        "constraints",
        "broader_of",
        "narrower_of",
        "merge_by_label_claimed",
        "recorded_at_utc",
        "expected_present",
        "model_term_seal",
    }
)
_ALLOWED_BORROWED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "borrow_id",
        "run_id",
        "model_term_id",
        "vocabulary_id",
        "vocabulary_version",
        "source_term_id",
        "source_iri",
        "actor_role",
        "local_definition",
        "local_properties",
        "local_relations",
        "local_constraints",
        "local_redefined",
        "renamed_local",
        "local_term_id",
        "rationale_text",
        "recorded_at_utc",
        "expected_present",
        "borrowed_seal",
    }
)
_ALLOWED_COINED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "coin_id",
        "run_id",
        "model_term_id",
        "actor_role",
        "adequate_borrowed_vocabulary_id",
        "adequate_borrowed_term_id",
        "reason_text",
        "recorded_at_utc",
        "expected_present",
        "coined_seal",
    }
)
_ALLOWED_OVERLAP_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "overlap_id",
        "run_id",
        "kind",
        "term_a_ref",
        "term_b_ref",
        "merged_by_label",
        "rationale_text",
        "recorded_at_utc",
        "expected_present",
        "overlap_seal",
    }
)
_ALLOWED_SPECIALIST_REACH_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "reach_id",
        "run_id",
        "model_term_id",
        "specialist_vocabulary_id",
        "specialist_term_id",
        "general_vocabulary_id",
        "general_term_id",
        "evidence_kind",
        "missing_feature_name",
        "preference_only",
        "insufficient_claimed",
        "rationale_text",
        "recorded_at_utc",
        "expected_present",
        "specialist_reach_seal",
    }
)
_ALLOWED_DRIFT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "drift_id",
        "run_id",
        "borrow_id",
        "model_term_id",
        "vocabulary_id",
        "source_term_id",
        "local_term_id",
        "renamed_local",
        "silent_fork_claimed",
        "rationale_text",
        "recorded_at_utc",
        "expected_present",
        "drift_seal",
    }
)
_ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "as_of_utc",
        "verdict",
        "policy_hash",
        "policy_defaulted",
        "declared_label",
        "declared_scope",
        "no_conflicts_claimed",
        "inventories_present",
        "model_term_audits",
        "vocabulary_audits",
        "borrowed_term_audits",
        "coined_term_audits",
        "overlap_audits",
        "specialist_reach_audits",
        "semantic_drift_audits",
        "derived_overlaps",
        "flagged_coined_ids",
        "unjustified_specialist_reach_ids",
        "silent_drift_ids",
        "unknown_model_term_ids",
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


class ReuseAuditFailure(ValueError):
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
        raise ReuseAuditFailure("bound_error", f"JSON nesting exceeds max depth {_MAX_JSON_DEPTH}")
    if isinstance(val, dict):
        for v in val.values():
            _check_json_depth(v, depth + 1)
    elif isinstance(val, list):
        for item in val:
            _check_json_depth(item, depth + 1)


def strict_loads(raw_text: str) -> Any:
    """Parse JSON strictly: reject duplicate keys, NaN/Infinity, and excessive depth."""
    if type(raw_text) is not str:
        raise ReuseAuditFailure("type_error", "JSON input must be a str")

    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise ReuseAuditFailure("duplicate_key", f"duplicate JSON key {k!r}")
            out[k] = v
        return out

    def _no_const(token: str) -> Any:
        raise ReuseAuditFailure("type_error", f"non-finite JSON constant {token!r} forbidden")

    try:
        parsed = json.loads(raw_text, object_pairs_hook=_no_dups, parse_constant=_no_const)
    except ReuseAuditFailure:
        raise
    except json.JSONDecodeError as exc:
        raise ReuseAuditFailure("json_error", f"invalid JSON: {exc}") from exc
    _check_json_depth(parsed)
    return parsed


def _require_mapping(val: Any, field: str) -> dict[str, Any]:
    if not isinstance(val, Mapping):
        raise ReuseAuditFailure("type_error", f"{field} must be a mapping")
    out: dict[str, Any] = {}
    for k, v in val.items():
        if type(k) is not str:
            raise ReuseAuditFailure("type_error", f"{field} keys must be strict str")
        out[k] = v
    return out


def _reject_unknown_keys(m: Mapping[str, Any], allowed: frozenset[str], field: str) -> None:
    extra = sorted(set(m.keys()) - allowed)
    if extra:
        raise ReuseAuditFailure("unknown_key", f"{field} has unknown key(s): {extra}")


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise ReuseAuditFailure("type_error", f"{field} must be a strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, lo: int = 0, hi: int = _MAX_COUNT_CEILING) -> int:
    if type(val) is not int:
        raise ReuseAuditFailure("type_error", f"{field} must be a strict int (bool/float/str forbidden)")
    if val < lo or val > hi:
        raise ReuseAuditFailure("bound_error", f"{field} must be within [{lo}, {hi}]")
    return val


def _require_text(val: Any, field: str, *, max_len: int = 1024, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise ReuseAuditFailure("type_error", f"{field} must be a strict str")
    if "\x00" in val:
        raise ReuseAuditFailure("value_error", f"{field} contains NUL byte")
    if len(val) > max_len:
        raise ReuseAuditFailure("bound_error", f"{field} exceeds max length {max_len}")
    if not allow_empty and not val.strip():
        raise ReuseAuditFailure("value_error", f"{field} must be non-empty")
    return val


def _require_opt_text(val: Any, field: str, *, max_len: int = 1024) -> str | None:
    if val is None:
        return None
    return _require_text(val, field, max_len=max_len)


def _require_clean_id(val: Any, field: str) -> str:
    s = _require_text(val, field, max_len=128)
    if not _CLEAN_ID_RE.match(s):
        raise ReuseAuditFailure("value_error", f"{field} has invalid identifier shape: {s!r}")
    return s


def _require_opt_clean_id(val: Any, field: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, field)


def _require_str_list(val: Any, field: str, *, max_items: int = 1000, max_len: int = 256) -> list[str]:
    if not isinstance(val, list):
        raise ReuseAuditFailure("type_error", f"{field} must be a list of strings")
    if len(val) > max_items:
        raise ReuseAuditFailure("bound_error", f"{field} exceeds max_items={max_items}")
    return [_require_text(item, f"{field}[{i}]", max_len=max_len) for i, item in enumerate(val)]


def _require_clean_id_list(val: Any, field: str, *, max_items: int = 1000) -> list[str]:
    items = _require_str_list(val, field, max_items=max_items, max_len=128)
    return [_require_clean_id(item, f"{field}[{i}]") for i, item in enumerate(items)]


def _norm_key(val: str) -> str:
    return re.sub(r"[\s\-]+", "_", val.strip().lower())


def semantic_text_key(text: str) -> str:
    """Normalize text for meaning-preserving comparisons (quotes, dashes, case, punctuation, whitespace)."""
    s = _pg_normalize_surface(text)
    s = re.sub(r"[.,;:!?'\"()\[\]{}]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_SAFE_IRI_SCHEMES: tuple[str, ...] = ("https://", "http://", "urn:")
_IRI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_BAD_IRI_CHAR_RE = re.compile(r"[\s\\<>\"{}|^`%@]|\x7f|[\x00-\x1f]")
_SPECIALIST_MARKER_RE = re.compile(r"(?:^|[\-_/:.#\s])(?:spec|specialist)(?:[\-_/:.#\s]|$)", re.IGNORECASE)
_VOCAB_ID_TOKEN_RE_TEMPLATE = r"(?<![a-z0-9_\-]){tok}(?![a-z0-9_\-])"


def _norm_feature_set(items: Sequence[str]) -> frozenset[str]:
    return frozenset(semantic_text_key(x) for x in items if semantic_text_key(x))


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


def _validate_iri(raw: str) -> tuple[bool, str | None]:
    """Validate IRI/CURIE syntax and scheme strictly. Returns ``(ok, reason)``."""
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
        if "/" in rest:
            host, path = rest.split("/", 1)
        else:
            host, path = rest, ""
        if not host or "." not in host:
            return False, "host_invalid"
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
        return True, None
    return False, "disallowed_or_missing_scheme"


def _normalize_iri_parts(raw: str, *, strip_trailing: bool) -> str:
    """Expand CURIE prefix and lowercase scheme+host while preserving path/fragment case."""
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
    if strip_trailing:
        s = s.rstrip("/# ")
    return s


def normalize_iri_or_term(raw: str) -> str:
    """Normalize IRIs/CURIEs (e.g., ``schema:Person`` == ``https://schema.org/Person``).

    Preserves path/fragment case so ``/PERSON`` does not silently collide with ``/Person``,
    while lowercasing scheme+host and stripping trailing ``/``/``#`` for benign spellings.
    """
    return _normalize_iri_parts(raw, strip_trailing=True)


def _normalize_source_iri_strict(raw: str) -> str:
    """Strict normalization for ``source_iri``: expands CURIE and lowercases scheme+host, keeps trailing slash and path case."""
    return _normalize_iri_parts(raw, strip_trailing=False)


def _rationale_mentions_token(rationale: str, token: str) -> bool:
    pat = _VOCAB_ID_TOKEN_RE_TEMPLATE.format(tok=re.escape(token.lower()))
    return bool(re.search(pat, rationale.lower()))


def compute_definition_digest(text: str) -> str:
    return f"sha256:{_sha256_hex(semantic_text_key(text))}"


def parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_text(val, field, max_len=64)
    if not _ISO_UTC_RE.match(s):
        raise ReuseAuditFailure("timestamp_error", f"{field} must be ISO-8601 UTC ending in 'Z'")
    try:
        return datetime.fromisoformat(s[:-1] + "+00:00").astimezone(timezone.utc)
    except ValueError as exc:
        raise ReuseAuditFailure("timestamp_error", f"{field} invalid timestamp: {exc}") from exc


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
        raise ReuseAuditFailure("type_error", f"{seal_key} must be a strict str")
    return False, raw_seal != compute_fn(obj)


def _validate_policy_dict(pol: Mapping[str, Any], label: str) -> dict[str, Any]:
    _reject_unknown_keys(pol, _ALLOWED_POLICY_KEYS, label)
    if "schema" in pol and pol["schema"] != POLICY_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"{label}.schema must be {POLICY_SCHEMA!r}")

    # Mandatory security/honesty flags: cannot be null or weakened.
    for req_true in (
        "require_version_for_borrowed",
        "require_overlap_reconciliation",
        "require_specialist_insufficiency",
        "block_silent_drift",
    ):
        val = pol.get(req_true)
        if val is None:
            raise ReuseAuditFailure("policy_error", f"{label}.{req_true} must be declared true (cannot be null)")
        if not _require_strict_bool(val, f"{label}.{req_true}"):
            raise ReuseAuditFailure("policy_error", f"{label}.{req_true} cannot be false")

    for req_false in (
        "allow_label_merge",
        "allow_rules_only_ontology",
        "allow_preference_specialist_reach",
    ):
        val = pol.get(req_false, False)
        if val is None:
            raise ReuseAuditFailure("policy_error", f"{label}.{req_false} cannot be null")
        if _require_strict_bool(val, f"{label}.{req_false}"):
            raise ReuseAuditFailure("policy_error", f"{label}.{req_false} cannot be true")

    for floor_key in ("min_overlap_checks", "min_drift_checks"):
        if floor_key in pol and pol[floor_key] is None:
            raise ReuseAuditFailure("policy_error", f"{label}.{floor_key} cannot be null")
        if floor_key in pol:
            _require_strict_int(pol[floor_key], f"{label}.{floor_key}", lo=1, hi=_MAX_COUNT_CEILING)
    min_overlap = _require_strict_int(pol.get("min_overlap_checks", 1), f"{label}.min_overlap_checks", lo=1, hi=_MAX_COUNT_CEILING)
    min_drift = _require_strict_int(pol.get("min_drift_checks", 1), f"{label}.min_drift_checks", lo=1, hi=_MAX_COUNT_CEILING)

    bound_keys = (
        "max_model_terms",
        "max_vocabularies",
        "max_borrowed_terms",
        "max_coined_terms",
        "max_overlaps",
        "max_specialist_reaches",
        "max_semantic_drifts",
    )
    resolved_bounds: dict[str, int] = {}
    for bk in bound_keys:
        if bk in pol and pol[bk] is None:
            raise ReuseAuditFailure("policy_error", f"{label}.{bk} cannot be null")
        resolved_bounds[bk] = _require_strict_int(pol.get(bk, DEFAULT_POLICY[bk]), f"{label}.{bk}", lo=1, hi=_MAX_COUNT_CEILING)

    if "max_age_seconds" in pol and pol["max_age_seconds"] is None:
        raise ReuseAuditFailure("policy_error", f"{label}.max_age_seconds cannot be null")
    max_age = _require_strict_int(
        pol.get("max_age_seconds", DEFAULT_POLICY["max_age_seconds"]),
        f"{label}.max_age_seconds",
        lo=_MIN_AGE_SECONDS_FLOOR,
        hi=_MAX_AGE_SECONDS_CEILING,
    )

    return {
        "schema": POLICY_SCHEMA,
        "require_version_for_borrowed": True,
        "require_overlap_reconciliation": True,
        "require_specialist_insufficiency": True,
        "block_silent_drift": True,
        "allow_label_merge": False,
        "allow_rules_only_ontology": False,
        "allow_preference_specialist_reach": False,
        "min_overlap_checks": min_overlap,
        "min_drift_checks": min_drift,
        **resolved_bounds,
        "max_age_seconds": max_age,
    }


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], bool]:
    """Validate reuse audit policy strictly. ``None`` resolves to bounded ``DEFAULT_POLICY``."""
    if policy is None:
        return dict(DEFAULT_POLICY), True
    return _validate_policy_dict(_require_mapping(policy, "policy"), "policy"), False


# ---------------------------------------------------------------------------
# Seal functions (unkeyed SHA-256 tamper-evidence, claims not attestation)
# ---------------------------------------------------------------------------


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return _seal("raupl", policy)


def compute_inventory_seal(record: Mapping[str, Any]) -> str:
    return _seal("rauin", _strip_key(record, "inventory_seal"))


def compute_vocabulary_seal(record: Mapping[str, Any]) -> str:
    return _seal("rauvb", _strip_key(record, "vocabulary_seal"))


def compute_model_term_seal(record: Mapping[str, Any]) -> str:
    return _seal("raumt", _strip_key(record, "model_term_seal"))


def compute_borrowed_term_seal(record: Mapping[str, Any]) -> str:
    return _seal("raubt", _strip_key(record, "borrowed_seal"))


def compute_coined_term_seal(record: Mapping[str, Any]) -> str:
    return _seal("rauct", _strip_key(record, "coined_seal"))


def compute_overlap_seal(record: Mapping[str, Any]) -> str:
    return _seal("rauov", _strip_key(record, "overlap_seal"))


def compute_specialist_reach_seal(record: Mapping[str, Any]) -> str:
    return _seal("rausr", _strip_key(record, "specialist_reach_seal"))


def compute_semantic_drift_seal(record: Mapping[str, Any]) -> str:
    return _seal("rausd", _strip_key(record, "drift_seal"))


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    return _seal("raurp", _strip_key(report, "evaluation_seal"))


# ---------------------------------------------------------------------------
# Deterministic sealed record builders
# ---------------------------------------------------------------------------


def _normalize_term_def(raw: Mapping[str, Any], field: str) -> dict[str, Any]:
    m = _require_mapping(raw, field)
    _reject_unknown_keys(m, _ALLOWED_TERM_DEF_KEYS, field)
    return {
        "iri": _require_text(m.get("iri"), f"{field}.iri", max_len=256),
        "label": _require_text(m.get("label"), f"{field}.label", max_len=256),
        "definition": _require_text(m.get("definition"), f"{field}.definition", max_len=2048),
        "properties": sorted(set(_require_str_list(m.get("properties", []), f"{field}.properties", max_items=128))),
        "relations": sorted(set(_require_str_list(m.get("relations", []), f"{field}.relations", max_items=128))),
        "constraints": sorted(set(_require_str_list(m.get("constraints", []), f"{field}.constraints", max_items=128))),
        "broader_of": sorted(set(_require_str_list(m.get("broader_of", []), f"{field}.broader_of", max_items=128))),
        "narrower_of": sorted(set(_require_str_list(m.get("narrower_of", []), f"{field}.narrower_of", max_items=128))),
    }


def build_inventory_record(
    *,
    inventory_id: str,
    run_id: str,
    recorded_at_utc: str,
    expected_model_term_ids: Sequence[str],
    expected_vocabulary_ids: Sequence[str],
    expected_borrowed_term_ids: Sequence[str],
    expected_coined_term_ids: Sequence[str],
    expected_overlap_ids: Sequence[str],
    expected_specialist_reach_ids: Sequence[str],
    expected_semantic_drift_ids: Sequence[str],
    expected_coined_model_term_ids: Sequence[str] = (),
    declared_model_term_count: int | None = None,
    declared_vocabulary_count: int | None = None,
    declared_borrowed_count: int | None = None,
    declared_coined_count: int | None = None,
    declared_overlap_count: int | None = None,
    declared_specialist_reach_count: int | None = None,
    declared_semantic_drift_count: int | None = None,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    mt_ids = sorted(set(_require_clean_id_list(list(expected_model_term_ids), "expected_model_term_ids")))
    vb_ids = sorted(set(_require_clean_id_list(list(expected_vocabulary_ids), "expected_vocabulary_ids")))
    br_ids = sorted(set(_require_clean_id_list(list(expected_borrowed_term_ids), "expected_borrowed_term_ids")))
    cn_ids = sorted(set(_require_clean_id_list(list(expected_coined_term_ids), "expected_coined_term_ids")))
    ov_ids = sorted(set(_require_clean_id_list(list(expected_overlap_ids), "expected_overlap_ids")))
    sr_ids = sorted(set(_require_clean_id_list(list(expected_specialist_reach_ids), "expected_specialist_reach_ids")))
    sd_ids = sorted(set(_require_clean_id_list(list(expected_semantic_drift_ids), "expected_semantic_drift_ids")))
    cm_ids = sorted(set(_require_clean_id_list(list(expected_coined_model_term_ids), "expected_coined_model_term_ids")))
    rec = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "recorded_at_utc": recorded_at_utc,
        "expected_model_term_ids": mt_ids,
        "expected_vocabulary_ids": vb_ids,
        "expected_borrowed_term_ids": br_ids,
        "expected_coined_term_ids": cn_ids,
        "expected_overlap_ids": ov_ids,
        "expected_specialist_reach_ids": sr_ids,
        "expected_semantic_drift_ids": sd_ids,
        "expected_coined_model_term_ids": cm_ids,
        "declared_model_term_count": len(mt_ids) if declared_model_term_count is None else _require_strict_int(declared_model_term_count, "declared_model_term_count"),
        "declared_vocabulary_count": len(vb_ids) if declared_vocabulary_count is None else _require_strict_int(declared_vocabulary_count, "declared_vocabulary_count"),
        "declared_borrowed_count": len(br_ids) if declared_borrowed_count is None else _require_strict_int(declared_borrowed_count, "declared_borrowed_count"),
        "declared_coined_count": len(cn_ids) if declared_coined_count is None else _require_strict_int(declared_coined_count, "declared_coined_count"),
        "declared_overlap_count": len(ov_ids) if declared_overlap_count is None else _require_strict_int(declared_overlap_count, "declared_overlap_count"),
        "declared_specialist_reach_count": len(sr_ids) if declared_specialist_reach_count is None else _require_strict_int(declared_specialist_reach_count, "declared_specialist_reach_count"),
        "declared_semantic_drift_count": len(sd_ids) if declared_semantic_drift_count is None else _require_strict_int(declared_semantic_drift_count, "declared_semantic_drift_count"),
        "inventory_label": _require_opt_text(inventory_label, "inventory_label", max_len=128),
    }
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_vocabulary_record(
    *,
    vocabulary_id: str,
    run_id: str,
    vocabulary_name: str,
    version: str,
    tier: str = "general",
    ontology_record_kind: str = "vocabulary_data",
    term_definitions: Mapping[str, Mapping[str, Any]],
    rule_ids: Sequence[str] = (),
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    td_map = _require_mapping(term_definitions, "term_definitions")
    norm_defs = {
        _require_clean_id(tid, f"term_definitions[{tid}]"): _normalize_term_def(tdef, f"term_definitions[{tid}]")
        for tid, tdef in sorted(td_map.items())
    }
    rec = {
        "schema": VOCABULARY_SCHEMA,
        "vocabulary_id": _require_clean_id(vocabulary_id, "vocabulary_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "vocabulary_name": _require_text(vocabulary_name, "vocabulary_name", max_len=128),
        "version": _require_text(version, "version", max_len=64, allow_empty=True),
        "tier": _require_text(tier, "tier", max_len=32),
        "ontology_record_kind": _require_text(ontology_record_kind, "ontology_record_kind", max_len=32),
        "term_definitions": norm_defs,
        "rule_ids": sorted(set(_require_clean_id_list(list(rule_ids), "rule_ids"))),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["vocabulary_seal"] = compute_vocabulary_seal(rec)
    return rec


def build_model_term_record(
    *,
    model_term_id: str,
    run_id: str,
    iri: str,
    label: str,
    definition: str,
    claimed_classification: str = "borrowed",
    properties: Sequence[str] = (),
    relations: Sequence[str] = (),
    constraints: Sequence[str] = (),
    broader_of: Sequence[str] = (),
    narrower_of: Sequence[str] = (),
    merge_by_label_claimed: bool = False,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": MODEL_TERM_SCHEMA,
        "model_term_id": _require_clean_id(model_term_id, "model_term_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "iri": _require_text(iri, "iri", max_len=256),
        "label": _require_text(label, "label", max_len=256),
        "definition": _require_text(definition, "definition", max_len=2048),
        "claimed_classification": _require_text(claimed_classification, "claimed_classification", max_len=32),
        "properties": sorted(set(_require_str_list(list(properties), "properties", max_items=128))),
        "relations": sorted(set(_require_str_list(list(relations), "relations", max_items=128))),
        "constraints": sorted(set(_require_str_list(list(constraints), "constraints", max_items=128))),
        "broader_of": sorted(set(_require_str_list(list(broader_of), "broader_of", max_items=128))),
        "narrower_of": sorted(set(_require_str_list(list(narrower_of), "narrower_of", max_items=128))),
        "merge_by_label_claimed": _require_strict_bool(merge_by_label_claimed, "merge_by_label_claimed"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["model_term_seal"] = compute_model_term_seal(rec)
    return rec


def build_borrowed_term_record(
    *,
    borrow_id: str,
    run_id: str,
    model_term_id: str,
    vocabulary_id: str,
    vocabulary_version: str,
    source_term_id: str,
    source_iri: str,
    actor_role: str = "borrower",
    local_definition: str,
    local_properties: Sequence[str] = (),
    local_relations: Sequence[str] = (),
    local_constraints: Sequence[str] = (),
    local_redefined: bool = False,
    renamed_local: bool = False,
    local_term_id: str | None = None,
    rationale_text: str = "Borrower reused established term with matching definition and version.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": BORROWED_TERM_SCHEMA,
        "borrow_id": _require_clean_id(borrow_id, "borrow_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "model_term_id": _require_clean_id(model_term_id, "model_term_id"),
        "vocabulary_id": _require_clean_id(vocabulary_id, "vocabulary_id"),
        "vocabulary_version": _require_text(vocabulary_version, "vocabulary_version", max_len=64, allow_empty=True),
        "source_term_id": _require_clean_id(source_term_id, "source_term_id"),
        "source_iri": _require_text(source_iri, "source_iri", max_len=256),
        "actor_role": _require_text(actor_role, "actor_role", max_len=32),
        "local_definition": _require_text(local_definition, "local_definition", max_len=2048),
        "local_properties": sorted(set(_require_str_list(list(local_properties), "local_properties", max_items=128))),
        "local_relations": sorted(set(_require_str_list(list(local_relations), "local_relations", max_items=128))),
        "local_constraints": sorted(set(_require_str_list(list(local_constraints), "local_constraints", max_items=128))),
        "local_redefined": _require_strict_bool(local_redefined, "local_redefined"),
        "renamed_local": _require_strict_bool(renamed_local, "renamed_local"),
        "local_term_id": _require_opt_clean_id(local_term_id, "local_term_id"),
        "rationale_text": _require_text(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["borrowed_seal"] = compute_borrowed_term_seal(rec)
    return rec


def build_coined_term_record(
    *,
    coin_id: str,
    run_id: str,
    model_term_id: str,
    actor_role: str = "coiner",
    adequate_borrowed_vocabulary_id: str | None = None,
    adequate_borrowed_term_id: str | None = None,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": COINED_TERM_SCHEMA,
        "coin_id": _require_clean_id(coin_id, "coin_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "model_term_id": _require_clean_id(model_term_id, "model_term_id"),
        "actor_role": _require_text(actor_role, "actor_role", max_len=32),
        "adequate_borrowed_vocabulary_id": _require_opt_clean_id(adequate_borrowed_vocabulary_id, "adequate_borrowed_vocabulary_id"),
        "adequate_borrowed_term_id": _require_opt_clean_id(adequate_borrowed_term_id, "adequate_borrowed_term_id"),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["coined_seal"] = compute_coined_term_seal(rec)
    return rec


def build_overlap_record(
    *,
    overlap_id: str,
    run_id: str,
    kind: str,
    term_a_ref: str,
    term_b_ref: str,
    merged_by_label: bool = False,
    rationale_text: str = "Overlap conflict documented with distinct definitions preserved.",
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": OVERLAP_SCHEMA,
        "overlap_id": _require_clean_id(overlap_id, "overlap_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "kind": _require_text(kind, "kind", max_len=64),
        "term_a_ref": _require_text(term_a_ref, "term_a_ref", max_len=256),
        "term_b_ref": _require_text(term_b_ref, "term_b_ref", max_len=256),
        "merged_by_label": _require_strict_bool(merged_by_label, "merged_by_label"),
        "rationale_text": _require_text(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["overlap_seal"] = compute_overlap_seal(rec)
    return rec


def build_specialist_reach_record(
    *,
    reach_id: str,
    run_id: str,
    model_term_id: str,
    specialist_vocabulary_id: str,
    specialist_term_id: str,
    general_vocabulary_id: str,
    general_term_id: str,
    evidence_kind: str,
    missing_feature_name: str,
    preference_only: bool = False,
    insufficient_claimed: bool = True,
    rationale_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": SPECIALIST_REACH_SCHEMA,
        "reach_id": _require_clean_id(reach_id, "reach_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "model_term_id": _require_clean_id(model_term_id, "model_term_id"),
        "specialist_vocabulary_id": _require_clean_id(specialist_vocabulary_id, "specialist_vocabulary_id"),
        "specialist_term_id": _require_clean_id(specialist_term_id, "specialist_term_id"),
        "general_vocabulary_id": _require_clean_id(general_vocabulary_id, "general_vocabulary_id"),
        "general_term_id": _require_clean_id(general_term_id, "general_term_id"),
        "evidence_kind": _require_text(evidence_kind, "evidence_kind", max_len=64),
        "missing_feature_name": _require_text(missing_feature_name, "missing_feature_name", max_len=128),
        "preference_only": _require_strict_bool(preference_only, "preference_only"),
        "insufficient_claimed": _require_strict_bool(insufficient_claimed, "insufficient_claimed"),
        "rationale_text": _require_text(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["specialist_reach_seal"] = compute_specialist_reach_seal(rec)
    return rec


def build_semantic_drift_record(
    *,
    drift_id: str,
    run_id: str,
    borrow_id: str,
    model_term_id: str,
    vocabulary_id: str,
    source_term_id: str,
    local_term_id: str | None = None,
    renamed_local: bool = True,
    silent_fork_claimed: bool = False,
    rationale_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec = {
        "schema": SEMANTIC_DRIFT_SCHEMA,
        "drift_id": _require_clean_id(drift_id, "drift_id"),
        "run_id": _require_clean_id(run_id, "run_id"),
        "borrow_id": _require_clean_id(borrow_id, "borrow_id"),
        "model_term_id": _require_clean_id(model_term_id, "model_term_id"),
        "vocabulary_id": _require_clean_id(vocabulary_id, "vocabulary_id"),
        "source_term_id": _require_clean_id(source_term_id, "source_term_id"),
        "local_term_id": _require_opt_clean_id(local_term_id, "local_term_id"),
        "renamed_local": _require_strict_bool(renamed_local, "renamed_local"),
        "silent_fork_claimed": _require_strict_bool(silent_fork_claimed, "silent_fork_claimed"),
        "rationale_text": _require_text(rationale_text, "rationale_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["drift_seal"] = compute_semantic_drift_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Internal strict validators
# ---------------------------------------------------------------------------


def _validate_inventory(raw: Mapping[str, Any], label: str) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, label)
    _reject_unknown_keys(m, _ALLOWED_INVENTORY_KEYS, label)
    if m.get("schema") != INVENTORY_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"{label}.schema must be {INVENTORY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{label}.recorded_at_utc")
    rec = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(m.get("inventory_id"), f"{label}.inventory_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"{label}.run_id"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_model_term_ids": _require_clean_id_list(m.get("expected_model_term_ids", []), f"{label}.expected_model_term_ids"),
        "expected_vocabulary_ids": _require_clean_id_list(m.get("expected_vocabulary_ids", []), f"{label}.expected_vocabulary_ids"),
        "expected_borrowed_term_ids": _require_clean_id_list(m.get("expected_borrowed_term_ids", []), f"{label}.expected_borrowed_term_ids"),
        "expected_coined_term_ids": _require_clean_id_list(m.get("expected_coined_term_ids", []), f"{label}.expected_coined_term_ids"),
        "expected_overlap_ids": _require_clean_id_list(m.get("expected_overlap_ids", []), f"{label}.expected_overlap_ids"),
        "expected_specialist_reach_ids": _require_clean_id_list(m.get("expected_specialist_reach_ids", []), f"{label}.expected_specialist_reach_ids"),
        "expected_semantic_drift_ids": _require_clean_id_list(m.get("expected_semantic_drift_ids", []), f"{label}.expected_semantic_drift_ids"),
        "expected_coined_model_term_ids": _require_clean_id_list(m.get("expected_coined_model_term_ids", []), f"{label}.expected_coined_model_term_ids"),
        "declared_model_term_count": _require_strict_int(m.get("declared_model_term_count"), f"{label}.declared_model_term_count"),
        "declared_vocabulary_count": _require_strict_int(m.get("declared_vocabulary_count"), f"{label}.declared_vocabulary_count"),
        "declared_borrowed_count": _require_strict_int(m.get("declared_borrowed_count"), f"{label}.declared_borrowed_count"),
        "declared_coined_count": _require_strict_int(m.get("declared_coined_count"), f"{label}.declared_coined_count"),
        "declared_overlap_count": _require_strict_int(m.get("declared_overlap_count"), f"{label}.declared_overlap_count"),
        "declared_specialist_reach_count": _require_strict_int(m.get("declared_specialist_reach_count"), f"{label}.declared_specialist_reach_count"),
        "declared_semantic_drift_count": _require_strict_int(m.get("declared_semantic_drift_count"), f"{label}.declared_semantic_drift_count"),
        "inventory_label": _require_opt_text(m.get("inventory_label"), f"{label}.inventory_label", max_len=128),
    }
    unsealed, forged = _check_seal(m, "inventory_seal", compute_inventory_seal)
    return rec, unsealed, forged


def _validate_vocab(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"source_vocabularies[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_VOCAB_KEYS, f"source_vocabularies[{idx}]")
    if m.get("schema") != VOCABULARY_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"source_vocabularies[{idx}].schema must be {VOCABULARY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"source_vocabularies[{idx}].recorded_at_utc")
    td_raw = _require_mapping(m.get("term_definitions", {}), f"source_vocabularies[{idx}].term_definitions")
    norm_defs = {
        _require_clean_id(tid, f"source_vocabularies[{idx}].term_definitions[{tid}]"): _normalize_term_def(
            tdef, f"source_vocabularies[{idx}].term_definitions[{tid}]"
        )
        for tid, tdef in sorted(td_raw.items())
    }
    rec = {
        "schema": VOCABULARY_SCHEMA,
        "vocabulary_id": _require_clean_id(m.get("vocabulary_id"), f"source_vocabularies[{idx}].vocabulary_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"source_vocabularies[{idx}].run_id"),
        "vocabulary_name": _require_text(m.get("vocabulary_name"), f"source_vocabularies[{idx}].vocabulary_name", max_len=128),
        "version": _require_text(m.get("version"), f"source_vocabularies[{idx}].version", max_len=64, allow_empty=True),
        "tier": _require_text(m.get("tier"), f"source_vocabularies[{idx}].tier", max_len=32),
        "ontology_record_kind": _require_text(m.get("ontology_record_kind", "vocabulary_data"), f"source_vocabularies[{idx}].ontology_record_kind", max_len=32),
        "term_definitions": norm_defs,
        "rule_ids": sorted(set(_require_clean_id_list(m.get("rule_ids", []), f"source_vocabularies[{idx}].rule_ids"))),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"source_vocabularies[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "vocabulary_seal", compute_vocabulary_seal)
    return rec, unsealed, forged


def _validate_model_term(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"model_terms[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_MODEL_TERM_KEYS, f"model_terms[{idx}]")
    if m.get("schema") != MODEL_TERM_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"model_terms[{idx}].schema must be {MODEL_TERM_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"model_terms[{idx}].recorded_at_utc")
    rec = {
        "schema": MODEL_TERM_SCHEMA,
        "model_term_id": _require_clean_id(m.get("model_term_id"), f"model_terms[{idx}].model_term_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"model_terms[{idx}].run_id"),
        "iri": _require_text(m.get("iri"), f"model_terms[{idx}].iri", max_len=256),
        "label": _require_text(m.get("label"), f"model_terms[{idx}].label", max_len=256),
        "definition": _require_text(m.get("definition"), f"model_terms[{idx}].definition", max_len=2048),
        "claimed_classification": _require_text(m.get("claimed_classification", "unknown"), f"model_terms[{idx}].claimed_classification", max_len=32),
        "properties": sorted(set(_require_str_list(m.get("properties", []), f"model_terms[{idx}].properties", max_items=128))),
        "relations": sorted(set(_require_str_list(m.get("relations", []), f"model_terms[{idx}].relations", max_items=128))),
        "constraints": sorted(set(_require_str_list(m.get("constraints", []), f"model_terms[{idx}].constraints", max_items=128))),
        "broader_of": sorted(set(_require_str_list(m.get("broader_of", []), f"model_terms[{idx}].broader_of", max_items=128))),
        "narrower_of": sorted(set(_require_str_list(list(m.get("narrower_of", [])), f"model_terms[{idx}].narrower_of", max_items=128))),
        "merge_by_label_claimed": _require_strict_bool(m.get("merge_by_label_claimed", False), f"model_terms[{idx}].merge_by_label_claimed"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"model_terms[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "model_term_seal", compute_model_term_seal)
    return rec, unsealed, forged


def _validate_borrowed(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"borrowed_terms[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_BORROWED_KEYS, f"borrowed_terms[{idx}]")
    if m.get("schema") != BORROWED_TERM_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"borrowed_terms[{idx}].schema must be {BORROWED_TERM_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"borrowed_terms[{idx}].recorded_at_utc")
    rec = {
        "schema": BORROWED_TERM_SCHEMA,
        "borrow_id": _require_clean_id(m.get("borrow_id"), f"borrowed_terms[{idx}].borrow_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"borrowed_terms[{idx}].run_id"),
        "model_term_id": _require_clean_id(m.get("model_term_id"), f"borrowed_terms[{idx}].model_term_id"),
        "vocabulary_id": _require_clean_id(m.get("vocabulary_id"), f"borrowed_terms[{idx}].vocabulary_id"),
        "vocabulary_version": _require_text(m.get("vocabulary_version"), f"borrowed_terms[{idx}].vocabulary_version", max_len=64, allow_empty=True),
        "source_term_id": _require_clean_id(m.get("source_term_id"), f"borrowed_terms[{idx}].source_term_id"),
        "source_iri": _require_text(m.get("source_iri"), f"borrowed_terms[{idx}].source_iri", max_len=256),
        "actor_role": _require_text(m.get("actor_role", "borrower"), f"borrowed_terms[{idx}].actor_role", max_len=32),
        "local_definition": _require_text(m.get("local_definition"), f"borrowed_terms[{idx}].local_definition", max_len=2048),
        "local_properties": sorted(set(_require_str_list(m.get("local_properties", []), f"borrowed_terms[{idx}].local_properties", max_items=128))),
        "local_relations": sorted(set(_require_str_list(m.get("local_relations", []), f"borrowed_terms[{idx}].local_relations", max_items=128))),
        "local_constraints": sorted(set(_require_str_list(m.get("local_constraints", []), f"borrowed_terms[{idx}].local_constraints", max_items=128))),
        "local_redefined": _require_strict_bool(m.get("local_redefined", False), f"borrowed_terms[{idx}].local_redefined"),
        "renamed_local": _require_strict_bool(m.get("renamed_local", False), f"borrowed_terms[{idx}].renamed_local"),
        "local_term_id": _require_opt_clean_id(m.get("local_term_id"), f"borrowed_terms[{idx}].local_term_id"),
        "rationale_text": _require_text(m.get("rationale_text", "Borrower reused established term with matching definition and version."), f"borrowed_terms[{idx}].rationale_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"borrowed_terms[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "borrowed_seal", compute_borrowed_term_seal)
    return rec, unsealed, forged


def _validate_coined(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"coined_terms[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_COINED_KEYS, f"coined_terms[{idx}]")
    if m.get("schema") != COINED_TERM_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"coined_terms[{idx}].schema must be {COINED_TERM_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"coined_terms[{idx}].recorded_at_utc")
    rec = {
        "schema": COINED_TERM_SCHEMA,
        "coin_id": _require_clean_id(m.get("coin_id"), f"coined_terms[{idx}].coin_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"coined_terms[{idx}].run_id"),
        "model_term_id": _require_clean_id(m.get("model_term_id"), f"coined_terms[{idx}].model_term_id"),
        "actor_role": _require_text(m.get("actor_role", "coiner"), f"coined_terms[{idx}].actor_role", max_len=32),
        "adequate_borrowed_vocabulary_id": _require_opt_clean_id(m.get("adequate_borrowed_vocabulary_id"), f"coined_terms[{idx}].adequate_borrowed_vocabulary_id"),
        "adequate_borrowed_term_id": _require_opt_clean_id(m.get("adequate_borrowed_term_id"), f"coined_terms[{idx}].adequate_borrowed_term_id"),
        "reason_text": _require_text(m.get("reason_text"), f"coined_terms[{idx}].reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"coined_terms[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "coined_seal", compute_coined_term_seal)
    return rec, unsealed, forged


def _validate_overlap(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"overlap_conflicts[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_OVERLAP_KEYS, f"overlap_conflicts[{idx}]")
    if m.get("schema") != OVERLAP_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"overlap_conflicts[{idx}].schema must be {OVERLAP_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"overlap_conflicts[{idx}].recorded_at_utc")
    rec = {
        "schema": OVERLAP_SCHEMA,
        "overlap_id": _require_clean_id(m.get("overlap_id"), f"overlap_conflicts[{idx}].overlap_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"overlap_conflicts[{idx}].run_id"),
        "kind": _require_text(m.get("kind"), f"overlap_conflicts[{idx}].kind", max_len=64),
        "term_a_ref": _require_text(m.get("term_a_ref"), f"overlap_conflicts[{idx}].term_a_ref", max_len=256),
        "term_b_ref": _require_text(m.get("term_b_ref"), f"overlap_conflicts[{idx}].term_b_ref", max_len=256),
        "merged_by_label": _require_strict_bool(m.get("merged_by_label", False), f"overlap_conflicts[{idx}].merged_by_label"),
        "rationale_text": _require_text(m.get("rationale_text", "Overlap conflict documented with distinct definitions preserved."), f"overlap_conflicts[{idx}].rationale_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"overlap_conflicts[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "overlap_seal", compute_overlap_seal)
    return rec, unsealed, forged


def _validate_specialist_reach(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"specialist_reaches[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_SPECIALIST_REACH_KEYS, f"specialist_reaches[{idx}]")
    if m.get("schema") != SPECIALIST_REACH_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"specialist_reaches[{idx}].schema must be {SPECIALIST_REACH_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"specialist_reaches[{idx}].recorded_at_utc")
    rec = {
        "schema": SPECIALIST_REACH_SCHEMA,
        "reach_id": _require_clean_id(m.get("reach_id"), f"specialist_reaches[{idx}].reach_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"specialist_reaches[{idx}].run_id"),
        "model_term_id": _require_clean_id(m.get("model_term_id"), f"specialist_reaches[{idx}].model_term_id"),
        "specialist_vocabulary_id": _require_clean_id(m.get("specialist_vocabulary_id"), f"specialist_reaches[{idx}].specialist_vocabulary_id"),
        "specialist_term_id": _require_clean_id(m.get("specialist_term_id"), f"specialist_reaches[{idx}].specialist_term_id"),
        "general_vocabulary_id": _require_clean_id(m.get("general_vocabulary_id"), f"specialist_reaches[{idx}].general_vocabulary_id"),
        "general_term_id": _require_clean_id(m.get("general_term_id"), f"specialist_reaches[{idx}].general_term_id"),
        "evidence_kind": _require_text(m.get("evidence_kind"), f"specialist_reaches[{idx}].evidence_kind", max_len=64),
        "missing_feature_name": _require_text(m.get("missing_feature_name"), f"specialist_reaches[{idx}].missing_feature_name", max_len=128),
        "preference_only": _require_strict_bool(m.get("preference_only", False), f"specialist_reaches[{idx}].preference_only"),
        "insufficient_claimed": _require_strict_bool(m.get("insufficient_claimed", True), f"specialist_reaches[{idx}].insufficient_claimed"),
        "rationale_text": _require_text(m.get("rationale_text"), f"specialist_reaches[{idx}].rationale_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"specialist_reaches[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "specialist_reach_seal", compute_specialist_reach_seal)
    return rec, unsealed, forged


def _validate_drift(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, f"semantic_drifts[{idx}]")
    _reject_unknown_keys(m, _ALLOWED_DRIFT_KEYS, f"semantic_drifts[{idx}]")
    if m.get("schema") != SEMANTIC_DRIFT_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"semantic_drifts[{idx}].schema must be {SEMANTIC_DRIFT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"semantic_drifts[{idx}].recorded_at_utc")
    rec = {
        "schema": SEMANTIC_DRIFT_SCHEMA,
        "drift_id": _require_clean_id(m.get("drift_id"), f"semantic_drifts[{idx}].drift_id"),
        "run_id": _require_clean_id(m.get("run_id"), f"semantic_drifts[{idx}].run_id"),
        "borrow_id": _require_clean_id(m.get("borrow_id"), f"semantic_drifts[{idx}].borrow_id"),
        "model_term_id": _require_clean_id(m.get("model_term_id"), f"semantic_drifts[{idx}].model_term_id"),
        "vocabulary_id": _require_clean_id(m.get("vocabulary_id"), f"semantic_drifts[{idx}].vocabulary_id"),
        "source_term_id": _require_clean_id(m.get("source_term_id"), f"semantic_drifts[{idx}].source_term_id"),
        "local_term_id": _require_opt_clean_id(m.get("local_term_id"), f"semantic_drifts[{idx}].local_term_id"),
        "renamed_local": _require_strict_bool(m.get("renamed_local", True), f"semantic_drifts[{idx}].renamed_local"),
        "silent_fork_claimed": _require_strict_bool(m.get("silent_fork_claimed", False), f"semantic_drifts[{idx}].silent_fork_claimed"),
        "rationale_text": _require_text(m.get("rationale_text"), f"semantic_drifts[{idx}].rationale_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"semantic_drifts[{idx}].expected_present"),
    }
    unsealed, forged = _check_seal(m, "drift_seal", compute_semantic_drift_seal)
    return rec, unsealed, forged


# ---------------------------------------------------------------------------
# Overlap derivation helper
# ---------------------------------------------------------------------------


def _derive_overlaps(
    vocab_map: Mapping[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """Derive overlap/conflict tuples across all declared source vocabulary terms."""
    entries: list[dict[str, Any]] = []
    for vid in sorted(vocab_map):
        vb = vocab_map[vid]
        for tid in sorted(vb["term_definitions"]):
            tdef = vb["term_definitions"][tid]
            entries.append(
                {
                    "ref": f"{vid}:{tid}",
                    "vid": vid,
                    "tid": tid,
                    "iri": normalize_iri_or_term(tdef["iri"]),
                    "label_key": semantic_text_key(tdef["label"]),
                    "def_key": semantic_text_key(tdef["definition"]),
                    "broader_of": {normalize_iri_or_term(x) for x in tdef["broader_of"]},
                    "narrower_of": {normalize_iri_or_term(x) for x in tdef["narrower_of"]},
                }
            )
    found: set[tuple[str, str, str]] = set()
    n = len(entries)
    for i in range(n):
        a = entries[i]
        for j in range(i + 1, n):
            b = entries[j]
            ref_a, ref_b = sorted((a["ref"], b["ref"]))
            # Same label, different definition (never merged by label).
            if a["label_key"] and a["label_key"] == b["label_key"] and a["def_key"] != b["def_key"]:
                found.add(("same_label_different_definition", ref_a, ref_b))
            # Same definition, different label.
            if a["def_key"] and a["def_key"] == b["def_key"] and a["label_key"] != b["label_key"]:
                found.add(("same_definition_different_label", ref_a, ref_b))
            # Broader / narrower mismatch between pair.
            a_ids = {a["iri"], normalize_iri_or_term(a["ref"]), normalize_iri_or_term(a["tid"])}
            b_ids = {b["iri"], normalize_iri_or_term(b["ref"]), normalize_iri_or_term(b["tid"])}
            a_broader_b = bool(a["broader_of"] & b_ids)
            b_broader_a = bool(b["broader_of"] & a_ids)
            a_narrower_b = bool(a["narrower_of"] & b_ids)
            b_narrower_a = bool(b["narrower_of"] & a_ids)
            if (a_broader_b and b_broader_a) or (a_narrower_b and b_narrower_a):
                found.add(("broader_narrower_mismatch", ref_a, ref_b))
            elif (a_broader_b and a_narrower_b) or (b_broader_a and b_narrower_a):
                found.add(("broader_narrower_mismatch", ref_a, ref_b))
    return [
        {"kind": k, "term_a_ref": ra, "term_b_ref": rb}
        for k, ra, rb in sorted(found)
    ]


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_reuse_audit(
    *,
    run_id: str | None = None,
    as_of_utc: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    source_vocabularies: Sequence[Mapping[str, Any]] | None = None,
    model_terms: Sequence[Mapping[str, Any]] | None = None,
    borrowed_terms: Sequence[Mapping[str, Any]] | None = None,
    coined_terms: Sequence[Mapping[str, Any]] | None = None,
    overlap_conflicts: Sequence[Mapping[str, Any]] | None = None,
    specialist_reaches: Sequence[Mapping[str, Any]] | None = None,
    semantic_drifts: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    no_conflicts_claimed: bool = False,
) -> dict[str, Any]:
    """Evaluate Onto #2 pick-and-roll reuse audit strictly from offline records."""
    eff_policy, policy_defaulted = validate_policy(policy)
    if reference_policy is not None:
        ref_pol = _validate_policy_dict(_require_mapping(reference_policy, "reference_policy"), "reference_policy")
        # Weakest caller policy cannot loosen reference_policy bounds/floors.
        if eff_policy["min_overlap_checks"] < ref_pol["min_overlap_checks"]:
            raise ReuseAuditFailure("policy_error", "policy.min_overlap_checks weaker than reference_policy")
        if eff_policy["min_drift_checks"] < ref_pol["min_drift_checks"]:
            raise ReuseAuditFailure("policy_error", "policy.min_drift_checks weaker than reference_policy")
        if eff_policy["max_age_seconds"] > ref_pol["max_age_seconds"]:
            raise ReuseAuditFailure("policy_error", "policy.max_age_seconds weaker than reference_policy")

    eff_rid = _require_opt_clean_id(run_id, "run_id")
    eff_as_of_str = _require_opt_text(as_of_utc, "as_of_utc", max_len=64)
    as_of_dt = parse_iso_utc(eff_as_of_str, "as_of_utc") if eff_as_of_str is not None else None
    eff_no_conflicts = _require_strict_bool(no_conflicts_claimed, "no_conflicts_claimed")

    reasons: list[str] = []
    refusals: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []
    redacted_fields: list[str] = []
    secret_hits: set[str] = set()
    missing_gate_count = 0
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

    # 1. Inventories (declared + optional reference).
    inv_rec: dict[str, Any] | None = None
    ref_inv_rec: dict[str, Any] | None = None
    if inventory is None:
        missing_gate_count += 1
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
            if set(ref_inv_rec["expected_model_term_ids"]) - set(inv_rec["expected_model_term_ids"]):
                refusals.append("inventory_weakened_dropped_terms_refused")
                contradictions.append("weakened_model_terms_vs_reference")
            if set(ref_inv_rec["expected_vocabulary_ids"]) - set(inv_rec["expected_vocabulary_ids"]):
                refusals.append("inventory_weakened_dropped_vocabs_refused")
                contradictions.append("weakened_vocabularies_vs_reference")
            if set(ref_inv_rec["expected_overlap_ids"]) - set(inv_rec["expected_overlap_ids"]):
                refusals.append("inventory_weakened_dropped_overlaps_refused")
                contradictions.append("weakened_overlaps_vs_reference")
            if set(ref_inv_rec["expected_semantic_drift_ids"]) - set(inv_rec["expected_semantic_drift_ids"]):
                refusals.append("inventory_weakened_dropped_drifts_refused")
                contradictions.append("weakened_drifts_vs_reference")
            if set(ref_inv_rec["expected_coined_model_term_ids"]) - set(inv_rec["expected_coined_model_term_ids"]):
                refusals.append("inventory_weakened_coined_reclassified_refused")
                contradictions.append("weakened_coined_terms_vs_reference")

    exp_mt = set(inv_rec["expected_model_term_ids"]) if inv_rec else set()
    exp_vb = set(inv_rec["expected_vocabulary_ids"]) if inv_rec else set()
    exp_br = set(inv_rec["expected_borrowed_term_ids"]) if inv_rec else set()
    exp_cn = set(inv_rec["expected_coined_term_ids"]) if inv_rec else set()
    exp_ov = set(inv_rec["expected_overlap_ids"]) if inv_rec else set()
    exp_sr = set(inv_rec["expected_specialist_reach_ids"]) if inv_rec else set()
    exp_sd = set(inv_rec["expected_semantic_drift_ids"]) if inv_rec else set()

    # Label-only inventory check (declared ids empty while inventory_label looks favourable).
    if inv_rec is not None and not exp_mt and _is_favourable_label(inv_rec["inventory_label"]):
        reasons.append("label_only_inventory_unverified")

    # 2. Source vocabularies.
    raw_vocabs = [] if source_vocabularies is None else list(source_vocabularies)
    if source_vocabularies is None:
        missing_gate_count += 1
        reasons.append("missing_source_vocabularies")
    elif len(raw_vocabs) > eff_policy["max_vocabularies"]:
        raise ReuseAuditFailure("bound_error", f"source_vocabularies exceeds max_vocabularies={eff_policy['max_vocabularies']}")

    vocab_map: dict[str, dict[str, Any]] = {}
    vocab_audits: list[dict[str, Any]] = []
    for vb, vb_unsealed, vb_forged in sorted(
        (_validate_vocab(v, i) for i, v in enumerate(raw_vocabs)),
        key=lambda t: t[0]["vocabulary_id"],
    ):
        vid = vb["vocabulary_id"]
        v_status = "valid"
        if vb_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_vocabulary_record")
        if vb_forged:
            refusals.append("forged_vocabulary_seal_refused")
            contradictions.append(f"forged_vocabulary_seal:{vid}")
            v_status = "blocked_forged"
        if eff_rid is not None and vb["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_vocabulary:{vid}")
            v_status = "blocked_cross_run"
        _check_freshness(vb["recorded_at_utc"], f"vocabulary.{vid}.recorded_at_utc")
        _scan_text(vb["vocabulary_name"], f"vocab_name:{vid}")
        if vid in vocab_map:
            duplicate_count += 1
            refusals.append("duplicate_vocabulary_refused")
            contradictions.append(f"duplicate_vocabulary:{vid}")
            continue
        if _norm_key(vb["tier"]) not in VOCABULARY_TIERS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_vocabulary_tier_refused")
            contradictions.append(f"invalid_vocab_tier:{vid}")
            v_status = "blocked_invalid_tier"
        if _norm_key(vb["ontology_record_kind"]) not in ONTOLOGY_RECORD_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_ontology_kind_refused")
            contradictions.append(f"invalid_ontology_kind:{vid}")
            v_status = "blocked_invalid_kind"
        if _norm_key(vb["ontology_record_kind"]) == "rules_only" or (not vb["term_definitions"] and vb["rule_ids"]):
            refusals.append("rules_only_ontology_malformed_refused")
            contradictions.append(f"rules_only_vocabulary:{vid}")
            v_status = "blocked_rules_only"
        if not vb["version"].strip() or _is_degenerate_value(vb["version"]):
            refusals.append("missing_vocabulary_version_refused")
            contradictions.append(f"missing_vocab_version:{vid}")
            v_status = "blocked_missing_version"
        for tid, tdef in vb["term_definitions"].items():
            _scan_text(tdef["label"], f"vocab_term_label:{vid}:{tid}")
            _scan_text(tdef["definition"], f"vocab_term_def:{vid}:{tid}")
            if _is_degenerate_value(tdef["label"]) or _is_degenerate_value(tdef["definition"]):
                refusals.append("degenerate_term_definition_refused")
                contradictions.append(f"degenerate_vocab_term:{vid}:{tid}")
                v_status = "blocked_degenerate_def"
            iri_ok, iri_err = _validate_iri(tdef["iri"])
            if not iri_ok:
                refusals.append("invalid_or_evil_iri_refused")
                contradictions.append(f"invalid_vocab_term_iri:{vid}:{tid}:{iri_err}")
                v_status = "blocked_invalid_iri"
            if _looks_like_iri_or_curie(tdef["label"]):
                refusals.append("label_iri_swap_refused")
                contradictions.append(f"vocab_term_label_is_iri:{vid}:{tid}")
                v_status = "blocked_label_iri_swap"
        if not vb["expected_present"] or (exp_vb and vid not in exp_vb):
            ghost_count += 1
            reasons.append("ghost_vocabulary_unresolved")
            caveats.append(f"ghost_vocab:{vid}")
        vocab_map[vid] = vb
        vocab_audits.append(
            {
                "vocabulary_id": vid,
                "version": vb["version"],
                "tier": _norm_key(vb["tier"]),
                "term_count": len(vb["term_definitions"]),
                "rule_count": len(vb["rule_ids"]),
                "status": v_status,
                "absence_claimable": False,
            }
        )

    if exp_vb and set(vocab_map.keys()) != exp_vb:
        reasons.append("vocabulary_inventory_mismatch")
        if (exp_vb - set(vocab_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_vocabularies")

    # Detect specialist vocabularies relabelled tier: general (shape + marker contradiction).
    general_term_features: list[tuple[str, str, frozenset[str], frozenset[str], frozenset[str]]] = []
    for vid in sorted(vocab_map):
        vb = vocab_map[vid]
        if _norm_key(vb["tier"]) != "general":
            continue
        is_rules_only_vb = _norm_key(vb["ontology_record_kind"]) == "rules_only" or (not vb["term_definitions"] and vb["rule_ids"])
        if not is_rules_only_vb:
            has_spec_marker = bool(
                _SPECIALIST_MARKER_RE.search(vid)
                or _SPECIALIST_MARKER_RE.search(vb["vocabulary_name"])
                or any(
                    _SPECIALIST_MARKER_RE.search(tid) or _SPECIALIST_MARKER_RE.search(tdef["iri"])
                    for tid, tdef in vb["term_definitions"].items()
                )
            )
            if has_spec_marker:
                refusals.append("vocabulary_tier_label_contradiction_refused")
                contradictions.append(f"specialist_vocab_relabelled_general:{vid}")
                for va in vocab_audits:
                    if va["vocabulary_id"] == vid and va["status"] == "valid":
                        va["status"] = "blocked_tier_contradiction"
        for tid, tdef in sorted(vb["term_definitions"].items()):
            general_term_features.append(
                (
                    vid,
                    tid,
                    _norm_feature_set(tdef["properties"]),
                    _norm_feature_set(tdef["relations"]),
                    _norm_feature_set(tdef["constraints"]),
                )
            )
    for vid_a, tid_a, pa, ra, ca in general_term_features:
        for vid_b, tid_b, pb, rb, cb in general_term_features:
            if vid_a == vid_b:
                continue
            shared_p = len(pa & pb)
            strictly_richer = (
                shared_p >= 2
                and pb.issubset(pa)
                and rb.issubset(ra)
                and (pa > pb or ra > rb or ca > cb)
                and bool(pb)
            )
            if strictly_richer:
                refusals.append("vocabulary_tier_label_contradiction_refused")
                contradictions.append(f"specialist_superset_relabelled_general:{vid_a}:{tid_a}:{vid_b}:{tid_b}")
                for va in vocab_audits:
                    if va["vocabulary_id"] == vid_a and va["status"] == "valid":
                        va["status"] = "blocked_tier_contradiction"

    # 3. Model terms.
    raw_mt = [] if model_terms is None else list(model_terms)
    if model_terms is None:
        missing_gate_count += 1
        reasons.append("missing_model_terms")
    elif len(raw_mt) > eff_policy["max_model_terms"]:
        raise ReuseAuditFailure("bound_error", f"model_terms exceeds max_model_terms={eff_policy['max_model_terms']}")

    mt_map: dict[str, dict[str, Any]] = {}
    mt_iri_seen: dict[str, str] = {}
    for mt, mt_unsealed, mt_forged in sorted(
        (_validate_model_term(t, i) for i, t in enumerate(raw_mt)),
        key=lambda t: t[0]["model_term_id"],
    ):
        mtid = mt["model_term_id"]
        if mt_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_model_term_record")
        if mt_forged:
            refusals.append("forged_model_term_seal_refused")
            contradictions.append(f"forged_model_term_seal:{mtid}")
        if eff_rid is not None and mt["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_model_term:{mtid}")
        _check_freshness(mt["recorded_at_utc"], f"model_term.{mtid}.recorded_at_utc")
        _scan_text(mt["label"], f"model_term_label:{mtid}")
        _scan_text(mt["definition"], f"model_term_def:{mtid}")
        if mtid in mt_map:
            duplicate_count += 1
            refusals.append("duplicate_model_term_refused")
            contradictions.append(f"duplicate_model_term:{mtid}")
            continue
        iri_k = normalize_iri_or_term(mt["iri"])
        if iri_k in mt_iri_seen:
            duplicate_count += 1
            refusals.append("duplicate_model_term_refused")
            contradictions.append(f"duplicate_model_term_iri:{mtid}:{mt_iri_seen[iri_k]}")
            continue
        mt_iri_seen[iri_k] = mtid
        if _norm_key(mt["claimed_classification"]) not in CLASSIFICATIONS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_classification_refused")
            contradictions.append(f"invalid_classification:{mtid}")
        if mt["merge_by_label_claimed"]:
            refusals.append("label_merge_refused")
            contradictions.append(f"label_merge_claimed:{mtid}")
        if _is_degenerate_value(mt["label"]) or _is_degenerate_value(mt["definition"]):
            refusals.append("degenerate_model_term_refused")
            contradictions.append(f"degenerate_model_term:{mtid}")
        mt_iri_ok, mt_iri_err = _validate_iri(mt["iri"])
        if not mt_iri_ok:
            refusals.append("invalid_or_evil_iri_refused")
            contradictions.append(f"invalid_model_term_iri:{mtid}:{mt_iri_err}")
        if _looks_like_iri_or_curie(mt["label"]):
            refusals.append("label_iri_swap_refused")
            contradictions.append(f"model_term_label_is_iri:{mtid}")
        if not mt["expected_present"] or (exp_mt and mtid not in exp_mt):
            ghost_count += 1
            reasons.append("ghost_model_term_unresolved")
            caveats.append(f"ghost_model_term:{mtid}")
        mt_map[mtid] = mt

    if exp_mt and set(mt_map.keys()) != exp_mt:
        reasons.append("model_term_inventory_mismatch")
        if (exp_mt - set(mt_map.keys())) and is_whole_claim:
            refusals.append("subset_presented_whole_refused")
            contradictions.append("whole_scope_missing_model_terms")

    # 4. Borrowed terms.
    raw_br = [] if borrowed_terms is None else list(borrowed_terms)
    if borrowed_terms is None:
        missing_gate_count += 1
        reasons.append("missing_borrowed_terms")
    elif len(raw_br) > eff_policy["max_borrowed_terms"]:
        raise ReuseAuditFailure("bound_error", f"borrowed_terms exceeds max_borrowed_terms={eff_policy['max_borrowed_terms']}")

    br_map: dict[str, dict[str, Any]] = {}
    br_by_mt: dict[str, list[dict[str, Any]]] = {mid: [] for mid in mt_map}
    br_pair_seen: dict[tuple[str, str, str], str] = {}
    for br, br_unsealed, br_forged in sorted(
        (_validate_borrowed(b, i) for i, b in enumerate(raw_br)),
        key=lambda t: t[0]["borrow_id"],
    ):
        brid = br["borrow_id"]
        if br_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_borrowed_term_record")
        if br_forged:
            refusals.append("forged_borrowed_seal_refused")
            contradictions.append(f"forged_borrowed_seal:{brid}")
        if eff_rid is not None and br["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_borrowed:{brid}")
        _check_freshness(br["recorded_at_utc"], f"borrowed.{brid}.recorded_at_utc")
        _scan_text(br["local_definition"], f"borrowed_local_def:{brid}")
        _scan_text(br["rationale_text"], f"borrowed_rationale:{brid}")
        if brid in br_map:
            duplicate_count += 1
            refusals.append("duplicate_borrowed_term_refused")
            contradictions.append(f"duplicate_borrowed:{brid}")
            continue
        pair_k = (br["model_term_id"], br["vocabulary_id"], br["source_term_id"])
        if pair_k in br_pair_seen:
            duplicate_count += 1
            refusals.append("duplicate_borrowed_term_refused")
            contradictions.append(f"duplicate_borrowed_pair:{brid}:{br_pair_seen[pair_k]}")
            continue
        br_pair_seen[pair_k] = brid
        if _norm_key(br["actor_role"]) not in BORROWER_ROLES:
            refusals.append("role_swap_actor_refused")
            contradictions.append(f"role_swap_borrowed:{brid}:{br['actor_role']}")
        if br["model_term_id"] not in mt_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_model_term_refused")
            contradictions.append(f"borrowed_unknown_model_term:{brid}")
        if br["vocabulary_id"] not in vocab_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_vocabulary_refused")
            contradictions.append(f"borrowed_unknown_vocab:{brid}")
        else:
            vb = vocab_map[br["vocabulary_id"]]
            if br["source_term_id"] not in vb["term_definitions"]:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_term_refused")
                contradictions.append(f"borrowed_unknown_term:{brid}:{br['source_term_id']}")
            if not br["vocabulary_version"].strip() or _is_degenerate_value(br["vocabulary_version"]):
                refusals.append("missing_vocabulary_version_refused")
                contradictions.append(f"borrowed_missing_version:{brid}")
            elif br["vocabulary_version"].strip() != vb["version"].strip():
                refusals.append("vocabulary_version_mismatch_refused")
                contradictions.append(f"borrowed_version_mismatch:{brid}")
        b_pol = analyze_closed_polarity(br["rationale_text"], role="generic")
        if b_pol.polarity == "degenerate":
            refusals.append("degenerate_borrowed_rationale_refused")
            contradictions.append(f"degenerate_borrowed_rationale:{brid}")
        elif b_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_borrowed_polarity")
            caveats.append(f"borrowed_polarity:{brid}:{b_pol.shape}")
        elif b_pol.polarity == "negated":
            refusals.append("negated_borrow_rationale_refused")
            contradictions.append(f"negated_borrowed_rationale:{brid}")
        if not br["expected_present"] or (exp_br and brid not in exp_br):
            ghost_count += 1
            reasons.append("ghost_borrowed_unresolved")
            caveats.append(f"ghost_borrowed:{brid}")
        br_map[brid] = br
        if br["model_term_id"] in br_by_mt:
            br_by_mt[br["model_term_id"]].append(br)

    if exp_br and set(br_map.keys()) != exp_br:
        reasons.append("borrowed_inventory_mismatch")

    # 5. Coined terms.
    raw_cn = [] if coined_terms is None else list(coined_terms)
    if coined_terms is None:
        missing_gate_count += 1
        reasons.append("missing_coined_terms")
    elif len(raw_cn) > eff_policy["max_coined_terms"]:
        raise ReuseAuditFailure("bound_error", f"coined_terms exceeds max_coined_terms={eff_policy['max_coined_terms']}")

    cn_map: dict[str, dict[str, Any]] = {}
    cn_by_mt: dict[str, list[dict[str, Any]]] = {mid: [] for mid in mt_map}
    for cn, cn_unsealed, cn_forged in sorted(
        (_validate_coined(c, i) for i, c in enumerate(raw_cn)),
        key=lambda t: t[0]["coin_id"],
    ):
        cnid = cn["coin_id"]
        if cn_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_coined_term_record")
        if cn_forged:
            refusals.append("forged_coined_seal_refused")
            contradictions.append(f"forged_coined_seal:{cnid}")
        if eff_rid is not None and cn["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_coined:{cnid}")
        _check_freshness(cn["recorded_at_utc"], f"coined.{cnid}.recorded_at_utc")
        _scan_text(cn["reason_text"], f"coined_reason:{cnid}")
        if cnid in cn_map:
            duplicate_count += 1
            refusals.append("duplicate_coined_term_refused")
            contradictions.append(f"duplicate_coined:{cnid}")
            continue
        if _norm_key(cn["actor_role"]) not in COINER_ROLES:
            refusals.append("role_swap_actor_refused")
            contradictions.append(f"role_swap_coined:{cnid}:{cn['actor_role']}")
        if cn["model_term_id"] not in mt_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_model_term_refused")
            contradictions.append(f"coined_unknown_model_term:{cnid}")
        if not cn["expected_present"] or (exp_cn and cnid not in exp_cn):
            ghost_count += 1
            reasons.append("ghost_coined_unresolved")
            caveats.append(f"ghost_coined:{cnid}")
        cn_map[cnid] = cn
        if cn["model_term_id"] in cn_by_mt:
            cn_by_mt[cn["model_term_id"]].append(cn)

    if exp_cn and set(cn_map.keys()) != exp_cn:
        reasons.append("coined_inventory_mismatch")

    # 6. Semantic drifts (declared).
    raw_sd = [] if semantic_drifts is None else list(semantic_drifts)
    if semantic_drifts is None:
        missing_gate_count += 1
        reasons.append("missing_semantic_drifts")
    elif len(raw_sd) > eff_policy["max_semantic_drifts"]:
        raise ReuseAuditFailure("bound_error", f"semantic_drifts exceeds max_semantic_drifts={eff_policy['max_semantic_drifts']}")

    sd_map: dict[str, dict[str, Any]] = {}
    sd_by_borrow: dict[str, list[dict[str, Any]]] = {}
    for sd, sd_unsealed, sd_forged in sorted(
        (_validate_drift(d, i) for i, d in enumerate(raw_sd)),
        key=lambda t: t[0]["drift_id"],
    ):
        sdid = sd["drift_id"]
        if sd_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_semantic_drift_record")
        if sd_forged:
            refusals.append("forged_drift_seal_refused")
            contradictions.append(f"forged_drift_seal:{sdid}")
        if eff_rid is not None and sd["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_drift:{sdid}")
        _check_freshness(sd["recorded_at_utc"], f"drift.{sdid}.recorded_at_utc")
        _scan_text(sd["rationale_text"], f"drift_rationale:{sdid}")
        if sdid in sd_map:
            duplicate_count += 1
            refusals.append("duplicate_drift_refused")
            contradictions.append(f"duplicate_drift:{sdid}")
            continue
        if sd["borrow_id"] not in br_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_borrow_refused")
            contradictions.append(f"drift_unknown_borrow:{sdid}")
        if sd["silent_fork_claimed"]:
            refusals.append("borrowed_term_drift_refused")
            contradictions.append(f"silent_fork_claimed:{sdid}")
        if not sd["expected_present"] or (exp_sd and sdid not in exp_sd):
            ghost_count += 1
            reasons.append("ghost_drift_unresolved")
            caveats.append(f"ghost_drift:{sdid}")
        sd_map[sdid] = sd
        sd_by_borrow.setdefault(sd["borrow_id"], []).append(sd)

    if exp_sd and set(sd_map.keys()) != exp_sd:
        reasons.append("semantic_drift_inventory_mismatch")

    # 7. Specialist reaches.
    raw_sr = [] if specialist_reaches is None else list(specialist_reaches)
    if specialist_reaches is None:
        missing_gate_count += 1
        reasons.append("missing_specialist_reaches")
    elif len(raw_sr) > eff_policy["max_specialist_reaches"]:
        raise ReuseAuditFailure("bound_error", f"specialist_reaches exceeds max_specialist_reaches={eff_policy['max_specialist_reaches']}")

    sr_map: dict[str, dict[str, Any]] = {}
    valid_sr_by_mt_vocab: set[tuple[str, str, str]] = set()
    unjustified_sr_ids: list[str] = []
    sr_audits: list[dict[str, Any]] = []
    for sr, sr_unsealed, sr_forged in sorted(
        (_validate_specialist_reach(r, i) for i, r in enumerate(raw_sr)),
        key=lambda t: t[0]["reach_id"],
    ):
        srid = sr["reach_id"]
        sr_status = "justified"
        if sr_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_specialist_reach_record")
        if sr_forged:
            refusals.append("forged_specialist_reach_seal_refused")
            contradictions.append(f"forged_specialist_reach_seal:{srid}")
            sr_status = "blocked_forged"
        if eff_rid is not None and sr["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_specialist_reach:{srid}")
            sr_status = "blocked_cross_run"
        _check_freshness(sr["recorded_at_utc"], f"specialist_reach.{srid}.recorded_at_utc")
        _scan_text(sr["missing_feature_name"], f"sr_feature:{srid}")
        _scan_text(sr["rationale_text"], f"sr_rationale:{srid}")
        if srid in sr_map:
            duplicate_count += 1
            refusals.append("duplicate_specialist_reach_refused")
            contradictions.append(f"duplicate_specialist_reach:{srid}")
            continue
        ev_k = _norm_key(sr["evidence_kind"])
        if sr["preference_only"] or ev_k in PREFERENCE_LABELS or ev_k not in INSUFFICIENCY_EVIDENCE_KINDS:
            refusals.append("specialist_reach_unjustified_refused")
            contradictions.append(f"specialist_preference_or_invalid_evidence:{srid}")
            sr_status = "blocked_unjustified"
        if not sr["insufficient_claimed"]:
            refusals.append("specialist_reach_contradicted_refused")
            contradictions.append(f"specialist_not_insufficient:{srid}")
            sr_status = "blocked_contradicted"
        if _is_degenerate_value(sr["missing_feature_name"]):
            refusals.append("specialist_reach_unjustified_refused")
            contradictions.append(f"specialist_degenerate_feature:{srid}")
            sr_status = "blocked_unjustified"
        # Check referenced general and specialist vocabularies/terms.
        g_vb = vocab_map.get(sr["general_vocabulary_id"])
        s_vb = vocab_map.get(sr["specialist_vocabulary_id"])
        if g_vb is None or sr["general_term_id"] not in g_vb["term_definitions"]:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_refused")
            contradictions.append(f"sr_unknown_general_term:{srid}")
            sr_status = "blocked_missing_general"
        elif _norm_key(g_vb["tier"]) != "general":
            refusals.append("specialist_reach_unjustified_refused")
            contradictions.append(f"sr_general_tier_mismatch:{srid}")
            sr_status = "blocked_tier_mismatch"
        else:
            g_def = g_vb["term_definitions"][sr["general_term_id"]]
            feat_norm = semantic_text_key(sr["missing_feature_name"])
            if ev_k == "missing_property":
                existing = {semantic_text_key(x) for x in g_def["properties"]}
            elif ev_k == "missing_relation":
                existing = {semantic_text_key(x) for x in g_def["relations"]}
            elif ev_k == "missing_constraint":
                existing = {semantic_text_key(x) for x in g_def["constraints"]}
            else:
                existing = set()
            if feat_norm in existing:
                refusals.append("specialist_reach_contradicted_refused")
                contradictions.append(f"sr_feature_already_present_in_general:{srid}")
                sr_status = "blocked_feature_present"
        if s_vb is None or sr["specialist_term_id"] not in s_vb["term_definitions"]:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_term_refused")
            contradictions.append(f"sr_unknown_specialist_term:{srid}")
            sr_status = "blocked_missing_specialist"
        elif _norm_key(s_vb["tier"]) != "specialist":
            refusals.append("specialist_reach_unjustified_refused")
            contradictions.append(f"sr_specialist_tier_mismatch:{srid}")
            sr_status = "blocked_tier_mismatch"
        sr_pol = analyze_closed_polarity(sr["rationale_text"], role="generic")
        if sr_pol.polarity == "degenerate":
            refusals.append("specialist_reach_unjustified_refused")
            contradictions.append(f"sr_degenerate_rationale:{srid}")
            sr_status = "blocked_degenerate_rationale"
        elif sr_pol.polarity == "negated":
            refusals.append("negated_insufficiency_refused")
            contradictions.append(f"sr_negated_rationale:{srid}")
            sr_status = "blocked_negated_insufficiency"
        elif sr_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_specialist_reach_polarity")
            caveats.append(f"sr_polarity:{srid}:{sr_pol.shape}")
            if sr_status == "justified":
                sr_status = "unknown_polarity"
        if not sr["expected_present"] or (exp_sr and srid not in exp_sr):
            ghost_count += 1
            reasons.append("ghost_specialist_reach_unresolved")
            caveats.append(f"ghost_sr:{srid}")
        sr_map[srid] = sr
        if sr_status == "justified":
            valid_sr_by_mt_vocab.add((sr["model_term_id"], sr["specialist_vocabulary_id"], sr["specialist_term_id"]))
        else:
            unjustified_sr_ids.append(srid)
        sr_audits.append(
            {
                "reach_id": srid,
                "model_term_id": sr["model_term_id"],
                "specialist_vocabulary_id": sr["specialist_vocabulary_id"],
                "specialist_term_id": sr["specialist_term_id"],
                "general_vocabulary_id": sr["general_vocabulary_id"],
                "general_term_id": sr["general_term_id"],
                "evidence_kind": ev_k,
                "status": sr_status,
                "absence_claimable": False,
            }
        )

    if exp_sr and set(sr_map.keys()) != exp_sr:
        reasons.append("specialist_reach_inventory_mismatch")

    # 8. Overlap conflicts (derived vs declared).
    derived_overlaps = _derive_overlaps(vocab_map)
    derived_ov_keys = {(d["kind"], d["term_a_ref"], d["term_b_ref"]) for d in derived_overlaps}

    raw_ov = [] if overlap_conflicts is None else list(overlap_conflicts)
    if overlap_conflicts is None:
        missing_gate_count += 1
        reasons.append("missing_overlap_conflicts")
    elif len(raw_ov) > eff_policy["max_overlaps"]:
        raise ReuseAuditFailure("bound_error", f"overlap_conflicts exceeds max_overlaps={eff_policy['max_overlaps']}")

    ov_map: dict[str, dict[str, Any]] = {}
    declared_ov_keys: set[tuple[str, str, str]] = set()
    ov_audits: list[dict[str, Any]] = []
    for ov, ov_unsealed, ov_forged in sorted(
        (_validate_overlap(o, i) for i, o in enumerate(raw_ov)),
        key=lambda t: t[0]["overlap_id"],
    ):
        ovid = ov["overlap_id"]
        o_status = "documented"
        if ov_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_overlap_record")
        if ov_forged:
            refusals.append("forged_overlap_seal_refused")
            contradictions.append(f"forged_overlap_seal:{ovid}")
            o_status = "blocked_forged"
        if eff_rid is not None and ov["run_id"] != eff_rid:
            refusals.append("cross_run_record_refused")
            contradictions.append(f"cross_run_overlap:{ovid}")
            o_status = "blocked_cross_run"
        _check_freshness(ov["recorded_at_utc"], f"overlap.{ovid}.recorded_at_utc")
        _scan_text(ov["rationale_text"], f"overlap_rationale:{ovid}")
        if ovid in ov_map:
            duplicate_count += 1
            refusals.append("duplicate_overlap_refused")
            contradictions.append(f"duplicate_overlap:{ovid}")
            continue
        okind = _norm_key(ov["kind"])
        if okind not in OVERLAP_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_overlap_kind_refused")
            contradictions.append(f"invalid_overlap_kind:{ovid}")
            o_status = "blocked_invalid_kind"
        if ov["merged_by_label"]:
            refusals.append("label_merge_refused")
            contradictions.append(f"overlap_merged_by_label:{ovid}")
            o_status = "blocked_label_merge"
        ov_pol = analyze_closed_polarity(ov["rationale_text"], role="generic")
        if ov_pol.polarity == "degenerate":
            refusals.append("degenerate_overlap_rationale_refused")
            contradictions.append(f"degenerate_overlap_rationale:{ovid}")
            o_status = "blocked_degenerate_rationale"
        elif ov_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_overlap_polarity")
            caveats.append(f"overlap_polarity:{ovid}:{ov_pol.shape}")
            if o_status == "documented":
                o_status = "unknown_polarity"
        ref_a, ref_b = sorted((ov["term_a_ref"], ov["term_b_ref"]))
        declared_ov_keys.add((okind, ref_a, ref_b))
        if not ov["expected_present"] or (exp_ov and ovid not in exp_ov):
            ghost_count += 1
            reasons.append("ghost_overlap_unresolved")
            caveats.append(f"ghost_overlap:{ovid}")
        ov_map[ovid] = ov
        ov_audits.append(
            {
                "overlap_id": ovid,
                "kind": okind,
                "term_a_ref": ref_a,
                "term_b_ref": ref_b,
                "status": o_status,
                "absence_claimable": False,
            }
        )

    if exp_ov and set(ov_map.keys()) != exp_ov:
        reasons.append("overlap_inventory_mismatch")

    omitted_overlaps = sorted(derived_ov_keys - declared_ov_keys)
    if omitted_overlaps:
        refusals.append("overlap_conflict_omitted_refused")
        contradictions.append(f"omitted_overlap_count:{len(omitted_overlaps)}")

    # Empty overlap set honesty check.
    unverified_no_conflicts = False
    if eff_no_conflicts or (_is_favourable_label(clean_decl_label) and not ov_map):
        if derived_ov_keys:
            refusals.append("false_no_conflicts_claim_refused")
            contradictions.append("claimed_no_conflicts_with_derived_overlaps")
        elif (
            overlap_conflicts is None
            or inv_rec is None
            or not vocab_map
            or any(not v["term_definitions"] for v in vocab_map.values())
            or "overlap_inventory_mismatch" in reasons
        ):
            unverified_no_conflicts = True
            reasons.append("unknown_unverified_no_conflicts")

    # Pre-build known broader/narrower target index for ghost target detection.
    known_link_targets: set[str] = set()
    all_source_term_ids: set[str] = set()
    for mid, mrec in mt_map.items():
        known_link_targets.add(normalize_iri_or_term(mid))
        known_link_targets.add(normalize_iri_or_term(mrec["iri"]))
    for vid, vrec in vocab_map.items():
        for tid, tdef in vrec["term_definitions"].items():
            all_source_term_ids.add(tid)
            known_link_targets.add(normalize_iri_or_term(f"{vid}:{tid}"))
            known_link_targets.add(normalize_iri_or_term(tid))
            known_link_targets.add(normalize_iri_or_term(tdef["iri"]))

    for mtid in sorted(mt_map):
        mt = mt_map[mtid]
        self_ids = {normalize_iri_or_term(mtid), normalize_iri_or_term(mt["iri"])}
        for link_field in ("broader_of", "narrower_of"):
            for tgt in mt[link_field]:
                tgt_norm = normalize_iri_or_term(tgt)
                if tgt_norm in self_ids:
                    refusals.append("ghost_broader_narrower_target_refused")
                    contradictions.append(f"self_{link_field}:{mtid}:{tgt}")
                elif tgt_norm not in known_link_targets:
                    refusals.append("ghost_broader_narrower_target_refused")
                    contradictions.append(f"ghost_{link_field}:{mtid}:{tgt}")

    # 9. Reconcile borrowed terms (drift + specialist reach + model-term binding + rationale/order) and coined terms.
    borrowed_audits: list[dict[str, Any]] = []
    silent_drift_ids: list[str] = []
    for brid in sorted(br_map):
        br = br_map[brid]
        vb = vocab_map.get(br["vocabulary_id"])
        mt = mt_map.get(br["model_term_id"])
        b_status = "borrowed_verified"
        drift_detected = False
        src_iri_ok, src_iri_err = _validate_iri(br["source_iri"])
        if not src_iri_ok:
            refusals.append("invalid_or_evil_iri_refused")
            contradictions.append(f"invalid_source_iri:{brid}:{src_iri_err}")
            b_status = "blocked_invalid_source_iri"
        if vb is not None and br["source_term_id"] in vb["term_definitions"]:
            sdef = vb["term_definitions"][br["source_term_id"]]
            # Reconcile source_iri strictly against source term IRI (CURIE expansion + scheme/host lowercase; preserves trailing slash & path case).
            if src_iri_ok and _normalize_source_iri_strict(br["source_iri"]) != _normalize_source_iri_strict(sdef["iri"]):
                refusals.append("source_iri_mismatch_refused")
                contradictions.append(f"source_iri_mismatch:{brid}")
                b_status = "blocked_source_iri_mismatch"
            if semantic_text_key(br["source_iri"]) == semantic_text_key(sdef["label"]):
                refusals.append("label_iri_swap_refused")
                contradictions.append(f"source_iri_is_label:{brid}")
                b_status = "blocked_label_iri_swap"

            # Rationale must name both borrowed source_term_id and vocabulary_id, and must not name a conflicting term/vocab.
            rationale_txt = br["rationale_text"]
            mentions_term = _rationale_mentions_token(rationale_txt, br["source_term_id"])
            mentions_vocab = _rationale_mentions_token(rationale_txt, br["vocabulary_id"])
            if not mentions_term or not mentions_vocab:
                refusals.append("borrowed_rationale_mismatch_refused")
                contradictions.append(f"borrowed_rationale_missing_binding:{brid}")
                if b_status == "borrowed_verified":
                    b_status = "blocked_rationale_mismatch"
            else:
                wrong_vocabs = [
                    other_vid for other_vid in sorted(vocab_map)
                    if other_vid != br["vocabulary_id"] and _rationale_mentions_token(rationale_txt, other_vid)
                ]
                wrong_terms = [
                    other_tid for other_tid in sorted(all_source_term_ids)
                    if other_tid not in (br["source_term_id"], br["model_term_id"])
                    and _rationale_mentions_token(rationale_txt, other_tid)
                ]
                if wrong_vocabs or wrong_terms:
                    refusals.append("borrowed_rationale_mismatch_refused")
                    contradictions.append(f"borrowed_rationale_wrong_binding:{brid}")
                    if b_status == "borrowed_verified":
                        b_status = "blocked_rationale_mismatch"

            # Order binding: borrow must strictly postdate both source vocabulary and model term.
            br_dt = parse_iso_utc(br["recorded_at_utc"], f"borrowed.{brid}.recorded_at_utc")
            vb_dt = parse_iso_utc(vb["recorded_at_utc"], f"vocabulary.{vb['vocabulary_id']}.recorded_at_utc")
            if br_dt <= vb_dt:
                refusals.append("borrowed_order_violation_refused")
                contradictions.append(f"borrow_before_or_at_vocab:{brid}")
                if b_status == "borrowed_verified":
                    b_status = "blocked_order_violation"
            if mt is not None:
                mt_dt = parse_iso_utc(mt["recorded_at_utc"], f"model_term.{mt['model_term_id']}.recorded_at_utc")
                if br_dt <= mt_dt:
                    refusals.append("borrowed_order_violation_refused")
                    contradictions.append(f"borrow_before_or_at_model_term:{brid}")
                    if b_status == "borrowed_verified":
                        b_status = "blocked_order_violation"

            # Full drift detection across definition, properties, relations, and constraints (empty drop MUST trigger drift).
            def_mismatch = semantic_text_key(br["local_definition"]) != semantic_text_key(sdef["definition"])
            prop_changed = _norm_feature_set(br["local_properties"]) != _norm_feature_set(sdef["properties"])
            rel_changed = _norm_feature_set(br["local_relations"]) != _norm_feature_set(sdef["relations"])
            con_changed = _norm_feature_set(br["local_constraints"]) != _norm_feature_set(sdef["constraints"])
            drift_detected = def_mismatch or prop_changed or rel_changed or con_changed or br["local_redefined"]

            # Reconcile bound model_term against source definition (label, definition, IRI, properties, relations, constraints, broader/narrower).
            if mt is not None:
                if semantic_text_key(mt["label"]) != semantic_text_key(sdef["label"]):
                    refusals.append("model_term_label_mismatch_refused")
                    contradictions.append(f"model_term_label_mismatch:{brid}:{mt['model_term_id']}")
                    if b_status == "borrowed_verified":
                        b_status = "blocked_model_term_mismatch"
                if semantic_text_key(mt["definition"]) != semantic_text_key(sdef["definition"]):
                    refusals.append("model_term_definition_mismatch_refused")
                    contradictions.append(f"model_term_definition_mismatch:{brid}:{mt['model_term_id']}")
                    if b_status == "borrowed_verified":
                        b_status = "blocked_model_term_mismatch"
                if _validate_iri(mt["iri"])[0] and normalize_iri_or_term(mt["iri"]) != normalize_iri_or_term(sdef["iri"]):
                    refusals.append("model_term_iri_mismatch_refused")
                    contradictions.append(f"model_term_iri_mismatch:{brid}:{mt['model_term_id']}")
                    if b_status == "borrowed_verified":
                        b_status = "blocked_model_term_mismatch"
                if _norm_feature_set(mt["properties"]) != _norm_feature_set(sdef["properties"]):
                    refusals.append("model_term_properties_mismatch_refused")
                    contradictions.append(f"model_term_properties_mismatch:{brid}:{mt['model_term_id']}")
                    if b_status == "borrowed_verified":
                        b_status = "blocked_model_term_mismatch"
                if _norm_feature_set(mt["relations"]) != _norm_feature_set(sdef["relations"]):
                    refusals.append("model_term_relations_mismatch_refused")
                    contradictions.append(f"model_term_relations_mismatch:{brid}:{mt['model_term_id']}")
                    if b_status == "borrowed_verified":
                        b_status = "blocked_model_term_mismatch"
                if _norm_feature_set(mt["constraints"]) != _norm_feature_set(sdef["constraints"]):
                    refusals.append("model_term_constraints_mismatch_refused")
                    contradictions.append(f"model_term_constraints_mismatch:{brid}:{mt['model_term_id']}")
                    if b_status == "borrowed_verified":
                        b_status = "blocked_model_term_mismatch"
                mt_broader = {normalize_iri_or_term(x) for x in mt["broader_of"]}
                s_broader = {normalize_iri_or_term(x) for x in sdef["broader_of"]}
                mt_narrower = {normalize_iri_or_term(x) for x in mt["narrower_of"]}
                s_narrower = {normalize_iri_or_term(x) for x in sdef["narrower_of"]}
                if mt_broader != s_broader or mt_narrower != s_narrower:
                    src_ref = f"{br['vocabulary_id']}:{br['source_term_id']}"
                    documented_bn_refs = {
                        ref
                        for okind, ra, rb in declared_ov_keys
                        if okind == "broader_narrower_mismatch"
                        for ref in (ra, rb)
                    }
                    # Only tolerate a source-side broader/narrower link absent from model_term if that exact source term has a declared broader_narrower_mismatch overlap conflict (which forces partial, never complete).
                    extra_on_mt = (mt_broader - s_broader) | (mt_narrower - s_narrower)
                    diff_on_src = (s_broader - mt_broader) | (s_narrower - mt_narrower)
                    if extra_on_mt or not (diff_on_src and src_ref in documented_bn_refs):
                        refusals.append("model_term_hierarchy_mismatch_refused")
                        contradictions.append(f"model_term_hierarchy_mismatch:{brid}:{mt['model_term_id']}")
                        if b_status == "borrowed_verified":
                            b_status = "blocked_model_term_mismatch"

            # Specialist reach gate on borrowed specialist term.
            if _norm_key(vb["tier"]) == "specialist":
                if (br["model_term_id"], br["vocabulary_id"], br["source_term_id"]) not in valid_sr_by_mt_vocab:
                    refusals.append("specialist_reach_unjustified_refused")
                    contradictions.append(f"borrowed_specialist_without_justification:{brid}")
                    b_status = "blocked_unjustified_specialist"
            if drift_detected:
                decls = sd_by_borrow.get(brid, [])
                renamed_ok = (
                    br["renamed_local"]
                    and br["local_term_id"] is not None
                    and br["local_term_id"] != br["source_term_id"]
                    and normalize_iri_or_term(br["local_term_id"]) != normalize_iri_or_term(br["source_iri"])
                    and bool(decls)
                )
                # Negated drift rationale never clears a real derived fork.
                for d in decls:
                    d_pol = analyze_closed_polarity(d["rationale_text"], role="generic")
                    if d_pol.polarity == "negated":
                        refusals.append("negated_drift_claim_refused")
                        contradictions.append(f"negated_drift_rationale:{d['drift_id']}")
                        renamed_ok = False
                    elif d_pol.polarity == "degenerate":
                        refusals.append("degenerate_drift_rationale_refused")
                        contradictions.append(f"degenerate_drift_rationale:{d['drift_id']}")
                        renamed_ok = False
                    elif d_pol.polarity == "ambiguous":
                        ambiguous_polarity_count += 1
                        reasons.append("ambiguous_drift_polarity")
                        renamed_ok = False
                if not renamed_ok:
                    refusals.append("borrowed_term_drift_refused")
                    contradictions.append(f"silent_drift:{brid}")
                    silent_drift_ids.append(brid)
                    b_status = "blocked_silent_drift"
                elif b_status == "borrowed_verified":
                    b_status = "drift_renamed_local"
            else:
                # Contradictory rename/local_term_id or drift record beside an exact borrow must fail closed.
                if br["renamed_local"] or br["local_term_id"] is not None:
                    refusals.append("contradictory_rename_on_exact_borrow_refused")
                    contradictions.append(f"rename_on_exact_borrow:{brid}")
                    b_status = "blocked_contradictory_rename"
                if sd_by_borrow.get(brid):
                    refusals.append("contradictory_drift_record_refused")
                    contradictions.append(f"drift_record_on_exact_borrow:{brid}")
                    b_status = "blocked_contradictory_drift"
        else:
            b_status = "blocked_missing_source"
        borrowed_audits.append(
            {
                "borrow_id": brid,
                "model_term_id": br["model_term_id"],
                "vocabulary_id": br["vocabulary_id"],
                "vocabulary_version": br["vocabulary_version"],
                "source_term_id": br["source_term_id"],
                "drift_detected": drift_detected,
                "renamed_local": br["renamed_local"],
                "status": b_status,
                "absence_claimable": False,
            }
        )

    # Drift audit summary records.
    sd_audits: list[dict[str, Any]] = []
    for sdid in sorted(sd_map):
        sd = sd_map[sdid]
        d_pol = analyze_closed_polarity(sd["rationale_text"], role="generic")
        d_status = "renamed_declared"
        if sd["silent_fork_claimed"] or not sd["renamed_local"] or not sd["local_term_id"] or sd["local_term_id"] == sd["source_term_id"]:
            d_status = "blocked_silent_fork"
            refusals.append("borrowed_term_drift_refused")
            contradictions.append(f"drift_record_not_renamed:{sdid}")
        elif d_pol.polarity == "negated":
            d_status = "blocked_negated_drift"
        elif d_pol.polarity == "degenerate":
            d_status = "blocked_degenerate_rationale"
        elif d_pol.polarity == "ambiguous":
            d_status = "unknown_polarity"
        sd_audits.append(
            {
                "drift_id": sdid,
                "borrow_id": sd["borrow_id"],
                "model_term_id": sd["model_term_id"],
                "renamed_local": sd["renamed_local"],
                "local_term_id": sd["local_term_id"],
                "status": d_status,
                "absence_claimable": False,
            }
        )

    # Pre-index general-tier vocab terms to detect adequate borrowed term for coined terms.
    general_by_def: dict[str, tuple[str, str]] = {}
    general_by_label: dict[str, tuple[str, str]] = {}
    for vid in sorted(vocab_map):
        vb = vocab_map[vid]
        if _norm_key(vb["tier"]) != "general":
            continue
        for tid in sorted(vb["term_definitions"]):
            tdef = vb["term_definitions"][tid]
            general_by_def.setdefault(semantic_text_key(tdef["definition"]), (vid, tid))
            general_by_label.setdefault(semantic_text_key(tdef["label"]), (vid, tid))

    coined_audits: list[dict[str, Any]] = []
    flagged_coined_ids: list[str] = []
    for cnid in sorted(cn_map):
        cn = cn_map[cnid]
        mt = mt_map.get(cn["model_term_id"])
        adequate_ref: str | None = None
        if cn["adequate_borrowed_term_id"] is not None:
            adequate_ref = f"{cn['adequate_borrowed_vocabulary_id'] or 'unknown'}:{cn['adequate_borrowed_term_id']}"
        elif mt is not None:
            hit = general_by_def.get(semantic_text_key(mt["definition"])) or general_by_label.get(semantic_text_key(mt["label"]))
            if hit is not None:
                adequate_ref = f"{hit[0]}:{hit[1]}"
        c_pol = analyze_closed_polarity(cn["reason_text"], role="generic")
        c_status = "coined_justified"
        if c_pol.polarity == "degenerate":
            refusals.append("degenerate_coined_reason_refused")
            contradictions.append(f"degenerate_coined_reason:{cnid}")
            c_status = "blocked_degenerate_reason"
        elif c_pol.polarity == "negated":
            refusals.append("negated_coined_reason_refused")
            contradictions.append(f"negated_coined_reason:{cnid}")
            c_status = "blocked_negated_reason"
        elif c_pol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_coined_polarity")
            caveats.append(f"coined_polarity:{cnid}:{c_pol.shape}")
            c_status = "unknown_polarity"
        elif adequate_ref is not None:
            flagged_coined_ids.append(cnid)
            reasons.append("coined_beside_adequate_borrowed_flagged")
            caveats.append(f"coined_adequate_exists:{cnid}:{adequate_ref}")
            c_status = "flagged_adequate_borrowed_exists"
        coined_audits.append(
            {
                "coin_id": cnid,
                "model_term_id": cn["model_term_id"],
                "adequate_borrowed_ref": adequate_ref,
                "status": c_status,
                "absence_claimable": False,
            }
        )

    # 10. Model term classification reconciliation (borrowed / coined / unknown).
    mt_audits: list[dict[str, Any]] = []
    unknown_mt_ids: list[str] = []
    borrowed_count = 0
    coined_count = 0
    unknown_count = 0
    for mtid in sorted(mt_map):
        mt = mt_map[mtid]
        brs = br_by_mt.get(mtid, [])
        cns = cn_by_mt.get(mtid, [])
        if brs and cns:
            refusals.append("dual_borrowed_coined_contradiction_refused")
            contradictions.append(f"dual_classification:{mtid}")
            eff_cls = "unknown"
            unknown_count += 1
            unknown_mt_ids.append(mtid)
        elif brs:
            eff_cls = "borrowed"
            borrowed_count += 1
        elif cns:
            eff_cls = "coined"
            coined_count += 1
        else:
            eff_cls = "unknown"
            unknown_count += 1
            unknown_mt_ids.append(mtid)
            reasons.append("unclassified_model_term")
        # Claimed classification vs derived shape contradiction (including 'unknown' beside borrow/coin).
        claimed = _norm_key(mt["claimed_classification"])
        if claimed != eff_cls:
            refusals.append("classification_shape_mismatch_refused")
            contradictions.append(f"claimed_{claimed}_actual_{eff_cls}:{mtid}")
        # Reference inventory weakening check: coined cannot silently become borrowed.
        if ref_inv_rec is not None and mtid in set(ref_inv_rec["expected_coined_model_term_ids"]) and eff_cls == "borrowed":
            refusals.append("coined_reclassified_borrowed_refused")
            contradictions.append(f"coined_to_borrowed_vs_ref:{mtid}")
        mt_audits.append(
            {
                "model_term_id": mtid,
                "label": redact_identifiers(mt["label"]),
                "claimed_classification": claimed,
                "derived_classification": eff_cls,
                "borrow_count": len(brs),
                "coin_count": len(cns),
                "absence_claimable": False,
            }
        )

    # 11. Declared count reconciliation against derived deduplicated counts.
    if inv_rec is not None:
        checks = (
            ("declared_model_term_count", len(mt_map), "model_term_count_mismatch"),
            ("declared_vocabulary_count", len(vocab_map), "vocabulary_count_mismatch"),
            ("declared_borrowed_count", len(br_map), "borrowed_count_mismatch"),
            ("declared_coined_count", len(cn_map), "coined_count_mismatch"),
            ("declared_overlap_count", len(ov_map), "overlap_count_mismatch"),
            ("declared_specialist_reach_count", len(sr_map), "specialist_reach_count_mismatch"),
            ("declared_semantic_drift_count", len(sd_map), "semantic_drift_count_mismatch"),
        )
        for key, actual, tag in checks:
            if inv_rec[key] != actual:
                reasons.append(tag)
                if inv_rec[key] < actual or is_whole_claim:
                    refusals.append("denominator_mismatch_refused")
                    contradictions.append(f"{tag}:{inv_rec[key]}!={actual}")

    # 12. Label-vs-shape contradiction check on caller declared_label.
    has_blocking_refusals = bool(refusals)
    if stale_detected and _is_favourable_label(clean_decl_label):
        refusals.append("stale_audit_presented_current_refused")
        contradictions.append("stale_presented_current")
        has_blocking_refusals = True
    if _is_favourable_label(clean_decl_label) and (
        unknown_count > 0 or flagged_coined_ids or unjustified_sr_ids or silent_drift_ids or omitted_overlaps
    ):
        refusals.append("favourable_label_contradicts_shape_refused")
        contradictions.append("declared_label_contradicts_audit")
        has_blocking_refusals = True

    # 13. Determine verdict strictly from shape.
    has_renamed_drift = any(a["status"] == "drift_renamed_local" for a in borrowed_audits)
    has_documented_overlap = bool(ov_audits)
    if has_blocking_refusals:
        verdict = "blocked_reuse_audit_violation"
    elif not mt_map:
        verdict = "unknown_empty_audit"
        if "empty_model_terms" not in reasons:
            reasons.append("empty_model_terms")
    elif stale_detected:
        verdict = "unknown_stale_audit"
    elif unverified_no_conflicts:
        verdict = "unknown_unverified_no_conflicts"
    elif missing_gate_count > 0 or "whole_scope_missing_reference_inventory" in reasons or "label_only_inventory_unverified" in reasons or unsealed_count > 0:
        verdict = "unknown_incomplete"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif (
        unknown_count > 0
        or flagged_coined_ids
        or has_renamed_drift
        or has_documented_overlap
        or any(r.endswith("_inventory_mismatch") or r.endswith("_count_mismatch") for r in reasons)
        or ghost_count > 0
    ):
        verdict = "reuse_audit_partial"
    else:
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["reuse_audit"],
            {
                "inventory": inventory,
                "source_vocabularies": source_vocabularies,
                "model_terms": model_terms,
                "borrowed_terms": borrowed_terms,
            },
            inventory=inventory if isinstance(inventory, Mapping) else None,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_findings = _rbg_guard_complete(
            surface="reuse_audit",
            candidate_verdict="reuse_audit_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["reuse_audit"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_reuse_audit_violation",
        )
        for _rf in _rbg_findings:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    denominator = {
        "model_term_count": len(mt_map),
        "vocabulary_count": len(vocab_map),
        "borrowed_term_count": len(br_map),
        "coined_term_count": len(cn_map),
        "overlap_conflict_count": len(ov_map),
        "derived_overlap_count": len(derived_overlaps),
        "specialist_reach_count": len(sr_map),
        "semantic_drift_count": len(sd_map),
        "classified_borrowed_count": borrowed_count,
        "classified_coined_count": coined_count,
        "classified_unknown_count": unknown_count,
        "duplicate_count": duplicate_count,
        "ghost_count": ghost_count,
        "out_of_inventory_count": out_of_inventory_count,
        "unsealed_count": unsealed_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
        "flagged_coined_count": len(flagged_coined_ids),
        "unjustified_specialist_reach_count": len(unjustified_sr_ids),
        "silent_drift_count": len(silent_drift_ids),
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "run-unknown",
        "as_of_utc": eff_as_of_str,
        "verdict": verdict,
        "policy_hash": compute_policy_hash(eff_policy),
        "policy_defaulted": policy_defaulted,
        "declared_label": clean_decl_label,
        "declared_scope": clean_decl_scope,
        "no_conflicts_claimed": eff_no_conflicts,
        "inventories_present": {
            "inventory": inv_rec is not None,
            "source_vocabularies": source_vocabularies is not None,
            "model_terms": model_terms is not None,
            "borrowed_terms": borrowed_terms is not None,
            "coined_terms": coined_terms is not None,
            "overlap_conflicts": overlap_conflicts is not None,
            "specialist_reaches": specialist_reaches is not None,
            "semantic_drifts": semantic_drifts is not None,
        },
        "model_term_audits": mt_audits,
        "vocabulary_audits": vocab_audits,
        "borrowed_term_audits": borrowed_audits,
        "coined_term_audits": coined_audits,
        "overlap_audits": ov_audits,
        "specialist_reach_audits": sr_audits,
        "semantic_drift_audits": sd_audits,
        "derived_overlaps": derived_overlaps,
        "flagged_coined_ids": sorted(flagged_coined_ids),
        "unjustified_specialist_reach_ids": sorted(unjustified_sr_ids),
        "silent_drift_ids": sorted(silent_drift_ids),
        "unknown_model_term_ids": sorted(unknown_mt_ids),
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


def verify_reuse_audit_report(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal, shape, and summary consistency; re-derive if ``verify_source`` is supplied."""
    rep = _require_mapping(report, "report")
    _reject_unknown_keys(rep, _ALLOWED_REPORT_KEYS, "report")
    if rep.get("schema") != EVALUATION_SCHEMA:
        raise ReuseAuditFailure("schema_error", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if rep.get("absence_claimable") is not False:
        raise ReuseAuditFailure("tamper_error", "absence_claimable must be strictly False")
    raw_seal = rep.get("evaluation_seal")
    if type(raw_seal) is not str or not raw_seal.startswith("raurp:"):
        raise ReuseAuditFailure("tamper_error", "missing or invalid evaluation_seal")
    if raw_seal != compute_evaluation_seal(rep):
        raise ReuseAuditFailure("tamper_error", "evaluation_seal mismatch (forged report)")

    # Cross-check summary denominator against per-item audit arrays.
    denom = _require_mapping(rep.get("denominator"), "report.denominator")
    mt_auds = rep.get("model_term_audits")
    ov_auds = rep.get("overlap_audits")
    sr_auds = rep.get("specialist_reach_audits")
    sd_auds = rep.get("semantic_drift_audits")
    br_auds = rep.get("borrowed_term_audits")
    cn_auds = rep.get("coined_term_audits")
    vb_auds = rep.get("vocabulary_audits")
    if not all(isinstance(x, list) for x in (mt_auds, ov_auds, sr_auds, sd_auds, br_auds, cn_auds, vb_auds)):
        raise ReuseAuditFailure("schema_error", "report audit arrays must be lists")
    if (
        denom.get("model_term_count") != len(mt_auds)  # type: ignore[arg-type]
        or denom.get("vocabulary_count") != len(vb_auds)  # type: ignore[arg-type]
        or denom.get("borrowed_term_count") != len(br_auds)  # type: ignore[arg-type]
        or denom.get("coined_term_count") != len(cn_auds)  # type: ignore[arg-type]
        or denom.get("overlap_conflict_count") != len(ov_auds)  # type: ignore[arg-type]
        or denom.get("specialist_reach_count") != len(sr_auds)  # type: ignore[arg-type]
        or denom.get("semantic_drift_count") != len(sd_auds)  # type: ignore[arg-type]
    ):
        raise ReuseAuditFailure("tamper_error", "report denominator disagrees with per-item audit lists")

    b_cnt = sum(1 for a in mt_auds if isinstance(a, dict) and a.get("derived_classification") == "borrowed")  # type: ignore[union-attr]
    c_cnt = sum(1 for a in mt_auds if isinstance(a, dict) and a.get("derived_classification") == "coined")  # type: ignore[union-attr]
    u_cnt = sum(1 for a in mt_auds if isinstance(a, dict) and a.get("derived_classification") == "unknown")  # type: ignore[union-attr]
    if (
        denom.get("classified_borrowed_count") != b_cnt
        or denom.get("classified_coined_count") != c_cnt
        or denom.get("classified_unknown_count") != u_cnt
    ):
        raise ReuseAuditFailure("tamper_error", "report classification counts disagree with per-item audits")

    if rep.get("verdict") == "reuse_audit_complete_verified":
        if (
            rep.get("refusals")
            or u_cnt > 0
            or rep.get("flagged_coined_ids")
            or rep.get("unjustified_specialist_reach_ids")
            or rep.get("silent_drift_ids")
            or any(isinstance(a, dict) and a.get("status") not in ("valid",) for a in vb_auds)  # type: ignore[union-attr]
            or any(isinstance(a, dict) and a.get("status") != "borrowed_verified" for a in br_auds)  # type: ignore[union-attr]
            or any(isinstance(a, dict) and a.get("status") != "coined_justified" for a in cn_auds)  # type: ignore[union-attr]
            or any(isinstance(a, dict) and a.get("status") != "justified" for a in sr_auds)  # type: ignore[union-attr]
            or bool(ov_auds)
        ):
            raise ReuseAuditFailure("tamper_error", "complete verdict contradicts per-item audit records")

    if verify_source is not None:
        src = _require_mapping(verify_source, "verify_source")
        rederived = evaluate_reuse_audit(**src)
        if rederived["evaluation_seal"] != raw_seal or rederived["verdict"] != rep.get("verdict") or rederived["denominator"] != denom:
            raise ReuseAuditFailure("tamper_error", "supplied report disagrees with source-rederived evaluation")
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


def export_reuse_audit_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export verified Onto #2 reuse audit verdicts and counts as KG triples."""
    chk = verify_reuse_audit_report(report, verify_source=verify_source)
    rep = chk["report"]
    subj = f"reuse_audit:{rep['run_id']}"
    denom = rep["denominator"]
    triples: list[dict[str, str]] = [
        {"subject": subj, "predicate": "rau_verdict", "object": str(rep["verdict"])},
        {"subject": subj, "predicate": "rau_export_verification", "object": chk["export_verification"]},
        {"subject": subj, "predicate": "rau_source_binding_verified", "object": "true" if chk["source_binding_verified"] else "false"},
        {"subject": subj, "predicate": "rau_model_term_count", "object": str(denom["model_term_count"])},
        {"subject": subj, "predicate": "rau_borrowed_count", "object": str(denom["classified_borrowed_count"])},
        {"subject": subj, "predicate": "rau_coined_count", "object": str(denom["classified_coined_count"])},
        {"subject": subj, "predicate": "rau_unknown_count", "object": str(denom["classified_unknown_count"])},
        {"subject": subj, "predicate": "rau_overlap_count", "object": str(denom["overlap_conflict_count"])},
        {"subject": subj, "predicate": "rau_derived_overlap_count", "object": str(denom["derived_overlap_count"])},
        {"subject": subj, "predicate": "rau_specialist_reach_count", "object": str(denom["specialist_reach_count"])},
        {"subject": subj, "predicate": "rau_semantic_drift_count", "object": str(denom["semantic_drift_count"])},
        {"subject": subj, "predicate": "rau_policy_hash", "object": str(rep["policy_hash"])},
        {"subject": subj, "predicate": "rau_absence_claimable", "object": "false"},
    ]
    for cid in rep["flagged_coined_ids"]:
        triples.append({"subject": subj, "predicate": "rau_flagged_coined", "object": cid})
    for srid in rep["unjustified_specialist_reach_ids"]:
        triples.append({"subject": subj, "predicate": "rau_unjustified_specialist_reach", "object": srid})
    for bdid in rep["silent_drift_ids"]:
        triples.append({"subject": subj, "predicate": "rau_silent_drift", "object": bdid})
    for r in rep["refusals"]:
        triples.append({"subject": subj, "predicate": "rau_refusal", "object": r})
    for ov in rep["overlap_audits"]:
        triples.append({"subject": subj, "predicate": "rau_overlap_kind", "object": ov["kind"]})
    return {
        "schema": "compose_core.reuse_audit_kg_triples/1",
        "run_id": rep["run_id"],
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
        "run_id": rep["run_id"],
        "verdict": rep["verdict"],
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
    chk = verify_reuse_audit_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "portal_hub")
    base["complete_reuse_gate_passed"] = bool(chk["source_binding_verified"] and rep["verdict"] == "reuse_audit_complete_verified")
    base["classified_borrowed_count"] = rep["denominator"]["classified_borrowed_count"]
    base["classified_coined_count"] = rep["denominator"]["classified_coined_count"]
    base["classified_unknown_count"] = rep["denominator"]["classified_unknown_count"]
    return base


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_reuse_audit_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "model_gateway")
    base["must_surface_overlap_notice"] = bool(rep["overlap_audits"] or rep["derived_overlaps"])
    base["must_surface_coined_flag"] = bool(rep["flagged_coined_ids"])
    base["must_quarantine_unverified"] = bool(
        not chk["source_binding_verified"]
        or rep["verdict"] in ("blocked_reuse_audit_violation", "unknown_incomplete", "unknown_unverified_no_conflicts", "unknown_empty_audit", "unknown_stale_audit", "unknown_polarity")
    )
    return base


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    chk = verify_reuse_audit_report(report, verify_source=verify_source)
    rep = chk["report"]
    base = _base_projection(chk, "policy_compile")
    base["policy_hash"] = rep["policy_hash"]
    base["policy_defaulted"] = rep["policy_defaulted"]
    base["refusal_count"] = len(rep["refusals"])
    base["silent_drift_count"] = len(rep["silent_drift_ids"])
    base["unjustified_specialist_reach_count"] = len(rep["unjustified_specialist_reach_ids"])
    base["secret_shape_hit_count"] = len(rep["secret_shape_hits"])
    return base
