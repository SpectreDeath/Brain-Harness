"""Pure-stdlib listening-port exposure audit with LAN-trust honesty (t3os #6).

Original stdlib implementation inspired by the *concept* of listening-port
exposure auditing, LAN-trust honesty (trusting private addresses in an office or
dorm exposes peers), container/proxy firewall bypass detection, explicit public
allowlisting, and control-plane/screen port auth-shape inventorying
(``t3os-mining-2026-12-27.md`` #6 — no code copied, no OS firewall/nftables
config, live probing, toolchain, or external dependency adopted; manifests
parsed as inert JSON data and never executed):

- Listener inventory as sealed data (``pels:`` / ``pein:``): port, bind address
  & derived bind shape (``loopback`` / ``lan`` / ``tailnet`` / ``all_addresses``
  / ``public`` / ``unknown``), owner label, declared intent, published-via
  shape (``host`` / ``docker`` / ``container`` / ``reverse_proxy`` /
  ``unknown``), and optional control-plane auth shape. Exposure verdict is
  derived strictly from bind shape — ``local``/``private`` labels are
  overridden by ``all_addresses`` or ``public`` binds and contradictions are
  named.
- Reachability table derived per source class (``internet``, ``lan``,
  ``tailnet``, ``loopback_only``): LAN-reachable NEVER reads ``private`` or
  ``safe``, and a shared-network caveat is explicitly named whenever LAN trust
  is declared.
- Public exposure only via explicit ``public_allowlist``; an empty allowlist
  is deny-all for the ``internet`` class. A listener not in inventory reads
  ``unknown_exposure``, NEVER ``absent``.
- Container/proxy-published ports (``docker``, ``container``,
  ``reverse_proxy``) are flagged as bypassing host firewall assumptions;
  declared firewall coverage (``pefw:``) is re-derived against the full
  listener set and coverage gaps are named.
- Control-plane/screen ports are inventoried with auth shape (``key_only``,
  ``pairing``, ``shared_password``, ``none``, ``unknown``); shared-credential,
  none, or unknown auth is flagged elevated (and blocks when exposed beyond
  loopback).
- Policy floors block unknown keys at every level; ``null`` policy resolves to
  bounded ``DEFAULT_POLICY`` (never weaker); strict types reject string-bools,
  bool-as-int, floats/NaN/Infinity, negative/zero/huge ints (``10**400``), and
  wrong timestamp/id types.
- Unkeyed SHA-256 seals (``pepl:`` / ``pels:`` / ``pein:`` / ``pefw:`` /
  ``peev:``) are tamper-evident checksums, not keyed cryptographic signatures.
  Source re-derivation rejects even consistently re-sealed disagreements when
  source records are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple. Offline declared/observed records only — no live
  socket scanning or firewall mutation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "port_exposure_audit.policy/1"
LISTENER_SCHEMA = "port_exposure_audit.listener/1"
INVENTORY_SCHEMA = "port_exposure_audit.inventory/1"
FIREWALL_SCHEMA = "port_exposure_audit.firewall/1"
EVALUATION_SCHEMA = "port_exposure_audit.evaluation/1"
KG_TRIPLES_SCHEMA = "port_exposure_audit.kg_triples/1"

POLICY_SEAL_PREFIX = "pepl:"
LISTENER_SEAL_PREFIX = "pels:"
INVENTORY_SEAL_PREFIX = "pein:"
FIREWALL_SEAL_PREFIX = "pefw:"
EVAL_SEAL_PREFIX = "peev:"

WIRED_SURFACES: tuple[str, ...] = (
    "confinement",
    "steering_inbox",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_socket_probe",
    "live_nftables_enforcer",
    "live_docker_daemon_inspector",
    "live_tailnet_peer_probe",
)

SOURCE_CLASSES: tuple[str, ...] = (
    "internet",
    "lan",
    "tailnet",
    "loopback_only",
)
BIND_SHAPES: frozenset[str] = frozenset(
    {
        "loopback",
        "lan",
        "tailnet",
        "all_addresses",
        "public",
        "unknown",
    }
)
PUBLISHED_VIA_KINDS: frozenset[str] = frozenset(
    {
        "host",
        "docker",
        "container",
        "reverse_proxy",
        "unknown",
    }
)
CONTAINER_PROXY_KINDS: frozenset[str] = frozenset({"docker", "container", "reverse_proxy"})
FIREWALL_MODES: frozenset[str] = frozenset(
    {
        "deny_internet_trust_lan",
        "deny_all_except_allowlist",
        "host_ufw_only",
        "nftables_container_aware",
        "none",
        "unknown",
    }
)
AUTH_SHAPES: frozenset[str] = frozenset(
    {
        "key_only",
        "pairing",
        "shared_password",
        "none",
        "unknown",
    }
)
ELEVATED_AUTH_SHAPES: frozenset[str] = frozenset({"shared_password", "none", "unknown"})
CONTROL_PLANE_ROLES: frozenset[str] = frozenset(
    {
        "control_plane",
        "screen",
        "admin",
        "agent_control",
        "agent_screen",
        "rpc",
        "gateway",
        "dashboard",
        "control",
        "vnc",
        "rdp",
        "ssh",
        "console",
        "remote_desktop",
        "kvm",
        "tty",
        "xterm",
        "shell",
        "gui",
        "bastion",
        "cockpit",
        "management",
        "mgmt",
        "operator",
        "telnet",
        "winrm",
        "spice",
        "x11",
        "guacamole",
        "nomachine",
        "anydesk",
        "teamviewer",
        "webconsole",
        "serial_console",
        "bmc",
        "ipmi",
        "ilo",
        "idrac",
    }
)
_CONTROL_PLANE_ROLE_TOKENS: frozenset[str] = frozenset(
    {
        "control",
        "screen",
        "admin",
        "rpc",
        "gateway",
        "dashboard",
        "vnc",
        "rdp",
        "ssh",
        "console",
        "kvm",
        "tty",
        "xterm",
        "shell",
        "gui",
        "bastion",
        "cockpit",
        "management",
        "mgmt",
        "operator",
        "telnet",
        "winrm",
        "spice",
        "x11",
        "guacamole",
        "nomachine",
        "anydesk",
        "teamviewer",
        "webconsole",
        "bmc",
        "ipmi",
        "ilo",
        "idrac",
    }
)
_CONTROL_PLANE_ROLE_COMPOUNDS: frozenset[str] = frozenset(
    {
        "controlplane",
        "agentscreen",
        "agentcontrol",
        "remotedesktop",
        "remotecontrol",
        "webconsole",
        "serialconsole",
        "adminconsole",
        "controlpanel",
        "vncserver",
        "sshdaemon",
        "rdpserver",
    }
)
_ROLE_SPLIT_RX = re.compile(r"[\s_\-/]+")


def _is_control_plane_role(role: str | None) -> bool:
    """Detect control-plane and remote-control roles by normalized token shape."""
    if not isinstance(role, str) or not role.strip():
        return False
    low = role.strip().lower()
    if low in CONTROL_PLANE_ROLES or _norm_key(low) in _CONTROL_PLANE_ROLE_COMPOUNDS:
        return True
    tokens = [re.sub(r"[^a-z0-9]", "", t) for t in _ROLE_SPLIT_RX.split(low)]
    if any(tok in _CONTROL_PLANE_ROLE_TOKENS for tok in tokens if tok):
        return True
    if any(
        tokens[i : i + 2] in (["remote", "desktop"], ["remote", "control"], ["control", "plane"], ["serial", "console"])
        for i in range(max(0, len(tokens) - 1))
    ):
        return True
    return False
EXPOSURE_CLASSES: frozenset[str] = frozenset(
    {
        "loopback_only",
        "tailnet_exposed",
        "lan_exposed",
        "public_allowlisted",
        "public_unallowlisted",
        "firewall_bypass_exposed",
        "unknown_exposure",
    }
)
VERDICTS: frozenset[str] = frozenset(
    {
        "exposure_allowlisted_verified",
        "lan_trust_exposure_noted",
        "unknown_incomplete",
        "blocked_exposure_violation",
    }
)
FRESHNESS_STATES: frozenset[str] = frozenset({"current", "stale", "unknown"})

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "local",
        "private",
        "loopback",
        "internal",
        "closed",
        "isolated",
        "hardened",
        "secure",
        "protected",
        "strong",
        "valid",
        "ok",
        "compliant",
        "restricted",
        "allowlisted",
        "absent",
    }
)
LOCAL_PRIVATE_CLAIMS: frozenset[str] = frozenset({"local", "private", "loopback", "internal", "localhost", "isolated", "safe"})
STRONG_AUTH_CLAIMS: frozenset[str] = frozenset({"strong", "keyonly", "key_only", "pairing", "hardened", "safe", "secure", "verified", "mfa"})
SHARED_PASSWORD_ALIASES: frozenset[str] = frozenset(
    {
        "shared_password",
        "shared-password",
        "sharedpassword",
        "shared_credential",
        "shared_credentials",
        "shared_secret",
        "shared_token",
        "static_password",
        "default_password",
        "password",
    }
)

# Tailscale / RFC 6598 CGNAT & ULA ranges, plus explicit RFC 1918 / ULA LAN ranges
# (Python's ip.is_private includes RFC 5737 TEST-NET ranges used in offline fixtures!).
_TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
_TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
_LAN_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)
_DOC_PUBLIC_NETS = (
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("2001:db8::/32"),
)

PORT_EXPOSURE_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (pepl:/pels:/pein:/pefw:/peev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Listener observations, inventory entries, firewall coverage declarations, and control-plane auth shapes are provenance claims, not live kernel/socket attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, projection, and KG triple; uninventoried listeners, unknown bind shapes, and unobserved inventory entries never read safe, private, or absent.",
    "Pure-stdlib offline declared/observed record audit only (manifests parsed, never executed); no firewall/nftables adoption or live probing. live_socket_probe, live_nftables_enforcer, live_docker_daemon_inspector, and live_tailnet_peer_probe are de-scoped pending a separate bounds decision.",
    "LAN-trust (trusting private addresses in an office/dorm/shared network) is explicitly modeled as peer exposure with shared_network_caveat=true, never safety or privacy (lan_safe_claim_allowed=false).",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "max_listeners and max_inventory_entries are bounded to [1, 256], max_allowlist_ports to [0, 128], and max_record_age_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_POLICY_SEAL_RX = re.compile(r"^pepl:[0-9a-f]{64}$")
_LISTENER_SEAL_RX = re.compile(r"^pels:[0-9a-f]{64}$")
_INVENTORY_SEAL_RX = re.compile(r"^pein:[0-9a-f]{64}$")
_FIREWALL_SEAL_RX = re.compile(r"^pefw:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^peev:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
PORT_MIN = 1
PORT_MAX = 65_535
MAX_LISTENERS_FLOOR = 1
MAX_LISTENERS_CEILING = 256
MAX_INVENTORY_FLOOR = 1
MAX_INVENTORY_CEILING = 256
MAX_ALLOWLIST_FLOOR = 0
MAX_ALLOWLIST_CEILING = 128
MAX_AGE_FLOOR = 60
MAX_AGE_CEILING = 604_800

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_unallowlisted_public_port",
    "allow_empty_allowlist_public_exposure",
    "allow_container_firewall_bypass",
    "allow_lan_reachable_as_safe",
    "allow_uninventoried_as_absent",
    "allow_unknown_as_safe",
    "allow_shared_password_as_strong",
    "allow_all_addresses_as_local",
    "allow_stale_as_current",
    "allow_subset_as_whole",
    "skip_listener_seal",
    "skip_firewall_seal",
    "skip_inventory_seal",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_unallowlisted_public_port": False,
    "allow_empty_allowlist_public_exposure": False,
    "allow_container_firewall_bypass": False,
    "allow_lan_reachable_as_safe": False,
    "allow_uninventoried_as_absent": False,
    "allow_unknown_as_safe": False,
    "allow_shared_password_as_strong": False,
    "allow_all_addresses_as_local": False,
    "allow_stale_as_current": False,
    "allow_subset_as_whole": False,
    "skip_listener_seal": False,
    "skip_firewall_seal": False,
    "skip_inventory_seal": False,
    "trust_label": False,
    "max_listeners": 128,
    "max_inventory_entries": 128,
    "max_allowlist_ports": 64,
    "max_record_age_seconds": 86_400,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_LISTENER_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "listener_id",
        "node_id",
        "port",
        "protocol",
        "bind_address",
        "owner_label",
        "declared_intent",
        "published_via",
        "is_control_plane",
        "recorded_at_utc",
        "listener_seal",
    }
)
ALLOWED_LISTENER_INPUT_KEYS: frozenset[str] = REQUIRED_LISTENER_KEYS | frozenset(
    {
        "declared_bind_shape",
        "declared_label",
        "role",
        "auth_shape",
        "declared_auth_label",
    }
)

REQUIRED_INVENTORY_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "entry_id",
        "node_id",
        "port",
        "protocol",
        "expected_bind_shape",
        "owner_label",
        "declared_intent",
        "is_control_plane",
        "inventory_seal",
    }
)
ALLOWED_INVENTORY_INPUT_KEYS: frozenset[str] = REQUIRED_INVENTORY_KEYS | frozenset(
    {
        "role",
        "expected_auth_shape",
    }
)

REQUIRED_FIREWALL_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "firewall_id",
        "node_id",
        "mode",
        "trusts_lan",
        "covers_container_published",
        "covered_ports",
        "public_allowlist",
        "recorded_at_utc",
        "firewall_seal",
    }
)
ALLOWED_FIREWALL_INPUT_KEYS: frozenset[str] = REQUIRED_FIREWALL_KEYS | frozenset({"declared_label"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "listener_count",
        "inventory_count",
        "loopback_only_count",
        "tailnet_exposed_count",
        "lan_exposed_count",
        "public_allowlisted_count",
        "public_unallowlisted_count",
        "firewall_bypass_count",
        "unknown_exposure_count",
        "uninventoried_listener_count",
        "unobserved_inventory_count",
        "uncovered_listener_count",
        "container_published_count",
        "control_plane_port_count",
        "elevated_auth_port_count",
        "duplicate_listener_count",
        "duplicate_socket_count",
        "unique_socket_count",
        "inventory_bind_drift_count",
        "duplicate_inventory_count",
        "unsealed_record_count",
        "dropped_listener_count",
        "dropped_inventory_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "node_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "partial",
        "status_freshness",
        "is_stale",
        "firewall_mode",
        "firewall_sealed",
        "lan_trust_declared",
        "lan_safe_claim_allowed",
        "shared_network_caveat",
        "public_allowlist",
        "public_allowlist_empty_deny_all",
        "covers_container_published",
        "uncovered_listener_ports",
        "container_bypass_ports",
        "uninventoried_listener_ports",
        "unobserved_inventory_ports",
        "listener_audits",
        "reachability_table",
        "control_plane_inventory",
        "denominator",
        "caveats",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "refusals",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "wired_surfaces",
        "de_scoped_surfaces",
        "unwired_surfaces_status",
        "limitations",
        "offline_declared_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)

PROTOCOLS: frozenset[str] = frozenset({"tcp", "udp"})


class PortExposureFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, duplicate, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise PortExposureFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise PortExposureFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise PortExposureFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise PortExposureFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise PortExposureFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise PortExposureFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except PortExposureFailure:
        raise
    except Exception as exc:
        raise PortExposureFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise PortExposureFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise PortExposureFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise PortExposureFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise PortExposureFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise PortExposureFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_text_req(val: Any, field: str, *, max_len: int = 160) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise PortExposureFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise PortExposureFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 160) -> str | None:
    if val is None:
        return None
    return _check_text_req(val, field, max_len=max_len)


def _check_port_list(val: Any, field: str, *, max_items: int) -> list[int]:
    if isinstance(val, (str, bytes)) or not isinstance(val, Sequence):
        raise PortExposureFailure("type_error", f"{field} must be a sequence of strict int ports")
    if len(val) > max_items:
        raise PortExposureFailure("out_of_bounds", f"{field} exceeds max {max_items} ports")
    ports: set[int] = set()
    for idx, item in enumerate(val):
        ports.add(_require_strict_int(item, f"{field}[{idx}]", lo=PORT_MIN, hi=PORT_MAX))
    return sorted(ports)


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise PortExposureFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise PortExposureFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def classify_bind_shape(bind_address: str | None) -> str:
    """Derive bind shape strictly from bind address string (IPv4-mapped IPv6 normalized)."""
    if not isinstance(bind_address, str):
        return "unknown"
    raw = bind_address.strip().lower()
    if not raw or raw == "unknown":
        return "unknown"
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1].strip()
    if raw in ("*", "any", "all", "0.0.0.0", "::", "0:0:0:0:0:0:0:0"):
        return "all_addresses"
    if raw in ("localhost", "ip6-localhost"):
        return "loopback"
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return "unknown"
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_unspecified:
        return "all_addresses"
    if ip.is_loopback:
        return "loopback"
    if (isinstance(ip, ipaddress.IPv4Address) and ip in _TAILNET_V4) or (
        isinstance(ip, ipaddress.IPv6Address) and ip in _TAILNET_V6
    ):
        return "tailnet"
    if any(ip in net for net in _DOC_PUBLIC_NETS if ip.version == net.version):
        return "public"
    if any(ip in net for net in _LAN_NETS if ip.version == net.version):
        return "lan"
    if ip.is_global:
        return "public"
    if ip.is_private or ip.is_link_local:
        return "lan"
    return "unknown"


def _normalize_auth_shape(raw: str | None) -> str:
    if raw is None:
        return "unknown"
    norm = raw.strip().lower().replace("-", "_")
    if norm in AUTH_SHAPES:
        return norm
    if norm in SHARED_PASSWORD_ALIASES or _norm_key(norm) in SHARED_PASSWORD_ALIASES:
        return "shared_password"
    if norm in ("ssh_key", "pubkey", "mtls", "client_cert"):
        return "key_only"
    if norm in ("device_pairing", "otp_pairing", "pair_code"):
        return "pairing"
    if norm in ("unauthenticated", "open", "no_auth", "anonymous"):
        return "none"
    return "unknown"


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_listener_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "listener_seal"}
    return f"{LISTENER_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_inventory_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "inventory_seal"}
    return f"{INVENTORY_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_firewall_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "firewall_seal"}
    return f"{FIREWALL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves to bounded DEFAULT_POLICY (never weaker)."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise PortExposureFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise PortExposureFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise PortExposureFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise PortExposureFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise PortExposureFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k == "max_listeners":
            if v is None:
                raise PortExposureFailure("null_policy_field", "policy.max_listeners cannot be null")
            out[k] = _require_strict_int(v, "policy.max_listeners", lo=MAX_LISTENERS_FLOOR, hi=MAX_LISTENERS_CEILING)
        elif k == "max_inventory_entries":
            if v is None:
                raise PortExposureFailure("null_policy_field", "policy.max_inventory_entries cannot be null")
            out[k] = _require_strict_int(v, "policy.max_inventory_entries", lo=MAX_INVENTORY_FLOOR, hi=MAX_INVENTORY_CEILING)
        elif k == "max_allowlist_ports":
            if v is None:
                raise PortExposureFailure("null_policy_field", "policy.max_allowlist_ports cannot be null")
            out[k] = _require_strict_int(v, "policy.max_allowlist_ports", lo=MAX_ALLOWLIST_FLOOR, hi=MAX_ALLOWLIST_CEILING)
        elif k == "max_record_age_seconds":
            if v is None:
                raise PortExposureFailure("null_policy_field", "policy.max_record_age_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_record_age_seconds", lo=MAX_AGE_FLOOR, hi=MAX_AGE_CEILING)
    return out


def build_listener_record(
    *,
    listener_id: str,
    node_id: str,
    port: int,
    bind_address: str,
    owner_label: str,
    declared_intent: str,
    recorded_at_utc: str,
    protocol: str = "tcp",
    published_via: str = "host",
    is_control_plane: bool = False,
    declared_bind_shape: str | None = None,
    declared_label: str | None = None,
    role: str | None = None,
    auth_shape: str | None = None,
    declared_auth_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal an observed listening-port record."""
    parse_iso_utc(recorded_at_utc, "listener.recorded_at_utc")
    proto = _check_text_req(protocol, "listener.protocol", max_len=16).lower()
    if proto not in PROTOCOLS:
        raise PortExposureFailure("invalid_protocol", f"listener.protocol must be one of {sorted(PROTOCOLS)}")
    pv_raw = _check_text_req(published_via, "listener.published_via", max_len=32).lower()
    pv = pv_raw if pv_raw in PUBLISHED_VIA_KINDS else "unknown"
    rec: dict[str, Any] = {
        "schema": LISTENER_SCHEMA,
        "listener_id": _check_clean_id(listener_id, "listener.listener_id"),
        "node_id": _check_clean_id(node_id, "listener.node_id"),
        "port": _require_strict_int(port, "listener.port", lo=PORT_MIN, hi=PORT_MAX),
        "protocol": proto,
        "bind_address": _check_text_req(bind_address, "listener.bind_address", max_len=64),
        "owner_label": _check_text_req(owner_label, "listener.owner_label", max_len=96),
        "declared_intent": _check_text_req(declared_intent, "listener.declared_intent", max_len=128),
        "published_via": pv,
        "is_control_plane": _require_strict_bool(is_control_plane, "listener.is_control_plane"),
        "recorded_at_utc": recorded_at_utc,
    }
    if declared_bind_shape is not None:
        rec["declared_bind_shape"] = _check_text_req(declared_bind_shape, "listener.declared_bind_shape", max_len=32)
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "listener.declared_label", max_len=128)
    if role is not None:
        rec["role"] = _check_text_req(role, "listener.role", max_len=64)
    if auth_shape is not None:
        rec["auth_shape"] = _check_text_req(auth_shape, "listener.auth_shape", max_len=64)
    if declared_auth_label is not None:
        rec["declared_auth_label"] = _check_text_req(declared_auth_label, "listener.declared_auth_label", max_len=64)
    rec["listener_seal"] = compute_listener_seal(rec)
    return rec


def build_inventory_entry(
    *,
    entry_id: str,
    node_id: str,
    port: int,
    expected_bind_shape: str,
    owner_label: str,
    declared_intent: str,
    protocol: str = "tcp",
    is_control_plane: bool = False,
    role: str | None = None,
    expected_auth_shape: str | None = None,
) -> dict[str, Any]:
    """Build and seal a declared listener inventory entry."""
    proto = _check_text_req(protocol, "inventory.protocol", max_len=16).lower()
    if proto not in PROTOCOLS:
        raise PortExposureFailure("invalid_protocol", f"inventory.protocol must be one of {sorted(PROTOCOLS)}")
    bs_raw = _check_text_req(expected_bind_shape, "inventory.expected_bind_shape", max_len=32).lower()
    bs = bs_raw if bs_raw in BIND_SHAPES else "unknown"
    rec: dict[str, Any] = {
        "schema": INVENTORY_SCHEMA,
        "entry_id": _check_clean_id(entry_id, "inventory.entry_id"),
        "node_id": _check_clean_id(node_id, "inventory.node_id"),
        "port": _require_strict_int(port, "inventory.port", lo=PORT_MIN, hi=PORT_MAX),
        "protocol": proto,
        "expected_bind_shape": bs,
        "owner_label": _check_text_req(owner_label, "inventory.owner_label", max_len=96),
        "declared_intent": _check_text_req(declared_intent, "inventory.declared_intent", max_len=128),
        "is_control_plane": _require_strict_bool(is_control_plane, "inventory.is_control_plane"),
    }
    if role is not None:
        rec["role"] = _check_text_req(role, "inventory.role", max_len=64)
    if expected_auth_shape is not None:
        rec["expected_auth_shape"] = _check_text_req(expected_auth_shape, "inventory.expected_auth_shape", max_len=64)
    rec["inventory_seal"] = compute_inventory_seal(rec)
    return rec


def build_firewall_record(
    *,
    firewall_id: str,
    node_id: str,
    mode: str,
    trusts_lan: bool,
    covers_container_published: bool,
    covered_ports: Sequence[int],
    public_allowlist: Sequence[int],
    recorded_at_utc: str,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal a declared firewall posture and explicit public allowlist record."""
    parse_iso_utc(recorded_at_utc, "firewall.recorded_at_utc")
    mode_raw = _check_text_req(mode, "firewall.mode", max_len=48).lower()
    mode_norm = mode_raw if mode_raw in FIREWALL_MODES else "unknown"
    rec: dict[str, Any] = {
        "schema": FIREWALL_SCHEMA,
        "firewall_id": _check_clean_id(firewall_id, "firewall.firewall_id"),
        "node_id": _check_clean_id(node_id, "firewall.node_id"),
        "mode": mode_norm,
        "trusts_lan": _require_strict_bool(trusts_lan, "firewall.trusts_lan"),
        "covers_container_published": _require_strict_bool(covers_container_published, "firewall.covers_container_published"),
        "covered_ports": _check_port_list(covered_ports, "firewall.covered_ports", max_items=MAX_LISTENERS_CEILING),
        "public_allowlist": _check_port_list(public_allowlist, "firewall.public_allowlist", max_items=MAX_ALLOWLIST_CEILING),
        "recorded_at_utc": recorded_at_utc,
    }
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "firewall.declared_label", max_len=128)
    rec["firewall_seal"] = compute_firewall_seal(rec)
    return rec


def _normalize_listener(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise PortExposureFailure("type_error", f"listeners[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_LISTENER_INPUT_KEYS)
    if unknown:
        raise PortExposureFailure("unknown_key", f"Unknown key(s) in listeners[{idx}]: {unknown}")
    missing = sorted((REQUIRED_LISTENER_KEYS - {"listener_seal"}) - set(raw.keys()))
    if missing:
        raise PortExposureFailure("missing_field", f"listeners[{idx}] missing field(s): {missing}")
    if raw["schema"] != LISTENER_SCHEMA:
        raise PortExposureFailure("invalid_schema", f"listeners[{idx}].schema must be {LISTENER_SCHEMA!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"listeners[{idx}].recorded_at_utc")
    proto = _check_text_req(raw["protocol"], f"listeners[{idx}].protocol", max_len=16).lower()
    if proto not in PROTOCOLS:
        raise PortExposureFailure("invalid_protocol", f"listeners[{idx}].protocol invalid: {proto!r}")
    pv_raw = _check_text_req(raw["published_via"], f"listeners[{idx}].published_via", max_len=32).lower()
    pv = pv_raw if pv_raw in PUBLISHED_VIA_KINDS else "unknown"
    seal = raw.get("listener_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _LISTENER_SEAL_RX.match(seal):
            raise PortExposureFailure("invalid_listener_seal", f"listeners[{idx}].listener_seal malformed")
        if compute_listener_seal(raw) != seal:
            raise PortExposureFailure("forged_listener_seal", f"listeners[{idx}].listener_seal mismatch")
        sealed = True
    return (
        {
            "listener_id": _check_clean_id(raw["listener_id"], f"listeners[{idx}].listener_id"),
            "node_id": _check_clean_id(raw["node_id"], f"listeners[{idx}].node_id"),
            "port": _require_strict_int(raw["port"], f"listeners[{idx}].port", lo=PORT_MIN, hi=PORT_MAX),
            "protocol": proto,
            "bind_address": _check_text_req(raw["bind_address"], f"listeners[{idx}].bind_address", max_len=64),
            "owner_label": _check_text_req(raw["owner_label"], f"listeners[{idx}].owner_label", max_len=96),
            "declared_intent": _check_text_req(raw["declared_intent"], f"listeners[{idx}].declared_intent", max_len=128),
            "published_via": pv,
            "is_control_plane": _require_strict_bool(raw["is_control_plane"], f"listeners[{idx}].is_control_plane"),
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_bind_shape": _check_text_opt(raw.get("declared_bind_shape"), f"listeners[{idx}].declared_bind_shape", max_len=32),
            "declared_label": _check_text_opt(raw.get("declared_label"), f"listeners[{idx}].declared_label", max_len=128),
            "role": _check_text_opt(raw.get("role"), f"listeners[{idx}].role", max_len=64),
            "auth_shape": _check_text_opt(raw.get("auth_shape"), f"listeners[{idx}].auth_shape", max_len=64),
            "declared_auth_label": _check_text_opt(raw.get("declared_auth_label"), f"listeners[{idx}].declared_auth_label", max_len=64),
            "listener_seal": seal,
        },
        sealed,
    )


def _listener_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["node_id"],
        obj["port"],
        obj["protocol"],
        obj["bind_address"],
        obj["owner_label"],
        obj["declared_intent"],
        obj["published_via"],
        obj["is_control_plane"],
        obj["recorded_at_utc"],
        obj["declared_bind_shape"],
        obj["declared_label"],
        obj["role"],
        obj["auth_shape"],
        obj["declared_auth_label"],
    )


def _normalize_inventory_entry(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise PortExposureFailure("type_error", f"inventory[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_INVENTORY_INPUT_KEYS)
    if unknown:
        raise PortExposureFailure("unknown_key", f"Unknown key(s) in inventory[{idx}]: {unknown}")
    missing = sorted((REQUIRED_INVENTORY_KEYS - {"inventory_seal"}) - set(raw.keys()))
    if missing:
        raise PortExposureFailure("missing_field", f"inventory[{idx}] missing field(s): {missing}")
    if raw["schema"] != INVENTORY_SCHEMA:
        raise PortExposureFailure("invalid_schema", f"inventory[{idx}].schema must be {INVENTORY_SCHEMA!r}")
    proto = _check_text_req(raw["protocol"], f"inventory[{idx}].protocol", max_len=16).lower()
    if proto not in PROTOCOLS:
        raise PortExposureFailure("invalid_protocol", f"inventory[{idx}].protocol invalid: {proto!r}")
    bs_raw = _check_text_req(raw["expected_bind_shape"], f"inventory[{idx}].expected_bind_shape", max_len=32).lower()
    bs = bs_raw if bs_raw in BIND_SHAPES else "unknown"
    seal = raw.get("inventory_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _INVENTORY_SEAL_RX.match(seal):
            raise PortExposureFailure("invalid_inventory_seal", f"inventory[{idx}].inventory_seal malformed")
        if compute_inventory_seal(raw) != seal:
            raise PortExposureFailure("forged_inventory_seal", f"inventory[{idx}].inventory_seal mismatch")
        sealed = True
    return (
        {
            "entry_id": _check_clean_id(raw["entry_id"], f"inventory[{idx}].entry_id"),
            "node_id": _check_clean_id(raw["node_id"], f"inventory[{idx}].node_id"),
            "port": _require_strict_int(raw["port"], f"inventory[{idx}].port", lo=PORT_MIN, hi=PORT_MAX),
            "protocol": proto,
            "expected_bind_shape": bs,
            "owner_label": _check_text_req(raw["owner_label"], f"inventory[{idx}].owner_label", max_len=96),
            "declared_intent": _check_text_req(raw["declared_intent"], f"inventory[{idx}].declared_intent", max_len=128),
            "is_control_plane": _require_strict_bool(raw["is_control_plane"], f"inventory[{idx}].is_control_plane"),
            "role": _check_text_opt(raw.get("role"), f"inventory[{idx}].role", max_len=64),
            "expected_auth_shape": _check_text_opt(raw.get("expected_auth_shape"), f"inventory[{idx}].expected_auth_shape", max_len=64),
            "inventory_seal": seal,
        },
        sealed,
    )


def _inventory_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["node_id"],
        obj["port"],
        obj["protocol"],
        obj["expected_bind_shape"],
        obj["owner_label"],
        obj["declared_intent"],
        obj["is_control_plane"],
        obj["role"],
        obj["expected_auth_shape"],
    )


def _normalize_firewall(raw: Mapping[str, Any], *, max_allowlist: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise PortExposureFailure("type_error", "firewall must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_FIREWALL_INPUT_KEYS)
    if unknown:
        raise PortExposureFailure("unknown_key", f"Unknown key(s) in firewall: {unknown}")
    missing = sorted((REQUIRED_FIREWALL_KEYS - {"firewall_seal"}) - set(raw.keys()))
    if missing:
        raise PortExposureFailure("missing_field", f"firewall missing field(s): {missing}")
    if raw["schema"] != FIREWALL_SCHEMA:
        raise PortExposureFailure("invalid_schema", f"firewall.schema must be {FIREWALL_SCHEMA!r}")
    parse_iso_utc(raw["recorded_at_utc"], "firewall.recorded_at_utc")
    mode_raw = _check_text_req(raw["mode"], "firewall.mode", max_len=48).lower()
    mode_norm = mode_raw if mode_raw in FIREWALL_MODES else "unknown"
    covered = _check_port_list(raw["covered_ports"], "firewall.covered_ports", max_items=MAX_LISTENERS_CEILING)
    allowlist = _check_port_list(raw["public_allowlist"], "firewall.public_allowlist", max_items=max_allowlist)
    seal = raw.get("firewall_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _FIREWALL_SEAL_RX.match(seal):
            raise PortExposureFailure("invalid_firewall_seal", "firewall.firewall_seal malformed")
        if compute_firewall_seal(raw) != seal:
            raise PortExposureFailure("forged_firewall_seal", "firewall.firewall_seal mismatch")
        sealed = True
    return (
        {
            "firewall_id": _check_clean_id(raw["firewall_id"], "firewall.firewall_id"),
            "node_id": _check_clean_id(raw["node_id"], "firewall.node_id"),
            "mode": mode_norm,
            "trusts_lan": _require_strict_bool(raw["trusts_lan"], "firewall.trusts_lan"),
            "covers_container_published": _require_strict_bool(raw["covers_container_published"], "firewall.covers_container_published"),
            "covered_ports": covered,
            "public_allowlist": allowlist,
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_label": _check_text_opt(raw.get("declared_label"), "firewall.declared_label", max_len=128),
            "firewall_seal": seal,
        },
        sealed,
    )


def _derive_reachability(
    *,
    bind_shape: str,
    published_via: str,
    in_covered_ports: bool,
    covers_container_published: bool,
    firewall_mode: str,
    trusts_lan: bool,
) -> dict[str, str]:
    """Derive reachability per source class; LAN-reachable NEVER reads private/safe."""
    if bind_shape == "unknown":
        return {sc: "unknown" for sc in SOURCE_CLASSES}

    is_container_proxy = published_via in CONTAINER_PROXY_KINDS
    host_fw_filters_internet = (
        firewall_mode in ("deny_internet_trust_lan", "deny_all_except_allowlist", "host_ufw_only", "nftables_container_aware")
        and in_covered_ports
    )
    container_bypasses_fw = is_container_proxy and bind_shape != "loopback" and (
        not covers_container_published or firewall_mode == "host_ufw_only"
    )

    # loopback_only
    loopback_r = "reachable"

    # lan
    if bind_shape in ("lan", "all_addresses"):
        lan_r = "reachable_lan_trusted_shared_network" if trusts_lan else "reachable"
    elif bind_shape == "public":
        lan_r = "reachable_via_public_bind"
    elif is_container_proxy and bind_shape != "loopback":
        lan_r = "reachable"
    else:
        lan_r = "not_reachable_declared"

    # tailnet
    if bind_shape in ("tailnet", "all_addresses"):
        tailnet_r = "reachable"
    elif bind_shape == "public":
        tailnet_r = "reachable_via_public_bind"
    else:
        tailnet_r = "not_reachable_declared"

    # internet
    if bind_shape in ("all_addresses", "public"):
        if container_bypasses_fw:
            internet_r = "reachable_firewall_bypass"
        elif bind_shape == "public":
            internet_r = "reachable"
        elif host_fw_filters_internet:
            internet_r = "filtered_declared_host_firewall"
        else:
            internet_r = "reachable"
    elif container_bypasses_fw:
        internet_r = "reachable_firewall_bypass"
    else:
        internet_r = "not_reachable_declared"

    return {
        "internet": internet_r,
        "lan": lan_r,
        "tailnet": tailnet_r,
        "loopback_only": loopback_r,
    }


def evaluate_port_exposure_audit(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = "node-a1",
    listeners: Sequence[Mapping[str, Any]] | None = None,
    inventory: Sequence[Mapping[str, Any]] | None = None,
    firewall: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate listening-port exposure, LAN-trust honesty, firewall bypass, and control-plane auth."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf = _check_clean_id(surface, "surface") if surface is not None else None
    if eff_surf is not None:
        if eff_surf in DE_SCOPED_SURFACES:
            raise PortExposureFailure("unsupported_surface", f"Surface {eff_surf!r} is de-scoped")
        if eff_surf not in VALID_SURFACES:
            raise PortExposureFailure("unsupported_surface", f"Unknown surface: {eff_surf!r}")
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise PortExposureFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    caveats: list[str] = []

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if eff_node is None:
        reasons.append("missing_node_id")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")

    if is_fleet_whole_scope(eff_scope):
        refusals.append("subset_presented_as_fleet_whole")
        contradictions.append("subset_presented_as_fleet_whole")

    is_stale = False
    unsealed_record_count = 0

    # 1. Firewall & explicit public allowlist posture.
    fw_info: dict[str, Any] | None = None
    firewall_sealed = False
    firewall_mode = "unknown"
    lan_trust_declared = False
    covers_container_published = False
    covered_ports: set[int] = set()
    public_allowlist: list[int] = []

    if firewall is None:
        reasons.append("missing_firewall_record")
    else:
        fw_info, firewall_sealed = _normalize_firewall(firewall, max_allowlist=eff_policy["max_allowlist_ports"])
        firewall_mode = fw_info["mode"]
        lan_trust_declared = bool(fw_info["trusts_lan"] or firewall_mode == "deny_internet_trust_lan")
        covers_container_published = bool(fw_info["covers_container_published"])
        covered_ports = set(fw_info["covered_ports"])
        public_allowlist = list(fw_info["public_allowlist"])
        if not firewall_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_firewall_record")
        if eff_node is not None and fw_info["node_id"] != eff_node:
            refusals.append("firewall_node_mismatch")
            contradictions.append(f"firewall_node_{fw_info['node_id']}_mismatch_{eff_node}")
        if as_of_dt is not None:
            fw_dt = parse_iso_utc(fw_info["recorded_at_utc"], "firewall.recorded_at_utc")
            if (fw_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise PortExposureFailure("future_timestamp", "firewall.recorded_at_utc exceeds as_of_utc")
            if (as_of_dt - fw_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_status_record")
        if firewall_mode == "unknown":
            reasons.append("unknown_firewall_mode")
        if lan_trust_declared:
            caveats.append("shared_network_lan_trust_exposes_peers")
            if fw_info["declared_label"] is not None and _norm_key(fw_info["declared_label"]) in ("private", "safe", "isolated", "closed", "local"):
                contradictions.append(f"lan_trust_labelled_{_norm_key(fw_info['declared_label'])}_is_exposure_not_safety")
        if eff_lbl is None and fw_info["declared_label"] is not None:
            eff_lbl = fw_info["declared_label"]

    public_allowlist_set = frozenset(public_allowlist)
    public_allowlist_empty_deny_all = len(public_allowlist) == 0

    # 2. Declared inventory records.
    norm_inv_all: list[tuple[dict[str, Any], bool]] = []
    if inventory is None:
        reasons.append("missing_inventory")
    else:
        if isinstance(inventory, (str, bytes)) or not isinstance(inventory, Sequence):
            raise PortExposureFailure("type_error", "inventory must be a sequence")
        if len(inventory) > eff_policy["max_inventory_entries"]:
            raise PortExposureFailure("out_of_bounds", f"inventory length exceeds policy.max_inventory_entries={eff_policy['max_inventory_entries']}")
        if len(inventory) == 0:
            reasons.append("empty_inventory")
        for idx, raw_i in enumerate(inventory):
            norm_inv_all.append(_normalize_inventory_entry(raw_i, idx))

    seen_inv: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_inv_count = 0
    for inv_obj, sealed in sorted(norm_inv_all, key=lambda pair: (pair[0]["entry_id"], 0 if pair[1] else 1)):
        eid = inv_obj["entry_id"]
        if eid in seen_inv:
            if _inventory_payload_key(seen_inv[eid][0]) != _inventory_payload_key(inv_obj):
                raise PortExposureFailure("duplicate_inventory_conflict", f"Duplicate entry_id {eid!r} conflicts")
            dup_inv_count += 1
        else:
            seen_inv[eid] = (inv_obj, sealed)
    if dup_inv_count > 0:
        reasons.append("duplicate_inventory_present")
    distinct_inv = sorted(seen_inv.values(), key=lambda pair: (pair[0]["port"], pair[0]["protocol"], pair[0]["entry_id"]))
    inv_by_key: dict[tuple[int, str], dict[str, Any]] = {}
    for inv_obj, sealed in distinct_inv:
        if not sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_inventory_record")
        if eff_node is not None and inv_obj["node_id"] != eff_node:
            refusals.append("inventory_node_mismatch")
            contradictions.append(f"inventory_node_{inv_obj['node_id']}_mismatch_{eff_node}")
        key = (inv_obj["port"], inv_obj["protocol"])
        if key in inv_by_key:
            raise PortExposureFailure("duplicate_inventory_conflict", f"Multiple inventory entries for {key!r}")
        inv_by_key[key] = inv_obj

    # 3. Observed listener records.
    norm_lis_all: list[tuple[dict[str, Any], bool]] = []
    if listeners is None:
        reasons.append("missing_listeners")
    else:
        if isinstance(listeners, (str, bytes)) or not isinstance(listeners, Sequence):
            raise PortExposureFailure("type_error", "listeners must be a sequence")
        if len(listeners) > eff_policy["max_listeners"]:
            raise PortExposureFailure("out_of_bounds", f"listeners length exceeds policy.max_listeners={eff_policy['max_listeners']}")
        if len(listeners) == 0:
            reasons.append("empty_listeners")
        for idx, raw_l in enumerate(listeners):
            norm_lis_all.append(_normalize_listener(raw_l, idx))

    seen_lis: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_lis_count = 0
    for lis_obj, sealed in sorted(norm_lis_all, key=lambda pair: (pair[0]["listener_id"], 0 if pair[1] else 1)):
        lid = lis_obj["listener_id"]
        if lid in seen_lis:
            if _listener_payload_key(seen_lis[lid][0]) != _listener_payload_key(lis_obj):
                raise PortExposureFailure("duplicate_listener_conflict", f"Duplicate listener_id {lid!r} conflicts")
            dup_lis_count += 1
        else:
            seen_lis[lid] = (lis_obj, sealed)
    if dup_lis_count > 0:
        reasons.append("duplicate_listeners_present")
    distinct_lis = sorted(seen_lis.values(), key=lambda pair: (pair[0]["port"], pair[0]["protocol"], pair[0]["listener_id"]))

    # 4. Derive per-listener exposure, reachability table, firewall gaps, and control-plane auth inventory.
    listener_audits: list[dict[str, Any]] = []
    reachability_table: list[dict[str, Any]] = []
    control_plane_inventory: list[dict[str, Any]] = []
    uncovered_ports: set[int] = set()
    container_bypass_ports: set[int] = set()
    uninventoried_ports: set[int] = set()
    observed_keys: set[tuple[int, str]] = set()

    counts = {
        "loopback_only": 0,
        "tailnet_exposed": 0,
        "lan_exposed": 0,
        "public_allowlisted": 0,
        "public_unallowlisted": 0,
        "firewall_bypass_exposed": 0,
        "unknown_exposure": 0,
    }
    container_published_count = 0
    elevated_auth_port_count = 0
    inventory_bind_drift_count = 0
    any_lan_reachable = False
    any_unknown_bind = False
    any_non_loopback = False
    any_unknown_expected_bind = False

    # Detect duplicate sockets (same node_id/port/protocol under distinct listener_ids).
    socket_lids: dict[tuple[str, int, str], list[str]] = {}
    for lis_obj, _ in distinct_lis:
        skey = (lis_obj["node_id"], lis_obj["port"], lis_obj["protocol"])
        socket_lids.setdefault(skey, []).append(lis_obj["listener_id"])
    dup_socket_keys: set[tuple[str, int, str]] = {sk for sk, lids in socket_lids.items() if len(lids) > 1}
    duplicate_socket_count = sum(len(lids) - 1 for lids in socket_lids.values() if len(lids) > 1)
    unique_socket_count = len(socket_lids)
    if dup_socket_keys:
        reasons.append("duplicate_listener_socket")
        for sk in sorted(dup_socket_keys):
            contradictions.append(f"duplicate_listener_socket:{sk[1]}/{sk[2]}:{','.join(sorted(socket_lids[sk]))}")

    for lis_obj, sealed in distinct_lis:
        lid = lis_obj["listener_id"]
        port = lis_obj["port"]
        proto = lis_obj["protocol"]
        observed_keys.add((port, proto))
        flags: list[str] = []
        if (lis_obj["node_id"], port, proto) in dup_socket_keys:
            flags.append("duplicate_socket_port_proto")

        if not sealed:
            unsealed_record_count += 1
            flags.append("unsealed_listener")
            reasons.append("unsealed_listener_record")
        if eff_node is not None and lis_obj["node_id"] != eff_node:
            refusals.append("listener_node_mismatch")
            contradictions.append(f"listener_node_{lis_obj['node_id']}_mismatch_{eff_node}")
        if as_of_dt is not None:
            l_dt = parse_iso_utc(lis_obj["recorded_at_utc"], f"listener.{lid}.recorded_at_utc")
            if (l_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise PortExposureFailure("future_timestamp", f"listener {lid!r} recorded_at_utc exceeds as_of_utc")
            if (as_of_dt - l_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_status_record")

        bind_shape = classify_bind_shape(lis_obj["bind_address"])
        if bind_shape == "unknown":
            any_unknown_bind = True
            flags.append("unknown_bind_shape")
            reasons.append("unknown_bind_shape")
        if bind_shape != "loopback":
            any_non_loopback = True

        # Contradiction: declared_bind_shape disagrees with derived bind_shape.
        if lis_obj["declared_bind_shape"] is not None:
            dbs = lis_obj["declared_bind_shape"].strip().lower().replace("-", "_")
            if dbs != bind_shape:
                flags.append("declared_bind_shape_mismatch")
                contradictions.append(f"bind_shape_mismatch:{lid}:{dbs}_vs_{bind_shape}")

        # Contradiction: label/intent claiming local/private overridden by all_addresses/public (or local overridden by lan).
        intent_norm = _norm_key(lis_obj["declared_intent"])
        lbl_norm = _norm_key(lis_obj["declared_label"]) if lis_obj["declared_label"] is not None else ""
        if bind_shape in ("all_addresses", "public") and (
            lbl_norm in LOCAL_PRIVATE_CLAIMS
            or any(tok in intent_norm for tok in ("localonly", "loopbackonly", "privateonly", "local", "private"))
        ):
            flags.append("label_local_overridden_by_bind_shape")
            contradictions.append(f"label_local_overridden_by_{bind_shape}:{lid}")
        elif bind_shape == "lan" and (
            lbl_norm in ("private", "safe", "loopback", "local", "isolated", "closed")
            or any(tok in intent_norm for tok in ("localonly", "loopbackonly", "privateonly"))
        ):
            flags.append("lan_reachable_labelled_private_safe")
            contradictions.append(f"lan_reachable_labelled_{lbl_norm or 'local_intent'}:{lid}")

        inv_entry = inv_by_key.get((port, proto))
        in_inventory = inv_entry is not None
        if not in_inventory:
            uninventoried_ports.add(port)
            flags.append("uninventoried_listener")
            reasons.append("uninventoried_listener_present")
        elif inv_entry["expected_bind_shape"] == "unknown":
            any_unknown_expected_bind = True
            inventory_bind_drift_count += 1
            flags.append("unknown_expected_bind_shape")
            flags.append("inventory_bind_shape_drift")
            reasons.append("unknown_expected_bind_shape")
            reasons.append("inventory_bind_shape_drift")
            contradictions.append(f"inventory_bind_shape_drift:{lid}:unknown_vs_{bind_shape}")
        elif inv_entry["expected_bind_shape"] != bind_shape:
            inventory_bind_drift_count += 1
            flags.append("inventory_bind_shape_drift")
            reasons.append("inventory_bind_shape_drift")
            contradictions.append(f"inventory_bind_shape_drift:{lid}:{inv_entry['expected_bind_shape']}_vs_{bind_shape}")

        pub_via = lis_obj["published_via"]
        is_container_proxy = pub_via in CONTAINER_PROXY_KINDS
        if is_container_proxy:
            container_published_count += 1
            flags.append("container_or_proxy_published")
        if pub_via == "unknown":
            flags.append("unknown_published_via")
            reasons.append("unknown_published_via")

        in_covered = port in covered_ports
        container_bypass = is_container_proxy and bind_shape != "loopback" and (
            not covers_container_published or firewall_mode == "host_ufw_only"
        )
        if container_bypass:
            container_bypass_ports.add(port)
            flags.append("container_firewall_bypass")
            refusals.append("container_firewall_bypass")
            contradictions.append(f"container_firewall_bypass:{lid}:{pub_via}")

        if fw_info is not None and bind_shape != "loopback" and not in_covered:
            uncovered_ports.add(port)
            flags.append("firewall_coverage_gap")
            refusals.append("firewall_listener_coverage_gap")

        reach = _derive_reachability(
            bind_shape=bind_shape,
            published_via=pub_via,
            in_covered_ports=in_covered,
            covers_container_published=covers_container_published,
            firewall_mode=firewall_mode,
            trusts_lan=lan_trust_declared,
        )
        if reach["lan"].startswith("reachable"):
            any_lan_reachable = True
            if lan_trust_declared:
                caveats.append(f"lan_peer_exposure_port_{port}")

        public_allowlisted = port in public_allowlist_set
        internet_exposed = reach["internet"] in ("reachable", "reachable_firewall_bypass")

        if not in_inventory or bind_shape == "unknown" or not sealed or (inv_entry is not None and inv_entry["expected_bind_shape"] == "unknown"):
            exposure_class = "unknown_exposure"
        elif container_bypass:
            exposure_class = "firewall_bypass_exposed"
        elif internet_exposed:
            if public_allowlisted:
                exposure_class = "public_allowlisted"
            else:
                exposure_class = "public_unallowlisted"
                flags.append("public_listener_not_allowlisted")
                refusals.append("public_listener_not_allowlisted")
                if public_allowlist_empty_deny_all:
                    refusals.append("empty_public_allowlist_deny_all")
        elif reach["lan"].startswith("reachable"):
            exposure_class = "lan_exposed"
        elif reach["tailnet"].startswith("reachable"):
            exposure_class = "tailnet_exposed"
        else:
            exposure_class = "loopback_only"

        counts[exposure_class] += 1

        # Control-plane / screen / remote-control port auth inventory.
        role_lis = (lis_obj["role"] or "").strip().lower()
        role_inv = (inv_entry["role"] if inv_entry and inv_entry["role"] else "").strip().lower()
        role_norm = role_lis or role_inv
        is_cp = bool(
            lis_obj["is_control_plane"]
            or (inv_entry and inv_entry["is_control_plane"])
            or _is_control_plane_role(role_lis)
            or _is_control_plane_role(role_inv)
        )
        if is_cp:
            raw_auth = lis_obj["auth_shape"] if lis_obj["auth_shape"] is not None else (inv_entry["expected_auth_shape"] if inv_entry else None)
            auth_shape = _normalize_auth_shape(raw_auth)
            elevated = auth_shape in ELEVATED_AUTH_SHAPES
            if elevated:
                elevated_auth_port_count += 1
                flags.append("elevated_auth_risk")
                if auth_shape == "unknown":
                    reasons.append("unknown_control_plane_auth")
                else:
                    reasons.append("shared_credential_auth_elevated")
                if reach["internet"].startswith("reachable") or reach["lan"].startswith("reachable") or reach["tailnet"].startswith("reachable"):
                    refusals.append("control_plane_weak_auth_exposed")
                    contradictions.append(f"control_plane_weak_auth_exposed:{lid}:{auth_shape}")
            if lis_obj["declared_auth_label"] is not None:
                dal = _norm_key(lis_obj["declared_auth_label"])
                if elevated and dal in STRONG_AUTH_CLAIMS:
                    flags.append("control_plane_auth_label_contradicts_shape")
                    contradictions.append(f"control_plane_auth_label_contradicts_shape:{lid}:{dal}_vs_{auth_shape}")
            control_plane_inventory.append(
                {
                    "listener_id": lid,
                    "port": port,
                    "protocol": proto,
                    "role": role_norm or "control_plane",
                    "bind_shape": bind_shape,
                    "auth_shape": auth_shape,
                    "declared_auth_label": lis_obj["declared_auth_label"],
                    "elevated_auth_risk": elevated,
                    "exposure_class": exposure_class,
                    "absence_claimable": False,
                }
            )

        listener_audits.append(
            {
                "listener_id": lid,
                "port": port,
                "protocol": proto,
                "bind_address": lis_obj["bind_address"],
                "bind_shape": bind_shape,
                "owner_label": lis_obj["owner_label"],
                "declared_intent": lis_obj["declared_intent"],
                "declared_label": lis_obj["declared_label"],
                "published_via": pub_via,
                "in_inventory": in_inventory,
                "in_covered_ports": in_covered,
                "container_bypass": container_bypass,
                "public_allowlisted": public_allowlisted,
                "is_control_plane": is_cp,
                "exposure_class": exposure_class,
                "listener_sealed": sealed,
                "flags": sorted(set(flags)),
                "absence_claimable": False,
            }
        )
        reachability_table.append(
            {
                "listener_id": lid,
                "port": port,
                "protocol": proto,
                "bind_shape": bind_shape,
                "internet": reach["internet"],
                "lan": reach["lan"],
                "tailnet": reach["tailnet"],
                "loopback_only": reach["loopback_only"],
                "shared_network_caveat": bool((lan_trust_declared or firewall_mode == "none") and reach["lan"].startswith("reachable")),
                "lan_safe_claim_allowed": False,
                "absence_claimable": False,
            }
        )

    # Firewall mode 'none' exposes non-loopback listeners with no host filtering.
    if firewall_mode == "none":
        if any_non_loopback:
            reasons.append("firewall_mode_none_exposed")
            caveats.append("firewall_mode_none_no_host_filtering_shared_network_exposure")
            if any_lan_reachable:
                caveats.append("shared_network_no_firewall_exposes_peers")
        else:
            caveats.append("firewall_mode_none_no_host_filtering")

    # Inventory entries not observed as listeners -> unknown (never absent!).
    unobserved_inventory_ports = sorted(
        {inv_obj["port"] for key, inv_obj in inv_by_key.items() if key not in observed_keys}
    )
    if unobserved_inventory_ports:
        reasons.append("unobserved_inventory_entries")

    if is_stale and eff_lbl is not None and _norm_key(eff_lbl) in ("current", "latest", "fresh", "verified", "clean"):
        contradictions.append(f"stale_record_presented_{_norm_key(eff_lbl)}")

    if as_of_dt is None or (fw_info is None and not distinct_lis):
        status_freshness = "unknown"
    elif is_stale:
        status_freshness = "stale"
    else:
        status_freshness = "current"

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_node is None
        or as_of_dt is None
        or fw_info is None
        or listeners is None
        or inventory is None
        or len(distinct_lis) == 0
    )

    if refusals_sorted:
        verdict = "blocked_exposure_violation"
        claim_blocked = True
        partial = True
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or any_unknown_bind
        or any_unknown_expected_bind
        or inventory_bind_drift_count > 0
        or firewall_mode == "unknown"
        or (firewall_mode == "none" and any_non_loopback)
        or len(uninventoried_ports) > 0
        or len(unobserved_inventory_ports) > 0
        or dup_lis_count > 0
        or duplicate_socket_count > 0
        or dup_inv_count > 0
        or "unknown_published_via" in reasons
        or "unknown_control_plane_auth" in reasons
        or "shared_credential_auth_elevated" in reasons
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif lan_trust_declared or counts["lan_exposed"] > 0 or counts["tailnet_exposed"] > 0:
        verdict = "lan_trust_exposure_noted"
        claim_blocked = False
        partial = False
    else:
        verdict = "exposure_allowlisted_verified"
        claim_blocked = False
        partial = False

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS:
        if verdict in ("blocked_exposure_violation", "unknown_incomplete"):
            contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")
        elif verdict == "lan_trust_exposure_noted" and _norm_key(eff_lbl) in ("private", "safe", "local", "loopback", "isolated", "closed", "absent"):
            contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    denom = {
        "listener_count": len(distinct_lis),
        "inventory_count": len(distinct_inv),
        "loopback_only_count": counts["loopback_only"],
        "tailnet_exposed_count": counts["tailnet_exposed"],
        "lan_exposed_count": counts["lan_exposed"],
        "public_allowlisted_count": counts["public_allowlisted"],
        "public_unallowlisted_count": counts["public_unallowlisted"],
        "firewall_bypass_count": counts["firewall_bypass_exposed"],
        "unknown_exposure_count": counts["unknown_exposure"],
        "uninventoried_listener_count": len(uninventoried_ports),
        "unobserved_inventory_count": len(unobserved_inventory_ports),
        "uncovered_listener_count": len(uncovered_ports),
        "container_published_count": container_published_count,
        "control_plane_port_count": len(control_plane_inventory),
        "elevated_auth_port_count": elevated_auth_port_count,
        "duplicate_listener_count": dup_lis_count,
        "duplicate_socket_count": duplicate_socket_count,
        "unique_socket_count": unique_socket_count,
        "inventory_bind_drift_count": inventory_bind_drift_count,
        "duplicate_inventory_count": dup_inv_count,
        "unsealed_record_count": unsealed_record_count,
        "dropped_listener_count": 0,
        "dropped_inventory_count": 0,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="port_exposure_audit",
        candidate_verdict=verdict,
        records={"listeners": listeners, "inventory": inventory, "firewall": firewall},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "node_id": eff_node or "unknown",
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "status_freshness": status_freshness,
        "is_stale": is_stale,
        "firewall_mode": firewall_mode,
        "firewall_sealed": firewall_sealed,
        "lan_trust_declared": lan_trust_declared,
        "lan_safe_claim_allowed": False,
        "shared_network_caveat": bool((lan_trust_declared or firewall_mode == "none") and any_lan_reachable),
        "public_allowlist": public_allowlist,
        "public_allowlist_empty_deny_all": public_allowlist_empty_deny_all,
        "covers_container_published": covers_container_published,
        "uncovered_listener_ports": sorted(uncovered_ports),
        "container_bypass_ports": sorted(container_bypass_ports),
        "uninventoried_listener_ports": sorted(uninventoried_ports),
        "unobserved_inventory_ports": unobserved_inventory_ports,
        "listener_audits": listener_audits,
        "reachability_table": reachability_table,
        "control_plane_inventory": control_plane_inventory,
        "denominator": denom,
        "caveats": caveats_sorted,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(PORT_EXPOSURE_LIMITATIONS),
        "offline_declared_records_only": True,
        "manifest_parsed_never_executed": True,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise PortExposureFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise PortExposureFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise PortExposureFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise PortExposureFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified", "lan_safe_claim_allowed"):
        if report[must_false] is not False:
            raise PortExposureFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_declared_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise PortExposureFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise PortExposureFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise PortExposureFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise PortExposureFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise PortExposureFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise PortExposureFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise PortExposureFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise PortExposureFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise PortExposureFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise PortExposureFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["status_freshness"] not in FRESHNESS_STATES:
        raise PortExposureFailure("rederivation_mismatch", "invalid status_freshness")

    for bf in (
        "claim_blocked",
        "partial",
        "is_stale",
        "firewall_sealed",
        "lan_trust_declared",
        "shared_network_caveat",
        "public_allowlist_empty_deny_all",
        "covers_container_published",
        "label_contradicts_shape",
    ):
        if not isinstance(report[bf], bool):
            raise PortExposureFailure("type_error", f"report.{bf} must be strict bool")

    if report["public_allowlist_empty_deny_all"] is not (len(report["public_allowlist"]) == 0):
        raise PortExposureFailure("rederivation_mismatch", "public_allowlist_empty_deny_all disagrees with public_allowlist")
    if report["is_stale"] and report["status_freshness"] != "stale":
        raise PortExposureFailure("rederivation_mismatch", "stale report must set status_freshness='stale'")
    if report["surface"] in DE_SCOPED_SURFACES:
        raise PortExposureFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "exposure_allowlisted_verified" or "missing_surface" not in report["reasons"]:
            raise PortExposureFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise PortExposureFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise PortExposureFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)
    if denom["dropped_listener_count"] != 0 or denom["dropped_inventory_count"] != 0:
        raise PortExposureFailure("rederivation_mismatch", "dropped counts must be 0")

    lis_audits = report["listener_audits"]
    reach_tbl = report["reachability_table"]
    cp_inv = report["control_plane_inventory"]
    if denom["listener_count"] != len(lis_audits) or len(reach_tbl) != len(lis_audits):
        raise PortExposureFailure("rederivation_mismatch", "listener_audits/reachability_table length mismatch")
    if denom["control_plane_port_count"] != len(cp_inv):
        raise PortExposureFailure("rederivation_mismatch", "control_plane_port_count mismatch")

    d_cls = {k: 0 for k in EXPOSURE_CLASSES}
    d_uninv = 0
    d_cont = 0
    d_drift = 0
    d_non_loopback = False
    d_lan_reachable = False
    d_sockets: set[tuple[int, str]] = set()
    for la in lis_audits:
        if la.get("absence_claimable") is not False:
            raise PortExposureFailure("invariant_violation", "listener audit absence_claimable must be false")
        ec = la.get("exposure_class")
        if ec not in d_cls:
            raise PortExposureFailure("rederivation_mismatch", f"invalid exposure_class: {ec!r}")
        d_cls[ec] += 1
        d_sockets.add((la["port"], la["protocol"]))
        if la.get("in_inventory") is False:
            d_uninv += 1
            if ec != "unknown_exposure":
                raise PortExposureFailure("rederivation_mismatch", "uninventoried listener must be unknown_exposure")
        if la.get("published_via") in CONTAINER_PROXY_KINDS:
            d_cont += 1
        la_flags = la.get("flags") or []
        if "inventory_bind_shape_drift" in la_flags:
            d_drift += 1
        if "unknown_expected_bind_shape" in la_flags and ec != "unknown_exposure":
            raise PortExposureFailure("rederivation_mismatch", "unknown_expected_bind_shape must be unknown_exposure")
        # Re-check bind shape derivation on every listener audit.
        bs_check = classify_bind_shape(la.get("bind_address"))
        if bs_check != la.get("bind_shape"):
            raise PortExposureFailure("rederivation_mismatch", "listener bind_shape disagrees with bind_address")
        if bs_check != "loopback":
            d_non_loopback = True

    if denom["unique_socket_count"] != len(d_sockets):
        raise PortExposureFailure("rederivation_mismatch", "unique_socket_count disagrees with listener_audits")
    if denom["duplicate_socket_count"] != (len(lis_audits) - len(d_sockets)):
        raise PortExposureFailure("rederivation_mismatch", "duplicate_socket_count disagrees with listener_audits")
    if denom["inventory_bind_drift_count"] != d_drift:
        raise PortExposureFailure("rederivation_mismatch", "inventory_bind_drift_count disagrees with listener_audits")

    if (
        d_cls["loopback_only"] != denom["loopback_only_count"]
        or d_cls["tailnet_exposed"] != denom["tailnet_exposed_count"]
        or d_cls["lan_exposed"] != denom["lan_exposed_count"]
        or d_cls["public_allowlisted"] != denom["public_allowlisted_count"]
        or d_cls["public_unallowlisted"] != denom["public_unallowlisted_count"]
        or d_cls["firewall_bypass_exposed"] != denom["firewall_bypass_count"]
        or d_cls["unknown_exposure"] != denom["unknown_exposure_count"]
    ):
        raise PortExposureFailure("rederivation_mismatch", "exposure_class counts disagree with denominator")
    if d_uninv != denom["uninventoried_listener_count"] or d_cont != denom["container_published_count"]:
        raise PortExposureFailure("rederivation_mismatch", "uninventoried/container counts disagree with denominator")
    if sorted({la["port"] for la in lis_audits if la.get("in_inventory") is False}) != report["uninventoried_listener_ports"]:
        raise PortExposureFailure("rederivation_mismatch", "uninventoried_listener_ports disagrees with listener_audits")
    if sorted({la["port"] for la in lis_audits if la.get("container_bypass") is True}) != report["container_bypass_ports"]:
        raise PortExposureFailure("rederivation_mismatch", "container_bypass_ports disagrees with listener_audits")
    if denom["uncovered_listener_count"] != len(report["uncovered_listener_ports"]):
        raise PortExposureFailure("rederivation_mismatch", "uncovered_listener_count mismatch")
    if denom["unobserved_inventory_count"] != len(report["unobserved_inventory_ports"]):
        raise PortExposureFailure("rederivation_mismatch", "unobserved_inventory_count mismatch")

    d_elev = 0
    for cp in cp_inv:
        if cp.get("absence_claimable") is not False:
            raise PortExposureFailure("invariant_violation", "control_plane entry absence_claimable must be false")
        if cp.get("auth_shape") in ELEVATED_AUTH_SHAPES:
            if cp.get("elevated_auth_risk") is not True:
                raise PortExposureFailure("rederivation_mismatch", "shared/none/unknown auth must set elevated_auth_risk=true")
            d_elev += 1
    if d_elev != denom["elevated_auth_port_count"]:
        raise PortExposureFailure("rederivation_mismatch", "elevated_auth_port_count mismatch")

    for rt in reach_tbl:
        if rt.get("absence_claimable") is not False or rt.get("lan_safe_claim_allowed") is not False:
            raise PortExposureFailure("invariant_violation", "reachability_table row must keep lan_safe_claim_allowed=false and absence_claimable=false")
        if str(rt.get("lan", "")).lower() in ("private", "safe"):
            raise PortExposureFailure("rederivation_mismatch", "LAN reachability must never read private/safe")
        if str(rt.get("lan", "")).startswith("reachable"):
            d_lan_reachable = True

    if report["firewall_mode"] == "none" and d_non_loopback:
        if "firewall_mode_none_no_host_filtering_shared_network_exposure" not in report["caveats"]:
            raise PortExposureFailure("rederivation_mismatch", "firewall mode none exposed requires shared-network caveat")
        if d_lan_reachable and report["shared_network_caveat"] is not True:
            raise PortExposureFailure("rederivation_mismatch", "firewall mode none LAN-reachable requires shared_network_caveat=true")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise PortExposureFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    if is_fleet_whole_scope(report["declared_scope"]) and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise PortExposureFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict in ("blocked_exposure_violation", "unknown_incomplete"):
        exp_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if exp_c not in report["contradictions"]:
            raise PortExposureFailure("rederivation_mismatch", f"dropped label contradiction {exp_c!r}")

    if verdict == "exposure_allowlisted_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["refusals"]
            or report["is_stale"] is not False
            or report["firewall_sealed"] is not True
            or report["lan_trust_declared"] is not False
            or denom["listener_count"] == 0
            or denom["unsealed_record_count"] > 0
            or denom["uninventoried_listener_count"] > 0
            or denom["unobserved_inventory_count"] > 0
            or denom["uncovered_listener_count"] > 0
            or denom["firewall_bypass_count"] > 0
            or denom["public_unallowlisted_count"] > 0
            or denom["unknown_exposure_count"] > 0
            or denom["lan_exposed_count"] > 0
            or denom["tailnet_exposed_count"] > 0
            or denom["elevated_auth_port_count"] > 0
            or denom["duplicate_listener_count"] > 0
            or denom["duplicate_socket_count"] > 0
            or denom["inventory_bind_drift_count"] > 0
            or denom["duplicate_inventory_count"] > 0
            or (report["firewall_mode"] == "none" and d_non_loopback)
        ):
            raise PortExposureFailure("rederivation_mismatch", "exposure_allowlisted_verified invariants violated")
    elif verdict == "lan_trust_exposure_noted":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["refusals"]
            or report["is_stale"] is not False
            or report["firewall_sealed"] is not True
            or denom["unsealed_record_count"] > 0
            or denom["uninventoried_listener_count"] > 0
            or denom["unobserved_inventory_count"] > 0
            or denom["uncovered_listener_count"] > 0
            or denom["firewall_bypass_count"] > 0
            or denom["public_unallowlisted_count"] > 0
            or denom["unknown_exposure_count"] > 0
            or denom["elevated_auth_port_count"] > 0
            or denom["duplicate_listener_count"] > 0
            or denom["duplicate_socket_count"] > 0
            or denom["inventory_bind_drift_count"] > 0
            or denom["duplicate_inventory_count"] > 0
            or (report["firewall_mode"] == "none" and d_non_loopback)
        ):
            raise PortExposureFailure("rederivation_mismatch", "lan_trust_exposure_noted invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise PortExposureFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_port_exposure_audit(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    listeners: Sequence[Mapping[str, Any]] | None = None,
    inventory: Sequence[Mapping[str, Any]] | None = None,
    firewall: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source cross-checks, replay bindings, and source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = listeners is not None or inventory is not None or firewall is not None
    if not source_supplied:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise PortExposureFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_port_exposure_audit(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        node_id=node_id if node_id is not None else "node-a1",
        listeners=listeners,
        inventory=inventory,
        firewall=firewall,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise PortExposureFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed report disagrees with re-derived verdicts/counts from source records",
        )
    return {
        "verified": True,
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "verification_mode": "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _verify_for_export(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> str:
    if verify_source is not None:
        if not isinstance(verify_source, Mapping):
            raise PortExposureFailure("type_error", "verify_source must be a mapping")
        verify_port_exposure_audit(report, **verify_source)
        return "source_rederived"
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_port_exposure_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"port_exposure_audit:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "pe_run_id", str(report["run_id"]))
    _add(subj, "pe_surface", str(report["surface"]))
    _add(subj, "pe_verdict", str(report["verdict"]))
    _add(subj, "pe_firewall_mode", str(report["firewall_mode"]))
    _add(subj, "pe_status_freshness", str(report["status_freshness"]))
    _add(subj, "pe_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "pe_partial", str(bool(report["partial"])).lower())
    _add(subj, "pe_lan_trust_declared", str(bool(report["lan_trust_declared"])).lower())
    _add(subj, "pe_lan_safe_claim_allowed", "false")
    _add(subj, "pe_shared_network_caveat", str(bool(report["shared_network_caveat"])).lower())
    _add(subj, "pe_public_allowlist_empty_deny_all", str(bool(report["public_allowlist_empty_deny_all"])).lower())
    _add(subj, "pe_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"pe_{k}", str(d[k]))
    for la in report["listener_audits"]:
        lsubj = f"{subj}:listener:{la['listener_id']}"
        _add(lsubj, "pe_port", str(la["port"]))
        _add(lsubj, "pe_bind_shape", str(la["bind_shape"]))
        _add(lsubj, "pe_exposure_class", str(la["exposure_class"]))
        _add(lsubj, "pe_published_via", str(la["published_via"]))
        _add(lsubj, "pe_in_inventory", str(bool(la["in_inventory"])).lower())
        _add(lsubj, "pe_absence_claimable", "false")
    for cp in report["control_plane_inventory"]:
        csubj = f"{subj}:control_plane:{cp['listener_id']}"
        _add(csubj, "pe_auth_shape", str(cp["auth_shape"]))
        _add(csubj, "pe_elevated_auth_risk", str(bool(cp["elevated_auth_risk"])).lower())
        _add(csubj, "pe_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "pe_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "pe_contradiction", str(c))
    for cv in report["caveats"]:
        _add(subj, "pe_caveat", str(cv))
    _add(subj, "pe_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "pe_export_verification", export_verification)
    _add(subj, "pe_absence_claimable", "false")

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "export_verification": export_verification,
        "triples": triples,
        "triple_count": len(triples),
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def _base_projection(
    report: Mapping[str, Any],
    *,
    surface_name: str,
    verify_source: Mapping[str, Any] | None,
) -> dict[str, Any]:
    export_verification = _verify_for_export(report, verify_source=verify_source)
    return {
        "surface": surface_name,
        "run_id": report["run_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "partial": report["partial"],
        "status_freshness": report["status_freshness"],
        "lan_trust_declared": report["lan_trust_declared"],
        "lan_safe_claim_allowed": False,
        "shared_network_caveat": report["shared_network_caveat"],
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_confinement(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="confinement", verify_source=verify_source)
    proj["uncovered_listener_ports"] = list(report["uncovered_listener_ports"])
    proj["container_bypass_ports"] = list(report["container_bypass_ports"])
    proj["uninventoried_listener_ports"] = list(report["uninventoried_listener_ports"])
    proj["reachability_table"] = [dict(r) for r in report["reachability_table"]]
    return proj


def project_to_steering_inbox(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="steering_inbox", verify_source=verify_source)
    proj["needs_human"] = report["verdict"] in ("blocked_exposure_violation", "unknown_incomplete") or report["shared_network_caveat"]
    proj["control_plane_elevated_ports"] = [cp["port"] for cp in report["control_plane_inventory"] if cp["elevated_auth_risk"]]
    proj["public_unallowlisted_count"] = report["denominator"]["public_unallowlisted_count"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["firewall_mode"] = report["firewall_mode"]
    proj["public_allowlist"] = list(report["public_allowlist"])
    proj["public_allowlist_empty_deny_all"] = report["public_allowlist_empty_deny_all"]
    proj["covers_container_published"] = report["covers_container_published"]
    return proj
