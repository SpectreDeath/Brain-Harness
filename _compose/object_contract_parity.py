"""PiRoam #3: Versioned object-contract parity evaluator across transports.

Pure-stdlib offline evaluator inspired by the *concept* of Chord-style
versioned object contracts with reference-counted handles, per-call principal
stamps, and identical semantics across in-memory, IPC, and websocket transports
(``piroam-mining-2026-12-28.md`` #3). Zero third-party dependencies, zero
external code/text copied, no Pi/Roam/Chord/Durable/Radius/Node stack adopted,
zero ``eval``/``exec``. Live multiplayer, IPC socket, websocket server, and
shell hook surfaces remain parked offline pending a separate bounds decision
and are de-scoped in CARD.

Key invariants:
- **Contract binding**: binds ``type_name``, ``schema_version`` (normalized
  semver), ``host_facet``, and canonical ``shape_digest`` (params/fields/methods).
  Same ``(type_name, schema_version)`` with different digest is named and
  blocked (never silent). Same ``type_name`` with different digest across
  versions claiming parity is named as contradiction. Caller on mismatched
  version is unknown/blocked, never coerced silently.
- **Version denominator**: ``versions_probed + versions_unprobed ==
  declared_total`` reconciled both directions. Parity claimed over one version
  while others are declared = partial/unknown, never whole-contract parity.
  Upgrade/downgrade direction is named; downgrade is never counted as parity.
  Boundary version at floor is accepted; below floor is unknown/blocked.
- **Field & method denominator**: ``matched + drifted (extra/missing/retyped)
  + unknown == declared_total`` both directions (declared-vs-present and
  present-vs-declared). Extra/missing/retyped fields are never defaulted
  favourable. Derived-state recomputation disagreement = partial.
- **Transport parity denominator**: same call matrix (``read``, ``write``,
  ``use``, ``denied``, ``missing``) reconciled across declared transports.
  Unprobed transport = unknown in denominator; parity never claimed from one
  transport. Per-transport verdicts must agree or disagreement is named partial.
- **Principal stamp & existence-hiding**: principal stamp required on every
  call; missing/garbage/forged principal blocked; stamp-vs-actor mismatch
  named and blocked. ``missing`` vs ``forbidden`` vs ``private`` outcomes must
  be indistinguishable in verdict/error_class/error_message/timing_bucket/counts
  on every transport (oracle leaks blocked).
- **Reference lifecycle**: ``opened == released + live_declared + leaked``
  reconciled overall, per transport, and per version. Leaks = partial;
  double-release and use-after-release = blocked.
- **Policy floors & unkeyed SHA-256 seals**: unknown keys block at every
  level; ``null`` policy resolves to bounded ``DEFAULT_POLICY``; strict types
  throughout. Seals (``ocppl:`` .. ``ocprep:``) are declared unkeyed
  tamper-evident checksums, NOT keyed cryptographic signatures.
- **Mechanism-level verdict-vs-shape cross-check**: every export and projection
  surface (KG triples, ``portal_hub``, ``model_gateway``, ``policy_compile``,
  and any unnamed caller) runs ``_compose.verdict_shape_guard.check_verdict_shape``
  before projecting so resealed verdict flips cannot export verbatim.
- **Record-level ``declared_label`` binding & closed-set polarity**: every
  ``declared_label`` at every level/depth is bound through
  ``record_binding_guard._check_declared_label_strict`` after canonicalizing
  encoded/obfuscated forms.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple. Unknown is never safe, absent, unrestricted, or
  complete.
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
    decode_obfuscated_variants,
    is_degenerate_text as _pg_is_degenerate_text,
)
from .record_binding_guard import (
    RecordBindingResult,
    _check_declared_label_strict,
    canonical_input_digest,
    guard_complete_verdict as _rbg_guard_complete,
)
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

POLICY_SCHEMA = "compose_core.ocp_policy/1"
INVENTORY_SCHEMA = "compose_core.ocp_inventory/1"
CONTRACT_SCHEMA = "compose_core.ocp_contract/1"
FIELD_OBS_SCHEMA = "compose_core.ocp_field_observation/1"
CALL_SCHEMA = "compose_core.ocp_call/1"
HANDLE_SCHEMA = "compose_core.ocp_handle/1"
TRANSPORT_OBS_SCHEMA = "compose_core.ocp_transport_observation/1"
REPORT_SCHEMA = "compose_core.ocp_report/1"
KG_SCHEMA = "compose_core.ocp_kg_triples/1"

POLICY_SEAL_PREFIX = "ocppl:"
INVENTORY_SEAL_PREFIX = "ocpinv:"
CONTRACT_SEAL_PREFIX = "ocpct:"
FIELD_OBS_SEAL_PREFIX = "ocpfd:"
CALL_SEAL_PREFIX = "ocpcl:"
HANDLE_SEAL_PREFIX = "ocphd:"
TRANSPORT_OBS_SEAL_PREFIX = "ocptr:"
REPORT_SEAL_PREFIX = "ocprep:"

WIRED_SURFACES: tuple[str, ...] = ("portal_hub", "model_gateway", "policy_compile")
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_multiplayer_transport",
    "live_ipc_socket",
    "live_websocket_server",
    "live_shell_hook",
)

CANONICAL_TRANSPORTS: frozenset[str] = frozenset({"in_memory", "ipc", "websocket"})
_TRANSPORT_ALIASES: dict[str, str] = {
    "in_memory": "in_memory",
    "inmemory": "in_memory",
    "mem": "in_memory",
    "memory": "in_memory",
    "local_mem": "in_memory",
    "ipc": "ipc",
    "local_ipc": "ipc",
    "unix_ipc": "ipc",
    "pipe": "ipc",
    "websocket": "websocket",
    "web_socket": "websocket",
    "ws": "websocket",
    "wss": "websocket",
}

CALL_OPERATIONS: frozenset[str] = frozenset({"read", "write", "use", "denied", "missing"})
REQUIRED_CALL_MATRIX_CELLS: frozenset[str] = frozenset({"read", "write", "use", "denied", "missing", "private"})
_OPERATION_ALIASES: dict[str, str] = {
    "read": "read",
    "get": "read",
    "write": "write",
    "set": "write",
    "use": "use",
    "invoke": "use",
    "call": "use",
    "denied": "denied",
    "deny": "denied",
    "forbidden": "denied",
    "missing": "missing",
    "absent": "missing",
}

TARGET_STATES: frozenset[str] = frozenset({"accessible", "missing", "forbidden", "private"})
HIDDEN_TARGET_STATES: frozenset[str] = frozenset({"missing", "forbidden", "private"})
UNIFORM_DENIED_ERROR_CLASS = "resource_unavailable"
UNIFORM_DENIED_ERROR_MSG = "target_unavailable"
UNIFORM_TIMING_BUCKET = "bucket_hidden_uniform"

HANDLE_STATES: frozenset[str] = frozenset({"released", "live_declared", "leaked", "double_released", "used_after_release"})

FIELD_MATCH_STATUSES: frozenset[str] = frozenset({"matched", "extra", "missing", "retyped", "unknown"})
_FIELD_MATCH_ALIASES: dict[str, str] = {
    "matched": "matched",
    "match": "matched",
    "equal": "matched",
    "extra": "extra",
    "missing": "missing",
    "retyped": "retyped",
    "type_mismatch": "retyped",
    "drifted": "retyped",
    "unknown": "unknown",
}

TRANSPORT_PROBE_STATUSES: frozenset[str] = frozenset({"probed", "unprobed", "unknown"})
TRANSPORT_VERDICTS: frozenset[str] = frozenset({"parity_ok", "partial", "blocked", "unknown"})

VERDICT_PARITY_COMPLETE = "contract_parity_complete_verified"
VERDICT_PARTIAL = "partial_contract_parity"
VERDICT_BLOCKED = "blocked_contract_violation"
VERDICT_UNKNOWN = "unknown_incomplete"
VERDICT_UNKNOWN_POLARITY = "unknown_polarity"

VERDICTS: frozenset[str] = frozenset(
    {
        VERDICT_PARITY_COMPLETE,
        VERDICT_PARTIAL,
        VERDICT_BLOCKED,
        VERDICT_UNKNOWN,
        VERDICT_UNKNOWN_POLARITY,
    }
)
COMPLETE_VERDICTS: frozenset[str] = frozenset({VERDICT_PARITY_COMPLETE})

AFFIRMED_FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "parity",
        "contract_parity",
        "contract_parity_complete",
        "contract_parity_complete_verified",
        "parity_ok",
        "parity_verified",
        "identical",
        "compatible",
        "clean",
        "complete",
        "verified",
        "matched",
        "reconciled",
        "safe",
        "approved",
    }
)

_OCP_LABEL_ALLOWED_TOKENS: tuple[str, ...] = (
    "parity",
    "contract",
    "contracts",
    "object",
    "objects",
    "version",
    "versions",
    "versioned",
    "schema",
    "field",
    "fields",
    "method",
    "methods",
    "param",
    "params",
    "transport",
    "transports",
    "memory",
    "ipc",
    "websocket",
    "handle",
    "handles",
    "lifecycle",
    "released",
    "live",
    "principal",
    "stamp",
    "stamped",
    "identical",
    "compatible",
    "matched",
    "matrix",
    "derived",
    "reconciled",
    "inventory",
    "fleet",
    "bounded",
    "clean",
    "complete",
    "verified",
    "safe",
    "approved",
    "call",
    "calls",
    "host",
    "facet",
    "digest",
    "surface",
)

_MAX_HARD_LIMIT = 1_000_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "require_valid_seals": True,
    "require_principal_stamp": True,
    "require_existence_hiding": True,
    "block_version_downgrade": True,
    "block_same_version_digest_change": True,
    "block_caller_version_mismatch": True,
    "block_handle_double_release": True,
    "block_use_after_release": True,
    "min_version_floor": "1.0.0",
    "allow_unknown_keys": False,
    "max_contracts": 128,
    "max_field_observations": 2048,
    "max_calls": 2048,
    "max_handles": 2048,
    "max_transports": 16,
    "max_bytes": 2_000_000,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "inventory_id",
        "declared_contract_version_count",
        "declared_contract_versions",
        "declared_field_count",
        "declared_field_names",
        "declared_method_count",
        "declared_method_names",
        "declared_transport_count",
        "declared_transports",
        "declared_handle_count",
        "declared_handle_ids",
        "declared_call_count",
        "declared_call_ids",
        "declared_scope",
        "fleet_id",
        "surface",
        "declared_label",
        "inventory_seal",
    }
)
ALLOWED_CONTRACT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "contract_id",
        "type_name",
        "schema_version",
        "previous_version",
        "host_facet",
        "params",
        "fields",
        "methods",
        "shape_digest",
        "derived_state_expected_digest",
        "derived_state_observed_digest",
        "declared_parity_target_id",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "contract_seal",
    }
)
ALLOWED_FIELD_OBS_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "obs_id",
        "contract_id",
        "transport",
        "member_kind",
        "member_name",
        "declared_type",
        "observed_type",
        "status",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "field_obs_seal",
    }
)
ALLOWED_CALL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "call_id",
        "contract_id",
        "transport",
        "operation",
        "caller_version",
        "actor_id",
        "principal_stamp",
        "principal_forged",
        "target_id",
        "target_state",
        "outcome",
        "error_class",
        "error_message",
        "timing_bucket",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "call_seal",
    }
)
ALLOWED_HANDLE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "handle_id",
        "contract_id",
        "contract_version",
        "transport",
        "state",
        "release_count",
        "used_after_release",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "handle_seal",
    }
)
ALLOWED_TRANSPORT_OBS_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "transport",
        "probe_status",
        "declared_verdict",
        "contract_version",
        "surface",
        "fleet_id",
        "recorded_at_utc",
        "declared_current",
        "declared_label",
        "transport_obs_seal",
    }
)
ALLOWED_REF_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "contract_versions",
        "field_names",
        "method_names",
        "transports",
        "handle_ids",
        "call_ids",
    }
)
ALLOWED_REPORT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "parity_run_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "node_id",
        "verdict",
        "parity_phase",
        "absence_claimable",
        "verification_mode",
        "unkeyed_seal_notice",
        "declared_label",
        "declared_label_redacted",
        "declared_scope",
        "effective_policy",
        "policy_seal",
        "inventory_seal",
        "counts",
        "version_denominator",
        "field_denominator",
        "transport_denominator",
        "call_matrix_denominator",
        "call_matrix_by_transport",
        "handle_denominator",
        "handles_by_transport",
        "handles_by_version",
        "version_directions",
        "per_transport_verdicts",
        "derived_state_disagreements",
        "existence_hiding_leaks",
        "principal_violations",
        "caller_version_mismatches",
        "same_version_digest_conflicts",
        "same_name_digest_conflicts",
        "contradictions",
        "stale_records",
        "out_of_inventory_items",
        "duplicate_items",
        "reasons",
        "secret_redactions",
        "wired_surfaces",
        "de_scoped_surfaces",
        "report_seal",
    }
)

PARITY_PHASES: frozenset[str] = frozenset({"reconciled", "partial", "blocked", "unknown"})

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]*$")
_DIGEST_RE = re.compile(r"^sha256:([0-9a-fA-F]{64})$", re.IGNORECASE)
_SEMVER_RE = re.compile(r"^[vV]?(\d+)\.(\d+)(?:\.(\d+))?$")
_ISO_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?Z$")
_BENIGN_SERVICE_ID_RE = re.compile(r"^svc-[a-z0-9]{1,24}(?:-[a-z0-9]{1,24})?$", re.IGNORECASE)
_HEDGE_TOKEN_RE = re.compile(
    r"(?:-ish\b|\bish\b|\bmostly\b|\beffectively\b|\balmost\b|\bnearly\b|\bpractically\b"
    r"|\bpartially\b|\bsemi\b|\bsort\s+of\b|\bkind\s+of\b|\broughly\b|\bapprox\w*\b"
    r"|\barguably\b|\bpresumably\b|\bostensibly\b|\bsupposedly\b|\ballegedly\b"
    r"|\bsoft\b|\bloosely\b|\bbroadly\b|\bgenerally\b|\btypically\b|\bessentially\b)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Failure type, canonical JSON, seals, strict typing
# ---------------------------------------------------------------------------


class ObjectContractParityFailure(ValueError):
    """Typed fail-closed error for PiRoam #3 object-contract parity evaluator."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"[{code}] {message}")


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compute_seal(prefix: str, payload: Mapping[str, Any], seal_key: str) -> str:
    body = {k: v for k, v in payload.items() if k != seal_key}
    return prefix + _sha256_hex(_canonical_json(body))


def compute_policy_seal(policy: Mapping[str, Any]) -> str:
    return _compute_seal(POLICY_SEAL_PREFIX, policy, "policy_seal")


def compute_inventory_seal(inventory: Mapping[str, Any]) -> str:
    return _compute_seal(INVENTORY_SEAL_PREFIX, inventory, "inventory_seal")


def compute_contract_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(CONTRACT_SEAL_PREFIX, rec, "contract_seal")


def compute_field_obs_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(FIELD_OBS_SEAL_PREFIX, rec, "field_obs_seal")


def compute_call_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(CALL_SEAL_PREFIX, rec, "call_seal")


def compute_handle_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(HANDLE_SEAL_PREFIX, rec, "handle_seal")


def compute_transport_obs_seal(rec: Mapping[str, Any]) -> str:
    return _compute_seal(TRANSPORT_OBS_SEAL_PREFIX, rec, "transport_obs_seal")


def compute_report_seal(report: Mapping[str, Any]) -> str:
    return _compute_seal(REPORT_SEAL_PREFIX, report, "report_seal")


def compute_contract_shape_digest(
    *,
    type_name: str,
    schema_version: str,
    host_facet: str,
    params: Mapping[str, str] | None = None,
    fields: Mapping[str, str] | None = None,
    methods: Mapping[str, str] | None = None,
) -> str:
    """Canonical SHA-256 digest of contract shape (order-insensitive)."""
    norm_ver, _ = _parse_semver(schema_version, "schema_version")
    body = {
        "type_name": type_name.strip(),
        "schema_version": norm_ver,
        "host_facet": host_facet.strip(),
        "params": dict(sorted((params or {}).items())),
        "fields": dict(sorted((fields or {}).items())),
        "methods": dict(sorted((methods or {}).items())),
    }
    return "sha256:" + _sha256_hex(_canonical_json(body))


def _require_strict_int(val: Any, field: str, *, min_val: int = 0, max_val: int = _MAX_HARD_LIMIT) -> int:
    if type(val) is not int:
        raise ObjectContractParityFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if val < min_val or val > max_val:
        raise ObjectContractParityFailure("out_of_bounds", f"{field}={val} outside [{min_val}, {max_val}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if type(val) is not bool:
        raise ObjectContractParityFailure("type_error", f"{field} must be strict bool")
    return val


def _require_strict_str(val: Any, field: str, *, allow_empty: bool = False) -> str:
    if type(val) is not str:
        raise ObjectContractParityFailure("type_error", f"{field} must be strict str")
    s = val.strip()
    if not allow_empty and not s:
        raise ObjectContractParityFailure("empty_field", f"{field} must be non-empty")
    return s


def _reject_float_nan_anywhere(obj: Any, path: str = "root") -> None:
    if type(obj) is float:
        if not math.isfinite(obj):
            raise ObjectContractParityFailure("out_of_bounds", f"Non-finite float at {path}")
        return
    if type(obj) is int and abs(obj) > 10**18:
        raise ObjectContractParityFailure("out_of_bounds", f"Huge integer at {path}")
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if type(k) is not str:
                raise ObjectContractParityFailure("type_error", f"Non-string key at {path}")
            _reject_float_nan_anywhere(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, item in enumerate(obj):
            _reject_float_nan_anywhere(item, f"{path}[{i}]")


def _parse_iso_utc(val: Any, field: str) -> datetime:
    s = _require_strict_str(val, field)
    m = _ISO_UTC_RE.match(s)
    if not m:
        raise ObjectContractParityFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC (YYYY-MM-DDTHH:MM:SSZ)")
    year, month, day, hour, minute, second = (int(m.group(i)) for i in range(1, 7))
    frac = m.group(7)
    micro = int(frac.ljust(6, "0")) if frac else 0
    try:
        return datetime(year, month, day, hour, minute, second, micro, tzinfo=timezone.utc)
    except ValueError as exc:
        raise ObjectContractParityFailure("invalid_timestamp", f"{field} invalid calendar datetime: {exc}") from exc


def _normalize_digest(val: Any, field: str, *, allow_null: bool = False) -> str | None:
    if val is None:
        if allow_null:
            return None
        raise ObjectContractParityFailure("missing_digest", f"{field} must be sha256:<64 hex>")
    s = _require_strict_str(val, field)
    m = _DIGEST_RE.match(s)
    if not m:
        raise ObjectContractParityFailure("invalid_digest", f"{field} must be sha256:<64 hex>")
    return "sha256:" + m.group(1).lower()


def _parse_semver(val: Any, field: str) -> tuple[str, tuple[int, int, int]]:
    s = _require_strict_str(val, field)
    m = _SEMVER_RE.match(s)
    if not m:
        raise ObjectContractParityFailure("invalid_version", f"{field} must be semver (e.g. 1.2.0 or v1.2)")
    major, minor = int(m.group(1)), int(m.group(2))
    patch = int(m.group(3)) if m.group(3) is not None else 0
    return f"{major}.{minor}.{patch}", (major, minor, patch)


def _norm_token(raw: str) -> str:
    s = raw.strip().lower()
    s = re.sub(r"[\s\-]+", "_", s)
    s = re.sub(r"_+", "_", s)
    return s.strip("_")


def _sanitize_text_field(
    val: Any,
    field: str,
    redactions: list[dict[str, str]],
) -> tuple[str | None, bool]:
    if val is None:
        return None, False
    if type(val) is not str:
        raise ObjectContractParityFailure("type_error", f"{field} must be str or null")
    s = val.strip()
    if not s:
        return None, False
    if _shared_scan_secret_shapes(s):
        redactions.append({"field": field, "reason": "secret_shape_redacted"})
        return REDACTED_IDENTIFIER_LABEL, True
    safe, redacted = _shared_redact_identifier_label(s)
    if redacted:
        redactions.append({"field": field, "reason": "identifier_shape_redacted"})
        return safe or REDACTED_IDENTIFIER_LABEL, True
    return s, False


def _validate_id(val: Any, field: str, redactions: list[dict[str, str]]) -> str:
    s = _require_strict_str(val, field)
    if _shared_scan_secret_shapes(s):
        redactions.append({"field": field, "reason": "secret_shape_in_id"})
        raise ObjectContractParityFailure("secret_in_identifier", f"Secret shape rejected in {field}")
    if contains_identifier_label(s) and not _BENIGN_SERVICE_ID_RE.match(s):
        redactions.append({"field": field, "reason": "identifier_shape_in_id"})
        raise ObjectContractParityFailure("identifier_leak", f"Identifier/PII shape rejected in {field}")
    if _pg_is_degenerate_text(s):
        raise ObjectContractParityFailure("degenerate_id", f"Degenerate placeholder rejected in {field}")
    if not _ID_RE.match(s):
        raise ObjectContractParityFailure("invalid_id", f"Invalid ID syntax in {field}")
    return s


def _check_seal(rec: Mapping[str, Any], seal_key: str, expected_fn, kind: str, idx: int) -> str:
    supplied = rec.get(seal_key)
    expected = expected_fn(rec)
    if supplied is None:
        raise ObjectContractParityFailure("missing_seal", f"{kind}[{idx}] missing {seal_key}")
    if type(supplied) is not str or supplied != expected:
        raise ObjectContractParityFailure("invalid_seal", f"{kind}[{idx}] {seal_key} mismatch")
    return expected


def _normalize_enum_closed(
    raw: Any,
    field: str,
    allowed: frozenset[str],
    aliases: Mapping[str, str] | None = None,
) -> tuple[str, bool]:
    if raw is None:
        return "unknown", True
    s = _require_strict_str(raw, field)
    d_parts, enc_det, unk_enc = decode_obfuscated_variants(s)
    if enc_det or unk_enc:
        return "unknown", True
    for cand in [s] + d_parts:
        if _HEDGE_TOKEN_RE.search(cand):
            return "unknown", True
    nt = _norm_token(s)
    if aliases and nt in aliases:
        canon = aliases[nt]
        return canon, canon == "unknown"
    if nt in allowed:
        return nt, nt == "unknown"
    return "unknown", True


def _check_label_polarity(raw_lbl: str) -> tuple[str, str]:
    strict_err = _check_declared_label_strict(
        raw_lbl,
        allow_slug_id=False,
        extra_allowed_tokens=_OCP_LABEL_ALLOWED_TOKENS,
    )
    if strict_err is None:
        return "clean", "closed_set_affirmed"
    sev, rsn = strict_err
    if sev == "block":
        return "contradict", rsn
    return "unknown", rsn


def _is_favourable_label(raw_lbl: str | None) -> bool:
    if raw_lbl is None:
        return False
    nt = _norm_token(raw_lbl)
    if nt in AFFIRMED_FAVOURABLE_LABELS:
        return True
    if any(
        tok in nt
        for tok in (
            "contract_parity_complete",
            "whole_contract_parity",
            "full_parity",
            "all_transports_parity",
            "uniform_parity",
            "parity_verified",
            "parity_ok",
        )
    ):
        if not any(neg in nt for neg in ("not_", "no_", "unverified", "partial", "incomplete", "blocked", "failed")):
            return True
    return False


def _audit_declared_labels_recursive(
    obj: Any,
    path: str,
    *,
    redactions: list[dict[str, str]],
    block_reasons: list[str],
    unknown_reasons: list[str],
) -> bool:
    polarity_unknown = False
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            sub_path = f"{path}.{k}"
            if k == "declared_label" and v is not None:
                safe_v, redacted = _sanitize_text_field(v, sub_path, redactions)
                if redacted:
                    block_reasons.append(f"identifier_or_secret_in_declared_label:{sub_path}")
                elif safe_v is not None:
                    pcls, prsn = _check_label_polarity(safe_v)
                    if pcls == "contradict":
                        block_reasons.append(f"{sub_path}:{prsn}")
                    elif pcls == "unknown":
                        polarity_unknown = True
                        unknown_reasons.append(f"{sub_path}:{prsn}")
            elif _audit_declared_labels_recursive(
                v,
                sub_path,
                redactions=redactions,
                block_reasons=block_reasons,
                unknown_reasons=unknown_reasons,
            ):
                polarity_unknown = True
    elif isinstance(obj, Sequence) and not isinstance(obj, (str, bytes)):
        for idx, item in enumerate(obj):
            if _audit_declared_labels_recursive(
                item,
                f"{path}[{idx}]",
                redactions=redactions,
                block_reasons=block_reasons,
                unknown_reasons=unknown_reasons,
            ):
                polarity_unknown = True
    return polarity_unknown


# ---------------------------------------------------------------------------
# Policy validation (floors enforced, null -> DEFAULT_POLICY)
# ---------------------------------------------------------------------------


def validate_policy(policy: Mapping[str, Any] | None) -> tuple[dict[str, Any], str]:
    if policy is None:
        eff = dict(DEFAULT_POLICY)
        return eff, compute_policy_seal(eff)
    if not isinstance(policy, Mapping):
        raise ObjectContractParityFailure("type_error", "policy must be mapping or null")
    _reject_float_nan_anywhere(policy, "policy")
    unk = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unk:
        raise ObjectContractParityFailure("unknown_key", f"Unknown policy key(s): {unk}")
    eff = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise ObjectContractParityFailure("schema_mismatch", f"policy.schema must be {POLICY_SCHEMA}")
        elif k in (
            "require_valid_seals",
            "require_principal_stamp",
            "require_existence_hiding",
            "block_version_downgrade",
            "block_same_version_digest_change",
            "block_caller_version_mismatch",
            "block_handle_double_release",
            "block_use_after_release",
        ):
            b = _require_strict_bool(v, f"policy.{k}")
            if not b:
                raise ObjectContractParityFailure("policy_floor_violation", f"policy.{k} cannot be weakened to False")
            eff[k] = b
        elif k == "allow_unknown_keys":
            b = _require_strict_bool(v, "policy.allow_unknown_keys")
            if b:
                raise ObjectContractParityFailure("policy_floor_violation", "policy.allow_unknown_keys cannot be True")
            eff[k] = b
        elif k == "min_version_floor":
            norm_f, tup_f = _parse_semver(v, "policy.min_version_floor")
            if tup_f < (1, 0, 0):
                raise ObjectContractParityFailure("policy_floor_violation", "policy.min_version_floor cannot be below 1.0.0")
            eff[k] = norm_f
        elif k.startswith("max_"):
            lim = _require_strict_int(v, f"policy.{k}", min_val=1, max_val=DEFAULT_POLICY[k])
            eff[k] = lim
    return eff, compute_policy_seal(eff)


# ---------------------------------------------------------------------------
# Record normalizers
# ---------------------------------------------------------------------------


def _normalize_str_map(raw: Any, field: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ObjectContractParityFailure("type_error", f"{field} must be mapping or null")
    out: dict[str, str] = {}
    for k, v in raw.items():
        ks = _require_strict_str(k, f"{field}.key")
        vs = _require_strict_str(v, f"{field}[{ks}]")
        out[ks] = vs
    return dict(sorted(out.items()))


def _normalize_contracts(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ObjectContractParityFailure("type_error", "contracts must be sequence or null")
    if len(raw_list) > max_items:
        raise ObjectContractParityFailure("out_of_bounds", f"contracts exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ObjectContractParityFailure("type_error", f"contracts[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CONTRACT_KEYS)
        if unk:
            raise ObjectContractParityFailure("unknown_key", f"Unknown key(s) in contracts[{idx}]: {unk}")
        if raw.get("schema") != CONTRACT_SCHEMA:
            raise ObjectContractParityFailure("schema_mismatch", f"contracts[{idx}].schema must be {CONTRACT_SCHEMA}")
        _check_seal(raw, "contract_seal", compute_contract_seal, "contracts", idx)
        cid = _validate_id(raw.get("contract_id"), f"contracts[{idx}].contract_id", redactions)
        tname = _validate_id(raw.get("type_name"), f"contracts[{idx}].type_name", redactions)
        sver, sver_t = _parse_semver(raw.get("schema_version"), f"contracts[{idx}].schema_version")
        pver_raw = raw.get("previous_version")
        pver, pver_t = _parse_semver(pver_raw, f"contracts[{idx}].previous_version") if pver_raw is not None else (None, None)
        hfacet = _validate_id(raw.get("host_facet"), f"contracts[{idx}].host_facet", redactions)
        params = _normalize_str_map(raw.get("params"), f"contracts[{idx}].params")
        fields = _normalize_str_map(raw.get("fields"), f"contracts[{idx}].fields")
        methods = _normalize_str_map(raw.get("methods"), f"contracts[{idx}].methods")
        supplied_dig = _normalize_digest(raw.get("shape_digest"), f"contracts[{idx}].shape_digest")
        computed_dig = compute_contract_shape_digest(
            type_name=tname,
            schema_version=sver,
            host_facet=hfacet,
            params=params,
            fields=fields,
            methods=methods,
        )
        d_exp = _normalize_digest(raw.get("derived_state_expected_digest"), f"contracts[{idx}].derived_state_expected_digest", allow_null=True)
        d_obs = _normalize_digest(raw.get("derived_state_observed_digest"), f"contracts[{idx}].derived_state_observed_digest", allow_null=True)
        ptarget = _validate_id(raw.get("declared_parity_target_id"), f"contracts[{idx}].declared_parity_target_id", redactions) if raw.get("declared_parity_target_id") is not None else None
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"contracts[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"contracts[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if cid.lower() in {k.lower() for k in out}:
            dups.append(f"contract:{cid}")
            continue
        out[cid] = {
            "contract_id": cid,
            "type_name": tname,
            "schema_version": sver,
            "schema_version_tuple": sver_t,
            "previous_version": pver,
            "previous_version_tuple": pver_t,
            "host_facet": hfacet,
            "params": params,
            "fields": fields,
            "methods": methods,
            "shape_digest": supplied_dig,
            "computed_shape_digest": computed_dig,
            "derived_state_expected_digest": d_exp,
            "derived_state_observed_digest": d_obs,
            "declared_parity_target_id": ptarget,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


def _normalize_field_obs(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ObjectContractParityFailure("type_error", "field_observations must be sequence or null")
    if len(raw_list) > max_items:
        raise ObjectContractParityFailure("out_of_bounds", f"field_observations exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ObjectContractParityFailure("type_error", f"field_observations[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_FIELD_OBS_KEYS)
        if unk:
            raise ObjectContractParityFailure("unknown_key", f"Unknown key(s) in field_observations[{idx}]: {unk}")
        if raw.get("schema") != FIELD_OBS_SCHEMA:
            raise ObjectContractParityFailure("schema_mismatch", f"field_observations[{idx}].schema must be {FIELD_OBS_SCHEMA}")
        _check_seal(raw, "field_obs_seal", compute_field_obs_seal, "field_observations", idx)
        oid = _validate_id(raw.get("obs_id"), f"field_observations[{idx}].obs_id", redactions)
        cid = _validate_id(raw.get("contract_id"), f"field_observations[{idx}].contract_id", redactions)
        tr, tr_unk = _normalize_enum_closed(raw.get("transport"), f"field_observations[{idx}].transport", CANONICAL_TRANSPORTS, _TRANSPORT_ALIASES)
        mk = _require_strict_str(raw.get("member_kind"), f"field_observations[{idx}].member_kind").lower()
        if mk not in ("field", "method"):
            raise ObjectContractParityFailure("invalid_enum", f"field_observations[{idx}].member_kind must be field|method")
        mname = _validate_id(raw.get("member_name"), f"field_observations[{idx}].member_name", redactions)
        dtype = _require_strict_str(raw.get("declared_type"), f"field_observations[{idx}].declared_type") if raw.get("declared_type") is not None else None
        otype = _require_strict_str(raw.get("observed_type"), f"field_observations[{idx}].observed_type") if raw.get("observed_type") is not None else None
        st, st_unk = _normalize_enum_closed(raw.get("status"), f"field_observations[{idx}].status", FIELD_MATCH_STATUSES, _FIELD_MATCH_ALIASES)
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"field_observations[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"field_observations[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if oid.lower() in {k.lower() for k in out}:
            dups.append(f"field_obs:{oid}")
            continue
        out[oid] = {
            "obs_id": oid,
            "contract_id": cid,
            "transport": tr,
            "transport_unknown": tr_unk,
            "member_kind": mk,
            "member_name": mname,
            "declared_type": dtype,
            "observed_type": otype,
            "status": st,
            "status_unknown": st_unk,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


def _normalize_calls(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ObjectContractParityFailure("type_error", "calls must be sequence or null")
    if len(raw_list) > max_items:
        raise ObjectContractParityFailure("out_of_bounds", f"calls exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ObjectContractParityFailure("type_error", f"calls[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_CALL_KEYS)
        if unk:
            raise ObjectContractParityFailure("unknown_key", f"Unknown key(s) in calls[{idx}]: {unk}")
        if raw.get("schema") != CALL_SCHEMA:
            raise ObjectContractParityFailure("schema_mismatch", f"calls[{idx}].schema must be {CALL_SCHEMA}")
        _check_seal(raw, "call_seal", compute_call_seal, "calls", idx)
        call_id = _validate_id(raw.get("call_id"), f"calls[{idx}].call_id", redactions)
        cid = _validate_id(raw.get("contract_id"), f"calls[{idx}].contract_id", redactions)
        tr, tr_unk = _normalize_enum_closed(raw.get("transport"), f"calls[{idx}].transport", CANONICAL_TRANSPORTS, _TRANSPORT_ALIASES)
        op, op_unk = _normalize_enum_closed(raw.get("operation"), f"calls[{idx}].operation", CALL_OPERATIONS, _OPERATION_ALIASES)
        cver, cver_t = _parse_semver(raw.get("caller_version"), f"calls[{idx}].caller_version")
        actor_raw = raw.get("actor_id")
        actor_id = _validate_id(actor_raw, f"calls[{idx}].actor_id", redactions) if actor_raw is not None else None
        stamp_raw = raw.get("principal_stamp")
        stamp_safe, stamp_redacted = _sanitize_text_field(stamp_raw, f"calls[{idx}].principal_stamp", redactions)
        p_forged = _require_strict_bool(raw.get("principal_forged"), f"calls[{idx}].principal_forged") if raw.get("principal_forged") is not None else False
        target_id = _validate_id(raw.get("target_id"), f"calls[{idx}].target_id", redactions)
        tstate, tstate_unk = _normalize_enum_closed(raw.get("target_state"), f"calls[{idx}].target_state", TARGET_STATES)
        outcome = _require_strict_str(raw.get("outcome"), f"calls[{idx}].outcome").lower()
        err_cls = _require_strict_str(raw.get("error_class"), f"calls[{idx}].error_class") if raw.get("error_class") is not None else None
        err_msg, em_redacted = _sanitize_text_field(raw.get("error_message"), f"calls[{idx}].error_message", redactions)
        tbucket = _require_strict_str(raw.get("timing_bucket"), f"calls[{idx}].timing_bucket") if raw.get("timing_bucket") is not None else UNIFORM_TIMING_BUCKET
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"calls[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"calls[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if call_id.lower() in {k.lower() for k in out}:
            dups.append(f"call:{call_id}")
            continue
        out[call_id] = {
            "call_id": call_id,
            "contract_id": cid,
            "transport": tr,
            "transport_unknown": tr_unk,
            "operation": op,
            "operation_unknown": op_unk,
            "caller_version": cver,
            "caller_version_tuple": cver_t,
            "actor_id": actor_id,
            "principal_stamp": stamp_safe,
            "principal_redacted": stamp_redacted,
            "principal_forged": p_forged,
            "target_id": target_id,
            "target_state": tstate,
            "target_state_unknown": tstate_unk,
            "outcome": outcome,
            "error_class": err_cls,
            "error_message": err_msg,
            "error_message_redacted": em_redacted,
            "timing_bucket": tbucket,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


def _normalize_handles(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ObjectContractParityFailure("type_error", "handles must be sequence or null")
    if len(raw_list) > max_items:
        raise ObjectContractParityFailure("out_of_bounds", f"handles exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ObjectContractParityFailure("type_error", f"handles[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_HANDLE_KEYS)
        if unk:
            raise ObjectContractParityFailure("unknown_key", f"Unknown key(s) in handles[{idx}]: {unk}")
        if raw.get("schema") != HANDLE_SCHEMA:
            raise ObjectContractParityFailure("schema_mismatch", f"handles[{idx}].schema must be {HANDLE_SCHEMA}")
        _check_seal(raw, "handle_seal", compute_handle_seal, "handles", idx)
        hid = _validate_id(raw.get("handle_id"), f"handles[{idx}].handle_id", redactions)
        cid = _validate_id(raw.get("contract_id"), f"handles[{idx}].contract_id", redactions)
        cver, _ = _parse_semver(raw.get("contract_version"), f"handles[{idx}].contract_version")
        tr, tr_unk = _normalize_enum_closed(raw.get("transport"), f"handles[{idx}].transport", CANONICAL_TRANSPORTS, _TRANSPORT_ALIASES)
        st, st_unk = _normalize_enum_closed(raw.get("state"), f"handles[{idx}].state", HANDLE_STATES)
        rel_cnt = _require_strict_int(raw.get("release_count"), f"handles[{idx}].release_count", min_val=0, max_val=1000)
        uar = _require_strict_bool(raw.get("used_after_release"), f"handles[{idx}].used_after_release") if raw.get("used_after_release") is not None else False
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"handles[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"handles[{idx}].declared_current") if raw.get("declared_current") is not None else True
        if hid.lower() in {k.lower() for k in out}:
            dups.append(f"handle:{hid}")
            continue
        out[hid] = {
            "handle_id": hid,
            "contract_id": cid,
            "contract_version": cver,
            "transport": tr,
            "transport_unknown": tr_unk,
            "state": st,
            "state_unknown": st_unk,
            "release_count": rel_cnt,
            "used_after_release": uar,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


def _normalize_transport_obs(
    raw_list: Sequence[Mapping[str, Any]] | None,
    *,
    max_items: int,
    redactions: list[dict[str, str]],
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    if raw_list is None:
        return {}, []
    if isinstance(raw_list, (str, bytes)) or not isinstance(raw_list, Sequence):
        raise ObjectContractParityFailure("type_error", "transport_observations must be sequence or null")
    if len(raw_list) > max_items:
        raise ObjectContractParityFailure("out_of_bounds", f"transport_observations exceeds limit={max_items}")
    out: dict[str, dict[str, Any]] = {}
    dups: list[str] = []
    for idx, raw in enumerate(raw_list):
        if not isinstance(raw, Mapping):
            raise ObjectContractParityFailure("type_error", f"transport_observations[{idx}] must be mapping")
        unk = sorted(set(raw.keys()) - ALLOWED_TRANSPORT_OBS_KEYS)
        if unk:
            raise ObjectContractParityFailure("unknown_key", f"Unknown key(s) in transport_observations[{idx}]: {unk}")
        if raw.get("schema") != TRANSPORT_OBS_SCHEMA:
            raise ObjectContractParityFailure("schema_mismatch", f"transport_observations[{idx}].schema must be {TRANSPORT_OBS_SCHEMA}")
        _check_seal(raw, "transport_obs_seal", compute_transport_obs_seal, "transport_observations", idx)
        tr, tr_unk = _normalize_enum_closed(raw.get("transport"), f"transport_observations[{idx}].transport", CANONICAL_TRANSPORTS, _TRANSPORT_ALIASES)
        pst, pst_unk = _normalize_enum_closed(raw.get("probe_status"), f"transport_observations[{idx}].probe_status", TRANSPORT_PROBE_STATUSES)
        dv, dv_unk = _normalize_enum_closed(raw.get("declared_verdict"), f"transport_observations[{idx}].declared_verdict", TRANSPORT_VERDICTS)
        cver, _ = _parse_semver(raw.get("contract_version"), f"transport_observations[{idx}].contract_version")
        surf = _require_strict_str(raw.get("surface"), f"transport_observations[{idx}].surface")
        fleet = _validate_id(raw.get("fleet_id"), f"transport_observations[{idx}].fleet_id", redactions) if raw.get("fleet_id") is not None else None
        rec_at = _parse_iso_utc(raw.get("recorded_at_utc"), f"transport_observations[{idx}].recorded_at_utc")
        decl_cur = _require_strict_bool(raw.get("declared_current"), f"transport_observations[{idx}].declared_current") if raw.get("declared_current") is not None else True
        raw_tr_safe, raw_tr_redacted = _sanitize_text_field(raw.get("transport"), f"transport_observations[{idx}].transport", redactions)
        key = tr if not tr_unk else (f"unknown:{_norm_token(raw_tr_safe)}" if raw_tr_safe and not raw_tr_redacted else f"unknown:redacted:{idx}")
        if key in out:
            dups.append(f"transport:{key}")
            continue
        out[key] = {
            "transport": tr,
            "raw_transport_key": key,
            "transport_unknown": tr_unk,
            "probe_status": pst,
            "probe_status_unknown": pst_unk,
            "declared_verdict": dv,
            "declared_verdict_unknown": dv_unk,
            "contract_version": cver,
            "surface": surf,
            "fleet_id": fleet,
            "recorded_at_utc": rec_at,
            "declared_current": decl_cur,
        }
    return out, sorted(set(dups))


# ---------------------------------------------------------------------------
# Inventory reconciliation
# ---------------------------------------------------------------------------


def _reconcile_inventory(
    *,
    inventory: Mapping[str, Any] | None,
    reference_inventory: Mapping[str, Any] | None,
    contracts: Mapping[str, Mapping[str, Any]],
    field_obs: Mapping[str, Mapping[str, Any]],
    calls: Mapping[str, Mapping[str, Any]],
    handles: Mapping[str, Mapping[str, Any]],
    transport_obs: Mapping[str, Mapping[str, Any]],
    declared_scope: str | None,
    redactions: list[dict[str, str]],
) -> tuple[str | None, list[str], list[str], list[str], list[str], dict[str, set[str]]]:
    unknown_r: list[str] = []
    block_r: list[str] = []
    out_of_inv: list[str] = []
    contradictions: list[str] = []
    declared_sets: dict[str, set[str]] = {
        "versions": set(),
        "fields": set(),
        "methods": set(),
        "transports": set(),
        "handles": set(),
        "calls": set(),
    }

    present_versions = {c["schema_version"] for c in contracts.values()}
    present_fields = {f for c in contracts.values() for f in c["fields"]}
    present_methods = {m for c in contracts.values() for m in c["methods"]}
    present_transports = set(transport_obs.keys())
    present_handles = set(handles.keys())
    present_calls = set(calls.keys())

    if inventory is None:
        unknown_r.append("absent_inventory")
        if isinstance(declared_scope, str) and is_fleet_whole_scope(declared_scope) and not present_transports:
            unknown_r.append("whole_scope_label_with_zero_denominator")
        return None, unknown_r, block_r, out_of_inv, contradictions, declared_sets

    if not isinstance(inventory, Mapping):
        raise ObjectContractParityFailure("type_error", "inventory must be mapping or null")
    unk_keys = sorted(set(inventory.keys()) - ALLOWED_INVENTORY_KEYS)
    if unk_keys:
        raise ObjectContractParityFailure("unknown_key", f"Unknown inventory key(s): {unk_keys}")
    if inventory.get("schema") != INVENTORY_SCHEMA:
        raise ObjectContractParityFailure("schema_mismatch", f"inventory.schema must be {INVENTORY_SCHEMA}")
    inv_seal = _check_seal(inventory, "inventory_seal", compute_inventory_seal, "inventory", 0)

    count_checks = (
        ("declared_contract_version_count", len(present_versions), True),
        ("declared_field_count", len(present_fields), False),
        ("declared_method_count", len(present_methods), False),
        ("declared_transport_count", len(present_transports), True),
        ("declared_handle_count", len(present_handles), False),
        ("declared_call_count", len(present_calls), False),
    )
    for field, actual, zero_unknown in count_checks:
        val = inventory.get(field)
        if val is None:
            unknown_r.append(f"absent_{field}")
            continue
        decl = _require_strict_int(val, f"inventory.{field}", min_val=0)
        if decl == 0 and zero_unknown:
            unknown_r.append(f"zero_denominator_{field}")
        if decl != actual:
            contradictions.append(f"inventory_count_mismatch:{field}:declared={decl}:present={actual}")
            if decl > actual:
                unknown_r.append(f"incomplete_{field}")
            else:
                block_r.append(f"excess_undeclared_{field}")

    # Parse declared sets (with meaning-preserving normalization for versions & transports)
    def _parse_ver_set(raw: Any, field: str) -> set[str] | None:
        if raw is None:
            unknown_r.append(f"absent_{field}")
            return None
        if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
            raise ObjectContractParityFailure("type_error", f"inventory.{field} must be sequence or null")
        return {_parse_semver(x, f"inventory.{field}[{i}]")[0] for i, x in enumerate(raw)}

    def _parse_tr_set(raw: Any, field: str) -> set[str] | None:
        if raw is None:
            unknown_r.append(f"absent_{field}")
            return None
        if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
            raise ObjectContractParityFailure("type_error", f"inventory.{field} must be sequence or null")
        out_s: set[str] = set()
        for i, x in enumerate(raw):
            tr, unk = _normalize_enum_closed(x, f"inventory.{field}[{i}]", CANONICAL_TRANSPORTS, _TRANSPORT_ALIASES)
            if unk:
                raw_safe, raw_red = _sanitize_text_field(x, f"inventory.{field}[{i}]", redactions)
                ukey = f"unknown:{_norm_token(raw_safe)}" if raw_safe and not raw_red else f"unknown:redacted:{i}"
                unknown_r.append(f"unknown_declared_transport:{field}:{ukey}")
                out_s.add(ukey)
            else:
                out_s.add(tr)
        return out_s

    def _parse_id_set(raw: Any, field: str) -> set[str] | None:
        if raw is None:
            unknown_r.append(f"absent_{field}")
            return None
        if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
            raise ObjectContractParityFailure("type_error", f"inventory.{field} must be sequence or null")
        return {_validate_id(x, f"inventory.{field}[{i}]", redactions) for i, x in enumerate(raw)}

    dv = _parse_ver_set(inventory.get("declared_contract_versions"), "declared_contract_versions")
    df = _parse_id_set(inventory.get("declared_field_names"), "declared_field_names")
    dm = _parse_id_set(inventory.get("declared_method_names"), "declared_method_names")
    dt = _parse_tr_set(inventory.get("declared_transports"), "declared_transports")
    dh = _parse_id_set(inventory.get("declared_handle_ids"), "declared_handle_ids")
    dc = _parse_id_set(inventory.get("declared_call_ids"), "declared_call_ids")

    for key, dset, pset in (
        ("versions", dv, present_versions),
        ("fields", df, present_fields),
        ("methods", dm, present_methods),
        ("transports", dt, present_transports),
        ("handles", dh, present_handles),
        ("calls", dc, present_calls),
    ):
        if dset is None:
            continue
        declared_sets[key] = dset
        missing_ids = sorted(dset - pset)
        extra_ids = sorted(pset - dset)
        if missing_ids:
            unknown_r.append(f"missing_inventory_items:{key}:{len(missing_ids)}")
        if extra_ids:
            for eid in extra_ids:
                out_of_inv.append(f"{key}:{eid}")
            block_r.append(f"out_of_inventory_items:{key}:{len(extra_ids)}")

    # Reference inventory detects inventory-weakening (shrinking denominator)
    if reference_inventory is not None:
        if not isinstance(reference_inventory, Mapping):
            raise ObjectContractParityFailure("type_error", "reference_inventory must be mapping or null")
        unk_ref = sorted(set(reference_inventory.keys()) - ALLOWED_REF_INVENTORY_KEYS)
        if unk_ref:
            raise ObjectContractParityFailure("unknown_key", f"Unknown reference_inventory key(s): {unk_ref}")
        for rfield, actual_set, is_ver, is_tr in (
            ("contract_versions", present_versions, True, False),
            ("field_names", present_fields, False, False),
            ("method_names", present_methods, False, False),
            ("transports", present_transports, False, True),
            ("handle_ids", present_handles, False, False),
            ("call_ids", present_calls, False, False),
        ):
            rvals = reference_inventory.get(rfield)
            if rvals is None:
                continue
            if isinstance(rvals, (str, bytes)) or not isinstance(rvals, Sequence):
                raise ObjectContractParityFailure("type_error", f"reference_inventory.{rfield} must be sequence")
            if is_ver:
                ref_set = {_parse_semver(x, f"reference_inventory.{rfield}")[0] for x in rvals}
            elif is_tr:
                ref_set = {_normalize_enum_closed(x, f"reference_inventory.{rfield}", CANONICAL_TRANSPORTS, _TRANSPORT_ALIASES)[0] for x in rvals}
            else:
                ref_set = {str(x).strip() for x in rvals}
            dropped = sorted(ref_set - actual_set)
            if dropped:
                block_r.append(f"inventory_weakened_refused:{rfield}:dropped={len(dropped)}")

    eff_scope = declared_scope or inventory.get("declared_scope")
    if isinstance(eff_scope, str) and is_fleet_whole_scope(eff_scope):
        if not present_versions or not present_transports:
            unknown_r.append("whole_scope_label_with_zero_denominator")
        if reference_inventory is not None:
            for rfield, actual_set, is_ver, is_tr in (
                ("contract_versions", present_versions, True, False),
                ("field_names", present_fields, False, False),
                ("method_names", present_methods, False, False),
                ("transports", present_transports, False, True),
            ):
                rvals = reference_inventory.get(rfield)
                if not rvals:
                    continue
                if is_ver:
                    ref_set = {_parse_semver(x, f"reference_inventory.{rfield}")[0] for x in rvals}
                elif is_tr:
                    ref_set = {_normalize_enum_closed(x, f"reference_inventory.{rfield}", CANONICAL_TRANSPORTS, _TRANSPORT_ALIASES)[0] for x in rvals}
                else:
                    ref_set = {str(x).strip() for x in rvals}
                if ref_set > actual_set:
                    block_r.append("subset_presented_as_whole_scope_refused")
                    break

    return inv_seal, unknown_r, block_r, sorted(out_of_inv), contradictions, declared_sets


# ---------------------------------------------------------------------------
# Main evaluator
# ---------------------------------------------------------------------------


def evaluate_object_contract_parity(
    *,
    parity_run_id: str,
    surface: str = "generic_fixture",
    node_id: str = "ocp-default",
    fleet_id: str | None = None,
    inventory: Mapping[str, Any] | None = None,
    reference_inventory: Mapping[str, Any] | None = None,
    contracts: Sequence[Mapping[str, Any]] | None = None,
    field_observations: Sequence[Mapping[str, Any]] | None = None,
    calls: Sequence[Mapping[str, Any]] | None = None,
    handles: Sequence[Mapping[str, Any]] | None = None,
    transport_observations: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate offline versioned object-contract parity across transports."""
    redactions: list[dict[str, str]] = []
    run_id = _validate_id(parity_run_id, "parity_run_id", redactions)
    surf = _require_strict_str(surface, "surface")
    if surf not in VALID_SURFACES:
        raise ObjectContractParityFailure("invalid_surface", f"Unknown surface: {surf}")
    nid_root = _validate_id(node_id, "node_id", redactions)
    eff_fleet = _validate_id(fleet_id, "fleet_id", redactions) if fleet_id is not None else None
    as_of_dt = _parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else datetime(2026, 12, 30, 0, 0, 0, tzinfo=timezone.utc)
    as_of_str = as_of_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    eff_policy, policy_seal = validate_policy(policy)
    _, floor_tuple = _parse_semver(eff_policy["min_version_floor"], "policy.min_version_floor")
    safe_lbl, lbl_redacted = _sanitize_text_field(declared_label, "declared_label", redactions)
    safe_scope, _ = _sanitize_text_field(declared_scope, "declared_scope", redactions)

    for name, obj in (
        ("inventory", inventory),
        ("reference_inventory", reference_inventory),
        ("contracts", contracts),
        ("field_observations", field_observations),
        ("calls", calls),
        ("handles", handles),
        ("transport_observations", transport_observations),
    ):
        _reject_float_nan_anywhere(obj, name)

    norm_contracts, dup_ct = _normalize_contracts(contracts, max_items=eff_policy["max_contracts"], redactions=redactions)
    norm_fobs, dup_fo = _normalize_field_obs(field_observations, max_items=eff_policy["max_field_observations"], redactions=redactions)
    norm_calls, dup_ca = _normalize_calls(calls, max_items=eff_policy["max_calls"], redactions=redactions)
    norm_handles, dup_hd = _normalize_handles(handles, max_items=eff_policy["max_handles"], redactions=redactions)
    norm_trans, dup_tr = _normalize_transport_obs(transport_observations, max_items=eff_policy["max_transports"], redactions=redactions)
    duplicate_items = sorted(set(dup_ct + dup_fo + dup_ca + dup_hd + dup_tr))

    inv_seal, inv_unk, inv_blk, out_of_inv, contradictions, decl_sets = _reconcile_inventory(
        inventory=inventory,
        reference_inventory=reference_inventory,
        contracts=norm_contracts,
        field_obs=norm_fobs,
        calls=norm_calls,
        handles=norm_handles,
        transport_obs=norm_trans,
        declared_scope=safe_scope,
        redactions=redactions,
    )

    block_reasons: list[str] = list(inv_blk)
    unknown_reasons: list[str] = list(inv_unk)
    partial_reasons: list[str] = []
    stale_records: list[str] = []
    version_directions: list[dict[str, str]] = []
    derived_state_disagreements: list[str] = []
    existence_hiding_leaks: list[str] = []
    principal_violations: list[str] = []
    caller_version_mismatches: list[str] = []
    same_version_digest_conflicts: list[str] = []
    same_name_digest_conflicts: list[str] = []
    polarity_unknown = False

    if not norm_contracts:
        unknown_reasons.append("empty_contracts")
    if not norm_trans:
        unknown_reasons.append("empty_transport_observations")
    if duplicate_items:
        unknown_reasons.append(f"duplicate_items:{len(duplicate_items)}")
    if lbl_redacted:
        block_reasons.append("identifier_or_secret_in_declared_label")

    # Record-level declared_label binding at EVERY level and depth!
    for col_name, col_obj in (
        ("inventory", inventory),
        ("contracts", contracts),
        ("field_observations", field_observations),
        ("calls", calls),
        ("handles", handles),
        ("transport_observations", transport_observations),
    ):
        if _audit_declared_labels_recursive(
            col_obj,
            col_name,
            redactions=redactions,
            block_reasons=block_reasons,
            unknown_reasons=unknown_reasons,
        ):
            polarity_unknown = True

    label_is_fav = _is_favourable_label(safe_lbl)
    if safe_lbl is not None and not lbl_redacted:
        pcls, prsn = _check_label_polarity(safe_lbl)
        if pcls == "unknown":
            polarity_unknown = True
            unknown_reasons.append(prsn)
        elif pcls == "contradict":
            block_reasons.append(prsn)

    # 1) Contract binding: digest verification, same-version/same-name conflicts,
    #    upgrade/downgrade directions, floor check, derived-state recomputation.
    by_name_ver: dict[tuple[str, str], set[str]] = {}
    by_name: dict[str, set[str]] = {}
    latest_ver_by_type: dict[str, tuple[int, int, int]] = {}
    for cid, crec in sorted(norm_contracts.items()):
        if crec["shape_digest"] != crec["computed_shape_digest"]:
            contradictions.append(f"contract_shape_digest_mismatch:{cid}")
        if crec["schema_version_tuple"] < floor_tuple:
            block_reasons.append(f"version_below_floor:{cid}:{crec['schema_version']}")
        key_nv = (crec["type_name"].lower(), crec["schema_version"])
        by_name_ver.setdefault(key_nv, set()).add(crec["shape_digest"])
        by_name.setdefault(crec["type_name"].lower(), set()).add(crec["shape_digest"])
        prev_max = latest_ver_by_type.get(crec["type_name"].lower())
        if prev_max is None or crec["schema_version_tuple"] > prev_max:
            latest_ver_by_type[crec["type_name"].lower()] = crec["schema_version_tuple"]

        if crec["previous_version_tuple"] is not None:
            if crec["schema_version_tuple"] < crec["previous_version_tuple"]:
                direction = "downgrade"
                block_reasons.append(f"contract_version_downgrade_refused:{cid}")
            elif crec["schema_version_tuple"] > crec["previous_version_tuple"]:
                direction = "upgrade"
            else:
                direction = "same"
            version_directions.append(
                {
                    "contract_id": cid,
                    "from_version": crec["previous_version"],
                    "to_version": crec["schema_version"],
                    "direction": direction,
                }
            )
        if crec["derived_state_expected_digest"] is not None and crec["derived_state_observed_digest"] is not None:
            if crec["derived_state_expected_digest"] != crec["derived_state_observed_digest"]:
                derived_state_disagreements.append(cid)
                partial_reasons.append(f"derived_state_recomputation_disagreement:{cid}")
        if crec["declared_current"] and crec["recorded_at_utc"] > as_of_dt:
            block_reasons.append(f"future_dated_contract:{cid}")

    for (tname, sver), digs in sorted(by_name_ver.items()):
        if len(digs) > 1:
            same_version_digest_conflicts.append(f"{tname}@{sver}")
            block_reasons.append(f"same_version_different_digest_refused:{tname}@{sver}")

    for cid, crec in sorted(norm_contracts.items()):
        if crec["declared_parity_target_id"] is not None:
            tgt = norm_contracts.get(crec["declared_parity_target_id"])
            if tgt is None:
                unknown_reasons.append(f"unknown_parity_target:{cid}")
            elif tgt["type_name"].lower() == crec["type_name"].lower() and tgt["shape_digest"] != crec["shape_digest"]:
                same_name_digest_conflicts.append(f"{cid}<>{tgt['contract_id']}")
                contradictions.append(f"same_name_different_digest_contradiction:{cid}")
        # Stale version presented as current
        max_vt = latest_ver_by_type.get(crec["type_name"].lower())
        if crec["declared_current"] and max_vt is not None and crec["schema_version_tuple"] < max_vt:
            stale_records.append(f"contract:{cid}@{crec['schema_version']}")
            block_reasons.append(f"stale_version_presented_current:{cid}")

    # 2) Version denominator (declared versions vs probed versions)
    declared_vers = decl_sets["versions"] or {c["schema_version"] for c in norm_contracts.values()}
    probed_vers = {t["contract_version"] for t in norm_trans.values() if t["probe_status"] == "probed" and not t["transport_unknown"]}
    ver_probed_in_decl = sorted(declared_vers & probed_vers)
    ver_unprobed = sorted(declared_vers - probed_vers)
    ver_total = len(declared_vers)
    if ver_unprobed:
        if len(ver_probed_in_decl) >= 1:
            partial_reasons.append(f"version_subset_parity_refused:unprobed={len(ver_unprobed)}")
        else:
            unknown_reasons.append(f"unprobed_contract_versions:{len(ver_unprobed)}")
    version_denom = {
        "total": ver_total,
        "probed": len(ver_probed_in_decl),
        "unprobed_unknown": len(ver_unprobed),
        "reconciled": (len(ver_probed_in_decl) + len(ver_unprobed)) == ver_total,
    }

    # 3) Field & method denominator (bidirectional: declared vs present)
    declared_members: dict[tuple[str, str], str] = {}
    for c in norm_contracts.values():
        for fn, ft in c["fields"].items():
            declared_members[("field", fn)] = ft
        for mn, mt in c["methods"].items():
            declared_members[("method", mn)] = mt
    fd_matched = 0
    fd_drifted = 0
    fd_unknown = 0
    seen_members: set[tuple[str, str]] = set()
    for oid, fob in sorted(norm_fobs.items()):
        if fob["contract_id"] not in norm_contracts:
            unknown_reasons.append(f"field_obs_unknown_contract:{oid}")
            fd_unknown += 1
            continue
        if fob["transport_unknown"]:
            unknown_reasons.append(f"field_obs_unknown_transport:{oid}")
            fd_unknown += 1
            continue
        mkey = (fob["member_kind"], fob["member_name"])
        seen_members.add(mkey)
        expected_t = declared_members.get(mkey)
        if fob["status_unknown"] or fob["status"] == "unknown":
            fd_unknown += 1
            unknown_reasons.append(f"unknown_field_status:{oid}")
        elif expected_t is None:
            fd_drifted += 1
            partial_reasons.append(f"extra_undeclared_member:{fob['member_kind']}:{fob['member_name']}")
        elif fob["status"] in ("extra", "missing", "retyped"):
            fd_drifted += 1
            partial_reasons.append(f"drifted_member:{fob['status']}:{fob['member_name']}")
        elif fob["observed_type"] is not None and fob["observed_type"] != expected_t:
            fd_drifted += 1
            partial_reasons.append(f"retyped_member_shape_mismatch:{fob['member_name']}")
        elif fob["declared_type"] is not None and fob["declared_type"] != expected_t:
            fd_drifted += 1
            contradictions.append(f"declared_type_mismatch_contract:{fob['member_name']}")
        else:
            fd_matched += 1
    # Members declared in contracts with NO observation count as unknown in denominator!
    missing_obs_members = set(declared_members.keys()) - seen_members
    fd_unknown += len(missing_obs_members)
    if missing_obs_members:
        unknown_reasons.append(f"unobserved_contract_members:{len(missing_obs_members)}")
    fd_total = fd_matched + fd_drifted + fd_unknown
    field_denom = {
        "total": fd_total,
        "matched": fd_matched,
        "drifted": fd_drifted,
        "unknown": fd_unknown,
        "reconciled": (fd_matched + fd_drifted + fd_unknown) == fd_total,
    }

    # 4) Calls & call-matrix cells (caller version mismatch, principal stamp, existence-hiding oracle)
    #    Evaluated BEFORE transport_denominator so per-transport probed is derived from reconciled call-matrix cells.
    hidden_shapes_by_transport: dict[str, dict[str, set[tuple[Any, ...]]]] = {}
    cells_by_transport: dict[str, set[str]] = {}
    for call_id, crec in sorted(norm_calls.items()):
        if crec["transport_unknown"] or crec["operation_unknown"] or crec["target_state_unknown"]:
            unknown_reasons.append(f"unknown_call_field:{call_id}")
            continue
        ct = norm_contracts.get(crec["contract_id"])
        if ct is None:
            unknown_reasons.append(f"call_unknown_contract:{call_id}")
        else:
            if crec["caller_version_tuple"] != ct["schema_version_tuple"]:
                caller_version_mismatches.append(f"{call_id}:{crec['caller_version']}!={ct['schema_version']}")
                block_reasons.append(f"caller_version_mismatch_refused:{call_id}")
            if crec["caller_version_tuple"] < floor_tuple:
                block_reasons.append(f"caller_version_below_floor:{call_id}")
            # Record reconciled call-matrix cell only when bound to a declared contract
            ts = crec["target_state"]
            op = crec["operation"]
            cell: str | None = None
            if ts == "private":
                cell = "private"
            elif ts == "missing" or op == "missing":
                cell = "missing"
            elif ts == "forbidden" or op == "denied":
                cell = "denied"
            elif op in ("read", "write", "use") and ts == "accessible":
                cell = op
            if cell is not None:
                cells_by_transport.setdefault(crec["transport"], set()).add(cell)
        # Principal stamp checks
        if crec["principal_redacted"]:
            principal_violations.append(f"redacted_principal_stamp:{call_id}")
            block_reasons.append(f"missing_or_forged_principal_stamp_refused:{call_id}")
        elif crec["principal_forged"]:
            principal_violations.append(f"forged_principal_stamp:{call_id}")
            block_reasons.append(f"missing_or_forged_principal_stamp_refused:{call_id}")
        elif crec["principal_stamp"] is None or _pg_is_degenerate_text(crec["principal_stamp"]):
            principal_violations.append(f"missing_or_garbage_principal_stamp:{call_id}")
            block_reasons.append(f"missing_or_forged_principal_stamp_refused:{call_id}")
        elif crec["actor_id"] is None:
            principal_violations.append(f"missing_actor_id:{call_id}")
            block_reasons.append(f"missing_or_forged_principal_stamp_refused:{call_id}")
        elif crec["principal_stamp"].lower() != crec["actor_id"].lower():
            principal_violations.append(f"principal_stamp_actor_mismatch:{call_id}")
            block_reasons.append(f"principal_stamp_actor_mismatch:{call_id}")

        # Existence-hiding check across missing / forbidden / private
        if crec["target_state"] in HIDDEN_TARGET_STATES:
            sig = (crec["outcome"], crec["error_class"], crec["error_message"], crec["timing_bucket"])
            hidden_shapes_by_transport.setdefault(crec["transport"], {}).setdefault(crec["target_state"], set()).add(sig)
            if (
                crec["error_class"] != UNIFORM_DENIED_ERROR_CLASS
                or crec["error_message"] != UNIFORM_DENIED_ERROR_MSG
                or crec["timing_bucket"] != UNIFORM_TIMING_BUCKET
            ):
                existence_hiding_leaks.append(f"non_uniform_hidden_response:{crec['transport']}:{call_id}")
                block_reasons.append(f"existence_hiding_oracle_leak:{call_id}")

    all_hidden_sigs: set[tuple[Any, ...]] = set()
    for tr_name, state_map in sorted(hidden_shapes_by_transport.items()):
        tr_sigs = set()
        for sigs in state_map.values():
            tr_sigs.update(sigs)
        all_hidden_sigs.update(tr_sigs)
        if len(tr_sigs) > 1:
            existence_hiding_leaks.append(f"within_transport_oracle_leak:{tr_name}")
            block_reasons.append(f"existence_hiding_oracle_leak:{tr_name}")
    if len(all_hidden_sigs) > 1:
        existence_hiding_leaks.append("cross_transport_oracle_leak")
        block_reasons.append("existence_hiding_oracle_leak:cross_transport")

    # 5) Transport parity denominator & call-matrix denominator
    #    Unknown transport observations are NEVER dropped and NEVER shrink the denominator.
    #    Per-transport ``probed`` is DERIVED from reconciled call-matrix cells.
    unknown_transport_obs_keys = {k for k, t in norm_trans.items() if t["transport_unknown"]}
    declared_trans = (decl_sets["transports"] | unknown_transport_obs_keys) if decl_sets["transports"] else set(norm_trans.keys())
    if not norm_calls:
        unknown_reasons.append("empty_call_matrix")

    call_matrix_by_transport: dict[str, dict[str, Any]] = {}
    cm_total = 0
    cm_present = 0
    cm_missing = 0
    known_declared_trans = sorted(t for t in declared_trans if t in CANONICAL_TRANSPORTS)
    observed_cell_sets_by_known_tr: dict[str, frozenset[str]] = {
        t: frozenset(REQUIRED_CALL_MATRIX_CELLS & cells_by_transport.get(t, set()))
        for t in known_declared_trans
    }
    distinct_cell_sets = set(observed_cell_sets_by_known_tr.values())
    has_asymmetric_matrix = len(distinct_cell_sets) > 1 and any(bool(s) for s in distinct_cell_sets)

    tr_probed = 0
    tr_unprobed = 0
    per_transport_verdicts: dict[str, str] = {}
    for tr_name in sorted(declared_trans):
        present_cells = sorted(REQUIRED_CALL_MATRIX_CELLS & cells_by_transport.get(tr_name, set()))
        missing_cells = sorted(REQUIRED_CALL_MATRIX_CELLS - set(present_cells))
        tr_cm_total = len(REQUIRED_CALL_MATRIX_CELLS)
        cm_total += tr_cm_total
        cm_present += len(present_cells)
        cm_missing += len(missing_cells)
        call_matrix_by_transport[tr_name] = {
            "declared": tr_cm_total,
            "present": len(present_cells),
            "missing_or_unknown": len(missing_cells),
            "missing_cells": missing_cells,
            "reconciled": (len(present_cells) + len(missing_cells)) == tr_cm_total,
        }

        trec = norm_trans.get(tr_name)
        if tr_name in unknown_transport_obs_keys or tr_name not in CANONICAL_TRANSPORTS:
            tr_unprobed += 1
            per_transport_verdicts[tr_name] = "unknown"
            unknown_reasons.append(f"unknown_transport_observation:{tr_name}")
            if trec is not None:
                if trec["surface"] != surf:
                    block_reasons.append(f"cross_surface_transport_replay_refused:{tr_name}")
                if eff_fleet is not None and trec["fleet_id"] is not None and trec["fleet_id"] != eff_fleet:
                    block_reasons.append(f"cross_fleet_transport_replay_refused:{tr_name}")
                if trec["declared_current"] and trec["recorded_at_utc"] > as_of_dt:
                    block_reasons.append(f"future_dated_transport:{tr_name}")
            continue
        if trec is None:
            tr_unprobed += 1
            per_transport_verdicts[tr_name] = "unknown"
            unknown_reasons.append(f"missing_transport_probe:{tr_name}")
            continue
        if trec["surface"] != surf:
            block_reasons.append(f"cross_surface_transport_replay_refused:{tr_name}")
        if eff_fleet is not None and trec["fleet_id"] is not None and trec["fleet_id"] != eff_fleet:
            block_reasons.append(f"cross_fleet_transport_replay_refused:{tr_name}")
        if trec["declared_current"] and trec["recorded_at_utc"] > as_of_dt:
            block_reasons.append(f"future_dated_transport:{tr_name}")
        if trec["probe_status_unknown"] or trec["probe_status"] in ("unprobed", "unknown"):
            tr_unprobed += 1
            per_transport_verdicts[tr_name] = "unknown"
            unknown_reasons.append(f"unprobed_transport:{tr_name}")
        elif len(present_cells) == 0:
            tr_unprobed += 1
            per_transport_verdicts[tr_name] = "unknown"
            unknown_reasons.append(f"zero_call_matrix_for_transport:{tr_name}")
        elif missing_cells:
            tr_unprobed += 1
            per_transport_verdicts[tr_name] = "unknown"
            if has_asymmetric_matrix:
                partial_reasons.append(f"incomplete_call_matrix:{tr_name}:missing={','.join(missing_cells)}")
            else:
                unknown_reasons.append(f"incomplete_call_matrix:{tr_name}:missing={','.join(missing_cells)}")
        else:
            tr_probed += 1
            per_transport_verdicts[tr_name] = "unknown" if trec["declared_verdict_unknown"] else trec["declared_verdict"]
            if trec["declared_verdict_unknown"] or trec["declared_verdict"] == "unknown":
                unknown_reasons.append(f"unknown_transport_verdict:{tr_name}")

    tr_total = len(declared_trans)
    if tr_unprobed > 0 and tr_probed > 0:
        partial_reasons.append(f"transport_subset_parity_refused:unprobed={tr_unprobed}")
    if has_asymmetric_matrix:
        partial_reasons.append("transport_call_matrix_mismatch")
    probed_verdict_set = {
        v for k, v in per_transport_verdicts.items()
        if k in norm_trans and not norm_trans[k]["transport_unknown"] and norm_trans[k]["probe_status"] == "probed" and v != "unknown"
    }
    if len(probed_verdict_set) > 1:
        partial_reasons.append("transport_verdict_disagreement")
    probed_tr_versions = {t["contract_version"] for t in norm_trans.values() if t["probe_status"] == "probed" and not t["transport_unknown"]}
    if len(probed_tr_versions) > 1:
        partial_reasons.append("transport_contract_version_disagreement")
    transport_denom = {
        "total": tr_total,
        "probed": tr_probed,
        "unprobed_unknown": tr_unprobed,
        "reconciled": (tr_probed + tr_unprobed) == tr_total,
    }
    call_matrix_denom = {
        "total": cm_total,
        "present": cm_present,
        "missing_or_unknown": cm_missing,
        "reconciled": (cm_present + cm_missing) == cm_total,
    }

    # 6) Handle reference lifecycle accounting (overall + per transport + per version)
    #    Every handle is bound to a declared contract and matching version; ghost contracts
    #    or undeclared/mismatched versions are invalid_or_unknown (never live_declared/released).
    h_rel = 0
    h_live = 0
    h_leak = 0
    h_bad = 0
    h_unbound = 0
    handles_by_transport: dict[str, int] = {}
    handles_by_version: dict[str, int] = {}
    for hid, hrec in sorted(norm_handles.items()):
        if hrec["transport_unknown"] or hrec["state_unknown"]:
            unknown_reasons.append(f"unknown_handle_state:{hid}")
            h_bad += 1
            h_unbound += 1
            continue
        h_ct = norm_contracts.get(hrec["contract_id"])
        if h_ct is None:
            unknown_reasons.append(f"handle_unknown_contract:{hid}:{hrec['contract_id']}")
            h_bad += 1
            h_unbound += 1
            continue
        _, hver_t = _parse_semver(hrec["contract_version"], f"handles[{hid}].contract_version")
        if hver_t < floor_tuple:
            block_reasons.append(f"handle_version_below_floor:{hid}:{hrec['contract_version']}")
            h_bad += 1
            h_unbound += 1
            continue
        if hrec["contract_version"] != h_ct["schema_version"] or (declared_vers and hrec["contract_version"] not in declared_vers):
            block_reasons.append(
                f"handle_contract_version_mismatch:{hid}:{hrec['contract_version']}!={h_ct['schema_version']}"
            )
            h_bad += 1
            h_unbound += 1
            continue
        handles_by_transport[hrec["transport"]] = handles_by_transport.get(hrec["transport"], 0) + 1
        handles_by_version[hrec["contract_version"]] = handles_by_version.get(hrec["contract_version"], 0) + 1
        if hrec["used_after_release"] or hrec["state"] == "used_after_release":
            h_bad += 1
            block_reasons.append(f"handle_use_after_release_refused:{hid}")
        elif hrec["release_count"] > 1 or hrec["state"] == "double_released":
            h_bad += 1
            block_reasons.append(f"handle_double_release_refused:{hid}")
        elif hrec["state"] == "leaked":
            h_leak += 1
            partial_reasons.append(f"handle_leaked:{hid}")
        elif hrec["state"] == "live_declared":
            h_live += 1
        elif hrec["state"] == "released":
            h_rel += 1
        else:
            h_bad += 1
            unknown_reasons.append(f"unclassified_handle_state:{hid}")
    h_opened = len(norm_handles)
    if sum(handles_by_transport.values()) != h_opened - h_unbound:
        contradictions.append("handles_by_transport_mismatch_total")
    if sum(handles_by_version.values()) != h_opened - h_unbound:
        contradictions.append("handles_by_version_mismatch_total")
    handle_denom = {
        "opened": h_opened,
        "released": h_rel,
        "live_declared": h_live,
        "leaked": h_leak,
        "invalid_or_unknown": h_bad,
        "reconciled": (h_rel + h_live + h_leak + h_bad) == h_opened,
    }

    if contradictions:
        block_reasons.append(f"contradictions:{len(set(contradictions))}")

    # Verdict precedence
    reasons: list[str] = []
    if block_reasons:
        verdict = VERDICT_BLOCKED
        parity_phase = "blocked"
        reasons.extend(block_reasons)
        reasons.extend(partial_reasons)
        reasons.extend(unknown_reasons)
    elif polarity_unknown:
        verdict = VERDICT_UNKNOWN_POLARITY
        parity_phase = "unknown"
        reasons.extend(unknown_reasons)
        reasons.extend(partial_reasons)
    elif unknown_reasons:
        verdict = VERDICT_UNKNOWN
        parity_phase = "unknown"
        reasons.extend(unknown_reasons)
        reasons.extend(partial_reasons)
    elif partial_reasons:
        verdict = VERDICT_PARTIAL
        parity_phase = "partial"
        reasons.extend(partial_reasons)
    elif (
        version_denom["reconciled"]
        and version_denom["total"] >= 1
        and version_denom["unprobed_unknown"] == 0
        and field_denom["reconciled"]
        and field_denom["drifted"] == 0
        and field_denom["unknown"] == 0
        and transport_denom["reconciled"]
        and transport_denom["total"] >= 1
        and transport_denom["unprobed_unknown"] == 0
        and call_matrix_denom["reconciled"]
        and call_matrix_denom["total"] >= len(REQUIRED_CALL_MATRIX_CELLS)
        and call_matrix_denom["missing_or_unknown"] == 0
        and handle_denom["reconciled"]
        and handle_denom["leaked"] == 0
        and handle_denom["invalid_or_unknown"] == 0
        and all(v == "parity_ok" for v in per_transport_verdicts.values())
    ):
        verdict = VERDICT_PARITY_COMPLETE
        parity_phase = "reconciled"
    else:
        verdict = VERDICT_UNKNOWN
        parity_phase = "unknown"
        reasons.append("unreconciled_parity_state")

    if label_is_fav and verdict not in COMPLETE_VERDICTS:
        verdict = VERDICT_BLOCKED
        parity_phase = "blocked"
        reasons.append("favourable_label_contradicts_shape_refused")

    if verdict in COMPLETE_VERDICTS:
        bind_payload = {
            "parity_run_id": run_id,
            "surface": surf,
            "contracts": sorted(norm_contracts.keys()),
            "field_obs": sorted(norm_fobs.keys()),
            "calls": sorted(norm_calls.keys()),
            "handles": sorted(norm_handles.keys()),
            "transports": sorted(norm_trans.keys()),
        }
        digest = canonical_input_digest(bind_payload)
        rb_res = RecordBindingResult(
            surface="object_contract_parity",
            input_digest=digest,
            guard_version="1",
            ok=not (block_reasons or unknown_reasons or partial_reasons or redactions),
            has_block=bool(block_reasons or redactions),
            has_unknown=bool(unknown_reasons or partial_reasons),
            findings=(),
            checked_counts={
                "contracts": len(norm_contracts),
                "fields": fd_total,
                "transports": tr_total,
                "handles": h_opened,
            },
            declared_counts={
                "contracts": len(norm_contracts),
                "fields": fd_total,
                "transports": tr_total,
                "handles": h_opened,
            },
        )
        verdict, _ = _rbg_guard_complete(
            surface="object_contract_parity",
            candidate_verdict=verdict,
            complete_verdicts=COMPLETE_VERDICTS,
            binding_result=rb_res,
            expected_input_digest=digest,
            unknown_verdict=VERDICT_UNKNOWN,
            polarity_unknown_verdict=VERDICT_UNKNOWN_POLARITY,
            blocked_verdict=VERDICT_BLOCKED,
        )
        if verdict not in COMPLETE_VERDICTS:
            parity_phase = "blocked" if verdict == VERDICT_BLOCKED else "unknown"

    counts = {
        "contracts_total": len(norm_contracts),
        "versions_total": version_denom["total"],
        "versions_probed": version_denom["probed"],
        "versions_unprobed_unknown": version_denom["unprobed_unknown"],
        "fields_total": field_denom["total"],
        "fields_matched": field_denom["matched"],
        "fields_drifted": field_denom["drifted"],
        "fields_unknown": field_denom["unknown"],
        "transports_total": transport_denom["total"],
        "transports_probed": transport_denom["probed"],
        "transports_unprobed_unknown": transport_denom["unprobed_unknown"],
        "call_matrix_total": call_matrix_denom["total"],
        "call_matrix_present": call_matrix_denom["present"],
        "call_matrix_missing_or_unknown": call_matrix_denom["missing_or_unknown"],
        "handles_opened": handle_denom["opened"],
        "handles_released": handle_denom["released"],
        "handles_live_declared": handle_denom["live_declared"],
        "handles_leaked": handle_denom["leaked"],
        "handles_invalid_or_unknown": handle_denom["invalid_or_unknown"],
        "calls_total": len(norm_calls),
        "derived_state_disagreements_count": len(derived_state_disagreements),
        "existence_hiding_leaks_count": len(existence_hiding_leaks),
        "principal_violations_count": len(principal_violations),
        "caller_version_mismatches_count": len(caller_version_mismatches),
        "same_version_digest_conflicts_count": len(same_version_digest_conflicts),
        "same_name_digest_conflicts_count": len(same_name_digest_conflicts),
        "contradictions_count": len(set(contradictions)),
        "stale_records_count": len(set(stale_records)),
        "out_of_inventory_count": len(out_of_inv),
        "duplicate_items_count": len(duplicate_items),
        "secret_redactions_count": len(redactions),
    }

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "parity_run_id": run_id,
        "surface": surf,
        "fleet_id": eff_fleet,
        "as_of_utc": as_of_str,
        "node_id": nid_root,
        "verdict": verdict,
        "parity_phase": parity_phase,
        "absence_claimable": False,
        "verification_mode": "source_rederived",
        "unkeyed_seal_notice": "unkeyed_sha256_tamper_evident_not_keyed_signature",
        "declared_label": safe_lbl,
        "declared_label_redacted": lbl_redacted,
        "declared_scope": safe_scope,
        "effective_policy": eff_policy,
        "policy_seal": policy_seal,
        "inventory_seal": inv_seal,
        "counts": counts,
        "version_denominator": version_denom,
        "field_denominator": field_denom,
        "transport_denominator": transport_denom,
        "call_matrix_denominator": call_matrix_denom,
        "call_matrix_by_transport": dict(sorted(call_matrix_by_transport.items())),
        "handle_denominator": handle_denom,
        "handles_by_transport": dict(sorted(handles_by_transport.items())),
        "handles_by_version": dict(sorted(handles_by_version.items())),
        "version_directions": version_directions,
        "per_transport_verdicts": dict(sorted(per_transport_verdicts.items())),
        "derived_state_disagreements": sorted(set(derived_state_disagreements)),
        "existence_hiding_leaks": sorted(set(existence_hiding_leaks)),
        "principal_violations": sorted(set(principal_violations)),
        "caller_version_mismatches": sorted(set(caller_version_mismatches)),
        "same_version_digest_conflicts": sorted(set(same_version_digest_conflicts)),
        "same_name_digest_conflicts": sorted(set(same_name_digest_conflicts)),
        "contradictions": sorted(set(contradictions)),
        "stale_records": sorted(set(stale_records)),
        "out_of_inventory_items": out_of_inv,
        "duplicate_items": duplicate_items,
        "reasons": sorted(set(reasons)),
        "secret_redactions": redactions,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
    }
    report["report_seal"] = compute_report_seal(report)
    return report


# ---------------------------------------------------------------------------
# Seal verification, verdict-shape cross-check, KG export & projections
# ---------------------------------------------------------------------------

_REQUIRED_REPORT_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "contracts_total",
        "versions_total",
        "versions_probed",
        "versions_unprobed_unknown",
        "fields_total",
        "fields_matched",
        "fields_drifted",
        "fields_unknown",
        "transports_total",
        "transports_probed",
        "transports_unprobed_unknown",
        "call_matrix_total",
        "call_matrix_present",
        "call_matrix_missing_or_unknown",
        "handles_opened",
        "handles_released",
        "handles_live_declared",
        "handles_leaked",
        "handles_invalid_or_unknown",
        "calls_total",
        "derived_state_disagreements_count",
        "existence_hiding_leaks_count",
        "principal_violations_count",
        "caller_version_mismatches_count",
        "same_version_digest_conflicts_count",
        "same_name_digest_conflicts_count",
        "contradictions_count",
        "stale_records_count",
        "out_of_inventory_count",
        "duplicate_items_count",
        "secret_redactions_count",
    }
)

_DENOMINATOR_SPECS: tuple[DenominatorSpec, ...] = (
    DenominatorSpec(
        section="version_denominator",
        total_key="total",
        component_keys=("probed", "unprobed_unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unprobed_unknown",),
    ),
    DenominatorSpec(
        section="field_denominator",
        total_key="total",
        component_keys=("matched", "drifted", "unknown"),
        require_zero_keys_when_complete=("drifted", "unknown"),
    ),
    DenominatorSpec(
        section="transport_denominator",
        total_key="total",
        component_keys=("probed", "unprobed_unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("unprobed_unknown",),
    ),
    DenominatorSpec(
        section="call_matrix_denominator",
        total_key="total",
        component_keys=("present", "missing_or_unknown"),
        require_positive_when_complete=True,
        require_zero_keys_when_complete=("missing_or_unknown",),
    ),
    DenominatorSpec(
        section="handle_denominator",
        total_key="opened",
        component_keys=("released", "live_declared", "leaked", "invalid_or_unknown"),
        require_zero_keys_when_complete=("leaked", "invalid_or_unknown"),
    ),
)

_SUMMARY_COUNT_BINDINGS: tuple[tuple[str, str, str], ...] = (
    ("versions_total", "version_denominator", "total"),
    ("versions_probed", "version_denominator", "probed"),
    ("versions_unprobed_unknown", "version_denominator", "unprobed_unknown"),
    ("fields_total", "field_denominator", "total"),
    ("fields_matched", "field_denominator", "matched"),
    ("fields_drifted", "field_denominator", "drifted"),
    ("fields_unknown", "field_denominator", "unknown"),
    ("transports_total", "transport_denominator", "total"),
    ("transports_probed", "transport_denominator", "probed"),
    ("transports_unprobed_unknown", "transport_denominator", "unprobed_unknown"),
    ("call_matrix_total", "call_matrix_denominator", "total"),
    ("call_matrix_present", "call_matrix_denominator", "present"),
    ("call_matrix_missing_or_unknown", "call_matrix_denominator", "missing_or_unknown"),
    ("handles_opened", "handle_denominator", "opened"),
    ("handles_released", "handle_denominator", "released"),
    ("handles_live_declared", "handle_denominator", "live_declared"),
    ("handles_leaked", "handle_denominator", "leaked"),
    ("handles_invalid_or_unknown", "handle_denominator", "invalid_or_unknown"),
)

_LIST_COUNT_BINDINGS: tuple[tuple[str, str], ...] = (
    ("derived_state_disagreements_count", "derived_state_disagreements"),
    ("existence_hiding_leaks_count", "existence_hiding_leaks"),
    ("principal_violations_count", "principal_violations"),
    ("caller_version_mismatches_count", "caller_version_mismatches"),
    ("same_version_digest_conflicts_count", "same_version_digest_conflicts"),
    ("same_name_digest_conflicts_count", "same_name_digest_conflicts"),
    ("contradictions_count", "contradictions"),
    ("stale_records_count", "stale_records"),
    ("out_of_inventory_count", "out_of_inventory_items"),
    ("duplicate_items_count", "duplicate_items"),
    ("secret_redactions_count", "secret_redactions"),
)


def _cross_check_report_verdict_and_shape(report: Mapping[str, Any]) -> None:
    verdict = report.get("verdict")
    ptv = report.get("per_transport_verdicts") if isinstance(report.get("per_transport_verdicts"), Mapping) else {}
    hbt = report.get("handles_by_transport") if isinstance(report.get("handles_by_transport"), Mapping) else {}
    hbv = report.get("handles_by_version") if isinstance(report.get("handles_by_version"), Mapping) else {}
    vdirs = report.get("version_directions") if isinstance(report.get("version_directions"), Sequence) else []
    decl_lbl = report.get("declared_label")
    counts = report.get("counts") if isinstance(report.get("counts"), Mapping) else {}

    complete_preds: list[tuple[str, bool]] = []
    if verdict in COMPLETE_VERDICTS:
        cm_bt = report.get("call_matrix_by_transport") if isinstance(report.get("call_matrix_by_transport"), Mapping) else {}
        complete_preds.extend(
            [
                ("all_transports_parity_ok", bool(ptv) and all(v == "parity_ok" for v in ptv.values())),
                ("no_downgrade_direction", all(isinstance(d, Mapping) and d.get("direction") != "downgrade" for d in vdirs)),
                ("handles_by_transport_reconciled", all(type(v) is int and v >= 0 for v in hbt.values()) and sum(hbt.values()) == counts.get("handles_opened")),
                ("handles_by_version_reconciled", all(type(v) is int and v >= 0 for v in hbv.values()) and sum(hbv.values()) == counts.get("handles_opened")),
                (
                    "call_matrix_by_transport_complete",
                    bool(cm_bt)
                    and set(cm_bt.keys()) == set(ptv.keys())
                    and all(
                        isinstance(entry, Mapping)
                        and entry.get("declared") == len(REQUIRED_CALL_MATRIX_CELLS)
                        and entry.get("present") == len(REQUIRED_CALL_MATRIX_CELLS)
                        and entry.get("missing_or_unknown") == 0
                        and entry.get("reconciled") is True
                        and entry.get("missing_cells") == []
                        for entry in cm_bt.values()
                    ),
                ),
                ("label_not_redacted", report.get("declared_label_redacted") is False),
            ]
        )
        if isinstance(decl_lbl, str) and decl_lbl.strip():
            pcls, _ = _check_label_polarity(decl_lbl)
            complete_preds.append(("declared_label_closed_affirmed", pcls == "clean"))

    try:
        check_verdict_shape(
            report,
            allowed_verdicts=VERDICTS,
            complete_verdicts=COMPLETE_VERDICTS,
            required_count_keys=_REQUIRED_REPORT_COUNT_KEYS,
            phase_key="parity_phase",
            allowed_phases=PARITY_PHASES,
            allowed_complete_phases_by_verdict={VERDICT_PARITY_COMPLETE: frozenset({"reconciled"})},
            summary_bindings=_SUMMARY_COUNT_BINDINGS,
            list_count_bindings=_LIST_COUNT_BINDINGS,
            denominator_specs=_DENOMINATOR_SPECS,
            required_positive_counts_when_complete=frozenset({"contracts_total", "versions_total", "transports_total", "call_matrix_total"}),
            zero_required_counts_when_complete=frozenset(
                {
                    "versions_unprobed_unknown",
                    "fields_drifted",
                    "fields_unknown",
                    "transports_unprobed_unknown",
                    "call_matrix_missing_or_unknown",
                    "handles_leaked",
                    "handles_invalid_or_unknown",
                    "derived_state_disagreements_count",
                    "existence_hiding_leaks_count",
                    "principal_violations_count",
                    "caller_version_mismatches_count",
                    "same_version_digest_conflicts_count",
                    "same_name_digest_conflicts_count",
                    "contradictions_count",
                    "stale_records_count",
                    "out_of_inventory_count",
                    "duplicate_items_count",
                    "secret_redactions_count",
                }
            ),
            require_empty_lists_when_complete=frozenset(
                {
                    "reasons",
                    "derived_state_disagreements",
                    "existence_hiding_leaks",
                    "principal_violations",
                    "caller_version_mismatches",
                    "same_version_digest_conflicts",
                    "same_name_digest_conflicts",
                    "contradictions",
                    "stale_records",
                    "out_of_inventory_items",
                    "duplicate_items",
                    "secret_redactions",
                }
            ),
            require_non_null_when_complete=frozenset({"policy_seal", "inventory_seal"}),
            complete_predicates=complete_preds,
        )
    except VerdictShapeViolation as exc:
        raise ObjectContractParityFailure(exc.code, exc.reason) from exc


def verify_report_seal_and_rederive(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal, cross-check verdict vs shape, and re-derive when source is given."""
    if not isinstance(report, Mapping):
        raise ObjectContractParityFailure("type_error", "report must be a mapping")
    unk = sorted(set(report.keys()) - ALLOWED_REPORT_KEYS)
    if unk:
        raise ObjectContractParityFailure("unknown_key", f"Unknown report key(s): {unk}")
    if report.get("schema") != REPORT_SCHEMA:
        raise ObjectContractParityFailure("schema_mismatch", f"report.schema must be {REPORT_SCHEMA}")
    if report.get("absence_claimable") is not False:
        raise ObjectContractParityFailure("invariant_violation", "absence_claimable must be strictly False")
    supplied_seal = report.get("report_seal")
    if type(supplied_seal) is not str or not supplied_seal.startswith(REPORT_SEAL_PREFIX):
        raise ObjectContractParityFailure("missing_seal", "report missing valid report_seal")
    expected_seal = compute_report_seal(report)
    if supplied_seal != expected_seal:
        raise ObjectContractParityFailure("invalid_seal", "report_seal mismatch (tampered or forged report)")

    _cross_check_report_verdict_and_shape(report)

    if source is not None:
        if not isinstance(source, Mapping):
            raise ObjectContractParityFailure("type_error", "source must be mapping or null")
        rederived = evaluate_object_contract_parity(**dict(source))
        if (
            rederived["report_seal"] != supplied_seal
            or rederived["verdict"] != report.get("verdict")
            or rederived["counts"] != report.get("counts")
        ):
            raise ObjectContractParityFailure("rederivation_mismatch", "report disagrees with source-rederived evaluation")
        return {
            "verified": True,
            "verification_mode": "source_rederived",
            "report_seal": supplied_seal,
            "verdict": rederived["verdict"],
            "absence_claimable": False,
        }

    return {
        "verified": True,
        "verification_mode": "seal_and_shape_only_not_source_rederived",
        "report_seal": supplied_seal,
        "verdict": report["verdict"],
        "absence_claimable": False,
    }


def export_ocp_kg_triples(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    run_id = report["parity_run_id"]
    subj = f"ocp:{run_id}"
    counts = report["counts"]
    mode = ver["verification_mode"]
    triples: list[dict[str, Any]] = [
        {"subject": subj, "predicate": "ocp:verdict", "object": report["verdict"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "ocp:parity_phase", "object": report["parity_phase"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "ocp:surface", "object": report["surface"], "absence_claimable": False, "verification_mode": mode},
        {"subject": subj, "predicate": "ocp:report_seal", "object": report["report_seal"], "absence_claimable": False, "verification_mode": mode},
    ]
    for ck in sorted(counts):
        triples.append(
            {
                "subject": subj,
                "predicate": f"ocp:count:{ck}",
                "object": counts[ck],
                "absence_claimable": False,
                "verification_mode": mode,
            }
        )
    return {
        "schema": KG_SCHEMA,
        "parity_run_id": run_id,
        "verdict": report["verdict"],
        "verification_mode": mode,
        "absence_claimable": False,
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
        "parity_run_id": report["parity_run_id"],
        "verdict": report["verdict"],
        "parity_phase": report["parity_phase"],
        "counts": dict(report["counts"]),
        "version_denominator": dict(report["version_denominator"]),
        "field_denominator": dict(report["field_denominator"]),
        "transport_denominator": dict(report["transport_denominator"]),
        "call_matrix_denominator": dict(report["call_matrix_denominator"]),
        "call_matrix_by_transport": dict(report["call_matrix_by_transport"]),
        "handle_denominator": dict(report["handle_denominator"]),
        "per_transport_verdicts": dict(report["per_transport_verdicts"]),
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }


def project_to_model_gateway(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    return {
        "surface": "model_gateway",
        "parity_run_id": report["parity_run_id"],
        "verdict": report["verdict"],
        "version_directions": list(report["version_directions"]),
        "caller_version_mismatches": list(report["caller_version_mismatches"]),
        "same_version_digest_conflicts": list(report["same_version_digest_conflicts"]),
        "same_name_digest_conflicts": list(report["same_name_digest_conflicts"]),
        "handles_by_transport": dict(report["handles_by_transport"]),
        "handles_by_version": dict(report["handles_by_version"]),
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ver = verify_report_seal_and_rederive(report, source=source)
    c = report["counts"]
    policy_safe = (
        report["verdict"] in COMPLETE_VERDICTS
        and c["versions_unprobed_unknown"] == 0
        and c["fields_drifted"] == 0
        and c["fields_unknown"] == 0
        and c["transports_unprobed_unknown"] == 0
        and c["call_matrix_missing_or_unknown"] == 0
        and c["handles_leaked"] == 0
        and c["handles_invalid_or_unknown"] == 0
        and c["existence_hiding_leaks_count"] == 0
        and c["principal_violations_count"] == 0
        and c["caller_version_mismatches_count"] == 0
        and c["contradictions_count"] == 0
    )
    return {
        "surface": "policy_compile",
        "parity_run_id": report["parity_run_id"],
        "verdict": report["verdict"],
        "policy_gate_pass": policy_safe,
        "verification_mode": ver["verification_mode"],
        "report_seal": report["report_seal"],
        "absence_claimable": False,
    }
