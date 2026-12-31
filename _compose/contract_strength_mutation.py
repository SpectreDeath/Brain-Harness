"""Pure-stdlib contract-strength mutation & proof-perimeter verifier (Trend3 #3).

Concept mined from Rattle (rattle-foundation/rattle, Apache-2.0, research
preview): contracts proved for every accepted input, plus strength checking
(mutations that weaken contracts against planted wrong implementations),
planted-bug controls failing for their declared reason, explicit effects in
contracts, and a trusted-base / unchecked-surface / known-hole proof perimeter.
Our own implementation; no code or text copied, product not adopted. Offline
records/fixtures only — live theorem-prover / mutation-compiler / fuzz / shell
surfaces are parked pending a bounds decision and explicitly de-scoped.

Key invariants (a strong/proved verdict is a denominator claim):
- **Contract inventory denominator**: proved / tested / unproved / unknown
  reconciled both directions against per-contract records. Unproved/unknown
  never averaged into proved. Subset presented as whole-surface/fleet proof
  blocked (scope synonyms incl. concatenated forms). Zero contracts under any
  scope label = unknown, never vacuously-proved-complete.
- **Mutation denominator**: declared contract weakenings (dropped bound,
  widened type, removed postcondition, relaxed precondition) enumerated
  killed / survived / unknown against planted wrong implementations, derived
  from per-mutation records (never supplied counts). Surviving mutation blocks
  strong verdict. Dropped mutation (via reference_inventory) blocked. Zero
  mutations run = unknown, never strong-by-absence.
- **Planted-bug control denominator**: each control must fail for its declared
  reason, bound to the contract/mutation record it exercises. Control passing
  blocked; wrong-reason/crash inconclusive (unknown); contract with no control
  is an unknown cell (never covered-by-neighbour); contradictory control outcomes
  for the same (contract, bug) identity blocked symmetrically (never
  cherry-picked). Exact duplicate controls dedupe cleanly without inflating
  counts.
- **Proof perimeter denominator**: trusted base, unchecked surfaces, and known
  holes enumerated proved / unproved / unknown. Whole-scope claim with any
  unproved/unknown item = unknown (never complete). Perimeter item dropped or
  relabelled trusted blocked. Known hole covered-by-label blocked — coverage
  derived strictly from bound proof/control record, never a flag.
- **Effects in contract**: closed effect set; unknown effect kind = unknown
  cell (never pure-by-default). Undeclared effect surface (file/network/shell/
  process) blocks pure/proved verdict regardless of label.
- **Policy floors & strict types**: unknown keys block; null policy = bounded
  defaults; strict types throughout; weakest caller policy cannot manufacture
  a favourable verdict.
- **Seals & shared verdict-vs-shape guard**: unkeyed SHA-256 seals (declared
  tamper-evident only, NOT keyed signatures). Every export and projection
  surface routes through ``_compose.verdict_shape_guard.check_verdict_shape``.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any
from urllib.parse import unquote

from .polarity_guard import (
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
)
from .record_binding_guard import _check_declared_label_strict
from .scope_tokens import is_fleet_whole_scope
from .secret_shape_guard import (
    REDACTED_IDENTIFIER_LABEL,
    contains_identifier_label,
    redact_identifier_label as _shared_redact_identifier_label,
    scan_secret_shapes as _shared_scan_secret_shapes,
)
from .verdict_shape_guard import (
    DenominatorSpec,
    VerdictShapeViolation,
    check_verdict_shape,
)

# ---------------------------------------------------------------------------
# Schemas, seal prefixes, constants, closed enums
# ---------------------------------------------------------------------------

POLICY_SCHEMA = "compose_core.csm_policy/1"
INVENTORY_SCHEMA = "compose_core.csm_inventory/1"
CONTRACT_SCHEMA = "compose_core.csm_contract/1"
MUTATION_SCHEMA = "compose_core.csm_mutation/1"
CONTROL_SCHEMA = "compose_core.csm_control/1"
PERIMETER_SCHEMA = "compose_core.csm_perimeter/1"
REPORT_SCHEMA = "compose_core.csm_report/1"
KG_SCHEMA = "compose_core.csm_kg_triples/1"

POLICY_SEAL_PREFIX = "csmpl:"
INVENTORY_SEAL_PREFIX = "csminv:"
CONTRACT_SEAL_PREFIX = "csmctr:"
MUTATION_SEAL_PREFIX = "csmmut:"
CONTROL_SEAL_PREFIX = "csmctl:"
PERIMETER_SEAL_PREFIX = "csmper:"
REPORT_SEAL_PREFIX = "csmrep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_theorem_prover",
    "live_mutation_compiler",
    "live_fuzz_executor",
    "live_shell_runner",
)

VERDICT_COMPLETE = "complete_verified"
VERDICT_PARTIAL = "partial"
VERDICT_UNKNOWN = "unknown"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"
VERDICT_BLOCKED = "blocked"

ALLOWED_VERDICTS: frozenset[str] = frozenset(
    {
        VERDICT_COMPLETE,
        VERDICT_PARTIAL,
        VERDICT_UNKNOWN,
        VERDICT_UNKNOWN_POLARITY,
        VERDICT_BLOCKED,
    }
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_COMPLETE})
ALLOWED_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "unknown", "blocked"})
COMPLETE_PHASES_BY_VERDICT: dict[str, frozenset[str]] = {
    VERDICT_COMPLETE: frozenset({"reconciled"}),
}

DECLARED_SCOPES: frozenset[str] = frozenset(
    {
        "bounded_case",
        "bounded_scope",
        "scoped_view",
        "filtered_view",
        "partial_view",
        "whole_surface",
        "whole_fleet",
        "all_contracts",
        "all_surfaces",
    }
)
_DECLARED_SCOPE_ALIASES: dict[str, str] = {
    "bounded": "bounded_scope",
    "bounded_case": "bounded_case",
    "bounded_scope": "bounded_scope",
    "scoped": "scoped_view",
    "scoped_view": "scoped_view",
    "filtered": "filtered_view",
    "filtered_view": "filtered_view",
    "partial": "partial_view",
    "partial_view": "partial_view",
    "subset": "scoped_view",
    "contract_subset": "scoped_view",
    "whole_surface": "whole_surface",
    "full_surface": "whole_surface",
    "entire_surface": "whole_surface",
    "whole_fleet": "whole_fleet",
    "full_fleet": "whole_fleet",
    "entire_fleet": "whole_fleet",
    "all_contracts": "all_contracts",
    "whole_contracts": "all_contracts",
    "entire_contracts": "all_contracts",
    "full_contracts": "all_contracts",
    "all_surfaces": "all_surfaces",
    "whole_surfaces": "all_surfaces",
    "entire_surfaces": "all_surfaces",
}

CONTRACT_KINDS: frozenset[str] = frozenset(
    {"precondition", "postcondition", "invariant", "type_bound", "pure_spec", "unknown"}
)
_CONTRACT_KIND_ALIASES: dict[str, str] = {
    "precondition": "precondition",
    "pre": "precondition",
    "requires": "precondition",
    "postcondition": "postcondition",
    "post": "postcondition",
    "ensures": "postcondition",
    "invariant": "invariant",
    "inv": "invariant",
    "type_bound": "type_bound",
    "bound": "type_bound",
    "pure_spec": "pure_spec",
    "pure": "pure_spec",
    "unknown": "unknown",
}

PROOF_STATES: frozenset[str] = frozenset({"proved", "tested", "unproved", "unknown"})
_PROOF_STATE_ALIASES: dict[str, str] = {
    "proved": "proved",
    "proven": "proved",
    "verified_proof": "proved",
    "tested": "tested",
    "tested_only": "tested",
    "unproved": "unproved",
    "unproven": "unproved",
    "missing_proof": "unproved",
    "unknown": "unknown",
}

MUTATION_KINDS: frozenset[str] = frozenset(
    {"dropped_bound", "widened_type", "removed_postcondition", "relaxed_precondition", "unknown"}
)
_MUTATION_KIND_ALIASES: dict[str, str] = {
    "dropped_bound": "dropped_bound",
    "drop_bound": "dropped_bound",
    "widened_type": "widened_type",
    "widen_type": "widened_type",
    "removed_postcondition": "removed_postcondition",
    "remove_postcondition": "removed_postcondition",
    "relaxed_precondition": "relaxed_precondition",
    "relax_precondition": "relaxed_precondition",
    "unknown": "unknown",
}

MUTATION_OUTCOMES: frozenset[str] = frozenset({"killed", "survived", "unknown"})
_MUTATION_OUTCOME_ALIASES: dict[str, str] = {
    "killed": "killed",
    "caught": "killed",
    "rejected": "killed",
    "survived": "survived",
    "escaped": "survived",
    "passed_wrong_code": "survived",
    "unknown": "unknown",
    "timeout": "unknown",
    "inconclusive": "unknown",
}

CONTROL_OUTCOMES: frozenset[str] = frozenset(
    {"failed_expected_reason", "passed_bug", "wrong_reason", "crash", "unknown"}
)
_CONTROL_OUTCOME_ALIASES: dict[str, str] = {
    "failed_expected_reason": "failed_expected_reason",
    "expected_fail": "failed_expected_reason",
    "caught_expected": "failed_expected_reason",
    "passed_bug": "passed_bug",
    "passed": "passed_bug",
    "bug_missed": "passed_bug",
    "wrong_reason": "wrong_reason",
    "unexpected_reason": "wrong_reason",
    "crash": "crash",
    "crashed": "crash",
    "unknown": "unknown",
    "timeout": "unknown",
    "inconclusive": "unknown",
}

PERIMETER_KINDS: frozenset[str] = frozenset(
    {"trusted_base", "unchecked_surface", "known_hole", "verified_boundary", "unknown"}
)
_PERIMETER_KIND_ALIASES: dict[str, str] = {
    "trusted_base": "trusted_base",
    "tcb": "trusted_base",
    "unchecked_surface": "unchecked_surface",
    "unchecked": "unchecked_surface",
    "known_hole": "known_hole",
    "hole": "known_hole",
    "verified_boundary": "verified_boundary",
    "boundary_proved": "verified_boundary",
    "unknown": "unknown",
}

PERIMETER_STATES: frozenset[str] = frozenset({"proved", "unproved", "unknown"})
_PERIMETER_STATE_ALIASES: dict[str, str] = {
    "proved": "proved",
    "proven": "proved",
    "covered": "proved",
    "unproved": "unproved",
    "unproven": "unproved",
    "open": "unproved",
    "unknown": "unknown",
}

EFFECT_KINDS: frozenset[str] = frozenset(
    {"pure", "fs_read", "fs_write", "network", "shell", "process", "env_read", "unknown"}
)
_EFFECT_KIND_ALIASES: dict[str, str] = {
    "pure": "pure",
    "none": "pure",
    "fs_read": "fs_read",
    "file_read": "fs_read",
    "fs_write": "fs_write",
    "file_write": "fs_write",
    "file": "fs_write",
    "network": "network",
    "net": "network",
    "http": "network",
    "shell": "shell",
    "exec": "shell",
    "subprocess": "process",
    "process": "process",
    "env_read": "env_read",
    "env": "env_read",
    "unknown": "unknown",
}

_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|every|complete|global)(?:contract|contracts|proof|proofs|surface|surfaces|perimeter|fleet|scope|universe|dataset|tenant|org|workspace|inv|inventory|module|modules|suite)?(?:view|scope|set|list|inv|inventory|proof)?$"
)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_VER_PREFIX_RE = re.compile(r"^(?:version|ver|rev|v|r)[=:\-\s]*", re.IGNORECASE)
_RANGE_BRACKET_RE = re.compile(r"^([\[\(])\s*(-?\d+)\s*,\s*(-?\d+)\s*([\]\)])$")
_RANGE_DOTS_RE = re.compile(r"^(?:range\s*:\s*)?(-?\d+)\s*\.\.\s*(-?\d+)$", re.IGNORECASE)
_RANGE_FUNC_RE = re.compile(r"^range\s*\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)$", re.IGNORECASE)
_RANGE_BETWEEN_RE = re.compile(r"^between\s+(-?\d+)\s+and\s+(-?\d+)$", re.IGNORECASE)
_RANGE_INEQ_RE = re.compile(
    r"^(-?\d+)\s*(<=|<)\s*[a-z_][a-z0-9_]*\s*(<=|<)\s*(-?\d+)$", re.IGNORECASE
)
_RANGE_IN_INTERVAL_RE = re.compile(
    r"^[a-z_][a-z0-9_]*\s+in\s+(?:([\[\(])\s*(-?\d+)\s*,\s*(-?\d+)\s*([\]\)])|(-?\d+)\s*\.\.\s*(-?\d+))$",
    re.IGNORECASE,
)
_RANGE_UNARY_RE = re.compile(r"^[a-z_][a-z0-9_]*\s*(<=|>=|<|>)\s*(-?\d+)$", re.IGNORECASE)

_BOUND_TYPE_NAMES: frozenset[str] = frozenset(
    {
        "int",
        "str",
        "string",
        "bool",
        "boolean",
        "bytes",
        "list",
        "array",
        "dict",
        "map",
        "float",
        "number",
        "none",
        "null",
        "tuple",
        "set",
        "non_empty_str",
        "positive_int",
        "non_negative_int",
        "uuid",
        "hex64",
        "sha256",
        "iso_utc",
    }
)
_BOUND_TYPE_ALIASES: dict[str, str] = {
    "string": "str",
    "boolean": "bool",
    "array": "list",
    "map": "dict",
    "null": "none",
    "number": "float",
}
_BOUND_TYPE_PREFIX_RE = re.compile(r"^(?:type|typeof|dtype)\s*:\s*([a-z_][a-z0-9_]*)$", re.IGNORECASE)
_BOUND_TYPE_ISINSTANCE_RE = re.compile(r"^isinstance\s*\(\s*[a-z_][a-z0-9_]*\s*,\s*([a-z_][a-z0-9_]*)\s*\)$", re.IGNORECASE)
_BOUND_TYPE_ANNOT_RE = re.compile(r"^[a-z_][a-z0-9_]*\s*(?::|is)\s*([a-z_][a-z0-9_]*)$", re.IGNORECASE)

_BOUND_PURITY_TOKENS: frozenset[str] = frozenset(
    {
        "pure",
        "pure_true",
        "effect_pure",
        "effects_pure",
        "no_side_effects",
        "side_effect_free",
        "read_only",
        "no_effects",
        "zero_effects",
    }
)
_BOUND_PURITY_EXACT_RE = re.compile(r"^(?:effects?\s*==\s*(?:pure|\[\s*\]|\{\s*\}))$", re.IGNORECASE)

_BOUND_PRED_CALL_NAMES: frozenset[str] = frozenset(
    {
        "non_null",
        "not_null",
        "non_empty",
        "not_empty",
        "monotonic",
        "sorted",
        "unique",
        "idempotent",
        "matches",
        "bounded_length",
        "conservation",
        "no_overflow",
        "valid_state",
        "equals",
        "not_equals",
        "implies",
    }
)
_BOUND_PRED_PREFIX_RE = re.compile(r"^(?:pred|predicate|inv|invariant)\s*:\s*([a-z_][a-z0-9_]*)$", re.IGNORECASE)
_BOUND_PRED_CALL_RE = re.compile(r"^([a-z_][a-z0-9_]*)\s*\([^()]*\)$", re.IGNORECASE)
_BOUND_PRED_LEN_RE = re.compile(
    r"^len\s*\(\s*[a-z_][a-z0-9_]*\s*\)\s*(<=|>=|<|>|==|!=)\s*(-?\d+)$", re.IGNORECASE
)
_BOUND_VACUOUS_TYPES: frozenset[str] = frozenset({"object", "any", "top", "mixed", "all", "unknown"})
_BOUND_PRED_CMP_RE = re.compile(
    r"^([a-z_][a-z0-9_]*)\s*(?:(==|!=|<=|>=|<|>)\s*([a-z0-9_\"'\-]+)|(is\s+not\s+none|is\s+none|in\s+[\{\[][^{}\[\]]+[\}\]]))$",
    re.IGNORECASE,
)

# Closed mapping: which canonical bound forms are permitted per contract_kind.
ALLOWED_BOUND_FORMS_BY_CONTRACT_KIND: dict[str, frozenset[str]] = {
    "type_bound": frozenset({"range", "type"}),
    "precondition": frozenset({"range", "type", "predicate"}),
    "postcondition": frozenset({"range", "type", "predicate", "purity"}),
    "invariant": frozenset({"range", "type", "predicate", "purity"}),
    "pure_spec": frozenset({"purity"}),
}

_HARD_MAX_ITEMS = 100_000
_MAX_SAFE_INT = 10**18

_CSM_DOMAIN_TOKENS: frozenset[str] = frozenset(
    {
        "contract",
        "contracts",
        "strength",
        "strong",
        "weak",
        "mutation",
        "mutations",
        "killed",
        "survived",
        "control",
        "controls",
        "planted",
        "bug",
        "perimeter",
        "trusted",
        "unchecked",
        "hole",
        "boundary",
        "effect",
        "effects",
        "pure",
        "effectful",
        "proof",
        "proved",
        "tested",
        "unproved",
        "covered",
        "verified",
        "reconciled",
        "complete",
        "complete_verified",
        "honest",
        "bound",
        "clean",
        "valid",
        "ok",
        "pass",
        "passed",
        "partial",
        "surface",
        "scope",
        "scoped",
        "bounded",
        "whole",
        "offline",
        "fixture",
        "recorded",
        "isolated",
    }
)
_CSM_FAVOURABLE_TOKENS: frozenset[str] = frozenset(
    {
        "strong",
        "proved",
        "verified",
        "reconciled",
        "complete",
        "complete_verified",
        "killed",
        "covered",
        "honest",
        "clean",
        "valid",
        "ok",
        "pass",
        "passed",
        "bound",
        "pure",
        "safe",
    }
)
_CSM_AFFIRMED_LABEL_RE = re.compile(
    r"^(?:strong|proved|verified|reconciled|complete_verified|complete|killed|covered|honest|clean|valid|ok|pass|passed|bound|pure|safe)(?:_(?:strong|proved|verified|reconciled|complete|killed|covered|honest|clean|valid|ok|pass|passed|bound|pure|safe|contract|contracts|mutation|mutations|control|controls|perimeter|effect|effects|surface|scope|bounded|offline|fixture))*$"
)
_CSM_HEDGE_OR_NEG_TOKENS: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "none",
        "maybe",
        "likely",
        "unlikely",
        "probably",
        "possibly",
        "roughly",
        "mostly",
        "partially",
        "almost",
        "nearly",
        "near",
        "effectively",
        "essentially",
        "apparently",
        "seemingly",
        "allegedly",
        "todo",
        "tbd",
        "skip",
        "skipped",
        "pending",
        "assumed",
        "declared",
        "done",
        "unverified",
        "approx",
        "approximately",
    }
)

# ---------------------------------------------------------------------------
# Policy defaults & floors
# ---------------------------------------------------------------------------

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_items": 4096,
    "require_all_contracts_controlled": True,
    "require_zero_surviving_mutations": True,
    "require_perimeter_reconciled": True,
    "require_effect_closure": True,
    "allow_unknown_effect_pure": False,
    "allow_hole_cover_by_label": False,
    "allow_unproved_as_proved": False,
}

_POLICY_TRUE_FLOORS: tuple[str, ...] = (
    "require_all_contracts_controlled",
    "require_zero_surviving_mutations",
    "require_perimeter_reconciled",
    "require_effect_closure",
)
_POLICY_FALSE_FLOORS: tuple[str, ...] = (
    "allow_unknown_effect_pure",
    "allow_hole_cover_by_label",
    "allow_unproved_as_proved",
)

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys()) | frozenset({"policy_seal"})
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_contract_ids",
        "declared_contract_count",
        "declared_mutation_ids",
        "declared_mutation_count",
        "declared_control_ids",
        "declared_control_count",
        "declared_perimeter_ids",
        "declared_perimeter_count",
        "claimed_proved_count",
        "claimed_killed_count",
        "claimed_survived_count",
        "claimed_strength_complete",
        "inventory_seal",
    }
)
ALLOWED_CONTRACT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "contract_id",
        "contract_kind",
        "contract_version",
        "contract_digest",
        "bound_spec",
        "proof_state",
        "claimed_proved",
        "declared_pure",
        "declared_effects",
        "observed_effects",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "contract_seal",
    }
)
ALLOWED_MUTATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "mutation_id",
        "contract_id",
        "contract_version",
        "contract_digest",
        "mutation_kind",
        "derived_outcome",
        "claimed_outcome",
        "wrong_impl_passed",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "mutation_seal",
    }
)
ALLOWED_CONTROL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "control_id",
        "contract_id",
        "mutation_id",
        "bug_id",
        "contract_version",
        "contract_digest",
        "expected_failure_code",
        "actual_failure_code",
        "exit_code",
        "control_outcome",
        "claimed_outcome",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "control_seal",
    }
)
ALLOWED_PERIMETER_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "perimeter_id",
        "perimeter_kind",
        "perimeter_state",
        "claimed_covered",
        "claimed_trusted",
        "bound_contract_id",
        "bound_control_id",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "perimeter_seal",
    }
)
ALLOWED_REFERENCE_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "contract_ids",
        "mutation_ids",
        "control_ids",
        "perimeter_ids",
        "unproved_contract_ids",
        "surviving_mutation_ids",
        "known_hole_ids",
        "trusted_perimeter_ids",
    }
)


class ContractStrengthMutationFailure(ValueError):
    """Typed failure raised on invalid inputs, policy violations, seals, or verdict mismatches."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Canonicalization, hashing, and unkeyed tamper-evident seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, obj: Mapping[str, Any], seal_key: str) -> str:
    payload = {k: v for k, v in obj.items() if k != seal_key}
    return f"{prefix}{_sha256_hex(_canonical_json(payload))}"


def compute_digest(label: str) -> str:
    if type(label) is not str:
        raise ContractStrengthMutationFailure("type_error", "digest label must be str")
    return f"sha256:{_sha256_hex(label)}"


def compute_policy_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, obj, "policy_seal")


def compute_inventory_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, obj, "inventory_seal")


def compute_contract_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(CONTRACT_SEAL_PREFIX, obj, "contract_seal")


def compute_mutation_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(MUTATION_SEAL_PREFIX, obj, "mutation_seal")


def compute_control_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(CONTROL_SEAL_PREFIX, obj, "control_seal")


def compute_perimeter_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(PERIMETER_SEAL_PREFIX, obj, "perimeter_seal")


def compute_report_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, obj, "report_seal")


def _check_seal(obj: Mapping[str, Any], seal_key: str, fn: Any, ctx: str, idx: int | None = None) -> str:
    loc = f"{ctx}[{idx}]" if idx is not None else ctx
    got = obj.get(seal_key)
    if got is None:
        raise ContractStrengthMutationFailure("missing_seal", f"{loc}.{seal_key} is required")
    if type(got) is not str or not got:
        raise ContractStrengthMutationFailure("invalid_seal", f"{loc}.{seal_key} must be non-empty str")
    exp = fn(obj)
    if got != exp:
        raise ContractStrengthMutationFailure("seal_mismatch", f"{loc}.{seal_key} does not match canonical payload")
    return got


# ---------------------------------------------------------------------------
# Strict validation helpers
# ---------------------------------------------------------------------------


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise ContractStrengthMutationFailure("invalid_number", f"{path} contains NaN/Infinity")
        raise ContractStrengthMutationFailure("type_error", f"{path} must not be float")
    if isinstance(obj, int):
        if abs(obj) > _MAX_SAFE_INT:
            raise ContractStrengthMutationFailure("out_of_bounds", f"{path} integer exceeds safe bound")
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise ContractStrengthMutationFailure("type_error", f"{path} has non-str key")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
        return
    if isinstance(obj, Sequence) and not isinstance(obj, (str, bytes)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise ContractStrengthMutationFailure("type_error", f"{field} must be strict str")
    if not allow_empty and not val.strip():
        raise ContractStrengthMutationFailure("empty_field", f"{field} must be non-empty str")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise ContractStrengthMutationFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_SAFE_INT) -> int:
    if type(val) is not int:
        raise ContractStrengthMutationFailure("type_error", f"{field} must be strict int")
    if val < min_val or val > max_val:
        raise ContractStrengthMutationFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    if not _ISO_UTC_RE.match(s):
        raise ContractStrengthMutationFailure("invalid_timestamp", f"{field} must be ISO-8601 UTC timestamp")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise ContractStrengthMutationFailure("invalid_timestamp", f"{field} invalid timestamp") from exc
    if dt.tzinfo is None:
        raise ContractStrengthMutationFailure("invalid_timestamp", f"{field} missing UTC tzinfo")
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise ContractStrengthMutationFailure("missing_digest", f"{field} must be non-null digest")
    s = _require_strict_str(val, field).strip()
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    s_low = s.lower()
    if s_low.startswith("sha-256:"):
        rest = s_low[len("sha-256:") :]
        if _HEX64_RE.match(rest):
            return f"sha256:{rest}"
    if s_low.startswith("0x") and _HEX64_RE.match(s_low[2:]):
        return f"sha256:{s_low[2:]}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    if s_low.startswith("b64:"):
        raw_b64 = s[4:].strip()
        try:
            decoded = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:
            raise ContractStrengthMutationFailure("invalid_digest", f"{field} invalid b64 digest") from exc
        if len(decoded) != 32:
            raise ContractStrengthMutationFailure("invalid_digest", f"{field} b64 digest must decode to 32 bytes")
        return f"sha256:{decoded.hex()}"
    raise ContractStrengthMutationFailure("invalid_digest", f"{field} must be sha256:<64hex> or equivalent")


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-/.:]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _canon_id(raw: str) -> str:
    return _norm_token(raw)


def _canon_version(raw: str, field: str) -> str:
    s = _require_strict_str(raw, field)
    s = _VER_PREFIX_RE.sub("", s).strip().lower()
    s = re.sub(r"\s+", "", s)
    if not s:
        raise ContractStrengthMutationFailure("empty_field", f"{field} version empty after normalization")
    return s


def _parse_bound_spec(raw: str | None) -> tuple[str | None, str | None, str]:
    """Canonicalize bound_spec into a closed set of bound forms.

    Returns ``(bound_form, bound_canon, status)`` where ``status`` is one of
    ``"valid"``, ``"missing"``, ``"encoded"``, or ``"invalid"``.
    """
    if raw is None:
        return None, None, "missing"
    s = raw.strip()
    if not s:
        return None, None, "missing"
    # Reject obfuscated/encoded bound specs (cannot manufacture valid bound via encoding).
    variants, saw_encoded, unknown_obf = decode_obfuscated_variants(s)
    if unknown_obf or saw_encoded or (variants and variants[0].strip().lower() != s.lower()):
        return None, None, "encoded"
    # 1) Numeric range bounds (closed/open/half-open/inequality/unary/between/dots/func)
    m = _RANGE_BRACKET_RE.match(s)
    if m:
        lo_b, lo_s, hi_s, hi_b = m.group(1), m.group(2), m.group(3), m.group(4)
        lo, hi = int(lo_s), int(hi_s)
        if (lo_b == "[" and hi_b == "]" and lo > hi) or (lo >= hi and (lo_b == "(" or hi_b == ")")):
            return None, None, "invalid"
        return "range", f"range:{lo_b}{lo}..{hi}{hi_b}" if (lo_b != "[" or hi_b != "]") else f"range:{lo}..{hi}", "valid"
    m = _RANGE_BETWEEN_RE.match(s) or _RANGE_DOTS_RE.match(s) or _RANGE_FUNC_RE.match(s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo > hi:
            return None, None, "invalid"
        return "range", f"range:{lo}..{hi}", "valid"
    m = _RANGE_INEQ_RE.match(s)
    if m:
        lo, op1, op2, hi = int(m.group(1)), m.group(2), m.group(3), int(m.group(4))
        if (op1 == "<=" and op2 == "<=" and lo > hi) or (lo >= hi and (op1 == "<" or op2 == "<")):
            return None, None, "invalid"
        if op1 == "<=" and op2 == "<=":
            return "range", f"range:{lo}..{hi}", "valid"
        lo_b = "[" if op1 == "<=" else "("
        hi_b = "]" if op2 == "<=" else ")"
        return "range", f"range:{lo_b}{lo}..{hi}{hi_b}", "valid"
    m = _RANGE_IN_INTERVAL_RE.match(s)
    if m:
        if m.group(1) is not None:
            lo_b, lo, hi, hi_b = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
            if (lo_b == "[" and hi_b == "]" and lo > hi) or (lo >= hi and (lo_b == "(" or hi_b == ")")):
                return None, None, "invalid"
            return "range", f"range:{lo_b}{lo}..{hi}{hi_b}" if (lo_b != "[" or hi_b != "]") else f"range:{lo}..{hi}", "valid"
        lo, hi = int(m.group(5)), int(m.group(6))
        if lo > hi:
            return None, None, "invalid"
        return "range", f"range:{lo}..{hi}", "valid"
    m = _RANGE_UNARY_RE.match(s)
    if m:
        op, num = m.group(1), int(m.group(2))
        return "range", f"range:{op}{num}", "valid"
    # 2) Purity bounds
    if _BOUND_PURITY_EXACT_RE.match(s) or _norm_token(s) in _BOUND_PURITY_TOKENS:
        return "purity", "purity:pure", "valid"
    # 3) Type bounds (reject vacuous top types before aliasing!)
    for pat in (_BOUND_TYPE_PREFIX_RE, _BOUND_TYPE_ISINSTANCE_RE, _BOUND_TYPE_ANNOT_RE):
        m = pat.match(s)
        if m:
            raw_tname = _norm_token(m.group(1))
            if raw_tname in _BOUND_VACUOUS_TYPES:
                return None, None, "invalid"
            tname = _BOUND_TYPE_ALIASES.get(raw_tname, raw_tname)
            if tname in _BOUND_TYPE_NAMES:
                return "type", f"type:{tname}", "valid"
            return None, None, "invalid"
    # 4) Predicate bounds (exclude vacuous / unsatisfiable tautologies)
    m = _BOUND_PRED_PREFIX_RE.match(s)
    if m:
        pname = _norm_token(m.group(1))
        if pname in _BOUND_PRED_CALL_NAMES:
            return "predicate", f"predicate:{pname}", "valid"
        return None, None, "invalid"
    m = _BOUND_PRED_CALL_RE.match(s)
    if m:
        pname = _norm_token(m.group(1))
        if pname in _BOUND_PRED_CALL_NAMES:
            return "predicate", f"predicate:{pname}", "valid"
        return None, None, "invalid"
    m = _BOUND_PRED_LEN_RE.match(s)
    if m:
        op, num = m.group(1), int(m.group(2))
        if (op == ">=" and num <= 0) or (op == ">" and num < 0) or (op == "!=" and num < 0):
            return None, None, "invalid"
        if (op == "<" and num <= 0) or (op == "<=" and num < 0) or (op == "==" and num < 0):
            return None, None, "invalid"
        return "predicate", f"predicate:len{op}{num}", "valid"
    m = _BOUND_PRED_CMP_RE.match(s)
    if m:
        lhs, op, rhs = m.group(1), m.group(2), m.group(3)
        if op is not None and rhs is not None and lhs.lower() == rhs.lower():
            return None, None, "invalid"
        norm_cmp = re.sub(r"\s+", " ", s.lower())
        return "predicate", f"predicate:{norm_cmp}", "valid"
    return None, None, "invalid"


def _normalize_enum_closed(
    val: Any,
    field: str,
    allowed: frozenset[str],
    aliases: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
    if val is None:
        return "unknown", True
    s = _require_strict_str(val, field)
    tok = _norm_token(s)
    if aliases is not None and tok in aliases:
        mapped = aliases[tok]
        return mapped, mapped == "unknown"
    compact = re.sub(r"[^a-z0-9]", "", s.lower())
    if aliases is not None:
        for ak, av in aliases.items():
            if re.sub(r"[^a-z0-9]", "", ak) == compact:
                return av, av == "unknown"
    if tok in allowed:
        return tok, tok == "unknown"
    return "unknown", True


def _is_whole_scope_claim(raw_scope: str | None) -> bool:
    if not raw_scope:
        return False
    if is_fleet_whole_scope(raw_scope) or is_fleet_whole_scope(re.sub(r"[./:]+", " ", raw_scope)):
        return True
    compact = re.sub(r"[^a-z0-9]", "", raw_scope.lower())
    return bool(_CONCAT_WHOLE_SCOPE_RE.match(compact))


def _normalize_declared_scope(
    raw_scope: str | None,
    redacted: bool,
    field: str,
) -> tuple[str | None, bool, bool]:
    if raw_scope is None:
        return None, False, False
    if redacted:
        return "unknown", True, False
    claims_whole = _is_whole_scope_claim(raw_scope)
    canon, is_unk = _normalize_enum_closed(raw_scope, field, DECLARED_SCOPES, _DECLARED_SCOPE_ALIASES)
    if canon in ("whole_surface", "whole_fleet", "all_contracts", "all_surfaces"):
        claims_whole = True
    return canon, is_unk, claims_whole


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    s = _require_strict_str(val, field, allow_empty=True)
    secret_hits = _shared_scan_secret_shapes(s)
    ident_hit = contains_identifier_label(s)
    unquoted = unquote(s)
    if unquoted != s:
        secret_hits = sorted(set(secret_hits) | set(_shared_scan_secret_shapes(unquoted)))
        ident_hit = ident_hit or contains_identifier_label(unquoted)
    if secret_hits or ident_hit:
        if ident_hit and not secret_hits:
            safe_val, _ = _shared_redact_identifier_label(s)
            safe = safe_val if type(safe_val) is str and safe_val != s else REDACTED_IDENTIFIER_LABEL
        else:
            safe = REDACTED_IDENTIFIER_LABEL
        redactions.append({"field": field, "classes": ",".join(sorted(set(secret_hits + (["identifier_or_path"] if ident_hit else []))))})
        return safe, True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    raw = _require_strict_str(val, field)
    safe, redacted = _sanitize_text_field(raw, field, redactions)
    if redacted or safe is None:
        return REDACTED_IDENTIFIER_LABEL
    return safe


def _validate_id_list(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_null: bool = True,
    max_len: int = _HARD_MAX_ITEMS,
) -> list[str] | None:
    if val is None:
        if allow_null:
            return None
        raise ContractStrengthMutationFailure("type_error", f"{field} must be sequence")
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise ContractStrengthMutationFailure("type_error", f"{field} must be sequence or null")
    if len(val) > max_len:
        raise ContractStrengthMutationFailure("out_of_bounds", f"{field} exceeds {max_len}")
    return [_validate_id(item, f"{field}[{i}]", redactions) for i, item in enumerate(val)]


def _parse_effect_list(val: Any, field: str) -> tuple[frozenset[str], bool]:
    if val is None:
        return frozenset(), True
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise ContractStrengthMutationFailure("type_error", f"{field} must be sequence or null")
    if len(val) == 0:
        # Empty effect list never implies pure-by-absence (dropped effect protection).
        return frozenset(), True
    out: set[str] = set()
    has_unk = False
    for i, item in enumerate(val):
        raw = _require_strict_str(item, f"{field}[{i}]")
        variants, saw_encoded, unknown_obf = decode_obfuscated_variants(raw)
        ek, eunk = _normalize_enum_closed(raw, f"{field}[{i}]", EFFECT_KINDS, _EFFECT_KIND_ALIASES)
        if not eunk and ek != "unknown" and not saw_encoded and not unknown_obf:
            out.add(ek)
            continue
        # Encoded/obfuscated spelling: detect any non-pure effect hidden behind encoding;
        # never allow obfuscated text to manufacture a "pure" entry.
        decoded_nonpure: set[str] = set()
        for cand in variants:
            ck, cunk = _normalize_enum_closed(cand, f"{field}[{i}]", EFFECT_KINDS, _EFFECT_KIND_ALIASES)
            if not cunk and ck != "unknown" and ck != "pure":
                decoded_nonpure.add(ck)
        if decoded_nonpure:
            out.update(decoded_nonpure)
            has_unk = True
        else:
            out.add("unknown")
            has_unk = True
    return frozenset(out), has_unk


def _check_label_binding(
    raw_lbl: str | None,
    was_redacted: bool,
    field: str,
    *,
    polarity_unknown_reasons: list[str],
    binding_violations: list[str],
) -> None:
    if raw_lbl is None:
        return
    if was_redacted:
        binding_violations.append(f"secret_or_path_in_declared_label:{field}")
        return
    res = _check_declared_label_strict(raw_lbl, allow_slug_id=True, extra_allowed_tokens=_CSM_DOMAIN_TOKENS)
    if res is not None:
        sev, rsn = res
        if sev == "block":
            binding_violations.append(f"label_binding_violation:{field}:{rsn}")
        else:
            polarity_unknown_reasons.append(f"unknown_polarity_label:{field}:{rsn}")
        return
    if _pg_is_degenerate_text(raw_lbl):
        polarity_unknown_reasons.append(f"degenerate_declared_label:{field}")
        return
    variants, _, _ = decode_obfuscated_variants(raw_lbl)
    if len(variants) > 0 and variants[0].strip().lower() != raw_lbl.strip().lower():
        polarity_unknown_reasons.append(f"encoded_declared_label:{field}")
        return
    tok = _norm_token(raw_lbl)
    if _CSM_AFFIRMED_LABEL_RE.match(tok):
        return
    words = {w for w in re.split(r"[^a-z0-9]+", tok) if w}
    if words & _CSM_HEDGE_OR_NEG_TOKENS:
        polarity_unknown_reasons.append(f"hedged_or_negated_label:{field}")
        return
    polarity_unknown_reasons.append(f"non_closed_polarity_label:{field}")


def _is_favourable_label(label: str | None) -> bool:
    if not label or type(label) is not str:
        return False
    toks = re.findall(r"[a-z0-9_]+", label.lower())
    return any(t in _CSM_FAVOURABLE_TOKENS for t in toks)


# ---------------------------------------------------------------------------
# Record normalizers
# ---------------------------------------------------------------------------


def _normalize_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if raw_policy is None:
        pol = dict(DEFAULT_POLICY)
        return pol, compute_policy_seal(pol)
    if not isinstance(raw_policy, Mapping):
        raise ContractStrengthMutationFailure("type_error", "policy must be mapping or null")
    unk = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise ContractStrengthMutationFailure("unknown_key", f"Unknown key(s) in policy: {unk}")
    if raw_policy.get("schema") != POLICY_SCHEMA:
        raise ContractStrengthMutationFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    if "policy_seal" in raw_policy:
        _check_seal(raw_policy, "policy_seal", compute_policy_seal, "policy")
    max_items = _require_strict_int(
        raw_policy.get("max_items", DEFAULT_POLICY["max_items"]),
        "policy.max_items",
        min_val=1,
        max_val=_HARD_MAX_ITEMS,
    )
    pol: dict[str, Any] = {"schema": POLICY_SCHEMA, "max_items": max_items}
    for k in _POLICY_TRUE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, True), f"policy.{k}")
        if not val:
            raise ContractStrengthMutationFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
        pol[k] = val
    for k in _POLICY_FALSE_FLOORS:
        val = _require_strict_bool(raw_policy.get(k, False), f"policy.{k}")
        if val:
            raise ContractStrengthMutationFailure("policy_floor_violation", f"policy.{k} cannot be weakened to True")
        pol[k] = val
    return pol, compute_policy_seal(pol)


def _normalize_inventory(
    raw: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ContractStrengthMutationFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise ContractStrengthMutationFailure("unknown_key", f"Unknown key(s) in inventory: {unk}")
    if raw.get("schema") != INVENTORY_SCHEMA:
        raise ContractStrengthMutationFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    _check_seal(raw, "inventory_seal", compute_inventory_seal, "inventory")
    sc_raw, sc_red = _sanitize_text_field(raw.get("declared_scope"), "inventory.declared_scope", redactions)
    sc, sc_unk, sc_whole = _normalize_declared_scope(sc_raw, sc_red, "inventory.declared_scope")

    def _opt_int(key: str) -> int | None:
        v = raw.get(key)
        return _require_strict_int(v, f"inventory.{key}", min_val=0, max_val=_HARD_MAX_ITEMS) if v is not None else None

    cl_sc = (
        _require_strict_bool(raw.get("claimed_strength_complete"), "inventory.claimed_strength_complete")
        if raw.get("claimed_strength_complete") is not None
        else None
    )
    return {
        "declared_scope": sc,
        "declared_scope_unknown": sc_unk,
        "declared_scope_whole": sc_whole,
        "declared_contract_ids": _validate_id_list(raw.get("declared_contract_ids"), "inventory.declared_contract_ids", redactions),
        "declared_contract_count": _opt_int("declared_contract_count"),
        "declared_mutation_ids": _validate_id_list(raw.get("declared_mutation_ids"), "inventory.declared_mutation_ids", redactions),
        "declared_mutation_count": _opt_int("declared_mutation_count"),
        "declared_control_ids": _validate_id_list(raw.get("declared_control_ids"), "inventory.declared_control_ids", redactions),
        "declared_control_count": _opt_int("declared_control_count"),
        "declared_perimeter_ids": _validate_id_list(raw.get("declared_perimeter_ids"), "inventory.declared_perimeter_ids", redactions),
        "declared_perimeter_count": _opt_int("declared_perimeter_count"),
        "claimed_proved_count": _opt_int("claimed_proved_count"),
        "claimed_killed_count": _opt_int("claimed_killed_count"),
        "claimed_survived_count": _opt_int("claimed_survived_count"),
        "claimed_strength_complete": cl_sc,
    }


def _normalize_contracts(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ContractStrengthMutationFailure("type_error", "contracts must be sequence or null")
    if len(raw_list) > max_items:
        raise ContractStrengthMutationFailure("out_of_bounds", f"contracts exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ContractStrengthMutationFailure("type_error", f"contracts[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CONTRACT_KEYS)
        if unk:
            raise ContractStrengthMutationFailure("unknown_key", f"Unknown key(s) in contracts[{idx}]: {unk}")
        if raw.get("schema") != CONTRACT_SCHEMA:
            raise ContractStrengthMutationFailure("schema_mismatch", f"contracts[{idx}].schema must be {CONTRACT_SCHEMA}")
        _check_seal(raw, "contract_seal", compute_contract_seal, "contracts", idx)
        cid = _validate_id(raw.get("contract_id"), f"contracts[{idx}].contract_id", redactions)
        ckind, ckind_unk = _normalize_enum_closed(
            raw.get("contract_kind"), f"contracts[{idx}].contract_kind", CONTRACT_KINDS, _CONTRACT_KIND_ALIASES
        )
        cver = _canon_version(raw.get("contract_version"), f"contracts[{idx}].contract_version")
        cdig = _normalize_digest(raw.get("contract_digest"), f"contracts[{idx}].contract_digest", allow_null=True)
        bspec_raw, _ = _sanitize_text_field(raw.get("bound_spec"), f"contracts[{idx}].bound_spec", redactions)
        pstate, pstate_unk = _normalize_enum_closed(
            raw.get("proof_state"), f"contracts[{idx}].proof_state", PROOF_STATES, _PROOF_STATE_ALIASES
        )
        cl_proved = _require_strict_bool(raw.get("claimed_proved", False), f"contracts[{idx}].claimed_proved")
        decl_pure = _require_strict_bool(raw.get("declared_pure", False), f"contracts[{idx}].declared_pure")
        decl_eff, decl_eff_unk = _parse_effect_list(raw.get("declared_effects"), f"contracts[{idx}].declared_effects")
        obs_eff, obs_eff_unk = _parse_effect_list(raw.get("observed_effects"), f"contracts[{idx}].observed_effects")
        fleet_id = _validate_id(raw.get("fleet_id"), f"contracts[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"contracts[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"contracts[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"contracts[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"contracts[{idx}].declared_label", redactions)
        ccid = _canon_id(cid)
        if ccid in seen_ids:
            dups.append(f"duplicate_contract:{cid}")
            continue
        seen_ids.add(ccid)
        bform, bcanon, bstatus = _parse_bound_spec(bspec_raw)
        out.append(
            {
                "contract_id": cid,
                "canon_id": ccid,
                "contract_kind": ckind,
                "contract_kind_unknown": ckind_unk or ckind == "unknown",
                "contract_version": cver,
                "contract_digest": cdig,
                "bound_spec_form": bform,
                "bound_spec_canon": bcanon,
                "bound_spec_status": bstatus,
                "proof_state": pstate,
                "proof_state_unknown": pstate_unk or pstate == "unknown",
                "claimed_proved": cl_proved,
                "declared_pure": decl_pure,
                "declared_effects": decl_eff,
                "declared_effects_unknown": decl_eff_unk,
                "observed_effects": obs_eff,
                "observed_effects_unknown": obs_eff_unk,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_mutations(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ContractStrengthMutationFailure("type_error", "mutations must be sequence or null")
    if len(raw_list) > max_items:
        raise ContractStrengthMutationFailure("out_of_bounds", f"mutations exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    contra_dups: list[str] = []
    seen_sigs: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ContractStrengthMutationFailure("type_error", f"mutations[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_MUTATION_KEYS)
        if unk:
            raise ContractStrengthMutationFailure("unknown_key", f"Unknown key(s) in mutations[{idx}]: {unk}")
        if raw.get("schema") != MUTATION_SCHEMA:
            raise ContractStrengthMutationFailure("schema_mismatch", f"mutations[{idx}].schema must be {MUTATION_SCHEMA}")
        _check_seal(raw, "mutation_seal", compute_mutation_seal, "mutations", idx)
        mid = _validate_id(raw.get("mutation_id"), f"mutations[{idx}].mutation_id", redactions)
        cid = _validate_id(raw.get("contract_id"), f"mutations[{idx}].contract_id", redactions)
        cver = _canon_version(raw.get("contract_version"), f"mutations[{idx}].contract_version")
        cdig = _normalize_digest(raw.get("contract_digest"), f"mutations[{idx}].contract_digest", allow_null=True)
        mkind, mkind_unk = _normalize_enum_closed(
            raw.get("mutation_kind"), f"mutations[{idx}].mutation_kind", MUTATION_KINDS, _MUTATION_KIND_ALIASES
        )
        dout, dout_unk = _normalize_enum_closed(
            raw.get("derived_outcome"), f"mutations[{idx}].derived_outcome", MUTATION_OUTCOMES, _MUTATION_OUTCOME_ALIASES
        )
        cl_raw = raw.get("claimed_outcome")
        cl_out, cl_unk = (
            _normalize_enum_closed(cl_raw, f"mutations[{idx}].claimed_outcome", MUTATION_OUTCOMES, _MUTATION_OUTCOME_ALIASES)
            if cl_raw is not None
            else (None, False)
        )
        wrong_passed = _require_strict_bool(raw.get("wrong_impl_passed", False), f"mutations[{idx}].wrong_impl_passed")
        fleet_id = _validate_id(raw.get("fleet_id"), f"mutations[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"mutations[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"mutations[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"mutations[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"mutations[{idx}].declared_label", redactions)
        cmid = _canon_id(mid)
        sig = (_canon_id(cid), cver, cdig, mkind, dout, wrong_passed)
        if cmid in seen_sigs:
            if seen_sigs[cmid] != sig:
                contra_dups.append(f"contradictory_duplicate_mutation:{mid}")
            continue
        seen_sigs[cmid] = sig
        out.append(
            {
                "mutation_id": mid,
                "canon_id": cmid,
                "contract_id": cid,
                "contract_canon_id": _canon_id(cid),
                "contract_version": cver,
                "contract_digest": cdig,
                "mutation_kind": mkind,
                "mutation_kind_unknown": mkind_unk or mkind == "unknown",
                "derived_outcome": dout,
                "derived_outcome_unknown": dout_unk or dout == "unknown",
                "claimed_outcome": cl_out,
                "claimed_outcome_unknown": cl_unk,
                "wrong_impl_passed": wrong_passed,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, contra_dups


def _normalize_controls(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ContractStrengthMutationFailure("type_error", "controls must be sequence or null")
    if len(raw_list) > max_items:
        raise ContractStrengthMutationFailure("out_of_bounds", f"controls exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    contra_dups: list[str] = []
    seen_sigs: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ContractStrengthMutationFailure("type_error", f"controls[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CONTROL_KEYS)
        if unk:
            raise ContractStrengthMutationFailure("unknown_key", f"Unknown key(s) in controls[{idx}]: {unk}")
        if raw.get("schema") != CONTROL_SCHEMA:
            raise ContractStrengthMutationFailure("schema_mismatch", f"controls[{idx}].schema must be {CONTROL_SCHEMA}")
        _check_seal(raw, "control_seal", compute_control_seal, "controls", idx)
        ctid = _validate_id(raw.get("control_id"), f"controls[{idx}].control_id", redactions)
        cid = _validate_id(raw.get("contract_id"), f"controls[{idx}].contract_id", redactions)
        mid = _validate_id(raw.get("mutation_id"), f"controls[{idx}].mutation_id", redactions) if raw.get("mutation_id") is not None else None
        bid = _validate_id(raw.get("bug_id"), f"controls[{idx}].bug_id", redactions)
        cver = _canon_version(raw.get("contract_version"), f"controls[{idx}].contract_version")
        cdig = _normalize_digest(raw.get("contract_digest"), f"controls[{idx}].contract_digest", allow_null=True)
        exp_code, _ = _sanitize_text_field(raw.get("expected_failure_code"), f"controls[{idx}].expected_failure_code", redactions)
        act_code, _ = _sanitize_text_field(raw.get("actual_failure_code"), f"controls[{idx}].actual_failure_code", redactions)
        ec_raw = raw.get("exit_code")
        exit_code = _require_strict_int(ec_raw, f"controls[{idx}].exit_code", min_val=-255, max_val=255) if ec_raw is not None else None
        cout, cout_unk = _normalize_enum_closed(
            raw.get("control_outcome"), f"controls[{idx}].control_outcome", CONTROL_OUTCOMES, _CONTROL_OUTCOME_ALIASES
        )
        cl_raw = raw.get("claimed_outcome")
        cl_out, cl_unk = (
            _normalize_enum_closed(cl_raw, f"controls[{idx}].claimed_outcome", CONTROL_OUTCOMES, _CONTROL_OUTCOME_ALIASES)
            if cl_raw is not None
            else (None, False)
        )
        fleet_id = _validate_id(raw.get("fleet_id"), f"controls[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"controls[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"controls[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"controls[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"controls[{idx}].declared_label", redactions)
        cctid = _canon_id(ctid)
        sig = (_canon_id(cid), _canon_id(bid), cver, cdig, exp_code, act_code, exit_code, cout)
        if cctid in seen_sigs:
            if seen_sigs[cctid] != sig:
                contra_dups.append(f"contradictory_duplicate_control:{ctid}")
            continue
        seen_sigs[cctid] = sig
        out.append(
            {
                "control_id": ctid,
                "canon_id": cctid,
                "contract_id": cid,
                "contract_canon_id": _canon_id(cid),
                "mutation_id": mid,
                "mutation_canon_id": _canon_id(mid) if mid is not None else None,
                "bug_id": bid,
                "bug_canon_id": _canon_id(bid),
                "contract_version": cver,
                "contract_digest": cdig,
                "expected_failure_code": _norm_token(exp_code) if exp_code else None,
                "actual_failure_code": _norm_token(act_code) if act_code else None,
                "exit_code": exit_code,
                "control_outcome": cout,
                "control_outcome_unknown": cout_unk or cout == "unknown",
                "claimed_outcome": cl_out,
                "claimed_outcome_unknown": cl_unk,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, contra_dups


def _normalize_perimeter(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ContractStrengthMutationFailure("type_error", "perimeter_items must be sequence or null")
    if len(raw_list) > max_items:
        raise ContractStrengthMutationFailure("out_of_bounds", f"perimeter_items exceeds max_items={max_items}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen_sigs: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ContractStrengthMutationFailure("type_error", f"perimeter_items[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PERIMETER_KEYS)
        if unk:
            raise ContractStrengthMutationFailure("unknown_key", f"Unknown key(s) in perimeter_items[{idx}]: {unk}")
        if raw.get("schema") != PERIMETER_SCHEMA:
            raise ContractStrengthMutationFailure("schema_mismatch", f"perimeter_items[{idx}].schema must be {PERIMETER_SCHEMA}")
        _check_seal(raw, "perimeter_seal", compute_perimeter_seal, "perimeter_items", idx)
        pid = _validate_id(raw.get("perimeter_id"), f"perimeter_items[{idx}].perimeter_id", redactions)
        pkind, pkind_unk = _normalize_enum_closed(
            raw.get("perimeter_kind"), f"perimeter_items[{idx}].perimeter_kind", PERIMETER_KINDS, _PERIMETER_KIND_ALIASES
        )
        pstate, pstate_unk = _normalize_enum_closed(
            raw.get("perimeter_state"), f"perimeter_items[{idx}].perimeter_state", PERIMETER_STATES, _PERIMETER_STATE_ALIASES
        )
        cl_cov = _require_strict_bool(raw.get("claimed_covered", False), f"perimeter_items[{idx}].claimed_covered")
        cl_tr = _require_strict_bool(raw.get("claimed_trusted", False), f"perimeter_items[{idx}].claimed_trusted")
        bcid = _validate_id(raw.get("bound_contract_id"), f"perimeter_items[{idx}].bound_contract_id", redactions) if raw.get("bound_contract_id") is not None else None
        bctid = _validate_id(raw.get("bound_control_id"), f"perimeter_items[{idx}].bound_control_id", redactions) if raw.get("bound_control_id") is not None else None
        fleet_id = _validate_id(raw.get("fleet_id"), f"perimeter_items[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        surf = _require_strict_str(raw.get("surface"), f"perimeter_items[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"perimeter_items[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"perimeter_items[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"perimeter_items[{idx}].declared_label", redactions)
        cpid = _canon_id(pid)
        bcid_canon = _canon_id(bcid) if bcid is not None else None
        bctid_canon = _canon_id(bctid) if bctid is not None else None
        sig = (pkind, pstate, cl_cov, cl_tr, bcid_canon, bctid_canon)
        if cpid in seen_sigs:
            if seen_sigs[cpid] != sig:
                contra_dups.append(f"contradictory_duplicate_perimeter:{pid}")
            else:
                dups.append(f"duplicate_perimeter_item:{pid}")
            continue
        seen_sigs[cpid] = sig
        out.append(
            {
                "perimeter_id": pid,
                "canon_id": cpid,
                "perimeter_kind": pkind,
                "perimeter_kind_unknown": pkind_unk or pkind == "unknown",
                "perimeter_state": pstate,
                "perimeter_state_unknown": pstate_unk or pstate == "unknown",
                "claimed_covered": cl_cov,
                "claimed_trusted": cl_tr,
                "bound_contract_canon_id": bcid_canon,
                "bound_control_canon_id": bctid_canon,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups + contra_dups


# ---------------------------------------------------------------------------
# Core evaluator
# ---------------------------------------------------------------------------


def evaluate_contract_strength_mutation(
    *,
    strength_run_id: str | None = None,
    surface: str = "generic_fixture",
    fleet_id: str = "fleet-a",
    node_id: str = "csm-hub-a",
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    contracts: Sequence[Mapping[str, Any]] | None = None,
    mutations: Sequence[Mapping[str, Any]] | None = None,
    controls: Sequence[Mapping[str, Any]] | None = None,
    perimeter_items: Sequence[Mapping[str, Any]] | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Evaluate contract strength, mutations, planted-bug controls, effects, and proof perimeter."""
    _reject_float_nan_anywhere(
        {
            "policy": policy,
            "inventory": inventory,
            "reference_inventory": reference_inventory,
            "contracts": contracts,
            "mutations": mutations,
            "controls": controls,
            "perimeter_items": perimeter_items,
        }
    )
    redactions: list[dict[str, str]] = []
    eff_policy, policy_seal = _normalize_policy(policy)
    max_items = eff_policy["max_items"]

    run_id = _validate_id(strength_run_id, "strength_run_id", redactions) if strength_run_id is not None else "unnamed-run"
    surf = _require_strict_str(surface, "surface")
    if surf in DE_SCOPED_SURFACES or surf not in VALID_SURFACES:
        raise ContractStrengthMutationFailure("invalid_surface", f"Surface not permitted or de-scoped: {surf}")
    fl_id = _validate_id(fleet_id, "fleet_id", redactions)
    nd_id = _validate_id(node_id, "node_id", redactions)
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None

    inv_dict = _normalize_inventory(inventory, redactions)
    ref_inv: dict[str, frozenset[str]] | None = None
    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise ContractStrengthMutationFailure("type_error", "reference_inventory must be mapping or null")
        unk_r = sorted(set(reference_inventory.keys()) - ALLOWED_REFERENCE_INVENTORY_KEYS)
        if unk_r:
            raise ContractStrengthMutationFailure("unknown_key", f"Unknown key(s) in reference_inventory: {unk_r}")
        ref_inv = {}
        for rk in ALLOWED_REFERENCE_INVENTORY_KEYS:
            if rk in reference_inventory and reference_inventory[rk] is not None:
                vals = _validate_id_list(reference_inventory[rk], f"reference_inventory.{rk}", redactions, allow_null=False)
                ref_inv[rk] = frozenset(_canon_id(x) for x in (vals or []))

    top_scope_raw, top_scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(top_scope_raw, top_scope_red, "declared_scope")
    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)

    norm_contracts, dup_contracts = _normalize_contracts(contracts, max_items=max_items, redactions=redactions)
    norm_muts, contra_dup_muts = _normalize_mutations(mutations, max_items=max_items, redactions=redactions)
    norm_ctls, contra_dup_ctls = _normalize_controls(controls, max_items=max_items, redactions=redactions)
    norm_perims, raw_perim_dups = _normalize_perimeter(perimeter_items, max_items=max_items, redactions=redactions)
    dup_perims = [d for d in raw_perim_dups if d.startswith("duplicate_perimeter_item:")]
    contra_dup_perims = [d for d in raw_perim_dups if d.startswith("contradictory_duplicate_perimeter:")]

    # Accumulators
    contract_violations: list[str] = []
    mutation_violations: list[str] = []
    control_violations: list[str] = []
    perimeter_violations: list[str] = []
    effect_violations: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = list(contra_dup_muts + contra_dup_ctls + contra_dup_perims)
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = list(dup_contracts + dup_perims)
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []
    unknown_reasons: list[str] = []
    polarity_unknown_reasons: list[str] = []
    partial_reasons: list[str] = []

    # Label binding checks across top-level and every record
    _check_label_binding(safe_lbl, lbl_red, "declared_label", polarity_unknown_reasons=polarity_unknown_reasons, binding_violations=binding_violations)
    for coll_name, coll, id_key in (
        ("contracts", norm_contracts, "contract_id"),
        ("mutations", norm_muts, "mutation_id"),
        ("controls", norm_ctls, "control_id"),
        ("perimeter_items", norm_perims, "perimeter_id"),
    ):
        for rec in coll:
            _check_label_binding(
                rec["declared_label"],
                rec["declared_label_redacted"],
                f"{coll_name}[{rec[id_key]}].declared_label",
                polarity_unknown_reasons=polarity_unknown_reasons,
                binding_violations=binding_violations,
            )

    # Cross-fleet / cross-surface / freshness checks
    def _check_rec_binding(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["fleet_id"] is not None and _canon_id(rec["fleet_id"]) != _canon_id(fl_id):
            stale_records.append(f"cross_fleet_replay:{kind}:{rid}")
        if rec["surface"] != surf and rec["surface"] != "generic_fixture" and surf != "generic_fixture":
            stale_records.append(f"cross_surface_replay:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_non_current:{kind}:{rid}")
        if as_of_dt is not None and rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_recorded_at:{kind}:{rid}")

    for c in norm_contracts:
        _check_rec_binding(c, "contract", c["contract_id"])
    for m in norm_muts:
        _check_rec_binding(m, "mutation", m["mutation_id"])
    for ct in norm_ctls:
        _check_rec_binding(ct, "control", ct["control_id"])
    for pr in norm_perims:
        _check_rec_binding(pr, "perimeter", pr["perimeter_id"])

    # Scope resolution
    inv_scope = inv_dict["declared_scope"] if inv_dict else None
    inv_scope_unk = bool(inv_dict["declared_scope_unknown"]) if inv_dict else False
    inv_scope_whole = bool(inv_dict["declared_scope_whole"]) if inv_dict else False
    if top_scope_unk:
        unknown_kinds.append("unknown_declared_scope:declared_scope")
    if inv_scope_unk:
        unknown_kinds.append("unknown_declared_scope:inventory.declared_scope")
    if top_scope is not None and inv_scope is not None and not top_scope_unk and not inv_scope_unk:
        if top_scope != inv_scope:
            contradictions.append("declared_scope_mismatch_inventory")
    safe_scope = top_scope if top_scope is not None else inv_scope
    whole_scope_claimed = bool(top_scope_whole or inv_scope_whole)
    if safe_scope is None:
        unknown_reasons.append("missing_declared_scope")

    ctr_by_canon = {c["canon_id"]: c for c in norm_contracts}
    mut_by_canon = {m["canon_id"]: m for m in norm_muts}
    ctl_by_canon = {ct["canon_id"]: ct for ct in norm_ctls}

    # ------------------------------------------------------------------
    # 1) Inventory completeness & weakening checks
    # ------------------------------------------------------------------
    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            contract_violations.append("whole_scope_without_inventory")
    else:
        checks = (
            ("contract_ids", "declared_contract_ids", "declared_contract_count", set(ctr_by_canon.keys())),
            ("mutation_ids", "declared_mutation_ids", "declared_mutation_count", set(mut_by_canon.keys())),
            ("control_ids", "declared_control_ids", "declared_control_count", set(ctl_by_canon.keys())),
            ("perimeter_ids", "declared_perimeter_ids", "declared_perimeter_count", {p["canon_id"] for p in norm_perims}),
        )
        for ref_key, ids_key, cnt_key, present_set in checks:
            decl_ids = inv_dict[ids_key]
            decl_cnt = inv_dict[cnt_key]
            if decl_ids is None or decl_cnt is None:
                unknown_reasons.append(f"incomplete_inventory:{ids_key}")
                continue
            decl_set = {_canon_id(x) for x in decl_ids}
            if len(decl_set) != len(decl_ids):
                duplicate_items.append(f"duplicate_in_inventory:{ids_key}")
            if decl_cnt != len(decl_set):
                contradictions.append(f"inventory_count_mismatch:{cnt_key}")
            for _mid in sorted(decl_set - present_set):
                out_of_inventory_items.append(f"missing_declared:{ref_key}")
                unknown_reasons.append(f"missing_declared:{ref_key}")
            for _eid in sorted(present_set - decl_set):
                out_of_inventory_items.append(f"extra_undeclared:{ref_key}")
                unknown_reasons.append(f"extra_undeclared:{ref_key}")
            if ref_inv is not None and ref_key in ref_inv:
                for _dr in sorted(ref_inv[ref_key] - decl_set):
                    inventory_weakening.append(f"dropped_from_reference_inventory:{ref_key}")
        if ref_inv is not None:
            for rk, present_set, reason in (
                ("unproved_contract_ids", set(ctr_by_canon.keys()), "dropped_unproved_contract_history"),
                ("surviving_mutation_ids", set(mut_by_canon.keys()), "dropped_surviving_mutation"),
                ("known_hole_ids", {p["canon_id"] for p in norm_perims}, "dropped_known_hole"),
            ):
                if rk in ref_inv:
                    for _dr in sorted(ref_inv[rk] - present_set):
                        inventory_weakening.append(reason)
            if "trusted_perimeter_ids" in ref_inv:
                for p in norm_perims:
                    if p["perimeter_kind"] == "trusted_base" and p["canon_id"] not in ref_inv["trusted_perimeter_ids"]:
                        inventory_weakening.append(f"relabelled_trusted_perimeter:{p['perimeter_id']}")
        if whole_scope_claimed:
            if ref_inv is not None:
                for ref_key, _ids_key, _cnt_key, present_set in checks:
                    if ref_key in ref_inv and not ref_inv[ref_key].issubset(present_set):
                        contract_violations.append(f"subset_presented_as_whole_surface:{ref_key}")
            if out_of_inventory_items or duplicate_items:
                contract_violations.append("subset_or_mismatch_with_whole_surface_label")

    # ------------------------------------------------------------------
    # 2) Mutation denominator (reconciled per mutation & per contract)
    # ------------------------------------------------------------------
    mut_killed = mut_surv = mut_unk = 0
    muts_by_contract: dict[str, list[dict[str, Any]]] = {}
    for m in sorted(norm_muts, key=lambda x: x["canon_id"]):
        mid = m["mutation_id"]
        ccid = m["contract_canon_id"]
        muts_by_contract.setdefault(ccid, []).append(m)
        ctr = ctr_by_canon.get(ccid)
        if ctr is None:
            mut_unk += 1
            ghost_records.append(f"ghost_mutation_contract:{mid}")
            continue
        if m["mutation_kind_unknown"]:
            mut_unk += 1
            unknown_kinds.append("unknown_mutation_kind")
            continue
        if ctr["contract_digest"] is None or m["contract_digest"] is None:
            mut_unk += 1
            unknown_reasons.append(f"mutation_missing_contract_digest:{mid}")
            continue
        if m["contract_version"] != ctr["contract_version"] or m["contract_digest"] != ctr["contract_digest"]:
            mut_unk += 1
            stale_records.append(f"stale_mutation_contract_version_or_digest:{mid}")
            continue
        # Shape governs: wrong_impl_passed=True means survived regardless of label
        derived = m["derived_outcome"]
        if m["wrong_impl_passed"]:
            if derived == "killed":
                contradictions.append(f"mutation_claimed_killed_with_wrong_impl_passed:{mid}")
            derived = "survived"
        elif m["derived_outcome_unknown"]:
            derived = "unknown"
        if m["claimed_outcome"] is not None:
            if m["claimed_outcome_unknown"]:
                unknown_kinds.append("unknown_mutation_claimed_outcome")
            elif m["claimed_outcome"] != derived:
                contradictions.append(f"mutation_claimed_{m['claimed_outcome']}_actual_{derived}:{mid}")
        if derived == "killed":
            mut_killed += 1
        elif derived == "survived":
            mut_surv += 1
            mutation_violations.append(f"surviving_mutation_weak_contract:{mid}")
        else:
            mut_unk += 1
            unknown_reasons.append(f"mutation_outcome_unknown:{mid}")

    mut_total = len(norm_muts)
    mutation_denominator = {
        "mutations_total": mut_total,
        "killed": mut_killed,
        "survived": mut_surv,
        "unknown": mut_unk,
        "reconciled": (mut_killed + mut_surv + mut_unk) == mut_total,
    }
    if mut_total == 0:
        unknown_reasons.append("zero_mutation_denominator")

    # ------------------------------------------------------------------
    # 3) Planted-bug control denominator (symmetric contradiction reconciliation)
    # ------------------------------------------------------------------
    ctl_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    raw_ctls: list[dict[str, Any]] = []
    for ct in sorted(norm_ctls, key=lambda x: x["canon_id"]):
        ctid = ct["control_id"]
        ccid = ct["contract_canon_id"]
        ctr = ctr_by_canon.get(ccid)
        if ctr is None:
            ghost_records.append(f"ghost_control_contract:{ctid}")
            raw_ctls.append({**ct, "_derived": "unknown", "_bound": False})
            continue
        if ct["mutation_canon_id"] is None:
            ghost_records.append(f"unbound_control_mutation:{ctid}")
            raw_ctls.append({**ct, "_derived": "unknown", "_bound": False})
            continue
        if ct["mutation_canon_id"] not in mut_by_canon:
            ghost_records.append(f"ghost_control_mutation:{ctid}")
            raw_ctls.append({**ct, "_derived": "unknown", "_bound": False})
            continue
        if ctr["contract_digest"] is None or ct["contract_digest"] is None:
            unknown_reasons.append(f"control_missing_contract_digest:{ctid}")
            raw_ctls.append({**ct, "_derived": "unknown", "_bound": False})
            continue
        if ct["contract_version"] != ctr["contract_version"] or ct["contract_digest"] != ctr["contract_digest"]:
            stale_records.append(f"stale_control_contract_version_or_digest:{ctid}")
            raw_ctls.append({**ct, "_derived": "unknown", "_bound": False})
            continue
        # Classify strictly from shape
        cout = ct["control_outcome"]
        ec = ct["exit_code"]
        if ct["control_outcome_unknown"] or cout == "unknown":
            derived = "unknown"
        elif cout == "passed_bug" or ec == 0:
            derived = "passed_bug"
        elif cout == "crash":
            derived = "inconclusive"
        elif cout == "wrong_reason":
            derived = "inconclusive"
        elif ct["expected_failure_code"] is None or ct["actual_failure_code"] is None:
            derived = "unknown"
        elif ct["expected_failure_code"] != ct["actual_failure_code"]:
            derived = "inconclusive"
        else:
            derived = "failed_expected_reason"
        if ct["claimed_outcome"] is not None:
            if ct["claimed_outcome_unknown"]:
                unknown_kinds.append("unknown_control_claimed_outcome")
            else:
                norm_cl = "inconclusive" if ct["claimed_outcome"] in ("wrong_reason", "crash") else ct["claimed_outcome"]
                if norm_cl != derived:
                    contradictions.append(f"control_claimed_{ct['claimed_outcome']}_actual_{derived}:{ctid}")
        item = {**ct, "_derived": derived, "_bound": True}
        raw_ctls.append(item)
        ctl_groups.setdefault((ccid, ct["bug_canon_id"]), []).append(item)

    # Deduplicate identical (contract, bug) outcomes; flag contradictions symmetrically!
    reconciled_ctls: list[dict[str, Any]] = []
    seen_ctl_keys: set[tuple[str, str]] = set()
    for rc in raw_ctls:
        gkey = (rc["contract_canon_id"], rc["bug_canon_id"])
        if gkey in ctl_groups:
            if gkey in seen_ctl_keys:
                continue
            seen_ctl_keys.add(gkey)
            grp = ctl_groups[gkey]
            outs = {x["_derived"] for x in grp}
            rep_c = dict(grp[0])
            if len(outs) > 1:
                contradictions.append(f"contradictory_control_outcomes:{rep_c['contract_id']}:{rep_c['bug_id']}")
                rep_c["_derived"] = "unknown"
                rep_c["_bound"] = False
            reconciled_ctls.append(rep_c)
        else:
            reconciled_ctls.append(rc)

    ctl_ok = ctl_pass_bug = ctl_inc = ctl_unk = 0
    valid_ctls_by_contract: dict[str, list[dict[str, Any]]] = {}
    valid_ctl_ids: set[str] = set()
    for rc in reconciled_ctls:
        d = rc["_derived"]
        if d == "failed_expected_reason":
            ctl_ok += 1
            valid_ctls_by_contract.setdefault(rc["contract_canon_id"], []).append(rc)
            valid_ctl_ids.add(rc["canon_id"])
        elif d == "passed_bug":
            ctl_pass_bug += 1
            control_violations.append(f"control_passed_planted_bug:{rc['control_id']}")
        elif d == "inconclusive":
            ctl_inc += 1
            unknown_reasons.append(f"control_inconclusive_wrong_reason_or_crash:{rc['control_id']}")
        else:
            ctl_unk += 1
            unknown_reasons.append(f"control_outcome_unknown:{rc['control_id']}")

    ctl_total = len(reconciled_ctls)
    control_denominator = {
        "controls_total": ctl_total,
        "failed_expected_reason": ctl_ok,
        "passed_bug": ctl_pass_bug,
        "inconclusive": ctl_inc,
        "unknown": ctl_unk,
        "reconciled": (ctl_ok + ctl_pass_bug + ctl_inc + ctl_unk) == ctl_total,
    }

    # ------------------------------------------------------------------
    # 4) Contract inventory & effects denominators
    # ------------------------------------------------------------------
    ctr_proved = ctr_tested = ctr_unproved = ctr_unk = 0
    eff_pure = eff_decl = eff_viol = eff_unk = 0
    proved_ctr_ids: set[str] = set()
    for c in sorted(norm_contracts, key=lambda x: x["canon_id"]):
        cid = c["contract_id"]
        ccid = c["canon_id"]
        if c["contract_kind_unknown"]:
            unknown_kinds.append("unknown_contract_kind")
            ctr_unk += 1
            eff_unk += 1
            continue
        # Effects check (closed set; reconcile declared_effects, observed_effects, and declared_pure together!)
        obs_nonpure = {e for e in c["observed_effects"] if e not in ("pure", "unknown")}
        decl_nonpure = {e for e in c["declared_effects"] if e not in ("pure", "unknown")}
        undecl = obs_nonpure - decl_nonpure
        if c["declared_effects_unknown"] or c["observed_effects_unknown"]:
            if c["declared_pure"] and (decl_nonpure or obs_nonpure):
                eff_viol += 1
                effect_violations.append(f"declared_pure_contradicts_effects:{cid}")
            elif undecl:
                eff_viol += 1
                effect_violations.append(f"undeclared_effect_in_contract:{cid}")
            else:
                eff_unk += 1
            unknown_kinds.append("unknown_effect_kind")
        elif undecl:
            eff_viol += 1
            effect_violations.append(f"undeclared_effect_in_contract:{cid}")
        elif c["declared_pure"] and (decl_nonpure or obs_nonpure):
            # Declared OR observed non-pure effect contradicts declared_pure flag regardless of label.
            eff_viol += 1
            effect_violations.append(f"declared_pure_contradicts_effects:{cid}")
        elif ("pure" in c["declared_effects"] and decl_nonpure) or ("pure" in c["observed_effects"] and obs_nonpure):
            eff_viol += 1
            effect_violations.append(f"contradictory_pure_and_nonpure_effects:{cid}")
        elif c["contract_kind"] == "pure_spec" and (decl_nonpure or obs_nonpure or not c["declared_pure"]):
            eff_viol += 1
            effect_violations.append(f"pure_spec_contract_with_nonpure_effect:{cid}")
        elif not decl_nonpure and not obs_nonpure:
            if c["declared_pure"]:
                eff_pure += 1
            else:
                eff_unk += 1
                unknown_reasons.append(f"pure_effects_without_declared_pure_flag:{cid}")
        else:
            # Honestly declared-effectful (declared_pure=False, decl_nonpure non-empty, no undeclared obs).
            eff_decl += 1

        # Contract proof state + bound_spec + per-contract control/mutation binding
        pstate = c["proof_state"]
        if c["proof_state_unknown"]:
            ctr_unk += 1
            unknown_kinds.append("unknown_contract_proof_state")
            continue
        allowed_forms = ALLOWED_BOUND_FORMS_BY_CONTRACT_KIND.get(c["contract_kind"], frozenset())
        bstatus = c["bound_spec_status"]
        bform = c["bound_spec_form"]
        bound_ok = bstatus == "valid" and bform in allowed_forms
        if pstate == "proved" or c["claimed_proved"]:
            if bstatus == "missing":
                ctr_unk += 1
                unknown_reasons.append(f"proved_contract_missing_bound_spec:{cid}")
                if c["claimed_proved"]:
                    contract_violations.append(f"proved_contract_unbound_spec:{cid}")
                continue
            if bstatus == "encoded":
                ctr_unk += 1
                unknown_reasons.append(f"proved_contract_encoded_bound_spec:{cid}")
                if c["claimed_proved"]:
                    contract_violations.append(f"proved_contract_encoded_bound_spec:{cid}")
                continue
            if bstatus == "invalid":
                ctr_unk += 1
                contract_violations.append(f"proved_contract_invalid_bound_spec:{cid}")
                continue
            if not bound_ok:
                ctr_unk += 1
                contract_violations.append(f"contract_bound_form_wrong_for_kind:{cid}")
                continue
        if pstate == "proved":
            if not valid_ctls_by_contract.get(ccid):
                # Contract with no valid control is an unknown cell, never covered-by-neighbour.
                ctr_unk += 1
                unknown_reasons.append(f"contract_missing_planted_bug_control:{cid}")
            elif not muts_by_contract.get(ccid):
                ctr_unk += 1
                unknown_reasons.append(f"contract_missing_mutation_record:{cid}")
            else:
                ctr_proved += 1
                proved_ctr_ids.add(ccid)
        elif pstate == "tested":
            ctr_tested += 1
            partial_reasons.append(f"contract_tested_not_proved:{cid}")
            if c["claimed_proved"]:
                contract_violations.append(f"tested_contract_claimed_proved:{cid}")
        elif pstate == "unproved":
            ctr_unproved += 1
            partial_reasons.append(f"contract_unproved:{cid}")
            if c["claimed_proved"]:
                contract_violations.append(f"unproved_contract_claimed_proved:{cid}")
        else:
            ctr_unk += 1

    ctr_total = len(norm_contracts)
    if ctr_total == 0:
        unknown_reasons.append("zero_contract_denominator")
    if whole_scope_claimed and (ctr_tested > 0 or ctr_unproved > 0 or ctr_unk > 0):
        contract_violations.append("subset_of_contracts_presented_as_whole_surface")

    contract_denominator = {
        "contracts_total": ctr_total,
        "proved": ctr_proved,
        "tested": ctr_tested,
        "unproved": ctr_unproved,
        "unknown": ctr_unk,
        "reconciled": (ctr_proved + ctr_tested + ctr_unproved + ctr_unk) == ctr_total,
    }
    effect_denominator = {
        "contracts_total": ctr_total,
        "pure_verified": eff_pure,
        "declared_effectful": eff_decl,
        "undeclared_effect_violation": eff_viol,
        "unknown": eff_unk,
        "reconciled": (eff_pure + eff_decl + eff_viol + eff_unk) == ctr_total,
    }

    # ------------------------------------------------------------------
    # 5) Proof perimeter denominator (uniform binding reconciliation for ALL kinds — no exemptions!)
    # ------------------------------------------------------------------
    per_by_canon = {p["canon_id"]: p for p in norm_perims}
    per_proved = per_unproved = per_unk = 0
    for pr in sorted(norm_perims, key=lambda x: x["canon_id"]):
        pid = pr["perimeter_id"]
        if pr["perimeter_kind_unknown"]:
            per_unk += 1
            unknown_kinds.append("unknown_perimeter_kind")
            continue
        if pr["perimeter_state_unknown"]:
            per_unk += 1
            unknown_kinds.append("unknown_perimeter_state")
            continue
        bcid = pr["bound_contract_canon_id"]
        bctid = pr["bound_control_canon_id"]
        binding_declared = (bcid is not None) or (bctid is not None)
        binding_error = False

        # Reconcile every supplied bound id against inventory (alias-canonicalized) uniformly across ALL kinds.
        if bcid is not None:
            if bcid not in ctr_by_canon:
                binding_error = True
                if bcid in ctl_by_canon or bcid in mut_by_canon or bcid in per_by_canon:
                    perimeter_violations.append(f"perimeter_bound_contract_wrong_record_type:{pid}")
                else:
                    ghost_records.append(f"ghost_perimeter_contract_binding:{pid}")
            elif bcid not in proved_ctr_ids:
                binding_error = True
                unknown_reasons.append(f"perimeter_bound_contract_not_proved:{pid}")
        if bctid is not None:
            if bctid not in ctl_by_canon:
                binding_error = True
                if bctid in ctr_by_canon or bctid in mut_by_canon or bctid in per_by_canon:
                    perimeter_violations.append(f"perimeter_bound_control_wrong_record_type:{pid}")
                else:
                    ghost_records.append(f"ghost_perimeter_control_binding:{pid}")
            elif bctid not in valid_ctl_ids:
                binding_error = True
                unknown_reasons.append(f"perimeter_bound_control_not_valid:{pid}")
        if bcid in ctr_by_canon and bctid in ctl_by_canon:
            if ctl_by_canon[bctid]["contract_canon_id"] != bcid:
                binding_error = True
                perimeter_violations.append(f"perimeter_binding_contract_control_mismatch:{pid}")

        has_bound_proof = binding_declared and not binding_error

        if pr["perimeter_kind"] == "unchecked_surface":
            if pr["perimeter_state"] == "proved" or pr["claimed_covered"]:
                perimeter_violations.append(f"unchecked_surface_claimed_proved:{pid}")
                per_unproved += 1
            elif binding_error:
                per_unk += 1
            else:
                per_unproved += 1
                partial_reasons.append(f"unchecked_surface:{pid}")
            continue

        # No kind (known_hole, verified_boundary, trusted_base) gets a binding exemption by name!
        claims_proved = pr["claimed_covered"] or pr["perimeter_state"] == "proved"
        if binding_error:
            if claims_proved:
                if pr["perimeter_kind"] == "known_hole":
                    perimeter_violations.append(f"known_hole_claimed_covered_by_label:{pid}")
                else:
                    perimeter_violations.append(f"perimeter_claimed_proved_with_invalid_binding:{pid}")
            per_unk += 1
        elif has_bound_proof:
            if pr["perimeter_state"] == "unproved":
                per_unproved += 1
                partial_reasons.append(f"{pr['perimeter_kind']}_unproved:{pid}")
            else:
                per_proved += 1
        else:
            # Neither bound_contract_id nor bound_control_id supplied.
            if claims_proved:
                if pr["perimeter_kind"] == "known_hole":
                    perimeter_violations.append(f"known_hole_claimed_covered_by_label:{pid}")
                else:
                    perimeter_violations.append(f"perimeter_claimed_proved_without_binding:{pid}")
                per_unproved += 1
            else:
                per_unproved += 1
                partial_reasons.append(f"{pr['perimeter_kind']}_unproved:{pid}")

    per_total = len(norm_perims)
    if whole_scope_claimed and per_total == 0:
        unknown_reasons.append("zero_perimeter_denominator_under_whole_surface_claim")
    if whole_scope_claimed and (per_unproved > 0 or per_unk > 0):
        perimeter_violations.append("perimeter_incomplete_under_whole_surface_claim")
    perimeter_denominator = {
        "perimeter_items_total": per_total,
        "proved": per_proved,
        "unproved": per_unproved,
        "unknown": per_unk,
        "reconciled": (per_proved + per_unproved + per_unk) == per_total,
    }

    # Check supplied inventory counts against derived counts
    if inv_dict is not None:
        if inv_dict["claimed_proved_count"] is not None and inv_dict["claimed_proved_count"] != ctr_proved:
            contradictions.append("claimed_proved_count_mismatch_derived")
        if inv_dict["claimed_killed_count"] is not None and inv_dict["claimed_killed_count"] != mut_killed:
            contradictions.append("claimed_killed_count_mismatch_derived")
        if inv_dict["claimed_survived_count"] is not None and inv_dict["claimed_survived_count"] != mut_surv:
            contradictions.append("claimed_survived_count_mismatch_derived")
        if inv_dict["claimed_strength_complete"] is True and (mut_surv > 0 or ctl_pass_bug > 0 or ctr_unproved > 0 or per_unproved > 0 or mut_total == 0):
            contradictions.append("claimed_strength_complete_contradicts_shape")

    # Secret/identifier redactions anywhere in records demote verdict (redaction alone never passes).
    for rd in redactions:
        binding_violations.append(f"secret_or_identifier_in_record:{rd['field']}")

    # Deduplicate deterministically
    contract_violations = sorted(set(contract_violations))
    mutation_violations = sorted(set(mutation_violations))
    control_violations = sorted(set(control_violations))
    perimeter_violations = sorted(set(perimeter_violations))
    effect_violations = sorted(set(effect_violations))
    binding_violations = sorted(set(binding_violations))
    contradictions = sorted(set(contradictions))
    stale_records = sorted(set(stale_records))
    out_of_inventory_items = sorted(set(out_of_inventory_items))
    duplicate_items = sorted(set(duplicate_items))
    ghost_records = sorted(set(ghost_records))
    unknown_kinds = sorted(set(unknown_kinds))
    inventory_weakening = sorted(set(inventory_weakening))
    unknown_reasons = sorted(set(unknown_reasons))
    polarity_unknown_reasons = sorted(set(polarity_unknown_reasons))
    partial_reasons = sorted(set(partial_reasons))

    # Favourable label vs contradictory shape check
    if safe_lbl is not None and _is_favourable_label(safe_lbl):
        if (
            contract_violations
            or mutation_violations
            or control_violations
            or perimeter_violations
            or effect_violations
            or binding_violations
            or contradictions
            or stale_records
            or inventory_weakening
        ):
            contradictions = sorted(set(contradictions + ["favourable_label_contradicts_violations"]))
        elif (
            unknown_reasons
            or partial_reasons
            or ghost_records
            or unknown_kinds
            or out_of_inventory_items
            or duplicate_items
            or ctr_unk > 0
            or mut_unk > 0
            or ctl_unk > 0
            or ctl_inc > 0
            or per_unk > 0
            or eff_unk > 0
            or ctr_tested > 0
            or ctr_unproved > 0
            or per_unproved > 0
        ):
            unknown_reasons = sorted(set(unknown_reasons + ["favourable_label_with_non_complete_state"]))

    has_block = bool(
        contract_violations
        or mutation_violations
        or control_violations
        or perimeter_violations
        or effect_violations
        or binding_violations
        or contradictions
        or stale_records
        or inventory_weakening
    )
    has_unknown = bool(
        unknown_reasons
        or ghost_records
        or unknown_kinds
        or out_of_inventory_items
        or duplicate_items
        or ctr_total == 0
        or mut_total == 0
        or ctr_unk > 0
        or mut_unk > 0
        or ctl_unk > 0
        or ctl_inc > 0
        or per_unk > 0
        or eff_unk > 0
        or not contract_denominator["reconciled"]
        or not mutation_denominator["reconciled"]
        or not control_denominator["reconciled"]
        or not perimeter_denominator["reconciled"]
        or not effect_denominator["reconciled"]
    )
    has_partial = bool(partial_reasons or ctr_tested > 0 or ctr_unproved > 0 or per_unproved > 0)

    reasons = sorted(
        set(
            contract_violations
            + mutation_violations
            + control_violations
            + perimeter_violations
            + effect_violations
            + binding_violations
            + contradictions
            + stale_records
            + out_of_inventory_items
            + duplicate_items
            + ghost_records
            + unknown_kinds
            + inventory_weakening
            + unknown_reasons
            + polarity_unknown_reasons
            + partial_reasons
        )
    )

    if has_block:
        verdict = VERDICT_BLOCKED
        phase = "blocked"
    elif polarity_unknown_reasons:
        verdict = VERDICT_UNKNOWN_POLARITY
        phase = "unknown"
    elif has_unknown:
        verdict = VERDICT_UNKNOWN
        phase = "unknown"
    elif has_partial:
        verdict = VERDICT_PARTIAL
        phase = "partial"
    else:
        verdict = VERDICT_COMPLETE
        phase = "reconciled"

    counts = {
        "contracts_total": ctr_total,
        "contracts_proved": ctr_proved,
        "contracts_tested": ctr_tested,
        "contracts_unproved": ctr_unproved,
        "contracts_unknown": ctr_unk,
        "mutations_total": mut_total,
        "mutations_killed": mut_killed,
        "mutations_survived": mut_surv,
        "mutations_unknown": mut_unk,
        "controls_total": ctl_total,
        "controls_failed_expected_reason": ctl_ok,
        "controls_passed_bug": ctl_pass_bug,
        "controls_inconclusive": ctl_inc,
        "controls_unknown": ctl_unk,
        "perimeter_items_total": per_total,
        "perimeter_proved": per_proved,
        "perimeter_unproved": per_unproved,
        "perimeter_unknown": per_unk,
        "effects_pure_verified": eff_pure,
        "effects_declared_effectful": eff_decl,
        "effects_undeclared_violation": eff_viol,
        "effects_unknown": eff_unk,
        "contract_violations_count": len(contract_violations),
        "mutation_violations_count": len(mutation_violations),
        "control_violations_count": len(control_violations),
        "perimeter_violations_count": len(perimeter_violations),
        "effect_violations_count": len(effect_violations),
        "binding_violations_count": len(binding_violations),
        "contradictions_count": len(contradictions),
        "stale_records_count": len(stale_records),
        "out_of_inventory_count": len(out_of_inventory_items),
        "duplicate_items_count": len(duplicate_items),
        "ghost_records_count": len(ghost_records),
        "unknown_kinds_count": len(unknown_kinds),
        "inventory_weakening_count": len(inventory_weakening),
        "secret_redactions_count": len(redactions),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "strength_run_id": run_id,
        "strength_phase": phase,
        "surface": surf,
        "fleet_id": fl_id,
        "node_id": nd_id,
        "as_of_utc": as_of_utc,
        "declared_scope": safe_scope,
        "declared_label": safe_lbl,
        "verdict": verdict,
        "absence_claimable": False,
        "unkeyed_seal_notice": "unkeyed SHA-256 tamper-evident checksum only (not a keyed signature)",
        "policy_seal": policy_seal,
        "contract_denominator": contract_denominator,
        "mutation_denominator": mutation_denominator,
        "control_denominator": control_denominator,
        "perimeter_denominator": perimeter_denominator,
        "effect_denominator": effect_denominator,
        "counts": counts,
        "contract_violations": contract_violations,
        "mutation_violations": mutation_violations,
        "control_violations": control_violations,
        "perimeter_violations": perimeter_violations,
        "effect_violations": effect_violations,
        "binding_violations": binding_violations,
        "contradictions": contradictions,
        "stale_records": stale_records,
        "out_of_inventory_items": out_of_inventory_items,
        "duplicate_items": duplicate_items,
        "ghost_records": ghost_records,
        "unknown_kinds": unknown_kinds,
        "inventory_weakening": inventory_weakening,
        "secret_redactions": redactions,
        "reasons": reasons,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Shared verdict-vs-shape cross-check (NO module-local weaker cross-check!)
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "contracts_total",
        "contracts_proved",
        "contracts_tested",
        "contracts_unproved",
        "contracts_unknown",
        "mutations_total",
        "mutations_killed",
        "mutations_survived",
        "mutations_unknown",
        "controls_total",
        "controls_failed_expected_reason",
        "controls_passed_bug",
        "controls_inconclusive",
        "controls_unknown",
        "perimeter_items_total",
        "perimeter_proved",
        "perimeter_unproved",
        "perimeter_unknown",
        "effects_pure_verified",
        "effects_declared_effectful",
        "effects_undeclared_violation",
        "effects_unknown",
        "contract_violations_count",
        "mutation_violations_count",
        "control_violations_count",
        "perimeter_violations_count",
        "effect_violations_count",
        "binding_violations_count",
        "contradictions_count",
        "stale_records_count",
        "out_of_inventory_count",
        "duplicate_items_count",
        "ghost_records_count",
        "unknown_kinds_count",
        "inventory_weakening_count",
        "secret_redactions_count",
    }
)

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="contract_denominator",
        total_key="contracts_total",
        component_keys=("proved", "tested", "unproved", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("tested", "unproved", "unknown"),
    ),
    DenominatorSpec(
        section="mutation_denominator",
        total_key="mutations_total",
        component_keys=("killed", "survived", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("survived", "unknown"),
    ),
    DenominatorSpec(
        section="control_denominator",
        total_key="controls_total",
        component_keys=("failed_expected_reason", "passed_bug", "inconclusive", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("passed_bug", "inconclusive", "unknown"),
    ),
    DenominatorSpec(
        section="perimeter_denominator",
        total_key="perimeter_items_total",
        component_keys=("proved", "unproved", "unknown"),
        require_positive_when_complete=False,
        require_zero_keys_when_complete=("unproved", "unknown"),
    ),
    DenominatorSpec(
        section="effect_denominator",
        total_key="contracts_total",
        component_keys=("pure_verified", "declared_effectful", "undeclared_effect_violation", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("undeclared_effect_violation", "unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("contracts_total", "contract_denominator", "contracts_total"),
    ("contracts_proved", "contract_denominator", "proved"),
    ("contracts_tested", "contract_denominator", "tested"),
    ("contracts_unproved", "contract_denominator", "unproved"),
    ("contracts_unknown", "contract_denominator", "unknown"),
    ("mutations_total", "mutation_denominator", "mutations_total"),
    ("mutations_killed", "mutation_denominator", "killed"),
    ("mutations_survived", "mutation_denominator", "survived"),
    ("mutations_unknown", "mutation_denominator", "unknown"),
    ("controls_total", "control_denominator", "controls_total"),
    ("controls_failed_expected_reason", "control_denominator", "failed_expected_reason"),
    ("controls_passed_bug", "control_denominator", "passed_bug"),
    ("controls_inconclusive", "control_denominator", "inconclusive"),
    ("controls_unknown", "control_denominator", "unknown"),
    ("perimeter_items_total", "perimeter_denominator", "perimeter_items_total"),
    ("perimeter_proved", "perimeter_denominator", "proved"),
    ("perimeter_unproved", "perimeter_denominator", "unproved"),
    ("perimeter_unknown", "perimeter_denominator", "unknown"),
    ("effects_pure_verified", "effect_denominator", "pure_verified"),
    ("effects_declared_effectful", "effect_denominator", "declared_effectful"),
    ("effects_undeclared_violation", "effect_denominator", "undeclared_effect_violation"),
    ("effects_unknown", "effect_denominator", "unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("contract_violations_count", "contract_violations"),
    ("mutation_violations_count", "mutation_violations"),
    ("control_violations_count", "control_violations"),
    ("perimeter_violations_count", "perimeter_violations"),
    ("effect_violations_count", "effect_violations"),
    ("binding_violations_count", "binding_violations"),
    ("contradictions_count", "contradictions"),
    ("stale_records_count", "stale_records"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("duplicate_items_count", "duplicate_items"),
    ("ghost_records_count", "ghost_records"),
    ("unknown_kinds_count", "unknown_kinds"),
    ("inventory_weakening_count", "inventory_weakening"),
    ("secret_redactions_count", "secret_redactions"),
)


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify report seal, cross-check via shared verdict_shape_guard, and re-derive if source given."""
    if not isinstance(report, Mapping):
        raise ContractStrengthMutationFailure("type_error", "report must be a mapping")
    if report.get("schema") != REPORT_SCHEMA:
        raise ContractStrengthMutationFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise ContractStrengthMutationFailure("verdict_contradiction", "report.absence_claimable must be False")
    rep_seal = _check_seal(report, "report_seal", compute_report_seal, "report")

    try:
        _per_sec = report.get("perimeter_denominator")
        _per_total_ok = (
            isinstance(_per_sec, Mapping)
            and type(_per_sec.get("perimeter_items_total")) is int
            and _per_sec["perimeter_items_total"] >= 1
        )
        _whole_per_ok = (not _is_whole_scope_claim(report.get("declared_scope"))) or _per_total_ok
        check_verdict_shape(
            report,
            allowed_verdicts=ALLOWED_VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="strength_phase",
            allowed_phases=ALLOWED_PHASES,
            allowed_complete_phases_by_verdict=COMPLETE_PHASES_BY_VERDICT,
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset({"contracts_total", "mutations_total", "controls_total"}),
            zero_required_counts_when_complete=frozenset(
                {
                    "contracts_tested",
                    "contracts_unproved",
                    "contracts_unknown",
                    "mutations_survived",
                    "mutations_unknown",
                    "controls_passed_bug",
                    "controls_inconclusive",
                    "controls_unknown",
                    "perimeter_unproved",
                    "perimeter_unknown",
                    "effects_undeclared_violation",
                    "effects_unknown",
                    "contract_violations_count",
                    "mutation_violations_count",
                    "control_violations_count",
                    "perimeter_violations_count",
                    "effect_violations_count",
                    "binding_violations_count",
                    "contradictions_count",
                    "stale_records_count",
                    "out_of_inventory_count",
                    "duplicate_items_count",
                    "ghost_records_count",
                    "unknown_kinds_count",
                    "inventory_weakening_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "contract_violations",
                    "mutation_violations",
                    "control_violations",
                    "perimeter_violations",
                    "effect_violations",
                    "binding_violations",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "ghost_records",
                    "unknown_kinds",
                    "inventory_weakening",
                    "secret_redactions",
                    "reasons",
                }
            ),
            complete_predicates=(("whole_scope_perimeter_non_empty", _whole_per_ok),),
        )
    except VerdictShapeViolation as exc:
        raise ContractStrengthMutationFailure(exc.code, exc.reason) from exc

    if source is not None:
        if not isinstance(source, Mapping):
            raise ContractStrengthMutationFailure("type_error", "source must be a mapping")
        rederived = evaluate_contract_strength_mutation(**source)
        if rederived["report_seal"] != rep_seal or rederived["verdict"] != report["verdict"]:
            raise ContractStrengthMutationFailure(
                "source_rederivation_mismatch",
                "supplied report disagrees with source-rederived evaluation",
            )
        if rederived["counts"] != report["counts"]:
            raise ContractStrengthMutationFailure(
                "source_rederivation_mismatch",
                "supplied counts disagree with source-rederived counts",
            )
        return {"verification_mode": "source_rederived", "report_seal": rep_seal, "verified": True}

    return {"verification_mode": "seal_only", "report_seal": rep_seal, "verified": True}


# ---------------------------------------------------------------------------
# KG Export & Wired Surface Projections
# ---------------------------------------------------------------------------


def export_csm_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal/shape (and re-derive if source provided), then emit typed KG triples."""
    vinfo = verify_report_seal_and_rederive(report, source=source)
    run_id = report["strength_run_id"]
    subj = f"csm_run:{run_id}"
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "csm:verdict", "object": report["verdict"], "absence_claimable": False},
        {"subject": subj, "predicate": "csm:strength_phase", "object": report["strength_phase"], "absence_claimable": False},
        {"subject": subj, "predicate": "csm:report_seal", "object": vinfo["report_seal"], "absence_claimable": False},
        {"subject": subj, "predicate": "csm:verification_mode", "object": vinfo["verification_mode"], "absence_claimable": False},
        {"subject": subj, "predicate": "csm:absence_claimable", "object": False, "absence_claimable": False},
    ]
    for ck, cv in sorted(report["counts"].items()):
        triples.append({"subject": subj, "predicate": f"csm:count_{ck}", "object": cv, "absence_claimable": False})
    return {
        "schema": KG_SCHEMA,
        "strength_run_id": run_id,
        "verdict": report["verdict"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    vinfo = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "portal_hub",
        "strength_run_id": report["strength_run_id"],
        "verdict": report["verdict"],
        "strength_phase": report["strength_phase"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "report_seal": vinfo["report_seal"],
        "counts": dict(report["counts"]),
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    vinfo = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "model_gateway",
        "strength_run_id": report["strength_run_id"],
        "verdict": report["verdict"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "report_seal": vinfo["report_seal"],
        "contracts_proved": report["counts"]["contracts_proved"],
        "mutations_killed": report["counts"]["mutations_killed"],
        "mutations_survived": report["counts"]["mutations_survived"],
        "controls_failed_expected_reason": report["counts"]["controls_failed_expected_reason"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    vinfo = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "policy_compile",
        "strength_run_id": report["strength_run_id"],
        "verdict": report["verdict"],
        "verification_mode": vinfo["verification_mode"],
        "absence_claimable": False,
        "report_seal": vinfo["report_seal"],
        "policy_seal": report["policy_seal"],
        "perimeter_unproved": report["counts"]["perimeter_unproved"],
        "effects_undeclared_violation": report["counts"]["effects_undeclared_violation"],
        "mutations_survived": report["counts"]["mutations_survived"],
    }
