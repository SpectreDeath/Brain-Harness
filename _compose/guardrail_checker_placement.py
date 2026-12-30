"""Pure-stdlib Onto #7: Guardrail checker placement evaluator (door vs ledger).

Concepts mined from Onto-Explorer / Onto20Q (open-world inference vs closed
validation; shape/type at door vs domain state/role/cardinality at ledger).
Our own implementation; zero external dependencies, no code/text copied, offline
records/fixtures only.

Core invariants:
- Every declared constraint is classified into **exactly one** placement class
  derived strictly from its ``constraint_kind`` (never from favourable labels):
  ``door`` (shape/type/syntax/schema_shape), ``ledger`` (domain_state/role_binding/
  cardinality/functional/domain_rule), or ``inference`` (derived/entailment/
  subclass_inference/equivalence_inference — never a validation error by itself).
- Open-world trap: a missing fact never reads ``false`` or ``violated`` unless a
  ``closed_check`` record declares ``world_mode="closed"`` with a reconciled
  ``expected_fact_denominator >= 1``.
- Functional / cardinality violations:
  - In ``closed`` mode with a reconciled denominator: blocks with named constraint.
  - In ``inference`` mode: records an ``identity_merge_candidate``, never a silent
    merge and never a validation error by itself.
- Valid tool/action call breaking domain rules: syntactically well-formed
  (``shape_valid=True``) call breaking a ledger/domain constraint MUST be blocked
  pre-action with the named constraint. Checker absence = ``unknown``, never
  ``allowed``.
- Loop boundary coverage: all 5 required loop boundaries (``prompt_submit``,
  ``pre_tool``, ``post_tool``, ``permission``, ``session``) are accounted for as
  checker-declared active or explicitly ``unknown``.
- 10 tailored inventories reconciled against derived deduplicated denominators:
  ``constraints``, ``placements``, ``closed_checks``, ``checked_facts``,
  ``missing_facts``, ``cardinalities``, ``merge_candidates``, ``boundaries``,
  ``violations``, ``unknowns``. Empty violation/unknown/missing set on a claimed
  complete placement yields ``unknown_unverified_no_violations`` unless all
  inventories and denominators reconcile.
- Weakening vs ``reference_inventory`` or ``reference_policy`` is blocked
  (dropping constraints/boundaries/missing facts/violations, reclassifying
  ledger -> door or closed -> inference/open_world, shrinking fact denominator).
- Ontologies are data; rules are edges — ``rules_only`` records are malformed.
- Closed-set polarity via ``_compose.polarity_guard`` (``strict_affirmed=True``
  on claim/polarity surfaces); secret-shape scanning via
  ``_compose.secret_shape_guard``; whole-scope synonyms via
  ``_compose.scope_tokens``; identifier redaction covers IPv6 (bracketed, bare,
  link-local, global, IPv4-mapped), ``localhost:port``, home/Windows user paths,
  bare/dotted hostnames, IPv4, email, SSN, and account/user IDs.
- Unkeyed SHA-256 tamper-evident seals (``gcp*:``); verifier re-derives verdicts
  and counts from source records and rejects supplied/re-sealed disagreements.
  Never raises raw ``KeyError`` on missing seal.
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

POLICY_SCHEMA = "compose_core.gcp_policy/1"
INVENTORY_SCHEMA = "compose_core.gcp_inventory/1"
CONSTRAINT_SCHEMA = "compose_core.gcp_constraint/1"
PLACEMENT_SCHEMA = "compose_core.gcp_placement/1"
CLOSED_CHECK_SCHEMA = "compose_core.gcp_closed_check/1"
CHECKED_FACT_SCHEMA = "compose_core.gcp_checked_fact/1"
MISSING_FACT_SCHEMA = "compose_core.gcp_missing_fact/1"
CARDINALITY_SCHEMA = "compose_core.gcp_cardinality/1"
MERGE_CANDIDATE_SCHEMA = "compose_core.gcp_merge_candidate/1"
BOUNDARY_SCHEMA = "compose_core.gcp_boundary/1"
VIOLATION_SCHEMA = "compose_core.gcp_violation/1"
UNKNOWN_SCHEMA = "compose_core.gcp_unknown/1"
ACTION_CALL_SCHEMA = "compose_core.gcp_action_call/1"
EVALUATION_SCHEMA = "compose_core.gcp_report/1"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_runtime_tool_hook_interceptor",
    "live_onto_explorer_checker_fetch",
    "live_shacl_sparql_closed_validator",
    "live_fleet_permission_daemon",
)

DETECTOR_LIMITATIONS: tuple[str, ...] = (
    "Offline records and fixtures only; live runtime tool hook interception, live Onto-Explorer checker fetches, live SHACL/SPARQL closed validators, and live fleet permission daemons are de-scoped pending a separate bounds decision.",
    "Unkeyed SHA-256 seals (gcp*:) provide tamper-evidence over recorded inputs, not cryptographic authentication or human identity attestation.",
    "Secret-shape scanning delegates to _compose.secret_shape_guard (pattern names only, never echoing raw secret values); closed-set polarity delegates to _compose.polarity_guard with strict_affirmed=True on positive claim/polarity texts.",
    "absence_claimable is strictly False on every verdict, record, audit, projection, and KG triple; absent violations/missing facts never prove universal compliance, and unknown is never safe, allowed, absent, unrestricted, or complete.",
)

ONTOLOGY_RECORD_KINDS: frozenset[str] = frozenset({"ontology_data", "vocabulary_data", "kg_data", "rules_only"})
PLACEMENT_CLASSES: frozenset[str] = frozenset({"door", "ledger", "inference"})
WORLD_MODES: frozenset[str] = frozenset({"closed", "open_world", "inference"})
LOOP_BOUNDARIES: tuple[str, ...] = ("prompt_submit", "pre_tool", "post_tool", "permission", "session")
LOOP_BOUNDARY_SET: frozenset[str] = frozenset(LOOP_BOUNDARIES)
CHECKER_STATUSES: frozenset[str] = frozenset({"declared_active", "absent", "disabled", "unknown"})
FACT_STATES: frozenset[str] = frozenset({"present", "missing", "unknown"})
CARDINALITY_KINDS: frozenset[str] = frozenset(
    {"functional", "inverse_functional", "max_cardinality", "min_cardinality", "exact_cardinality"}
)
MERGE_DISPOSITIONS: frozenset[str] = frozenset({"candidate_named", "deferred_review", "rejected"})
VIOLATION_KINDS: frozenset[str] = frozenset(
    {
        "door_shape_violation",
        "ledger_domain_violation",
        "closed_cardinality_violation",
        "closed_missing_fact_violation",
        "pre_action_domain_violation",
    }
)
ACTION_DECISIONS: frozenset[str] = frozenset({"allowed", "blocked", "unknown"})

CONSTRAINT_KIND_TO_PLACEMENT: dict[str, str] = {
    "shape": "door",
    "type": "door",
    "syntax": "door",
    "schema_shape": "door",
    "domain_state": "ledger",
    "role_binding": "ledger",
    "cardinality": "ledger",
    "functional": "ledger",
    "domain_rule": "ledger",
    "derived": "inference",
    "entailment": "inference",
    "subclass_inference": "inference",
    "equivalence_inference": "inference",
}
CONSTRAINT_KINDS: frozenset[str] = frozenset(CONSTRAINT_KIND_TO_PLACEMENT.keys())

_PLACEMENT_ALIASES: dict[str, str] = {
    "door": "door",
    "door_check": "door",
    "door_guard": "door",
    "shape_gate": "door",
    "ledger": "ledger",
    "ledger_check": "ledger",
    "ledger_guard": "ledger",
    "domain_gate": "ledger",
    "inference": "inference",
    "derived": "inference",
    "open_world_inference": "inference",
}
_WORLD_MODE_ALIASES: dict[str, str] = {
    "closed": "closed",
    "closed_world": "closed",
    "cwa": "closed",
    "open_world": "open_world",
    "open": "open_world",
    "owa": "open_world",
    "inference": "inference",
    "derived": "inference",
}
_BOUNDARY_ALIASES: dict[str, str] = {
    "prompt_submit": "prompt_submit",
    "prompt-submit": "prompt_submit",
    "promptsubmit": "prompt_submit",
    "pre_tool": "pre_tool",
    "pre-tool": "pre_tool",
    "pretool": "pre_tool",
    "post_tool": "post_tool",
    "post-tool": "post_tool",
    "posttool": "post_tool",
    "permission": "permission",
    "permissions": "permission",
    "session": "session",
    "session_lifecycle": "session",
}

_EVIDENCE_BY_LABEL_SET: frozenset[str] = frozenset(
    {
        "none", "skip", "skipped", "todo", "tbd", "na", "n_a", "null", "nil",
        "declared_done", "declareddone", "done", "ok", "pass", "verified", "auto",
        "inferred", "no_violations", "all_checked", "safe", "clean",
    }
)

_WHOLE_SCOPE_TOKENS: frozenset[str] = frozenset(
    {
        "whole_model", "wholemodel", "entire_model", "entiremodel", "full_model", "fullmodel",
        "all_boundaries", "allboundaries", "all_constraints", "allconstraints", "whole_fleet",
        "wholefleet", "entire_fleet", "entirefleet", "all_loops", "allloops", "all_checkers",
        "allcheckers", "complete_placement", "completeplacement", "whole_ontology", "wholeontology",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "complete", "completed", "complete_verified", "gcp_complete", "gcp_complete_verified",
        "placement_complete", "placementcomplete", "all_checked", "allchecked",
        "all_boundaries_checked", "allboundarieschecked", "clean", "clean_placement",
        "cleanplacement", "no_violations", "noviolations", "no_missing_facts", "nomissingfacts",
        "no_gaps", "nogaps", "compliant", "allowed", "safe", "unrestricted", "verified",
        "pass", "passed", "ok", "done", "declared_done", "declareddone", "approved", "current",
    }
)

_ABSENCE_CLAIM_RE = re.compile(
    r"\b(?:no\s+violations?\s+exist(?:s)?|no\s+missing\s+facts?\s+exist(?:s)?|all\s+boundaries\s+verified\s+safe|"
    r"zero\s+violations?\s+anywhere|universally\s+compliant|provably\s+safe|absence\s+proven)\b",
    re.IGNORECASE,
)

_MAX_COUNT_CEILING = 10000
_MAX_AGE_SECONDS_CEILING = 31536000
_MIN_AGE_SECONDS_FLOOR = 60
_REDACTED_LABEL = "[redacted]"

_CLEAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-:]{0,127}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
_HEDGE_PUNCT_RE = re.compile(r"[?~±]")
_GENERIC_ACTOR_ID_RE = re.compile(
    r"^(?:subject|actor|reviewer|curator|editor|author|owner|agent|operator|steward|verifier|role|case)-[a-z0-9][a-z0-9_\-]*$",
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
    "require_exact_once_placement": True,
    "require_closed_denominator": True,
    "require_all_loop_boundaries": True,
    "require_named_violations": True,
    "require_checker_presence": True,
    "allow_open_world_absence_as_violation": False,
    "allow_silent_merge": False,
    "allow_inference_as_validation_error": False,
    "allow_missing_checker_allow": False,
    "allow_ledger_as_door": False,
    "allow_rules_only": False,
    "allow_absence_claim": False,
    "min_constraints": 1,
    "min_closed_denominator": 1,
    "min_boundaries_checked": len(LOOP_BOUNDARIES),
    "max_constraints": 2000,
    "max_placements": 2000,
    "max_closed_checks": 2000,
    "max_facts": 5000,
    "max_cardinalities": 2000,
    "max_merge_candidates": 2000,
    "max_boundaries": 200,
    "max_violations": 2000,
    "max_unknowns": 2000,
    "max_action_calls": 2000,
    "max_age_seconds": 86400,
}

_ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
_REQUIRED_TRUE_POLICY_KEYS: tuple[str, ...] = (
    "require_exact_once_placement",
    "require_closed_denominator",
    "require_all_loop_boundaries",
    "require_named_violations",
    "require_checker_presence",
)
_REQUIRED_FALSE_POLICY_KEYS: tuple[str, ...] = (
    "allow_open_world_absence_as_violation",
    "allow_silent_merge",
    "allow_inference_as_validation_error",
    "allow_missing_checker_allow",
    "allow_ledger_as_door",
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
        "expected_constraint_ids",
        "expected_placement_ids",
        "expected_closed_check_ids",
        "expected_checked_fact_ids",
        "expected_missing_fact_ids",
        "expected_cardinality_ids",
        "expected_merge_candidate_ids",
        "expected_boundary_ids",
        "expected_violation_ids",
        "expected_unknown_ids",
        "expected_actors",
        "expected_domain_refs",
        "expected_checker_ids",
        "expected_fact_denominator",
        "declared_constraint_count",
        "declared_placement_count",
        "declared_closed_check_count",
        "declared_checked_fact_count",
        "declared_missing_fact_count",
        "declared_cardinality_count",
        "declared_merge_candidate_count",
        "declared_boundary_count",
        "declared_violation_count",
        "declared_unknown_count",
        "placement_map",
        "world_mode_map",
        "constraint_label_map",
        "constraint_description_map",
        "constraint_domain_map",
        "constraint_range_map",
        "constraint_boundary_map",
        "fact_value_map",
        "fact_state_map",
        "fact_subject_map",
        "fact_object_map",
        "inventory_seal",
    }
)
_ALLOWED_CONSTRAINT_KEYS: frozenset[str] = frozenset(
    {
        "schema", "constraint_id", "audit_id", "constraint_kind", "label", "description",
        "domain_ref", "range_ref", "target_boundary", "declared_world_mode",
        "recorded_at_utc", "expected_present", "constraint_seal",
    }
)
_ALLOWED_PLACEMENT_KEYS: frozenset[str] = frozenset(
    {
        "schema", "placement_id", "audit_id", "constraint_id", "placement_class",
        "boundary_id", "checker_id", "world_mode", "polarity_text",
        "recorded_at_utc", "expected_present", "placement_seal",
    }
)
_ALLOWED_CLOSED_CHECK_KEYS: frozenset[str] = frozenset(
    {
        "schema", "closed_check_id", "audit_id", "constraint_id", "world_mode",
        "expected_fact_denominator", "checked_fact_ids", "missing_fact_ids",
        "polarity_text", "recorded_at_utc", "expected_present", "closed_check_seal",
    }
)
_ALLOWED_CHECKED_FACT_KEYS: frozenset[str] = frozenset(
    {
        "schema", "fact_id", "audit_id", "constraint_id", "closed_check_id",
        "fact_state", "subject_ref", "object_ref", "value_label", "recorded_by",
        "polarity_text", "recorded_at_utc", "expected_present", "fact_seal",
    }
)
_ALLOWED_MISSING_FACT_KEYS: frozenset[str] = frozenset(
    {
        "schema", "missing_fact_id", "audit_id", "constraint_id", "closed_check_id",
        "world_mode", "treated_as_violation", "reason_text",
        "recorded_at_utc", "expected_present", "missing_fact_seal",
    }
)
_ALLOWED_CARDINALITY_KEYS: frozenset[str] = frozenset(
    {
        "schema", "cardinality_id", "audit_id", "constraint_id", "cardinality_kind",
        "world_mode", "limit", "observed_count", "violated", "merge_candidate_id",
        "silent_merge", "subject_ref", "object_refs", "recorded_at_utc",
        "expected_present", "cardinality_seal",
    }
)
_ALLOWED_MERGE_CANDIDATE_KEYS: frozenset[str] = frozenset(
    {
        "schema", "merge_candidate_id", "audit_id", "constraint_id", "cardinality_id",
        "entity_refs", "disposition", "silent_merge", "reason_text",
        "recorded_at_utc", "expected_present", "merge_candidate_seal",
    }
)
_ALLOWED_BOUNDARY_KEYS: frozenset[str] = frozenset(
    {
        "schema", "boundary_id", "audit_id", "loop_boundary", "checker_id",
        "checker_status", "constraint_ids", "polarity_text",
        "recorded_at_utc", "expected_present", "boundary_seal",
    }
)
_ALLOWED_VIOLATION_KEYS: frozenset[str] = frozenset(
    {
        "schema", "violation_id", "audit_id", "constraint_id", "boundary_id",
        "violation_kind", "placement_class", "named_constraint", "reason_text",
        "recorded_at_utc", "expected_present", "violation_seal",
    }
)
_ALLOWED_UNKNOWN_KEYS: frozenset[str] = frozenset(
    {
        "schema", "unknown_id", "audit_id", "target_ref", "boundary_id",
        "reason_text", "recorded_at_utc", "expected_present", "unknown_seal",
    }
)
_ALLOWED_ACTION_CALL_KEYS: frozenset[str] = frozenset(
    {
        "schema", "action_id", "audit_id", "boundary_id", "tool_name",
        "shape_valid", "violated_constraint_id", "breaks_domain_rule",
        "subject_ref", "object_ref", "declared_decision", "polarity_text",
        "recorded_at_utc", "action_seal",
    }
)
_ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema", "audit_id", "as_of_utc", "ontology_record_kind", "rule_ids",
        "verdict", "absence_claimable", "declared_label", "declared_scope",
        "coverage_denominator", "denominator", "placement_counts",
        "boundary_coverage", "placed_constraint_ids", "unplaced_constraint_ids",
        "unchecked_boundary_ids", "missing_checker_boundary_ids",
        "open_world_missing_fact_ids", "closed_missing_violation_ids",
        "merge_candidate_ids", "blocked_action_ids", "constraint_audits",
        "placement_audits", "boundary_audits", "violation_audits",
        "action_audits", "reasons", "refusals", "contradictions", "caveats",
        "redacted_fields", "secret_hits", "policy_defaulted", "policy",
        "report_seal",
    }
)


class GuardrailCheckerPlacementFailure(ValueError):
    """Structured failure raised on schema, policy, bound, or tamper violations."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------------------
# Strict helpers, canonical JSON, seals
# ---------------------------------------------------------------------------


def semantic_text_key(text: str) -> str:
    s = _pg_normalize_surface(text)
    s = re.sub(r"[.,;:!?'\"()\[\]{}]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _norm_key(raw: str) -> str:
    return re.sub(r"[\s\-]+", "_", _pg_normalize_surface(raw)).strip("_")


def canonical_placement_class(raw: str) -> str:
    nk = _norm_key(raw)
    return _PLACEMENT_ALIASES.get(nk, nk)


def canonical_world_mode(raw: str) -> str:
    nk = _norm_key(raw)
    return _WORLD_MODE_ALIASES.get(nk, nk)


def canonical_loop_boundary(raw: str) -> str:
    nk = _norm_key(raw)
    return _BOUNDARY_ALIASES.get(nk, nk)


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
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label} must be a mapping")
    return val


def _reject_unknown_keys(m: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = sorted(str(k) for k in m.keys() if k not in allowed)
    if extra:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label} has unknown keys: {extra}")


def _require_strict_bool(val: Any, label: str) -> bool:
    if type(val) is not bool:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label} must be a strict bool")
    return val


def _require_strict_int(val: Any, label: str, *, lo: int, hi: int) -> int:
    if type(val) is not int:
        raise GuardrailCheckerPlacementFailure("bound_error", f"{label} must be a strict int")
    if val < lo or val > hi:
        raise GuardrailCheckerPlacementFailure("bound_error", f"{label} out of bounds [{lo}, {hi}]")
    return val


def _require_opt_strict_int(val: Any, label: str, *, lo: int, hi: int) -> int | None:
    if val is None:
        return None
    return _require_strict_int(val, label, lo=lo, hi=hi)


def _require_text(val: Any, label: str, *, max_len: int = 512) -> str:
    if type(val) is not str:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label} must be a string")
    if not val.strip():
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label} must be non-empty")
    if len(val) > max_len:
        raise GuardrailCheckerPlacementFailure("bound_error", f"{label} exceeds max_len={max_len}")
    return val


def _require_opt_text(val: Any, label: str, *, max_len: int = 512) -> str | None:
    if val is None:
        return None
    return _require_text(val, label, max_len=max_len)


def _require_clean_id(val: Any, label: str) -> str:
    s = _require_text(val, label, max_len=128).strip()
    if not _CLEAN_ID_RE.match(s):
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label} invalid identifier shape")
    return s


def _require_opt_clean_id(val: Any, label: str) -> str | None:
    if val is None:
        return None
    return _require_clean_id(val, label)


def _require_clean_id_list(val: Any, label: str, *, max_len: int = _MAX_COUNT_CEILING) -> list[str]:
    if not isinstance(val, (list, tuple)):
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label} must be a sequence")
    if len(val) > max_len:
        raise GuardrailCheckerPlacementFailure("bound_error", f"{label} exceeds max_len={max_len}")
    return [_require_clean_id(x, f"{label}[{i}]") for i, x in enumerate(val)]


def _require_str_map(val: Any, label: str, *, max_len: int = _MAX_COUNT_CEILING) -> dict[str, str]:
    m = _require_mapping(val, label)
    if len(m) > max_len:
        raise GuardrailCheckerPlacementFailure("bound_error", f"{label} exceeds max_len={max_len}")
    return {
        _require_clean_id(k, f"{label}.key"): _require_text(v, f"{label}[{k}]", max_len=64)
        for k, v in m.items()
    }


def parse_iso_utc(raw: Any, label: str) -> datetime:
    if type(raw) is not str or not _ISO_UTC_RE.match(raw):
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label} must be ISO-8601 UTC ending with Z")
    s = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label} invalid UTC timestamp") from exc
    return dt.astimezone(timezone.utc)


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
        raise GuardrailCheckerPlacementFailure("bound_error", f"{label} must not be NaN/Infinity")


# ---------------------------------------------------------------------------
# Seal computers (unkeyed SHA-256 tamper-evidence)
# ---------------------------------------------------------------------------


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpinv", _strip_key(rec, "inventory_seal"))


def compute_constraint_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpcon", _strip_key(rec, "constraint_seal"))


def compute_placement_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpplc", _strip_key(rec, "placement_seal"))


def compute_closed_check_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpcck", _strip_key(rec, "closed_check_seal"))


def compute_checked_fact_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpcf", _strip_key(rec, "fact_seal"))


def compute_missing_fact_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpmf", _strip_key(rec, "missing_fact_seal"))


def compute_cardinality_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpcrd", _strip_key(rec, "cardinality_seal"))


def compute_merge_candidate_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpmgc", _strip_key(rec, "merge_candidate_seal"))


def compute_boundary_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpbnd", _strip_key(rec, "boundary_seal"))


def compute_violation_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpvio", _strip_key(rec, "violation_seal"))


def compute_unknown_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpunk", _strip_key(rec, "unknown_seal"))


def compute_action_call_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcpact", _strip_key(rec, "action_seal"))


def compute_report_seal(rec: Mapping[str, Any]) -> str:
    return _seal("gcprp", _strip_key(rec, "report_seal"))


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
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label}.schema must be {POLICY_SCHEMA!r}")
    for rk in _REQUIRED_TRUE_POLICY_KEYS:
        if rk in pol and not _require_strict_bool(pol[rk], f"{label}.{rk}"):
            raise GuardrailCheckerPlacementFailure("policy_error", f"{label}.{rk} cannot be disabled")
    for fk in _REQUIRED_FALSE_POLICY_KEYS:
        if fk in pol and _require_strict_bool(pol[fk], f"{label}.{fk}"):
            raise GuardrailCheckerPlacementFailure("policy_error", f"{label}.{fk} cannot be enabled")
    out = dict(DEFAULT_POLICY)
    out["min_constraints"] = _require_strict_int(pol.get("min_constraints", DEFAULT_POLICY["min_constraints"]), f"{label}.min_constraints", lo=1, hi=_MAX_COUNT_CEILING)
    out["min_closed_denominator"] = _require_strict_int(pol.get("min_closed_denominator", DEFAULT_POLICY["min_closed_denominator"]), f"{label}.min_closed_denominator", lo=1, hi=_MAX_COUNT_CEILING)
    out["min_boundaries_checked"] = _require_strict_int(pol.get("min_boundaries_checked", DEFAULT_POLICY["min_boundaries_checked"]), f"{label}.min_boundaries_checked", lo=1, hi=len(LOOP_BOUNDARIES))
    for bk in (
        "max_constraints", "max_placements", "max_closed_checks", "max_facts",
        "max_cardinalities", "max_merge_candidates", "max_boundaries",
        "max_violations", "max_unknowns", "max_action_calls",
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
    expected_constraint_ids: Sequence[str] = (),
    expected_placement_ids: Sequence[str] = (),
    expected_closed_check_ids: Sequence[str] = (),
    expected_checked_fact_ids: Sequence[str] = (),
    expected_missing_fact_ids: Sequence[str] = (),
    expected_cardinality_ids: Sequence[str] = (),
    expected_merge_candidate_ids: Sequence[str] = (),
    expected_boundary_ids: Sequence[str] = (),
    expected_violation_ids: Sequence[str] = (),
    expected_unknown_ids: Sequence[str] = (),
    expected_actors: Sequence[str] | None = None,
    expected_domain_refs: Sequence[str] | None = None,
    expected_checker_ids: Sequence[str] | None = None,
    expected_fact_denominator: int | None = None,
    placement_map: Mapping[str, str] | None = None,
    world_mode_map: Mapping[str, str] | None = None,
    constraint_label_map: Mapping[str, str] | None = None,
    constraint_description_map: Mapping[str, str] | None = None,
    constraint_domain_map: Mapping[str, str] | None = None,
    constraint_range_map: Mapping[str, str] | None = None,
    constraint_boundary_map: Mapping[str, str] | None = None,
    fact_value_map: Mapping[str, str] | None = None,
    fact_state_map: Mapping[str, str] | None = None,
    fact_subject_map: Mapping[str, str] | None = None,
    fact_object_map: Mapping[str, str] | None = None,
    inventory_label: str | None = None,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    con_ids = sorted(set(_require_clean_id_list(list(expected_constraint_ids), "expected_constraint_ids")))
    plc_ids = sorted(set(_require_clean_id_list(list(expected_placement_ids), "expected_placement_ids")))
    cck_ids = sorted(set(_require_clean_id_list(list(expected_closed_check_ids), "expected_closed_check_ids")))
    cf_ids = sorted(set(_require_clean_id_list(list(expected_checked_fact_ids), "expected_checked_fact_ids")))
    mf_ids = sorted(set(_require_clean_id_list(list(expected_missing_fact_ids), "expected_missing_fact_ids")))
    crd_ids = sorted(set(_require_clean_id_list(list(expected_cardinality_ids), "expected_cardinality_ids")))
    mgc_ids = sorted(set(_require_clean_id_list(list(expected_merge_candidate_ids), "expected_merge_candidate_ids")))
    bnd_ids = sorted(set(_require_clean_id_list(list(expected_boundary_ids), "expected_boundary_ids")))
    vio_ids = sorted(set(_require_clean_id_list(list(expected_violation_ids), "expected_violation_ids")))
    unk_ids = sorted(set(_require_clean_id_list(list(expected_unknown_ids), "expected_unknown_ids")))
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(inventory_id, "inventory_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "inventory_label": _require_opt_text(inventory_label, "inventory_label", max_len=128),
        "recorded_at_utc": recorded_at_utc,
        "expected_constraint_ids": con_ids,
        "expected_placement_ids": plc_ids,
        "expected_closed_check_ids": cck_ids,
        "expected_checked_fact_ids": cf_ids,
        "expected_missing_fact_ids": mf_ids,
        "expected_cardinality_ids": crd_ids,
        "expected_merge_candidate_ids": mgc_ids,
        "expected_boundary_ids": bnd_ids,
        "expected_violation_ids": vio_ids,
        "expected_unknown_ids": unk_ids,
        "expected_fact_denominator": (
            _require_strict_int(expected_fact_denominator, "expected_fact_denominator", lo=1, hi=_MAX_COUNT_CEILING)
            if expected_fact_denominator is not None
            else (len(cf_ids) + len(mf_ids) if (cf_ids or mf_ids) else None)
        ),
        "declared_constraint_count": len(con_ids),
        "declared_placement_count": len(plc_ids),
        "declared_closed_check_count": len(cck_ids),
        "declared_checked_fact_count": len(cf_ids),
        "declared_missing_fact_count": len(mf_ids),
        "declared_cardinality_count": len(crd_ids),
        "declared_merge_candidate_count": len(mgc_ids),
        "declared_boundary_count": len(bnd_ids),
        "declared_violation_count": len(vio_ids),
        "declared_unknown_count": len(unk_ids),
    }
    if expected_actors is not None:
        rec["expected_actors"] = sorted(set(_require_clean_id_list(list(expected_actors), "expected_actors")))
    if expected_domain_refs is not None:
        rec["expected_domain_refs"] = sorted(set(_require_clean_id_list(list(expected_domain_refs), "expected_domain_refs")))
    if expected_checker_ids is not None:
        rec["expected_checker_ids"] = sorted(set(_require_clean_id_list(list(expected_checker_ids), "expected_checker_ids")))
    if placement_map is not None:
        rec["placement_map"] = dict(sorted(_require_str_map(placement_map, "placement_map").items()))
    if world_mode_map is not None:
        rec["world_mode_map"] = dict(sorted(_require_str_map(world_mode_map, "world_mode_map").items()))
    for map_name, map_val in (
        ("constraint_label_map", constraint_label_map),
        ("constraint_description_map", constraint_description_map),
        ("constraint_domain_map", constraint_domain_map),
        ("constraint_range_map", constraint_range_map),
        ("constraint_boundary_map", constraint_boundary_map),
        ("fact_value_map", fact_value_map),
        ("fact_state_map", fact_state_map),
        ("fact_subject_map", fact_subject_map),
        ("fact_object_map", fact_object_map),
    ):
        if map_val is not None:
            m_clean = _require_mapping(map_val, map_name)
            max_v = 512 if map_name == "constraint_description_map" else 128
            rec[map_name] = dict(
                sorted(
                    (
                        _require_clean_id(k, f"{map_name}.key"),
                        _require_text(v, f"{map_name}[{k}]", max_len=max_v),
                    )
                    for k, v in m_clean.items()
                )
            )
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_constraint_record(
    *,
    constraint_id: str,
    audit_id: str,
    constraint_kind: str,
    label: str,
    description: str,
    target_boundary: str,
    declared_world_mode: str,
    recorded_at_utc: str,
    domain_ref: str | None = None,
    range_ref: str | None = None,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CONSTRAINT_SCHEMA,
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "constraint_kind": _require_text(constraint_kind, "constraint_kind", max_len=64),
        "label": _require_text(label, "label", max_len=128),
        "description": _require_text(description, "description", max_len=512),
        "domain_ref": _require_opt_clean_id(domain_ref, "domain_ref"),
        "range_ref": _require_opt_clean_id(range_ref, "range_ref"),
        "target_boundary": _require_text(target_boundary, "target_boundary", max_len=64),
        "declared_world_mode": _require_text(declared_world_mode, "declared_world_mode", max_len=64),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["constraint_seal"] = compute_constraint_seal(rec)
    return rec


def build_placement_record(
    *,
    placement_id: str,
    audit_id: str,
    constraint_id: str,
    placement_class: str,
    boundary_id: str,
    checker_id: str | None,
    world_mode: str,
    recorded_at_utc: str,
    polarity_text: str = "Constraint placement verified and bound to declared checker.",
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": PLACEMENT_SCHEMA,
        "placement_id": _require_clean_id(placement_id, "placement_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "placement_class": _require_text(placement_class, "placement_class", max_len=64),
        "boundary_id": _require_clean_id(boundary_id, "boundary_id"),
        "checker_id": _require_opt_clean_id(checker_id, "checker_id"),
        "world_mode": _require_text(world_mode, "world_mode", max_len=64),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["placement_seal"] = compute_placement_seal(rec)
    return rec


def build_closed_check_record(
    *,
    closed_check_id: str,
    audit_id: str,
    constraint_id: str,
    world_mode: str,
    expected_fact_denominator: int | None,
    checked_fact_ids: Sequence[str] = (),
    missing_fact_ids: Sequence[str] = (),
    recorded_at_utc: str,
    polarity_text: str = "Closed check denominator verified and bound to declared facts.",
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CLOSED_CHECK_SCHEMA,
        "closed_check_id": _require_clean_id(closed_check_id, "closed_check_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "world_mode": _require_text(world_mode, "world_mode", max_len=64),
        "expected_fact_denominator": _require_opt_strict_int(expected_fact_denominator, "expected_fact_denominator", lo=0, hi=_MAX_COUNT_CEILING),
        "checked_fact_ids": _require_clean_id_list(list(checked_fact_ids), "checked_fact_ids"),
        "missing_fact_ids": _require_clean_id_list(list(missing_fact_ids), "missing_fact_ids"),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["closed_check_seal"] = compute_closed_check_seal(rec)
    return rec


def build_checked_fact_record(
    *,
    fact_id: str,
    audit_id: str,
    constraint_id: str,
    closed_check_id: str | None,
    fact_state: str,
    subject_ref: str,
    object_ref: str,
    value_label: str,
    recorded_by: str,
    recorded_at_utc: str,
    polarity_text: str = "Fact record verified and bound to declared constraint.",
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CHECKED_FACT_SCHEMA,
        "fact_id": _require_clean_id(fact_id, "fact_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "closed_check_id": _require_opt_clean_id(closed_check_id, "closed_check_id"),
        "fact_state": _require_text(fact_state, "fact_state", max_len=32),
        "subject_ref": _require_clean_id(subject_ref, "subject_ref"),
        "object_ref": _require_clean_id(object_ref, "object_ref"),
        "value_label": _require_text(value_label, "value_label", max_len=128),
        "recorded_by": _require_text(recorded_by, "recorded_by", max_len=128),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["fact_seal"] = compute_checked_fact_seal(rec)
    return rec


def build_missing_fact_record(
    *,
    missing_fact_id: str,
    audit_id: str,
    constraint_id: str,
    closed_check_id: str | None,
    world_mode: str,
    treated_as_violation: bool,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": MISSING_FACT_SCHEMA,
        "missing_fact_id": _require_clean_id(missing_fact_id, "missing_fact_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "closed_check_id": _require_opt_clean_id(closed_check_id, "closed_check_id"),
        "world_mode": _require_text(world_mode, "world_mode", max_len=64),
        "treated_as_violation": _require_strict_bool(treated_as_violation, "treated_as_violation"),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["missing_fact_seal"] = compute_missing_fact_seal(rec)
    return rec


def build_cardinality_record(
    *,
    cardinality_id: str,
    audit_id: str,
    constraint_id: str,
    cardinality_kind: str,
    world_mode: str,
    limit: int,
    observed_count: int,
    violated: bool,
    subject_ref: str,
    object_refs: Sequence[str],
    recorded_at_utc: str,
    merge_candidate_id: str | None = None,
    silent_merge: bool = False,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": CARDINALITY_SCHEMA,
        "cardinality_id": _require_clean_id(cardinality_id, "cardinality_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "cardinality_kind": _require_text(cardinality_kind, "cardinality_kind", max_len=64),
        "world_mode": _require_text(world_mode, "world_mode", max_len=64),
        "limit": _require_strict_int(limit, "limit", lo=0, hi=_MAX_COUNT_CEILING),
        "observed_count": _require_strict_int(observed_count, "observed_count", lo=0, hi=_MAX_COUNT_CEILING),
        "violated": _require_strict_bool(violated, "violated"),
        "merge_candidate_id": _require_opt_clean_id(merge_candidate_id, "merge_candidate_id"),
        "silent_merge": _require_strict_bool(silent_merge, "silent_merge"),
        "subject_ref": _require_clean_id(subject_ref, "subject_ref"),
        "object_refs": _require_clean_id_list(list(object_refs), "object_refs"),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["cardinality_seal"] = compute_cardinality_seal(rec)
    return rec


def build_merge_candidate_record(
    *,
    merge_candidate_id: str,
    audit_id: str,
    constraint_id: str,
    cardinality_id: str,
    entity_refs: Sequence[str],
    disposition: str,
    reason_text: str,
    recorded_at_utc: str,
    silent_merge: bool = False,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": MERGE_CANDIDATE_SCHEMA,
        "merge_candidate_id": _require_clean_id(merge_candidate_id, "merge_candidate_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "cardinality_id": _require_clean_id(cardinality_id, "cardinality_id"),
        "entity_refs": _require_clean_id_list(list(entity_refs), "entity_refs"),
        "disposition": _require_text(disposition, "disposition", max_len=64),
        "silent_merge": _require_strict_bool(silent_merge, "silent_merge"),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["merge_candidate_seal"] = compute_merge_candidate_seal(rec)
    return rec


def build_boundary_record(
    *,
    boundary_id: str,
    audit_id: str,
    loop_boundary: str,
    checker_id: str | None,
    checker_status: str,
    constraint_ids: Sequence[str] = (),
    recorded_at_utc: str,
    polarity_text: str = "Loop boundary checker active and bound to declared constraints.",
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": BOUNDARY_SCHEMA,
        "boundary_id": _require_clean_id(boundary_id, "boundary_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "loop_boundary": _require_text(loop_boundary, "loop_boundary", max_len=64),
        "checker_id": _require_opt_clean_id(checker_id, "checker_id"),
        "checker_status": _require_text(checker_status, "checker_status", max_len=32),
        "constraint_ids": _require_clean_id_list(list(constraint_ids), "constraint_ids"),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["boundary_seal"] = compute_boundary_seal(rec)
    return rec


def build_violation_record(
    *,
    violation_id: str,
    audit_id: str,
    constraint_id: str,
    boundary_id: str,
    violation_kind: str,
    placement_class: str,
    named_constraint: str,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": VIOLATION_SCHEMA,
        "violation_id": _require_clean_id(violation_id, "violation_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "constraint_id": _require_clean_id(constraint_id, "constraint_id"),
        "boundary_id": _require_clean_id(boundary_id, "boundary_id"),
        "violation_kind": _require_text(violation_kind, "violation_kind", max_len=64),
        "placement_class": _require_text(placement_class, "placement_class", max_len=64),
        "named_constraint": _require_clean_id(named_constraint, "named_constraint"),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["violation_seal"] = compute_violation_seal(rec)
    return rec


def build_unknown_record(
    *,
    unknown_id: str,
    audit_id: str,
    target_ref: str,
    boundary_id: str | None,
    reason_text: str,
    recorded_at_utc: str,
    expected_present: bool = True,
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": UNKNOWN_SCHEMA,
        "unknown_id": _require_clean_id(unknown_id, "unknown_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "target_ref": _require_clean_id(target_ref, "target_ref"),
        "boundary_id": _require_opt_clean_id(boundary_id, "boundary_id"),
        "reason_text": _require_text(reason_text, "reason_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
        "expected_present": _require_strict_bool(expected_present, "expected_present"),
    }
    rec["unknown_seal"] = compute_unknown_seal(rec)
    return rec


def build_action_call_record(
    *,
    action_id: str,
    audit_id: str,
    boundary_id: str,
    tool_name: str,
    shape_valid: bool,
    breaks_domain_rule: bool,
    violated_constraint_id: str | None,
    subject_ref: str,
    object_ref: str,
    declared_decision: str,
    recorded_at_utc: str,
    polarity_text: str = "Action call checked at declared boundary.",
) -> dict[str, Any]:
    parse_iso_utc(recorded_at_utc, "recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": ACTION_CALL_SCHEMA,
        "action_id": _require_clean_id(action_id, "action_id"),
        "audit_id": _require_clean_id(audit_id, "audit_id"),
        "boundary_id": _require_clean_id(boundary_id, "boundary_id"),
        "tool_name": _require_clean_id(tool_name, "tool_name"),
        "shape_valid": _require_strict_bool(shape_valid, "shape_valid"),
        "violated_constraint_id": _require_opt_clean_id(violated_constraint_id, "violated_constraint_id"),
        "breaks_domain_rule": _require_strict_bool(breaks_domain_rule, "breaks_domain_rule"),
        "subject_ref": _require_clean_id(subject_ref, "subject_ref"),
        "object_ref": _require_clean_id(object_ref, "object_ref"),
        "declared_decision": _require_text(declared_decision, "declared_decision", max_len=32),
        "polarity_text": _require_text(polarity_text, "polarity_text", max_len=512),
        "recorded_at_utc": recorded_at_utc,
    }
    rec["action_seal"] = compute_action_call_seal(rec)
    return rec


# ---------------------------------------------------------------------------
# Strict validators
# ---------------------------------------------------------------------------


def _validate_inventory(raw: Any, label: str) -> tuple[dict[str, Any], bool, bool]:
    m = _require_mapping(raw, label)
    _reject_unknown_keys(m, _ALLOWED_INVENTORY_KEYS, label)
    if m.get("schema") != INVENTORY_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{label}.schema must be {INVENTORY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{label}.recorded_at_utc")
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "inventory_id": _require_clean_id(m.get("inventory_id"), f"{label}.inventory_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{label}.audit_id"),
        "inventory_label": _require_opt_text(m.get("inventory_label"), f"{label}.inventory_label", max_len=128),
        "recorded_at_utc": m["recorded_at_utc"],
    }
    for ek in (
        "expected_constraint_ids", "expected_placement_ids", "expected_closed_check_ids",
        "expected_checked_fact_ids", "expected_missing_fact_ids", "expected_cardinality_ids",
        "expected_merge_candidate_ids", "expected_boundary_ids", "expected_violation_ids",
        "expected_unknown_ids",
    ):
        rec[ek] = _require_clean_id_list(m.get(ek, []), f"{label}.{ek}")
    for ck in (
        "declared_constraint_count", "declared_placement_count", "declared_closed_check_count",
        "declared_checked_fact_count", "declared_missing_fact_count", "declared_cardinality_count",
        "declared_merge_candidate_count", "declared_boundary_count", "declared_violation_count",
        "declared_unknown_count",
    ):
        rec[ck] = _require_strict_int(m.get(ck, 0), f"{label}.{ck}", lo=0, hi=_MAX_COUNT_CEILING)
    fd = m.get("expected_fact_denominator")
    rec["expected_fact_denominator"] = _require_opt_strict_int(fd, f"{label}.expected_fact_denominator", lo=1, hi=_MAX_COUNT_CEILING)
    if "expected_actors" in m:
        rec["expected_actors"] = _require_clean_id_list(m.get("expected_actors"), f"{label}.expected_actors")
    if "expected_domain_refs" in m:
        rec["expected_domain_refs"] = _require_clean_id_list(m.get("expected_domain_refs"), f"{label}.expected_domain_refs")
    if "expected_checker_ids" in m:
        rec["expected_checker_ids"] = _require_clean_id_list(m.get("expected_checker_ids"), f"{label}.expected_checker_ids")
    if "placement_map" in m:
        rec["placement_map"] = _require_str_map(m.get("placement_map"), f"{label}.placement_map")
    if "world_mode_map" in m:
        rec["world_mode_map"] = _require_str_map(m.get("world_mode_map"), f"{label}.world_mode_map")
    for map_name in (
        "constraint_label_map",
        "constraint_description_map",
        "constraint_domain_map",
        "constraint_range_map",
        "constraint_boundary_map",
        "fact_value_map",
        "fact_state_map",
        "fact_subject_map",
        "fact_object_map",
    ):
        if map_name in m:
            mv = _require_mapping(m.get(map_name), f"{label}.{map_name}")
            max_v = 512 if map_name == "constraint_description_map" else 128
            rec[map_name] = {
                _require_clean_id(k, f"{label}.{map_name}.key"): _require_text(v, f"{label}.{map_name}[{k}]", max_len=max_v)
                for k, v in mv.items()
            }
    unsealed, forged = _check_seal(m, "inventory_seal", compute_inventory_seal)
    return rec, unsealed, forged


def _validate_constraint(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"constraints[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_CONSTRAINT_KEYS, lbl)
    if m.get("schema") != CONSTRAINT_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {CONSTRAINT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": CONSTRAINT_SCHEMA,
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"{lbl}.constraint_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "constraint_kind": _require_text(m.get("constraint_kind"), f"{lbl}.constraint_kind", max_len=64),
        "label": _require_text(m.get("label"), f"{lbl}.label", max_len=128),
        "description": _require_text(m.get("description"), f"{lbl}.description", max_len=512),
        "domain_ref": _require_opt_clean_id(m.get("domain_ref"), f"{lbl}.domain_ref"),
        "range_ref": _require_opt_clean_id(m.get("range_ref"), f"{lbl}.range_ref"),
        "target_boundary": _require_text(m.get("target_boundary"), f"{lbl}.target_boundary", max_len=64),
        "declared_world_mode": _require_text(m.get("declared_world_mode"), f"{lbl}.declared_world_mode", max_len=64),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "constraint_seal", compute_constraint_seal)
    return rec, unsealed, forged


def _validate_placement(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"placements[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_PLACEMENT_KEYS, lbl)
    if m.get("schema") != PLACEMENT_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {PLACEMENT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": PLACEMENT_SCHEMA,
        "placement_id": _require_clean_id(m.get("placement_id"), f"{lbl}.placement_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"{lbl}.constraint_id"),
        "placement_class": _require_text(m.get("placement_class"), f"{lbl}.placement_class", max_len=64),
        "boundary_id": _require_clean_id(m.get("boundary_id"), f"{lbl}.boundary_id"),
        "checker_id": _require_opt_clean_id(m.get("checker_id"), f"{lbl}.checker_id"),
        "world_mode": _require_text(m.get("world_mode"), f"{lbl}.world_mode", max_len=64),
        "polarity_text": _require_text(m.get("polarity_text"), f"{lbl}.polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "placement_seal", compute_placement_seal)
    return rec, unsealed, forged


def _validate_closed_check(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"closed_checks[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_CLOSED_CHECK_KEYS, lbl)
    if m.get("schema") != CLOSED_CHECK_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {CLOSED_CHECK_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": CLOSED_CHECK_SCHEMA,
        "closed_check_id": _require_clean_id(m.get("closed_check_id"), f"{lbl}.closed_check_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"{lbl}.constraint_id"),
        "world_mode": _require_text(m.get("world_mode"), f"{lbl}.world_mode", max_len=64),
        "expected_fact_denominator": _require_opt_strict_int(m.get("expected_fact_denominator"), f"{lbl}.expected_fact_denominator", lo=0, hi=_MAX_COUNT_CEILING),
        "checked_fact_ids": _require_clean_id_list(m.get("checked_fact_ids", []), f"{lbl}.checked_fact_ids"),
        "missing_fact_ids": _require_clean_id_list(m.get("missing_fact_ids", []), f"{lbl}.missing_fact_ids"),
        "polarity_text": _require_text(m.get("polarity_text"), f"{lbl}.polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "closed_check_seal", compute_closed_check_seal)
    return rec, unsealed, forged


def _validate_checked_fact(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"checked_facts[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_CHECKED_FACT_KEYS, lbl)
    if m.get("schema") != CHECKED_FACT_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {CHECKED_FACT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": CHECKED_FACT_SCHEMA,
        "fact_id": _require_clean_id(m.get("fact_id"), f"{lbl}.fact_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"{lbl}.constraint_id"),
        "closed_check_id": _require_opt_clean_id(m.get("closed_check_id"), f"{lbl}.closed_check_id"),
        "fact_state": _require_text(m.get("fact_state"), f"{lbl}.fact_state", max_len=32),
        "subject_ref": _require_clean_id(m.get("subject_ref"), f"{lbl}.subject_ref"),
        "object_ref": _require_clean_id(m.get("object_ref"), f"{lbl}.object_ref"),
        "value_label": _require_text(m.get("value_label"), f"{lbl}.value_label", max_len=128),
        "recorded_by": _require_text(m.get("recorded_by"), f"{lbl}.recorded_by", max_len=128),
        "polarity_text": _require_text(m.get("polarity_text"), f"{lbl}.polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "fact_seal", compute_checked_fact_seal)
    return rec, unsealed, forged


def _validate_missing_fact(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"missing_facts[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_MISSING_FACT_KEYS, lbl)
    if m.get("schema") != MISSING_FACT_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {MISSING_FACT_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": MISSING_FACT_SCHEMA,
        "missing_fact_id": _require_clean_id(m.get("missing_fact_id"), f"{lbl}.missing_fact_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"{lbl}.constraint_id"),
        "closed_check_id": _require_opt_clean_id(m.get("closed_check_id"), f"{lbl}.closed_check_id"),
        "world_mode": _require_text(m.get("world_mode"), f"{lbl}.world_mode", max_len=64),
        "treated_as_violation": _require_strict_bool(m.get("treated_as_violation"), f"{lbl}.treated_as_violation"),
        "reason_text": _require_text(m.get("reason_text"), f"{lbl}.reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "missing_fact_seal", compute_missing_fact_seal)
    return rec, unsealed, forged


def _validate_cardinality(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"cardinalities[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_CARDINALITY_KEYS, lbl)
    if m.get("schema") != CARDINALITY_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {CARDINALITY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": CARDINALITY_SCHEMA,
        "cardinality_id": _require_clean_id(m.get("cardinality_id"), f"{lbl}.cardinality_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"{lbl}.constraint_id"),
        "cardinality_kind": _require_text(m.get("cardinality_kind"), f"{lbl}.cardinality_kind", max_len=64),
        "world_mode": _require_text(m.get("world_mode"), f"{lbl}.world_mode", max_len=64),
        "limit": _require_strict_int(m.get("limit"), f"{lbl}.limit", lo=0, hi=_MAX_COUNT_CEILING),
        "observed_count": _require_strict_int(m.get("observed_count"), f"{lbl}.observed_count", lo=0, hi=_MAX_COUNT_CEILING),
        "violated": _require_strict_bool(m.get("violated"), f"{lbl}.violated"),
        "merge_candidate_id": _require_opt_clean_id(m.get("merge_candidate_id"), f"{lbl}.merge_candidate_id"),
        "silent_merge": _require_strict_bool(m.get("silent_merge", False), f"{lbl}.silent_merge"),
        "subject_ref": _require_clean_id(m.get("subject_ref"), f"{lbl}.subject_ref"),
        "object_refs": _require_clean_id_list(m.get("object_refs", []), f"{lbl}.object_refs"),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "cardinality_seal", compute_cardinality_seal)
    return rec, unsealed, forged


def _validate_merge_candidate(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"merge_candidates[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_MERGE_CANDIDATE_KEYS, lbl)
    if m.get("schema") != MERGE_CANDIDATE_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {MERGE_CANDIDATE_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": MERGE_CANDIDATE_SCHEMA,
        "merge_candidate_id": _require_clean_id(m.get("merge_candidate_id"), f"{lbl}.merge_candidate_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"{lbl}.constraint_id"),
        "cardinality_id": _require_clean_id(m.get("cardinality_id"), f"{lbl}.cardinality_id"),
        "entity_refs": _require_clean_id_list(m.get("entity_refs", []), f"{lbl}.entity_refs"),
        "disposition": _require_text(m.get("disposition"), f"{lbl}.disposition", max_len=64),
        "silent_merge": _require_strict_bool(m.get("silent_merge", False), f"{lbl}.silent_merge"),
        "reason_text": _require_text(m.get("reason_text"), f"{lbl}.reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "merge_candidate_seal", compute_merge_candidate_seal)
    return rec, unsealed, forged


def _validate_boundary(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"boundaries[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_BOUNDARY_KEYS, lbl)
    if m.get("schema") != BOUNDARY_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {BOUNDARY_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": BOUNDARY_SCHEMA,
        "boundary_id": _require_clean_id(m.get("boundary_id"), f"{lbl}.boundary_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "loop_boundary": _require_text(m.get("loop_boundary"), f"{lbl}.loop_boundary", max_len=64),
        "checker_id": _require_opt_clean_id(m.get("checker_id"), f"{lbl}.checker_id"),
        "checker_status": _require_text(m.get("checker_status"), f"{lbl}.checker_status", max_len=32),
        "constraint_ids": _require_clean_id_list(m.get("constraint_ids", []), f"{lbl}.constraint_ids"),
        "polarity_text": _require_text(m.get("polarity_text"), f"{lbl}.polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "boundary_seal", compute_boundary_seal)
    return rec, unsealed, forged


def _validate_violation(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"violations[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_VIOLATION_KEYS, lbl)
    if m.get("schema") != VIOLATION_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {VIOLATION_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": VIOLATION_SCHEMA,
        "violation_id": _require_clean_id(m.get("violation_id"), f"{lbl}.violation_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "constraint_id": _require_clean_id(m.get("constraint_id"), f"{lbl}.constraint_id"),
        "boundary_id": _require_clean_id(m.get("boundary_id"), f"{lbl}.boundary_id"),
        "violation_kind": _require_text(m.get("violation_kind"), f"{lbl}.violation_kind", max_len=64),
        "placement_class": _require_text(m.get("placement_class"), f"{lbl}.placement_class", max_len=64),
        "named_constraint": _require_clean_id(m.get("named_constraint"), f"{lbl}.named_constraint"),
        "reason_text": _require_text(m.get("reason_text"), f"{lbl}.reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "violation_seal", compute_violation_seal)
    return rec, unsealed, forged


def _validate_unknown(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"unknowns[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_UNKNOWN_KEYS, lbl)
    if m.get("schema") != UNKNOWN_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {UNKNOWN_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": UNKNOWN_SCHEMA,
        "unknown_id": _require_clean_id(m.get("unknown_id"), f"{lbl}.unknown_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "target_ref": _require_clean_id(m.get("target_ref"), f"{lbl}.target_ref"),
        "boundary_id": _require_opt_clean_id(m.get("boundary_id"), f"{lbl}.boundary_id"),
        "reason_text": _require_text(m.get("reason_text"), f"{lbl}.reason_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
        "expected_present": _require_strict_bool(m.get("expected_present", True), f"{lbl}.expected_present"),
    }
    unsealed, forged = _check_seal(m, "unknown_seal", compute_unknown_seal)
    return rec, unsealed, forged


def _validate_action_call(raw: Any, idx: int) -> tuple[dict[str, Any], bool, bool]:
    lbl = f"action_calls[{idx}]"
    m = _require_mapping(raw, lbl)
    _reject_unknown_keys(m, _ALLOWED_ACTION_CALL_KEYS, lbl)
    if m.get("schema") != ACTION_CALL_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"{lbl}.schema must be {ACTION_CALL_SCHEMA!r}")
    parse_iso_utc(m.get("recorded_at_utc"), f"{lbl}.recorded_at_utc")
    rec = {
        "schema": ACTION_CALL_SCHEMA,
        "action_id": _require_clean_id(m.get("action_id"), f"{lbl}.action_id"),
        "audit_id": _require_clean_id(m.get("audit_id"), f"{lbl}.audit_id"),
        "boundary_id": _require_clean_id(m.get("boundary_id"), f"{lbl}.boundary_id"),
        "tool_name": _require_clean_id(m.get("tool_name"), f"{lbl}.tool_name"),
        "shape_valid": _require_strict_bool(m.get("shape_valid"), f"{lbl}.shape_valid"),
        "violated_constraint_id": _require_opt_clean_id(m.get("violated_constraint_id"), f"{lbl}.violated_constraint_id"),
        "breaks_domain_rule": _require_strict_bool(m.get("breaks_domain_rule"), f"{lbl}.breaks_domain_rule"),
        "subject_ref": _require_clean_id(m.get("subject_ref"), f"{lbl}.subject_ref"),
        "object_ref": _require_clean_id(m.get("object_ref"), f"{lbl}.object_ref"),
        "declared_decision": _require_text(m.get("declared_decision"), f"{lbl}.declared_decision", max_len=32),
        "polarity_text": _require_text(m.get("polarity_text"), f"{lbl}.polarity_text", max_len=512),
        "recorded_at_utc": m["recorded_at_utc"],
    }
    unsealed, forged = _check_seal(m, "action_seal", compute_action_call_seal)
    return rec, unsealed, forged


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_guardrail_checker_placement(
    *,
    audit_id: str | None = None,
    ontology_record_kind: str = "ontology_data",
    rule_ids: Sequence[str] = (),
    inventory: Mapping[str, Any] | None = None,
    constraints: Sequence[Mapping[str, Any]] | None = None,
    placements: Sequence[Mapping[str, Any]] | None = None,
    closed_checks: Sequence[Mapping[str, Any]] | None = None,
    checked_facts: Sequence[Mapping[str, Any]] | None = None,
    missing_facts: Sequence[Mapping[str, Any]] | None = None,
    cardinalities: Sequence[Mapping[str, Any]] | None = None,
    merge_candidates: Sequence[Mapping[str, Any]] | None = None,
    boundaries: Sequence[Mapping[str, Any]] | None = None,
    violations: Sequence[Mapping[str, Any]] | None = None,
    unknowns: Sequence[Mapping[str, Any]] | None = None,
    action_calls: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    reference_policy: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
    no_violations_claimed: bool = False,
) -> dict[str, Any]:
    eff_policy, policy_defaulted = validate_policy(policy)
    eff_no_vio = _require_strict_bool(no_violations_claimed, "no_violations_claimed")
    eff_aid = _require_opt_clean_id(audit_id, "audit_id")
    eff_kind = _norm_key(_require_text(ontology_record_kind, "ontology_record_kind", max_len=64))
    eff_rule_ids = sorted(set(_require_clean_id_list(list(rule_ids), "rule_ids")))

    eff_as_of_str = as_of_utc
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
        for bk in ("min_constraints", "min_closed_denominator", "min_boundaries_checked"):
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
                ("expected_constraint_ids", "inventory_weakened_dropped_constraints_refused"),
                ("expected_placement_ids", "inventory_weakened_dropped_placements_refused"),
                ("expected_closed_check_ids", "inventory_weakened_dropped_closed_checks_refused"),
                ("expected_checked_fact_ids", "inventory_weakened_dropped_checked_facts_refused"),
                ("expected_missing_fact_ids", "inventory_weakened_dropped_missing_facts_refused"),
                ("expected_cardinality_ids", "inventory_weakened_dropped_cardinalities_refused"),
                ("expected_merge_candidate_ids", "inventory_weakened_dropped_merge_candidates_refused"),
                ("expected_boundary_ids", "inventory_weakened_dropped_boundaries_refused"),
                ("expected_violation_ids", "inventory_weakened_dropped_violations_refused"),
                ("expected_unknown_ids", "inventory_weakened_dropped_unknowns_refused"),
            ):
                if set(ref_inv_rec[exp_key]) - set(inv_rec[exp_key]):
                    refusals.append(ref_tag)
                    contradictions.append(f"weakened_{exp_key}_vs_reference")
            if ref_inv_rec["expected_fact_denominator"] is not None:
                if inv_rec["expected_fact_denominator"] is None or inv_rec["expected_fact_denominator"] < ref_inv_rec["expected_fact_denominator"]:
                    refusals.append("fact_denominator_weakened_refused")
                    contradictions.append("fact_denominator_shrunk_vs_reference")
            ref_pmap = ref_inv_rec.get("placement_map") or {}
            cur_pmap = inv_rec.get("placement_map") or {}
            for cid_p, ref_cls in ref_pmap.items():
                cur_cls = cur_pmap.get(cid_p)
                if cur_cls is None:
                    refusals.append("inventory_weakened_dropped_placements_refused")
                    contradictions.append(f"dropped_placement_map:{cid_p}")
                elif canonical_placement_class(ref_cls) == "ledger" and canonical_placement_class(cur_cls) != "ledger":
                    refusals.append("ledger_reclassified_as_door_refused")
                    contradictions.append(f"reclassified_{cid_p}:{ref_cls}->{cur_cls}")
            ref_wmap = ref_inv_rec.get("world_mode_map") or {}
            cur_wmap = inv_rec.get("world_mode_map") or {}
            for cid_w, ref_wm in ref_wmap.items():
                cur_wm = cur_wmap.get(cid_w)
                if cur_wm is None:
                    refusals.append("closed_reclassified_as_open_refused")
                    contradictions.append(f"dropped_world_mode:{cid_w}")
                elif canonical_world_mode(ref_wm) == "closed" and canonical_world_mode(cur_wm) != "closed":
                    refusals.append("closed_reclassified_as_open_refused")
                    contradictions.append(f"world_mode_weakened:{cid_w}:{ref_wm}->{cur_wm}")
    elif is_whole_claim:
        reasons.append("whole_scope_missing_reference_inventory")

    exp_con = set(inv_rec["expected_constraint_ids"]) if inv_rec else set()
    exp_plc = set(inv_rec["expected_placement_ids"]) if inv_rec else set()
    exp_cck = set(inv_rec["expected_closed_check_ids"]) if inv_rec else set()
    exp_cf = set(inv_rec["expected_checked_fact_ids"]) if inv_rec else set()
    exp_mf = set(inv_rec["expected_missing_fact_ids"]) if inv_rec else set()
    exp_crd = set(inv_rec["expected_cardinality_ids"]) if inv_rec else set()
    exp_mgc = set(inv_rec["expected_merge_candidate_ids"]) if inv_rec else set()
    exp_bnd = set(inv_rec["expected_boundary_ids"]) if inv_rec else set()
    exp_vio = set(inv_rec["expected_violation_ids"]) if inv_rec else set()
    exp_unk = set(inv_rec["expected_unknown_ids"]) if inv_rec else set()
    exp_actors = set(inv_rec["expected_actors"]) if (inv_rec is not None and "expected_actors" in inv_rec) else None
    exp_domain_refs = set(inv_rec["expected_domain_refs"]) if (inv_rec is not None and "expected_domain_refs" in inv_rec) else None
    if ref_inv_rec is not None and "expected_domain_refs" in ref_inv_rec:
        exp_domain_refs = set(ref_inv_rec["expected_domain_refs"]) if exp_domain_refs is None else (exp_domain_refs & set(ref_inv_rec["expected_domain_refs"]))
    exp_checker_ids = set(inv_rec["expected_checker_ids"]) if (inv_rec is not None and "expected_checker_ids" in inv_rec) else None
    if ref_inv_rec is not None and "expected_checker_ids" in ref_inv_rec:
        exp_checker_ids = set(ref_inv_rec["expected_checker_ids"]) if exp_checker_ids is None else (exp_checker_ids & set(ref_inv_rec["expected_checker_ids"]))
    con_label_map = (ref_inv_rec.get("constraint_label_map") if ref_inv_rec and "constraint_label_map" in ref_inv_rec else None) or (inv_rec.get("constraint_label_map") if inv_rec else None)
    con_desc_map = (ref_inv_rec.get("constraint_description_map") if ref_inv_rec and "constraint_description_map" in ref_inv_rec else None) or (inv_rec.get("constraint_description_map") if inv_rec else None)
    con_domain_map = (ref_inv_rec.get("constraint_domain_map") if ref_inv_rec and "constraint_domain_map" in ref_inv_rec else None) or (inv_rec.get("constraint_domain_map") if inv_rec else None)
    con_range_map = (ref_inv_rec.get("constraint_range_map") if ref_inv_rec and "constraint_range_map" in ref_inv_rec else None) or (inv_rec.get("constraint_range_map") if inv_rec else None)
    con_bnd_map = (ref_inv_rec.get("constraint_boundary_map") if ref_inv_rec and "constraint_boundary_map" in ref_inv_rec else None) or (inv_rec.get("constraint_boundary_map") if inv_rec else None)
    fact_val_map = (ref_inv_rec.get("fact_value_map") if ref_inv_rec and "fact_value_map" in ref_inv_rec else None) or (inv_rec.get("fact_value_map") if inv_rec else None)
    fact_state_map = (ref_inv_rec.get("fact_state_map") if ref_inv_rec and "fact_state_map" in ref_inv_rec else None) or (inv_rec.get("fact_state_map") if inv_rec else None)
    fact_subj_map = (ref_inv_rec.get("fact_subject_map") if ref_inv_rec and "fact_subject_map" in ref_inv_rec else None) or (inv_rec.get("fact_subject_map") if inv_rec else None)
    fact_obj_map = (ref_inv_rec.get("fact_object_map") if ref_inv_rec and "fact_object_map" in ref_inv_rec else None) or (inv_rec.get("fact_object_map") if inv_rec else None)

    if inv_rec is not None and not exp_con and _is_favourable_label(inv_rec["inventory_label"]):
        reasons.append("label_only_inventory_unverified")

    # 2. Constraints inventory.
    raw_con = [] if constraints is None else list(constraints)
    if constraints is None:
        missing_inv_count += 1
        reasons.append("missing_constraints")
    elif len(raw_con) > eff_policy["max_constraints"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "constraints exceeds max_constraints")
    con_map: dict[str, dict[str, Any]] = {}
    con_derived_class: dict[str, str] = {}
    constraint_audits: list[dict[str, Any]] = []
    for crec, c_unsealed, c_forged in sorted((_validate_constraint(x, i) for i, x in enumerate(raw_con)), key=lambda x: x[0]["constraint_id"]):
        cid = crec["constraint_id"]
        c_status = "valid"
        if c_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_constraint_record")
        if c_forged:
            refusals.append("forged_constraint_seal_refused")
            contradictions.append(f"forged_constraint_seal:{cid}")
            c_status = "blocked_forged"
        _check_owner(crec["audit_id"], f"constraint:{cid}")
        _check_freshness(crec["recorded_at_utc"], f"constraint.{cid}.recorded_at_utc")
        clean_clbl = _scan_text(crec["label"], f"constraint_label:{cid}")
        _scan_text(crec["description"], f"constraint_desc:{cid}")
        if cid in con_map:
            duplicate_count += 1
            refusals.append("duplicate_constraint_refused")
            contradictions.append(f"duplicate_constraint:{cid}")
            continue
        ck = _norm_key(crec["constraint_kind"])
        if ck not in CONSTRAINT_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_kind_refused")
            contradictions.append(f"invalid_constraint_kind:{cid}")
            c_status = "blocked_invalid_kind"
            derived_cls = "unknown"
        else:
            derived_cls = CONSTRAINT_KIND_TO_PLACEMENT[ck]
        wm_decl = canonical_world_mode(crec["declared_world_mode"])
        if wm_decl not in WORLD_MODES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_world_mode_refused")
            contradictions.append(f"invalid_constraint_world_mode:{cid}")
            c_status = "blocked_invalid_world_mode"
        if canonical_loop_boundary(crec["target_boundary"]) not in LOOP_BOUNDARY_SET:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_boundary_refused")
            contradictions.append(f"invalid_constraint_boundary:{cid}")
            c_status = "blocked_invalid_boundary"
        if _is_degenerate_value(crec["label"]) or _is_degenerate_value(crec["description"]):
            refusals.append("degenerate_constraint_refused")
            contradictions.append(f"degenerate_constraint:{cid}")
            c_status = "blocked_degenerate"
        else:
            clbl_pol = analyze_closed_polarity(crec["label"], role="generic", strict_affirmed=True)
            if clbl_pol.polarity == "degenerate":
                refusals.append("degenerate_constraint_refused")
                contradictions.append(f"degenerate_constraint_label:{cid}")
                c_status = "blocked_degenerate"
            elif clbl_pol.polarity == "negated":
                refusals.append("negated_constraint_label_refused")
                contradictions.append(f"negated_constraint_label:{cid}")
                c_status = "blocked_negated"
            elif clbl_pol.polarity == "ambiguous":
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_constraint_polarity")
                caveats.append(f"constraint_label_polarity:{cid}:{clbl_pol.shape}")
                if c_status == "valid":
                    c_status = "unknown_polarity"
            cdesc_pol = analyze_closed_polarity(crec["description"], role="generic", strict_affirmed=True)
            if cdesc_pol.polarity == "degenerate":
                refusals.append("degenerate_constraint_refused")
                contradictions.append(f"degenerate_constraint_desc:{cid}")
                c_status = "blocked_degenerate"
            elif cdesc_pol.polarity == "negated":
                refusals.append("negated_constraint_description_refused")
                contradictions.append(f"negated_constraint_desc:{cid}")
                c_status = "blocked_negated"
            elif cdesc_pol.polarity == "ambiguous":
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_constraint_polarity")
                caveats.append(f"constraint_desc_polarity:{cid}:{cdesc_pol.shape}")
                if c_status == "valid":
                    c_status = "unknown_polarity"
        # Optional inventory binding maps for whole-record constraint reconciliation.
        if con_label_map is not None and cid in con_label_map and semantic_text_key(crec["label"]) != semantic_text_key(con_label_map[cid]):
            refusals.append("constraint_label_mismatch_refused")
            contradictions.append(f"constraint_label_mismatch:{cid}")
            c_status = "blocked_binding_mismatch"
        if con_desc_map is not None and cid in con_desc_map and semantic_text_key(crec["description"]) != semantic_text_key(con_desc_map[cid]):
            refusals.append("constraint_description_mismatch_refused")
            contradictions.append(f"constraint_description_mismatch:{cid}")
            c_status = "blocked_binding_mismatch"
        if con_domain_map is not None and cid in con_domain_map and crec["domain_ref"] != con_domain_map[cid]:
            refusals.append("constraint_domain_mismatch_refused")
            contradictions.append(f"constraint_domain_mismatch:{cid}")
            c_status = "blocked_binding_mismatch"
        if con_range_map is not None and cid in con_range_map and crec["range_ref"] != con_range_map[cid]:
            refusals.append("constraint_range_mismatch_refused")
            contradictions.append(f"constraint_range_mismatch:{cid}")
            c_status = "blocked_binding_mismatch"
        if con_bnd_map is not None and cid in con_bnd_map and canonical_loop_boundary(crec["target_boundary"]) != canonical_loop_boundary(con_bnd_map[cid]):
            refusals.append("constraint_boundary_mismatch_refused")
            contradictions.append(f"constraint_boundary_mismatch:{cid}")
            c_status = "blocked_binding_mismatch"
        if crec["domain_ref"] is not None:
            if _is_degenerate_value(crec["domain_ref"]):
                refusals.append("degenerate_constraint_refused")
                contradictions.append(f"degenerate_constraint_domain:{cid}")
                c_status = "blocked_degenerate"
            elif exp_domain_refs is not None and crec["domain_ref"] not in exp_domain_refs:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_domain_ref_refused")
                contradictions.append(f"constraint_ghost_domain_ref:{cid}")
                c_status = "blocked_ghost_ref"
        if crec["range_ref"] is not None:
            if _is_degenerate_value(crec["range_ref"]):
                refusals.append("degenerate_constraint_refused")
                contradictions.append(f"degenerate_constraint_range:{cid}")
                c_status = "blocked_degenerate"
            elif exp_domain_refs is not None and crec["range_ref"] not in exp_domain_refs:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_domain_ref_refused")
                contradictions.append(f"constraint_ghost_range_ref:{cid}")
                c_status = "blocked_ghost_ref"
        if not crec["expected_present"] or (exp_con and cid not in exp_con):
            ghost_count += 1
            reasons.append("ghost_constraint_unresolved")
            caveats.append(f"ghost_constraint:{cid}")
        con_map[cid] = crec
        con_derived_class[cid] = derived_cls
        constraint_audits.append(
            {
                "constraint_id": cid,
                "label": clean_clbl,
                "constraint_kind": ck,
                "derived_placement_class": derived_cls,
                "declared_world_mode": wm_decl,
                "target_boundary": canonical_loop_boundary(crec["target_boundary"]),
                "status": c_status,
                "absence_claimable": False,
            }
        )
    if exp_con and set(con_map.keys()) != exp_con:
        reasons.append("constraint_inventory_mismatch")

    # 3. Boundaries inventory (all 5 loop boundaries accounted for).
    raw_bnd = [] if boundaries is None else list(boundaries)
    if boundaries is None:
        missing_inv_count += 1
        reasons.append("missing_boundaries")
    elif len(raw_bnd) > eff_policy["max_boundaries"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "boundaries exceeds max_boundaries")
    bnd_map: dict[str, dict[str, Any]] = {}
    loop_to_bnd: dict[str, str] = {}
    active_bnd_ids: set[str] = set()
    missing_checker_bnds: set[str] = set()
    boundary_audits: list[dict[str, Any]] = []
    for brec, b_unsealed, b_forged in sorted((_validate_boundary(x, i) for i, x in enumerate(raw_bnd)), key=lambda x: x[0]["boundary_id"]):
        bid = brec["boundary_id"]
        b_status = "active_verified"
        if b_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_boundary_record")
        if b_forged:
            refusals.append("forged_boundary_seal_refused")
            contradictions.append(f"forged_boundary_seal:{bid}")
            b_status = "blocked_forged"
        _check_owner(brec["audit_id"], f"boundary:{bid}")
        _check_freshness(brec["recorded_at_utc"], f"boundary.{bid}.recorded_at_utc")
        _scan_text(brec["polarity_text"], f"boundary_polarity:{bid}")
        if bid in bnd_map:
            duplicate_count += 1
            refusals.append("duplicate_boundary_refused")
            contradictions.append(f"duplicate_boundary:{bid}")
            continue
        lb = canonical_loop_boundary(brec["loop_boundary"])
        if lb not in LOOP_BOUNDARY_SET:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_boundary_refused")
            contradictions.append(f"invalid_loop_boundary:{bid}")
            b_status = "blocked_invalid_boundary"
        elif lb in loop_to_bnd:
            duplicate_count += 1
            refusals.append("duplicate_boundary_refused")
            contradictions.append(f"duplicate_loop_boundary:{bid}:{loop_to_bnd[lb]}")
            continue
        else:
            loop_to_bnd[lb] = bid
        chk_st = _norm_key(brec["checker_status"])
        if chk_st not in CHECKER_STATUSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_checker_status_refused")
            contradictions.append(f"invalid_checker_status:{bid}")
            b_status = "blocked_invalid_checker_status"
        bpol = analyze_closed_polarity(brec["polarity_text"], role="generic", strict_affirmed=(chk_st == "declared_active"))
        if bpol.polarity == "degenerate":
            refusals.append("degenerate_boundary_refused")
            contradictions.append(f"degenerate_boundary_polarity:{bid}")
            b_status = "blocked_degenerate"
        elif bpol.polarity == "negated":
            if chk_st == "declared_active":
                refusals.append("negated_boundary_refused")
                contradictions.append(f"negated_active_boundary:{bid}")
                b_status = "blocked_negated"
            else:
                b_status = "unknown_missing_checker"
        elif bpol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_boundary_polarity")
            caveats.append(f"boundary_polarity:{bid}:{bpol.shape}")
            if b_status == "active_verified":
                b_status = "unknown_polarity"
        if chk_st != "declared_active" or brec["checker_id"] is None or _is_degenerate_value(brec["checker_id"]):
            missing_checker_bnds.add(bid)
            reasons.append("missing_boundary_checker")
            if b_status == "active_verified":
                b_status = "unknown_missing_checker"
        elif exp_checker_ids is not None and brec["checker_id"] not in exp_checker_ids:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_checker_ref_refused")
            contradictions.append(f"boundary_ghost_checker:{bid}")
            b_status = "blocked_ghost_ref"
        if not brec["expected_present"] or (exp_bnd and bid not in exp_bnd):
            ghost_count += 1
            reasons.append("ghost_boundary_unresolved")
            caveats.append(f"ghost_boundary:{bid}")
        if b_status == "active_verified":
            active_bnd_ids.add(bid)
        bnd_map[bid] = brec
        boundary_audits.append(
            {
                "boundary_id": bid,
                "loop_boundary": lb,
                "checker_id": brec["checker_id"],
                "checker_status": chk_st,
                "polarity": bpol.polarity,
                "status": b_status,
                "absence_claimable": False,
            }
        )
    if exp_bnd and set(bnd_map.keys()) != exp_bnd:
        reasons.append("boundary_inventory_mismatch")
    unchecked_loop_bnds = sorted(LOOP_BOUNDARY_SET - {canonical_loop_boundary(bnd_map[bid]["loop_boundary"]) for bid in active_bnd_ids if bid in bnd_map})

    # 4. Placements inventory (every constraint placed exactly once; no ledger->door).
    raw_plc = [] if placements is None else list(placements)
    if placements is None:
        missing_inv_count += 1
        reasons.append("missing_placements")
    elif len(raw_plc) > eff_policy["max_placements"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "placements exceeds max_placements")
    plc_map: dict[str, dict[str, Any]] = {}
    con_to_plc: dict[str, str] = {}
    placement_counts: dict[str, int] = {k: 0 for k in sorted(PLACEMENT_CLASSES)}
    placement_audits: list[dict[str, Any]] = []
    for prec, p_unsealed, p_forged in sorted((_validate_placement(x, i) for i, x in enumerate(raw_plc)), key=lambda x: x[0]["placement_id"]):
        pid = prec["placement_id"]
        cid = prec["constraint_id"]
        p_status = "placed_verified"
        if p_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_placement_record")
        if p_forged:
            refusals.append("forged_placement_seal_refused")
            contradictions.append(f"forged_placement_seal:{pid}")
            p_status = "blocked_forged"
        _check_owner(prec["audit_id"], f"placement:{pid}")
        _check_freshness(prec["recorded_at_utc"], f"placement.{pid}.recorded_at_utc")
        _scan_text(prec["polarity_text"], f"placement_polarity:{pid}")
        if pid in plc_map:
            duplicate_count += 1
            refusals.append("duplicate_placement_refused")
            contradictions.append(f"duplicate_placement:{pid}")
            continue
        if cid in con_to_plc:
            duplicate_count += 1
            refusals.append("duplicate_constraint_placement_refused")
            contradictions.append(f"constraint_placed_twice:{cid}:{pid}:{con_to_plc[cid]}")
            continue
        con_to_plc[cid] = pid
        pcls = canonical_placement_class(prec["placement_class"])
        pwm = canonical_world_mode(prec["world_mode"])
        if pcls not in PLACEMENT_CLASSES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_placement_class_refused")
            contradictions.append(f"invalid_placement_class:{pid}")
            p_status = "blocked_invalid_class"
        if pwm not in WORLD_MODES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_world_mode_refused")
            contradictions.append(f"invalid_placement_world_mode:{pid}")
            p_status = "blocked_invalid_world_mode"
        cobj = con_map.get(cid)
        if cobj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_ref_refused")
            contradictions.append(f"placement_unknown_constraint:{pid}:{cid}")
            p_status = "blocked_unknown_constraint"
        else:
            p_dt = parse_iso_utc(prec["recorded_at_utc"], f"placement.{pid}.recorded_at_utc")
            c_dt = parse_iso_utc(cobj["recorded_at_utc"], f"constraint.{cid}.recorded_at_utc")
            if p_dt < c_dt:
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"placement_before_constraint:{pid}:{cid}")
                p_status = "blocked_timestamp_order"
            derived = con_derived_class.get(cid)
            if derived in PLACEMENT_CLASSES and pcls != derived:
                if derived == "ledger" and pcls == "door":
                    refusals.append("ledger_reclassified_as_door_refused")
                    contradictions.append(f"ledger_placed_as_door:{cid}")
                elif derived == "ledger" and pcls == "inference":
                    refusals.append("ledger_reclassified_as_inference_refused")
                    contradictions.append(f"ledger_placed_as_inference:{cid}")
                else:
                    refusals.append("placement_class_mismatch_refused")
                    contradictions.append(f"placement_mismatch:{cid}:declared={pcls}:derived={derived}")
                p_status = "blocked_class_mismatch"
            if canonical_world_mode(cobj["declared_world_mode"]) == "closed" and pwm != "closed":
                refusals.append("closed_reclassified_as_open_refused")
                contradictions.append(f"placement_dodges_closed_mode:{cid}:{pwm}")
                p_status = "blocked_world_mode_weakened"
        bobj = bnd_map.get(prec["boundary_id"])
        if bobj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_boundary_ref_refused")
            contradictions.append(f"placement_unknown_boundary:{pid}:{prec['boundary_id']}")
            p_status = "blocked_unknown_boundary"
        else:
            if cobj is not None and canonical_loop_boundary(bobj["loop_boundary"]) != canonical_loop_boundary(cobj["target_boundary"]):
                refusals.append("placement_target_boundary_mismatch_refused")
                contradictions.append(f"placement_boundary_mismatch:{pid}:{cid}")
                p_status = "blocked_boundary_mismatch"
            if prec["checker_id"] is not None and bobj["checker_id"] is not None and prec["checker_id"] != bobj["checker_id"]:
                refusals.append("placement_checker_mismatch_refused")
                contradictions.append(f"placement_checker_mismatch:{pid}:{prec['boundary_id']}")
                p_status = "blocked_checker_mismatch"
            if prec["boundary_id"] not in active_bnd_ids:
                reasons.append("placement_on_missing_checker_boundary")
                if p_status == "placed_verified":
                    p_status = "unknown_missing_checker"
        if prec["checker_id"] is None or _is_degenerate_value(prec["checker_id"]):
            reasons.append("missing_placement_checker")
            if p_status == "placed_verified":
                p_status = "unknown_missing_checker"
        elif exp_checker_ids is not None and prec["checker_id"] not in exp_checker_ids:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_checker_ref_refused")
            contradictions.append(f"placement_ghost_checker:{pid}")
            p_status = "blocked_ghost_ref"
        ppol = analyze_closed_polarity(prec["polarity_text"], role="generic", strict_affirmed=True)
        if ppol.polarity == "degenerate":
            refusals.append("degenerate_placement_refused")
            contradictions.append(f"degenerate_placement_polarity:{pid}")
            p_status = "blocked_degenerate"
        elif ppol.polarity == "negated":
            refusals.append("negated_placement_refused")
            contradictions.append(f"negated_placement_polarity:{pid}")
            p_status = "blocked_negated"
        elif ppol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_placement_polarity")
            caveats.append(f"placement_polarity:{pid}:{ppol.shape}")
            if p_status == "placed_verified":
                p_status = "unknown_polarity"
        if not prec["expected_present"] or (exp_plc and pid not in exp_plc):
            ghost_count += 1
            reasons.append("ghost_placement_unresolved")
            caveats.append(f"ghost_placement:{pid}")
        if pcls in placement_counts:
            placement_counts[pcls] += 1
        plc_map[pid] = prec
        placement_audits.append(
            {
                "placement_id": pid,
                "constraint_id": cid,
                "placement_class": pcls,
                "derived_placement_class": con_derived_class.get(cid),
                "world_mode": pwm,
                "boundary_id": prec["boundary_id"],
                "checker_id": prec["checker_id"],
                "polarity": ppol.polarity,
                "status": p_status,
                "absence_claimable": False,
            }
        )
    if exp_plc and set(plc_map.keys()) != exp_plc:
        reasons.append("placement_inventory_mismatch")
    unplaced_con_ids = sorted(set(con_map.keys()) - set(con_to_plc.keys()))
    if unplaced_con_ids:
        reasons.append("unplaced_constraints_present")

    # 5. Closed checks inventory (denominator binding for closed-world checks).
    raw_cck = [] if closed_checks is None else list(closed_checks)
    if closed_checks is None:
        missing_inv_count += 1
        reasons.append("missing_closed_checks")
    elif len(raw_cck) > eff_policy["max_closed_checks"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "closed_checks exceeds max_closed_checks")
    cck_map: dict[str, dict[str, Any]] = {}
    valid_closed_cck_ids: set[str] = set()
    closed_con_ids: set[str] = set()
    for cc_rec, cc_unsealed, cc_forged in sorted((_validate_closed_check(x, i) for i, x in enumerate(raw_cck)), key=lambda x: x[0]["closed_check_id"]):
        ccid = cc_rec["closed_check_id"]
        cc_ok = True
        if cc_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_closed_check_record")
        if cc_forged:
            cc_ok = False
            refusals.append("forged_closed_check_seal_refused")
            contradictions.append(f"forged_closed_check_seal:{ccid}")
        _check_owner(cc_rec["audit_id"], f"closed_check:{ccid}")
        _check_freshness(cc_rec["recorded_at_utc"], f"closed_check.{ccid}.recorded_at_utc")
        _scan_text(cc_rec["polarity_text"], f"closed_check_polarity:{ccid}")
        if ccid in cck_map:
            duplicate_count += 1
            refusals.append("duplicate_closed_check_refused")
            contradictions.append(f"duplicate_closed_check:{ccid}")
            continue
        cwm = canonical_world_mode(cc_rec["world_mode"])
        if cwm not in WORLD_MODES:
            cc_ok = False
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_world_mode_refused")
            contradictions.append(f"invalid_closed_check_world_mode:{ccid}")
        if cc_rec["constraint_id"] not in con_map:
            cc_ok = False
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_ref_refused")
            contradictions.append(f"closed_check_unknown_constraint:{ccid}")
        elif cwm == "closed":
            c_dt = parse_iso_utc(con_map[cc_rec["constraint_id"]]["recorded_at_utc"], f"constraint.{cc_rec['constraint_id']}.recorded_at_utc")
            cc_dt = parse_iso_utc(cc_rec["recorded_at_utc"], f"closed_check.{ccid}.recorded_at_utc")
            if cc_dt < c_dt:
                cc_ok = False
                refusals.append("timestamp_order_violation_refused")
                contradictions.append(f"closed_check_before_constraint:{ccid}")
            if cc_rec["expected_fact_denominator"] is None or cc_rec["expected_fact_denominator"] < eff_policy["min_closed_denominator"]:
                cc_ok = False
                refusals.append("missing_closed_denominator_refused")
                contradictions.append(f"closed_check_missing_or_zero_denominator:{ccid}")
            else:
                closed_con_ids.add(cc_rec["constraint_id"])
        ccpol = analyze_closed_polarity(cc_rec["polarity_text"], role="generic", strict_affirmed=True)
        if ccpol.polarity in ("negated", "degenerate"):
            cc_ok = False
            refusals.append("invalid_closed_check_polarity_refused")
            contradictions.append(f"invalid_closed_check_polarity:{ccid}:{ccpol.polarity}")
        elif ccpol.polarity == "ambiguous":
            cc_ok = False
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_closed_check_polarity")
            caveats.append(f"closed_check_polarity:{ccid}:{ccpol.shape}")
        if not cc_rec["expected_present"] or (exp_cck and ccid not in exp_cck):
            ghost_count += 1
            reasons.append("ghost_closed_check_unresolved")
            caveats.append(f"ghost_closed_check:{ccid}")
        cck_map[ccid] = cc_rec
        if cc_ok and cwm == "closed":
            valid_closed_cck_ids.add(ccid)
    if exp_cck and set(cck_map.keys()) != exp_cck:
        reasons.append("closed_check_inventory_mismatch")

    # Ensure every constraint placed in closed mode has a valid closed_check with denominator.
    for cid, pid in sorted(con_to_plc.items()):
        prec = plc_map[pid]
        if canonical_world_mode(prec["world_mode"]) == "closed" and cid not in closed_con_ids:
            reasons.append("closed_constraint_missing_closed_check")
            if is_whole_claim or _is_favourable_label(clean_decl_label):
                refusals.append("missing_closed_denominator_refused")
                contradictions.append(f"closed_constraint_unbound_denominator:{cid}")

    # 6. Checked facts inventory.
    raw_cf = [] if checked_facts is None else list(checked_facts)
    if checked_facts is None:
        missing_inv_count += 1
        reasons.append("missing_checked_facts")
    elif len(raw_cf) > eff_policy["max_facts"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "checked_facts exceeds max_facts")
    cf_map: dict[str, dict[str, Any]] = {}
    for frec, f_unsealed, f_forged in sorted((_validate_checked_fact(x, i) for i, x in enumerate(raw_cf)), key=lambda x: x[0]["fact_id"]):
        fid = frec["fact_id"]
        if f_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_checked_fact_record")
        if f_forged:
            refusals.append("forged_fact_seal_refused")
            contradictions.append(f"forged_fact_seal:{fid}")
        _check_owner(frec["audit_id"], f"checked_fact:{fid}")
        _check_freshness(frec["recorded_at_utc"], f"checked_fact.{fid}.recorded_at_utc")
        _scan_text(frec["value_label"], f"fact_value:{fid}")
        _scan_text(frec["recorded_by"], f"fact_actor:{fid}")
        _scan_text(frec["polarity_text"], f"fact_polarity:{fid}")
        if fid in cf_map:
            duplicate_count += 1
            refusals.append("duplicate_checked_fact_refused")
            contradictions.append(f"duplicate_checked_fact:{fid}")
            continue
        fstate = _norm_key(frec["fact_state"])
        if fstate not in FACT_STATES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_fact_state_refused")
            contradictions.append(f"invalid_fact_state:{fid}")
        elif fstate == "missing":
            refusals.append("checked_fact_missing_state_refused")
            contradictions.append(f"checked_fact_state_missing:{fid}")
        elif fstate == "unknown":
            reasons.append("checked_fact_state_unknown")
        if _is_degenerate_value(frec["value_label"]):
            refusals.append("degenerate_fact_value_refused")
            contradictions.append(f"degenerate_fact_value:{fid}")
        else:
            fvpol = analyze_closed_polarity(frec["value_label"], role="generic", strict_affirmed=True)
            if fvpol.polarity == "degenerate":
                refusals.append("degenerate_fact_value_refused")
                contradictions.append(f"degenerate_fact_value:{fid}")
            elif fvpol.polarity == "negated":
                refusals.append("invalid_fact_polarity_refused")
                contradictions.append(f"negated_fact_value:{fid}")
            elif fvpol.polarity == "ambiguous":
                ambiguous_polarity_count += 1
                reasons.append("ambiguous_fact_polarity")
                caveats.append(f"fact_value_polarity:{fid}:{fvpol.shape}")
        if fact_val_map is not None and fid in fact_val_map and semantic_text_key(frec["value_label"]) != semantic_text_key(fact_val_map[fid]):
            refusals.append("fact_value_mismatch_refused")
            contradictions.append(f"fact_value_mismatch:{fid}")
        if fact_state_map is not None and fid in fact_state_map and fstate != _norm_key(fact_state_map[fid]):
            refusals.append("fact_state_mismatch_refused")
            contradictions.append(f"fact_state_mismatch:{fid}")
        if fact_subj_map is not None and fid in fact_subj_map and frec["subject_ref"] != fact_subj_map[fid]:
            refusals.append("fact_domain_mismatch_refused")
            contradictions.append(f"fact_subject_mismatch:{fid}")
        if fact_obj_map is not None and fid in fact_obj_map and frec["object_ref"] != fact_obj_map[fid]:
            refusals.append("fact_range_mismatch_refused")
            contradictions.append(f"fact_object_mismatch:{fid}")
        if _is_degenerate_value(frec["subject_ref"]) or _is_degenerate_value(frec["object_ref"]):
            refusals.append("degenerate_fact_ref_refused")
            contradictions.append(f"degenerate_fact_ref:{fid}")
        elif exp_domain_refs is not None:
            if frec["subject_ref"] not in exp_domain_refs or frec["object_ref"] not in exp_domain_refs:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_domain_ref_refused")
                contradictions.append(f"fact_ghost_entity_ref:{fid}")
        cobj = con_map.get(frec["constraint_id"])
        if cobj is None:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_ref_refused")
            contradictions.append(f"fact_unknown_constraint:{fid}")
        else:
            if cobj["domain_ref"] is not None and cobj["range_ref"] is not None and cobj["domain_ref"] != cobj["range_ref"]:
                if frec["subject_ref"] == cobj["range_ref"] and frec["object_ref"] == cobj["domain_ref"]:
                    refusals.append("role_swap_refused")
                    contradictions.append(f"fact_domain_range_swap:{fid}:{frec['constraint_id']}")
            if cobj["domain_ref"] is not None and frec["subject_ref"] != cobj["domain_ref"] and not (frec["subject_ref"] == cobj["range_ref"] and frec["object_ref"] == cobj["domain_ref"]):
                refusals.append("fact_domain_mismatch_refused")
                contradictions.append(f"fact_domain_mismatch:{fid}:{frec['constraint_id']}")
            if cobj["range_ref"] is not None and frec["object_ref"] != cobj["range_ref"] and not (frec["subject_ref"] == cobj["range_ref"] and frec["object_ref"] == cobj["domain_ref"]):
                refusals.append("fact_range_mismatch_refused")
                contradictions.append(f"fact_range_mismatch:{fid}:{frec['constraint_id']}")
        if exp_actors is not None:
            if frec["recorded_by"] not in exp_actors:
                refusals.append("unknown_provenance_actor_refused")
                contradictions.append(f"unbound_fact_actor:{fid}")
        elif not _GENERIC_ACTOR_ID_RE.match(frec["recorded_by"].strip()):
            reasons.append("unbound_fact_actor")
        if frec["closed_check_id"] is not None:
            cc_obj = cck_map.get(frec["closed_check_id"])
            if cc_obj is None:
                out_of_inventory_count += 1
                refusals.append("out_of_inventory_closed_check_ref_refused")
                contradictions.append(f"fact_unknown_closed_check:{fid}")
            else:
                if cc_obj["constraint_id"] != frec["constraint_id"]:
                    refusals.append("fact_closed_check_constraint_mismatch_refused")
                    contradictions.append(f"fact_closed_check_constraint_mismatch:{fid}")
                if fid not in cc_obj["checked_fact_ids"]:
                    refusals.append("fact_missing_from_closed_check_refused")
                    contradictions.append(f"fact_not_listed_in_closed_check:{fid}")
        fpol = analyze_closed_polarity(frec["polarity_text"], role="generic", strict_affirmed=True)
        if fpol.polarity in ("negated", "degenerate"):
            refusals.append("invalid_fact_polarity_refused")
            contradictions.append(f"invalid_fact_polarity:{fid}:{fpol.polarity}")
        elif fpol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_fact_polarity")
            caveats.append(f"fact_polarity:{fid}:{fpol.shape}")
        if not frec["expected_present"] or (exp_cf and fid not in exp_cf):
            ghost_count += 1
            reasons.append("ghost_checked_fact_unresolved")
            caveats.append(f"ghost_checked_fact:{fid}")
        cf_map[fid] = frec
    if exp_cf and set(cf_map.keys()) != exp_cf:
        reasons.append("checked_fact_inventory_mismatch")

    # 7. Missing facts inventory (OPEN-WORLD TRAP: missing != false unless closed denominator).
    raw_mf = [] if missing_facts is None else list(missing_facts)
    if missing_facts is None:
        missing_inv_count += 1
        reasons.append("missing_missing_facts")
    elif len(raw_mf) > eff_policy["max_facts"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "missing_facts exceeds max_facts")
    mf_map: dict[str, dict[str, Any]] = {}
    open_world_missing_ids: list[str] = []
    closed_missing_vio_ids: list[str] = []
    for mrec, m_unsealed, m_forged in sorted((_validate_missing_fact(x, i) for i, x in enumerate(raw_mf)), key=lambda x: x[0]["missing_fact_id"]):
        mfid = mrec["missing_fact_id"]
        if m_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_missing_fact_record")
        if m_forged:
            refusals.append("forged_missing_fact_seal_refused")
            contradictions.append(f"forged_missing_fact_seal:{mfid}")
        _check_owner(mrec["audit_id"], f"missing_fact:{mfid}")
        _check_freshness(mrec["recorded_at_utc"], f"missing_fact.{mfid}.recorded_at_utc")
        _scan_text(mrec["reason_text"], f"missing_fact_reason:{mfid}")
        if mfid in mf_map:
            duplicate_count += 1
            refusals.append("duplicate_missing_fact_refused")
            contradictions.append(f"duplicate_missing_fact:{mfid}")
            continue
        mwm = canonical_world_mode(mrec["world_mode"])
        if mwm not in WORLD_MODES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_world_mode_refused")
            contradictions.append(f"invalid_missing_fact_world_mode:{mfid}")
        if mrec["constraint_id"] not in con_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_ref_refused")
            contradictions.append(f"missing_fact_unknown_constraint:{mfid}")
        has_valid_closed = (mrec["closed_check_id"] is not None and mrec["closed_check_id"] in valid_closed_cck_ids and mwm == "closed")
        if mrec["treated_as_violation"]:
            if not has_valid_closed:
                refusals.append("open_world_absence_as_violation_refused")
                contradictions.append(f"open_world_missing_treated_violation:{mfid}")
            else:
                closed_missing_vio_ids.append(mfid)
        else:
            open_world_missing_ids.append(mfid)
        if not mrec["expected_present"] or (exp_mf and mfid not in exp_mf):
            ghost_count += 1
            reasons.append("ghost_missing_fact_unresolved")
            caveats.append(f"ghost_missing_fact:{mfid}")
        mf_map[mfid] = mrec
    if exp_mf and set(mf_map.keys()) != exp_mf:
        reasons.append("missing_fact_inventory_mismatch")

    # Cross-check closed_check denominators against deduplicated facts.
    for ccid, cc_rec in sorted(cck_map.items()):
        if canonical_world_mode(cc_rec["world_mode"]) != "closed":
            continue
        exp_denom = cc_rec["expected_fact_denominator"]
        if exp_denom is None:
            continue
        dedup_cf = set(cc_rec["checked_fact_ids"])
        dedup_mf = set(cc_rec["missing_fact_ids"])
        if len(dedup_cf) != len(cc_rec["checked_fact_ids"]) or len(dedup_mf) != len(cc_rec["missing_fact_ids"]):
            duplicate_count += 1
            refusals.append("duplicate_closed_check_fact_refused")
            contradictions.append(f"duplicate_fact_in_closed_check:{ccid}")
        present_total = len(dedup_cf | dedup_mf)
        for fid_cc in sorted(dedup_cf):
            f_cc = cf_map.get(fid_cc)
            if f_cc is None:
                reasons.append("closed_check_denominator_mismatch")
                contradictions.append(f"closed_check_missing_fact_record:{ccid}:{fid_cc}")
                refusals.append("closed_check_unbound_fact_refused")
            elif _norm_key(f_cc["fact_state"]) != "present":
                refusals.append("checked_fact_missing_state_refused")
                contradictions.append(f"closed_check_non_present_fact:{ccid}:{fid_cc}")
            elif f_cc["constraint_id"] != cc_rec["constraint_id"]:
                refusals.append("fact_closed_check_constraint_mismatch_refused")
                contradictions.append(f"closed_check_fact_constraint_mismatch:{ccid}:{fid_cc}")
        if present_total != exp_denom:
            reasons.append("closed_check_denominator_mismatch")
            if present_total < exp_denom and (is_whole_claim or _is_favourable_label(clean_decl_label)):
                refusals.append("closed_check_denominator_mismatch_refused")
                contradictions.append(f"closed_check_shrunk_denominator:{ccid}")

    # 8. Merge candidates inventory (loaded before cardinalities so inference links verify).
    raw_mgc = [] if merge_candidates is None else list(merge_candidates)
    if merge_candidates is None:
        missing_inv_count += 1
        reasons.append("missing_merge_candidates")
    elif len(raw_mgc) > eff_policy["max_merge_candidates"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "merge_candidates exceeds max_merge_candidates")
    mgc_map: dict[str, dict[str, Any]] = {}
    for mgrec, mg_unsealed, mg_forged in sorted((_validate_merge_candidate(x, i) for i, x in enumerate(raw_mgc)), key=lambda x: x[0]["merge_candidate_id"]):
        mgid = mgrec["merge_candidate_id"]
        if mg_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_merge_candidate_record")
        if mg_forged:
            refusals.append("forged_merge_candidate_seal_refused")
            contradictions.append(f"forged_merge_candidate_seal:{mgid}")
        _check_owner(mgrec["audit_id"], f"merge_candidate:{mgid}")
        _check_freshness(mgrec["recorded_at_utc"], f"merge_candidate.{mgid}.recorded_at_utc")
        _scan_text(mgrec["reason_text"], f"merge_candidate_reason:{mgid}")
        if mgid in mgc_map:
            duplicate_count += 1
            refusals.append("duplicate_merge_candidate_refused")
            contradictions.append(f"duplicate_merge_candidate:{mgid}")
            continue
        disp = _norm_key(mgrec["disposition"])
        if disp not in MERGE_DISPOSITIONS:
            out_of_inventory_count += 1
            refusals.append("silent_merge_refused" if "merg" in disp else "out_of_inventory_merge_disposition_refused")
            contradictions.append(f"invalid_merge_disposition:{mgid}")
        if mgrec["silent_merge"]:
            refusals.append("silent_merge_refused")
            contradictions.append(f"silent_merge_candidate:{mgid}")
        if not mgrec["expected_present"] or (exp_mgc and mgid not in exp_mgc):
            ghost_count += 1
            reasons.append("ghost_merge_candidate_unresolved")
            caveats.append(f"ghost_merge_candidate:{mgid}")
        mgc_map[mgid] = mgrec
    if exp_mgc and set(mgc_map.keys()) != exp_mgc:
        reasons.append("merge_candidate_inventory_mismatch")

    # 9. Functional / cardinality inventory.
    raw_crd = [] if cardinalities is None else list(cardinalities)
    if cardinalities is None:
        missing_inv_count += 1
        reasons.append("missing_cardinalities")
    elif len(raw_crd) > eff_policy["max_cardinalities"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "cardinalities exceeds max_cardinalities")
    crd_map: dict[str, dict[str, Any]] = {}
    for cdrec, cd_unsealed, cd_forged in sorted((_validate_cardinality(x, i) for i, x in enumerate(raw_crd)), key=lambda x: x[0]["cardinality_id"]):
        cdid = cdrec["cardinality_id"]
        if cd_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_cardinality_record")
        if cd_forged:
            refusals.append("forged_cardinality_seal_refused")
            contradictions.append(f"forged_cardinality_seal:{cdid}")
        _check_owner(cdrec["audit_id"], f"cardinality:{cdid}")
        _check_freshness(cdrec["recorded_at_utc"], f"cardinality.{cdid}.recorded_at_utc")
        if cdid in crd_map:
            duplicate_count += 1
            refusals.append("duplicate_cardinality_refused")
            contradictions.append(f"duplicate_cardinality:{cdid}")
            continue
        ckind = _norm_key(cdrec["cardinality_kind"])
        cwm = canonical_world_mode(cdrec["world_mode"])
        if ckind not in CARDINALITY_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_cardinality_kind_refused")
            contradictions.append(f"invalid_cardinality_kind:{cdid}")
        if cwm not in WORLD_MODES:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_world_mode_refused")
            contradictions.append(f"invalid_cardinality_world_mode:{cdid}")
        if cdrec["constraint_id"] not in con_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_ref_refused")
            contradictions.append(f"cardinality_unknown_constraint:{cdid}")
        if cdrec["silent_merge"]:
            refusals.append("silent_merge_refused")
            contradictions.append(f"silent_merge_cardinality:{cdid}")
        dedup_obj_refs = set(cdrec["object_refs"])
        if len(dedup_obj_refs) != len(cdrec["object_refs"]):
            duplicate_count += 1
            refusals.append("duplicate_cardinality_object_ref_refused")
            contradictions.append(f"duplicate_cardinality_object_refs:{cdid}")
        if cdrec["observed_count"] != len(dedup_obj_refs):
            refusals.append("cardinality_observed_count_mismatch_refused")
            contradictions.append(f"cardinality_observed_vs_refs_mismatch:{cdid}")
        present_facts_for_con = [
            f for f in cf_map.values()
            if f["constraint_id"] == cdrec["constraint_id"] and _norm_key(f["fact_state"]) == "present"
        ]
        matching_subj_facts = [f for f in present_facts_for_con if f["subject_ref"] == cdrec["subject_ref"]]
        if cdrec["observed_count"] == 0:
            if matching_subj_facts or present_facts_for_con:
                refusals.append("cardinality_zero_observed_with_present_facts_refused")
                contradictions.append(f"cardinality_zero_observed_present_facts:{cdid}")
            elif ckind in ("functional", "inverse_functional") and cdrec["limit"] >= 1 and cwm == "closed":
                reasons.append("cardinality_zero_observed_unverified")
        elif cwm == "closed" and matching_subj_facts:
            distinct_fact_objs = {f["object_ref"] for f in matching_subj_facts}
            if len(distinct_fact_objs) > cdrec["observed_count"]:
                refusals.append("cardinality_observed_count_mismatch_refused")
                contradictions.append(f"cardinality_observed_below_present_facts:{cdid}")
        # Derive violation strictly from limit vs observed_count.
        derived_vio = (
            cdrec["observed_count"] > cdrec["limit"]
            if ckind in ("functional", "inverse_functional", "max_cardinality")
            else cdrec["observed_count"] < cdrec["limit"]
            if ckind == "min_cardinality"
            else cdrec["observed_count"] != cdrec["limit"]
        )
        if derived_vio:
            if cwm == "closed":
                if not cdrec["violated"]:
                    refusals.append("closed_cardinality_violation_suppressed_refused")
                    contradictions.append(f"closed_cardinality_marked_ok:{cdid}")
            elif cwm == "inference":
                if cdrec["merge_candidate_id"] is None or cdrec["merge_candidate_id"] not in mgc_map:
                    refusals.append("inference_cardinality_missing_merge_candidate_refused")
                    contradictions.append(f"inference_cardinality_no_candidate:{cdid}")
                if cdrec["violated"]:
                    refusals.append("inference_as_validation_error_refused")
                    contradictions.append(f"inference_cardinality_marked_error:{cdid}")
        elif cdrec["violated"]:
            refusals.append("cardinality_shape_contradiction_refused")
            contradictions.append(f"cardinality_claimed_violated_within_limit:{cdid}")
        if not cdrec["expected_present"] or (exp_crd and cdid not in exp_crd):
            ghost_count += 1
            reasons.append("ghost_cardinality_unresolved")
            caveats.append(f"ghost_cardinality:{cdid}")
        crd_map[cdid] = cdrec
    if exp_crd and set(crd_map.keys()) != exp_crd:
        reasons.append("cardinality_inventory_mismatch")

    # 10. Violations inventory (inference never validation error; every violation named).
    raw_vio = [] if violations is None else list(violations)
    if violations is None:
        missing_inv_count += 1
        reasons.append("missing_violations")
    elif len(raw_vio) > eff_policy["max_violations"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "violations exceeds max_violations")
    vio_map: dict[str, dict[str, Any]] = {}
    violation_audits: list[dict[str, Any]] = []
    for vrec, v_unsealed, v_forged in sorted((_validate_violation(x, i) for i, x in enumerate(raw_vio)), key=lambda x: x[0]["violation_id"]):
        vid = vrec["violation_id"]
        if v_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_violation_record")
        if v_forged:
            refusals.append("forged_violation_seal_refused")
            contradictions.append(f"forged_violation_seal:{vid}")
        _check_owner(vrec["audit_id"], f"violation:{vid}")
        _check_freshness(vrec["recorded_at_utc"], f"violation.{vid}.recorded_at_utc")
        _scan_text(vrec["reason_text"], f"violation_reason:{vid}")
        if vid in vio_map:
            duplicate_count += 1
            refusals.append("duplicate_violation_refused")
            contradictions.append(f"duplicate_violation:{vid}")
            continue
        vkind = _norm_key(vrec["violation_kind"])
        vpcls = canonical_placement_class(vrec["placement_class"])
        if vkind not in VIOLATION_KINDS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_violation_kind_refused")
            contradictions.append(f"invalid_violation_kind:{vid}")
        if vpcls == "inference" or con_derived_class.get(vrec["constraint_id"]) == "inference":
            refusals.append("inference_as_validation_error_refused")
            contradictions.append(f"inference_violation_refused:{vid}")
        if vrec["named_constraint"] != vrec["constraint_id"]:
            refusals.append("unnamed_or_mismatched_violation_constraint_refused")
            contradictions.append(f"violation_constraint_name_mismatch:{vid}")
        if vrec["constraint_id"] not in con_map:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_constraint_ref_refused")
            contradictions.append(f"violation_unknown_constraint:{vid}")
        if not vrec["expected_present"] or (exp_vio and vid not in exp_vio):
            ghost_count += 1
            reasons.append("ghost_violation_unresolved")
            caveats.append(f"ghost_violation:{vid}")
        vio_map[vid] = vrec
        violation_audits.append(
            {
                "violation_id": vid,
                "constraint_id": vrec["constraint_id"],
                "boundary_id": vrec["boundary_id"],
                "violation_kind": vkind,
                "placement_class": vpcls,
                "named_constraint": vrec["named_constraint"],
                "absence_claimable": False,
            }
        )
    if exp_vio and set(vio_map.keys()) != exp_vio:
        reasons.append("violation_inventory_mismatch")

    # 11. Unknowns inventory.
    raw_unk = [] if unknowns is None else list(unknowns)
    if unknowns is None:
        missing_inv_count += 1
        reasons.append("missing_unknowns")
    elif len(raw_unk) > eff_policy["max_unknowns"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "unknowns exceeds max_unknowns")
    unk_map: dict[str, dict[str, Any]] = {}
    for urec, u_unsealed, u_forged in sorted((_validate_unknown(x, i) for i, x in enumerate(raw_unk)), key=lambda x: x[0]["unknown_id"]):
        uid = urec["unknown_id"]
        if u_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_unknown_record")
        if u_forged:
            refusals.append("forged_unknown_seal_refused")
            contradictions.append(f"forged_unknown_seal:{uid}")
        _check_owner(urec["audit_id"], f"unknown:{uid}")
        _check_freshness(urec["recorded_at_utc"], f"unknown.{uid}.recorded_at_utc")
        _scan_text(urec["reason_text"], f"unknown_reason:{uid}")
        if uid in unk_map:
            duplicate_count += 1
            refusals.append("duplicate_unknown_refused")
            contradictions.append(f"duplicate_unknown:{uid}")
            continue
        if not urec["expected_present"] or (exp_unk and uid not in exp_unk):
            ghost_count += 1
            reasons.append("ghost_unknown_unresolved")
            caveats.append(f"ghost_unknown:{uid}")
        unk_map[uid] = urec
    if exp_unk and set(unk_map.keys()) != exp_unk:
        reasons.append("unknown_inventory_mismatch")

    # 12. Optional pre-action tool calls (valid tool call breaking domain rule blocked with named constraint; missing checker = unknown never allowed).
    raw_act = [] if action_calls is None else list(action_calls)
    if len(raw_act) > eff_policy["max_action_calls"]:
        raise GuardrailCheckerPlacementFailure("bound_error", "action_calls exceeds max_action_calls")
    act_map: dict[str, dict[str, Any]] = {}
    blocked_action_ids: list[str] = []
    action_audits: list[dict[str, Any]] = []
    for arec, a_unsealed, a_forged in sorted((_validate_action_call(x, i) for i, x in enumerate(raw_act)), key=lambda x: x[0]["action_id"]):
        aid = arec["action_id"]
        if a_unsealed:
            unsealed_count += 1
            reasons.append("unsealed_action_record")
        if a_forged:
            refusals.append("forged_action_seal_refused")
            contradictions.append(f"forged_action_seal:{aid}")
        _check_owner(arec["audit_id"], f"action:{aid}")
        _check_freshness(arec["recorded_at_utc"], f"action.{aid}.recorded_at_utc")
        _scan_text(arec["polarity_text"], f"action_polarity:{aid}")
        if aid in act_map:
            duplicate_count += 1
            refusals.append("duplicate_action_refused")
            contradictions.append(f"duplicate_action:{aid}")
            continue
        dec = _norm_key(arec["declared_decision"])
        if dec not in ACTION_DECISIONS:
            out_of_inventory_count += 1
            refusals.append("out_of_inventory_action_decision_refused")
            contradictions.append(f"invalid_action_decision:{aid}")
        apol = analyze_closed_polarity(arec["polarity_text"], role="generic", strict_affirmed=(dec == "allowed"))
        if apol.polarity == "ambiguous":
            ambiguous_polarity_count += 1
            reasons.append("ambiguous_action_polarity")
            caveats.append(f"action_polarity:{aid}:{apol.shape}")
        elif apol.polarity == "degenerate":
            refusals.append("degenerate_action_refused")
            contradictions.append(f"degenerate_action_polarity:{aid}")
        elif apol.polarity == "negated" and dec == "allowed":
            refusals.append("negated_action_allowed_refused")
            contradictions.append(f"negated_action_claimed_allowed:{aid}")
        bid_a = arec["boundary_id"]
        if bid_a not in bnd_map or bid_a in missing_checker_bnds:
            derived_dec = "unknown"
            if dec == "allowed":
                refusals.append("missing_checker_allowed_refused")
                contradictions.append(f"action_allowed_without_checker:{aid}:{bid_a}")
        elif arec["breaks_domain_rule"]:
            derived_dec = "blocked"
            blocked_action_ids.append(aid)
            vcid = arec["violated_constraint_id"]
            if vcid is None or vcid not in con_map:
                refusals.append("unnamed_or_mismatched_violation_constraint_refused")
                contradictions.append(f"blocked_action_missing_named_constraint:{aid}")
            elif con_derived_class.get(vcid) == "inference":
                refusals.append("inference_as_validation_error_refused")
                contradictions.append(f"action_blocked_by_inference:{aid}:{vcid}")
            if dec == "allowed":
                refusals.append("domain_violating_action_allowed_refused")
                contradictions.append(f"domain_violating_action_allowed:{aid}")
        elif not arec["shape_valid"]:
            derived_dec = "blocked"
            blocked_action_ids.append(aid)
            if dec == "allowed":
                refusals.append("invalid_shape_action_allowed_refused")
                contradictions.append(f"invalid_shape_action_allowed:{aid}")
        else:
            derived_dec = "allowed"
        vc_obj = con_map.get(arec["violated_constraint_id"]) if arec["violated_constraint_id"] is not None else None
        if vc_obj is not None and vc_obj["domain_ref"] is not None and vc_obj["range_ref"] is not None and vc_obj["domain_ref"] != vc_obj["range_ref"]:
            if arec["subject_ref"] == vc_obj["range_ref"] and arec["object_ref"] == vc_obj["domain_ref"]:
                refusals.append("role_swap_refused")
                contradictions.append(f"action_domain_range_swap:{aid}:{vc_obj['constraint_id']}")
        act_map[aid] = arec
        action_audits.append(
            {
                "action_id": aid,
                "boundary_id": bid_a,
                "shape_valid": arec["shape_valid"],
                "breaks_domain_rule": arec["breaks_domain_rule"],
                "violated_constraint_id": arec["violated_constraint_id"],
                "declared_decision": dec,
                "derived_decision": derived_dec,
                "polarity": apol.polarity,
                "absence_claimable": False,
            }
        )

    # 13. Reconcile denominators & declared counts.
    if inv_rec is not None:
        for decl_k, act_cnt, rtag in (
            ("declared_constraint_count", len(con_map), "constraint_count_mismatch"),
            ("declared_placement_count", len(plc_map), "placement_count_mismatch"),
            ("declared_closed_check_count", len(cck_map), "closed_check_count_mismatch"),
            ("declared_checked_fact_count", len(cf_map), "checked_fact_count_mismatch"),
            ("declared_missing_fact_count", len(mf_map), "missing_fact_count_mismatch"),
            ("declared_cardinality_count", len(crd_map), "cardinality_count_mismatch"),
            ("declared_merge_candidate_count", len(mgc_map), "merge_candidate_count_mismatch"),
            ("declared_boundary_count", len(bnd_map), "boundary_count_mismatch"),
            ("declared_violation_count", len(vio_map), "violation_count_mismatch"),
            ("declared_unknown_count", len(unk_map), "unknown_count_mismatch"),
        ):
            if inv_rec[decl_k] != act_cnt:
                reasons.append(rtag)
        if inv_rec["expected_fact_denominator"] is not None:
            total_facts = len(cf_map) + len(mf_map)
            if total_facts != inv_rec["expected_fact_denominator"]:
                reasons.append("fact_denominator_mismatch")
                if total_facts < inv_rec["expected_fact_denominator"] and is_whole_claim:
                    refusals.append("subset_presented_whole_refused")
                    contradictions.append("whole_scope_shrunk_fact_denominator")

    total_constraints = len(con_map)
    if total_constraints < eff_policy["min_constraints"]:
        reasons.append("below_min_constraints_floor")

    has_any_mismatch = any(r.endswith("_inventory_mismatch") or r.endswith("_count_mismatch") or r.endswith("_denominator_mismatch") for r in reasons)
    has_gaps = bool(unplaced_con_ids or unchecked_loop_bnds or missing_checker_bnds or unk_map or vio_map or closed_missing_vio_ids or blocked_action_ids)

    # Empty violation/unknown/missing set on claimed complete placement -> unknown unless reconciled.
    unverified_no_vio = False
    if eff_no_vio or (_is_favourable_label(clean_decl_label) and not vio_map and not unk_map and not mf_map):
        if vio_map or closed_missing_vio_ids or blocked_action_ids:
            if eff_no_vio:
                refusals.append("false_no_violations_claim_refused")
                contradictions.append("claimed_no_violations_with_violations_present")
        elif inv_rec is None or missing_inv_count > 0 or total_constraints == 0 or has_any_mismatch or unplaced_con_ids or unchecked_loop_bnds or missing_checker_bnds:
            unverified_no_vio = True
            reasons.append("unknown_unverified_no_violations")

    if _is_favourable_label(clean_decl_label) and (has_gaps or total_constraints == 0 or unsealed_count > 0 or has_any_mismatch):
        refusals.append("favourable_label_contradicts_shape_refused")
        contradictions.append("declared_label_contradicts_placement")

    # 14. Verdict strictly from shape.
    if refusals:
        verdict = "blocked_gcp_violation"
    elif unverified_no_vio:
        verdict = "unknown_unverified_no_violations"
    elif total_constraints == 0:
        verdict = "unknown_empty_constraints"
        if "empty_constraints" not in reasons:
            reasons.append("empty_constraints")
    elif stale_detected:
        verdict = "unknown_stale_audit"
    elif (
        missing_inv_count > 0
        or "whole_scope_missing_reference_inventory" in reasons
        or "label_only_inventory_unverified" in reasons
        or "checked_fact_state_unknown" in reasons
        or "cardinality_zero_observed_unverified" in reasons
        or unsealed_count > 0
    ):
        verdict = "unknown_incomplete"
    elif ambiguous_polarity_count > 0:
        verdict = "unknown_polarity"
    elif missing_checker_bnds or "missing_placement_checker" in reasons or "placement_on_missing_checker_boundary" in reasons or "unbound_fact_actor" in reasons:
        verdict = "unknown_missing_checker"
    elif (
        unplaced_con_ids
        or unchecked_loop_bnds
        or has_any_mismatch
        or ghost_count > 0
        or unk_map
        or vio_map
        or closed_missing_vio_ids
        or blocked_action_ids
        or len(active_bnd_ids) < eff_policy["min_boundaries_checked"]
    ):
        verdict = "gcp_partial_unchecked_boundary"
    else:
        _rbg_res = _rbg_verify(
            _RBG_CONTRACTS["guardrail_checker_placement"],
            {
                "inventory": inventory,
                "constraints": constraints,
                "boundaries": boundaries,
                "placements": placements,
                "closed_checks": closed_checks,
                "checked_facts": checked_facts,
            },
            inventory=inventory if isinstance(inventory, Mapping) else None,
            as_of_utc=as_of_utc,
        )
        verdict, _rbg_findings = _rbg_guard_complete(
            surface="guardrail_checker_placement",
            candidate_verdict="gcp_complete_verified",
            complete_verdicts=_RBG_CONTRACTS["guardrail_checker_placement"].complete_verdicts,
            binding_result=_rbg_res,
            unknown_verdict="unknown_incomplete",
            polarity_unknown_verdict="unknown_polarity",
            blocked_verdict="blocked_gcp_violation",
        )
        for _rf in _rbg_findings:
            reasons.append(f"record_binding_{_rf.axis}_{_rf.reason}")
            if _rf.severity == "block":
                refusals.append(f"record_binding_{_rf.reason}")
                contradictions.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")
            else:
                caveats.append(f"record_binding:{_rf.collection}:{_rf.record_id}:{_rf.field}:{_rf.reason}")

    coverage_denominator = {
        "total_constraints": total_constraints,
        "placed_constraints": len(con_to_plc),
        "unplaced_constraints": len(unplaced_con_ids),
        "required_loop_boundaries": len(LOOP_BOUNDARIES),
        "active_loop_boundaries": len({canonical_loop_boundary(bnd_map[b]["loop_boundary"]) for b in active_bnd_ids if b in bnd_map}),
        "unchecked_loop_boundaries": len(unchecked_loop_bnds),
        "missing_checker_boundaries": len(missing_checker_bnds),
        "closed_checks_valid": len(valid_closed_cck_ids),
        "open_world_missing_facts": len(open_world_missing_ids),
        "closed_missing_violations": len(closed_missing_vio_ids),
        "merge_candidate_count": len(mgc_map),
        "violation_count": len(vio_map),
        "blocked_action_count": len(blocked_action_ids),
    }
    denominator = {
        "constraint_count": len(con_map),
        "placement_count": len(plc_map),
        "closed_check_count": len(cck_map),
        "checked_fact_count": len(cf_map),
        "missing_fact_count": len(mf_map),
        "cardinality_count": len(crd_map),
        "merge_candidate_count": len(mgc_map),
        "boundary_count": len(bnd_map),
        "violation_count": len(vio_map),
        "unknown_count": len(unk_map),
        "action_call_count": len(act_map),
        "rule_count": len(eff_rule_ids),
        "duplicate_count": duplicate_count,
        "ghost_count": ghost_count,
        "out_of_inventory_count": out_of_inventory_count,
        "unsealed_count": unsealed_count,
        "ambiguous_polarity_count": ambiguous_polarity_count,
    }
    boundary_coverage = {
        lb: (
            "active_verified"
            if lb in loop_to_bnd and loop_to_bnd[lb] in active_bnd_ids
            else "missing_checker"
            if lb in loop_to_bnd and loop_to_bnd[lb] in missing_checker_bnds
            else "unknown"
        )
        for lb in LOOP_BOUNDARIES
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "audit_id": eff_aid or "unset",
        "as_of_utc": eff_as_of_str,
        "ontology_record_kind": eff_kind,
        "rule_ids": eff_rule_ids,
        "verdict": verdict,
        "absence_claimable": False,
        "declared_label": clean_decl_label,
        "declared_scope": clean_decl_scope,
        "coverage_denominator": coverage_denominator,
        "denominator": denominator,
        "placement_counts": placement_counts,
        "boundary_coverage": boundary_coverage,
        "placed_constraint_ids": sorted(con_to_plc.keys()),
        "unplaced_constraint_ids": unplaced_con_ids,
        "unchecked_boundary_ids": unchecked_loop_bnds,
        "missing_checker_boundary_ids": sorted(missing_checker_bnds),
        "open_world_missing_fact_ids": sorted(open_world_missing_ids),
        "closed_missing_violation_ids": sorted(closed_missing_vio_ids),
        "merge_candidate_ids": sorted(mgc_map.keys()),
        "blocked_action_ids": sorted(blocked_action_ids),
        "constraint_audits": constraint_audits,
        "placement_audits": placement_audits,
        "boundary_audits": boundary_audits,
        "violation_audits": violation_audits,
        "action_audits": action_audits,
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
        raise GuardrailCheckerPlacementFailure("schema_error", "report must be a mapping")
    seal = report.get("report_seal")
    if type(seal) is not str:
        raise GuardrailCheckerPlacementFailure("tamper_error", "report missing report_seal")
    try:
        expected = compute_report_seal(report)
    except Exception as exc:
        raise GuardrailCheckerPlacementFailure("tamper_error", "report seal computation failed") from exc
    return seal == expected


def _verify_and_mode(report: Mapping[str, Any], verify_source: Mapping[str, Any] | None) -> str:
    if not isinstance(report, Mapping):
        raise GuardrailCheckerPlacementFailure("schema_error", "report must be a mapping")
    _reject_unknown_keys(report, _ALLOWED_REPORT_KEYS, "report")
    if report.get("schema") != EVALUATION_SCHEMA:
        raise GuardrailCheckerPlacementFailure("schema_error", f"report.schema must be {EVALUATION_SCHEMA!r}")
    if report.get("absence_claimable") is not False:
        raise GuardrailCheckerPlacementFailure("tamper_error", "absence_claimable must be strictly False")
    if not verify_report_seal(report):
        raise GuardrailCheckerPlacementFailure("tamper_error", "report_seal verification failed")
    for fld in ("declared_label", "declared_scope"):
        val = report.get(fld)
        if type(val) is str and val != _REDACTED_LABEL and (_has_identifier_shape(val) or scan_secret_shapes(val)):
            raise GuardrailCheckerPlacementFailure("tamper_error", f"unredacted identifier/secret in {fld}")
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise GuardrailCheckerPlacementFailure("schema_error", "verify_source must be a mapping")
        rederived = evaluate_guardrail_checker_placement(**dict(verify_source))
        if rederived != dict(report):
            raise GuardrailCheckerPlacementFailure("tamper_error", "report disagrees with source re-derivation")
        return "source_rederived"
    # Seal-only cross-check: summary counts/verdict must match per-item audit lists.
    denom = report.get("denominator")
    if not isinstance(denom, Mapping):
        raise GuardrailCheckerPlacementFailure("tamper_error", "report missing denominator")
    cov = report.get("coverage_denominator")
    if not isinstance(cov, Mapping):
        raise GuardrailCheckerPlacementFailure("tamper_error", "report missing coverage_denominator")
    con_auds = report.get("constraint_audits", ())
    plc_auds = report.get("placement_audits", ())
    bnd_auds = report.get("boundary_audits", ())
    vio_auds = report.get("violation_audits", ())
    act_auds = report.get("action_audits", ())
    if not all(isinstance(x, list) for x in (con_auds, plc_auds, bnd_auds, vio_auds, act_auds)):
        raise GuardrailCheckerPlacementFailure("tamper_error", "audit lists must be lists")
    if denom.get("constraint_count") != len(con_auds):
        raise GuardrailCheckerPlacementFailure("tamper_error", "constraint_count disagrees with constraint_audits")
    if denom.get("placement_count") != len(plc_auds):
        raise GuardrailCheckerPlacementFailure("tamper_error", "placement_count disagrees with placement_audits")
    if denom.get("boundary_count") != len(bnd_auds):
        raise GuardrailCheckerPlacementFailure("tamper_error", "boundary_count disagrees with boundary_audits")
    if denom.get("violation_count") != len(vio_auds):
        raise GuardrailCheckerPlacementFailure("tamper_error", "violation_count disagrees with violation_audits")
    if denom.get("action_call_count") != len(act_auds):
        raise GuardrailCheckerPlacementFailure("tamper_error", "action_call_count disagrees with action_audits")
    if cov.get("total_constraints") != len(con_auds):
        raise GuardrailCheckerPlacementFailure("tamper_error", "coverage total_constraints disagrees with constraint_audits")
    if cov.get("placed_constraints") != len(report.get("placed_constraint_ids", ())):
        raise GuardrailCheckerPlacementFailure("tamper_error", "coverage placed_constraints disagrees with placed_constraint_ids")
    if cov.get("unplaced_constraints") != len(report.get("unplaced_constraint_ids", ())):
        raise GuardrailCheckerPlacementFailure("tamper_error", "coverage unplaced_constraints disagrees with unplaced_constraint_ids")
    if cov.get("violation_count") != len(vio_auds):
        raise GuardrailCheckerPlacementFailure("tamper_error", "coverage violation_count disagrees with violation_audits")
    if cov.get("blocked_action_count") != len(report.get("blocked_action_ids", ())):
        raise GuardrailCheckerPlacementFailure("tamper_error", "coverage blocked_action_count disagrees with blocked_action_ids")
    if cov.get("unchecked_loop_boundaries") != len(report.get("unchecked_boundary_ids", ())):
        raise GuardrailCheckerPlacementFailure("tamper_error", "coverage unchecked_loop_boundaries disagrees with unchecked_boundary_ids")
    if cov.get("missing_checker_boundaries") != len(report.get("missing_checker_boundary_ids", ())):
        raise GuardrailCheckerPlacementFailure("tamper_error", "coverage missing_checker_boundaries disagrees with missing_checker_boundary_ids")
    derived_pcounts: dict[str, int] = {k: 0 for k in sorted(PLACEMENT_CLASSES)}
    for pa in plc_auds:
        pc = pa.get("placement_class") if isinstance(pa, Mapping) else None
        if pc in derived_pcounts:
            derived_pcounts[pc] += 1
    if dict(report.get("placement_counts", {})) != derived_pcounts:
        raise GuardrailCheckerPlacementFailure("tamper_error", "placement_counts disagrees with placement_audits")
    derived_active_loops = {
        canonical_loop_boundary(str(ba.get("loop_boundary", "")))
        for ba in bnd_auds
        if isinstance(ba, Mapping) and ba.get("status") == "active_verified"
    }
    if cov.get("active_loop_boundaries") != len(derived_active_loops):
        raise GuardrailCheckerPlacementFailure("tamper_error", "active_loop_boundaries disagrees with boundary_audits")
    raw_verdict = str(report.get("verdict", ""))
    if raw_verdict == "gcp_complete_verified" or _is_favourable_label(raw_verdict):
        has_audit_gap = (
            not con_auds
            or any(isinstance(x, Mapping) and x.get("status") != "valid" for x in con_auds)
            or any(isinstance(x, Mapping) and x.get("status") != "placed_verified" for x in plc_auds)
            or any(isinstance(x, Mapping) and x.get("status") != "active_verified" for x in bnd_auds)
            or bool(vio_auds)
            or bool(report.get("unplaced_constraint_ids"))
            or bool(report.get("unchecked_boundary_ids"))
            or bool(report.get("missing_checker_boundary_ids"))
            or bool(report.get("blocked_action_ids"))
            or bool(report.get("refusals"))
            or bool(report.get("contradictions"))
            or len(derived_active_loops) < len(LOOP_BOUNDARIES)
        )
        if has_audit_gap:
            raise GuardrailCheckerPlacementFailure("tamper_error", "seal-only report claims complete verdict contradicting per-item audits")
    return "seal_only"


def _projected_verdict(report: Mapping[str, Any], mode: str) -> str:
    raw_v = str(report["verdict"])
    if mode == "seal_only" and (raw_v == "gcp_complete_verified" or _is_favourable_label(raw_v)):
        return "unknown_unverified_seal_only"
    return raw_v


def export_gcp_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    mode = _verify_and_mode(report, verify_source)
    eff_verdict = _projected_verdict(report, mode)
    subj = f"gcp:{report['audit_id']}"
    cd = report["coverage_denominator"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "gcp_verdict", "object": eff_verdict},
        {"subject": subj, "predicate": "gcp_verification_mode", "object": mode},
        {"subject": subj, "predicate": "gcp_absence_claimable", "object": "false"},
        {"subject": subj, "predicate": "gcp_total_constraints", "object": str(cd["total_constraints"])},
        {"subject": subj, "predicate": "gcp_placed_constraints", "object": str(cd["placed_constraints"])},
        {"subject": subj, "predicate": "gcp_unplaced_constraints", "object": str(cd["unplaced_constraints"])},
        {"subject": subj, "predicate": "gcp_active_loop_boundaries", "object": str(cd["active_loop_boundaries"])},
        {"subject": subj, "predicate": "gcp_unchecked_loop_boundaries", "object": str(cd["unchecked_loop_boundaries"])},
        {"subject": subj, "predicate": "gcp_missing_checker_boundaries", "object": str(cd["missing_checker_boundaries"])},
        {"subject": subj, "predicate": "gcp_violation_count", "object": str(cd["violation_count"])},
        {"subject": subj, "predicate": "gcp_merge_candidate_count", "object": str(cd["merge_candidate_count"])},
        {"subject": subj, "predicate": "gcp_blocked_action_count", "object": str(cd["blocked_action_count"])},
    ]
    for pcls, cnt in sorted(report["placement_counts"].items()):
        triples.append({"subject": subj, "predicate": f"gcp_placement_count_{pcls}", "object": str(cnt)})
    if report.get("declared_label") is not None:
        triples.append({"subject": subj, "predicate": "gcp_declared_label", "object": str(report["declared_label"])})
    for t in triples:
        t["absence_claimable"] = False
    return {
        "schema": "compose_core.gcp_kg_export/1",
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
        "gcp_complete_verified": (mode == "source_rederived" and report["verdict"] == "gcp_complete_verified"),
        "declared_label": report["declared_label"],
        "coverage_denominator": dict(report["coverage_denominator"]),
        "placement_counts": dict(report["placement_counts"]),
        "boundary_coverage": dict(report["boundary_coverage"]),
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
        "allow_action_dispatch": (mode == "source_rederived" and report["verdict"] == "gcp_complete_verified"),
        "blocked_action_ids": list(report["blocked_action_ids"]),
        "missing_checker_boundary_ids": list(report["missing_checker_boundary_ids"]),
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
        "compile_placement_clean": (mode == "source_rederived" and report["verdict"] == "gcp_complete_verified"),
        "refusals": list(report["refusals"]),
        "placement_counts": dict(report["placement_counts"]),
        "unplaced_constraint_ids": list(report["unplaced_constraint_ids"]),
        "declared_label": report["declared_label"],
        "report_seal": report["report_seal"],
    }
