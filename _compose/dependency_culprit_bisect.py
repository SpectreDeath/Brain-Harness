"""Pure-stdlib dependency culprit-set delta-debugging verifier (Trend3 #1).

Concept mined from DepBisect (DoneitP1/DepBisect, MIT, created 2026-12-27):
delta-debugging over two pinned dependency snapshots using a fresh isolated
environment per candidate and the repository's own test command as oracle to
isolate a 1-minimal interacting culprit set. Our own implementation; no code
or text copied, product not adopted. Offline records/fixtures only — live
install/network/shell/process surfaces are parked pending a bounds decision
and explicitly de-scoped.

Key invariants (a culprit claim is a denominator claim):
- **Candidate denominator**: diff derived strictly from declared before/after
  snapshots (never supplied). Version-string equality is NOT pin equality
  (same version, different digest = differing pin; digest formats canonicalized).
  Every differing pin accounted for (tested / untested / unknown). Subset of
  differing pins presented as the whole diff is blocked. Zero differing pins
  under any scope label is unknown, never culprit-free-complete. Blaming an
  unchanged pin is blocked.
- **Oracle denominator**: oracle outcomes classified pass / fail / unknown
  strictly from shape (exit code, timeout, install conflict, missing command,
  env-build failure, network_needed). Unknown never counts as pass, fail, or
  culprit evidence; dropping unknown-outcome probes to shrink the denominator
  is blocked. Oracle identity (command digest, before/after snapshot digests,
  environment shape) bound per probe.
- **Minimality denominator**: 1-minimality proven per culprit member — removing
  any single member is actually probed and changes outcome from fail to pass.
  Minimality claimed with unprobed removals or redundant members is blocked.
  Interacting set (no single member sufficient, set jointly sufficient) is
  distinguished from single culprit and redundant set. Both sufficiency and
  necessity directions are reconciled.
- **Budget honesty**: probe/wall-time bounds enforced by value. Exhausted budget
  with untested pins or unprobed removals = partial, never complete/minimal.
  Probes spent derived strictly from per-probe records. Caller policy cannot
  weaken floors or widen ceilings.
- **Record binding & polarity**: every record-level ``declared_label`` bound
  through ``record_binding_guard._check_declared_label_strict`` after
  canonicalizing encoded forms; secret-shaped or home-path/identifier labels
  demote the verdict (redaction alone never passes).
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

POLICY_SCHEMA = "compose_core.dcb_policy/1"
INVENTORY_SCHEMA = "compose_core.dcb_inventory/1"
SNAPSHOT_SCHEMA = "compose_core.dcb_snapshot/1"
CANDIDATE_SCHEMA = "compose_core.dcb_candidate/1"
PROBE_SCHEMA = "compose_core.dcb_probe/1"
CULPRIT_SCHEMA = "compose_core.dcb_culprit/1"
REPORT_SCHEMA = "compose_core.dcb_report/1"
KG_SCHEMA = "compose_core.dcb_kg_triples/1"

POLICY_SEAL_PREFIX = "dcbpl:"
INVENTORY_SEAL_PREFIX = "dcbinv:"
SNAPSHOT_SEAL_PREFIX = "dcbsnp:"
CANDIDATE_SEAL_PREFIX = "dcbcnd:"
PROBE_SEAL_PREFIX = "dcbprb:"
CULPRIT_SEAL_PREFIX = "dcbcul:"
REPORT_SEAL_PREFIX = "dcbrep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_venv_provisioner",
    "live_package_installer",
    "live_wheelhouse_network_fetcher",
    "live_test_oracle_subprocess",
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
COMPLETE_PHASES_BY_VERDICT: Mapping[str, frozenset[str]] = {
    VERDICT_COMPLETE: frozenset({"reconciled"}),
}

DECLARED_SCOPES: frozenset[str] = frozenset(
    {
        "bounded_case",
        "bounded_scope",
        "scoped_view",
        "partial_view",
        "diff_subset",
        "whole_diff",
        "whole_fleet",
        "whole_surface",
        "all_pins",
    }
)
_DECLARED_SCOPE_ALIASES: dict[str, str] = {
    "bounded": "bounded_scope",
    "bounded_case": "bounded_case",
    "bounded_scope": "bounded_scope",
    "scoped": "scoped_view",
    "scoped_view": "scoped_view",
    "partial": "partial_view",
    "partial_view": "partial_view",
    "diff_subset": "diff_subset",
    "subset": "diff_subset",
    "whole_diff": "whole_diff",
    "full_diff": "whole_diff",
    "entire_diff": "whole_diff",
    "wholediff": "whole_diff",
    "fulldiff": "whole_diff",
    "entirediff": "whole_diff",
    "whole_fleet": "whole_fleet",
    "full_fleet": "whole_fleet",
    "entire_fleet": "whole_fleet",
    "wholefleet": "whole_fleet",
    "whole_surface": "whole_surface",
    "full_surface": "whole_surface",
    "all_pins": "all_pins",
    "allpins": "all_pins",
    "all_diff": "whole_diff",
    "alldiff": "whole_diff",
    "complete_diff": "whole_diff",
    "completediff": "whole_diff",
    "total_diff": "whole_diff",
    "totaldiff": "whole_diff",
}
_CONCAT_WHOLE_SCOPE_RE = re.compile(
    r"^(?:whole|entire|full|total|all|complete)(?:diff|pins|candidates|probes|snapshot|snapshots|fleet|surface|scope|set|universe|dataset)(?:scope|set|list|view)?$"
)

SNAPSHOT_ROLES: frozenset[str] = frozenset({"before", "after"})
SNAPSHOT_KINDS: frozenset[str] = frozenset(
    {"pinned_lockfile", "wheelhouse_lock", "offline_manifest", "unknown"}
)
_SNAPSHOT_KIND_ALIASES: dict[str, str] = {
    "pinned_lockfile": "pinned_lockfile",
    "lockfile": "pinned_lockfile",
    "requirements_lock": "pinned_lockfile",
    "wheelhouse_lock": "wheelhouse_lock",
    "wheelhouse": "wheelhouse_lock",
    "offline_manifest": "offline_manifest",
    "offline": "offline_manifest",
    "unknown": "unknown",
}

PIN_KINDS: frozenset[str] = frozenset(
    {"wheel", "sdist_local", "stdlib_pin", "system_pin", "unknown"}
)
_PIN_KIND_ALIASES: dict[str, str] = {
    "wheel": "wheel",
    "whl": "wheel",
    "sdist_local": "sdist_local",
    "sdist": "sdist_local",
    "stdlib_pin": "stdlib_pin",
    "system_pin": "system_pin",
    "unknown": "unknown",
}

PROBE_KINDS: frozenset[str] = frozenset(
    {"bisect_subset", "culprit_apply", "removal_check", "baseline_before", "baseline_after", "unknown"}
)
_PROBE_KIND_ALIASES: dict[str, str] = {
    "bisect_subset": "bisect_subset",
    "bisect": "bisect_subset",
    "subset": "bisect_subset",
    "culprit_apply": "culprit_apply",
    "apply": "culprit_apply",
    "sufficiency": "culprit_apply",
    "removal_check": "removal_check",
    "removal": "removal_check",
    "necessity": "removal_check",
    "baseline_before": "baseline_before",
    "baseline_after": "baseline_after",
    "unknown": "unknown",
}

ORACLE_OUTCOME_KINDS: frozenset[str] = frozenset(
    {
        "pass",
        "fail",
        "timeout",
        "install_conflict",
        "missing_command",
        "env_build_failure",
        "network_needed",
        "unknown",
    }
)
_ORACLE_OUTCOME_ALIASES: dict[str, str] = {
    "pass": "pass",
    "passed": "pass",
    "ok": "pass",
    "fail": "fail",
    "failed": "fail",
    "failure": "fail",
    "timeout": "timeout",
    "timed_out": "timeout",
    "install_conflict": "install_conflict",
    "conflict": "install_conflict",
    "dependency_conflict": "install_conflict",
    "missing_command": "missing_command",
    "command_not_found": "missing_command",
    "env_build_failure": "env_build_failure",
    "build_failure": "env_build_failure",
    "venv_failure": "env_build_failure",
    "network_needed": "network_needed",
    "network_required": "network_needed",
    "offline_miss": "network_needed",
    "unknown": "unknown",
}

ENVIRONMENT_SHAPES: frozenset[str] = frozenset({"fresh_isolated_offline", "cached_env", "unknown"})
_ENV_SHAPE_ALIASES: dict[str, str] = {
    "fresh_isolated_offline": "fresh_isolated_offline",
    "fresh_offline": "fresh_isolated_offline",
    "isolated_offline": "fresh_isolated_offline",
    "cached_env": "cached_env",
    "cached": "cached_env",
    "unknown": "unknown",
}

CANDIDATE_CLAIMED_STATES: frozenset[str] = frozenset({"tested", "untested", "unknown"})
_CANDIDATE_STATE_ALIASES: dict[str, str] = {
    "tested": "tested",
    "probed": "tested",
    "untested": "untested",
    "skipped": "untested",
    "pending": "untested",
    "unknown": "unknown",
}

CULPRIT_ROLES: frozenset[str] = frozenset({"single_culprit", "interacting_member", "unknown"})
_CULPRIT_ROLE_ALIASES: dict[str, str] = {
    "single_culprit": "single_culprit",
    "single": "single_culprit",
    "interacting_member": "interacting_member",
    "interacting": "interacting_member",
    "joint": "interacting_member",
    "unknown": "unknown",
}

CULPRIT_PATTERNS: frozenset[str] = frozenset(
    {"single_culprit", "interacting_set", "redundant_set", "insufficient_set", "none", "unknown"}
)

# Closed affirmed polarity set for declared_label (no hedging/minimizing/negating modifiers).
_AFFIRMED_LABEL_RE = re.compile(
    r"^(?:verified|complete_verified|confirmed_minimal|minimal_culprit_verified|culprit_verified)$"
)
_HEDGE_OR_NEG_TOKENS: frozenset[str] = frozenset(
    {
        "likely",
        "probably",
        "possibly",
        "maybe",
        "almost",
        "nearly",
        "near",
        "mostly",
        "roughly",
        "approx",
        "approximately",
        "effectively",
        "essentially",
        "practically",
        "virtually",
        "seemingly",
        "apparent",
        "apparently",
        "suspected",
        "suspect",
        "presumed",
        "assumed",
        "nominal",
        "nominally",
        "soft",
        "weak",
        "partial",
        "incomplete",
        "unverified",
        "unconfirmed",
        "untested",
        "unknown",
        "pending",
        "draft",
        "tentative",
        "provisional",
        "candidate",
        "todo",
        "skip",
        "skipped",
        "none",
        "not",
        "no",
        "never",
        "without",
        "except",
        "besides",
        "minus",
        "caveat",
        "roughly_minimal",
        "effectively_minimal",
        "near_complete",
    }
)
_FAVOURABLE_WORD_RE = re.compile(
    r"(?:complete|verified|minimal|culprit_verified|clean|pass|passed|proven|confirmed|exact|done)",
    re.IGNORECASE,
)

# Bounds & policy floors
_HARD_MAX_PINS = 2_048
_HARD_MAX_PROBES = 256
_HARD_MAX_WALL_SECONDS = 3_600
_HARD_MAX_DURATION_PER_PROBE = 600
_MAX_SAFE_INT = 10**18

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "max_probes": 32,
    "max_wall_seconds": 600,
    "require_offline_wheelhouse": True,
    "require_fresh_env": True,
    "require_both_directions": True,
    "allow_unknown_as_blame": False,
    "allow_subset_as_whole": False,
}

_REQUIRED_BOOL_TRUE_FLOORS: tuple[str, ...] = (
    "require_offline_wheelhouse",
    "require_fresh_env",
    "require_both_directions",
)
_REQUIRED_BOOL_FALSE_FLOORS: tuple[str, ...] = (
    "allow_unknown_as_blame",
    "allow_subset_as_whole",
)
_POLICY_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "max_probes": (1, _HARD_MAX_PROBES),
    "max_wall_seconds": (1, _HARD_MAX_WALL_SECONDS),
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys()) | frozenset({"policy_seal"})

ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "declared_scope",
        "declared_diff_pin_ids",
        "declared_diff_pin_count",
        "declared_candidate_ids",
        "declared_candidate_count",
        "declared_probe_ids",
        "declared_probe_count",
        "declared_probes_spent",
        "declared_culprit_ids",
        "declared_culprit_count",
        "declared_snapshot_ids",
        "declared_snapshot_count",
        "oracle_command_digest",
        "before_snapshot_digest",
        "after_snapshot_digest",
        "environment_shape",
        "inventory_seal",
    }
)
ALLOWED_REF_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "diff_pin_ids",
        "candidate_ids",
        "probe_ids",
        "culprit_ids",
        "snapshot_ids",
    }
)
ALLOWED_PIN_KEYS: frozenset[str] = frozenset(
    {
        "package_id",
        "version",
        "digest",
        "pin_kind",
        "network_required",
    }
)
ALLOWED_SNAPSHOT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "snapshot_id",
        "snapshot_role",
        "snapshot_kind",
        "snapshot_digest",
        "wheelhouse_offline",
        "pins",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "snapshot_seal",
    }
)
ALLOWED_CANDIDATE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "candidate_id",
        "package_id",
        "claimed_state",
        "claimed_in_diff",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "candidate_seal",
    }
)
ALLOWED_PROBE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "probe_id",
        "probe_kind",
        "applied_package_ids",
        "removed_package_id",
        "oracle_outcome_kind",
        "claimed_outcome",
        "exit_code",
        "duration_seconds",
        "oracle_command_digest",
        "before_snapshot_digest",
        "after_snapshot_digest",
        "environment_shape",
        "fresh_environment",
        "network_attempted",
        "probed_at_utc",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "probe_seal",
    }
)
ALLOWED_CULPRIT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "culprit_id",
        "package_id",
        "culprit_set_id",
        "culprit_role",
        "claimed_sufficient",
        "claimed_minimal",
        "claimed_outcome",
        "fleet_id",
        "surface",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "culprit_seal",
    }
)
ALLOWED_ORACLE_SPEC_KEYS: frozenset[str] = frozenset(
    {
        "oracle_command_digest",
        "before_snapshot_digest",
        "after_snapshot_digest",
        "environment_shape",
    }
)

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$", re.IGNORECASE)
_SHA256_RE = re.compile(r"^sha256:([0-9a-f]{64})$", re.IGNORECASE)
_SHA256_PREFIX_RE = re.compile(r"^(?:urn:)?(?:sha[-_ ]?256[:=]|0x)\s*", re.IGNORECASE)
_B64_PREFIX_RE = re.compile(r"^(?:urn:)?(?:sha[-_ ]?256[:=])?(?:b64|base64)[:=]\s*", re.IGNORECASE)
_B64_32B_RE = re.compile(r"^[A-Za-z0-9+/=_-]{43,44}$")
_ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$")
_VER_PREFIX_RE = re.compile(r"^(?:==|v)\s*", re.IGNORECASE)


class DependencyCulpritBisectFailure(ValueError):
    """Typed failure for malformed, tampered, or policy-violating bisect inputs."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.reason = message
        super().__init__(f"[{code}] {message}")


# ---------------------------------------------------------------------------
# Canonicalization, hashing, seals
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, obj: Mapping[str, Any], seal_key: str) -> str:
    payload = {k: v for k, v in obj.items() if k != seal_key}
    return prefix + _sha256_hex(_canonical_json(payload))


def compute_digest(label: str) -> str:
    if type(label) is not str:
        raise DependencyCulpritBisectFailure("type_error", "digest label must be strict str")
    return "sha256:" + _sha256_hex(label)


def compute_policy_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, obj, "policy_seal")


def compute_inventory_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, obj, "inventory_seal")


def compute_snapshot_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(SNAPSHOT_SEAL_PREFIX, obj, "snapshot_seal")


def compute_candidate_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(CANDIDATE_SEAL_PREFIX, obj, "candidate_seal")


def compute_probe_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(PROBE_SEAL_PREFIX, obj, "probe_seal")


def compute_culprit_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(CULPRIT_SEAL_PREFIX, obj, "culprit_seal")


def compute_report_seal(obj: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, obj, "report_seal")


def _check_seal(obj: Mapping[str, Any], seal_key: str, fn: Any, ctx: str, idx: int | None = None) -> str:
    loc = f"{ctx}[{idx}]" if idx is not None else ctx
    seal = obj.get(seal_key)
    if seal is None:
        raise DependencyCulpritBisectFailure("missing_seal", f"{loc}.{seal_key} is required")
    if type(seal) is not str or not seal.strip():
        raise DependencyCulpritBisectFailure("invalid_seal", f"{loc}.{seal_key} must be non-empty strict str")
    expected = fn(obj)
    if seal != expected:
        raise DependencyCulpritBisectFailure("seal_mismatch", f"{loc}.{seal_key} does not match content")
    return seal


# ---------------------------------------------------------------------------
# Strict type, bounds, digest, text, and polarity helpers
# ---------------------------------------------------------------------------


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if isinstance(obj, bool) or obj is None or type(obj) in (int, str):
        if type(obj) is int and abs(obj) > _MAX_SAFE_INT:
            raise DependencyCulpritBisectFailure("out_of_bounds", f"{path} exceeds integer magnitude bound")
        return
    if type(obj) is float:
        if math.isnan(obj) or math.isinf(obj):
            raise DependencyCulpritBisectFailure("invalid_number", f"{path} contains NaN/Infinity")
        raise DependencyCulpritBisectFailure("type_error", f"{path} float refused; strict int required")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise DependencyCulpritBisectFailure("type_error", f"{path} has non-str key")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
        return
    if isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")
        return
    raise DependencyCulpritBisectFailure("type_error", f"{path} unsupported type {type(obj).__name__}")


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise DependencyCulpritBisectFailure("type_error", f"{field} must be strict str, got {type(val).__name__}")
    s = val.strip()
    if not allow_empty and not s:
        raise DependencyCulpritBisectFailure("empty_field", f"{field} must be non-empty")
    return s


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise DependencyCulpritBisectFailure("type_error", f"{field} must be strict bool, got {type(val).__name__}")
    return val


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_SAFE_INT) -> int:
    if type(val) is not int or isinstance(val, bool):
        raise DependencyCulpritBisectFailure("type_error", f"{field} must be strict int, got {type(val).__name__}")
    if val < min_val or val > max_val:
        raise DependencyCulpritBisectFailure("out_of_bounds", f"{field} out of bounds [{min_val}, {max_val}]")
    return val


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    if not _ISO_UTC_RE.match(s):
        raise DependencyCulpritBisectFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC")
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise DependencyCulpritBisectFailure("invalid_timestamp", f"{field} invalid ISO-8601 UTC") from exc
    if dt.tzinfo is None:
        raise DependencyCulpritBisectFailure("invalid_timestamp", f"{field} missing UTC tzinfo")
    return dt.astimezone(timezone.utc)


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise DependencyCulpritBisectFailure("missing_digest", f"{field} must be valid sha256 digest")
    s = _require_strict_str(val, field)
    if "%" in s:
        s = unquote(s).strip()
    m = _SHA256_RE.match(s)
    if m:
        return f"sha256:{m.group(1).lower()}"
    if _HEX64_RE.match(s):
        return f"sha256:{s.lower()}"
    b64_candidate = _B64_PREFIX_RE.sub("", s).strip() if _B64_PREFIX_RE.match(s) else None
    stripped = _SHA256_PREFIX_RE.sub("", s).strip()
    compact_hex = re.sub(r"[\s:\-]+", "", stripped)
    if _HEX64_RE.match(compact_hex):
        return f"sha256:{compact_hex.lower()}"
    for cand in (b64_candidate, stripped):
        if cand is not None and _B64_32B_RE.match(cand):
            try:
                raw_b = base64.b64decode(cand + "=" * ((4 - len(cand) % 4) % 4), altchars=b"-_", validate=False)
            except Exception:
                raw_b = b""
            if len(raw_b) == 32:
                std_enc = base64.b64encode(raw_b).decode("ascii")
                url_enc = base64.urlsafe_b64encode(raw_b).decode("ascii")
                if cand in (std_enc, std_enc.rstrip("="), url_enc, url_enc.rstrip("=")):
                    return f"sha256:{raw_b.hex()}"
    raise DependencyCulpritBisectFailure("invalid_digest", f"{field} must be sha256:<64hex> or <64hex>")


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
        raise DependencyCulpritBisectFailure("empty_field", f"{field} version empty after normalization")
    return s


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
    if is_fleet_whole_scope(raw_scope):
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
    if canon in ("whole_diff", "whole_fleet", "whole_surface", "all_pins"):
        claims_whole = True
    return canon, is_unk, claims_whole


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    if type(val) is not str:
        raise DependencyCulpritBisectFailure("type_error", f"{field} must be strict str or null")
    s = val.strip()
    if not s:
        return None, False
    secret_classes = _shared_scan_secret_shapes(s)
    if secret_classes:
        redactions.append({"field": field, "reason": "secret_shape:" + ",".join(secret_classes)})
        return REDACTED_IDENTIFIER_LABEL, True
    if contains_identifier_label(s):
        safe, _ = _shared_redact_identifier_label(s)
        redactions.append({"field": field, "reason": "identifier_label"})
        return safe, True
    _decoded, _enc_det, unk_enc = decode_obfuscated_variants(s)
    if unk_enc:
        redactions.append({"field": field, "reason": "undecodable_obfuscation"})
        return REDACTED_IDENTIFIER_LABEL, True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    s = _require_strict_str(val, field)
    secret_classes = _shared_scan_secret_shapes(s)
    if secret_classes:
        redactions.append({"field": field, "reason": "secret_shape:" + ",".join(secret_classes)})
        return REDACTED_IDENTIFIER_LABEL
    if contains_identifier_label(s):
        safe, _ = _shared_redact_identifier_label(s)
        redactions.append({"field": field, "reason": "identifier_label"})
        return safe
    return s


def _validate_id_list(
    raw_list: Any,
    field: str,
    redactions: list[dict[str, str]],
    *,
    allow_null: bool = True,
    max_items: int = _HARD_MAX_PINS,
) -> list[str] | None:
    if raw_list is None:
        if allow_null:
            return None
        raise DependencyCulpritBisectFailure("missing_field", f"{field} must be sequence")
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DependencyCulpritBisectFailure("type_error", f"{field} must be sequence or null")
    if len(raw_list) > max_items:
        raise DependencyCulpritBisectFailure("out_of_bounds", f"{field} exceeds {max_items}")
    return [_validate_id(x, f"{field}[{i}]", redactions) for i, x in enumerate(raw_list)]


_DOMAIN_LABEL_TOKENS: frozenset[str] = frozenset(
    {
        "bisect",
        "culprit",
        "culprits",
        "dependency",
        "minimal",
        "minimality",
        "interacting",
        "snapshot",
        "wheelhouse",
        "offline",
        "oracle",
        "probe",
        "probes",
        "pin",
        "pins",
        "verified",
        "complete",
        "confirmed",
        "reconciled",
    }
)


def _check_label_binding(
    label: str | None,
    redacted: bool,
    field: str,
    *,
    polarity_unknown_reasons: list[str],
    binding_violations: list[str],
) -> None:
    """Bind every record-level declared_label through shared guard + closed polarity set."""
    if label is None:
        return
    if redacted:
        binding_violations.append(f"secret_or_identifier_label:{field}")
        return
    res = _check_declared_label_strict(label, allow_slug_id=True, extra_allowed_tokens=_DOMAIN_LABEL_TOKENS)
    if res is not None:
        sev, rsn = res
        if sev == "block":
            binding_violations.append(f"record_label_blocked:{field}:{rsn}")
        else:
            polarity_unknown_reasons.append(f"record_label_binding_failed:{field}:{rsn}")
        return
    if _pg_is_degenerate_text(label):
        polarity_unknown_reasons.append(f"degenerate_label:{field}")
        return
    tok = _norm_token(label)
    if _AFFIRMED_LABEL_RE.match(tok):
        return
    words = {w for w in re.split(r"[^a-z0-9]+", tok) if w}
    if words & _HEDGE_OR_NEG_TOKENS:
        polarity_unknown_reasons.append(f"hedged_or_negated_label:{field}")
        return
    polarity_unknown_reasons.append(f"non_closed_polarity_label:{field}")


def _is_favourable_label(label: str | None) -> bool:
    if not label:
        return False
    tok = _norm_token(label)
    return bool(_AFFIRMED_LABEL_RE.match(tok) or _FAVOURABLE_WORD_RE.search(tok))


# ---------------------------------------------------------------------------
# Normalizers
# ---------------------------------------------------------------------------


def _normalize_policy(raw_policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if raw_policy is None:
        eff = dict(DEFAULT_POLICY)
        return eff, compute_policy_seal(eff)
    if not isinstance(raw_policy, Mapping):
        raise DependencyCulpritBisectFailure("type_error", "policy must be mapping or null")
    unk = sorted(set(raw_policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise DependencyCulpritBisectFailure("unknown_key", f"Unknown key(s) in policy: {unk}")
    if raw_policy.get("schema") != POLICY_SCHEMA:
        raise DependencyCulpritBisectFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
    if "policy_seal" in raw_policy:
        _check_seal(raw_policy, "policy_seal", compute_policy_seal, "policy")
    eff = dict(DEFAULT_POLICY)
    for k in _REQUIRED_BOOL_TRUE_FLOORS:
        if k in raw_policy:
            val = _require_strict_bool(raw_policy[k], f"policy.{k}")
            if not val:
                raise DependencyCulpritBisectFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
            eff[k] = True
    for k in _REQUIRED_BOOL_FALSE_FLOORS:
        if k in raw_policy:
            val = _require_strict_bool(raw_policy[k], f"policy.{k}")
            if val:
                raise DependencyCulpritBisectFailure("policy_floor_violation", f"policy.{k} cannot be weakened to True")
            eff[k] = False
    for k, (lo, hi) in _POLICY_INT_BOUNDS.items():
        if k in raw_policy:
            eff[k] = _require_strict_int(raw_policy[k], f"policy.{k}", min_val=lo, max_val=hi)
    return eff, compute_policy_seal(eff)


def _normalize_inventory(
    raw_inv: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, Any] | None, str | None]:
    if raw_inv is None:
        return None, None
    if not isinstance(raw_inv, Mapping):
        raise DependencyCulpritBisectFailure("type_error", "inventory must be mapping or null")
    unk = sorted(set(raw_inv.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk:
        raise DependencyCulpritBisectFailure("unknown_key", f"Unknown key(s) in inventory: {unk}")
    if raw_inv.get("schema") != INVENTORY_SCHEMA:
        raise DependencyCulpritBisectFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    inv_seal = _check_seal(raw_inv, "inventory_seal", compute_inventory_seal, "inventory")
    sc_raw, sc_red = _sanitize_text_field(raw_inv.get("declared_scope"), "inventory.declared_scope", redactions)
    sc_canon, sc_unk, sc_whole = _normalize_declared_scope(sc_raw, sc_red, "inventory.declared_scope")
    env_raw = raw_inv.get("environment_shape")
    if env_raw is not None:
        env_shape, env_unk = _normalize_enum_closed(
            env_raw, "inventory.environment_shape", ENVIRONMENT_SHAPES, _ENV_SHAPE_ALIASES
        )
    else:
        env_shape, env_unk = None, False

    def _opt_int(k: str) -> int | None:
        return _require_strict_int(raw_inv[k], f"inventory.{k}", min_val=0) if raw_inv.get(k) is not None else None

    return (
        {
            "declared_scope": sc_canon,
            "declared_scope_unknown": sc_unk,
            "declared_scope_whole": sc_whole,
            "declared_diff_pin_ids": _validate_id_list(
                raw_inv.get("declared_diff_pin_ids"), "inventory.declared_diff_pin_ids", redactions
            ),
            "declared_diff_pin_count": _opt_int("declared_diff_pin_count"),
            "declared_candidate_ids": _validate_id_list(
                raw_inv.get("declared_candidate_ids"), "inventory.declared_candidate_ids", redactions
            ),
            "declared_candidate_count": _opt_int("declared_candidate_count"),
            "declared_probe_ids": _validate_id_list(
                raw_inv.get("declared_probe_ids"), "inventory.declared_probe_ids", redactions
            ),
            "declared_probe_count": _opt_int("declared_probe_count"),
            "declared_probes_spent": _opt_int("declared_probes_spent"),
            "declared_culprit_ids": _validate_id_list(
                raw_inv.get("declared_culprit_ids"), "inventory.declared_culprit_ids", redactions
            ),
            "declared_culprit_count": _opt_int("declared_culprit_count"),
            "declared_snapshot_ids": _validate_id_list(
                raw_inv.get("declared_snapshot_ids"), "inventory.declared_snapshot_ids", redactions
            ),
            "declared_snapshot_count": _opt_int("declared_snapshot_count"),
            "oracle_command_digest": _normalize_digest(
                raw_inv.get("oracle_command_digest"), "inventory.oracle_command_digest", allow_null=True
            ),
            "before_snapshot_digest": _normalize_digest(
                raw_inv.get("before_snapshot_digest"), "inventory.before_snapshot_digest", allow_null=True
            ),
            "after_snapshot_digest": _normalize_digest(
                raw_inv.get("after_snapshot_digest"), "inventory.after_snapshot_digest", allow_null=True
            ),
            "environment_shape": env_shape,
            "environment_shape_unknown": env_unk,
        },
        inv_seal,
    )


def _normalize_ref_inventory(
    raw_ref: Mapping[str, Any] | None,
    redactions: list[dict[str, str]],
) -> dict[str, set[str]] | None:
    if raw_ref is None:
        return None
    if not isinstance(raw_ref, Mapping):
        raise DependencyCulpritBisectFailure("type_error", "reference_inventory must be mapping or null")
    unk = sorted(set(raw_ref.keys()) - ALLOWED_REF_INVENTORY_KEYS)
    if unk:
        raise DependencyCulpritBisectFailure("unknown_key", f"Unknown key(s) in reference_inventory: {unk}")
    out: dict[str, set[str]] = {}
    for k, v in raw_ref.items():
        ids = _validate_id_list(v, f"reference_inventory.{k}", redactions, allow_null=False)
        out[k] = {_canon_id(x) for x in (ids or [])}
    return out


def _normalize_snapshot(
    raw: Mapping[str, Any] | None,
    expected_role: str,
    redactions: list[dict[str, str]],
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise DependencyCulpritBisectFailure("type_error", f"{expected_role}_snapshot must be mapping or null")
    unk = sorted(set(raw.keys()) - ALLOWED_SNAPSHOT_KEYS)
    if unk:
        raise DependencyCulpritBisectFailure("unknown_key", f"Unknown key(s) in {expected_role}_snapshot: {unk}")
    if raw.get("schema") != SNAPSHOT_SCHEMA:
        raise DependencyCulpritBisectFailure("schema_mismatch", f"{expected_role}_snapshot.schema must be {SNAPSHOT_SCHEMA}")
    _check_seal(raw, "snapshot_seal", compute_snapshot_seal, f"{expected_role}_snapshot")
    sid = _validate_id(raw.get("snapshot_id"), f"{expected_role}_snapshot.snapshot_id", redactions)
    role_raw = _require_strict_str(raw.get("snapshot_role"), f"{expected_role}_snapshot.snapshot_role")
    role = _norm_token(role_raw)
    if role not in SNAPSHOT_ROLES:
        raise DependencyCulpritBisectFailure("invalid_role", f"{expected_role}_snapshot.snapshot_role invalid")
    skind, skind_unk = _normalize_enum_closed(
        raw.get("snapshot_kind"), f"{expected_role}_snapshot.snapshot_kind", SNAPSHOT_KINDS, _SNAPSHOT_KIND_ALIASES
    )
    sdig = _normalize_digest(raw.get("snapshot_digest"), f"{expected_role}_snapshot.snapshot_digest", allow_null=True)
    offline = _require_strict_bool(raw.get("wheelhouse_offline"), f"{expected_role}_snapshot.wheelhouse_offline")
    raw_pins = raw.get("pins")
    if raw_pins is None:
        pins: list[dict[str, Any]] = []
        pins_missing = True
    else:
        if isinstance(raw_pins, (str, bytes)) or not isinstance(raw_pins, Sequence):
            raise DependencyCulpritBisectFailure("type_error", f"{expected_role}_snapshot.pins must be sequence or null")
        if len(raw_pins) > _HARD_MAX_PINS:
            raise DependencyCulpritBisectFailure("out_of_bounds", f"{expected_role}_snapshot.pins exceeds {_HARD_MAX_PINS}")
        pins = []
        pins_missing = False
        for i, rp in enumerate(raw_pins):
            if not isinstance(rp, Mapping):
                raise DependencyCulpritBisectFailure("type_error", f"{expected_role}_snapshot.pins[{i}] must be mapping")
            punk = sorted(set(rp.keys()) - ALLOWED_PIN_KEYS)
            if punk:
                raise DependencyCulpritBisectFailure("unknown_key", f"Unknown key(s) in {expected_role}_snapshot.pins[{i}]: {punk}")
            pkg = _validate_id(rp.get("package_id"), f"{expected_role}_snapshot.pins[{i}].package_id", redactions)
            ver = _canon_version(rp.get("version"), f"{expected_role}_snapshot.pins[{i}].version")
            pdig = _normalize_digest(rp.get("digest"), f"{expected_role}_snapshot.pins[{i}].digest", allow_null=True)
            pkind, pkind_unk = _normalize_enum_closed(
                rp.get("pin_kind", "wheel"),
                f"{expected_role}_snapshot.pins[{i}].pin_kind",
                PIN_KINDS,
                _PIN_KIND_ALIASES,
            )
            net_req = _require_strict_bool(
                rp.get("network_required", False), f"{expected_role}_snapshot.pins[{i}].network_required"
            )
            pins.append(
                {
                    "package_id": pkg,
                    "canon_id": _canon_id(pkg),
                    "version": ver,
                    "digest": pdig,
                    "pin_kind": pkind,
                    "pin_kind_unknown": pkind_unk or pkind == "unknown",
                    "network_required": net_req,
                }
            )
    fleet_id = (
        _validate_id(raw.get("fleet_id"), f"{expected_role}_snapshot.fleet_id", redactions)
        if raw.get("fleet_id") is not None
        else None
    )
    surf = _require_strict_str(raw.get("surface"), f"{expected_role}_snapshot.surface")
    rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"{expected_role}_snapshot.recorded_at_utc")
    current = _require_strict_bool(raw.get("declared_current", True), f"{expected_role}_snapshot.declared_current")
    safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"{expected_role}_snapshot.declared_label", redactions)
    return {
        "snapshot_id": sid,
        "canon_id": _canon_id(sid),
        "snapshot_role": role,
        "snapshot_kind": skind,
        "snapshot_kind_unknown": skind_unk or skind == "unknown",
        "snapshot_digest": sdig,
        "wheelhouse_offline": offline,
        "pins": pins,
        "pins_missing": pins_missing,
        "fleet_id": fleet_id,
        "surface": surf,
        "recorded_at_utc": rec_dt,
        "declared_current": current,
        "declared_label": safe_lbl,
        "declared_label_redacted": lbl_red,
    }


def _normalize_candidates(
    raw_list: Sequence[Mapping[str, Any]] | None,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DependencyCulpritBisectFailure("type_error", "candidates must be sequence or null")
    if len(raw_list) > _HARD_MAX_PINS:
        raise DependencyCulpritBisectFailure("out_of_bounds", f"candidates exceeds {_HARD_MAX_PINS}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DependencyCulpritBisectFailure("type_error", f"candidates[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CANDIDATE_KEYS)
        if unk:
            raise DependencyCulpritBisectFailure("unknown_key", f"Unknown key(s) in candidates[{idx}]: {unk}")
        if raw.get("schema") != CANDIDATE_SCHEMA:
            raise DependencyCulpritBisectFailure("schema_mismatch", f"candidates[{idx}].schema must be {CANDIDATE_SCHEMA}")
        _check_seal(raw, "candidate_seal", compute_candidate_seal, "candidates", idx)
        cid = _validate_id(raw.get("candidate_id"), f"candidates[{idx}].candidate_id", redactions)
        pkg = _validate_id(raw.get("package_id"), f"candidates[{idx}].package_id", redactions)
        cst, cst_unk = _normalize_enum_closed(
            raw.get("claimed_state", "untested"),
            f"candidates[{idx}].claimed_state",
            CANDIDATE_CLAIMED_STATES,
            _CANDIDATE_STATE_ALIASES,
        )
        in_diff = _require_strict_bool(raw.get("claimed_in_diff", True), f"candidates[{idx}].claimed_in_diff")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"candidates[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"candidates[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"candidates[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"candidates[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"candidates[{idx}].declared_label", redactions)
        ccid = _canon_id(cid)
        if ccid in seen_ids:
            dups.append(f"duplicate_candidate:{cid}")
            continue
        seen_ids.add(ccid)
        out.append(
            {
                "candidate_id": cid,
                "canon_id": ccid,
                "package_id": pkg,
                "package_canon_id": _canon_id(pkg),
                "claimed_state": cst,
                "claimed_state_unknown": cst_unk or cst == "unknown",
                "claimed_in_diff": in_diff,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


def _normalize_probes(
    raw_list: Sequence[Mapping[str, Any]] | None,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    if raw_list is None:
        return [], [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DependencyCulpritBisectFailure("type_error", "probes must be sequence or null")
    if len(raw_list) > _HARD_MAX_PROBES:
        raise DependencyCulpritBisectFailure("out_of_bounds", f"probes exceeds {_HARD_MAX_PROBES}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    contra_dups: list[str] = []
    seen_sigs_by_id: dict[str, tuple[Any, ...]] = {}
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DependencyCulpritBisectFailure("type_error", f"probes[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_PROBE_KEYS)
        if unk:
            raise DependencyCulpritBisectFailure("unknown_key", f"Unknown key(s) in probes[{idx}]: {unk}")
        if raw.get("schema") != PROBE_SCHEMA:
            raise DependencyCulpritBisectFailure("schema_mismatch", f"probes[{idx}].schema must be {PROBE_SCHEMA}")
        _check_seal(raw, "probe_seal", compute_probe_seal, "probes", idx)
        prid = _validate_id(raw.get("probe_id"), f"probes[{idx}].probe_id", redactions)
        pkind, pkind_unk = _normalize_enum_closed(
            raw.get("probe_kind"), f"probes[{idx}].probe_kind", PROBE_KINDS, _PROBE_KIND_ALIASES
        )
        applied = _validate_id_list(
            raw.get("applied_package_ids", []), f"probes[{idx}].applied_package_ids", redactions, allow_null=False
        )
        removed_raw = raw.get("removed_package_id")
        removed = (
            _validate_id(removed_raw, f"probes[{idx}].removed_package_id", redactions)
            if removed_raw is not None
            else None
        )
        okind, okind_unk = _normalize_enum_closed(
            raw.get("oracle_outcome_kind"),
            f"probes[{idx}].oracle_outcome_kind",
            ORACLE_OUTCOME_KINDS,
            _ORACLE_OUTCOME_ALIASES,
        )
        co_raw = raw.get("claimed_outcome")
        if co_raw is not None:
            claimed_out, co_unk = _normalize_enum_closed(
                co_raw, f"probes[{idx}].claimed_outcome", ORACLE_OUTCOME_KINDS, _ORACLE_OUTCOME_ALIASES
            )
        else:
            claimed_out, co_unk = None, False
        ec_raw = raw.get("exit_code")
        exit_code = (
            _require_strict_int(ec_raw, f"probes[{idx}].exit_code", min_val=-255, max_val=255)
            if ec_raw is not None
            else None
        )
        dur = _require_strict_int(
            raw.get("duration_seconds"), f"probes[{idx}].duration_seconds", min_val=0, max_val=_HARD_MAX_DURATION_PER_PROBE
        )
        oc_dig = _normalize_digest(raw.get("oracle_command_digest"), f"probes[{idx}].oracle_command_digest", allow_null=True)
        bs_dig = _normalize_digest(raw.get("before_snapshot_digest"), f"probes[{idx}].before_snapshot_digest", allow_null=True)
        as_dig = _normalize_digest(raw.get("after_snapshot_digest"), f"probes[{idx}].after_snapshot_digest", allow_null=True)
        env_shape, env_unk = _normalize_enum_closed(
            raw.get("environment_shape"), f"probes[{idx}].environment_shape", ENVIRONMENT_SHAPES, _ENV_SHAPE_ALIASES
        )
        fresh = _require_strict_bool(raw.get("fresh_environment"), f"probes[{idx}].fresh_environment")
        net_att = _require_strict_bool(raw.get("network_attempted", False), f"probes[{idx}].network_attempted")
        probed_dt = _parse_iso_utc(raw.get("probed_at_utc"), f"probes[{idx}].probed_at_utc")
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"probes[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"probes[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"probes[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"probes[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"probes[{idx}].declared_label", redactions)
        cprid = _canon_id(prid)
        applied_fset = frozenset(_canon_id(x) for x in (applied or []))
        rem_cid = _canon_id(removed) if removed is not None else None
        sem_sig = (
            pkind,
            tuple(sorted(applied_fset)),
            rem_cid,
            okind,
            claimed_out,
            exit_code,
            oc_dig,
            bs_dig,
            as_dig,
            env_shape,
            fresh,
            net_att,
        )
        if cprid in seen_sigs_by_id:
            if seen_sigs_by_id[cprid] != sem_sig:
                contra_dups.append(f"contradictory_duplicate_probe_id:{prid}")
            # Exact identical duplicate probe IDs dedupe cleanly without inflating counts.
            continue
        seen_sigs_by_id[cprid] = sem_sig
        out.append(
            {
                "probe_id": prid,
                "canon_id": cprid,
                "probe_kind": pkind,
                "probe_kind_unknown": pkind_unk or pkind == "unknown",
                "applied_package_ids": applied or [],
                "applied_canon_set": applied_fset,
                "removed_package_id": removed,
                "removed_canon_id": rem_cid,
                "oracle_outcome_kind": okind,
                "oracle_outcome_kind_unknown": okind_unk or okind == "unknown",
                "claimed_outcome": claimed_out,
                "claimed_outcome_unknown": co_unk,
                "exit_code": exit_code,
                "duration_seconds": dur,
                "oracle_command_digest": oc_dig,
                "before_snapshot_digest": bs_dig,
                "after_snapshot_digest": as_dig,
                "environment_shape": env_shape,
                "environment_shape_unknown": env_unk or env_shape == "unknown",
                "fresh_environment": fresh,
                "network_attempted": net_att,
                "probed_at_utc": probed_dt,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups, contra_dups


def _normalize_culprits(
    raw_list: Sequence[Mapping[str, Any]] | None,
    redactions: list[dict[str, str]],
) -> tuple[list[dict[str, Any]], list[str]]:
    if raw_list is None:
        return [], []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise DependencyCulpritBisectFailure("type_error", "culprits must be sequence or null")
    if len(raw_list) > _HARD_MAX_PINS:
        raise DependencyCulpritBisectFailure("out_of_bounds", f"culprits exceeds {_HARD_MAX_PINS}")
    out: list[dict[str, Any]] = []
    dups: list[str] = []
    seen_ids: set[str] = set()
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise DependencyCulpritBisectFailure("type_error", f"culprits[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CULPRIT_KEYS)
        if unk:
            raise DependencyCulpritBisectFailure("unknown_key", f"Unknown key(s) in culprits[{idx}]: {unk}")
        if raw.get("schema") != CULPRIT_SCHEMA:
            raise DependencyCulpritBisectFailure("schema_mismatch", f"culprits[{idx}].schema must be {CULPRIT_SCHEMA}")
        _check_seal(raw, "culprit_seal", compute_culprit_seal, "culprits", idx)
        cid = _validate_id(raw.get("culprit_id"), f"culprits[{idx}].culprit_id", redactions)
        pkg = _validate_id(raw.get("package_id"), f"culprits[{idx}].package_id", redactions)
        csid = _validate_id(raw.get("culprit_set_id"), f"culprits[{idx}].culprit_set_id", redactions)
        role, role_unk = _normalize_enum_closed(
            raw.get("culprit_role"), f"culprits[{idx}].culprit_role", CULPRIT_ROLES, _CULPRIT_ROLE_ALIASES
        )
        cl_suff = _require_strict_bool(raw.get("claimed_sufficient", True), f"culprits[{idx}].claimed_sufficient")
        cl_min = _require_strict_bool(raw.get("claimed_minimal", True), f"culprits[{idx}].claimed_minimal")
        co_raw = raw.get("claimed_outcome")
        if co_raw is not None:
            cl_out, co_unk = _normalize_enum_closed(
                co_raw, f"culprits[{idx}].claimed_outcome", ORACLE_OUTCOME_KINDS, _ORACLE_OUTCOME_ALIASES
            )
        else:
            cl_out, co_unk = None, False
        fleet_id = (
            _validate_id(raw.get("fleet_id"), f"culprits[{idx}].fleet_id", redactions)
            if raw.get("fleet_id") is not None
            else None
        )
        surf = _require_strict_str(raw.get("surface"), f"culprits[{idx}].surface")
        rec_dt = _parse_iso_utc(raw.get("recorded_at_utc"), f"culprits[{idx}].recorded_at_utc")
        current = _require_strict_bool(raw.get("declared_current", True), f"culprits[{idx}].declared_current")
        safe_lbl, lbl_red = _sanitize_text_field(raw.get("declared_label"), f"culprits[{idx}].declared_label", redactions)
        ccid = _canon_id(cid)
        if ccid in seen_ids:
            dups.append(f"duplicate_culprit:{cid}")
            continue
        seen_ids.add(ccid)
        out.append(
            {
                "culprit_id": cid,
                "canon_id": ccid,
                "package_id": pkg,
                "package_canon_id": _canon_id(pkg),
                "culprit_set_id": csid,
                "culprit_role": role,
                "culprit_role_unknown": role_unk or role == "unknown",
                "claimed_sufficient": cl_suff,
                "claimed_minimal": cl_min,
                "claimed_outcome": cl_out,
                "claimed_outcome_unknown": co_unk,
                "fleet_id": fleet_id,
                "surface": surf,
                "recorded_at_utc": rec_dt,
                "declared_current": current,
                "declared_label": safe_lbl,
                "declared_label_redacted": lbl_red,
            }
        )
    return out, dups


# ---------------------------------------------------------------------------
# Core evaluator
# ---------------------------------------------------------------------------


def evaluate_dependency_culprit_bisect(
    *,
    bisect_run_id: str | None = None,
    surface: str = "generic_fixture",
    fleet_id: str = "fleet-a",
    node_id: str = "dcb-hub-a",
    as_of_utc: str | None = None,
    oracle_spec: Mapping[str, Any] | None = None,
    before_snapshot: Mapping[str, Any] | None = None,
    after_snapshot: Mapping[str, Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    candidates: Sequence[Mapping[str, Any]] | None = None,
    probes: Sequence[Mapping[str, Any]] | None = None,
    culprits: Sequence[Mapping[str, Any]] | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_scope: str | None = None,
    declared_label: str | None = None,
    budget_exhausted_claimed: bool = False,
) -> dict[str, Any]:
    """Evaluate offline dependency culprit-set delta-debugging records."""
    _reject_float_nan_anywhere(
        {
            "bisect_run_id": bisect_run_id,
            "surface": surface,
            "fleet_id": fleet_id,
            "node_id": node_id,
            "as_of_utc": as_of_utc,
            "oracle_spec": oracle_spec,
            "before_snapshot": before_snapshot,
            "after_snapshot": after_snapshot,
            "inventory": inventory,
            "reference_inventory": reference_inventory,
            "candidates": candidates,
            "probes": probes,
            "culprits": culprits,
            "policy": policy,
            "declared_scope": declared_scope,
            "declared_label": declared_label,
            "budget_exhausted_claimed": budget_exhausted_claimed,
        }
    )

    redactions: list[dict[str, str]] = []
    run_id = _validate_id(bisect_run_id or "dcb-run-unspecified", "bisect_run_id", redactions)
    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise DependencyCulpritBisectFailure("invalid_surface", f"surface must be one of {sorted(VALID_SURFACES)}")
    fl_id = _validate_id(fleet_id, "fleet_id", redactions)
    nd_id = _validate_id(node_id, "node_id", redactions)
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    budget_exh_flag = _require_strict_bool(budget_exhausted_claimed, "budget_exhausted_claimed")

    eff_policy, policy_seal = _normalize_policy(policy)
    inv_dict, inv_seal = _normalize_inventory(inventory, redactions)
    ref_inv = _normalize_ref_inventory(reference_inventory, redactions)

    top_scope_raw, top_scope_red = _sanitize_text_field(declared_scope, "declared_scope", redactions)
    top_scope, top_scope_unk, top_scope_whole = _normalize_declared_scope(
        top_scope_raw, top_scope_red, "declared_scope"
    )
    safe_lbl, lbl_red = _sanitize_text_field(declared_label, "declared_label", redactions)

    norm_before = _normalize_snapshot(before_snapshot, "before", redactions)
    norm_after = _normalize_snapshot(after_snapshot, "after", redactions)
    norm_cands, dup_cands = _normalize_candidates(candidates, redactions)
    norm_probes, dup_probes, contra_dup_probes = _normalize_probes(probes, redactions)
    norm_culprits, dup_culprits = _normalize_culprits(culprits, redactions)

    # Validate oracle_spec
    decl_oracle_cmd_dig: str | None = None
    decl_before_dig: str | None = None
    decl_after_dig: str | None = None
    decl_env_shape: str | None = None
    oracle_spec_unk = False
    if oracle_spec is not None:
        if not isinstance(oracle_spec, Mapping):
            raise DependencyCulpritBisectFailure("type_error", "oracle_spec must be mapping or null")
        unk_o = sorted(set(oracle_spec.keys()) - ALLOWED_ORACLE_SPEC_KEYS)
        if unk_o:
            raise DependencyCulpritBisectFailure("unknown_key", f"Unknown key(s) in oracle_spec: {unk_o}")
        decl_oracle_cmd_dig = _normalize_digest(
            oracle_spec.get("oracle_command_digest"), "oracle_spec.oracle_command_digest", allow_null=True
        )
        decl_before_dig = _normalize_digest(
            oracle_spec.get("before_snapshot_digest"), "oracle_spec.before_snapshot_digest", allow_null=True
        )
        decl_after_dig = _normalize_digest(
            oracle_spec.get("after_snapshot_digest"), "oracle_spec.after_snapshot_digest", allow_null=True
        )
        if oracle_spec.get("environment_shape") is not None:
            decl_env_shape, oracle_spec_unk = _normalize_enum_closed(
                oracle_spec.get("environment_shape"),
                "oracle_spec.environment_shape",
                ENVIRONMENT_SHAPES,
                _ENV_SHAPE_ALIASES,
            )

    # Accumulators
    block_reasons: list[str] = []
    candidate_violations: list[str] = []
    oracle_violations: list[str] = []
    minimality_violations: list[str] = []
    budget_violations: list[str] = []
    binding_violations: list[str] = []
    contradictions: list[str] = list(contra_dup_probes)
    stale_records: list[str] = []
    out_of_inventory_items: list[str] = []
    duplicate_items: list[str] = list(dup_cands + dup_probes + dup_culprits)
    ghost_records: list[str] = []
    unknown_kinds: list[str] = []
    inventory_weakening: list[str] = []
    unknown_reasons: list[str] = []
    polarity_unknown_reasons: list[str] = []
    partial_reasons: list[str] = []

    if as_of_dt is None:
        unknown_reasons.append("missing_as_of_utc")

    # Top-level and record-level declared_label binding + polarity closed set
    _check_label_binding(
        safe_lbl,
        lbl_red,
        "declared_label",
        polarity_unknown_reasons=polarity_unknown_reasons,
        binding_violations=binding_violations,
    )
    for role_lbl, snp in (("before_snapshot", norm_before), ("after_snapshot", norm_after)):
        if snp is not None:
            _check_label_binding(
                snp["declared_label"],
                snp["declared_label_redacted"],
                f"{role_lbl}.declared_label",
                polarity_unknown_reasons=polarity_unknown_reasons,
                binding_violations=binding_violations,
            )
    for c in norm_cands:
        _check_label_binding(
            c["declared_label"],
            c["declared_label_redacted"],
            f"candidates[{c['candidate_id']}].declared_label",
            polarity_unknown_reasons=polarity_unknown_reasons,
            binding_violations=binding_violations,
        )
    for p in norm_probes:
        _check_label_binding(
            p["declared_label"],
            p["declared_label_redacted"],
            f"probes[{p['probe_id']}].declared_label",
            polarity_unknown_reasons=polarity_unknown_reasons,
            binding_violations=binding_violations,
        )
    for cl in norm_culprits:
        _check_label_binding(
            cl["declared_label"],
            cl["declared_label_redacted"],
            f"culprits[{cl['culprit_id']}].declared_label",
            polarity_unknown_reasons=polarity_unknown_reasons,
            binding_violations=binding_violations,
        )

    # Binding & freshness helper
    def _check_rec_binding(rec: Mapping[str, Any], kind: str, rid: str) -> None:
        if rec["fleet_id"] is not None and rec["fleet_id"] != fl_id:
            stale_records.append(f"cross_fleet_replay:{kind}:{rid}")
        if rec["surface"] != surf and rec["surface"] != "generic_fixture" and surf != "generic_fixture":
            stale_records.append(f"cross_surface_replay:{kind}:{rid}")
        if not rec["declared_current"]:
            stale_records.append(f"stale_non_current:{kind}:{rid}")
        if as_of_dt is not None and rec["recorded_at_utc"] > as_of_dt:
            stale_records.append(f"future_recorded_at:{kind}:{rid}")

    for role_lbl, snp in (("before_snapshot", norm_before), ("after_snapshot", norm_after)):
        if snp is not None:
            _check_rec_binding(snp, role_lbl, snp["snapshot_id"])
    for c in norm_cands:
        _check_rec_binding(c, "candidate", c["candidate_id"])
    for p in norm_probes:
        _check_rec_binding(p, "probe", p["probe_id"])
    for cl in norm_culprits:
        _check_rec_binding(cl, "culprit", cl["culprit_id"])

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

    # ------------------------------------------------------------------
    # 1) Snapshot validation & derived diff (never supplied!)
    # ------------------------------------------------------------------
    before_pins: dict[str, dict[str, Any]] = {}
    after_pins: dict[str, dict[str, Any]] = {}
    diff_pins: dict[str, dict[str, Any]] = {}
    unchanged_pins: set[str] = set()
    snapshot_ids_present: set[str] = set()

    if norm_before is None:
        unknown_reasons.append("missing_before_snapshot")
    else:
        snapshot_ids_present.add(norm_before["canon_id"])
        if norm_before["snapshot_role"] != "before":
            contradictions.append("before_snapshot_wrong_role")
        if norm_before["snapshot_kind_unknown"]:
            unknown_kinds.append(f"unknown_snapshot_kind:{norm_before['snapshot_id']}")
        if norm_before["snapshot_digest"] is None:
            unknown_reasons.append("missing_before_snapshot_digest")
        if not norm_before["wheelhouse_offline"]:
            unknown_reasons.append("before_snapshot_not_offline_wheelhouse")
        if norm_before["pins_missing"]:
            unknown_reasons.append("before_snapshot_pins_null")
        for p in norm_before["pins"]:
            cid = p["canon_id"]
            if cid in before_pins:
                duplicate_items.append(f"duplicate_pin_in_before:{p['package_id']}")
                contradictions.append(f"duplicate_pin_in_before:{p['package_id']}")
                continue
            before_pins[cid] = p
            if p["pin_kind_unknown"]:
                unknown_kinds.append(f"unknown_pin_kind:before:{p['package_id']}")
            if p["network_required"]:
                unknown_reasons.append(f"network_required_pin:before:{p['package_id']}")

    if norm_after is None:
        unknown_reasons.append("missing_after_snapshot")
    else:
        snapshot_ids_present.add(norm_after["canon_id"])
        if norm_after["snapshot_role"] != "after":
            contradictions.append("after_snapshot_wrong_role")
        if norm_after["snapshot_kind_unknown"]:
            unknown_kinds.append(f"unknown_snapshot_kind:{norm_after['snapshot_id']}")
        if norm_after["snapshot_digest"] is None:
            unknown_reasons.append("missing_after_snapshot_digest")
        if not norm_after["wheelhouse_offline"]:
            unknown_reasons.append("after_snapshot_not_offline_wheelhouse")
        if norm_after["pins_missing"]:
            unknown_reasons.append("after_snapshot_pins_null")
        for p in norm_after["pins"]:
            cid = p["canon_id"]
            if cid in after_pins:
                duplicate_items.append(f"duplicate_pin_in_after:{p['package_id']}")
                contradictions.append(f"duplicate_pin_in_after:{p['package_id']}")
                continue
            after_pins[cid] = p
            if p["pin_kind_unknown"]:
                unknown_kinds.append(f"unknown_pin_kind:after:{p['package_id']}")
            if p["network_required"]:
                unknown_reasons.append(f"network_required_pin:after:{p['package_id']}")

    if norm_before is not None and norm_after is not None:
        all_pkgs = sorted(set(before_pins.keys()) | set(after_pins.keys()))
        for cid in all_pkgs:
            bp = before_pins.get(cid)
            ap = after_pins.get(cid)
            pkg_lbl = (ap or bp)["package_id"]  # type: ignore[index]
            if bp is not None and ap is not None:
                if bp["digest"] is None or ap["digest"] is None:
                    unknown_reasons.append(f"missing_pin_digest:{pkg_lbl}")
                    diff_pins[cid] = {"package_id": pkg_lbl, "diff_kind": "digest_unknown", "before": bp, "after": ap}
                elif bp["version"] == ap["version"] and bp["digest"] == ap["digest"]:
                    unchanged_pins.add(cid)
                elif bp["version"] == ap["version"] and bp["digest"] != ap["digest"]:
                    diff_pins[cid] = {"package_id": pkg_lbl, "diff_kind": "digest_changed_same_version", "before": bp, "after": ap}
                else:
                    diff_pins[cid] = {"package_id": pkg_lbl, "diff_kind": "version_and_or_digest_changed", "before": bp, "after": ap}
            elif bp is None and ap is not None:
                if ap["digest"] is None:
                    unknown_reasons.append(f"missing_pin_digest:{pkg_lbl}")
                diff_pins[cid] = {"package_id": pkg_lbl, "diff_kind": "added", "before": None, "after": ap}
            else:
                if bp is not None and bp["digest"] is None:
                    unknown_reasons.append(f"missing_pin_digest:{pkg_lbl}")
                diff_pins[cid] = {"package_id": pkg_lbl, "diff_kind": "removed", "before": bp, "after": None}
        if not diff_pins:
            unknown_reasons.append("zero_diff_pins_denominator")

    # Bind declared oracle / snapshot digests
    eff_oracle_cmd_dig = decl_oracle_cmd_dig or (inv_dict["oracle_command_digest"] if inv_dict else None)
    eff_before_dig = decl_before_dig or (inv_dict["before_snapshot_digest"] if inv_dict else None) or (
        norm_before["snapshot_digest"] if norm_before else None
    )
    eff_after_dig = decl_after_dig or (inv_dict["after_snapshot_digest"] if inv_dict else None) or (
        norm_after["snapshot_digest"] if norm_after else None
    )
    eff_env_shape = decl_env_shape or (inv_dict["environment_shape"] if inv_dict else None) or "fresh_isolated_offline"
    if oracle_spec_unk or (inv_dict and inv_dict["environment_shape_unknown"]):
        unknown_kinds.append("unknown_environment_shape")
    if eff_oracle_cmd_dig is None:
        unknown_reasons.append("missing_oracle_command_digest")
    if norm_before is not None and norm_before["snapshot_digest"] is not None and eff_before_dig is not None:
        if norm_before["snapshot_digest"] != eff_before_dig:
            binding_violations.append("before_snapshot_digest_mismatch")
    if norm_after is not None and norm_after["snapshot_digest"] is not None and eff_after_dig is not None:
        if norm_after["snapshot_digest"] != eff_after_dig:
            binding_violations.append("after_snapshot_digest_mismatch")
    if eff_before_dig is not None and eff_after_dig is not None and eff_before_dig == eff_after_dig:
        binding_violations.append("before_and_after_snapshot_digest_identical")
    if inv_dict is not None:
        if inv_dict["before_snapshot_digest"] is not None and norm_before is not None and norm_before["snapshot_digest"] != inv_dict["before_snapshot_digest"]:
            binding_violations.append("inventory_before_snapshot_digest_mismatch")
        if inv_dict["after_snapshot_digest"] is not None and norm_after is not None and norm_after["snapshot_digest"] != inv_dict["after_snapshot_digest"]:
            binding_violations.append("inventory_after_snapshot_digest_mismatch")

    # ------------------------------------------------------------------
    # 2) Inventory completeness & weakening checks
    # ------------------------------------------------------------------
    cand_pkg_set = {c["package_canon_id"] for c in norm_cands}
    diff_pkg_set = set(diff_pins.keys())
    if inv_dict is None:
        unknown_reasons.append("missing_inventory")
        if whole_scope_claimed:
            unknown_reasons.append("whole_scope_without_inventory")
    else:
        id_map_checks = (
            ("snapshot_ids", "declared_snapshot_ids", "declared_snapshot_count", snapshot_ids_present),
            ("diff_pin_ids", "declared_diff_pin_ids", "declared_diff_pin_count", diff_pkg_set),
            ("candidate_ids", "declared_candidate_ids", "declared_candidate_count", {c["canon_id"] for c in norm_cands}),
            ("probe_ids", "declared_probe_ids", "declared_probe_count", {p["canon_id"] for p in norm_probes}),
            ("culprit_ids", "declared_culprit_ids", "declared_culprit_count", {cl["canon_id"] for cl in norm_culprits}),
        )
        for ref_key, ids_key, cnt_key, present_set in id_map_checks:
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
            for mid in sorted(decl_set - present_set):
                out_of_inventory_items.append(f"missing_declared:{ref_key}:{mid}")
                unknown_reasons.append(f"missing_declared:{ref_key}:{mid}")
            for eid in sorted(present_set - decl_set):
                out_of_inventory_items.append(f"extra_undeclared:{ref_key}:{eid}")
                unknown_reasons.append(f"extra_undeclared:{ref_key}:{eid}")
            if ref_inv is not None and ref_key in ref_inv:
                for dr in sorted(ref_inv[ref_key] - decl_set):
                    inventory_weakening.append(f"dropped_from_reference_inventory:{ref_key}:{dr}")
        if whole_scope_claimed:
            if ref_inv is not None:
                for ref_key, _ids_key, _cnt_key, present_set in id_map_checks:
                    if ref_key in ref_inv and not ref_inv[ref_key].issubset(present_set):
                        block_reasons.append(f"subset_presented_as_whole_scope:{ref_key}")
            if out_of_inventory_items or duplicate_items:
                block_reasons.append("subset_or_mismatch_with_whole_scope_label")

    # ------------------------------------------------------------------
    # 3) Oracle classification, binding, and symmetric outcome reconciliation
    # ------------------------------------------------------------------
    raw_evaluated_probes: list[dict[str, Any]] = []
    for p in sorted(norm_probes, key=lambda x: (x["probed_at_utc"], x["canon_id"])):
        pid = p["probe_id"]
        if as_of_dt is not None and p["probed_at_utc"] > as_of_dt:
            stale_records.append(f"future_probe_timestamp:{pid}")

        if p["probe_kind_unknown"]:
            unknown_kinds.append(f"unknown_probe_kind:{pid}")
        if p["oracle_outcome_kind_unknown"]:
            unknown_kinds.append(f"unknown_oracle_outcome_kind:{pid}")
        if p["environment_shape_unknown"]:
            unknown_kinds.append(f"unknown_probe_env_shape:{pid}")

        # Binding checks against declared oracle/snapshots/env
        probe_bound = True
        if eff_oracle_cmd_dig is None or p["oracle_command_digest"] is None:
            probe_bound = False
            unknown_reasons.append(f"probe_missing_oracle_digest:{pid}")
        elif p["oracle_command_digest"] != eff_oracle_cmd_dig:
            probe_bound = False
            binding_violations.append(f"probe_oracle_digest_mismatch:{pid}")
        if eff_before_dig is None or p["before_snapshot_digest"] is None:
            probe_bound = False
            unknown_reasons.append(f"probe_missing_before_snapshot_digest:{pid}")
        elif p["before_snapshot_digest"] != eff_before_dig:
            probe_bound = False
            binding_violations.append(f"probe_before_snapshot_mismatch:{pid}")
        if eff_after_dig is None or p["after_snapshot_digest"] is None:
            probe_bound = False
            unknown_reasons.append(f"probe_missing_after_snapshot_digest:{pid}")
        elif p["after_snapshot_digest"] != eff_after_dig:
            probe_bound = False
            binding_violations.append(f"probe_after_snapshot_mismatch:{pid}")
        if p["environment_shape"] != eff_env_shape:
            probe_bound = False
            binding_violations.append(f"probe_environment_shape_mismatch:{pid}")
        if not p["fresh_environment"]:
            probe_bound = False
            oracle_violations.append(f"probe_not_fresh_environment:{pid}")
        if p["network_attempted"]:
            probe_bound = False
            unknown_reasons.append(f"probe_network_attempted:{pid}")

        # baseline_before must describe the unmodified before-snapshot (no applied/removed pins).
        if p["probe_kind"] == "baseline_before":
            if p["applied_canon_set"]:
                probe_bound = False
                binding_violations.append(f"baseline_before_nonempty_applied_set:{pid}")
            if p["removed_canon_id"] is not None:
                probe_bound = False
                binding_violations.append(f"baseline_before_has_removed_package:{pid}")

        # Verify all applied/removed packages exist in snapshot universe
        for pkg_c in sorted(p["applied_canon_set"]):
            if pkg_c not in diff_pins and pkg_c not in unchanged_pins:
                ghost_records.append(f"ghost_probe_package:{pid}:{pkg_c}")
        if p["removed_canon_id"] is not None:
            if p["removed_canon_id"] not in diff_pins and p["removed_canon_id"] not in unchanged_pins:
                ghost_records.append(f"ghost_probe_removed_package:{pid}:{p['removed_package_id']}")
            elif p["removed_canon_id"] in p["applied_canon_set"]:
                contradictions.append(f"removal_probe_still_contains_removed_pkg:{pid}")

        # Classify oracle outcome strictly from shape
        okind = p["oracle_outcome_kind"]
        ec = p["exit_code"]
        if (
            not probe_bound
            or p["probe_kind_unknown"]
            or p["oracle_outcome_kind_unknown"]
            or p["network_attempted"]
            or okind in ("timeout", "install_conflict", "missing_command", "env_build_failure", "network_needed", "unknown")
            or ec is None
        ):
            derived_out = "unknown"
        elif okind == "pass":
            if ec != 0:
                contradictions.append(f"oracle_pass_nonzero_exit:{pid}")
                derived_out = "unknown"
            else:
                derived_out = "pass"
        elif okind == "fail":
            if ec == 0:
                contradictions.append(f"oracle_fail_zero_exit:{pid}")
                derived_out = "unknown"
            else:
                derived_out = "fail"
        else:
            derived_out = "unknown"

        if p["claimed_outcome"] is not None:
            if p["claimed_outcome_unknown"]:
                unknown_kinds.append(f"unknown_probe_claimed_outcome:{pid}")
            elif p["claimed_outcome"] != derived_out:
                contradictions.append(f"probe_claimed_{p['claimed_outcome']}_actual_{derived_out}:{pid}")

        raw_evaluated_probes.append({**p, "derived_outcome": derived_out, "bound": probe_bound})

    # Reconcile probe outcomes symmetrically per semantic identity
    # (exact duplicates dedupe cleanly; contradictory outcomes become unknown + blocked).
    grouped_probes: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for ep in raw_evaluated_probes:
        gkey = (
            ep["probe_kind"],
            tuple(sorted(ep["applied_canon_set"])),
            ep["removed_canon_id"],
            ep["oracle_command_digest"],
            ep["before_snapshot_digest"],
            ep["after_snapshot_digest"],
            ep["environment_shape"],
        )
        grouped_probes.setdefault(gkey, []).append(ep)

    valid_probes: list[dict[str, Any]] = []
    for gkey in sorted(grouped_probes.keys(), key=lambda k: (str(k[0]), k[1], str(k[2] or ""), str(k[3] or ""), str(k[4] or ""), str(k[5] or ""), str(k[6] or ""))):
        group = grouped_probes[gkey]
        rep_p = dict(min(group, key=lambda x: (x["probed_at_utc"], x["canon_id"])))
        outcomes = {x["derived_outcome"] for x in group}
        if len(outcomes) > 1:
            applied_sig = ",".join(gkey[1]) if gkey[1] else "empty"
            contradictions.append(f"contradictory_probe_outcomes:{rep_p['probe_kind']}:{applied_sig}")
            rep_p["derived_outcome"] = "unknown"
            rep_p["bound"] = all(x["bound"] for x in group)
        else:
            rep_p["derived_outcome"] = next(iter(outcomes))
            rep_p["bound"] = all(x["bound"] for x in group)
        valid_probes.append(rep_p)

    # Cross-kind symmetric contradiction check: culprit_apply vs bisect_subset on same applied set
    apply_like_groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for vp in valid_probes:
        if vp["probe_kind"] in ("culprit_apply", "bisect_subset"):
            akey = (
                tuple(sorted(vp["applied_canon_set"])),
                vp["oracle_command_digest"],
                vp["before_snapshot_digest"],
                vp["after_snapshot_digest"],
                vp["environment_shape"],
            )
            apply_like_groups.setdefault(akey, []).append(vp)
    for akey, agroup in apply_like_groups.items():
        if len(agroup) > 1 and len({x["derived_outcome"] for x in agroup}) > 1:
            applied_sig = ",".join(akey[0]) if akey[0] else "empty"
            contradictions.append(f"contradictory_probe_outcomes:apply_vs_bisect:{applied_sig}")
            for x in agroup:
                x["derived_outcome"] = "unknown"

    # Removal cross-check when one removal_check omits removed_package_id
    rem_like_groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for vp in valid_probes:
        if vp["probe_kind"] == "removal_check":
            rkey = (
                tuple(sorted(vp["applied_canon_set"])),
                vp["oracle_command_digest"],
                vp["before_snapshot_digest"],
                vp["after_snapshot_digest"],
                vp["environment_shape"],
            )
            rem_like_groups.setdefault(rkey, []).append(vp)
    for rkey, rgroup in rem_like_groups.items():
        if any(x["removed_canon_id"] is None for x in rgroup) and len({x["derived_outcome"] for x in rgroup}) > 1:
            applied_sig = ",".join(rkey[0]) if rkey[0] else "empty"
            contradictions.append(f"contradictory_probe_outcomes:removal_check:{applied_sig}")
            for x in rgroup:
                x["derived_outcome"] = "unknown"

    # Build reconciled counts, records, and candidate coverage sets from reconciled probes only.
    orc_pass = orc_fail = orc_unk = 0
    total_wall_seconds = 0
    probe_records: list[dict[str, Any]] = []
    packages_in_valid_nonunk_probes: set[str] = set()
    packages_in_unknown_probes: set[str] = set()
    packages_in_fail_probes: set[str] = set()

    for vp in sorted(valid_probes, key=lambda x: (x["probed_at_utc"], x["canon_id"])):
        total_wall_seconds += vp["duration_seconds"]
        derived_out = vp["derived_outcome"]
        probe_bound = vp["bound"]
        if derived_out == "pass":
            orc_pass += 1
        elif derived_out == "fail":
            orc_fail += 1
        else:
            orc_unk += 1
            for pkg_c in vp["applied_canon_set"]:
                if pkg_c in diff_pins:
                    packages_in_unknown_probes.add(pkg_c)
            if vp["removed_canon_id"] in diff_pins:
                packages_in_unknown_probes.add(vp["removed_canon_id"])

        if derived_out in ("pass", "fail") and probe_bound:
            for pkg_c in vp["applied_canon_set"]:
                if pkg_c in diff_pins:
                    packages_in_valid_nonunk_probes.add(pkg_c)
                    if derived_out == "fail":
                        packages_in_fail_probes.add(pkg_c)
            if vp["removed_canon_id"] in diff_pins:
                packages_in_valid_nonunk_probes.add(vp["removed_canon_id"])

        probe_records.append(
            {
                "probe_id": vp["probe_id"],
                "probe_kind": vp["probe_kind"],
                "applied_package_ids": list(vp["applied_package_ids"]),
                "removed_package_id": vp["removed_package_id"],
                "oracle_outcome_kind": vp["oracle_outcome_kind"],
                "derived_outcome": derived_out,
                "exit_code": vp["exit_code"],
                "duration_seconds": vp["duration_seconds"],
                "bound_to_declared_oracle": probe_bound,
                "absence_claimable": False,
            }
        )

    # Require exactly one reconciled passing bound baseline_before probe.
    baseline_groups = [vp for vp in valid_probes if vp["probe_kind"] == "baseline_before"]
    baseline_verified = False
    if len(baseline_groups) == 0:
        unknown_reasons.append("missing_baseline_before_probe")
    elif len(baseline_groups) > 1:
        contradictions.append("multiple_baseline_before_probes")
    else:
        bg = baseline_groups[0]
        if bg["derived_outcome"] == "fail":
            oracle_violations.append(f"baseline_before_failed:{bg['probe_id']}")
        elif not bg["bound"]:
            binding_violations.append(f"baseline_before_unbound:{bg['probe_id']}")
        elif bg["derived_outcome"] != "pass":
            unknown_reasons.append(f"baseline_before_outcome_not_pass:{bg['probe_id']}")
        else:
            baseline_verified = True

    orc_total = len(valid_probes)
    if inv_dict is not None and inv_dict["declared_probes_spent"] is not None and inv_dict["declared_probes_spent"] != orc_total:
        contradictions.append("declared_probes_spent_mismatch_records")

    oracle_denominator = {
        "probes_total": orc_total,
        "pass_count": orc_pass,
        "fail_count": orc_fail,
        "unknown_count": orc_unk,
        "baseline_verified": baseline_verified,
        "reconciled": (orc_pass + orc_fail + orc_unk) == orc_total,
    }
    if orc_total == 0:
        unknown_reasons.append("zero_probe_denominator")

    # ------------------------------------------------------------------
    # 4) Candidate denominator reconciled both directions against diff_pins
    # ------------------------------------------------------------------
    cand_by_pkg: dict[str, list[dict[str, Any]]] = {}
    for c in norm_cands:
        cand_by_pkg.setdefault(c["package_canon_id"], []).append(c)

    for pkg_c, clist in sorted(cand_by_pkg.items()):
        if len(clist) > 1:
            duplicate_items.append(f"duplicate_candidate_package:{clist[0]['package_id']}")
        if pkg_c in unchanged_pins:
            candidate_violations.append(f"unchanged_pin_as_candidate:{clist[0]['package_id']}")
        elif pkg_c not in diff_pins:
            ghost_records.append(f"ghost_candidate_package:{clist[0]['package_id']}")

    missing_diff_candidates = sorted(diff_pkg_set - cand_pkg_set)
    for mp in missing_diff_candidates:
        pkg_lbl = diff_pins[mp]["package_id"]
        if whole_scope_claimed:
            candidate_violations.append(f"subset_of_diff_presented_as_whole:{pkg_lbl}")
        else:
            unknown_reasons.append(f"missing_diff_pin_candidate:{pkg_lbl}")

    cand_tested = cand_untested = cand_unk = 0
    candidate_records: list[dict[str, Any]] = []
    for pkg_c in sorted(diff_pkg_set):
        dinfo = diff_pins[pkg_c]
        pkg_lbl = dinfo["package_id"]
        clist = cand_by_pkg.get(pkg_c, [])
        cl_state = clist[0]["claimed_state"] if clist else None
        if clist and clist[0]["claimed_state_unknown"]:
            unknown_kinds.append(f"unknown_candidate_state:{clist[0]['candidate_id']}")
        if clist and not clist[0]["claimed_in_diff"]:
            contradictions.append(f"diff_pin_claimed_not_in_diff:{pkg_lbl}")

        if not clist:
            derived_cst = "unknown"
            cand_unk += 1
        elif pkg_c in packages_in_valid_nonunk_probes:
            derived_cst = "tested"
            cand_tested += 1
        elif pkg_c in packages_in_unknown_probes:
            derived_cst = "unknown"
            cand_unk += 1
            if cl_state == "tested":
                contradictions.append(f"unknown_probe_candidate_claimed_tested:{pkg_lbl}")
        else:
            derived_cst = "untested"
            cand_untested += 1
            partial_reasons.append(f"untested_diff_pin:{pkg_lbl}")
            if cl_state == "tested":
                contradictions.append(f"untested_candidate_claimed_tested:{pkg_lbl}")

        candidate_records.append(
            {
                "package_id": pkg_lbl,
                "diff_kind": dinfo["diff_kind"],
                "before_version": dinfo["before"]["version"] if dinfo["before"] else None,
                "after_version": dinfo["after"]["version"] if dinfo["after"] else None,
                "before_digest": dinfo["before"]["digest"] if dinfo["before"] else None,
                "after_digest": dinfo["after"]["digest"] if dinfo["after"] else None,
                "claimed_state": cl_state,
                "derived_state": derived_cst,
                "absence_claimable": False,
            }
        )

    diff_total = len(diff_pkg_set)
    candidate_denominator = {
        "diff_pins_total": diff_total,
        "tested": cand_tested,
        "untested": cand_untested,
        "unknown": cand_unk,
        "reconciled": (cand_tested + cand_untested + cand_unk) == diff_total,
    }

    # ------------------------------------------------------------------
    # 5) Culprit set sufficiency & 1-minimality denominator
    # ------------------------------------------------------------------
    culprit_pkg_set: set[str] = set()
    culprit_records: list[dict[str, Any]] = []
    seen_cul_pkgs: set[str] = set()
    any_claimed_sufficient = False
    any_claimed_minimal = False
    for cl in sorted(norm_culprits, key=lambda x: x["canon_id"]):
        pkg_c = cl["package_canon_id"]
        pkg_lbl = cl["package_id"]
        if pkg_c in seen_cul_pkgs:
            duplicate_items.append(f"duplicate_culprit_package:{pkg_lbl}")
        seen_cul_pkgs.add(pkg_c)
        if cl["culprit_role_unknown"]:
            unknown_kinds.append(f"unknown_culprit_role:{cl['culprit_id']}")
        if cl["claimed_outcome_unknown"]:
            unknown_kinds.append(f"unknown_culprit_claimed_outcome:{cl['culprit_id']}")
        if cl["claimed_sufficient"]:
            any_claimed_sufficient = True
        if cl["claimed_minimal"]:
            any_claimed_minimal = True
        if pkg_c in unchanged_pins:
            minimality_violations.append(f"blamed_unchanged_pin:{pkg_lbl}")
        elif pkg_c not in diff_pins:
            ghost_records.append(f"ghost_culprit_package:{pkg_lbl}")
        else:
            culprit_pkg_set.add(pkg_c)
            if pkg_c in packages_in_unknown_probes and pkg_c not in packages_in_fail_probes:
                minimality_violations.append(f"unknown_outcome_as_blame:{pkg_lbl}")
            elif pkg_c not in packages_in_valid_nonunk_probes:
                unknown_reasons.append(f"culprit_unprobed:{pkg_lbl}")

    # Sufficiency direction: applying culprit_pkg_set reproduces failure
    cul_fset = frozenset(culprit_pkg_set)
    apply_probes = [
        p for p in valid_probes
        if p["bound"] and p["probe_kind"] == "culprit_apply" and p["applied_canon_set"] == cul_fset
    ]
    sufficient_proven = any(p["derived_outcome"] == "fail" for p in apply_probes)
    if culprit_pkg_set:
        if not sufficient_proven:
            if any_claimed_sufficient:
                minimality_violations.append("culprit_sufficiency_unproven_or_contradicted")
            elif not apply_probes:
                partial_reasons.append("culprit_apply_probe_missing")
            else:
                unknown_reasons.append("culprit_apply_probe_unknown")
        # For interacting sets (size >= 2), check if any proper subset apply probe already failed
        if len(culprit_pkg_set) >= 2:
            for p in valid_probes:
                if (
                    p["bound"]
                    and p["probe_kind"] in ("culprit_apply", "bisect_subset")
                    and p["derived_outcome"] == "fail"
                    and p["applied_canon_set"]
                    and p["applied_canon_set"] < cul_fset
                ):
                    minimality_violations.append("proper_subset_already_sufficient_not_minimal")
                    break
    else:
        unknown_reasons.append("zero_culprit_set_denominator")

    # 1-Minimality (necessity direction): removing each single culprit member changes fail -> pass
    min_necessary = min_redundant = min_unprobed = min_unk = 0
    for pkg_c in sorted(culprit_pkg_set):
        pkg_lbl = diff_pins[pkg_c]["package_id"]
        target_set = cul_fset - {pkg_c}
        rem_probes = [
            p for p in valid_probes
            if p["bound"]
            and p["probe_kind"] == "removal_check"
            and p["applied_canon_set"] == target_set
            and (p["removed_canon_id"] is None or p["removed_canon_id"] == pkg_c)
        ]
        cl_for_pkg = [cl for cl in norm_culprits if cl["package_canon_id"] == pkg_c]
        pkg_claimed_min = any(cl["claimed_minimal"] for cl in cl_for_pkg)
        if not rem_probes:
            min_unprobed += 1
            if pkg_claimed_min:
                minimality_violations.append(f"minimality_claimed_with_unprobed_removal:{pkg_lbl}")
            else:
                partial_reasons.append(f"unprobed_removal:{pkg_lbl}")
            rem_status = "unprobed"
        elif any(p["derived_outcome"] == "fail" for p in rem_probes):
            min_redundant += 1
            minimality_violations.append(f"redundant_culprit_member_not_minimal:{pkg_lbl}")
            rem_status = "redundant"
        elif any(p["derived_outcome"] == "pass" for p in rem_probes):
            min_necessary += 1
            rem_status = "necessary_proven"
        else:
            min_unk += 1
            if pkg_claimed_min:
                minimality_violations.append(f"unknown_removal_claimed_minimal:{pkg_lbl}")
            rem_status = "unknown"

        for cl in cl_for_pkg:
            if len(culprit_pkg_set) == 1 and cl["culprit_role"] == "interacting_member":
                contradictions.append(f"single_culprit_claimed_interacting:{pkg_lbl}")
            elif len(culprit_pkg_set) >= 2 and cl["culprit_role"] == "single_culprit":
                contradictions.append(f"interacting_member_claimed_single:{pkg_lbl}")
            culprit_records.append(
                {
                    "culprit_id": cl["culprit_id"],
                    "package_id": pkg_lbl,
                    "culprit_set_id": cl["culprit_set_id"],
                    "culprit_role": cl["culprit_role"],
                    "removal_status": rem_status,
                    "sufficient_proven": sufficient_proven,
                    "absence_claimable": False,
                }
            )

    cul_size = len(culprit_pkg_set)
    minimality_denominator = {
        "culprit_size": cul_size,
        "necessary_proven": min_necessary,
        "redundant": min_redundant,
        "unprobed": min_unprobed,
        "unknown": min_unk,
        "sufficient_proven": sufficient_proven,
        "reconciled": (min_necessary + min_redundant + min_unprobed + min_unk) == cul_size,
    }

    if cul_size == 0:
        culprit_pattern = "none"
    elif min_redundant > 0:
        culprit_pattern = "redundant_set"
    elif not sufficient_proven:
        culprit_pattern = "insufficient_set"
    elif cul_size == 1 and min_necessary == 1:
        culprit_pattern = "single_culprit"
    elif cul_size >= 2 and min_necessary == cul_size:
        culprit_pattern = "interacting_set"
    else:
        culprit_pattern = "unknown"

    # ------------------------------------------------------------------
    # 6) Budget honesty (probes spent strictly from per-probe records)
    # ------------------------------------------------------------------
    budget_limit = eff_policy["max_probes"]
    probes_spent = len(valid_probes)
    probes_within = min(probes_spent, budget_limit)
    probes_remaining = max(0, budget_limit - probes_spent)
    budget_over = max(0, probes_spent - budget_limit)
    if budget_over > 0:
        budget_violations.append("probe_budget_exceeded")
    if total_wall_seconds > eff_policy["max_wall_seconds"]:
        budget_violations.append("wall_time_budget_exceeded")
    if budget_exh_flag or (probes_spent >= budget_limit and (cand_untested > 0 or min_unprobed > 0)):
        partial_reasons.append("budget_exhausted_partial")
        if any_claimed_minimal and min_unprobed > 0:
            minimality_violations.append("budget_exhausted_claimed_minimal")

    budget_denominator = {
        "budget_limit": budget_limit,
        "probes_spent_within_budget": probes_within,
        "probes_remaining": probes_remaining,
        "probes_spent_total": probes_spent,
        "budget_over_limit": budget_over,
        "wall_seconds_spent": total_wall_seconds,
        "max_wall_seconds": eff_policy["max_wall_seconds"],
        "reconciled": (probes_within + probes_remaining) == budget_limit,
    }

    # Secret/identifier redactions anywhere in records demote verdict (redaction alone never passes!)
    for rd in redactions:
        binding_violations.append(f"secret_or_identifier_in_record:{rd['field']}")

    # Deduplicate deterministically
    block_reasons = sorted(set(block_reasons))
    candidate_violations = sorted(set(candidate_violations))
    oracle_violations = sorted(set(oracle_violations))
    minimality_violations = sorted(set(minimality_violations))
    budget_violations = sorted(set(budget_violations))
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
            block_reasons
            or candidate_violations
            or oracle_violations
            or minimality_violations
            or budget_violations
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
            or cand_untested > 0
            or cand_unk > 0
            or orc_unk > 0
            or min_redundant > 0
            or min_unprobed > 0
            or min_unk > 0
            or not sufficient_proven
        ):
            unknown_reasons = sorted(set(unknown_reasons + ["favourable_label_with_non_complete_state"]))

    has_block = bool(
        block_reasons
        or candidate_violations
        or oracle_violations
        or minimality_violations
        or budget_violations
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
        or diff_total == 0
        or orc_total == 0
        or cul_size == 0
        or cand_unk > 0
        or orc_unk > 0
        or min_unk > 0
        or not candidate_denominator["reconciled"]
        or not oracle_denominator["reconciled"]
        or not baseline_verified
        or not minimality_denominator["reconciled"]
        or not budget_denominator["reconciled"]
    )
    has_partial = bool(partial_reasons or cand_untested > 0 or min_unprobed > 0 or not sufficient_proven)

    reasons = sorted(
        set(
            block_reasons
            + candidate_violations
            + oracle_violations
            + minimality_violations
            + budget_violations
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
        "diff_pins_total": diff_total,
        "unchanged_pins_total": len(unchanged_pins),
        "candidates_tested": cand_tested,
        "candidates_untested": cand_untested,
        "candidates_unknown": cand_unk,
        "probes_total": orc_total,
        "probes_pass": orc_pass,
        "probes_fail": orc_fail,
        "probes_unknown": orc_unk,
        "culprit_size": cul_size,
        "minimality_necessary_proven": min_necessary,
        "minimality_redundant": min_redundant,
        "minimality_unprobed": min_unprobed,
        "minimality_unknown": min_unk,
        "budget_limit": budget_limit,
        "budget_probes_within": probes_within,
        "budget_probes_remaining": probes_remaining,
        "budget_over_limit": budget_over,
        "wall_seconds_spent": total_wall_seconds,
        "candidate_violations_count": len(candidate_violations),
        "oracle_violations_count": len(oracle_violations),
        "minimality_violations_count": len(minimality_violations),
        "budget_violations_count": len(budget_violations),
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
        "bisect_run_id": run_id,
        "bisect_phase": phase,
        "surface": surf,
        "fleet_id": fl_id,
        "node_id": nd_id,
        "as_of_utc": as_of_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if as_of_dt else None,
        "verdict": verdict,
        "culprit_pattern": culprit_pattern,
        "absence_claimable": False,
        "verification_mode": "source_rederived",
        "declared_scope": safe_scope,
        "effective_policy": eff_policy,
        "policy_seal": policy_seal,
        "inventory_seal": inv_seal,
        "counts": counts,
        "candidate_denominator": candidate_denominator,
        "oracle_denominator": oracle_denominator,
        "minimality_denominator": minimality_denominator,
        "budget_denominator": budget_denominator,
        "candidate_records": candidate_records,
        "probe_records": probe_records,
        "culprit_records": culprit_records,
        "candidate_violations": candidate_violations,
        "oracle_violations": oracle_violations,
        "minimality_violations": minimality_violations,
        "budget_violations": budget_violations,
        "binding_violations": binding_violations,
        "contradictions": contradictions,
        "stale_records": stale_records,
        "out_of_inventory_items": out_of_inventory_items,
        "duplicate_items": duplicate_items,
        "ghost_records": ghost_records,
        "unknown_kinds": unknown_kinds,
        "inventory_weakening": inventory_weakening,
        "reasons": reasons,
        "secret_redactions": redactions,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "offline_records_only": True,
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Shared verdict-vs-shape cross-check (NO module-local weaker cross-check!)
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "diff_pins_total",
        "unchanged_pins_total",
        "candidates_tested",
        "candidates_untested",
        "candidates_unknown",
        "probes_total",
        "probes_pass",
        "probes_fail",
        "probes_unknown",
        "culprit_size",
        "minimality_necessary_proven",
        "minimality_redundant",
        "minimality_unprobed",
        "minimality_unknown",
        "budget_limit",
        "budget_probes_within",
        "budget_probes_remaining",
        "budget_over_limit",
        "wall_seconds_spent",
        "candidate_violations_count",
        "oracle_violations_count",
        "minimality_violations_count",
        "budget_violations_count",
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
        section="candidate_denominator",
        total_key="diff_pins_total",
        component_keys=("tested", "untested", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("untested", "unknown"),
    ),
    DenominatorSpec(
        section="oracle_denominator",
        total_key="probes_total",
        component_keys=("pass_count", "fail_count", "unknown_count"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unknown_count",),
    ),
    DenominatorSpec(
        section="minimality_denominator",
        total_key="culprit_size",
        component_keys=("necessary_proven", "redundant", "unprobed", "unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("redundant", "unprobed", "unknown"),
    ),
    DenominatorSpec(
        section="budget_denominator",
        total_key="budget_limit",
        component_keys=("probes_spent_within_budget", "probes_remaining"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=(),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("diff_pins_total", "candidate_denominator", "diff_pins_total"),
    ("candidates_tested", "candidate_denominator", "tested"),
    ("candidates_untested", "candidate_denominator", "untested"),
    ("candidates_unknown", "candidate_denominator", "unknown"),
    ("probes_total", "oracle_denominator", "probes_total"),
    ("probes_pass", "oracle_denominator", "pass_count"),
    ("probes_fail", "oracle_denominator", "fail_count"),
    ("probes_unknown", "oracle_denominator", "unknown_count"),
    ("culprit_size", "minimality_denominator", "culprit_size"),
    ("minimality_necessary_proven", "minimality_denominator", "necessary_proven"),
    ("minimality_redundant", "minimality_denominator", "redundant"),
    ("minimality_unprobed", "minimality_denominator", "unprobed"),
    ("minimality_unknown", "minimality_denominator", "unknown"),
    ("budget_limit", "budget_denominator", "budget_limit"),
    ("budget_probes_within", "budget_denominator", "probes_spent_within_budget"),
    ("budget_probes_remaining", "budget_denominator", "probes_remaining"),
    ("budget_over_limit", "budget_denominator", "budget_over_limit"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("diff_pins_total", "candidate_records"),
    ("probes_total", "probe_records"),
    ("candidate_violations_count", "candidate_violations"),
    ("oracle_violations_count", "oracle_violations"),
    ("minimality_violations_count", "minimality_violations"),
    ("budget_violations_count", "budget_violations"),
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
        raise DependencyCulpritBisectFailure("type_error", "report must be a mapping")
    if report.get("schema") != REPORT_SCHEMA:
        raise DependencyCulpritBisectFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise DependencyCulpritBisectFailure("verdict_contradiction", "report.absence_claimable must be False")
    rep_seal = _check_seal(report, "report_seal", compute_report_seal, "report")

    min_den = report.get("minimality_denominator")
    suff_ok = bool(isinstance(min_den, Mapping) and min_den.get("sufficient_proven") is True)
    orc_den = report.get("oracle_denominator")
    baseline_ok = bool(isinstance(orc_den, Mapping) and orc_den.get("baseline_verified") is True)
    try:
        check_verdict_shape(
            report,
            allowed_verdicts=ALLOWED_VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="bisect_phase",
            allowed_phases=ALLOWED_PHASES,
            allowed_complete_phases_by_verdict=COMPLETE_PHASES_BY_VERDICT,
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset({"diff_pins_total", "probes_total", "culprit_size"}),
            zero_required_counts_when_complete=frozenset(
                {
                    "candidates_untested",
                    "candidates_unknown",
                    "probes_unknown",
                    "minimality_redundant",
                    "minimality_unprobed",
                    "minimality_unknown",
                    "budget_over_limit",
                    "candidate_violations_count",
                    "oracle_violations_count",
                    "minimality_violations_count",
                    "budget_violations_count",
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
                    "candidate_violations",
                    "oracle_violations",
                    "minimality_violations",
                    "budget_violations",
                    "binding_violations",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "ghost_records",
                    "unknown_kinds",
                    "inventory_weakening",
                    "reasons",
                    "secret_redactions",
                }
            ),
            complete_predicates=(
                ("minimality_sufficient_proven", suff_ok),
                ("baseline_before_verified", baseline_ok),
            ),
        )
    except VerdictShapeViolation as exc:
        raise DependencyCulpritBisectFailure(exc.code, exc.reason) from exc

    if source is not None:
        if not isinstance(source, Mapping):
            raise DependencyCulpritBisectFailure("type_error", "source must be a mapping")
        rederived = evaluate_dependency_culprit_bisect(**source)
        if rederived["report_seal"] != rep_seal or rederived["verdict"] != report["verdict"]:
            raise DependencyCulpritBisectFailure(
                "source_rederivation_mismatch",
                "supplied report disagrees with source-rederived evaluation",
            )
        if rederived["counts"] != report["counts"]:
            raise DependencyCulpritBisectFailure(
                "source_rederivation_mismatch",
                "supplied counts disagree with source-rederived counts",
            )
        return {"verification_mode": "source_rederived", "report_seal": rep_seal, "verified": True}

    return {"verification_mode": "seal_only", "report_seal": rep_seal, "verified": True}


# ---------------------------------------------------------------------------
# KG Export & Wired Surface Projections
# ---------------------------------------------------------------------------


def export_dcb_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    mode = ver["verification_mode"]
    run_id = report["bisect_run_id"]
    subj = f"dcb:{run_id}"
    counts = report["counts"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "dcb:verdict", "object": report["verdict"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dcb:bisect_phase", "object": report["bisect_phase"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dcb:culprit_pattern", "object": report["culprit_pattern"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dcb:surface", "object": report["surface"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dcb:fleet_id", "object": report["fleet_id"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dcb:verification_mode", "object": mode, "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dcb:absence_claimable", "object": False, "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "dcb:report_seal", "object": ver["report_seal"], "absence_claimable": False, "verification_mode": mode},
    ]
    for ck in sorted(counts):
        triples.append(
            {
                "subject": subj,
                "predicate": f"dcb:count:{ck}",
                "object": counts[ck],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    for cr in report["culprit_records"]:
        csub = f"{subj}:culprit:{cr['package_id']}"
        triples.append(
            {
                "subject": csub,
                "predicate": "dcb:removal_status",
                "object": cr["removal_status"],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    return {
        "schema": KG_SCHEMA,
        "bisect_run_id": run_id,
        "surface": report["surface"],
        "verdict": report["verdict"],
        "verification_mode": mode,
        "absence_claimable": False,
        "report_seal": ver["report_seal"],
        "triple_count": len(triples),
        "triples": triples,
    }


def project_to_portal_hub(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "portal_hub",
        "bisect_run_id": report["bisect_run_id"],
        "verdict": report["verdict"],
        "bisect_phase": report["bisect_phase"],
        "culprit_pattern": report["culprit_pattern"],
        "verification_mode": ver["verification_mode"],
        "absence_claimable": False,
        "counts": dict(report["counts"]),
        "candidate_denominator": dict(report["candidate_denominator"]),
        "oracle_denominator": dict(report["oracle_denominator"]),
        "minimality_denominator": dict(report["minimality_denominator"]),
        "budget_denominator": dict(report["budget_denominator"]),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "report_seal": ver["report_seal"],
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    return {
        "surface": "model_gateway",
        "bisect_run_id": report["bisect_run_id"],
        "verdict": report["verdict"],
        "bisect_phase": report["bisect_phase"],
        "culprit_pattern": report["culprit_pattern"],
        "verification_mode": ver["verification_mode"],
        "absence_claimable": False,
        "diff_pins_total": c["diff_pins_total"],
        "candidates_tested": c["candidates_tested"],
        "candidates_untested": c["candidates_untested"],
        "probes_unknown": c["probes_unknown"],
        "culprit_size": c["culprit_size"],
        "allow_bisect_claim": (
            report["verdict"] == VERDICT_COMPLETE
            and report["minimality_denominator"]["sufficient_proven"] is True
            and c["minimality_necessary_proven"] == c["culprit_size"]
        ),
        "report_seal": ver["report_seal"],
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "policy_compile",
        "bisect_run_id": report["bisect_run_id"],
        "verdict": report["verdict"],
        "bisect_phase": report["bisect_phase"],
        "verification_mode": ver["verification_mode"],
        "absence_claimable": False,
        "policy_gate_pass": report["verdict"] == VERDICT_COMPLETE,
        "policy_seal": report["policy_seal"],
        "report_seal": ver["report_seal"],
        "blocking_reasons": list(report["reasons"]),
    }
