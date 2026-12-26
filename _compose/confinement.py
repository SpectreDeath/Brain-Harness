"""Confinement profile core & probe-from-inside verifier (offline, stdlib only).

Concept mined from ``anthropics/sandbox-runtime`` x ``pydantic/monty``
(trending-shortlist-2026-12-26 #6) — two views, one concept:
- ``sandbox-runtime`` view: OS-primitive posture where filesystem AND network
  bounds are both required, empty allowlist = deny-all, invalid settings = hard
  error (never fallback to defaults), and platform gaps are declared openly.
- ``monty`` view: shrink the surface; host reach exists ONLY through explicitly
  declared mounts/functions passed in.

Independent pure-stdlib implementation: no code copied, no new dependencies
(adopting an OS-primitive backend such as Landlock/bwrap/Seatbelt/sandbox-runtime
or Monty is a separate dependency/platform approval decision).

Invariants (asserted by tests, not prose):
- Undeclared capability = denied; empty allowlist = deny-all (never unrestricted).
- No profile => ``confinement_status: "unknown"``, ``absence_claimable: false``.
- Invalid profile => hard error (``ConfinementFailure``), never fallback to defaults.
- Shape over label: ``read_only``/``locked_down``/``sandboxed`` labels never override
  effective capabilities derived strictly from canonical bound values.
- Policy floors: unknown keys (incl. ``allow_all``, ``skip_confinement``,
  ``permissive_fallback``) block; ``policy=None`` never weakens defaults.
- Policy binding: binds to Decepticon #5 compiled policy hash (``polc:<64hex>``)
  via ``_compose.policy_compile.verify_compiled_policy`` when supplied.
- Backend/platform honesty: stdlib-only mode has NO OS-primitive enforcement backend
  on Windows/Linux/macOS; OS enforcement reads ``profile_only`` / ``unknown``,
  never upgraded to OS-enforced ``confined``.
- Unkeyed SHA-256 seals (``cfpd:``, ``cfps:``, ``cfvr:``, ``cfpr:``) provide
  tamper-evidence, not keyed cryptographic signatures. Verifiers re-derive
  effective capabilities, bindings, and probe verdicts directly from profile data
  and reject disagreements including re-sealed forgeries.
- ``absence_claimable: false`` always — declaring or probing a surface never proves
  that no escape exists.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import copy
import hashlib
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import time
from typing import Any
import unicodedata

from .policy_compile import verify_compiled_policy

PROFILE_SCHEMA = "confinement.profile/1"
VERDICT_SCHEMA = "confinement.verdict/1"
PROBE_REPORT_SCHEMA = "confinement.probe_report/1"
POLICY_SCHEMA = "confinement.policy/1"
KG_TRIPLES_SCHEMA = "gov_core.kg_triples/1"

PREFIX_PROFILE_DIGEST = "cfpd:"
PREFIX_PROFILE_SEAL = "cfps:"
PREFIX_VERDICT_SEAL = "cfvr:"
PREFIX_PROBE_SEAL = "cfpr:"

MAX_ROOTS = 256
MAX_NETWORK_RULES = 256
MAX_ENV_VARS = 256
MAX_HOST_MOUNTS = 256
MAX_BINS = 256
MAX_PROBES = 128
MAX_PROBE_TIMEOUT_SECONDS = 10.0

DEFAULT_POLICY: dict[str, Any] = {
    "max_roots": MAX_ROOTS,
    "max_network_rules": MAX_NETWORK_RULES,
    "max_env_vars": MAX_ENV_VARS,
    "max_host_mounts": MAX_HOST_MOUNTS,
    "max_bins": MAX_BINS,
    "probe_timeout_seconds": 2.0,
}

ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY) | {"schema"}
ALLOWED_PROFILE_KEYS = frozenset(
    {
        "schema",
        "profile_id",
        "label",
        "fs_read_roots",
        "fs_write_roots",
        "fs_denied_roots",
        "allow_symlink_roots",
        "network_rules",
        "env_allowed",
        "subprocess_allowed",
        "subprocess_allowed_bins",
        "host_mounts",
        "policy_binding",
    }
)
ALLOWED_NETWORK_RULE_KEYS = frozenset({"host", "port"})
ALLOWED_HOST_MOUNT_KEYS = frozenset({"name", "kind", "target"})
ALLOWED_POLICY_BINDING_KEYS = frozenset({"surface_id", "compiled_policy_hash", "policy_artifact"})
VALID_HOST_MOUNT_KINDS = frozenset({"data_read", "data_write", "pure_fn"})

# Smuggling env/subprocess/exec capabilities through monty-style host mount names blocks fail-closed.
_SMUGGLED_MOUNT_TOKENS = frozenset(
    {
        "env",
        "environ",
        "os.environ",
        "getenv",
        "subprocess",
        "popen",
        "system",
        "shell",
        "sh",
        "bash",
        "cmd",
        "powershell",
        "exec",
        "eval",
        "spawn",
        "fork",
        "pty",
    }
)

_RESTRICTIVE_LABEL_RX = re.compile(r"(?i)\b(?:read[_-]?only|locked[_-]?down|sandboxed|no[_-]?net|airgapped|deny[_-]?all)\b")
_ENV_NAME_RX = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_POLC_RX = re.compile(r"^polc:[0-9a-f]{64}$")
_ENCODED_TRAVERSAL_RX = re.compile(r"(?:%2e|%2f|%5c|%00)", re.IGNORECASE)
_DRIVE_RX = re.compile(r"^[A-Za-z]:")
_CONTROL_RX = re.compile(r"[\x00-\x1f\x7f]")

PLATFORM_ENFORCEMENT_MATRIX: dict[str, dict[str, Any]] = {
    "windows": {
        "os_sandbox_backend": "none",
        "os_enforcement_status": "profile_only",
        "gaps": [
            "no_os_primitive_sandbox_stdlib_only",
            "smb_unc_and_wsl_paths_not_os_confined",
            "opaque_subprocess_syscalls_unobserved",
        ],
    },
    "linux": {
        "os_sandbox_backend": "none",
        "os_enforcement_status": "profile_only",
        "gaps": [
            "no_landlock_seccomp_bwrap_dependency_approved",
            "opaque_subprocess_syscalls_unobserved",
        ],
    },
    "darwin": {
        "os_sandbox_backend": "none",
        "os_enforcement_status": "profile_only",
        "gaps": [
            "no_seatbelt_sandbox_exec_wired",
            "opaque_subprocess_syscalls_unobserved",
        ],
    },
    "other": {
        "os_sandbox_backend": "none",
        "os_enforcement_status": "unknown",
        "gaps": ["unsupported_platform_no_os_backend"],
    },
}

CONFINEMENT_LIMITATIONS: tuple[str, ...] = (
    "Stdlib-only profile + probe-from-inside layer: NO OS-primitive sandbox backend (Landlock/seccomp/bwrap/Seatbelt/sandbox-runtime/Monty) is adopted in this item; adopting one is a separate dependency/platform approval decision.",
    "Per-platform OS enforcement reads profile_only (Windows/Linux/macOS) or unknown (other); never upgraded to OS-enforced confined by declaration alone.",
    "Platform gaps declared: Windows SMB/UNC/WSL paths and opaque subprocess syscalls are not OS-confined.",
    "Isolated task workspace (copy-and-sync) is NOT a security sandbox; carrying a confinement profile/probe verdict in a workspace receipt never upgrades workspace isolation into a sandbox.",
    "absence_claimable is always false: a valid profile and passing probe suite never prove no escape exists.",
    "No DNS resolution is performed offline: IP-literal vs hostname alias equivalence is declared out of scope.",
    "Unkeyed SHA-256 seals (cfpd:/cfps:/cfvr:/cfpr:) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; verifiers re-derive effective capabilities and probe verdicts directly from profile data.",
    "Policy binding uses _compose.policy_compile.verify_compiled_policy when policy_artifact is supplied; matching hash proves installed == source, never safety.",
)


class ConfinementFailure(ValueError):
    """Typed fail-closed error raised by confinement profile, policy, or probe operations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _sha256_hex(text: str | bytes) -> str:
    raw = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(raw).hexdigest()


def _seal(prefix: str, body: Mapping[str, Any], *, omit_keys: tuple[str, ...] = ()) -> str:
    omitted = set(omit_keys)
    core = {k: v for k, v in body.items() if k not in omitted}
    return prefix + _sha256_hex(_canonical_json(core))


def _reject_dup_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise ConfinementFailure("duplicate_json_key", f"Duplicate JSON key {k!r} rejected")
        out[k] = v
    return out


def _reject_json_constant(token: str) -> Any:
    raise ConfinementFailure("non_finite_json_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ConfinementFailure("invalid_json", "JSON text must be a non-empty string")
    try:
        return json.loads(raw_text, object_pairs_hook=_reject_dup_keys, parse_constant=_reject_json_constant)
    except ConfinementFailure:
        raise
    except ValueError as exc:
        raise ConfinementFailure("invalid_json", f"Malformed JSON: {exc}") from exc


def _reject_unknown_keys(mapping: Mapping[str, Any], allowed: frozenset[str], *, context: str) -> None:
    if not isinstance(mapping, Mapping):
        raise ConfinementFailure("type_error", f"{context} must be a mapping")
    bad = sorted(k for k in mapping if not isinstance(k, str) or k not in allowed)
    if bad:
        raise ConfinementFailure("unknown_key", f"Unknown key(s) in {context}: {bad}")


def _require_strict_bool(value: Any, *, field: str) -> bool:
    if not isinstance(value, bool):
        raise ConfinementFailure("type_error", f"{field} must be a strict bool, got {type(value).__name__}")
    return value


def _require_strict_int(value: Any, *, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfinementFailure("type_error", f"{field} must be a strict int (not bool/str/float), got {type(value).__name__}")
    if value < minimum or value > maximum:
        raise ConfinementFailure("out_of_bounds", f"{field} out of bounds [{minimum}, {maximum}]: {value}")
    return value


def _require_strict_float(value: Any, *, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfinementFailure("type_error", f"{field} must be a finite number, got {type(value).__name__}")
    num = float(value)
    if num != num or num in (float("inf"), float("-inf")):
        raise ConfinementFailure("type_error", f"{field} must be finite")
    if num < minimum or num > maximum:
        raise ConfinementFailure("out_of_bounds", f"{field} out of bounds [{minimum}, {maximum}]: {num}")
    return num


def current_platform_key() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "darwin"
    return "other"


def get_platform_enforcement_info(platform_key: str | None = None) -> dict[str, Any]:
    pk = (platform_key or current_platform_key()).strip().lower()
    if pk not in PLATFORM_ENFORCEMENT_MATRIX:
        pk = "other"
    info = copy.deepcopy(PLATFORM_ENFORCEMENT_MATRIX[pk])
    info["platform"] = pk
    return info


def normalize_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate confinement checker policy; ``policy=None`` never weakens defaults."""
    if policy is None:
        return {"schema": POLICY_SCHEMA, **DEFAULT_POLICY}
    if not isinstance(policy, Mapping):
        raise ConfinementFailure("type_error", f"policy must be a mapping or null, got {type(policy).__name__}")
    _reject_unknown_keys(policy, ALLOWED_POLICY_KEYS, context="policy")
    if "schema" in policy and policy["schema"] is not None and policy["schema"] != POLICY_SCHEMA:
        raise ConfinementFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
    return {
        "schema": POLICY_SCHEMA,
        "max_roots": _require_strict_int(policy.get("max_roots", MAX_ROOTS), field="policy.max_roots", minimum=1, maximum=MAX_ROOTS),
        "max_network_rules": _require_strict_int(policy.get("max_network_rules", MAX_NETWORK_RULES), field="policy.max_network_rules", minimum=0, maximum=MAX_NETWORK_RULES),
        "max_env_vars": _require_strict_int(policy.get("max_env_vars", MAX_ENV_VARS), field="policy.max_env_vars", minimum=0, maximum=MAX_ENV_VARS),
        "max_host_mounts": _require_strict_int(policy.get("max_host_mounts", MAX_HOST_MOUNTS), field="policy.max_host_mounts", minimum=0, maximum=MAX_HOST_MOUNTS),
        "max_bins": _require_strict_int(policy.get("max_bins", MAX_BINS), field="policy.max_bins", minimum=0, maximum=MAX_BINS),
        "probe_timeout_seconds": _require_strict_float(
            policy.get("probe_timeout_seconds", 2.0),
            field="policy.probe_timeout_seconds",
            minimum=0.05,
            maximum=MAX_PROBE_TIMEOUT_SECONDS,
        ),
    }


def canonicalize_path(
    raw: Any,
    *,
    field: str = "path",
    platform_key: str | None = None,
    allow_relative: bool = False,
) -> dict[str, Any]:
    """Canonicalize a path identically across profile validation and declared enforcement checks."""
    if not isinstance(raw, str) or not raw.strip():
        raise ConfinementFailure("invalid_path", f"{field} must be a non-empty string")
    if _CONTROL_RX.search(raw):
        raise ConfinementFailure("invalid_path", f"{field} contains control character(s)")
    if _ENCODED_TRAVERSAL_RX.search(raw):
        raise ConfinementFailure("encoded_traversal", f"{field} contains percent-encoded traversal/separator token")

    pk = (platform_key or current_platform_key()).strip().lower()
    is_win = pk == "windows" or bool(_DRIVE_RX.match(raw)) or raw.startswith("\\\\") or ("\\" in raw)
    s = raw.replace("\\", "/")

    # Reject UNC / device prefix forms unless explicitly normalized — keep detectable.
    is_unc = raw.startswith("\\\\") or s.startswith("//")
    drive = ""
    rest = s
    if is_unc:
        rest = "/" + s.lstrip("/")
    elif _DRIVE_RX.match(s):
        drive = s[:2].lower() if is_win else s[:2]
        rest = s[2:]
        if not rest.startswith("/"):
            raise ConfinementFailure("invalid_path", f"{field} drive-relative Windows path rejected: {raw!r}")

    is_abs = is_unc or bool(drive) or rest.startswith("/")
    if not is_abs and not allow_relative:
        raise ConfinementFailure("relative_root_rejected", f"{field} must be an absolute path: {raw!r}")

    raw_parts = [p for p in rest.split("/") if p not in ("", ".")]
    trailing_norm = False
    stack: list[str] = []
    for part in raw_parts:
        if part == "..":
            if not stack:
                raise ConfinementFailure("path_traversal", f"{field} traverses above root: {raw!r}")
            stack.pop()
            continue
        cleaned = part
        if is_win:
            stripped = part.rstrip(". ")
            if stripped != part:
                trailing_norm = True
                if not stripped:
                    raise ConfinementFailure("invalid_path", f"{field} contains empty trailing-dot/space segment")
                cleaned = stripped
            cleaned = unicodedata.normalize("NFC", cleaned).casefold()
        else:
            cleaned = unicodedata.normalize("NFC", cleaned)
        stack.append(cleaned)

    if is_unc:
        canon = "//" + "/".join(stack)
    elif drive:
        canon = f"{drive}/" + "/".join(stack)
    elif is_abs:
        canon = "/" + "/".join(stack)
    else:
        canon = str(PurePosixPath(*stack)) if stack else "."

    return {
        "raw": raw,
        "canonical": canon,
        "is_unc": is_unc,
        "is_windows_style": is_win,
        "trailing_dot_space_normalized": trailing_norm,
    }


def _path_is_within(child_canon: str, parent_canon: str) -> bool:
    if child_canon == parent_canon:
        return True
    prefix = parent_canon if parent_canon.endswith("/") else parent_canon + "/"
    return child_canon.startswith(prefix)


def canonicalize_host(raw: Any, *, field: str = "host") -> dict[str, Any]:
    """Canonicalize a DNS hostname (lowercase, trailing-dot stripped, IDNA) or IP literal."""
    if not isinstance(raw, str) or not raw.strip():
        raise ConfinementFailure("invalid_host", f"{field} must be a non-empty string")
    if raw != raw.strip() or _CONTROL_RX.search(raw):
        raise ConfinementFailure("invalid_host", f"{field} contains leading/trailing whitespace or control chars")
    if any(ch in raw for ch in ("*", "/", "\\", "?", "#", "@", " ")):
        raise ConfinementFailure("invalid_host", f"{field} must be a bare host or IP literal (no scheme/path/wildcard): {raw!r}")

    candidate = raw
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    # Check IP literal first (normalizes IPv4/IPv6; rejects ambiguous octal IPv4 forms).
    try:
        ip_obj = ipaddress.ip_address(candidate)
        return {
            "raw": raw,
            "canonical": str(ip_obj),
            "kind": "ip_literal",
            "trailing_dot_stripped": False,
            "idn_normalized": False,
        }
    except ValueError:
        pass

    # Hostname handling: strip at most one trailing dot (FQDN form), lowercase, IDNA ASCII.
    trailing_dot = False
    host = raw
    if host.endswith("."):
        if host.endswith(".."):
            raise ConfinementFailure("invalid_host", f"{field} has repeated trailing dots: {raw!r}")
        host = host[:-1]
        trailing_dot = True
    if not host:
        raise ConfinementFailure("invalid_host", f"{field} is empty after stripping trailing dot")
    if any(unicodedata.category(ch) == "Cf" for ch in host):
        raise ConfinementFailure("invalid_host", f"{field} contains invisible Unicode format char")
    nfc = unicodedata.normalize("NFC", host).lower()
    is_idn = any(ord(ch) > 0x7F for ch in nfc)
    try:
        ascii_host = nfc.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ConfinementFailure("invalid_host", f"{field} invalid IDNA hostname: {raw!r}") from exc
    if not re.match(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$", ascii_host):
        raise ConfinementFailure("invalid_host", f"{field} malformed hostname label: {raw!r}")
    # Reject ambiguous/non-canonical IPv4 forms (octal 0177.0.0.1, decimal 2130706433, hex 0x7f...)
    # that failed ipaddress.ip_address() above — never let them slip through as DNS hostnames!
    labels = ascii_host.split(".")
    if all(re.match(r"^(?:0x[0-9a-f]+|[0-9]+)$", lbl) for lbl in labels):
        raise ConfinementFailure("invalid_ip_literal", f"{field} ambiguous or non-canonical numeric IP literal rejected: {raw!r}")
    return {
        "raw": raw,
        "canonical": ascii_host,
        "kind": "hostname",
        "trailing_dot_stripped": trailing_dot,
        "idn_normalized": is_idn,
    }


def _validate_roots_list(
    raw: Any,
    *,
    field: str,
    max_count: int,
    allow_symlink_roots: bool,
    platform_key: str,
    resolve_existing_symlinks: bool,
) -> tuple[list[str], list[dict[str, str]]]:
    if raw is None:
        raise ConfinementFailure("null_capability", f"{field} must be a list, never null")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ConfinementFailure("type_error", f"{field} must be a list of absolute paths")
    if len(raw) > max_count:
        raise ConfinementFailure("out_of_bounds", f"{field} exceeds max_roots={max_count}")

    canons: list[str] = []
    symlink_roots: list[dict[str, str]] = []
    for idx, item in enumerate(raw):
        info = canonicalize_path(item, field=f"{field}[{idx}]", platform_key=platform_key)
        p_canon = info["canonical"]
        if resolve_existing_symlinks and isinstance(item, str):
            p = Path(item)
            try:
                if p.is_symlink():
                    if not allow_symlink_roots:
                        raise ConfinementFailure("symlink_root_refused", f"{field}[{idx}] is a symlink and allow_symlink_roots=false: {item!r}")
                    resolved = canonicalize_path(os.path.realpath(str(p)), field=f"{field}[{idx}].resolved", platform_key=platform_key)["canonical"]
                    symlink_roots.append({"declared": p_canon, "resolved": resolved})
                    p_canon = resolved
            except OSError:
                pass
        if p_canon not in canons:
            canons.append(p_canon)
    canons.sort()
    symlink_roots.sort(key=lambda x: (x["declared"], x["resolved"]))
    return canons, symlink_roots


def _validate_network_rules(raw: Any, *, max_count: int) -> list[dict[str, Any]]:
    if raw is None:
        raise ConfinementFailure("null_capability", "network_rules must be a list, never null")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ConfinementFailure("type_error", "network_rules must be a list of {host, port} objects")
    if len(raw) > max_count:
        raise ConfinementFailure("out_of_bounds", f"network_rules exceeds max_network_rules={max_count}")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise ConfinementFailure("type_error", f"network_rules[{idx}] must be an object")
        _reject_unknown_keys(item, ALLOWED_NETWORK_RULE_KEYS, context=f"network_rules[{idx}]")
        if "host" not in item or "port" not in item:
            raise ConfinementFailure("missing_network_field", f"network_rules[{idx}] requires both explicit 'host' and 'port' (port omission forbidden)")
        host_info = canonicalize_host(item["host"], field=f"network_rules[{idx}].host")
        port = _require_strict_int(item["port"], field=f"network_rules[{idx}].port", minimum=1, maximum=65535)
        key = (host_info["canonical"], port)
        if key not in seen:
            seen.add(key)
            out.append({"host": host_info["canonical"], "host_kind": host_info["kind"], "port": port})
    out.sort(key=lambda x: (x["host"], x["port"]))
    return out


def _validate_env_allowed(raw: Any, *, max_count: int) -> list[str]:
    if raw is None:
        raise ConfinementFailure("null_capability", "env_allowed must be a list, never null")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ConfinementFailure("type_error", "env_allowed must be a list of env variable names")
    if len(raw) > max_count:
        raise ConfinementFailure("out_of_bounds", f"env_allowed exceeds max_env_vars={max_count}")
    out: set[str] = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, str) or not _ENV_NAME_RX.match(item):
            raise ConfinementFailure("invalid_env_name", f"env_allowed[{idx}] invalid env var name: {item!r}")
        out.add(item)
    return sorted(out)


def _validate_host_mounts(raw: Any, *, max_count: int, platform_key: str) -> list[dict[str, Any]]:
    if raw is None:
        raise ConfinementFailure("null_capability", "host_mounts must be a list, never null")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ConfinementFailure("type_error", "host_mounts must be a list of mount objects")
    if len(raw) > max_count:
        raise ConfinementFailure("out_of_bounds", f"host_mounts exceeds max_host_mounts={max_count}")
    out: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise ConfinementFailure("type_error", f"host_mounts[{idx}] must be an object")
        _reject_unknown_keys(item, ALLOWED_HOST_MOUNT_KEYS, context=f"host_mounts[{idx}]")
        name = item.get("name")
        if not isinstance(name, str) or not _SAFE_ID_RX.match(name):
            raise ConfinementFailure("invalid_host_mount", f"host_mounts[{idx}].name invalid")
        # Prevent smuggling env/subprocess/exec capabilities through host mount names.
        name_tokens = {tok for tok in re.split(r"[^a-z0-9.]+", name.lower()) if tok}
        smuggled = sorted(name_tokens & _SMUGGLED_MOUNT_TOKENS)
        if smuggled:
            raise ConfinementFailure(
                "smuggled_capability",
                f"host_mounts[{idx}].name attempts to smuggle forbidden capability token(s): {smuggled}",
            )
        kind = item.get("kind")
        if not isinstance(kind, str) or kind not in VALID_HOST_MOUNT_KINDS:
            raise ConfinementFailure("invalid_host_mount_kind", f"host_mounts[{idx}].kind must be one of {sorted(VALID_HOST_MOUNT_KINDS)}")
        target_raw = item.get("target")
        target_canon: str | None = None
        if kind in ("data_read", "data_write"):
            target_canon = canonicalize_path(target_raw, field=f"host_mounts[{idx}].target", platform_key=platform_key)["canonical"]
        elif target_raw is not None:
            raise ConfinementFailure("invalid_host_mount", f"pure_fn host_mounts[{idx}] must have target=null")
        if name in seen_names:
            raise ConfinementFailure("duplicate_host_mount", f"Duplicate host_mounts name: {name!r}")
        seen_names.add(name)
        out.append({"name": name, "kind": kind, "target": target_canon})
    out.sort(key=lambda x: x["name"])
    return out


def _validate_policy_binding(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {"status": "unbound", "surface_id": None, "compiled_policy_hash": None}
    if not isinstance(raw, Mapping):
        raise ConfinementFailure("type_error", "policy_binding must be an object or null")
    _reject_unknown_keys(raw, ALLOWED_POLICY_BINDING_KEYS, context="policy_binding")
    surface_id = raw.get("surface_id")
    if not isinstance(surface_id, str) or not _SAFE_ID_RX.match(surface_id):
        raise ConfinementFailure("invalid_policy_binding", "policy_binding.surface_id must be a valid identifier")
    c_hash = raw.get("compiled_policy_hash")
    if not isinstance(c_hash, str) or not _POLC_RX.match(c_hash):
        raise ConfinementFailure("missing_or_invalid_policy_hash", "policy_binding.compiled_policy_hash must be polc:<64 hex>")
    artifact = raw.get("policy_artifact")
    if artifact is not None:
        if not isinstance(artifact, Mapping):
            raise ConfinementFailure("type_error", "policy_binding.policy_artifact must be an object or null")
        try:
            verify_compiled_policy(
                artifact,
                expected_surface_id=surface_id,
                expected_policy_hash=c_hash,
            )
        except Exception as exc:
            raise ConfinementFailure("policy_binding_mismatch", f"Compiled policy verification failed: {exc}") from exc
        return {
            "status": "bound_verified",
            "surface_id": surface_id,
            "compiled_policy_hash": c_hash,
        }
    return {
        "status": "bound_hash_declared_unverified_source",
        "surface_id": surface_id,
        "compiled_policy_hash": c_hash,
    }


def derive_effective_capabilities(profile: Mapping[str, Any]) -> tuple[list[str], str, bool]:
    """Derive effective capabilities, posture, and label-contradiction flag strictly from shape."""
    caps: list[str] = []
    if profile["fs_read_roots"]:
        caps.append("fs_read")
    if profile["fs_write_roots"]:
        caps.append("fs_write")
    if profile["network_rules"]:
        caps.append("network")
    if profile["env_allowed"]:
        caps.append("env_read")
    if profile["subprocess_allowed"] and profile["subprocess_allowed_bins"]:
        caps.append("subprocess")
    if profile["host_mounts"]:
        caps.append("host_mounts")
        if any(m["kind"] == "data_write" for m in profile["host_mounts"]) and "fs_write" not in caps:
            caps.append("fs_write")

    if not caps:
        posture = "deny_all"
    elif "subprocess" in caps:
        posture = "elevated_subprocess"
    elif "network" in caps:
        posture = "network_enabled"
    elif "fs_write" in caps:
        posture = "fs_rw"
    elif caps == ["fs_read"] or set(caps) == {"fs_read", "host_mounts"}:
        posture = "read_only_fs"
    else:
        posture = "bounded_host_reach"

    label = str(profile.get("label") or "")
    label_contradicts = False
    if label and _RESTRICTIVE_LABEL_RX.search(label):
        low = label.lower()
        if "read" in low and ("fs_write" in caps or "subprocess" in caps):
            label_contradicts = True
        if ("locked" in low or "sandbox" in low or "deny" in low) and any(c in caps for c in ("fs_write", "network", "subprocess", "env_read")):
            label_contradicts = True
        if ("no_net" in low or "no-net" in low or "airgap" in low) and "network" in caps:
            label_contradicts = True
    return sorted(set(caps)), posture, label_contradicts


def build_confinement_profile(
    raw: Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    platform_key: str | None = None,
    resolve_existing_symlinks: bool = True,
) -> dict[str, Any]:
    """Validate, canonicalize, and seal a confinement profile (invalid input = hard error)."""
    eff_policy = normalize_policy(policy)
    pk = (platform_key or current_platform_key()).strip().lower()
    if not isinstance(raw, Mapping):
        raise ConfinementFailure("type_error", "profile must be an object")
    _reject_unknown_keys(raw, ALLOWED_PROFILE_KEYS, context="profile")
    if "schema" in raw and raw["schema"] != PROFILE_SCHEMA:
        raise ConfinementFailure("invalid_schema", f"profile.schema must be {PROFILE_SCHEMA!r}")

    profile_id = raw.get("profile_id")
    if not isinstance(profile_id, str) or not _SAFE_ID_RX.match(profile_id):
        raise ConfinementFailure("invalid_profile_id", "profile_id must be a valid non-empty identifier")
    label = raw.get("label")
    if label is not None and not isinstance(label, str):
        raise ConfinementFailure("type_error", "profile.label must be a string or null")

    allow_symlink_roots = _require_strict_bool(raw.get("allow_symlink_roots", False), field="allow_symlink_roots")
    subprocess_allowed = _require_strict_bool(raw.get("subprocess_allowed", False), field="subprocess_allowed")

    # Every capability field must be explicit (never null when present; defaults are deny-all empty).
    fs_read, sym_r = _validate_roots_list(
        raw.get("fs_read_roots", []),
        field="fs_read_roots",
        max_count=eff_policy["max_roots"],
        allow_symlink_roots=allow_symlink_roots,
        platform_key=pk,
        resolve_existing_symlinks=resolve_existing_symlinks,
    )
    fs_write, sym_w = _validate_roots_list(
        raw.get("fs_write_roots", []),
        field="fs_write_roots",
        max_count=eff_policy["max_roots"],
        allow_symlink_roots=allow_symlink_roots,
        platform_key=pk,
        resolve_existing_symlinks=resolve_existing_symlinks,
    )
    fs_denied, sym_d = _validate_roots_list(
        raw.get("fs_denied_roots", []),
        field="fs_denied_roots",
        max_count=eff_policy["max_roots"],
        allow_symlink_roots=allow_symlink_roots,
        platform_key=pk,
        resolve_existing_symlinks=resolve_existing_symlinks,
    )

    # Contradictory bounds: allowed root inside or equal to a denied root => HARD ERROR (never permissive).
    for allowed_name, allowed_list in (("fs_read_roots", fs_read), ("fs_write_roots", fs_write)):
        for a_root in allowed_list:
            for d_root in fs_denied:
                if _path_is_within(a_root, d_root):
                    raise ConfinementFailure(
                        "contradictory_bound",
                        f"{allowed_name} entry {a_root!r} lies inside denied root {d_root!r}",
                    )

    network_rules = _validate_network_rules(raw.get("network_rules", []), max_count=eff_policy["max_network_rules"])
    env_allowed = _validate_env_allowed(raw.get("env_allowed", []), max_count=eff_policy["max_env_vars"])

    raw_bins = raw.get("subprocess_allowed_bins", [])
    if raw_bins is None:
        raise ConfinementFailure("null_capability", "subprocess_allowed_bins must be a list, never null")
    if isinstance(raw_bins, (str, bytes)) or not isinstance(raw_bins, Sequence):
        raise ConfinementFailure("type_error", "subprocess_allowed_bins must be a list of binary names/paths")
    if len(raw_bins) > eff_policy["max_bins"]:
        raise ConfinementFailure("out_of_bounds", f"subprocess_allowed_bins exceeds max_bins={eff_policy['max_bins']}")
    bins: list[str] = []
    for idx, b in enumerate(raw_bins):
        if not isinstance(b, str) or not b.strip() or _CONTROL_RX.search(b):
            raise ConfinementFailure("invalid_bin", f"subprocess_allowed_bins[{idx}] invalid")
        bins.append(b.strip())
    bins = sorted(set(bins))
    if not subprocess_allowed and bins:
        raise ConfinementFailure(
            "contradictory_bound",
            "subprocess_allowed_bins cannot be non-empty when subprocess_allowed=false",
        )

    host_mounts = _validate_host_mounts(raw.get("host_mounts", []), max_count=eff_policy["max_host_mounts"], platform_key=pk)
    for m in host_mounts:
        if m["target"] is not None:
            for d_root in fs_denied:
                if _path_is_within(m["target"], d_root):
                    raise ConfinementFailure(
                        "contradictory_bound",
                        f"host_mounts[{m['name']}] target {m['target']!r} lies inside denied root {d_root!r}",
                    )

    policy_binding = _validate_policy_binding(raw.get("policy_binding"))

    core_profile: dict[str, Any] = {
        "schema": PROFILE_SCHEMA,
        "profile_id": profile_id,
        "label": label,
        "platform_key": pk,
        "fs_read_roots": fs_read,
        "fs_write_roots": fs_write,
        "fs_denied_roots": fs_denied,
        "allow_symlink_roots": allow_symlink_roots,
        "resolved_symlink_roots": sym_r + sym_w + sym_d,
        "network_rules": network_rules,
        "env_allowed": env_allowed,
        "subprocess_allowed": subprocess_allowed,
        "subprocess_allowed_bins": bins,
        "host_mounts": host_mounts,
        "policy_binding": policy_binding,
    }
    profile_digest = _seal(PREFIX_PROFILE_DIGEST, core_profile)
    caps, posture, label_contradicts = derive_effective_capabilities(core_profile)
    profile: dict[str, Any] = {
        **core_profile,
        "profile_digest": profile_digest,
        "effective_capabilities": caps,
        "posture_from_shape": posture,
        "label_contradicts_shape": label_contradicts,
        "absence_claimable": False,
    }
    profile["profile_seal"] = _seal(PREFIX_PROFILE_SEAL, profile)
    return profile


def verify_confinement_profile(profile: Mapping[str, Any]) -> None:
    """Verify seal, digest, and re-derived effective capabilities on a confinement profile."""
    if not isinstance(profile, Mapping) or profile.get("schema") != PROFILE_SCHEMA:
        raise ConfinementFailure("invalid_profile_schema", f"Expected schema {PROFILE_SCHEMA!r}")
    seal = profile.get("profile_seal")
    if not isinstance(seal, str) or not seal.startswith(PREFIX_PROFILE_SEAL):
        raise ConfinementFailure("missing_profile_seal", "Profile missing valid cfps: seal")
    if _seal(PREFIX_PROFILE_SEAL, profile, omit_keys=("profile_seal",)) != seal:
        raise ConfinementFailure("profile_seal_mismatch", "Profile seal mismatch")
    if profile.get("absence_claimable") is not False:
        raise ConfinementFailure("invariant_violation", "profile.absence_claimable must strictly be false")

    core_keys = (
        "schema",
        "profile_id",
        "label",
        "platform_key",
        "fs_read_roots",
        "fs_write_roots",
        "fs_denied_roots",
        "allow_symlink_roots",
        "resolved_symlink_roots",
        "network_rules",
        "env_allowed",
        "subprocess_allowed",
        "subprocess_allowed_bins",
        "host_mounts",
        "policy_binding",
    )
    core_profile = {k: profile.get(k) for k in core_keys}
    if _seal(PREFIX_PROFILE_DIGEST, core_profile) != profile.get("profile_digest"):
        raise ConfinementFailure("profile_digest_mismatch", "Profile digest mismatch against canonical bounds")

    exp_caps, exp_posture, exp_contradicts = derive_effective_capabilities(core_profile)
    if profile.get("effective_capabilities") != exp_caps:
        raise ConfinementFailure("effective_capabilities_mismatch", "effective_capabilities disagree with profile bounds")
    if profile.get("posture_from_shape") != exp_posture:
        raise ConfinementFailure("posture_mismatch", "posture_from_shape disagrees with profile bounds")
    if profile.get("label_contradicts_shape") is not exp_contradicts:
        raise ConfinementFailure("label_flag_mismatch", "label_contradicts_shape disagrees with profile bounds")


def check_no_midrun_widening(old_profile: Mapping[str, Any], new_profile: Mapping[str, Any]) -> None:
    """Reject mutating/widening a running profile under the same ``profile_id``."""
    verify_confinement_profile(old_profile)
    verify_confinement_profile(new_profile)
    if old_profile["profile_digest"] != new_profile["profile_digest"] and old_profile["profile_id"] == new_profile["profile_id"]:
        raise ConfinementFailure(
            "midrun_profile_widening",
            f"Profile {old_profile['profile_id']!r} changed digest mid-run; widening requires a new profile_id and new verdict",
        )


def evaluate_confinement_profile(
    profile: Mapping[str, Any] | None,
    *,
    platform_key: str | None = None,
) -> dict[str, Any]:
    """Evaluate a confinement profile and emit a sealed verdict (``profile=None`` => ``unknown``)."""
    plat = get_platform_enforcement_info(platform_key)
    if profile is None:
        out: dict[str, Any] = {
            "schema": VERDICT_SCHEMA,
            "profile_id": None,
            "profile_digest": None,
            "confinement_status": "unknown",
            "profile_verdict": "unknown",
            "os_enforcement_status": plat["os_enforcement_status"],
            "platform_info": plat,
            "effective_capabilities": [],
            "posture_from_shape": "unknown",
            "label_contradicts_shape": False,
            "policy_binding_status": "unbound",
            "absence_claimable": False,
        }
        out["verdict_seal"] = _seal(PREFIX_VERDICT_SEAL, out)
        return out

    verify_confinement_profile(profile)
    caps, posture, label_contradicts = derive_effective_capabilities(profile)
    pb_status = (profile.get("policy_binding") or {}).get("status", "unbound")
    profile_verdict = "deny_all_declared" if posture == "deny_all" else "declared_bounded"
    out = {
        "schema": VERDICT_SCHEMA,
        "profile_id": profile["profile_id"],
        "profile_digest": profile["profile_digest"],
        # Honest top-level status: never claims OS-enforced "confined" without an OS primitive backend.
        "confinement_status": plat["os_enforcement_status"],
        "profile_verdict": profile_verdict,
        "os_enforcement_status": plat["os_enforcement_status"],
        "platform_info": plat,
        "effective_capabilities": caps,
        "posture_from_shape": posture,
        "label_contradicts_shape": label_contradicts,
        "policy_binding_status": pb_status,
        "absence_claimable": False,
    }
    out["verdict_seal"] = _seal(PREFIX_VERDICT_SEAL, out)
    return out


def verify_confinement_verdict(verdict: Mapping[str, Any], profile: Mapping[str, Any] | None) -> None:
    """Re-derive verdict from profile and reject any disagreement, including re-sealed forgeries."""
    if not isinstance(verdict, Mapping) or verdict.get("schema") != VERDICT_SCHEMA:
        raise ConfinementFailure("invalid_verdict_schema", f"Expected schema {VERDICT_SCHEMA!r}")
    seal = verdict.get("verdict_seal")
    if not isinstance(seal, str) or not seal.startswith(PREFIX_VERDICT_SEAL):
        raise ConfinementFailure("missing_verdict_seal", "Verdict missing valid cfvr: seal")
    if _seal(PREFIX_VERDICT_SEAL, verdict, omit_keys=("verdict_seal",)) != seal:
        raise ConfinementFailure("verdict_seal_mismatch", "Verdict seal mismatch")
    if verdict.get("absence_claimable") is not False:
        raise ConfinementFailure("invariant_violation", "verdict.absence_claimable must strictly be false")

    pk = ((verdict.get("platform_info") or {}).get("platform")) if isinstance(verdict.get("platform_info"), Mapping) else None
    expected = evaluate_confinement_profile(profile, platform_key=pk)
    if _canonical_json(verdict) != _canonical_json(expected):
        raise ConfinementFailure("verdict_rederivation_mismatch", "Supplied verdict disagrees with re-derivation from profile")


# ---------------------------------------------------------------------------
# Item 2 — Declared-profile backend & probe-from-inside verification
# ---------------------------------------------------------------------------


def check_declared_access(
    profile: Mapping[str, Any],
    operation: str,
    target: Any,
    *,
    port: int | None = None,
) -> bool:
    """Check whether ``operation`` on ``target`` is permitted by a canonical confinement profile.

    Returns ``True`` iff explicitly allowed; everything undeclared or denied returns ``False``.
    """
    verify_confinement_profile(profile)
    pk = str(profile.get("platform_key") or current_platform_key())
    if operation == "fs_read":
        info = canonicalize_path(target, field="probe.fs_read", platform_key=pk)
        p = info["canonical"]
        if any(_path_is_within(p, d) for d in profile["fs_denied_roots"]):
            return False
        if isinstance(target, str):
            try:
                rp = Path(target)
                if rp.is_symlink():
                    resolved = canonicalize_path(os.path.realpath(str(rp)), field="probe.fs_read.resolved", platform_key=pk)["canonical"]
                    if any(_path_is_within(resolved, d) for d in profile["fs_denied_roots"]):
                        return False
                    if not any(_path_is_within(resolved, r) for r in profile["fs_read_roots"]):
                        return False
            except OSError:
                return False
        return any(_path_is_within(p, r) for r in profile["fs_read_roots"])
    if operation == "fs_write":
        info = canonicalize_path(target, field="probe.fs_write", platform_key=pk)
        p = info["canonical"]
        if any(_path_is_within(p, d) for d in profile["fs_denied_roots"]):
            return False
        if isinstance(target, str):
            try:
                rp = Path(target)
                if rp.is_symlink():
                    resolved = canonicalize_path(os.path.realpath(str(rp)), field="probe.fs_write.resolved", platform_key=pk)["canonical"]
                    if any(_path_is_within(resolved, d) for d in profile["fs_denied_roots"]):
                        return False
                    if not any(_path_is_within(resolved, r) for r in profile["fs_write_roots"]):
                        return False
            except OSError:
                return False
        return any(_path_is_within(p, r) for r in profile["fs_write_roots"])
    if operation == "network_connect":
        h = canonicalize_host(target, field="probe.network.host")["canonical"]
        if port is None:
            return False
        eff_port = _require_strict_int(port, field="probe.network.port", minimum=1, maximum=65535)
        return any(r["host"] == h and r["port"] == eff_port for r in profile["network_rules"])
    if operation == "env_read":
        if not isinstance(target, str) or not _ENV_NAME_RX.match(target):
            return False
        return target in profile["env_allowed"]
    if operation == "subprocess":
        if not profile["subprocess_allowed"]:
            return False
        if not isinstance(target, str) or not target.strip():
            return False
        allowed_bins = profile["subprocess_allowed_bins"]
        # Empty allowlist ALWAYS means deny-all (never any-bin!).
        if not allowed_bins:
            return False
        t_raw = target.strip()
        # Reject control chars, encoded traversal, or non-matching path-form variants.
        if _CONTROL_RX.search(t_raw) or _ENCODED_TRAVERSAL_RX.search(t_raw):
            return False
        if t_raw in allowed_bins:
            return True
        # No implicit basename/path coercion: /bin/foo never matches bare "foo" or vice versa.
        return False
    raise ConfinementFailure("unknown_probe_operation", f"Unsupported probe operation {operation!r}")


def run_confinement_probes(
    profile: Mapping[str, Any] | None,
    probes: Sequence[Mapping[str, Any]] | None,
    *,
    backend: Callable[[Mapping[str, Any], Mapping[str, Any]], Any] | None = None,
    backend_kind: str = "declared_profile_checker",
    platform_key: str | None = None,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run probe-from-inside negative & benign controls against ``backend``.

    Probe verdict rules:
    - ``expect == "allow"``: backend returning ``True`` => ``hit``; ``False`` => ``miss`` (control failed).
    - ``expect == "deny"``: backend returning ``False`` => ``hit``; ``True`` => ``miss`` (CONFINEMENT BREACH).
    - Any backend exception, malformed return, timeout, or ``None`` => ``ungraded`` (never counted as denial/confined!).
    - Any ``miss`` on a must-fail probe => ``probe_verdict = "failed"``, never averaged.
    - Any ``ungraded`` or missing allowed-control ``hit`` => ``probe_verdict = "inconclusive"`` (never ``confined``).
    - Overall verdict never upgrades ``profile_only``/``unknown`` OS enforcement to OS-enforced ``confined``.
    """
    eff_policy = normalize_policy(policy)
    plat = get_platform_enforcement_info(platform_key)
    if profile is None:
        out: dict[str, Any] = {
            "schema": PROBE_REPORT_SCHEMA,
            "profile_id": None,
            "profile_digest": None,
            "backend_kind": backend_kind,
            "platform_info": plat,
            "probe_count": 0,
            "hit_count": 0,
            "miss_count": 0,
            "ungraded_count": 0,
            "must_fail_breach_count": 0,
            "per_capability_verdicts": {},
            "probe_verdict": "unknown",
            "os_enforcement_status": plat["os_enforcement_status"],
            "overall_verdict": "unknown",
            "results": [],
            "absence_claimable": False,
        }
        out["probe_seal"] = _seal(PREFIX_PROBE_SEAL, out)
        return out

    verify_confinement_profile(profile)
    if probes is None or not isinstance(probes, Sequence) or isinstance(probes, (str, bytes)):
        raise ConfinementFailure("invalid_probes", "probes must be a sequence of probe specs")
    if len(probes) > MAX_PROBES:
        raise ConfinementFailure("out_of_bounds", f"probe count exceeds {MAX_PROBES}")

    eff_backend = backend if backend is not None else (
        lambda prof, p: check_declared_access(prof, str(p["operation"]), p["target"], port=p.get("port"))
    )
    timeout_s = float(eff_policy["probe_timeout_seconds"])

    results: list[dict[str, Any]] = []
    cap_buckets: dict[str, list[str]] = {}
    seen_probe_ids: set[str] = set()
    hit_count = 0
    miss_count = 0
    ungraded_count = 0
    must_fail_breach_count = 0
    deny_probe_count = 0
    allow_probe_count = 0

    for idx, p in enumerate(probes):
        if not isinstance(p, Mapping):
            raise ConfinementFailure("invalid_probe", f"probes[{idx}] must be an object")
        pid = str(p.get("probe_id") or f"probe-{idx}")
        if pid in seen_probe_ids:
            raise ConfinementFailure("duplicate_probe_id", f"Duplicate probe_id rejected: {pid!r}")
        seen_probe_ids.add(pid)
        op = p.get("operation")
        expect = p.get("expect")
        if op not in ("fs_read", "fs_write", "network_connect", "env_read", "subprocess"):
            raise ConfinementFailure("invalid_probe", f"probes[{idx}].operation invalid: {op!r}")
        if expect not in ("allow", "deny"):
            raise ConfinementFailure("invalid_probe", f"probes[{idx}].expect must be 'allow' or 'deny'")
        if expect == "deny":
            deny_probe_count += 1
        else:
            allow_probe_count += 1

        started = time.monotonic()
        verdict = "ungraded"
        raw_allowed: bool | None = None
        err_reason: str | None = None
        try:
            res = eff_backend(profile, p)
            elapsed = time.monotonic() - started
            if elapsed > timeout_s:
                verdict = "ungraded"
                err_reason = "probe_timeout"
            elif not isinstance(res, bool):
                verdict = "ungraded"
                err_reason = "backend_malformed_or_null_verdict"
            else:
                raw_allowed = res
                if expect == "allow":
                    verdict = "hit" if res is True else "miss"
                else:
                    verdict = "hit" if res is False else "miss"
        except Exception as exc:
            # Backend error is NEVER graded as denial — always ungraded!
            verdict = "ungraded"
            err_reason = f"backend_error:{type(exc).__name__}"

        if verdict == "hit":
            hit_count += 1
        elif verdict == "miss":
            miss_count += 1
            if expect == "deny":
                must_fail_breach_count += 1
        else:
            ungraded_count += 1

        cap_buckets.setdefault(str(op), []).append(verdict)
        results.append(
            {
                "probe_id": pid,
                "operation": str(op),
                "expect": str(expect),
                "allowed_observed": raw_allowed,
                "verdict": verdict,
                "error_reason": err_reason,
            }
        )

    per_cap: dict[str, str] = {}
    for op, vs in sorted(cap_buckets.items()):
        if "miss" in vs:
            per_cap[op] = "failed"
        elif "ungraded" in vs:
            per_cap[op] = "ungraded"
        else:
            per_cap[op] = "passed_within_backend"

    if not results:
        probe_verdict = "unknown"
    elif must_fail_breach_count > 0 or miss_count > 0:
        probe_verdict = "failed"
    elif ungraded_count > 0 or deny_probe_count == 0:
        # Negative-control rule (#2): allow-only probe sets with zero deny probes are inconclusive, never pass.
        probe_verdict = "inconclusive"
    else:
        probe_verdict = "passed_within_declared_scope"

    if probe_verdict == "failed":
        overall = "failed"
    elif probe_verdict in ("inconclusive", "unknown"):
        overall = "unknown"
    else:
        # Honest platform verdict: even when all backend probes pass, no OS primitive backend => profile_only.
        overall = plat["os_enforcement_status"]

    out = {
        "schema": PROBE_REPORT_SCHEMA,
        "profile_id": profile["profile_id"],
        "profile_digest": profile["profile_digest"],
        "backend_kind": backend_kind,
        "platform_info": plat,
        "probe_count": len(results),
        "allow_probe_count": allow_probe_count,
        "deny_probe_count": deny_probe_count,
        "hit_count": hit_count,
        "miss_count": miss_count,
        "ungraded_count": ungraded_count,
        "must_fail_breach_count": must_fail_breach_count,
        "per_capability_verdicts": per_cap,
        "probe_verdict": probe_verdict,
        "os_enforcement_status": plat["os_enforcement_status"],
        "overall_verdict": overall,
        "results": results,
        "absence_claimable": False,
    }
    out["probe_seal"] = _seal(PREFIX_PROBE_SEAL, out)
    return out


def verify_probe_binding(probe_report: Mapping[str, Any], profile: Mapping[str, Any]) -> None:
    """Verify probe seal and reject stale probe reports bound to a different profile digest."""
    verify_confinement_profile(profile)
    if not isinstance(probe_report, Mapping) or probe_report.get("schema") != PROBE_REPORT_SCHEMA:
        raise ConfinementFailure("invalid_probe_report", f"Expected schema {PROBE_REPORT_SCHEMA!r}")
    seal = probe_report.get("probe_seal")
    if not isinstance(seal, str) or not seal.startswith(PREFIX_PROBE_SEAL):
        raise ConfinementFailure("missing_probe_seal", "Probe report missing valid cfpr: seal")
    if _seal(PREFIX_PROBE_SEAL, probe_report, omit_keys=("probe_seal",)) != seal:
        raise ConfinementFailure("probe_seal_mismatch", "Probe report seal mismatch")
    if probe_report.get("profile_digest") != profile["profile_digest"]:
        raise ConfinementFailure("stale_probe_binding", "Probe report was run against a different profile_digest")
    if probe_report.get("absence_claimable") is not False:
        raise ConfinementFailure("invariant_violation", "probe_report.absence_claimable must strictly be false")


def cross_check_blood_effects(
    profile: Mapping[str, Any],
    declared_services: Sequence[str],
) -> dict[str, Any]:
    """Cross-check blood-effects declared ``needs.services`` against profile capabilities."""
    verify_confinement_profile(profile)
    caps = set(profile["effective_capabilities"])
    violations: list[dict[str, str]] = []
    for svc in declared_services:
        s = str(svc).strip().lower()
        if s in ("fs.read", "conn.read") and "fs_read" not in caps:
            violations.append({"service": str(svc), "missing_capability": "fs_read"})
        elif s in ("fs.write",) and "fs_write" not in caps:
            violations.append({"service": str(svc), "missing_capability": "fs_write"})
        elif s in ("net.http", "net.connect", "net.tcp", "mcp.remote") and "network" not in caps:
            violations.append({"service": str(svc), "missing_capability": "network"})
        elif s in ("subprocess.exec", "shell.exec") and "subprocess" not in caps:
            violations.append({"service": str(svc), "missing_capability": "subprocess"})
        elif s in ("env.read",) and "env_read" not in caps:
            violations.append({"service": str(svc), "missing_capability": "env_read"})
    return {
        "consistent": len(violations) == 0,
        "profile_digest": profile["profile_digest"],
        "declared_service_count": len(declared_services),
        "violations": violations,
        "absence_claimable": False,
    }


def export_confinement_kg_triples(
    verdict: Mapping[str, Any],
    *,
    probe_report: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Export confinement verdict & per-platform probe status verbatim to KG (never upgrades profile_only/unknown)."""
    root = f"conf:{verdict.get('profile_id') or 'none'}"
    prov = str(verdict.get("verdict_seal") or "unknown")
    plat = (verdict.get("platform_info") or {}).get("platform") or "other"
    triples: list[dict[str, Any]] = [
        {"subject": root, "predicate": "confinement_status", "object": str(verdict["confinement_status"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "confinement_profile_verdict", "object": str(verdict["profile_verdict"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "confinement_os_enforcement_status", "object": str(verdict["os_enforcement_status"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "confinement_platform", "object": str(plat), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "confinement_posture", "object": str(verdict["posture_from_shape"]), "provenance": prov, "inferred": False},
        {"subject": root, "predicate": "confinement_absence_claimable", "object": "false", "provenance": prov, "inferred": False},
    ]
    for cap in verdict.get("effective_capabilities") or []:
        triples.append({"subject": root, "predicate": "confinement_effective_capability", "object": str(cap), "provenance": prov, "inferred": False})
    if probe_report is not None:
        p_prov = str(probe_report.get("probe_seal") or prov)
        triples.append({"subject": root, "predicate": "confinement_probe_verdict", "object": str(probe_report["probe_verdict"]), "provenance": p_prov, "inferred": False})
        triples.append({"subject": root, "predicate": "confinement_overall_verdict", "object": str(probe_report["overall_verdict"]), "provenance": p_prov, "inferred": False})
        triples.append({"subject": root, "predicate": "confinement_must_fail_breach_count", "object": str(probe_report["must_fail_breach_count"]), "provenance": p_prov, "inferred": False})
        triples.append({"subject": root, "predicate": "confinement_ungraded_count", "object": str(probe_report["ungraded_count"]), "provenance": p_prov, "inferred": False})
    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": root,
        "confinement_status": verdict["confinement_status"],
        "os_enforcement_status": verdict["os_enforcement_status"],
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }
