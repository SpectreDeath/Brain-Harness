"""Pure-stdlib background job and server lifecycle ledger (t3os #8).

Original stdlib implementation inspired by the *concept* of accounting for
agent-started background servers and long-running jobs via declared ownership,
TTL bounds, working-directory/PATH hygiene without variable-expansion surprises,
orphan detection when the owner session ends, port-conflict detection, and
explicit stop/expire reconciliation (``t3os-mining-2026-12-27.md`` #8 — no code
copied, no process manager/systemd/Ubuntu toolchain or live process control
adopted; manifests are parsed as inert JSON data and never executed):

- Job declarations as sealed data (``bjljb:``): owner session id, purpose
  label, command digest (``sha256:<hex64>``, never raw executable command),
  working-directory shape (checked for traversal and variable expansion),
  declared environment KEY names only (values strictly forbidden and secret
  shapes rejected via existing ``_compose.plan_bound_consent`` and
  ``_compose.traffic_contract`` detectors), optional port/protocol, and strict
  bounded TTL (no-TTL jobs are refused and flagged elevated — never
  immortal-by-default).
- Lifecycle states derived strictly from sealed events (``bjlev:``), job
  declarations (``bjljb:``), owner session records (``bjlss:``), and
  ``as_of_utc``: ``declared`` / ``running-claimed`` / ``expired`` /
  ``stopped`` / ``orphaned`` / ``unknown``. An ended owner session whose job
  still claims running is ``orphaned`` (flagged ``orphan_past_ttl`` when past
  TTL) and never reads healthy. Expired jobs still claimed running are refused.
- Session end reconciles all owned jobs: denominator
  ``owner_jobs = stopped + expired + orphaned + unknown``; any job dropped
  from a session's claimed job list or left unreconciled reads incomplete /
  blocked (never silently dropped).
- Port conflicts: two active/claimed/orphaned/declared/unknown jobs claiming
  the same ``(port, protocol)`` produce a named contradiction and refusal.
  Job ports cross-check against supplied ``port_exposure_audit`` listener
  inventory records (``exposure_inventory``); when omitted, cross-check status
  is honestly ``not_supplied`` (never fabricated safe).
- Policy floors block unknown keys at every level; ``null`` policy resolves to
  bounded ``DEFAULT_POLICY`` (never weaker); strict types reject string-bools,
  bool-as-int, floats/NaN/Infinity, negative/zero/huge ints (``10**400``), and
  wrong timestamp/id types.
- Unkeyed SHA-256 seals (``bjlpl:`` / ``bjlss:`` / ``bjljb:`` / ``bjlev:`` /
  ``bjlrp:``) are tamper-evident checksums, not keyed cryptographic signatures.
  Source re-derivation rejects even consistently re-sealed disagreements when
  source records are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple. Offline ledger/probe only — no live process
  control or daemon management.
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

from .plan_bound_consent import _is_secret_key as _pbc_is_secret_key, detect_secret_shape as _pbc_detect_secret_shape
from .scope_tokens import is_fleet_whole_scope
from .traffic_contract import _scan_text_for_secret_classes as _tc_scan_text_for_secret_classes
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "background_job_lifecycle.policy/1"
SESSION_SCHEMA = "background_job_lifecycle.session/1"
JOB_SCHEMA = "background_job_lifecycle.job/1"
EVENT_SCHEMA = "background_job_lifecycle.event/1"
EVALUATION_SCHEMA = "background_job_lifecycle.evaluation/1"
KG_TRIPLES_SCHEMA = "background_job_lifecycle.kg_triples/1"

POLICY_SEAL_PREFIX = "bjlpl:"
SESSION_SEAL_PREFIX = "bjlss:"
JOB_SEAL_PREFIX = "bjljb:"
EVENT_SEAL_PREFIX = "bjlev:"
EVAL_SEAL_PREFIX = "bjlrp:"

WIRED_SURFACES: tuple[str, ...] = (
    "step_budget",
    "steering_inbox",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_process_manager",
    "live_systemd_user_unit_control",
    "live_port_binder",
    "live_process_killer",
)

SESSION_STATUSES: frozenset[str] = frozenset({"active", "ended", "unknown"})
JOB_DECLARED_STATES: frozenset[str] = frozenset(
    {"declared", "running-claimed", "expired", "stopped", "orphaned", "unknown"}
)
DERIVED_JOB_STATES: frozenset[str] = frozenset(
    {"declared", "running-claimed", "expired", "stopped", "orphaned", "unknown"}
)
EVENT_KINDS: frozenset[str] = frozenset(
    {
        "declared",
        "start_claimed",
        "heartbeat",
        "stop_recorded",
        "expire_recorded",
        "orphan_detected",
        "unknown",
    }
)
EVENT_OUTCOMES: frozenset[str] = frozenset({"ok", "failed", "timeout", "unknown"})
PROTOCOLS: frozenset[str] = frozenset({"tcp", "udp", "unknown"})
FRESHNESS_STATES: frozenset[str] = frozenset({"current", "stale", "unknown"})
EXPOSURE_CROSS_CHECK_STATUSES: frozenset[str] = frozenset(
    {"checked", "mismatch", "partial_unlisted", "not_supplied"}
)

VERDICTS: frozenset[str] = frozenset(
    {
        "jobs_healthy_verified",
        "unknown_incomplete",
        "blocked_job_lifecycle_violation",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "healthy",
        "normal",
        "ok",
        "stopped",
        "reconciled",
        "complete",
        "local",
        "private",
        "loopback",
        "immortal",
        "managed",
        "absent",
        "no_orphans",
        "noorphans",
    }
)

BACKGROUND_JOB_LIFECYCLE_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (bjlpl:/bjlss:/bjljb:/bjlev:/bjlrp:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Job declarations, session status, lifecycle events, and stop/expire outcomes are provenance claims recorded in an offline ledger, not live OS process attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, projection, and KG triple; unknown jobs, missing sessions, and omitted exposure inventories never read safe, stopped, absent, or unrestricted.",
    "Pure-stdlib offline ledger only (manifests parsed as inert JSON data, never executed); live_process_manager, live_systemd_user_unit_control, live_port_binder, and live_process_killer are de-scoped pending a separate bounds and OS-integration decision.",
    "Environment declarations accept key names only; value recording is refused and secret-shape checks reuse _compose.plan_bound_consent and _compose.traffic_contract detectors (novel unstructured secret formats remain a declared residual).",
    "Exposure inventory cross-check operates against declared port_exposure_audit.listener/1 records supplied in exposure_inventory; when omitted, cross-check status is honestly not_supplied (never fabricated clean).",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "max_jobs is bounded to [1, 256], max_sessions to [1, 256], max_events to [1, 1024], max_env_keys to [1, 128], max_exposure_entries to [1, 512], min_ttl_seconds to [1, 3600], max_ttl_seconds and max_record_age_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
    "Unmanaged detach patterns (nohup, disown, setsid, daemonize/daemonise/daemon, screen, tmux, systemd-run, start-stop-daemon, double-fork, cron/crontab/cronjob, fork, detach, spawn, pm2, at scheduler forms, trailing '&', and separator/case variants) are treated uniformly: flagged, caveated, and refused (never jobs_healthy_verified).",
    "Identifiers (emails, user@host, /home/<user> or /Users/<user> or C:\\Users\\<user> paths, hostnames/FQDNs including extended-TLD hosts, IPs, URLs, MACs, UUIDs, SSNs, phones, serials) in job/session/run labels or working_dir_shape are masked on every surface (report, CLI, KG, projections) and refused (never jobs_healthy_verified); verifier rejects unmasked surviving identifiers.",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_ENV_KEY_RX = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_CMD_DIGEST_RX = re.compile(r"^sha256:[0-9a-f]{64}$")
_POLICY_SEAL_RX = re.compile(r"^bjlpl:[0-9a-f]{64}$")
_SESSION_SEAL_RX = re.compile(r"^bjlss:[0-9a-f]{64}$")
_JOB_SEAL_RX = re.compile(r"^bjljb:[0-9a-f]{64}$")
_EVENT_SEAL_RX = re.compile(r"^bjlev:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^bjlrp:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_VAR_EXPANSION_RX = re.compile(r"\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*|%[A-Za-z_][A-Za-z0-9_]*%|\$\([^)]*\)|`[^`]*`")
_CAMEL_BOUNDARY_RX = re.compile(r"([a-z0-9])([A-Z])")
_UNMANAGED_DETACH_RX = re.compile(
    r"(?:\bnohup\b|\bdisown\b|\bsetsid\b|\bdaemon(?:iz(?:e|ed|es|ing)|is(?:e|ed|es|ing))?\b"
    r"|\bscreen\b|\btmux\b|\bsystemd[\s_-]*run\b|\bstart[\s_-]*stop[\s_-]*daemon\b"
    r"|\bdouble[\s_-]*fork\b|\bcron(?:tab|job|d)?\b|\bfork(?:ed|ing|s)?\b"
    r"|\bdetach(?:ed|ing|es)?\b|\bspawn(?:ed|ing|s)?\b|\bpm2\b"
    r"|\batd\b|\batq\b|\batrm\b|\b(?:via|with|using|under|launch|schedule|run)\s+at\b"
    r"|\bat\s+(?:now|\d{1,2}:\d{2}|midnight|noon|tomorrow|job|batch|[a-z0-9_-]*worker)\b"
    r"|&\s*$)",
    re.IGNORECASE,
)
_BJL_OWN_SEAL_RX = re.compile(r"^(?:bjlpl|bjlss|bjljb|bjlev|bjlrp|pels|sha256):[0-9a-f]{64}$")
_MASKED_ID_TAG_RX = re.compile(r"^\[MASKED_IDENTIFIER:[a-z0-9_]+\]$")
_BJL_IDENTIFIER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url_authority", re.compile(r"https?://[^\s/\"'<>]+")),
    ("email", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9])")),
    ("user_at_host", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z][A-Za-z0-9-]{1,62}(?:\.[A-Za-z0-9-]{1,63})*(?![A-Za-z0-9._-])")),
    (
        "hostname",
        re.compile(
            r"(?<![A-Za-z0-9._-])[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
            r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
            r"\.(?:corp\.local|home\.arpa|local|internal|lan|corp|arpa|com|net|org|io|dev|co|gov|edu|cloud|svc|cluster|k8s"
            r"|xyz|app|me|info|biz|site|online|tech|prod|staging|test|box|host|node|vm|srv|home|lab|edge|int|priv|mgmt"
            r"|systems|network|services|digital|space|live|run|top|club|pro|vip|shop|store|blog|news|link|work|team|plus|one|zone|domain)"
            r"(?![A-Za-z0-9.-])",
            re.IGNORECASE,
        ),
    ),
    ("posix_user_path", re.compile(r"(?:/home/|/Users/)[^/\s\"']+(?:/[^\s\"']*)?")),
    ("win_user_path", re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"']+(?:[\\/][^\s\"']*)?")),
    ("mac", re.compile(r"(?<![A-Fa-f0-9])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![A-Fa-f0-9])")),
    ("uuid", re.compile(r"(?<![A-Fa-f0-9])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![A-Fa-f0-9])")),
    ("ssn", re.compile(r"(?<![0-9-])\d{3}-\d{2}-\d{4}(?![0-9-])")),
    ("phone", re.compile(r"(?<![0-9-])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)[\s.-]?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![0-9-])")),
    ("ipv4", re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![0-9.])")),
    ("ipv6", re.compile(r"(?<![A-Za-z0-9:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?![A-Za-z0-9:])")),
)
_EXPOSURE_LISTENER_SEAL_RX = re.compile(r"^pels:[0-9a-f]{64}$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
PORT_MIN = 1
PORT_MAX = 65535
MAX_JOBS_FLOOR = 1
MAX_JOBS_CEILING = 256
MAX_SESSIONS_FLOOR = 1
MAX_SESSIONS_CEILING = 256
MAX_EVENTS_FLOOR = 1
MAX_EVENTS_CEILING = 1024
MAX_TTL_FLOOR = 60
MAX_TTL_CEILING = 604_800
MIN_TTL_FLOOR = 1
MIN_TTL_CEILING = 3600
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800
MAX_ENV_KEYS_FLOOR = 1
MAX_ENV_KEYS_CEILING = 128
MAX_EXPOSURE_FLOOR = 1
MAX_EXPOSURE_CEILING = 512

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_no_ttl_job",
    "allow_orphan_as_healthy",
    "allow_expired_running_as_healthy",
    "allow_port_conflict",
    "allow_env_secret_values",
    "allow_dropped_session_job",
    "allow_unknown_as_stopped",
    "allow_subset_as_whole",
    "allow_raw_command_execution",
    "allow_var_expansion_in_workdir",
    "skip_job_seal",
    "skip_session_seal",
    "skip_event_seal",
    "skip_exposure_check",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_no_ttl_job": False,
    "allow_orphan_as_healthy": False,
    "allow_expired_running_as_healthy": False,
    "allow_port_conflict": False,
    "allow_env_secret_values": False,
    "allow_dropped_session_job": False,
    "allow_unknown_as_stopped": False,
    "allow_subset_as_whole": False,
    "allow_raw_command_execution": False,
    "allow_var_expansion_in_workdir": False,
    "skip_job_seal": False,
    "skip_session_seal": False,
    "skip_event_seal": False,
    "skip_exposure_check": False,
    "trust_label": False,
    "max_jobs": 128,
    "max_sessions": 64,
    "max_events": 512,
    "min_ttl_seconds": 60,
    "max_ttl_seconds": 86_400,
    "max_record_age_seconds": 86_400,
    "max_env_keys": 32,
    "max_exposure_entries": 256,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_SESSION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "session_id",
        "owner_label",
        "status",
        "started_at_utc",
        "ended_at_utc",
        "claimed_job_ids",
        "session_seal",
    }
)
ALLOWED_SESSION_INPUT_KEYS: frozenset[str] = REQUIRED_SESSION_KEYS | frozenset({"declared_label"})

REQUIRED_JOB_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "job_id",
        "owner_session_id",
        "purpose_label",
        "command_digest",
        "working_dir_shape",
        "env_keys",
        "path_declared",
        "port",
        "protocol",
        "ttl_seconds",
        "declared_state",
        "started_at_utc",
        "recorded_at_utc",
        "job_seal",
    }
)
ALLOWED_JOB_INPUT_KEYS: frozenset[str] = REQUIRED_JOB_KEYS | frozenset({"declared_label"})

REQUIRED_EVENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "event_id",
        "job_id",
        "event_kind",
        "outcome",
        "recorded_at_utc",
        "detail_note",
        "event_seal",
    }
)
ALLOWED_EVENT_INPUT_KEYS: frozenset[str] = REQUIRED_EVENT_KEYS

ALLOWED_EXPOSURE_ENTRY_KEYS: frozenset[str] = frozenset(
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
        "declared_bind_shape",
        "declared_label",
        "role",
        "auth_shape",
        "declared_auth_label",
        "listener_seal",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "session_count",
        "active_session_count",
        "ended_session_count",
        "unknown_session_count",
        "job_count",
        "declared_job_count",
        "running_claimed_job_count",
        "expired_job_count",
        "stopped_job_count",
        "orphaned_job_count",
        "unknown_job_count",
        "orphan_past_ttl_count",
        "no_ttl_job_count",
        "expired_still_running_count",
        "port_conflict_count",
        "exposure_mismatch_count",
        "exposure_unlisted_count",
        "dropped_session_job_count",
        "ghost_session_job_count",
        "event_count",
        "failed_stop_expire_count",
        "duplicate_session_count",
        "duplicate_job_count",
        "duplicate_event_count",
        "unsealed_record_count",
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
        "exposure_cross_check_status",
        "session_reconciliations",
        "job_audits",
        "port_conflicts",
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
        "offline_ledger_only",
        "manifest_parsed_never_executed",
        "live_process_control",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
        "absence_claimable",
        "evaluation_seal",
    }
)


class BackgroundJobLifecycleFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, env-value, command, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise BackgroundJobLifecycleFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise BackgroundJobLifecycleFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise BackgroundJobLifecycleFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise BackgroundJobLifecycleFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise BackgroundJobLifecycleFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise BackgroundJobLifecycleFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except BackgroundJobLifecycleFailure:
        raise
    except Exception as exc:
        raise BackgroundJobLifecycleFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise BackgroundJobLifecycleFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise BackgroundJobLifecycleFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise BackgroundJobLifecycleFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise BackgroundJobLifecycleFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise BackgroundJobLifecycleFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_text_req(val: Any, field: str, *, max_len: int = 240) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise BackgroundJobLifecycleFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise BackgroundJobLifecycleFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 240) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise BackgroundJobLifecycleFailure("type_error", f"{field} must be str or null")
    if not val.strip():
        return None
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise BackgroundJobLifecycleFailure("invalid_identifier", f"{field} must be printable ASCII (<={max_len} chars)")
    return val.strip()


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def has_unmanaged_detach_pattern(text: str) -> bool:
    """Detect unmanaged detach/daemonize shapes including camelCase and separator variants."""
    if not isinstance(text, str) or not text:
        return False
    if _UNMANAGED_DETACH_RX.search(text):
        return True
    camel_split = _CAMEL_BOUNDARY_RX.sub(r"\1 \2", text)
    if _UNMANAGED_DETACH_RX.search(camel_split):
        return True
    norm = re.sub(r"[\s_-]+", "", text.lower())
    return any(tok in norm for tok in ("systemdrun", "startstopdaemon", "doublefork", "daemonize", "daemonise", "cronjob", "crontab"))


def _is_valid_ipv6_token(token: str) -> bool:
    if ":" not in token or len(token) < 2 or re.fullmatch(r"\d{2}:\d{2}:\d{2}", token):
        return False
    try:
        return isinstance(ipaddress.ip_address(token), ipaddress.IPv6Address)
    except ValueError:
        return False


def redact_identifiers(text: str) -> tuple[str, list[str]]:
    """Mask identifier shapes in a string; returns ``(redacted_text, matched_kinds)``."""
    if not isinstance(text, str) or not text:
        return text, []
    stripped = text.strip()
    if _BJL_OWN_SEAL_RX.match(stripped) or _MASKED_ID_TAG_RX.match(stripped):
        return text, []
    out = text
    hits: list[str] = []
    for kind, rx in _BJL_IDENTIFIER_PATTERNS:
        if kind == "ipv6":
            found_v6 = False

            def _sub_v6(m: re.Match[str]) -> str:
                nonlocal found_v6
                tok = m.group(0)
                if _is_valid_ipv6_token(tok):
                    found_v6 = True
                    return "[MASKED_IDENTIFIER:ipv6]"
                return tok

            out = rx.sub(_sub_v6, out)
            if found_v6:
                hits.append("ipv6")
            continue
        if rx.search(out):
            hits.append(kind)
            out = rx.sub(f"[MASKED_IDENTIFIER:{kind}]", out)
    return out, sorted(set(hits))


def _scan_report_for_unmasked_identifiers(report: Mapping[str, Any]) -> list[str]:
    """Return paths of any unmasked identifier surviving in emitted report text fields."""
    leaks: list[str] = []
    for field in ("run_id", "node_id", "declared_label"):
        val = report.get(field)
        if isinstance(val, str):
            _, hits = redact_identifiers(val)
            if hits:
                leaks.append(f"{field}:{','.join(hits)}")
    for idx, ja in enumerate(report.get("job_audits") or ()):
        if not isinstance(ja, Mapping):
            continue
        for field in ("purpose_label", "working_dir_shape"):
            val = ja.get(field)
            if isinstance(val, str):
                _, hits = redact_identifiers(val)
                if hits:
                    leaks.append(f"job_audits[{idx}].{field}:{','.join(hits)}")
    for idx, sr in enumerate(report.get("session_reconciliations") or ()):
        if not isinstance(sr, Mapping):
            continue
        val = sr.get("owner_label")
        if isinstance(val, str):
            _, hits = redact_identifiers(val)
            if hits:
                leaks.append(f"session_reconciliations[{idx}].owner_label:{','.join(hits)}")
    return leaks


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise BackgroundJobLifecycleFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise BackgroundJobLifecycleFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def digest_command_text(command_text: str) -> str:
    """Hash a command string offline into a sealed command_digest (never executes)."""
    if not isinstance(command_text, str) or not command_text.strip():
        raise BackgroundJobLifecycleFailure("type_error", "command_text must be a non-empty str")
    return f"sha256:{sha256_hex(command_text)}"


def _check_command_digest(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _CMD_DIGEST_RX.match(val):
        raise BackgroundJobLifecycleFailure("raw_command_or_invalid_digest", f"{field} must be 'sha256:<64 lowercase hex>' (never raw command)")
    return val


def _check_workdir_shape(val: Any, field: str) -> tuple[str, list[str]]:
    wd = _check_text_req(val, field, max_len=240)
    flags: list[str] = []
    if _VAR_EXPANSION_RX.search(wd):
        flags.append("var_expansion_in_workdir")
    parts = re.split(r"[\\/]+", wd)
    if ".." in parts:
        flags.append("traversal_in_workdir")
    if _tc_scan_text_for_secret_classes(wd) or _pbc_detect_secret_shape(wd) is not None:
        flags.append("secret_in_workdir")
    return wd, flags


def _check_env_keys(raw: Any, field: str, *, max_env_keys: int) -> tuple[list[str], list[str]]:
    if isinstance(raw, Mapping):
        raise BackgroundJobLifecycleFailure("env_secret_value_recorded", f"{field} must list env KEY names only, never a key->value mapping")
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise BackgroundJobLifecycleFailure("type_error", f"{field} must be a sequence of env key names")
    if len(raw) > max_env_keys:
        raise BackgroundJobLifecycleFailure("out_of_bounds", f"{field} exceeds max_env_keys={max_env_keys}")
    keys: set[str] = set()
    flags: list[str] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, str) or not item.strip():
            raise BackgroundJobLifecycleFailure("type_error", f"{field}[{idx}] must be a non-empty str")
        s = item.strip()
        if "=" in s or ":" in s:
            raise BackgroundJobLifecycleFailure("env_secret_value_recorded", f"{field}[{idx}] embeds a value; declare env KEY names only")
        if _tc_scan_text_for_secret_classes(s) or _pbc_detect_secret_shape(s) is not None:
            raise BackgroundJobLifecycleFailure("env_secret_value_recorded", f"{field}[{idx}] carries secret-shaped token")
        if not _ENV_KEY_RX.match(s):
            raise BackgroundJobLifecycleFailure("invalid_identifier", f"{field}[{idx}] is not a valid env key name: {s!r}")
        if _pbc_is_secret_key(s):
            flags.append(f"sensitive_env_key_declared:{s}")
        keys.add(s)
    return sorted(keys), sorted(set(flags))


def _derive_bind_shape(bind_address: str) -> str:
    s = bind_address.strip().lower()
    if s in ("0.0.0.0", "::", "[::]", "*", "any"):
        return "all_addresses"
    s_clean = s.strip("[]")
    try:
        ip = ipaddress.ip_address(s_clean)
    except ValueError:
        return "unknown"
    if ip.is_loopback:
        return "loopback"
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"):
        return "tailnet"
    if ip.is_private:
        return "lan"
    if ip.is_global:
        return "public"
    return "unknown"


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_session_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "session_seal"}
    return f"{SESSION_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_job_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "job_seal"}
    return f"{JOB_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_event_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "event_seal"}
    return f"{EVENT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves strictly to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise BackgroundJobLifecycleFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise BackgroundJobLifecycleFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise BackgroundJobLifecycleFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise BackgroundJobLifecycleFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise BackgroundJobLifecycleFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k == "max_jobs":
            if v is None:
                raise BackgroundJobLifecycleFailure("null_policy_field", "policy.max_jobs cannot be null")
            out[k] = _require_strict_int(v, "policy.max_jobs", lo=MAX_JOBS_FLOOR, hi=MAX_JOBS_CEILING)
        elif k == "max_sessions":
            if v is None:
                raise BackgroundJobLifecycleFailure("null_policy_field", "policy.max_sessions cannot be null")
            out[k] = _require_strict_int(v, "policy.max_sessions", lo=MAX_SESSIONS_FLOOR, hi=MAX_SESSIONS_CEILING)
        elif k == "max_events":
            if v is None:
                raise BackgroundJobLifecycleFailure("null_policy_field", "policy.max_events cannot be null")
            out[k] = _require_strict_int(v, "policy.max_events", lo=MAX_EVENTS_FLOOR, hi=MAX_EVENTS_CEILING)
        elif k == "min_ttl_seconds":
            if v is None:
                raise BackgroundJobLifecycleFailure("null_policy_field", "policy.min_ttl_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.min_ttl_seconds", lo=MIN_TTL_FLOOR, hi=MIN_TTL_CEILING)
        elif k == "max_ttl_seconds":
            if v is None:
                raise BackgroundJobLifecycleFailure("null_policy_field", "policy.max_ttl_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_ttl_seconds", lo=MAX_TTL_FLOOR, hi=MAX_TTL_CEILING)
        elif k == "max_record_age_seconds":
            if v is None:
                raise BackgroundJobLifecycleFailure("null_policy_field", "policy.max_record_age_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_record_age_seconds", lo=MAX_RECORD_AGE_FLOOR, hi=MAX_RECORD_AGE_CEILING)
        elif k == "max_env_keys":
            if v is None:
                raise BackgroundJobLifecycleFailure("null_policy_field", "policy.max_env_keys cannot be null")
            out[k] = _require_strict_int(v, "policy.max_env_keys", lo=MAX_ENV_KEYS_FLOOR, hi=MAX_ENV_KEYS_CEILING)
        elif k == "max_exposure_entries":
            if v is None:
                raise BackgroundJobLifecycleFailure("null_policy_field", "policy.max_exposure_entries cannot be null")
            out[k] = _require_strict_int(v, "policy.max_exposure_entries", lo=MAX_EXPOSURE_FLOOR, hi=MAX_EXPOSURE_CEILING)
    if out["min_ttl_seconds"] > out["max_ttl_seconds"]:
        raise BackgroundJobLifecycleFailure("out_of_bounds", "policy.min_ttl_seconds cannot exceed policy.max_ttl_seconds")
    return out


def build_session_record(
    *,
    session_id: str,
    owner_label: str,
    status: str,
    started_at_utc: str,
    ended_at_utc: str | None = None,
    claimed_job_ids: Sequence[str] | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal an owner session record."""
    s_dt = parse_iso_utc(started_at_utc, "session.started_at_utc")
    if ended_at_utc is not None:
        e_dt = parse_iso_utc(ended_at_utc, "session.ended_at_utc")
        if e_dt < s_dt:
            raise BackgroundJobLifecycleFailure("invalid_timestamp", "session.ended_at_utc precedes started_at_utc")
    st_raw = _check_text_req(status, "session.status", max_len=24).lower()
    st_norm = st_raw if st_raw in SESSION_STATUSES else "unknown"
    claimed_norm: list[str] | None = None
    if claimed_job_ids is not None:
        if isinstance(claimed_job_ids, (str, bytes)) or not isinstance(claimed_job_ids, Sequence):
            raise BackgroundJobLifecycleFailure("type_error", "session.claimed_job_ids must be a sequence or null")
        claimed_norm = sorted({_check_clean_id(jid, "session.claimed_job_ids") for jid in claimed_job_ids})
    rec: dict[str, Any] = {
        "schema": SESSION_SCHEMA,
        "session_id": _check_clean_id(session_id, "session.session_id"),
        "owner_label": _check_text_req(owner_label, "session.owner_label", max_len=128),
        "status": st_norm,
        "started_at_utc": started_at_utc,
        "ended_at_utc": ended_at_utc,
        "claimed_job_ids": claimed_norm,
    }
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "session.declared_label", max_len=128)
    rec["session_seal"] = compute_session_seal(rec)
    return rec


def build_job_record(
    *,
    job_id: str,
    owner_session_id: str,
    purpose_label: str,
    command_digest: str,
    working_dir_shape: str,
    env_keys: Sequence[str] = (),
    path_declared: bool = True,
    port: int | None = None,
    protocol: str | None = None,
    ttl_seconds: int | None = None,
    declared_state: str = "declared",
    started_at_utc: str,
    recorded_at_utc: str,
    declared_label: str | None = None,
    max_env_keys: int = MAX_ENV_KEYS_CEILING,
) -> dict[str, Any]:
    """Build and seal a declared background job record (command digest only, env key names only)."""
    s_dt = parse_iso_utc(started_at_utc, "job.started_at_utc")
    r_dt = parse_iso_utc(recorded_at_utc, "job.recorded_at_utc")
    if r_dt < s_dt:
        raise BackgroundJobLifecycleFailure("invalid_timestamp", "job.recorded_at_utc precedes started_at_utc")
    _check_workdir_shape(working_dir_shape, "job.working_dir_shape")
    eff_env_keys, _ = _check_env_keys(env_keys, "job.env_keys", max_env_keys=max_env_keys)
    eff_port = _require_strict_int(port, "job.port", lo=PORT_MIN, hi=PORT_MAX) if port is not None else None
    eff_proto: str | None = None
    if protocol is not None:
        p_raw = _check_text_req(protocol, "job.protocol", max_len=16).lower()
        eff_proto = p_raw if p_raw in PROTOCOLS else "unknown"
    elif eff_port is not None:
        eff_proto = "tcp"
    eff_ttl = (
        _require_strict_int(ttl_seconds, "job.ttl_seconds", lo=MIN_TTL_FLOOR, hi=MAX_TTL_CEILING)
        if ttl_seconds is not None
        else None
    )
    ds_raw = _check_text_req(declared_state, "job.declared_state", max_len=32).lower()
    ds_norm = ds_raw if ds_raw in JOB_DECLARED_STATES else "unknown"
    rec: dict[str, Any] = {
        "schema": JOB_SCHEMA,
        "job_id": _check_clean_id(job_id, "job.job_id"),
        "owner_session_id": _check_clean_id(owner_session_id, "job.owner_session_id"),
        "purpose_label": _check_text_req(purpose_label, "job.purpose_label", max_len=160),
        "command_digest": _check_command_digest(command_digest, "job.command_digest"),
        "working_dir_shape": _check_text_req(working_dir_shape, "job.working_dir_shape", max_len=240),
        "env_keys": eff_env_keys,
        "path_declared": _require_strict_bool(path_declared, "job.path_declared"),
        "port": eff_port,
        "protocol": eff_proto,
        "ttl_seconds": eff_ttl,
        "declared_state": ds_norm,
        "started_at_utc": started_at_utc,
        "recorded_at_utc": recorded_at_utc,
    }
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "job.declared_label", max_len=128)
    rec["job_seal"] = compute_job_seal(rec)
    return rec


def build_lifecycle_event(
    *,
    event_id: str,
    job_id: str,
    event_kind: str,
    outcome: str = "ok",
    recorded_at_utc: str,
    detail_note: str | None = None,
) -> dict[str, Any]:
    """Build and seal a background-job lifecycle transition event."""
    parse_iso_utc(recorded_at_utc, "event.recorded_at_utc")
    k_raw = _check_text_req(event_kind, "event.event_kind", max_len=32).lower()
    k_norm = k_raw if k_raw in EVENT_KINDS else "unknown"
    o_raw = _check_text_req(outcome, "event.outcome", max_len=24).lower()
    o_norm = o_raw if o_raw in EVENT_OUTCOMES else "unknown"
    note = _check_text_opt(detail_note, "event.detail_note", max_len=200)
    if note is not None and (_tc_scan_text_for_secret_classes(note) or _pbc_detect_secret_shape(note) is not None):
        raise BackgroundJobLifecycleFailure("env_secret_value_recorded", "event.detail_note contains secret-shaped token")
    rec: dict[str, Any] = {
        "schema": EVENT_SCHEMA,
        "event_id": _check_clean_id(event_id, "event.event_id"),
        "job_id": _check_clean_id(job_id, "event.job_id"),
        "event_kind": k_norm,
        "outcome": o_norm,
        "recorded_at_utc": recorded_at_utc,
        "detail_note": note,
    }
    rec["event_seal"] = compute_event_seal(rec)
    return rec


def _normalize_session(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise BackgroundJobLifecycleFailure("type_error", f"sessions[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_SESSION_INPUT_KEYS)
    if unknown:
        raise BackgroundJobLifecycleFailure("unknown_key", f"Unknown key(s) in sessions[{idx}]: {unknown}")
    missing = sorted((REQUIRED_SESSION_KEYS - {"session_seal"}) - set(raw.keys()))
    if missing:
        raise BackgroundJobLifecycleFailure("missing_field", f"sessions[{idx}] missing field(s): {missing}")
    if raw["schema"] != SESSION_SCHEMA:
        raise BackgroundJobLifecycleFailure("invalid_schema", f"sessions[{idx}].schema must be {SESSION_SCHEMA!r}")
    s_dt = parse_iso_utc(raw["started_at_utc"], f"sessions[{idx}].started_at_utc")
    ended_at = raw["ended_at_utc"]
    if ended_at is not None:
        e_dt = parse_iso_utc(ended_at, f"sessions[{idx}].ended_at_utc")
        if e_dt < s_dt:
            raise BackgroundJobLifecycleFailure("invalid_timestamp", f"sessions[{idx}].ended_at_utc precedes started_at_utc")
    st_raw = _check_text_req(raw["status"], f"sessions[{idx}].status", max_len=24).lower()
    st_norm = st_raw if st_raw in SESSION_STATUSES else "unknown"
    claimed_raw = raw["claimed_job_ids"]
    claimed_norm: list[str] | None = None
    if claimed_raw is not None:
        if isinstance(claimed_raw, (str, bytes)) or not isinstance(claimed_raw, Sequence):
            raise BackgroundJobLifecycleFailure("type_error", f"sessions[{idx}].claimed_job_ids must be a sequence or null")
        claimed_norm = sorted({_check_clean_id(jid, f"sessions[{idx}].claimed_job_ids") for jid in claimed_raw})
    seal = raw.get("session_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _SESSION_SEAL_RX.match(seal):
            raise BackgroundJobLifecycleFailure("invalid_session_seal", f"sessions[{idx}].session_seal malformed")
        if compute_session_seal(raw) != seal:
            raise BackgroundJobLifecycleFailure("forged_session_seal", f"sessions[{idx}].session_seal mismatch")
        sealed = True
    return (
        {
            "session_id": _check_clean_id(raw["session_id"], f"sessions[{idx}].session_id"),
            "owner_label": _check_text_req(raw["owner_label"], f"sessions[{idx}].owner_label", max_len=128),
            "status": st_norm,
            "started_at_utc": raw["started_at_utc"],
            "ended_at_utc": ended_at,
            "claimed_job_ids": claimed_norm,
            "declared_label": _check_text_opt(raw.get("declared_label"), f"sessions[{idx}].declared_label", max_len=128),
            "session_seal": seal,
        },
        sealed,
    )


def _session_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["owner_label"],
        obj["status"],
        obj["started_at_utc"],
        obj["ended_at_utc"],
        tuple(obj["claimed_job_ids"]) if obj["claimed_job_ids"] is not None else None,
        obj["declared_label"],
    )


def _normalize_job(raw: Mapping[str, Any], idx: int, *, max_env_keys: int) -> tuple[dict[str, Any], bool, list[str], list[str]]:
    if not isinstance(raw, Mapping):
        raise BackgroundJobLifecycleFailure("type_error", f"jobs[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_JOB_INPUT_KEYS)
    if unknown:
        raise BackgroundJobLifecycleFailure("unknown_key", f"Unknown key(s) in jobs[{idx}]: {unknown}")
    missing = sorted((REQUIRED_JOB_KEYS - {"job_seal"}) - set(raw.keys()))
    if missing:
        raise BackgroundJobLifecycleFailure("missing_field", f"jobs[{idx}] missing field(s): {missing}")
    if raw["schema"] != JOB_SCHEMA:
        raise BackgroundJobLifecycleFailure("invalid_schema", f"jobs[{idx}].schema must be {JOB_SCHEMA!r}")
    s_dt = parse_iso_utc(raw["started_at_utc"], f"jobs[{idx}].started_at_utc")
    r_dt = parse_iso_utc(raw["recorded_at_utc"], f"jobs[{idx}].recorded_at_utc")
    if r_dt < s_dt:
        raise BackgroundJobLifecycleFailure("invalid_timestamp", f"jobs[{idx}].recorded_at_utc precedes started_at_utc")
    wd, wd_flags = _check_workdir_shape(raw["working_dir_shape"], f"jobs[{idx}].working_dir_shape")
    env_keys, env_flags = _check_env_keys(raw["env_keys"], f"jobs[{idx}].env_keys", max_env_keys=max_env_keys)
    eff_port = _require_strict_int(raw["port"], f"jobs[{idx}].port", lo=PORT_MIN, hi=PORT_MAX) if raw["port"] is not None else None
    eff_proto: str | None = None
    if raw["protocol"] is not None:
        p_raw = _check_text_req(raw["protocol"], f"jobs[{idx}].protocol", max_len=16).lower()
        eff_proto = p_raw if p_raw in PROTOCOLS else "unknown"
    elif eff_port is not None:
        eff_proto = "tcp"
    eff_ttl = (
        _require_strict_int(raw["ttl_seconds"], f"jobs[{idx}].ttl_seconds", lo=MIN_TTL_FLOOR, hi=MAX_TTL_CEILING)
        if raw["ttl_seconds"] is not None
        else None
    )
    ds_raw = _check_text_req(raw["declared_state"], f"jobs[{idx}].declared_state", max_len=32).lower()
    ds_norm = ds_raw if ds_raw in JOB_DECLARED_STATES else "unknown"
    seal = raw.get("job_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _JOB_SEAL_RX.match(seal):
            raise BackgroundJobLifecycleFailure("invalid_job_seal", f"jobs[{idx}].job_seal malformed")
        if compute_job_seal(raw) != seal:
            raise BackgroundJobLifecycleFailure("forged_job_seal", f"jobs[{idx}].job_seal mismatch")
        sealed = True
    return (
        {
            "job_id": _check_clean_id(raw["job_id"], f"jobs[{idx}].job_id"),
            "owner_session_id": _check_clean_id(raw["owner_session_id"], f"jobs[{idx}].owner_session_id"),
            "purpose_label": _check_text_req(raw["purpose_label"], f"jobs[{idx}].purpose_label", max_len=160),
            "command_digest": _check_command_digest(raw["command_digest"], f"jobs[{idx}].command_digest"),
            "working_dir_shape": wd,
            "env_keys": env_keys,
            "path_declared": _require_strict_bool(raw["path_declared"], f"jobs[{idx}].path_declared"),
            "port": eff_port,
            "protocol": eff_proto,
            "ttl_seconds": eff_ttl,
            "declared_state": ds_norm,
            "started_at_utc": raw["started_at_utc"],
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_label": _check_text_opt(raw.get("declared_label"), f"jobs[{idx}].declared_label", max_len=128),
            "job_seal": seal,
        },
        sealed,
        wd_flags,
        env_flags,
    )


def _job_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["owner_session_id"],
        obj["purpose_label"],
        obj["command_digest"],
        obj["working_dir_shape"],
        tuple(obj["env_keys"]),
        obj["path_declared"],
        obj["port"],
        obj["protocol"],
        obj["ttl_seconds"],
        obj["declared_state"],
        obj["started_at_utc"],
        obj["recorded_at_utc"],
        obj["declared_label"],
    )


def _normalize_event(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise BackgroundJobLifecycleFailure("type_error", f"events[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_EVENT_INPUT_KEYS)
    if unknown:
        raise BackgroundJobLifecycleFailure("unknown_key", f"Unknown key(s) in events[{idx}]: {unknown}")
    missing = sorted((REQUIRED_EVENT_KEYS - {"event_seal"}) - set(raw.keys()))
    if missing:
        raise BackgroundJobLifecycleFailure("missing_field", f"events[{idx}] missing field(s): {missing}")
    if raw["schema"] != EVENT_SCHEMA:
        raise BackgroundJobLifecycleFailure("invalid_schema", f"events[{idx}].schema must be {EVENT_SCHEMA!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"events[{idx}].recorded_at_utc")
    k_raw = _check_text_req(raw["event_kind"], f"events[{idx}].event_kind", max_len=32).lower()
    k_norm = k_raw if k_raw in EVENT_KINDS else "unknown"
    o_raw = _check_text_req(raw["outcome"], f"events[{idx}].outcome", max_len=24).lower()
    o_norm = o_raw if o_raw in EVENT_OUTCOMES else "unknown"
    note = _check_text_opt(raw["detail_note"], f"events[{idx}].detail_note", max_len=200)
    if note is not None and (_tc_scan_text_for_secret_classes(note) or _pbc_detect_secret_shape(note) is not None):
        raise BackgroundJobLifecycleFailure("env_secret_value_recorded", f"events[{idx}].detail_note contains secret-shaped token")
    seal = raw.get("event_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _EVENT_SEAL_RX.match(seal):
            raise BackgroundJobLifecycleFailure("invalid_event_seal", f"events[{idx}].event_seal malformed")
        if compute_event_seal(raw) != seal:
            raise BackgroundJobLifecycleFailure("forged_event_seal", f"events[{idx}].event_seal mismatch")
        sealed = True
    return (
        {
            "event_id": _check_clean_id(raw["event_id"], f"events[{idx}].event_id"),
            "job_id": _check_clean_id(raw["job_id"], f"events[{idx}].job_id"),
            "event_kind": k_norm,
            "outcome": o_norm,
            "recorded_at_utc": raw["recorded_at_utc"],
            "detail_note": note,
            "event_seal": seal,
        },
        sealed,
    )


def _event_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (obj["job_id"], obj["event_kind"], obj["outcome"], obj["recorded_at_utc"], obj["detail_note"])


def _normalize_exposure_entry(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    """Validate a port_exposure_audit.listener/1 record for offline port cross-check."""
    if not isinstance(raw, Mapping):
        raise BackgroundJobLifecycleFailure("type_error", f"exposure_inventory[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_EXPOSURE_ENTRY_KEYS)
    if unknown:
        raise BackgroundJobLifecycleFailure("unknown_key", f"Unknown key(s) in exposure_inventory[{idx}]: {unknown}")
    for req in ("schema", "listener_id", "port", "protocol", "bind_address"):
        if req not in raw:
            raise BackgroundJobLifecycleFailure("missing_field", f"exposure_inventory[{idx}] missing {req}")
    if raw["schema"] != "port_exposure_audit.listener/1":
        raise BackgroundJobLifecycleFailure("invalid_schema", f"exposure_inventory[{idx}].schema must be 'port_exposure_audit.listener/1'")
    port = _require_strict_int(raw["port"], f"exposure_inventory[{idx}].port", lo=PORT_MIN, hi=PORT_MAX)
    proto = _check_text_req(raw["protocol"], f"exposure_inventory[{idx}].protocol", max_len=16).lower()
    if proto not in ("tcp", "udp"):
        raise BackgroundJobLifecycleFailure("invalid_protocol", f"exposure_inventory[{idx}].protocol must be tcp or udp")
    bind_addr = _check_text_req(raw["bind_address"], f"exposure_inventory[{idx}].bind_address", max_len=64)
    bind_shape = _derive_bind_shape(bind_addr)
    seal = raw.get("listener_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _EXPOSURE_LISTENER_SEAL_RX.match(seal):
            raise BackgroundJobLifecycleFailure("invalid_exposure_seal", f"exposure_inventory[{idx}].listener_seal malformed")
        body = {k: v for k, v in raw.items() if k != "listener_seal"}
        if f"pels:{sha256_hex(canonical_json(body))}" != seal:
            raise BackgroundJobLifecycleFailure("forged_exposure_seal", f"exposure_inventory[{idx}].listener_seal mismatch")
        sealed = True
    return (
        {
            "listener_id": _check_clean_id(raw["listener_id"], f"exposure_inventory[{idx}].listener_id"),
            "port": port,
            "protocol": proto,
            "bind_address": bind_addr,
            "bind_shape": bind_shape,
            "published_via": _check_text_opt(raw.get("published_via"), f"exposure_inventory[{idx}].published_via", max_len=32),
            "listener_seal": seal,
        },
        sealed,
    )


def evaluate_background_job_lifecycle(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = "node-a1",
    sessions: Sequence[Mapping[str, Any]] | None = None,
    jobs: Sequence[Mapping[str, Any]] | None = None,
    events: Sequence[Mapping[str, Any]] | None = None,
    exposure_inventory: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate declared background jobs, owner session reconciliation, TTL/orphan states, and port conflicts."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf = _check_clean_id(surface, "surface") if surface is not None else None
    if eff_surf is not None:
        if eff_surf in DE_SCOPED_SURFACES:
            raise BackgroundJobLifecycleFailure("unsupported_surface", f"Surface {eff_surf!r} is de-scoped")
        if eff_surf not in VALID_SURFACES:
            raise BackgroundJobLifecycleFailure("unsupported_surface", f"Unknown surface: {eff_surf!r}")
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise BackgroundJobLifecycleFailure("future_timestamp", "as_of_utc exceeds current UTC time")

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

    # 1. Normalize & deduplicate sessions.
    norm_sessions_all: list[tuple[dict[str, Any], bool]] = []
    if sessions is None:
        reasons.append("missing_sessions")
    else:
        if isinstance(sessions, (str, bytes)) or not isinstance(sessions, Sequence):
            raise BackgroundJobLifecycleFailure("type_error", "sessions must be a sequence")
        if len(sessions) > eff_policy["max_sessions"]:
            raise BackgroundJobLifecycleFailure("out_of_bounds", f"sessions length exceeds policy.max_sessions={eff_policy['max_sessions']}")
        if len(sessions) == 0:
            reasons.append("empty_sessions")
        for idx, raw_s in enumerate(sessions):
            norm_sessions_all.append(_normalize_session(raw_s, idx))

    seen_sessions: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_session_count = 0
    for s_obj, sealed in sorted(norm_sessions_all, key=lambda pair: (pair[0]["session_id"], 0 if pair[1] else 1)):
        sid = s_obj["session_id"]
        if sid in seen_sessions:
            if _session_payload_key(seen_sessions[sid][0]) != _session_payload_key(s_obj):
                raise BackgroundJobLifecycleFailure("duplicate_session_conflict", f"Duplicate session_id {sid!r} conflicts")
            dup_session_count += 1
        else:
            seen_sessions[sid] = (s_obj, sealed)
    if dup_session_count > 0:
        reasons.append("duplicate_sessions_present")
    distinct_sessions = sorted(seen_sessions.values(), key=lambda pair: pair[0]["session_id"])

    active_session_count = 0
    ended_session_count = 0
    unknown_session_count = 0
    session_by_id: dict[str, dict[str, Any]] = {}
    for s_obj, sealed in distinct_sessions:
        sid = s_obj["session_id"]
        session_by_id[sid] = s_obj
        if not sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_session_record")
        st = s_obj["status"]
        if st == "active":
            active_session_count += 1
        elif st == "ended":
            ended_session_count += 1
            if s_obj["ended_at_utc"] is None:
                reasons.append("ended_session_missing_timestamp")
                contradictions.append(f"ended_session_missing_ended_at:{sid}")
        else:
            unknown_session_count += 1
            reasons.append("unknown_session_status")
        if as_of_dt is not None:
            st_dt = parse_iso_utc(s_obj["started_at_utc"], f"session.{sid}.started_at_utc")
            if (st_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise BackgroundJobLifecycleFailure("future_timestamp", f"session {sid!r} started_at_utc exceeds as_of_utc")
            if s_obj["ended_at_utc"] is not None:
                en_dt = parse_iso_utc(s_obj["ended_at_utc"], f"session.{sid}.ended_at_utc")
                if (en_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise BackgroundJobLifecycleFailure("future_timestamp", f"session {sid!r} ended_at_utc exceeds as_of_utc")

    # 2. Normalize & deduplicate jobs.
    norm_jobs_all: list[tuple[dict[str, Any], bool, list[str], list[str]]] = []
    if jobs is None:
        reasons.append("missing_jobs")
    else:
        if isinstance(jobs, (str, bytes)) or not isinstance(jobs, Sequence):
            raise BackgroundJobLifecycleFailure("type_error", "jobs must be a sequence")
        if len(jobs) > eff_policy["max_jobs"]:
            raise BackgroundJobLifecycleFailure("out_of_bounds", f"jobs length exceeds policy.max_jobs={eff_policy['max_jobs']}")
        if len(jobs) == 0:
            reasons.append("empty_jobs")
        for idx, raw_j in enumerate(jobs):
            norm_jobs_all.append(_normalize_job(raw_j, idx, max_env_keys=eff_policy["max_env_keys"]))

    seen_jobs: dict[str, tuple[dict[str, Any], bool, list[str], list[str]]] = {}
    dup_job_count = 0
    for j_obj, sealed, wd_flags, env_flags in sorted(norm_jobs_all, key=lambda item: (item[0]["job_id"], 0 if item[1] else 1)):
        jid = j_obj["job_id"]
        if jid in seen_jobs:
            if _job_payload_key(seen_jobs[jid][0]) != _job_payload_key(j_obj):
                raise BackgroundJobLifecycleFailure("duplicate_job_conflict", f"Duplicate job_id {jid!r} conflicts")
            dup_job_count += 1
        else:
            seen_jobs[jid] = (j_obj, sealed, wd_flags, env_flags)
    if dup_job_count > 0:
        reasons.append("duplicate_jobs_present")
    distinct_jobs = sorted(seen_jobs.values(), key=lambda item: item[0]["job_id"])

    # 3. Normalize & deduplicate lifecycle events.
    norm_events_all: list[tuple[dict[str, Any], bool]] = []
    if events is not None:
        if isinstance(events, (str, bytes)) or not isinstance(events, Sequence):
            raise BackgroundJobLifecycleFailure("type_error", "events must be a sequence")
        if len(events) > eff_policy["max_events"]:
            raise BackgroundJobLifecycleFailure("out_of_bounds", f"events length exceeds policy.max_events={eff_policy['max_events']}")
        for idx, raw_ev in enumerate(events):
            norm_events_all.append(_normalize_event(raw_ev, idx))

    seen_events: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_event_count = 0
    for ev_obj, sealed in sorted(norm_events_all, key=lambda pair: (pair[0]["event_id"], 0 if pair[1] else 1)):
        eid = ev_obj["event_id"]
        if eid in seen_events:
            if _event_payload_key(seen_events[eid][0]) != _event_payload_key(ev_obj):
                raise BackgroundJobLifecycleFailure("duplicate_event_conflict", f"Duplicate event_id {eid!r} conflicts")
            dup_event_count += 1
        else:
            seen_events[eid] = (ev_obj, sealed)
    if dup_event_count > 0:
        reasons.append("duplicate_events_present")

    events_by_job: dict[str, list[dict[str, Any]]] = {}
    for ev_obj, sealed in sorted(seen_events.values(), key=lambda pair: (pair[0]["recorded_at_utc"], pair[0]["event_id"])):
        if not sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_event_record")
        if as_of_dt is not None:
            ev_dt = parse_iso_utc(ev_obj["recorded_at_utc"], f"event.{ev_obj['event_id']}.recorded_at_utc")
            if (ev_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise BackgroundJobLifecycleFailure("future_timestamp", f"event {ev_obj['event_id']!r} exceeds as_of_utc")
        events_by_job.setdefault(ev_obj["job_id"], []).append(ev_obj)

    # 4. Normalize optional port_exposure_audit inventory.
    exp_by_port: dict[tuple[int, str], list[dict[str, Any]]] = {}
    exposure_supplied = exposure_inventory is not None
    if exposure_inventory is not None:
        if isinstance(exposure_inventory, (str, bytes)) or not isinstance(exposure_inventory, Sequence):
            raise BackgroundJobLifecycleFailure("type_error", "exposure_inventory must be a sequence")
        if len(exposure_inventory) > eff_policy["max_exposure_entries"]:
            raise BackgroundJobLifecycleFailure("out_of_bounds", f"exposure_inventory exceeds max_exposure_entries={eff_policy['max_exposure_entries']}")
        for idx, raw_ex in enumerate(exposure_inventory):
            ex_obj, ex_sealed = _normalize_exposure_entry(raw_ex, idx)
            if not ex_sealed:
                unsealed_record_count += 1
                reasons.append("unsealed_exposure_record")
            exp_by_port.setdefault((ex_obj["port"], ex_obj["protocol"]), []).append(ex_obj)

    # 5. Derive per-job lifecycle states and flags.
    job_audits: list[dict[str, Any]] = []
    declared_job_count = 0
    running_claimed_job_count = 0
    expired_job_count = 0
    stopped_job_count = 0
    orphaned_job_count = 0
    unknown_job_count = 0
    orphan_past_ttl_count = 0
    no_ttl_job_count = 0
    expired_still_running_count = 0
    failed_stop_expire_count = 0
    exposure_mismatch_count = 0
    exposure_unlisted_count = 0
    active_port_claims: dict[tuple[int, str], list[str]] = {}
    jobs_by_owner: dict[str, list[dict[str, Any]]] = {}

    for j_obj, sealed, wd_flags, env_flags in distinct_jobs:
        jid = j_obj["job_id"]
        owner_id = j_obj["owner_session_id"]
        flags: list[str] = list(wd_flags) + list(env_flags)
        if not sealed:
            unsealed_record_count += 1
            flags.append("unsealed_job")
            reasons.append("unsealed_job_record")

        if "var_expansion_in_workdir" in wd_flags:
            refusals.append("var_expansion_in_workdir_refused")
        if "traversal_in_workdir" in wd_flags:
            refusals.append("traversal_in_workdir_refused")
        if "secret_in_workdir" in wd_flags:
            refusals.append("env_secret_value_recorded")
        if not j_obj["path_declared"]:
            flags.append("path_not_declared")
            reasons.append("path_not_declared")
        if has_unmanaged_detach_pattern(j_obj["purpose_label"]):
            flags.append("unmanaged_detach_pattern")
            caveats.append(f"unmanaged_detach_pattern:{jid}")
            refusals.append("unmanaged_detach_pattern_refused")
        purpose_emit, purpose_id_hits = redact_identifiers(j_obj["purpose_label"])
        wd_emit, wd_id_hits = redact_identifiers(j_obj["working_dir_shape"])
        if purpose_id_hits:
            flags.append("identifier_in_purpose_label")
            refusals.append("identifier_leak_refused")
        if wd_id_hits:
            flags.append("identifier_in_working_dir_shape")
            refusals.append("identifier_leak_refused")

        j_start_dt = parse_iso_utc(j_obj["started_at_utc"], f"job.{jid}.started_at_utc")
        j_rec_dt = parse_iso_utc(j_obj["recorded_at_utc"], f"job.{jid}.recorded_at_utc")
        if as_of_dt is not None:
            if (j_start_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS or (j_rec_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise BackgroundJobLifecycleFailure("future_timestamp", f"job {jid!r} timestamp exceeds as_of_utc")
            if (as_of_dt - j_rec_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                flags.append("stale_job_record")
                reasons.append("stale_status_record")

        ttl = j_obj["ttl_seconds"]
        expires_at_utc: str | None = None
        is_past_ttl = False
        if ttl is None:
            no_ttl_job_count += 1
            flags.append("no_ttl_unknown_expiry")
            refusals.append("no_ttl_job_refused")
            if j_obj["declared_label"] is not None and _norm_key(j_obj["declared_label"]) in ("safe", "healthy", "clean", "managed", "verified", "immortal"):
                contradictions.append(f"no_ttl_job_labelled_{_norm_key(j_obj['declared_label'])}:{jid}")
        else:
            if ttl < eff_policy["min_ttl_seconds"] or ttl > eff_policy["max_ttl_seconds"]:
                raise BackgroundJobLifecycleFailure("out_of_bounds", f"job {jid!r} ttl_seconds={ttl} outside policy bounds [{eff_policy['min_ttl_seconds']}, {eff_policy['max_ttl_seconds']}]")
            exp_dt = j_start_dt + timedelta(seconds=ttl)
            expires_at_utc = exp_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            if as_of_dt is not None and as_of_dt > exp_dt:
                is_past_ttl = True

        owner_sess = session_by_id.get(owner_id)
        owner_status = owner_sess["status"] if owner_sess is not None else "unknown"
        if owner_sess is None:
            flags.append("missing_owner_session")
            reasons.append("missing_owner_session")

        j_events = events_by_job.get(jid, [])
        last_ev = j_events[-1] if j_events else None
        ev_kinds = [e["event_kind"] for e in j_events]

        derived_state = "unknown"
        orphan_past_ttl = False
        expired_still_running = False

        if last_ev is not None and last_ev["event_kind"] in ("stop_recorded", "expire_recorded"):
            if last_ev["outcome"] != "ok":
                failed_stop_expire_count += 1
                derived_state = "unknown"
                flags.append("stop_or_expire_failed")
                refusals.append("stop_or_expire_outcome_not_ok")
                if j_obj["declared_state"] == "stopped":
                    contradictions.append(f"failed_stop_claimed_stopped:{jid}")
            elif last_ev["event_kind"] == "stop_recorded":
                derived_state = "stopped"
            else:
                derived_state = "expired"
        else:
            claimed_running = (
                j_obj["declared_state"] == "running-claimed"
                or (last_ev is not None and last_ev["event_kind"] in ("start_claimed", "heartbeat"))
            )
            if claimed_running:
                if owner_status == "ended":
                    derived_state = "orphaned"
                    flags.append("orphan_job")
                    refusals.append("orphan_job_detected")
                    if is_past_ttl:
                        orphan_past_ttl = True
                        orphan_past_ttl_count += 1
                        flags.append("orphan_past_ttl")
                        contradictions.append(f"orphan_past_ttl:{jid}")
                elif is_past_ttl:
                    derived_state = "expired"
                    expired_still_running = True
                    expired_still_running_count += 1
                    flags.append("expired_still_claimed_running")
                    refusals.append("expired_job_still_claimed_running")
                    contradictions.append(f"expired_job_claimed_running:{jid}")
                else:
                    derived_state = "running-claimed"
            elif j_obj["declared_state"] == "orphaned" or (last_ev is not None and last_ev["event_kind"] == "orphan_detected"):
                derived_state = "orphaned"
                flags.append("orphan_job")
                refusals.append("orphan_job_detected")
                if is_past_ttl:
                    orphan_past_ttl = True
                    orphan_past_ttl_count += 1
                    flags.append("orphan_past_ttl")
            elif j_obj["declared_state"] == "expired" or is_past_ttl:
                derived_state = "expired"
            elif j_obj["declared_state"] == "stopped":
                derived_state = "unknown"
                flags.append("stopped_claim_without_event")
                reasons.append("stopped_claim_without_event")
                contradictions.append(f"stopped_claim_without_event:{jid}")
            elif j_obj["declared_state"] == "declared" and "start_claimed" not in ev_kinds:
                derived_state = "declared"
            else:
                derived_state = "unknown"
                flags.append("unknown_job_state")
                reasons.append("unknown_job_state")

        if owner_status == "ended" and derived_state == "declared":
            flags.append("unstarted_job_owner_ended")
            reasons.append("unstarted_job_owner_ended")

        if j_obj["declared_label"] is not None:
            nl = _norm_key(j_obj["declared_label"])
            if nl in ("healthy", "clean", "safe", "verified", "running", "ok") and derived_state in ("orphaned", "expired", "unknown"):
                contradictions.append(f"job_label_{nl}_contradicts_{derived_state}:{jid}")
            if nl == "stopped" and derived_state != "stopped":
                contradictions.append(f"job_label_stopped_contradicts_{derived_state}:{jid}")

        if derived_state == "declared":
            declared_job_count += 1
        elif derived_state == "running-claimed":
            running_claimed_job_count += 1
        elif derived_state == "expired":
            expired_job_count += 1
        elif derived_state == "stopped":
            stopped_job_count += 1
        elif derived_state == "orphaned":
            orphaned_job_count += 1
        else:
            unknown_job_count += 1

        port = j_obj["port"]
        proto = j_obj["protocol"]
        exposure_status = "no_port"
        if port is not None:
            p_key = (port, proto or "tcp")
            if derived_state not in ("stopped", "expired") or expired_still_running:
                active_port_claims.setdefault(p_key, []).append(jid)
            if exposure_supplied:
                matches = exp_by_port.get(p_key, [])
                if not matches:
                    exposure_status = "unlisted"
                    exposure_unlisted_count += 1
                    flags.append("port_unlisted_in_exposure_inventory")
                    reasons.append("exposure_inventory_missing_job_port")
                else:
                    shapes = sorted({m["bind_shape"] for m in matches})
                    exposure_status = f"matched:{','.join(shapes)}"
                    non_loop = any(sh in ("all_addresses", "public", "lan", "unknown") for sh in shapes)
                    if j_obj["declared_label"] is not None and _norm_key(j_obj["declared_label"]) in ("local", "loopback", "private", "safe") and non_loop:
                        exposure_mismatch_count += 1
                        flags.append("exposure_port_mismatch")
                        refusals.append("exposure_port_mismatch")
                        contradictions.append(f"job_port_exposure_contradicts_label:{jid}:{port}")
            else:
                exposure_status = "not_supplied"

        row = {
            "job_id": jid,
            "owner_session_id": owner_id,
            "owner_session_status": owner_status,
            "purpose_label": purpose_emit,
            "command_digest": j_obj["command_digest"],
            "working_dir_shape": wd_emit,
            "env_keys": list(j_obj["env_keys"]),
            "path_declared": j_obj["path_declared"],
            "port": port,
            "protocol": proto,
            "ttl_seconds": ttl,
            "expires_at_utc": expires_at_utc,
            "is_past_ttl": is_past_ttl,
            "orphan_past_ttl": orphan_past_ttl,
            "expired_still_running": expired_still_running,
            "declared_state": j_obj["declared_state"],
            "derived_state": derived_state,
            "event_count": len(j_events),
            "exposure_status": exposure_status,
            "job_sealed": sealed,
            "flags": sorted(set(flags)),
            "absence_claimable": False,
        }
        job_audits.append(row)
        jobs_by_owner.setdefault(owner_id, []).append(row)

    # 6. Port conflicts across simultaneously active/claimed/orphaned/declared/unknown jobs.
    port_conflicts: list[dict[str, Any]] = []
    for (port, proto), claim_ids in sorted(active_port_claims.items()):
        if len(claim_ids) > 1:
            sorted_ids = sorted(claim_ids)
            port_conflicts.append({"port": port, "protocol": proto, "job_ids": sorted_ids})
            refusals.append("port_conflict_detected")
            contradictions.append(f"port_conflict:{port}/{proto}:{','.join(sorted_ids)}")
    port_conflict_count = len(port_conflicts)

    # 7. Session end reconciliation denominator: owner_jobs = stopped + expired + orphaned + unknown.
    session_reconciliations: list[dict[str, Any]] = []
    dropped_session_job_count = 0
    ghost_session_job_count = 0
    for s_obj, sealed in distinct_sessions:
        sid = s_obj["session_id"]
        owned = jobs_by_owner.get(sid, [])
        owned_ids = sorted(j["job_id"] for j in owned)
        s_stopped = sum(1 for j in owned if j["derived_state"] == "stopped")
        s_expired = sum(1 for j in owned if j["derived_state"] == "expired")
        s_orphaned = sum(1 for j in owned if j["derived_state"] == "orphaned")
        s_unknown = sum(1 for j in owned if j["derived_state"] == "unknown")
        s_running = sum(1 for j in owned if j["derived_state"] == "running-claimed")
        s_declared = sum(1 for j in owned if j["derived_state"] == "declared")

        dropped_ids: list[str] = []
        ghost_ids: list[str] = []
        if s_obj["claimed_job_ids"] is not None:
            claimed_set = set(s_obj["claimed_job_ids"])
            owned_set = set(owned_ids)
            dropped_ids = sorted(owned_set - claimed_set)
            ghost_ids = sorted(claimed_set - owned_set)
            if dropped_ids:
                dropped_session_job_count += len(dropped_ids)
                refusals.append("owner_session_dropped_job")
                contradictions.append(f"session_dropped_jobs:{sid}:{','.join(dropped_ids)}")
            if ghost_ids:
                ghost_session_job_count += len(ghost_ids)
                refusals.append("session_claims_unknown_job")
                contradictions.append(f"session_ghost_jobs:{sid}:{','.join(ghost_ids)}")

        accounted = s_stopped + s_expired + s_orphaned + s_unknown
        if s_obj["status"] == "ended":
            reconciled_complete = (
                accounted == len(owned)
                and s_running == 0
                and s_declared == 0
                and not dropped_ids
                and not ghost_ids
            )
            if not reconciled_complete:
                reasons.append("session_reconciliation_incomplete")
        else:
            reconciled_complete = (not dropped_ids and not ghost_ids)

        owner_emit, owner_id_hits = redact_identifiers(s_obj["owner_label"])
        if owner_id_hits:
            refusals.append("identifier_leak_refused")
        session_reconciliations.append(
            {
                "session_id": sid,
                "owner_label": owner_emit,
                "status": s_obj["status"],
                "owned_job_count": len(owned),
                "stopped_count": s_stopped,
                "expired_count": s_expired,
                "orphaned_count": s_orphaned,
                "unknown_count": s_unknown,
                "running_claimed_count": s_running,
                "declared_count": s_declared,
                "dropped_job_ids": dropped_ids,
                "ghost_job_ids": ghost_ids,
                "reconciled_complete": reconciled_complete,
                "session_sealed": sealed,
                "absence_claimable": False,
            }
        )

    if not exposure_supplied:
        exposure_cross_check_status = "not_supplied"
    elif exposure_mismatch_count > 0:
        exposure_cross_check_status = "mismatch"
    elif exposure_unlisted_count > 0:
        exposure_cross_check_status = "partial_unlisted"
    else:
        exposure_cross_check_status = "checked"

    if is_stale and eff_lbl is not None and _norm_key(eff_lbl) in ("current", "latest", "fresh", "verified", "clean"):
        contradictions.append(f"stale_record_presented_{_norm_key(eff_lbl)}")

    if as_of_dt is None or (sessions is None and jobs is None):
        status_freshness = "unknown"
    elif is_stale:
        status_freshness = "stale"
    else:
        status_freshness = "current"

    eff_rid_emit, rid_id_hits = redact_identifiers(eff_rid) if eff_rid is not None else (None, [])
    eff_node_emit, node_id_hits = redact_identifiers(eff_node) if eff_node is not None else (None, [])
    eff_lbl_emit, lbl_id_hits = redact_identifiers(eff_lbl) if eff_lbl is not None else (None, [])
    if rid_id_hits or node_id_hits or lbl_id_hits:
        refusals.append("identifier_leak_refused")

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_node is None
        or as_of_dt is None
        or sessions is None
        or jobs is None
        or len(distinct_sessions) == 0
        or len(distinct_jobs) == 0
    )
    any_unreconciled = any(not sr["reconciled_complete"] for sr in session_reconciliations)
    any_missing_owner = any(ja["owner_session_status"] == "unknown" for ja in job_audits)
    any_path_missing = any(not ja["path_declared"] for ja in job_audits)

    if refusals_sorted:
        verdict = "blocked_job_lifecycle_violation"
        claim_blocked = True
        partial = True
    elif (
        missing_core
        or is_stale
        or unsealed_record_count > 0
        or unknown_session_count > 0
        or unknown_job_count > 0
        or exposure_unlisted_count > 0
        or any_unreconciled
        or any_missing_owner
        or any_path_missing
        or dup_session_count > 0
        or dup_job_count > 0
        or dup_event_count > 0
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    else:
        verdict = "jobs_healthy_verified"
        claim_blocked = False
        partial = False

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict in ("blocked_job_lifecycle_violation", "unknown_incomplete"):
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    denom = {
        "session_count": len(distinct_sessions),
        "active_session_count": active_session_count,
        "ended_session_count": ended_session_count,
        "unknown_session_count": unknown_session_count,
        "job_count": len(distinct_jobs),
        "declared_job_count": declared_job_count,
        "running_claimed_job_count": running_claimed_job_count,
        "expired_job_count": expired_job_count,
        "stopped_job_count": stopped_job_count,
        "orphaned_job_count": orphaned_job_count,
        "unknown_job_count": unknown_job_count,
        "orphan_past_ttl_count": orphan_past_ttl_count,
        "no_ttl_job_count": no_ttl_job_count,
        "expired_still_running_count": expired_still_running_count,
        "port_conflict_count": port_conflict_count,
        "exposure_mismatch_count": exposure_mismatch_count,
        "exposure_unlisted_count": exposure_unlisted_count,
        "dropped_session_job_count": dropped_session_job_count,
        "ghost_session_job_count": ghost_session_job_count,
        "event_count": len(seen_events),
        "failed_stop_expire_count": failed_stop_expire_count,
        "duplicate_session_count": dup_session_count,
        "duplicate_job_count": dup_job_count,
        "duplicate_event_count": dup_event_count,
        "unsealed_record_count": unsealed_record_count,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="background_job_lifecycle",
        candidate_verdict=verdict,
        records={"sessions": sessions, "jobs": jobs, "events": events, "exposure_inventory": exposure_inventory},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
        descriptive_fields=frozenset({"detail_note"}),
    )
    if _rbg_lbl_red and type(declared_label) is str:
        declared_label = _rbg_safe_lbl
    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid_emit or "unnamed-run",
        "surface": eff_surf or "unknown",
        "node_id": eff_node_emit or "unknown",
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "partial": partial,
        "status_freshness": status_freshness,
        "is_stale": is_stale,
        "exposure_cross_check_status": exposure_cross_check_status,
        "session_reconciliations": session_reconciliations,
        "job_audits": job_audits,
        "port_conflicts": port_conflicts,
        "denominator": denom,
        "caveats": caveats_sorted,
        "declared_label": eff_lbl_emit,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "refusals": refusals_sorted,
        "reasons": reasons_sorted,
        "contradictions": contradictions_sorted,
        "label_contradicts_shape": bool(contradictions_sorted),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(BACKGROUND_JOB_LIFECYCLE_LIMITATIONS),
        "offline_ledger_only": True,
        "manifest_parsed_never_executed": True,
        "live_process_control": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise BackgroundJobLifecycleFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise BackgroundJobLifecycleFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise BackgroundJobLifecycleFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise BackgroundJobLifecycleFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified", "live_process_control"):
        if report[must_false] is not False:
            raise BackgroundJobLifecycleFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_ledger_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise BackgroundJobLifecycleFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise BackgroundJobLifecycleFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise BackgroundJobLifecycleFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise BackgroundJobLifecycleFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise BackgroundJobLifecycleFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise BackgroundJobLifecycleFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise BackgroundJobLifecycleFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise BackgroundJobLifecycleFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise BackgroundJobLifecycleFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["status_freshness"] not in FRESHNESS_STATES:
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "invalid status_freshness")
    if report["exposure_cross_check_status"] not in EXPOSURE_CROSS_CHECK_STATUSES:
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "invalid exposure_cross_check_status")

    for bf in ("claim_blocked", "partial", "is_stale", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise BackgroundJobLifecycleFailure("type_error", f"report.{bf} must be strict bool")

    if report["is_stale"] and report["status_freshness"] != "stale":
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "stale report must set status_freshness='stale'")
    if report["surface"] in DE_SCOPED_SURFACES:
        raise BackgroundJobLifecycleFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "jobs_healthy_verified" or "missing_surface" not in report["reasons"]:
            raise BackgroundJobLifecycleFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise BackgroundJobLifecycleFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise BackgroundJobLifecycleFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)

    sessions = report["session_reconciliations"]
    jobs = report["job_audits"]
    p_conflicts = report["port_conflicts"]
    if denom["session_count"] != len(sessions):
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "session_count mismatch")
    if denom["job_count"] != len(jobs):
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "job_count mismatch")
    if denom["port_conflict_count"] != len(p_conflicts):
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "port_conflict_count mismatch")

    d_decl = d_run = d_exp = d_stop = d_orph = d_unk = d_opt = d_nottl = d_exrun = 0
    jobs_by_owner_v: dict[str, list[Mapping[str, Any]]] = {}
    active_ports_v: dict[tuple[int, str], list[str]] = {}
    for ja in jobs:
        if ja.get("absence_claimable") is not False:
            raise BackgroundJobLifecycleFailure("invariant_violation", "job audit absence_claimable must be false")
        st = ja.get("derived_state")
        if st == "declared":
            d_decl += 1
        elif st == "running-claimed":
            d_run += 1
        elif st == "expired":
            d_exp += 1
        elif st == "stopped":
            d_stop += 1
        elif st == "orphaned":
            d_orph += 1
        elif st == "unknown":
            d_unk += 1
        else:
            raise BackgroundJobLifecycleFailure("rederivation_mismatch", f"invalid derived_state: {st!r}")
        if ja.get("orphan_past_ttl") is True:
            d_opt += 1
        if ja.get("ttl_seconds") is None:
            d_nottl += 1
        if ja.get("expired_still_running") is True:
            d_exrun += 1
        jobs_by_owner_v.setdefault(str(ja.get("owner_session_id")), []).append(ja)
        if ja.get("port") is not None and (st not in ("stopped", "expired") or ja.get("expired_still_running") is True):
            active_ports_v.setdefault((ja["port"], ja.get("protocol") or "tcp"), []).append(str(ja.get("job_id")))

    if (
        d_decl != denom["declared_job_count"]
        or d_run != denom["running_claimed_job_count"]
        or d_exp != denom["expired_job_count"]
        or d_stop != denom["stopped_job_count"]
        or d_orph != denom["orphaned_job_count"]
        or d_unk != denom["unknown_job_count"]
        or d_opt != denom["orphan_past_ttl_count"]
        or d_nottl != denom["no_ttl_job_count"]
        or d_exrun != denom["expired_still_running_count"]
    ):
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "job audit counts disagree with denominator")

    exp_conflicts_v = sorted(
        (port, proto, sorted(ids)) for (port, proto), ids in active_ports_v.items() if len(ids) > 1
    )
    rep_conflicts_v = sorted(
        (pc["port"], pc["protocol"], sorted(pc["job_ids"])) for pc in p_conflicts
    )
    if exp_conflicts_v != rep_conflicts_v:
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "port_conflicts disagree with active job_audits")

    s_act = s_end = s_unk = s_drop = s_ghost = 0
    for sr in sessions:
        if sr.get("absence_claimable") is not False:
            raise BackgroundJobLifecycleFailure("invariant_violation", "session reconciliation absence_claimable must be false")
        st = sr.get("status")
        if st == "active":
            s_act += 1
        elif st == "ended":
            s_end += 1
        else:
            s_unk += 1
        owned_v = jobs_by_owner_v.get(str(sr.get("session_id")), [])
        if sr.get("owned_job_count") != len(owned_v):
            raise BackgroundJobLifecycleFailure("rederivation_mismatch", "session owned_job_count disagrees with job_audits")
        vs_stop = sum(1 for j in owned_v if j.get("derived_state") == "stopped")
        vs_exp = sum(1 for j in owned_v if j.get("derived_state") == "expired")
        vs_orph = sum(1 for j in owned_v if j.get("derived_state") == "orphaned")
        vs_unk = sum(1 for j in owned_v if j.get("derived_state") == "unknown")
        vs_run = sum(1 for j in owned_v if j.get("derived_state") == "running-claimed")
        vs_decl = sum(1 for j in owned_v if j.get("derived_state") == "declared")
        if (
            sr.get("stopped_count") != vs_stop
            or sr.get("expired_count") != vs_exp
            or sr.get("orphaned_count") != vs_orph
            or sr.get("unknown_count") != vs_unk
            or sr.get("running_claimed_count") != vs_run
            or sr.get("declared_count") != vs_decl
        ):
            raise BackgroundJobLifecycleFailure("rederivation_mismatch", "session reconciliation counts disagree with job_audits")
        s_drop += len(sr.get("dropped_job_ids") or ())
        s_ghost += len(sr.get("ghost_job_ids") or ())
    if (
        s_act != denom["active_session_count"]
        or s_end != denom["ended_session_count"]
        or s_unk != denom["unknown_session_count"]
        or s_drop != denom["dropped_session_job_count"]
        or s_ghost != denom["ghost_session_job_count"]
    ):
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "session counts disagree with denominator")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    if is_fleet_whole_scope(report["declared_scope"]) and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict in ("blocked_job_lifecycle_violation", "unknown_incomplete"):
        exp_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if exp_c not in report["contradictions"]:
            raise BackgroundJobLifecycleFailure("rederivation_mismatch", f"dropped label contradiction {exp_c!r}")

    unmasked = _scan_report_for_unmasked_identifiers(report)
    if unmasked:
        raise BackgroundJobLifecycleFailure("identifier_leak_in_report", f"Unmasked identifier(s) in report: {unmasked}")

    if verdict == "jobs_healthy_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["refusals"]
            or report["is_stale"] is not False
            or denom["session_count"] == 0
            or denom["job_count"] == 0
            or denom["orphaned_job_count"] > 0
            or denom["orphan_past_ttl_count"] > 0
            or denom["no_ttl_job_count"] > 0
            or denom["expired_still_running_count"] > 0
            or denom["port_conflict_count"] > 0
            or denom["exposure_mismatch_count"] > 0
            or denom["exposure_unlisted_count"] > 0
            or denom["dropped_session_job_count"] > 0
            or denom["ghost_session_job_count"] > 0
            or denom["unknown_job_count"] > 0
            or denom["unknown_session_count"] > 0
            or denom["failed_stop_expire_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["duplicate_session_count"] > 0
            or denom["duplicate_job_count"] > 0
            or denom["duplicate_event_count"] > 0
            or any(not sr.get("reconciled_complete") for sr in sessions)
        ):
            raise BackgroundJobLifecycleFailure("rederivation_mismatch", "jobs_healthy_verified invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise BackgroundJobLifecycleFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_background_job_lifecycle(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    sessions: Sequence[Mapping[str, Any]] | None = None,
    jobs: Sequence[Mapping[str, Any]] | None = None,
    events: Sequence[Mapping[str, Any]] | None = None,
    exposure_inventory: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source cross-checks, replay bindings, and source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = sessions is not None or jobs is not None or events is not None or exposure_inventory is not None
    if not source_supplied:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise BackgroundJobLifecycleFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_background_job_lifecycle(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        node_id=node_id if node_id is not None else "node-a1",
        sessions=sessions,
        jobs=jobs,
        events=events,
        exposure_inventory=exposure_inventory,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise BackgroundJobLifecycleFailure(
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
            raise BackgroundJobLifecycleFailure("type_error", "verify_source must be a mapping")
        verify_background_job_lifecycle(report, **verify_source)
        return "source_rederived"
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_background_job_lifecycle_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"background_job_lifecycle:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "bjl_run_id", str(report["run_id"]))
    _add(subj, "bjl_surface", str(report["surface"]))
    _add(subj, "bjl_verdict", str(report["verdict"]))
    _add(subj, "bjl_status_freshness", str(report["status_freshness"]))
    _add(subj, "bjl_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "bjl_partial", str(bool(report["partial"])).lower())
    _add(subj, "bjl_exposure_cross_check_status", str(report["exposure_cross_check_status"]))
    _add(subj, "bjl_live_process_control", "false")
    _add(subj, "bjl_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"bjl_{k}", str(d[k]))
    for ja in report["job_audits"]:
        jsubj = f"{subj}:job:{ja['job_id']}"
        _add(jsubj, "bjl_derived_state", str(ja["derived_state"]))
        _add(jsubj, "bjl_owner_session_status", str(ja["owner_session_status"]))
        _add(jsubj, "bjl_orphan_past_ttl", str(bool(ja["orphan_past_ttl"])).lower())
        _add(jsubj, "bjl_expired_still_running", str(bool(ja["expired_still_running"])).lower())
        _add(jsubj, "bjl_absence_claimable", "false")
    for sr in report["session_reconciliations"]:
        ssubj = f"{subj}:session:{sr['session_id']}"
        _add(ssubj, "bjl_session_status", str(sr["status"]))
        _add(ssubj, "bjl_reconciled_complete", str(bool(sr["reconciled_complete"])).lower())
        _add(ssubj, "bjl_absence_claimable", "false")
    for pc in report["port_conflicts"]:
        _add(subj, "bjl_port_conflict", f"{pc['port']}/{pc['protocol']}:{','.join(pc['job_ids'])}")
    for r in report["refusals"]:
        _add(subj, "bjl_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "bjl_contradiction", str(c))
    for cv in report["caveats"]:
        _add(subj, "bjl_caveat", str(cv))
    _add(subj, "bjl_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "bjl_export_verification", export_verification)
    _add(subj, "bjl_absence_claimable", "false")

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
        "exposure_cross_check_status": report["exposure_cross_check_status"],
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "live_process_control": False,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_step_budget(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="step_budget", verify_source=verify_source)
    d = report["denominator"]
    proj["running_claimed_job_count"] = d["running_claimed_job_count"]
    proj["expired_job_count"] = d["expired_job_count"]
    proj["orphaned_job_count"] = d["orphaned_job_count"]
    proj["no_ttl_job_count"] = d["no_ttl_job_count"]
    proj["reconciliation_incomplete_count"] = sum(1 for sr in report["session_reconciliations"] if not sr["reconciled_complete"])
    return proj


def project_to_steering_inbox(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="steering_inbox", verify_source=verify_source)
    proj["needs_human"] = report["verdict"] in ("blocked_job_lifecycle_violation", "unknown_incomplete")
    proj["orphaned_job_ids"] = [ja["job_id"] for ja in report["job_audits"] if ja["derived_state"] == "orphaned"]
    proj["expired_still_running_ids"] = [ja["job_id"] for ja in report["job_audits"] if ja["expired_still_running"]]
    proj["port_conflicts"] = list(report["port_conflicts"])
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["no_ttl_job_count"] = report["denominator"]["no_ttl_job_count"]
    proj["dropped_session_job_count"] = report["denominator"]["dropped_session_job_count"]
    proj["exposure_mismatch_count"] = report["denominator"]["exposure_mismatch_count"]
    return proj
