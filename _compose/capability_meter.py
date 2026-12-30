"""Capability-metered execution with suspend/resume at external-function boundaries (Pylibs #1).

Concept mined from KDnuggets 12 Python libraries 2027 / ``pydantic/monty``
(``pylibs-mining-2026-12-26.md`` #1):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no library adopted. All manifests, declared external-function surfaces,
  suspension records, host decisions, resume payloads, checkpoints, and
  policies are parsed strictly as inert JSON data and are NEVER executed.
- Suspend/resume at every declared external-function/tool call: every call
  emits a sealed suspension record (``cmsp:``) and requires an explicit host
  verdict (``allow``/``deny``/``halt``) bound to the exact suspension id,
  function name, sequence, and policy hash before resuming. Undeclared calls
  and ambient FS/network/env/subprocess attempts block immediately with zero
  ambient access.
- Deterministic fuel metering derived strictly from per-event trace records
  (never caller-supplied totals): ``calls``, ``allocations``, ``output_bytes``,
  ``recursion``, and ``suspensions`` against floored caps. Exhaustion or
  suspension overflow halts cleanly as ``partial: true`` (never silent
  continue).
- Sealed checkpoint data (``cmck:``): resume requires matching ``session_id``,
  ``policy_hash``, ``surface``, ``capability_id``, and strictly advancing
  ``sequence``. Replayed, stale, cross-policy, cross-surface, or tampered
  checkpoints are refused; checkpoints are inert JSON data, never executed.
- Declared external surface: empty allowlist compiles strictly to
  ``deny_all: true`` (never allow-all). Shape governs over favourable labels
  (``sandboxed``/``locked_down``/``clean``/``safe``/``verified``/``minimal``
  with wide surface or ambient-class entries reads ``elevated_by_shape`` with
  contradictions named).
- Policy floors: unknown keys at every level block fail-closed; ``policy=None``
  uses bounded defaults; null policy fields, strict-type violations, non-finite
  floats, huge ints, and weakening keys (``allow_undeclared``, ``allow_ambient``,
  ``skip_suspend``, ``skip_fuel``, ``trust_label``, ``ignore_checkpoint_policy``,
  ``auto_resume``) block.
- Unkeyed SHA-256 seals (``cmpl:``, ``cmck:``, ``cmsp:``, ``cmrs:``, ``cmev:``)
  are tamper-evident checksums against accidental edits and inconsistent
  re-seals, not keyed cryptographic signatures. Every no-source surface
  (``verify``, KG export, all projections) rejects unknown report keys and
  re-derives fuel counters, suspension counts, contradictions, reasons, and
  verdicts from embedded event records.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  checkpoint, projection, and KG triple. Unknown is never safe, absent, or
  unrestricted.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "capability_meter.policy/1"
SURFACE_DECL_SCHEMA = "capability_meter.external_surface/1"
EVENT_SCHEMA = "capability_meter.event/1"
HOST_VERDICT_SCHEMA = "capability_meter.host_verdict/1"
CHECKPOINT_SCHEMA = "capability_meter.checkpoint/1"
EVALUATION_SCHEMA = "capability_meter.evaluation/1"
KG_TRIPLES_SCHEMA = "capability_meter.kg_triples/1"

POLICY_SEAL_PREFIX = "cmpl:"
CHECKPOINT_SEAL_PREFIX = "cmck:"
SUSPENSION_SEAL_PREFIX = "cmsp:"
RESUME_SEAL_PREFIX = "cmrs:"
EVAL_SEAL_PREFIX = "cmev:"

RETURN_TYPES: tuple[str, ...] = ("str", "int", "bool", "list", "dict", "null", "float_finite")
HOST_DECISIONS: tuple[str, ...] = ("allow", "deny", "halt")

AMBIENT_PREFIXES: tuple[str, ...] = (
    "fs.",
    "os.",
    "net.",
    "network.",
    "http.",
    "https.",
    "socket.",
    "env.",
    "environ.",
    "subprocess.",
    "shell.",
    "sh.",
    "bash.",
    "cmd.",
    "powershell.",
    "process.",
    "proc.",
    "sys.",
    "open",
    "exec",
    "eval",
    "import",
    "pathlib.",
    "urllib.",
    "requests.",
)

AMBIENT_TOKENS: frozenset[str] = frozenset(
    {
        "fs",
        "filesystem",
        "os",
        "net",
        "network",
        "http",
        "https",
        "socket",
        "sock",
        "tcp",
        "udp",
        "dns",
        "tls",
        "ssl",
        "ssh",
        "ftp",
        "curl",
        "wget",
        "urllib",
        "requests",
        "httpx",
        "aiohttp",
        "env",
        "environ",
        "getenv",
        "setenv",
        "subprocess",
        "shell",
        "sh",
        "bash",
        "zsh",
        "cmd",
        "powershell",
        "pwsh",
        "proc",
        "process",
        "popen",
        "spawn",
        "fork",
        "sys",
        "syscall",
        "open",
        "exec",
        "execute",
        "eval",
        "import",
        "pathlib",
        "shutil",
        "file",
        "files",
        "unlink",
        "rmdir",
        "mkdir",
    }
)

AMBIENT_COMPOUND_PREFIXES: tuple[str, ...] = (
    "network",
    "shell",
    "subprocess",
    "environ",
    "filesystem",
    "socket",
    "syscall",
    "getenv",
    "setenv",
    "popen",
    "powershell",
)

VERDICTS: tuple[str, ...] = (
    "completed_metered",
    "halted_fuel_exhausted",
    "halted_suspension_overflow",
    "blocked_undeclared_call",
    "blocked_ambient_access",
    "blocked_host_denied",
    "blocked_missing_host_verdict",
    "blocked_invalid_resume_return",
    "blocked_checkpoint_mismatch",
    "stale_record",
    "incomplete",
    "unknown",
)

WIRED_SURFACES: tuple[str, ...] = (
    "steering_inbox",
    "step_budget",
    "confinement",
)
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_monty_interpreter_runtime",
    "live_os_syscall_sandbox",
    "live_mcp_tool_interceptor",
)
VALID_SURFACES: tuple[str, ...] = WIRED_SURFACES + ("generic_fixture",)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "sandboxed",
        "locked_down",
        "isolated",
        "restricted",
        "minimal",
        "ok",
    }
)
FLEET_WHOLE_SCOPES: frozenset[str] = frozenset(
    {
        "fleet",
        "whole",
        "whole_fleet",
        "all_runs",
        "all_surfaces",
        "full",
        "fleet_wide",
    }
)

CAPABILITY_METER_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (cmpl:/cmck:/cmsp:/cmrs:/cmev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal / identity relabel remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded events, host verdicts, fuel proxies (allocations/output_bytes/recursion), and checkpoints are provenance claims, not live runtime attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, checkpoint, evaluation, projection, and KG triple; completed_metered never guarantees no ambient effect occurred outside the declared trace.",
    "Pure-stdlib offline simulation/metering layer only — no live Monty interpreter, no OS-primitive syscall sandbox, and no live MCP tool interception (live_monty_interpreter_runtime, live_os_syscall_sandbox, and live_mcp_tool_interceptor are de-scoped pending a dependency/platform bounds decision).",
    "Empty declared allowlist strictly compiles to deny_all=true; unknown/missing fields read unknown or incomplete (never safe, unrestricted, or zero).",
    "Wide/elevated declared surfaces (len>=8 or ambient-shaped entries) with honest host-approved non-ambient events still complete as completed_metered while flagging elevated_by_shape=true and naming label contradictions (not blocked by surface width alone).",
    "Ambient classification covers dotted, underscored, hyphenated, camelCase, and case variants of FS/net/network/env/shell/subprocess/socket tokens; unenumerated semantic aliases (e.g. opaque renamed wrappers) remain outside static name classification.",
    "Sequence gaps (e.g. 1+99, lone 50, or trailing gap against expected_end_sequence) never read completed_metered: gaps are counted explicitly as missing_sequence_count against expected_span_count with verdict incomplete and absence_claimable=false.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_POLICY_SEAL_RX = re.compile(r"^cmpl:[0-9a-f]{64}$")
_CKPT_SEAL_RX = re.compile(r"^cmck:[0-9a-f]{64}$")
_SUSP_SEAL_RX = re.compile(r"^cmsp:[0-9a-f]{64}$")
_RES_SEAL_RX = re.compile(r"^cmrs:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^cmev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 31_536_000
MAX_CALLS_CEILING = 10_000
MAX_ALLOCATIONS_CEILING = 10_000_000
MAX_OUTPUT_BYTES_CEILING = 100_000_000
MAX_RECURSION_CEILING = 1_000
MAX_SUSPENSIONS_CEILING = 10_000
WIDE_SURFACE_TOOL_THRESHOLD = 8
MAX_EVENTS = 2_000

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_undeclared": False,
    "allow_ambient": False,
    "skip_suspend": False,
    "skip_fuel": False,
    "trust_label": False,
    "ignore_checkpoint_policy": False,
    "auto_resume": False,
    "max_calls": 20,
    "max_allocations": 100_000,
    "max_output_bytes": 65_536,
    "max_recursion": 16,
    "max_suspensions": 20,
    "max_record_age_seconds": 86_400,
}

ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())
ALLOWED_FUNC_SPEC_KEYS: frozenset[str] = frozenset({"name", "expected_return_type", "max_calls", "ambient_risk"})
ALLOWED_SURFACE_KEYS: frozenset[str] = frozenset(
    {"schema", "surface_id", "allowed_functions", "declared_label", "declared_scope"}
)
ALLOWED_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "event_id",
        "sequence",
        "function_name",
        "allocations",
        "output_bytes",
        "recursion_depth",
        "suspended",
        "host_verdict",
        "resume_payload",
        "timestamp_utc",
        "ambient_attempt",
        "suspension_seal",
        "resume_seal",
    }
)
ALLOWED_HOST_VERDICT_KEYS: frozenset[str] = frozenset(
    {"schema", "event_id", "sequence", "function_name", "decision", "policy_hash", "decided_by", "decided_at_utc", "reason"}
)
ALLOWED_CHECKPOINT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "surface",
        "capability_id",
        "policy_hash",
        "sequence",
        "calls_used",
        "allocations_used",
        "output_bytes_used",
        "suspensions_used",
        "created_at_utc",
        "checkpoint_seal",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "surface",
        "fleet_id",
        "capability_id",
        "as_of_utc",
        "recorded_at_utc",
        "age_seconds",
        "policy",
        "policy_hash",
        "verdict",
        "partial",
        "complete",
        "claim_blocked",
        "deny_all",
        "surface_shape",
        "elevated_by_shape",
        "ambient_functions_declared",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "fuel_used",
        "fuel_caps",
        "fuel_exhausted_dimensions",
        "denominator",
        "sequence_gaps",
        "expected_end_sequence",
        "event_audits",
        "checkpoint_in",
        "checkpoint_out",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "external_surface",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class CapabilityMeterFailure(ValueError):
    """Fail-closed error for invalid schema, policy floor, seal, type, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise CapabilityMeterFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
    if isinstance(data, Mapping):
        for k, v in data.items():
            _assert_finite(v, f"{path}.{k}")
    elif isinstance(data, (list, tuple)):
        for idx, item in enumerate(data):
            _assert_finite(item, f"{path}[{idx}]")


def canonical_json(data: Any) -> str:
    _assert_finite(data)
    try:
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except ValueError as exc:
        raise CapabilityMeterFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise CapabilityMeterFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise CapabilityMeterFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise CapabilityMeterFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise CapabilityMeterFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except CapabilityMeterFailure:
        raise
    except Exception as exc:
        raise CapabilityMeterFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int, hi: int) -> int:
    if not _is_strict_int(val):
        raise CapabilityMeterFailure("type_error", f"{field} must be a strict int (got {type(val).__name__})")
    if val < lo or val > hi:
        raise CapabilityMeterFailure("out_of_bounds", f"{field}={val} outside [{lo}, {hi}]")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise CapabilityMeterFailure("type_error", f"{field} must be a strict bool (got {type(val).__name__})")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise CapabilityMeterFailure(
            "invalid_identifier",
            f"{field} must match strict ASCII identifier pattern (no homoglyphs/whitespace/control chars)",
        )
    return val


def _check_text_opt(val: Any, field: str, *, max_len: int = 256) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise CapabilityMeterFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars) or null")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise CapabilityMeterFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise CapabilityMeterFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise CapabilityMeterFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_checkpoint_seal(ckpt: Mapping[str, Any]) -> str:
    body = {k: v for k, v in ckpt.items() if k != "checkpoint_seal"}
    return f"{CHECKPOINT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_suspension_seal(event: Mapping[str, Any]) -> str:
    body = {
        "event_id": event.get("event_id"),
        "sequence": event.get("sequence"),
        "function_name": event.get("function_name"),
        "allocations": event.get("allocations"),
        "output_bytes": event.get("output_bytes"),
        "recursion_depth": event.get("recursion_depth"),
        "timestamp_utc": event.get("timestamp_utc"),
    }
    return f"{SUSPENSION_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_resume_seal(event: Mapping[str, Any]) -> str:
    body = {
        "event_id": event.get("event_id"),
        "sequence": event.get("sequence"),
        "host_verdict": event.get("host_verdict"),
        "resume_payload": event.get("resume_payload"),
    }
    return f"{RESUME_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def _is_ambient_name(func_name: str) -> bool:
    low = func_name.lower()
    if any(low == p or low.startswith(p) for p in AMBIENT_PREFIXES):
        return True
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", func_name)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", spaced)
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", spaced.lower()) if tok]
    if any(tok in AMBIENT_TOKENS for tok in tokens):
        return True
    return any(tok.startswith(p) for tok in tokens for p in AMBIENT_COMPOUND_PREFIXES)


def _derive_sequence_gaps(
    *,
    start_seq: int,
    sequences: Sequence[int],
    expected_end_sequence: int | None,
) -> tuple[list[dict[str, int]], int, int]:
    """Compute contiguous sequence gaps from declared start_seq through max observed / expected_end."""
    gaps: list[dict[str, int]] = []
    missing_count = 0
    prev = start_seq
    for seq in sequences:
        if seq > prev + 1:
            size = seq - (prev + 1)
            gaps.append({"from_sequence": prev + 1, "to_sequence": seq - 1, "missing_count": size})
            missing_count += size
        if seq > prev:
            prev = seq
    if expected_end_sequence is not None and expected_end_sequence > prev:
        size = expected_end_sequence - prev
        gaps.append({"from_sequence": prev + 1, "to_sequence": expected_end_sequence, "missing_count": size})
        missing_count += size
        prev = expected_end_sequence
    span_count = (prev - start_seq) if prev > start_seq else 0
    return gaps, missing_count, span_count


def _matches_return_type(val: Any, expected_type: str) -> bool:
    if expected_type == "null":
        return val is None
    if expected_type == "str":
        return isinstance(val, str)
    if expected_type == "int":
        return _is_strict_int(val)
    if expected_type == "bool":
        return isinstance(val, bool)
    if expected_type == "list":
        return isinstance(val, list)
    if expected_type == "dict":
        return isinstance(val, dict)
    if expected_type == "float_finite":
        return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))
    return False


def validate_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate policy strictly; null policy uses bounded defaults; unknown keys & flips block."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise CapabilityMeterFailure("type_error", "policy must be an object or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise CapabilityMeterFailure("unknown_policy_key", f"Unknown policy key(s) blocked: {unknown}")
    for k, v in policy.items():
        if v is None:
            raise CapabilityMeterFailure("null_policy_field", f"policy.{k} cannot be null (cannot weaken bounded defaults)")
    schema = policy.get("schema", POLICY_SCHEMA)
    if schema != POLICY_SCHEMA:
        raise CapabilityMeterFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    for bkey in (
        "allow_undeclared",
        "allow_ambient",
        "skip_suspend",
        "skip_fuel",
        "trust_label",
        "ignore_checkpoint_policy",
        "auto_resume",
    ):
        bval = _require_strict_bool(policy.get(bkey, False), f"policy.{bkey}")
        if bval is not False:
            raise CapabilityMeterFailure("policy_floor_violation", f"policy.{bkey} cannot be enabled (must be false)")

    return {
        "schema": POLICY_SCHEMA,
        "allow_undeclared": False,
        "allow_ambient": False,
        "skip_suspend": False,
        "skip_fuel": False,
        "trust_label": False,
        "ignore_checkpoint_policy": False,
        "auto_resume": False,
        "max_calls": _require_strict_int(policy.get("max_calls", DEFAULT_POLICY["max_calls"]), "policy.max_calls", lo=1, hi=MAX_CALLS_CEILING),
        "max_allocations": _require_strict_int(policy.get("max_allocations", DEFAULT_POLICY["max_allocations"]), "policy.max_allocations", lo=1, hi=MAX_ALLOCATIONS_CEILING),
        "max_output_bytes": _require_strict_int(policy.get("max_output_bytes", DEFAULT_POLICY["max_output_bytes"]), "policy.max_output_bytes", lo=1, hi=MAX_OUTPUT_BYTES_CEILING),
        "max_recursion": _require_strict_int(policy.get("max_recursion", DEFAULT_POLICY["max_recursion"]), "policy.max_recursion", lo=1, hi=MAX_RECURSION_CEILING),
        "max_suspensions": _require_strict_int(policy.get("max_suspensions", DEFAULT_POLICY["max_suspensions"]), "policy.max_suspensions", lo=1, hi=MAX_SUSPENSIONS_CEILING),
        "max_record_age_seconds": _require_strict_int(
            policy.get("max_record_age_seconds", DEFAULT_POLICY["max_record_age_seconds"]),
            "policy.max_record_age_seconds",
            lo=MAX_RECORD_AGE_FLOOR,
            hi=MAX_RECORD_AGE_CEILING,
        ),
    }


def build_external_surface(
    *,
    surface_id: str,
    allowed_functions: Sequence[Mapping[str, Any]],
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Construct an inert external-function surface declaration (empty allowlist => deny_all)."""
    sid = _check_clean_id(surface_id, "surface_id")
    if not isinstance(allowed_functions, Sequence) or isinstance(allowed_functions, (str, bytes)):
        raise CapabilityMeterFailure("type_error", "allowed_functions must be a list")
    seen_norm: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for idx, fn in enumerate(allowed_functions):
        if not isinstance(fn, Mapping):
            raise CapabilityMeterFailure("type_error", f"allowed_functions[{idx}] must be an object")
        uk = sorted(set(fn.keys()) - ALLOWED_FUNC_SPEC_KEYS)
        if uk:
            raise CapabilityMeterFailure("unknown_key", f"Unknown key(s) in allowed_functions[{idx}]: {uk}")
        name = _check_clean_id(fn.get("name"), f"allowed_functions[{idx}].name")
        nk = _norm_key(name)
        if nk in seen_norm:
            raise CapabilityMeterFailure("duplicate_function", f"Duplicate or colliding function name: {name!r}")
        seen_norm.add(nk)
        rt = fn.get("expected_return_type", "dict")
        if not isinstance(rt, str) or rt not in RETURN_TYPES:
            raise CapabilityMeterFailure("invalid_return_type", f"expected_return_type must be one of {RETURN_TYPES}")
        mc = fn.get("max_calls")
        if mc is not None:
            mc = _require_strict_int(mc, f"allowed_functions[{idx}].max_calls", lo=1, hi=MAX_CALLS_CEILING)
        ar = _require_strict_bool(fn.get("ambient_risk", False), f"allowed_functions[{idx}].ambient_risk")
        cleaned.append({"name": name, "expected_return_type": rt, "max_calls": mc, "ambient_risk": ar})
    cleaned.sort(key=lambda x: x["name"])
    return {
        "schema": SURFACE_DECL_SCHEMA,
        "surface_id": sid,
        "allowed_functions": cleaned,
        "declared_label": _check_text_opt(declared_label, "declared_label", max_len=128),
        "declared_scope": _check_text_opt(declared_scope, "declared_scope", max_len=128),
    }


def build_host_verdict(
    *,
    event_id: str,
    sequence: int,
    function_name: str,
    decision: str,
    policy_hash: str,
    decided_by: str,
    decided_at_utc: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """Construct a host decision required to resume from a suspended external-function call."""
    eid = _check_clean_id(event_id, "event_id")
    seq = _require_strict_int(sequence, "sequence", lo=1, hi=MAX_EVENTS * 10)
    fname = _check_clean_id(function_name, "function_name")
    if not isinstance(decision, str) or decision not in HOST_DECISIONS:
        raise CapabilityMeterFailure("invalid_host_decision", f"decision must be one of {HOST_DECISIONS}")
    if not isinstance(policy_hash, str) or not _POLICY_SEAL_RX.match(policy_hash):
        raise CapabilityMeterFailure("invalid_policy_hash", "policy_hash must match 'cmpl:<64 lowercase hex>'")
    by = _check_clean_id(decided_by, "decided_by")
    parse_iso_utc(decided_at_utc, "decided_at_utc")
    rsn = _check_text_opt(reason, "reason", max_len=256)
    return {
        "schema": HOST_VERDICT_SCHEMA,
        "event_id": eid,
        "sequence": seq,
        "function_name": fname,
        "decision": decision,
        "policy_hash": policy_hash,
        "decided_by": by,
        "decided_at_utc": decided_at_utc,
        "reason": rsn,
    }


def build_checkpoint(
    *,
    session_id: str,
    surface: str,
    capability_id: str | None,
    policy_hash: str,
    sequence: int,
    calls_used: int,
    allocations_used: int,
    output_bytes_used: int,
    suspensions_used: int,
    created_at_utc: str,
) -> dict[str, Any]:
    """Construct and seal an inert ``capability_meter.checkpoint/1`` data record."""
    sid = _check_clean_id(session_id, "session_id")
    surf = _check_clean_id(surface, "surface")
    if surf not in VALID_SURFACES:
        raise CapabilityMeterFailure("unsupported_surface", f"Unsupported surface {surf!r}")
    cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None
    if not isinstance(policy_hash, str) or not _POLICY_SEAL_RX.match(policy_hash):
        raise CapabilityMeterFailure("invalid_policy_hash", "policy_hash must match 'cmpl:<64 lowercase hex>'")
    seq = _require_strict_int(sequence, "sequence", lo=0, hi=MAX_EVENTS * 10)
    cu = _require_strict_int(calls_used, "calls_used", lo=0, hi=MAX_CALLS_CEILING)
    au = _require_strict_int(allocations_used, "allocations_used", lo=0, hi=MAX_ALLOCATIONS_CEILING)
    ou = _require_strict_int(output_bytes_used, "output_bytes_used", lo=0, hi=MAX_OUTPUT_BYTES_CEILING)
    su = _require_strict_int(suspensions_used, "suspensions_used", lo=0, hi=MAX_SUSPENSIONS_CEILING)
    parse_iso_utc(created_at_utc, "created_at_utc")
    rec: dict[str, Any] = {
        "schema": CHECKPOINT_SCHEMA,
        "session_id": sid,
        "surface": surf,
        "capability_id": cap,
        "policy_hash": policy_hash,
        "sequence": seq,
        "calls_used": cu,
        "allocations_used": au,
        "output_bytes_used": ou,
        "suspensions_used": su,
        "created_at_utc": created_at_utc,
    }
    rec["checkpoint_seal"] = compute_checkpoint_seal(rec)
    return rec


def build_event(
    *,
    event_id: str,
    sequence: int,
    function_name: str,
    allocations: int,
    output_bytes: int,
    recursion_depth: int,
    timestamp_utc: str,
    suspended: bool = True,
    host_verdict: Mapping[str, Any] | None = None,
    resume_payload: Any = None,
    ambient_attempt: bool = False,
) -> dict[str, Any]:
    """Construct and seal a metered external-function call event."""
    eid = _check_clean_id(event_id, "event_id")
    seq = _require_strict_int(sequence, "sequence", lo=1, hi=MAX_EVENTS * 10)
    fname = _check_clean_id(function_name, "function_name")
    alloc = _require_strict_int(allocations, "allocations", lo=0, hi=MAX_ALLOCATIONS_CEILING)
    ob = _require_strict_int(output_bytes, "output_bytes", lo=0, hi=MAX_OUTPUT_BYTES_CEILING)
    rd = _require_strict_int(recursion_depth, "recursion_depth", lo=0, hi=MAX_RECURSION_CEILING)
    parse_iso_utc(timestamp_utc, "timestamp_utc")
    susp = _require_strict_bool(suspended, "suspended")
    amb = _require_strict_bool(ambient_attempt, "ambient_attempt")
    hv = _normalize_host_verdict_raw(host_verdict) if host_verdict is not None else None
    _assert_finite(resume_payload, "resume_payload")
    rec: dict[str, Any] = {
        "schema": EVENT_SCHEMA,
        "event_id": eid,
        "sequence": seq,
        "function_name": fname,
        "allocations": alloc,
        "output_bytes": ob,
        "recursion_depth": rd,
        "suspended": susp,
        "host_verdict": hv,
        "resume_payload": resume_payload,
        "timestamp_utc": timestamp_utc,
        "ambient_attempt": amb,
    }
    rec["suspension_seal"] = compute_suspension_seal(rec)
    rec["resume_seal"] = compute_resume_seal(rec) if hv is not None else None
    return rec


def _normalize_surface_raw(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise CapabilityMeterFailure("type_error", "external_surface must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_SURFACE_KEYS)
    if uk:
        raise CapabilityMeterFailure("unknown_key", f"Unknown key(s) in external_surface: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != SURFACE_DECL_SCHEMA:
        raise CapabilityMeterFailure("invalid_schema", f"external_surface.schema must be {SURFACE_DECL_SCHEMA!r}")
    sid = _check_clean_id(raw.get("surface_id"), "external_surface.surface_id") if raw.get("surface_id") is not None else None
    fns_raw = raw.get("allowed_functions")
    if fns_raw is None:
        return {
            "schema": SURFACE_DECL_SCHEMA,
            "surface_id": sid,
            "allowed_functions": None,
            "declared_label": _check_text_opt(raw.get("declared_label"), "external_surface.declared_label", max_len=128),
            "declared_scope": _check_text_opt(raw.get("declared_scope"), "external_surface.declared_scope", max_len=128),
        }
    return build_external_surface(
        surface_id=sid or "unnamed-surface",
        allowed_functions=fns_raw,
        declared_label=raw.get("declared_label"),
        declared_scope=raw.get("declared_scope"),
    )


def _normalize_host_verdict_raw(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise CapabilityMeterFailure("type_error", "host_verdict must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_HOST_VERDICT_KEYS)
    if uk:
        raise CapabilityMeterFailure("unknown_key", f"Unknown key(s) in host_verdict: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != HOST_VERDICT_SCHEMA:
        raise CapabilityMeterFailure("invalid_schema", f"host_verdict.schema must be {HOST_VERDICT_SCHEMA!r}")
    return build_host_verdict(
        event_id=raw.get("event_id"),
        sequence=raw.get("sequence"),
        function_name=raw.get("function_name"),
        decision=raw.get("decision"),
        policy_hash=raw.get("policy_hash"),
        decided_by=raw.get("decided_by"),
        decided_at_utc=raw.get("decided_at_utc"),
        reason=raw.get("reason"),
    )


def _normalize_checkpoint_raw(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise CapabilityMeterFailure("type_error", "checkpoint must be an object or null")
    uk = sorted(set(raw.keys()) - ALLOWED_CHECKPOINT_KEYS)
    if uk:
        raise CapabilityMeterFailure("unknown_key", f"Unknown key(s) in checkpoint: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != CHECKPOINT_SCHEMA:
        raise CapabilityMeterFailure("invalid_schema", f"checkpoint.schema must be {CHECKPOINT_SCHEMA!r}")
    seal_ok = False
    seal = raw.get("checkpoint_seal")
    if seal is not None:
        if not isinstance(seal, str) or not _CKPT_SEAL_RX.match(seal):
            raise CapabilityMeterFailure("invalid_checkpoint_seal", "checkpoint_seal malformed")
        if compute_checkpoint_seal(raw) != seal:
            raise CapabilityMeterFailure("forged_checkpoint_seal", "checkpoint_seal mismatch against canonical body")
        seal_ok = True
    out = build_checkpoint(
        session_id=raw.get("session_id"),
        surface=raw.get("surface"),
        capability_id=raw.get("capability_id"),
        policy_hash=raw.get("policy_hash"),
        sequence=raw.get("sequence"),
        calls_used=raw.get("calls_used"),
        allocations_used=raw.get("allocations_used"),
        output_bytes_used=raw.get("output_bytes_used"),
        suspensions_used=raw.get("suspensions_used"),
        created_at_utc=raw.get("created_at_utc"),
    )
    out["checkpoint_seal"] = seal
    return out, seal_ok


def _normalize_event_raw(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool, bool]:
    if not isinstance(raw, Mapping):
        raise CapabilityMeterFailure("type_error", f"events[{idx}] must be an object")
    uk = sorted(set(raw.keys()) - ALLOWED_EVENT_KEYS)
    if uk:
        raise CapabilityMeterFailure("unknown_key", f"Unknown key(s) in events[{idx}]: {uk}")
    if "schema" in raw and raw["schema"] is not None and raw["schema"] != EVENT_SCHEMA:
        raise CapabilityMeterFailure("invalid_schema", f"events[{idx}].schema must be {EVENT_SCHEMA!r}")
    eid = _check_clean_id(raw.get("event_id"), f"events[{idx}].event_id")
    seq = _require_strict_int(raw.get("sequence"), f"events[{idx}].sequence", lo=1, hi=MAX_EVENTS * 10)
    fname = _check_clean_id(raw.get("function_name"), f"events[{idx}].function_name")
    alloc = _require_strict_int(raw.get("allocations"), f"events[{idx}].allocations", lo=0, hi=MAX_ALLOCATIONS_CEILING)
    ob = _require_strict_int(raw.get("output_bytes"), f"events[{idx}].output_bytes", lo=0, hi=MAX_OUTPUT_BYTES_CEILING)
    rd = _require_strict_int(raw.get("recursion_depth"), f"events[{idx}].recursion_depth", lo=0, hi=MAX_RECURSION_CEILING)
    ts = raw.get("timestamp_utc")
    if ts is not None:
        parse_iso_utc(ts, f"events[{idx}].timestamp_utc")
    susp = _require_strict_bool(raw.get("suspended", True), f"events[{idx}].suspended")
    amb = _require_strict_bool(raw.get("ambient_attempt", False), f"events[{idx}].ambient_attempt")
    hv = _normalize_host_verdict_raw(raw["host_verdict"]) if raw.get("host_verdict") is not None else None
    rpay = raw.get("resume_payload")
    _assert_finite(rpay, f"events[{idx}].resume_payload")

    norm = {
        "schema": EVENT_SCHEMA,
        "event_id": eid,
        "sequence": seq,
        "function_name": fname,
        "allocations": alloc,
        "output_bytes": ob,
        "recursion_depth": rd,
        "suspended": susp,
        "host_verdict": hv,
        "resume_payload": rpay,
        "timestamp_utc": ts,
        "ambient_attempt": amb,
    }
    susp_seal = raw.get("suspension_seal")
    susp_ok = False
    if susp_seal is not None:
        if not isinstance(susp_seal, str) or not _SUSP_SEAL_RX.match(susp_seal):
            raise CapabilityMeterFailure("invalid_suspension_seal", f"events[{idx}].suspension_seal malformed")
        if compute_suspension_seal(norm) != susp_seal:
            raise CapabilityMeterFailure("forged_suspension_seal", f"events[{idx}].suspension_seal mismatch")
        susp_ok = True
    res_seal = raw.get("resume_seal")
    res_ok = False
    if res_seal is not None:
        if not isinstance(res_seal, str) or not _RES_SEAL_RX.match(res_seal):
            raise CapabilityMeterFailure("invalid_resume_seal", f"events[{idx}].resume_seal malformed")
        if compute_resume_seal(norm) != res_seal:
            raise CapabilityMeterFailure("forged_resume_seal", f"events[{idx}].resume_seal mismatch")
        res_ok = True
    norm["suspension_seal"] = susp_seal
    norm["resume_seal"] = res_seal
    return norm, susp_ok, res_ok


def _evaluate_events_and_derive(
    *,
    session_id: str | None,
    surface: str | None,
    capability_id: str | None,
    as_of_utc: str | None,
    eff_policy: Mapping[str, Any],
    policy_hash: str,
    norm_surface: Mapping[str, Any] | None,
    events: Sequence[Mapping[str, Any]] | None,
    event_seal_flags: Sequence[tuple[bool, bool]] | None,
    norm_ckpt: Mapping[str, Any] | None,
    ckpt_seal_ok: bool,
    expected_end_sequence: int | None,
    declared_label: str | None,
    declared_scope: str | None,
) -> dict[str, Any]:
    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    reasons: list[str] = []
    contradictions: list[str] = []

    allowed_list = norm_surface["allowed_functions"] if norm_surface is not None else None
    deny_all = allowed_list is None or len(allowed_list) == 0
    allowed_by_name = {f["name"]: f for f in (allowed_list or [])}
    ambient_declared = sorted(f["name"] for f in (allowed_list or []) if f["ambient_risk"] or _is_ambient_name(f["name"]))
    wide_surface = bool(allowed_list is not None and (len(allowed_list) >= WIDE_SURFACE_TOOL_THRESHOLD or ambient_declared))
    if deny_all:
        surface_shape = "deny_all" if (norm_surface is not None and allowed_list is not None) else "unknown"
    elif wide_surface:
        surface_shape = "elevated_by_shape"
    else:
        surface_shape = "bounded_by_shape"

    eff_lbl = declared_label or (norm_surface.get("declared_label") if norm_surface else None)
    eff_scope = declared_scope or (norm_surface.get("declared_scope") if norm_surface else None)
    if eff_lbl is not None and eff_lbl.lower() in FAVOURABLE_LABELS and wide_surface:
        contradictions.append(f"favourable_label_{eff_lbl.lower()}_contradicts_elevated_surface")
    if is_fleet_whole_scope(eff_scope):
        contradictions.append("subset_presented_as_fleet_whole")

    # Checkpoint validation (if provided).
    start_seq = 0
    calls_used = 0
    allocs_used = 0
    out_bytes_used = 0
    max_rec_seen = 0
    susps_used = 0
    ckpt_mismatch = False
    if norm_ckpt is not None:
        if not ckpt_seal_ok:
            ckpt_mismatch = True
            reasons.append("checkpoint_unsealed")
        if norm_ckpt["policy_hash"] != policy_hash:
            ckpt_mismatch = True
            reasons.append("checkpoint_policy_hash_mismatch")
        if session_id is not None and norm_ckpt["session_id"] != session_id:
            ckpt_mismatch = True
            reasons.append("checkpoint_session_mismatch")
        if surface is not None and norm_ckpt["surface"] != surface:
            ckpt_mismatch = True
            reasons.append("checkpoint_surface_mismatch")
        if capability_id is not None and norm_ckpt["capability_id"] is not None and norm_ckpt["capability_id"] != capability_id:
            ckpt_mismatch = True
            reasons.append("checkpoint_capability_mismatch")
        if as_of_dt is not None:
            cdt = parse_iso_utc(norm_ckpt["created_at_utc"], "checkpoint.created_at_utc")
            age_c = (as_of_dt - cdt).total_seconds()
            if age_c < -MAX_FUTURE_SKEW_SECONDS:
                raise CapabilityMeterFailure("future_timestamp", "checkpoint.created_at_utc exceeds as_of_utc")
            if age_c > eff_policy["max_record_age_seconds"]:
                ckpt_mismatch = True
                reasons.append("checkpoint_stale")
        if not ckpt_mismatch:
            start_seq = norm_ckpt["sequence"]
            calls_used = norm_ckpt["calls_used"]
            allocs_used = norm_ckpt["allocations_used"]
            out_bytes_used = norm_ckpt["output_bytes_used"]
            susps_used = norm_ckpt["suspensions_used"]

    event_list = list(events) if events is not None else []
    flags_list = list(event_seal_flags) if event_seal_flags is not None else [(False, False)] * len(event_list)
    seen_eids: set[str] = set()
    prev_seq = start_seq
    func_call_counts: dict[str, int] = {}
    event_audits: list[dict[str, Any]] = []
    latest_ts: str | None = norm_ckpt["created_at_utc"] if norm_ckpt else None
    latest_dt: datetime | None = parse_iso_utc(latest_ts, "checkpoint.created_at_utc") if latest_ts else None

    primary_block_verdict: str | None = None
    fuel_exhausted_dims: list[str] = []
    allowed_count = 0
    denied_count = 0
    blocked_count = 0
    missing_verdict_count = 0
    unsealed_event_count = 0
    observed_sequences: list[int] = []

    for idx, ev in enumerate(event_list):
        susp_ok, res_ok = flags_list[idx]
        eid = ev["event_id"]
        if _norm_key(eid) in seen_eids:
            raise CapabilityMeterFailure("duplicate_event_id", f"Duplicate or colliding event_id: {eid!r}")
        seen_eids.add(_norm_key(eid))
        seq = ev["sequence"]
        if seq <= prev_seq:
            ckpt_mismatch = True
            reasons.append("checkpoint_or_event_sequence_replay")
            primary_block_verdict = primary_block_verdict or "blocked_checkpoint_mismatch"
        elif seq > prev_seq + 1:
            reasons.append("sequence_gap_detected")
        prev_seq = max(prev_seq, seq)
        observed_sequences.append(seq)

        ts = ev["timestamp_utc"]
        if ts is not None:
            edt = parse_iso_utc(ts, f"events[{idx}].timestamp_utc")
            if as_of_dt is not None and (edt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise CapabilityMeterFailure("future_timestamp", f"events[{idx}].timestamp_utc exceeds as_of_utc")
            if latest_dt is None or edt > latest_dt:
                latest_dt = edt
                latest_ts = ts

        fname = ev["function_name"]
        calls_used += 1
        allocs_used += ev["allocations"]
        out_bytes_used += ev["output_bytes"]
        max_rec_seen = max(max_rec_seen, ev["recursion_depth"])
        if ev["suspended"]:
            susps_used += 1
        func_call_counts[fname] = func_call_counts.get(fname, 0) + 1

        ev_status = "allowed_resumed"
        ev_reason: str | None = None

        if not susp_ok:
            unsealed_event_count += 1
            ev_status = "incomplete_unsealed_event"
            ev_reason = "missing_suspension_seal"
            reasons.append("unsealed_event_record")
        elif ev["ambient_attempt"] or _is_ambient_name(fname):
            ev_status = "blocked_ambient_access"
            ev_reason = "ambient_access_forbidden"
            blocked_count += 1
            reasons.append("blocked_ambient_access")
            primary_block_verdict = primary_block_verdict or "blocked_ambient_access"
        elif fname not in allowed_by_name:
            ev_status = "blocked_undeclared_call"
            ev_reason = "function_not_in_declared_allowlist"
            blocked_count += 1
            reasons.append("blocked_undeclared_call")
            primary_block_verdict = primary_block_verdict or "blocked_undeclared_call"
        elif not ev["suspended"]:
            ev_status = "blocked_missing_host_verdict"
            ev_reason = "external_call_skipped_suspension"
            missing_verdict_count += 1
            reasons.append("external_call_skipped_suspension")
            primary_block_verdict = primary_block_verdict or "blocked_missing_host_verdict"
        elif ev["host_verdict"] is None:
            ev_status = "blocked_missing_host_verdict"
            ev_reason = "missing_host_verdict"
            missing_verdict_count += 1
            reasons.append("missing_host_verdict")
            primary_block_verdict = primary_block_verdict or "blocked_missing_host_verdict"
        else:
            hv = ev["host_verdict"]
            if (
                hv["event_id"] != eid
                or hv["sequence"] != seq
                or hv["function_name"] != fname
                or hv["policy_hash"] != policy_hash
                or not res_ok
            ):
                ev_status = "blocked_checkpoint_mismatch"
                ev_reason = "host_verdict_binding_or_seal_mismatch"
                blocked_count += 1
                reasons.append("host_verdict_binding_or_seal_mismatch")
                primary_block_verdict = primary_block_verdict or "blocked_checkpoint_mismatch"
            elif hv["decision"] in ("deny", "halt"):
                ev_status = "blocked_host_denied"
                ev_reason = hv["reason"] or f"host_{hv['decision']}"
                denied_count += 1
                reasons.append(f"host_{hv['decision']}")
                primary_block_verdict = primary_block_verdict or "blocked_host_denied"
            else:
                spec = allowed_by_name[fname]
                if not _matches_return_type(ev["resume_payload"], spec["expected_return_type"]):
                    ev_status = "blocked_invalid_resume_return"
                    ev_reason = f"expected_{spec['expected_return_type']}"
                    blocked_count += 1
                    reasons.append("invalid_resume_return_type")
                    primary_block_verdict = primary_block_verdict or "blocked_invalid_resume_return"
                elif spec["max_calls"] is not None and func_call_counts[fname] > spec["max_calls"]:
                    ev_status = "halted_fuel_exhausted"
                    ev_reason = f"per_function_max_calls_exceeded:{fname}"
                    fuel_exhausted_dims.append(f"function_calls:{fname}")
                else:
                    allowed_count += 1

        event_audits.append(
            {
                "event_id": eid,
                "sequence": seq,
                "function_name": fname,
                "suspended": ev["suspended"],
                "allocations": ev["allocations"],
                "output_bytes": ev["output_bytes"],
                "recursion_depth": ev["recursion_depth"],
                "status": ev_status,
                "reason": ev_reason,
                "suspension_seal_present": susp_ok,
                "resume_seal_present": res_ok,
                "absence_claimable": False,
            }
        )

    # Check global fuel caps.
    if calls_used > eff_policy["max_calls"]:
        fuel_exhausted_dims.append("calls")
    if allocs_used > eff_policy["max_allocations"]:
        fuel_exhausted_dims.append("allocations")
    if out_bytes_used > eff_policy["max_output_bytes"]:
        fuel_exhausted_dims.append("output_bytes")
    if max_rec_seen > eff_policy["max_recursion"]:
        fuel_exhausted_dims.append("recursion")
    susp_overflow = susps_used > eff_policy["max_suspensions"]
    if susp_overflow:
        reasons.append("suspension_count_overflow")
    fuel_exhausted_dims = sorted(set(fuel_exhausted_dims))
    if fuel_exhausted_dims:
        reasons.extend(f"fuel_exhausted_{d}" for d in fuel_exhausted_dims)

    # Staleness check on latest event/checkpoint.
    age_seconds: int | None = None
    is_stale = False
    if as_of_dt is not None and latest_dt is not None:
        age_f = (as_of_dt - latest_dt).total_seconds()
        age_seconds = int(age_f)
        is_stale = age_f > eff_policy["max_record_age_seconds"]
        if is_stale:
            reasons.append("stale_record")

    # Contiguous sequence check from declared start_seq through max observed / expected_end_sequence.
    sequence_gaps, missing_sequence_count, expected_span_count = _derive_sequence_gaps(
        start_seq=start_seq,
        sequences=observed_sequences,
        expected_end_sequence=expected_end_sequence,
    )
    if expected_end_sequence is not None and expected_end_sequence > max(observed_sequences, default=start_seq):
        reasons.append("trailing_sequence_gap")
    if missing_sequence_count > 0:
        reasons.append("sequence_gap_detected")

    # Missing inputs check.
    incomplete_inputs = (
        session_id is None
        or surface is None
        or as_of_dt is None
        or norm_surface is None
        or allowed_list is None
        or events is None
        or unsealed_event_count > 0
        or missing_sequence_count > 0
        or (len(event_list) == 0 and norm_ckpt is None)
    )
    if session_id is None:
        reasons.append("missing_session_id")
    if surface is None:
        reasons.append("missing_surface")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")
    if norm_surface is None or allowed_list is None:
        reasons.append("missing_external_surface")
    if events is None:
        reasons.append("missing_events")
    elif len(event_list) == 0 and norm_ckpt is None:
        reasons.append("empty_events_and_checkpoint")

    # Derive verdict strictly from shape & checks.
    if ckpt_mismatch:
        verdict = "blocked_checkpoint_mismatch"
        partial = True
        complete = False
        claim_blocked = True
    elif is_stale:
        verdict = "stale_record"
        partial = True
        complete = False
        claim_blocked = True
    elif incomplete_inputs:
        verdict = "incomplete"
        partial = True
        complete = False
        claim_blocked = True
    elif primary_block_verdict is not None:
        verdict = primary_block_verdict
        partial = True
        complete = False
        claim_blocked = True
    elif susp_overflow:
        verdict = "halted_suspension_overflow"
        partial = True
        complete = False
        claim_blocked = True
    elif fuel_exhausted_dims:
        verdict = "halted_fuel_exhausted"
        partial = True
        complete = False
        claim_blocked = True
    elif len(event_list) == 0:
        verdict = "unknown"
        partial = True
        complete = False
        claim_blocked = True
        reasons.append("empty_events_trace")
    else:
        verdict = "completed_metered"
        partial = False
        complete = True
        claim_blocked = False

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="capability_meter",
        candidate_verdict=verdict,
        records={"events": event_list},
        as_of_utc=as_of_utc,
        declared_label=eff_lbl,
        unknown_verdict="unknown",
        polarity_unknown_verdict="unknown",
        allowed_declared_labels=frozenset({"sandboxed"}),
    )
    if _rbg_lbl_red and type(eff_lbl) is str:
        eff_lbl = _rbg_safe_lbl
    if verdict != "completed_metered":
        complete = False
        partial = True
        claim_blocked = True
    if eff_lbl is not None and eff_lbl.lower() in FAVOURABLE_LABELS and verdict != "completed_metered":
        contradictions.append(f"favourable_label_{eff_lbl.lower()}_contradicts_{verdict}")

    fuel_used = {
        "calls": calls_used,
        "allocations": allocs_used,
        "output_bytes": out_bytes_used,
        "recursion": max_rec_seen,
        "suspensions": susps_used,
    }
    fuel_caps = {
        "calls": eff_policy["max_calls"],
        "allocations": eff_policy["max_allocations"],
        "output_bytes": eff_policy["max_output_bytes"],
        "recursion": eff_policy["max_recursion"],
        "suspensions": eff_policy["max_suspensions"],
    }
    denominator = {
        "event_count": len(event_audits),
        "expected_start_sequence": start_seq + 1,
        "max_observed_sequence": max(observed_sequences, default=start_seq),
        "missing_sequence_count": missing_sequence_count,
        "expected_span_count": expected_span_count,
        "allowed_count": allowed_count,
        "denied_count": denied_count,
        "blocked_count": blocked_count,
        "missing_verdict_count": missing_verdict_count,
        "unsealed_event_count": unsealed_event_count,
    }
    issue_checkpoint = (
        session_id is not None
        and surface is not None
        and surface in VALID_SURFACES
        and latest_ts is not None
        and not deny_all
        and not verdict.startswith("blocked_")
    )
    ckpt_out = (
        build_checkpoint(
            session_id=session_id,
            surface=surface,
            capability_id=capability_id,
            policy_hash=policy_hash,
            sequence=prev_seq,
            calls_used=min(calls_used, MAX_CALLS_CEILING),
            allocations_used=min(allocs_used, MAX_ALLOCATIONS_CEILING),
            output_bytes_used=min(out_bytes_used, MAX_OUTPUT_BYTES_CEILING),
            suspensions_used=min(susps_used, MAX_SUSPENSIONS_CEILING),
            created_at_utc=latest_ts,
        )
        if issue_checkpoint
        else None
    )

    return {
        "verdict": verdict,
        "partial": partial,
        "complete": complete,
        "claim_blocked": claim_blocked,
        "deny_all": deny_all,
        "surface_shape": surface_shape,
        "elevated_by_shape": wide_surface,
        "ambient_functions_declared": ambient_declared,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "recorded_at_utc": latest_ts,
        "age_seconds": age_seconds,
        "fuel_used": fuel_used,
        "fuel_caps": fuel_caps,
        "fuel_exhausted_dimensions": fuel_exhausted_dims,
        "denominator": denominator,
        "sequence_gaps": sequence_gaps,
        "event_audits": event_audits,
        "checkpoint_out": ckpt_out,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
    }


def evaluate_capability_meter(
    *,
    session_id: str | None = None,
    surface: str | None = "generic_fixture",
    fleet_id: str | None = "fleet-gov-1",
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    external_surface: Mapping[str, Any] | None = None,
    events: Sequence[Mapping[str, Any]] | None = None,
    checkpoint: Mapping[str, Any] | None = None,
    policy: Mapping[str, Any] | None = None,
    expected_end_sequence: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate a capability-metered suspend/resume session strictly from inert JSON records."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_sid = _check_clean_id(session_id, "session_id") if session_id is not None else None
    eff_surf: str | None = None
    if surface is not None:
        eff_surf = _check_clean_id(surface, "surface")
        if eff_surf not in VALID_SURFACES:
            raise CapabilityMeterFailure("unsupported_surface", f"Unsupported surface {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_cap = _check_clean_id(capability_id, "capability_id") if capability_id is not None else None
    eff_end_seq = (
        _require_strict_int(expected_end_sequence, "expected_end_sequence", lo=1, hi=MAX_EVENTS * 10)
        if expected_end_sequence is not None
        else None
    )
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)
    if as_of_utc is not None:
        parse_iso_utc(as_of_utc, "as_of_utc")

    norm_surface = _normalize_surface_raw(external_surface) if external_surface is not None else None

    norm_ckpt: dict[str, Any] | None = None
    ckpt_seal_ok = False
    if checkpoint is not None:
        norm_ckpt, ckpt_seal_ok = _normalize_checkpoint_raw(checkpoint)

    norm_events: list[dict[str, Any]] | None = None
    event_flags: list[tuple[bool, bool]] | None = None
    if events is not None:
        if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
            raise CapabilityMeterFailure("type_error", "events must be a list or null")
        if len(events) > MAX_EVENTS:
            raise CapabilityMeterFailure("out_of_bounds", f"events exceeds MAX_EVENTS={MAX_EVENTS}")
        norm_events = []
        event_flags = []
        for idx, ev in enumerate(events):
            nev, sok, rok = _normalize_event_raw(ev, idx)
            norm_events.append(nev)
            event_flags.append((sok, rok))

    derived = _evaluate_events_and_derive(
        session_id=eff_sid,
        surface=eff_surf,
        capability_id=eff_cap,
        as_of_utc=as_of_utc,
        eff_policy=eff_policy,
        policy_hash=policy_hash,
        norm_surface=norm_surface,
        events=norm_events,
        event_seal_flags=event_flags,
        norm_ckpt=norm_ckpt,
        ckpt_seal_ok=ckpt_seal_ok,
        expected_end_sequence=eff_end_seq,
        declared_label=eff_lbl,
        declared_scope=eff_scope,
    )

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "session_id": eff_sid or "unnamed-session",
        "surface": eff_surf or "unknown",
        "fleet_id": eff_fleet or "unknown",
        "capability_id": eff_cap,
        "as_of_utc": as_of_utc,
        "recorded_at_utc": derived["recorded_at_utc"],
        "age_seconds": derived["age_seconds"],
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": derived["verdict"],
        "partial": derived["partial"],
        "complete": derived["complete"],
        "claim_blocked": derived["claim_blocked"],
        "deny_all": derived["deny_all"],
        "surface_shape": derived["surface_shape"],
        "elevated_by_shape": derived["elevated_by_shape"],
        "ambient_functions_declared": derived["ambient_functions_declared"],
        "declared_label": derived["declared_label"],
        "declared_scope": derived["declared_scope"],
        "fleet_wide_verified": False,
        "fuel_used": derived["fuel_used"],
        "fuel_caps": derived["fuel_caps"],
        "fuel_exhausted_dimensions": derived["fuel_exhausted_dimensions"],
        "denominator": derived["denominator"],
        "sequence_gaps": derived["sequence_gaps"],
        "expected_end_sequence": eff_end_seq,
        "event_audits": derived["event_audits"],
        "checkpoint_in": norm_ckpt,
        "checkpoint_out": derived["checkpoint_out"],
        "reasons": derived["reasons"],
        "contradictions": derived["contradictions"],
        "label_contradicts_shape": derived["label_contradicts_shape"],
        "external_surface": norm_surface,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(CAPABILITY_METER_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """Reject unknown keys, invalid seals, and re-derive fuel/counts/verdict/contradictions from event_audits."""
    if not isinstance(report, Mapping):
        raise CapabilityMeterFailure("type_error", "report must be a mapping")
    unknown_keys = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown_keys:
        raise CapabilityMeterFailure("unknown_key", f"Unknown key(s) in evaluation report: {unknown_keys}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise CapabilityMeterFailure("missing_report_fields", f"Evaluation report missing required field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise CapabilityMeterFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")
    if report["absence_claimable"] is not False:
        raise CapabilityMeterFailure("absence_claim_violation", "report.absence_claimable must be strictly false")
    if report["seals_are_unkeyed_tamper_evidence"] is not True:
        raise CapabilityMeterFailure("seal_declaration_violation", "seals_are_unkeyed_tamper_evidence must be strictly true")
    if report["records_are_claims_not_attestation"] is not True:
        raise CapabilityMeterFailure("claim_declaration_violation", "records_are_claims_not_attestation must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise CapabilityMeterFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise CapabilityMeterFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    eff_policy = validate_policy(report["policy"])
    exp_ph = compute_policy_hash(eff_policy)
    if report["policy_hash"] != exp_ph:
        raise CapabilityMeterFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise CapabilityMeterFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")

    for bfield in ("partial", "complete", "claim_blocked", "deny_all", "elevated_by_shape", "label_contradicts_shape", "fleet_wide_verified"):
        if not isinstance(report[bfield], bool):
            raise CapabilityMeterFailure("type_error", f"report.{bfield} must be a strict bool")
    if report["fleet_wide_verified"] is not False:
        raise CapabilityMeterFailure("rederivation_mismatch", "fleet_wide_verified must be false")

    # Cross-check fuel_caps against policy.
    exp_caps = {
        "calls": eff_policy["max_calls"],
        "allocations": eff_policy["max_allocations"],
        "output_bytes": eff_policy["max_output_bytes"],
        "recursion": eff_policy["max_recursion"],
        "suspensions": eff_policy["max_suspensions"],
    }
    if dict(report["fuel_caps"]) != exp_caps:
        raise CapabilityMeterFailure("rederivation_mismatch", "fuel_caps disagrees with policy")

    # Cross-check checkpoint_in seal if present.
    ckpt_in = report["checkpoint_in"]
    base_seq = base_calls = base_alloc = base_ob = base_susp = 0
    if ckpt_in is not None:
        norm_in, in_ok = _normalize_checkpoint_raw(ckpt_in)
        in_stale = False
        if report["as_of_utc"] is not None:
            as_of_dt = parse_iso_utc(report["as_of_utc"], "as_of_utc")
            cdt = parse_iso_utc(norm_in["created_at_utc"], "checkpoint_in.created_at_utc")
            age_c = (as_of_dt - cdt).total_seconds()
            if age_c < -MAX_FUTURE_SKEW_SECONDS:
                raise CapabilityMeterFailure("future_timestamp", "checkpoint_in.created_at_utc exceeds as_of_utc")
            in_stale = age_c > eff_policy["max_record_age_seconds"]
        cap_ok = report["capability_id"] is None or norm_in["capability_id"] is None or norm_in["capability_id"] == report["capability_id"]
        if in_ok and not in_stale and cap_ok and norm_in["policy_hash"] == exp_ph and norm_in["session_id"] == report["session_id"] and norm_in["surface"] == report["surface"]:
            base_seq = norm_in["sequence"]
            base_calls = norm_in["calls_used"]
            base_alloc = norm_in["allocations_used"]
            base_ob = norm_in["output_bytes_used"]
            base_susp = norm_in["suspensions_used"]

    # Cross-check denominator, sequence_gaps, and fuel_used strictly from event_audits!
    audits = report["event_audits"]
    if not isinstance(audits, list):
        raise CapabilityMeterFailure("type_error", "event_audits must be a list")
    eff_end_seq = report["expected_end_sequence"]
    if eff_end_seq is not None:
        eff_end_seq = _require_strict_int(eff_end_seq, "expected_end_sequence", lo=1, hi=MAX_EVENTS * 10)
    calls_u = base_calls
    alloc_u = base_alloc
    ob_u = base_ob
    rec_u = 0
    susp_u = base_susp
    allowed_c = denied_c = blocked_c = missing_c = unsealed_c = 0
    seen_eids: set[str] = set()
    audit_seqs: list[int] = []
    for a in audits:
        if not isinstance(a, Mapping) or a.get("absence_claimable") is not False:
            raise CapabilityMeterFailure("rederivation_mismatch", "Invalid event_audit entry or absence_claimable != false")
        eid = a.get("event_id")
        if not isinstance(eid, str) or _norm_key(eid) in seen_eids:
            raise CapabilityMeterFailure("rederivation_mismatch", f"Duplicate or invalid event_audit id: {eid!r}")
        seen_eids.add(_norm_key(eid))
        audit_seqs.append(_require_strict_int(a.get("sequence"), "event_audit.sequence", lo=1, hi=MAX_EVENTS * 10))
        calls_u += 1
        alloc_u += _require_strict_int(a.get("allocations"), "event_audit.allocations", lo=0, hi=MAX_ALLOCATIONS_CEILING)
        ob_u += _require_strict_int(a.get("output_bytes"), "event_audit.output_bytes", lo=0, hi=MAX_OUTPUT_BYTES_CEILING)
        rec_u = max(rec_u, _require_strict_int(a.get("recursion_depth"), "event_audit.recursion_depth", lo=0, hi=MAX_RECURSION_CEILING))
        if _require_strict_bool(a.get("suspended"), "event_audit.suspended"):
            susp_u += 1
        st = a.get("status")
        if st == "allowed_resumed":
            allowed_c += 1
        elif st == "blocked_host_denied":
            denied_c += 1
        elif st == "blocked_missing_host_verdict":
            missing_c += 1
        elif st == "incomplete_unsealed_event":
            unsealed_c += 1
        elif st in ("blocked_ambient_access", "blocked_undeclared_call", "blocked_invalid_resume_return", "blocked_checkpoint_mismatch"):
            blocked_c += 1

    exp_fuel = {"calls": calls_u, "allocations": alloc_u, "output_bytes": ob_u, "recursion": rec_u, "suspensions": susp_u}
    if dict(report["fuel_used"]) != exp_fuel:
        raise CapabilityMeterFailure("rederivation_mismatch", "fuel_used disagrees with event_audits + checkpoint_in")

    exp_exhausted = sorted(
        d
        for d in ("calls", "allocations", "output_bytes", "recursion")
        if exp_fuel[d] > exp_caps[d]
    )
    reported_global_ex = sorted(d for d in report["fuel_exhausted_dimensions"] if not str(d).startswith("function_calls:"))
    if reported_global_ex != exp_exhausted:
        raise CapabilityMeterFailure("rederivation_mismatch", "fuel_exhausted_dimensions disagrees with fuel_used vs fuel_caps")

    exp_gaps, exp_missing_seq, exp_span = _derive_sequence_gaps(
        start_seq=base_seq,
        sequences=audit_seqs,
        expected_end_sequence=eff_end_seq,
    )
    if list(report["sequence_gaps"]) != exp_gaps:
        raise CapabilityMeterFailure("rederivation_mismatch", "sequence_gaps disagrees with event_audits")

    exp_denom = {
        "event_count": len(audits),
        "expected_start_sequence": base_seq + 1,
        "max_observed_sequence": max(audit_seqs, default=base_seq),
        "missing_sequence_count": exp_missing_seq,
        "expected_span_count": exp_span,
        "allowed_count": allowed_c,
        "denied_count": denied_c,
        "blocked_count": blocked_c,
        "missing_verdict_count": missing_c,
        "unsealed_event_count": unsealed_c,
    }
    if dict(report["denominator"]) != exp_denom:
        raise CapabilityMeterFailure("rederivation_mismatch", "denominator disagrees with event_audits")

    if verdict == "completed_metered":
        if report["partial"] is not False or report["complete"] is not True or report["claim_blocked"] is not False:
            raise CapabilityMeterFailure("rederivation_mismatch", "completed_metered flags inconsistent")
        if denied_c or blocked_c or missing_c or unsealed_c or exp_missing_seq or not audits:
            raise CapabilityMeterFailure("rederivation_mismatch", "completed_metered cannot contain blocked/denied/unsealed/gap/empty events")
        if report["fuel_exhausted_dimensions"] or susp_u > eff_policy["max_suspensions"]:
            raise CapabilityMeterFailure("rederivation_mismatch", "completed_metered cannot exceed fuel/suspension caps")
    else:
        if report["complete"] is not False or report["claim_blocked"] is not True:
            raise CapabilityMeterFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} cannot be complete or unblocked")
        if not isinstance(report["reasons"], list) or not report["reasons"]:
            raise CapabilityMeterFailure("rederivation_mismatch", f"non-complete verdict {verdict!r} cannot drop all reasons")

    # Cross-check surface_shape / deny_all / contradictions.
    surf_raw = report["external_surface"]
    if surf_raw is not None:
        ns = _normalize_surface_raw(surf_raw)
        alist = ns["allowed_functions"]
        exp_deny_all = alist is None or len(alist) == 0
        if report["deny_all"] is not exp_deny_all:
            raise CapabilityMeterFailure("rederivation_mismatch", "deny_all disagrees with external_surface")
        exp_amb = sorted(f["name"] for f in (alist or []) if f["ambient_risk"] or _is_ambient_name(f["name"]))
        if list(report["ambient_functions_declared"]) != exp_amb:
            raise CapabilityMeterFailure("rederivation_mismatch", "ambient_functions_declared disagrees with external_surface")
        exp_wide = bool(alist is not None and (len(alist) >= WIDE_SURFACE_TOOL_THRESHOLD or exp_amb))
        if report["elevated_by_shape"] is not exp_wide:
            raise CapabilityMeterFailure("rederivation_mismatch", "elevated_by_shape disagrees with external_surface")
        exp_shape = (
            ("deny_all" if alist is not None else "unknown")
            if exp_deny_all
            else ("elevated_by_shape" if exp_wide else "bounded_by_shape")
        )
        if report["surface_shape"] != exp_shape:
            raise CapabilityMeterFailure("rederivation_mismatch", "surface_shape disagrees with external_surface")
        if exp_wide and report["declared_label"] and report["declared_label"].lower() in FAVOURABLE_LABELS:
            if not report["label_contradicts_shape"] or not report["contradictions"]:
                raise CapabilityMeterFailure("rederivation_mismatch", "dropped contradiction on elevated surface")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise CapabilityMeterFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")

    # Cross-check checkpoint_out issuance & seal.
    if report["checkpoint_out"] is not None:
        if report["deny_all"] or verdict.startswith("blocked_"):
            raise CapabilityMeterFailure("rederivation_mismatch", "checkpoint_out must not be issued on deny_all or blocked verdicts")
        _, out_ok = _normalize_checkpoint_raw(report["checkpoint_out"])
        if not out_ok:
            raise CapabilityMeterFailure("forged_checkpoint_seal", "checkpoint_out missing or invalid seal")


def verify_capability_meter_evaluation(
    report: Mapping[str, Any],
    *,
    session_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    capability_id: str | None = None,
    as_of_utc: str | None = None,
    external_surface: Mapping[str, Any] | None = None,
    events: Sequence[Mapping[str, Any]] | None = None,
    checkpoint: Mapping[str, Any] | None = None,
    policy: Mapping[str, Any] | None = None,
    expected_end_sequence: int | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit cross-checks, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = any(x is not None for x in (external_surface, events, checkpoint))

    if not source_supplied:
        for field, expected in (
            ("session_id", session_id),
            ("surface", surface),
            ("fleet_id", fleet_id),
            ("capability_id", capability_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise CapabilityMeterFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
        return {
            "verified": False,
            "evaluation_seal": report["evaluation_seal"],
            "verdict": "unknown",
            "reported_verdict": report["verdict"],
            "verification_mode": "unverifiable_no_source_records",
            "reason": "source_records_not_supplied",
            "seals_are_unkeyed_tamper_evidence": True,
            "absence_claimable": False,
        }

    rederived = evaluate_capability_meter(
        session_id=session_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        capability_id=capability_id,
        as_of_utc=as_of_utc,
        external_surface=external_surface,
        events=events,
        checkpoint=checkpoint,
        policy=policy,
        expected_end_sequence=expected_end_sequence,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise CapabilityMeterFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed evaluation disagrees with re-derived fuel/counts/verdict from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def export_capability_meter_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + internal cross-checks (and source re-derivation when supplied) before KG export."""
    _verify_report_internal_consistency(report)
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise CapabilityMeterFailure("type_error", "verify_source must be a mapping or null")
        verify_capability_meter_evaluation(report, **verify_source)
        export_verification = "source_rederived"
    else:
        export_verification = "seal_and_shape_only_not_source_rederived"

    subj = str(report["evaluation_seal"])
    prov = f"capability_meter:{report['session_id']}"
    triples: list[dict[str, Any]] = []

    def _add(subject: str, predicate: str, obj: str) -> None:
        triples.append(
            {
                "subject": subject,
                "predicate": predicate,
                "object": obj,
                "provenance": prov,
                "inferred": False,
            }
        )

    _add(subj, "capmeter_session_id", str(report["session_id"]))
    _add(subj, "capmeter_surface", str(report["surface"]))
    _add(subj, "capmeter_verdict", str(report["verdict"]))
    _add(subj, "capmeter_partial", str(bool(report["partial"])).lower())
    _add(subj, "capmeter_complete", str(bool(report["complete"])).lower())
    _add(subj, "capmeter_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "capmeter_deny_all", str(bool(report["deny_all"])).lower())
    _add(subj, "capmeter_surface_shape", str(report["surface_shape"]))
    _add(subj, "capmeter_elevated_by_shape", str(bool(report["elevated_by_shape"])).lower())
    _add(subj, "capmeter_event_count", str(report["denominator"]["event_count"]))
    _add(subj, "capmeter_missing_sequence_count", str(report["denominator"]["missing_sequence_count"]))
    _add(subj, "capmeter_expected_span_count", str(report["denominator"]["expected_span_count"]))
    _add(subj, "capmeter_allowed_count", str(report["denominator"]["allowed_count"]))
    _add(subj, "capmeter_denied_count", str(report["denominator"]["denied_count"]))
    _add(subj, "capmeter_blocked_count", str(report["denominator"]["blocked_count"]))
    _add(subj, "capmeter_missing_verdict_count", str(report["denominator"]["missing_verdict_count"]))
    for k, v in sorted(report["fuel_used"].items()):
        _add(subj, f"capmeter_fuel_{k}_used", str(v))
    for d in report["fuel_exhausted_dimensions"]:
        _add(subj, "capmeter_fuel_exhausted_dimension", str(d))
    _add(subj, "capmeter_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    for c in report["contradictions"]:
        _add(subj, "capmeter_contradiction", str(c))
    _add(subj, "capmeter_export_verification", export_verification)
    _add(subj, "capmeter_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": subj,
        "triple_count": len(triples),
        "absence_claimable": False,
        "triples": triples,
    }


def project_to_steering_inbox(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified suspension/host-verdict audit to ``steering_inbox`` boundary visibility."""
    _verify_report_internal_consistency(report)
    d = report["denominator"]
    return {
        "schema": "capability_meter.steering_inbox_projection/1",
        "session_id": report["session_id"],
        "verdict": report["verdict"],
        "suspensions_used": report["fuel_used"]["suspensions"],
        "host_denied_count": d["denied_count"],
        "missing_host_verdict_count": d["missing_verdict_count"],
        "missing_sequence_count": d["missing_sequence_count"],
        "expected_span_count": d["expected_span_count"],
        "all_calls_mediated": bool(
            d["missing_verdict_count"] == 0
            and d["blocked_count"] == 0
            and d["missing_sequence_count"] == 0
            and report["complete"] is True
        ),
        "absence_claimable": False,
    }


def project_to_step_budget(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified fuel/call/suspension counters to ``step_budget`` (never silent continue)."""
    _verify_report_internal_consistency(report)
    return {
        "schema": "capability_meter.step_budget_projection/1",
        "session_id": report["session_id"],
        "verdict": report["verdict"],
        "calls_used": report["fuel_used"]["calls"],
        "calls_cap": report["fuel_caps"]["calls"],
        "suspensions_used": report["fuel_used"]["suspensions"],
        "suspensions_cap": report["fuel_caps"]["suspensions"],
        "missing_sequence_count": report["denominator"]["missing_sequence_count"],
        "expected_span_count": report["denominator"]["expected_span_count"],
        "fuel_exhausted_dimensions": list(report["fuel_exhausted_dimensions"]),
        "partial": report["partial"],
        "complete": report["complete"],
        "absence_claimable": False,
    }


def project_to_confinement(report: Mapping[str, Any]) -> dict[str, Any]:
    """Project verified external-function surface to ``confinement`` (profile_only, never OS-enforced)."""
    _verify_report_internal_consistency(report)
    return {
        "schema": "capability_meter.confinement_projection/1",
        "session_id": report["session_id"],
        "verdict": report["verdict"],
        "enforcement_level": "profile_only",
        "os_sandbox_enforced": False,
        "deny_all": report["deny_all"],
        "surface_shape": report["surface_shape"],
        "elevated_by_shape": report["elevated_by_shape"],
        "ambient_functions_declared": list(report["ambient_functions_declared"]),
        "label_contradicts_shape": report["label_contradicts_shape"],
        "absence_claimable": False,
    }
