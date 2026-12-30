"""Pure-stdlib known-catch doctor and redacted diagnostic bundle (t3os #7).

Original stdlib implementation inspired by the *concept* of a read-only doctor
(FAIL/WARN/pass per check, with healthy-PC-normal WARNs declared per check with
reason), a symptom-indexed known-catch registry (you see / check / do / open or
closed, with tested-on dates and honest 'no real hardware tested' status), and
a redacted diagnostic/feedback bundle shown in full before explicit yes consent
with local copy retained (``t3os-mining-2026-12-27.md`` #7 — no code copied, no
external toolchain/dependency/Ubuntu package adopted; manifests parsed as inert
JSON data and never executed):

- Known-catch registry as sealed data (``kcdct:``): symptom, read-only check
  reference, bounded action, open/closed status, and evidence basis (tested
  where/when, or untested declared). A catch without a check reads incomplete —
  never advice-only presented as verified. Absence of a known catch for an
  observed symptom reads ``unknown`` (never 'no known problem' as safety).
  Stale tested-on dates are flagged against ``max_registry_age_seconds``.
- Doctor verdict derived strictly from sealed check records (``kcdck:``):
  ``pass`` / ``warn`` / ``fail`` / ``unknown`` per check. ``warn`` is accepted
  as normal-on-healthy ONLY when declared per check with a non-empty reason;
  ``unknown`` is never ``pass``. Doctor is read-only by shape — mutating
  operations (even if labelled ``read_only: true``) are refused.
- Diagnostic bundle (``kcdbd:``): fields enumerated, identifier/secret-shaped
  values masked by shape BEFORE export reusing existing gates
  (``_compose.plan_bound_consent`` secret-key/shape detectors and
  ``_compose.traffic_contract`` secret-span scanner/redactor — not a second
  secret scanner), and redaction verified by re-scan. Unmasked bundle export is
  refused. Dropping a ``fail`` (or any) check from the bundle denominator blocks.
- Share consent (``kcdcs:``): full bundle text and digest shown, consent binds
  exact ``bundle_digest`` and ``full_bundle_text_sha256``, edited-after-consent
  bundles require new consent, and local copy retention is recorded.
- Policy floors block unknown keys at every level; ``null`` policy resolves to
  bounded ``DEFAULT_POLICY`` (never weaker); strict types reject string-bools,
  bool-as-int, floats/NaN/Infinity, negative/zero/huge ints (``10**400``), and
  wrong timestamp/id types.
- Unkeyed SHA-256 seals (``kcdpl:`` / ``kcdct:`` / ``kcdck:`` / ``kcdbd:`` /
  ``kcdcs:`` / ``kcdev:``) are tamper-evident checksums, not keyed
  cryptographic signatures. Source re-derivation rejects even consistently
  re-sealed disagreements when source records are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple. Offline declared/observed records only — no live
  probing or feedback uploading.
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
from .traffic_contract import (
    _redact_secret_spans as _tc_redact_secret_spans,
    _scan_text_for_secret_classes as _tc_scan_text_for_secret_classes,
)
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "known_catch_doctor.policy/1"
CATCH_SCHEMA = "known_catch_doctor.catch/1"
CHECK_SCHEMA = "known_catch_doctor.check/1"
BUNDLE_SCHEMA = "known_catch_doctor.bundle/1"
CONSENT_SCHEMA = "known_catch_doctor.share_consent/1"
EVALUATION_SCHEMA = "known_catch_doctor.evaluation/1"
KG_TRIPLES_SCHEMA = "known_catch_doctor.kg_triples/1"

POLICY_SEAL_PREFIX = "kcdpl:"
CATCH_SEAL_PREFIX = "kcdct:"
CHECK_SEAL_PREFIX = "kcdck:"
BUNDLE_DIGEST_PREFIX = "kcdbd:"
CONSENT_SEAL_PREFIX = "kcdcs:"
EVAL_SEAL_PREFIX = "kcdev:"

WIRED_SURFACES: tuple[str, ...] = (
    "steering_inbox",
    "policy_compile",
    "confinement",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_system_doctor_probe",
    "live_feedback_uploader",
    "live_hardware_test_runner",
    "live_log_collector",
)

CATCH_STATUSES: frozenset[str] = frozenset({"open", "closed", "unknown"})
EVIDENCE_BASES: frozenset[str] = frozenset({"tested", "untested", "unknown"})
CHECK_RESULTS: frozenset[str] = frozenset({"pass", "warn", "fail", "unknown"})
FRESHNESS_STATES: frozenset[str] = frozenset({"current", "stale", "unknown"})

VERDICTS: frozenset[str] = frozenset(
    {
        "doctor_healthy_verified",
        "doctor_warn_normal_noted",
        "unknown_incomplete",
        "blocked_doctor_failure",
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
        "pass",
        "passed",
        "ok",
        "tested",
        "proven",
        "current",
        "fresh",
        "redacted",
        "masked",
        "consented",
        "complete",
        "no_known_problem",
        "noknownproblem",
        "absent",
    }
)

NO_REAL_HARDWARE_TOKENS: tuple[str, ...] = (
    "no_real_hardware",
    "no real hardware",
    "no-real-hardware",
    "untested_hardware",
    "fixture_only",
    "offline_fixture",
    "simulated",
    "mock",
    "synthetic",
)

KNOWN_CATCH_DOCTOR_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (kcdpl:/kcdct:/kcdck:/kcdbd:/kcdcs:/kcdev:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Known-catch evidence basis, doctor check records, hardware-test claims, and share consent records are provenance claims, not live system attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, projection, and KG triple; absence of a known catch for a symptom reads unknown (never 'no known problem' as safety), and unknown checks never pass.",
    "Secret redaction reuses _compose.plan_bound_consent and _compose.traffic_contract gates plus deterministic identifier-shape masking (IPv4/IPv6, email, MAC, user home paths, UUID, URL authority, identifier-named keys); semantic/unstructured PII or novel secret formats outside those deterministic patterns remain a declared residual.",
    "Pure-stdlib offline declared/observed records only (manifests parsed, never executed); no live OS doctor probing, hardware execution, or remote feedback upload. live_system_doctor_probe, live_feedback_uploader, live_hardware_test_runner, and live_log_collector are de-scoped pending a separate bounds/consent decision.",
    "No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "max_catches and max_checks are bounded to [1, 256], max_bundle_fields to [1, 128], max_registry_age_seconds to [60, 7776000], and max_record_age_seconds/max_consent_ttl_seconds to [60, 604800]; null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_POLICY_SEAL_RX = re.compile(r"^kcdpl:[0-9a-f]{64}$")
_CATCH_SEAL_RX = re.compile(r"^kcdct:[0-9a-f]{64}$")
_CHECK_SEAL_RX = re.compile(r"^kcdck:[0-9a-f]{64}$")
_BUNDLE_DIGEST_RX = re.compile(r"^kcdbd:[0-9a-f]{64}$")
_CONSENT_SEAL_RX = re.compile(r"^kcdcs:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^kcdev:[0-9a-f]{64}$")
_HEX64_RX = re.compile(r"^[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_OWN_SEAL_EXEMPT_RX = re.compile(r"^(?:kcd(?:pl|ct|ck|bd|cs|ev)|sha256):[0-9a-f]{64}$")
_MASKED_TOKEN_RX = re.compile(r"^(?:\[MASKED_IDENTIFIER:[a-z0-9_]+\]|\[REDACTED_BY_SHAPE:[a-z0-9_]+\]|<REDACTED:[a-z0-9_]+>)$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_CATCHES_FLOOR = 1
MAX_CATCHES_CEILING = 256
MAX_CHECKS_FLOOR = 1
MAX_CHECKS_CEILING = 256
MAX_BUNDLE_FIELDS_FLOOR = 1
MAX_BUNDLE_FIELDS_CEILING = 128
MAX_REGISTRY_AGE_FLOOR = 60
MAX_REGISTRY_AGE_CEILING = 7_776_000  # 90 days
MAX_RECORD_AGE_FLOOR = 60
MAX_RECORD_AGE_CEILING = 604_800  # 7 days
MAX_CONSENT_TTL_FLOOR = 60
MAX_CONSENT_TTL_CEILING = 604_800  # 7 days

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_mutating_doctor_check",
    "allow_advice_only_catch_as_verified",
    "allow_undeclared_warn_as_normal",
    "allow_unknown_check_as_pass",
    "allow_unmatched_symptom_as_safe",
    "allow_untested_catch_as_tested",
    "allow_unmasked_bundle_export",
    "allow_share_without_consent",
    "allow_share_without_local_copy",
    "allow_stale_registry_as_current",
    "allow_subset_as_whole",
    "skip_catch_seal",
    "skip_check_seal",
    "skip_bundle_seal",
    "skip_consent_seal",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_mutating_doctor_check": False,
    "allow_advice_only_catch_as_verified": False,
    "allow_undeclared_warn_as_normal": False,
    "allow_unknown_check_as_pass": False,
    "allow_unmatched_symptom_as_safe": False,
    "allow_untested_catch_as_tested": False,
    "allow_unmasked_bundle_export": False,
    "allow_share_without_consent": False,
    "allow_share_without_local_copy": False,
    "allow_stale_registry_as_current": False,
    "allow_subset_as_whole": False,
    "skip_catch_seal": False,
    "skip_check_seal": False,
    "skip_bundle_seal": False,
    "skip_consent_seal": False,
    "trust_label": False,
    "max_catches": 128,
    "max_checks": 128,
    "max_bundle_fields": 64,
    "max_registry_age_seconds": 2_592_000,
    "max_record_age_seconds": 86_400,
    "max_consent_ttl_seconds": 86_400,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_CATCH_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "catch_id",
        "symptom_key",
        "symptom_summary",
        "check_id",
        "check_declared_read_only",
        "action",
        "status",
        "evidence_basis",
        "tested_on_utc",
        "tested_where",
        "hardware_tested",
        "catch_seal",
    }
)
ALLOWED_CATCH_INPUT_KEYS: frozenset[str] = REQUIRED_CATCH_KEYS | frozenset({"declared_label"})

REQUIRED_CHECK_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "check_id",
        "check_name",
        "operation",
        "read_only",
        "result",
        "warn_normal_on_healthy",
        "warn_normal_reason",
        "recorded_at_utc",
        "check_seal",
    }
)
ALLOWED_CHECK_INPUT_KEYS: frozenset[str] = REQUIRED_CHECK_KEYS | frozenset({"declared_label"})

REQUIRED_BUNDLE_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "bundle_id",
        "run_id",
        "node_id",
        "created_at_utc",
        "enumerated_fields",
        "check_summary",
        "matched_catch_ids",
        "unmatched_symptoms",
        "fields",
        "redaction_applied",
        "redaction_verified",
        "redacted_field_count",
        "redaction_classes",
        "local_copy_retained",
        "local_copy_ref",
        "full_bundle_text",
        "full_bundle_text_sha256",
        "bundle_digest",
    }
)

REQUIRED_CONSENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "consent_id",
        "bundle_id",
        "bundle_digest",
        "full_bundle_shown",
        "full_bundle_text_sha256",
        "operator_confirmed",
        "approver_label",
        "local_copy_retained",
        "local_copy_ref",
        "consented_at_utc",
        "expires_at_utc",
        "consent_seal",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "catch_count",
        "open_catch_count",
        "closed_catch_count",
        "unknown_catch_status_count",
        "catch_without_check_count",
        "untested_catch_count",
        "stale_catch_count",
        "check_count",
        "pass_check_count",
        "warn_check_count",
        "declared_warn_normal_count",
        "undeclared_warn_count",
        "fail_check_count",
        "unknown_check_count",
        "mutating_check_count",
        "observed_symptom_count",
        "matched_symptom_count",
        "unmatched_symptom_count",
        "bundle_check_count",
        "bundle_fail_check_count",
        "duplicate_catch_count",
        "duplicate_check_count",
        "unsealed_record_count",
        "dropped_check_count",
        "dropped_catch_count",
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
        "registry_stale",
        "doctor_read_only_verified",
        "check_audits",
        "catch_audits",
        "symptom_lookups",
        "bundle_present",
        "bundle_sealed",
        "bundle_digest",
        "bundle_redaction_verified",
        "bundle_enumerated_fields",
        "bundle_redacted_field_count",
        "bundle_redaction_classes",
        "share_requested",
        "share_allowed",
        "share_consent_sealed",
        "local_copy_retained",
        "local_copy_ref",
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

_OP_SPLIT_RX = re.compile(r"[\s_\-.:/]+")
_CAMEL_BOUNDARY_RX = re.compile(r"([a-z0-9])([A-Z])")
_OP_NON_ALNUM_RX = re.compile(r"[^a-z0-9]")

READ_ONLY_OP_VERBS: frozenset[str] = frozenset(
    {
        "read",
        "list",
        "check",
        "inspect",
        "get",
        "query",
        "show",
        "stat",
        "status",
        "fetch",
        "view",
        "describe",
        "verify",
        "audit",
        "scan",
        "probe",
        "ping",
        "measure",
        "report",
        "summarize",
        "count",
        "dump",
        "cat",
        "ls",
        "df",
        "du",
        "ps",
        "uname",
        "uptime",
        "version",
        "info",
        "diag",
        "diagnose",
        "lookup",
        "find",
        "search",
        "diff",
        "compare",
        "hash",
        "digest",
        "validate",
        "detect",
        "observe",
        "monitor",
        "watch",
        "collect",
        "sample",
        "enumerate",
        "classify",
        "resolve",
        "parse",
        "review",
        "whoami",
    }
)

_MUTATING_OP_PREFIXES: tuple[str, ...] = (
    "poweroff",
    "reboot",
    "shutdown",
    "halt",
    "reload",
    "launch",
    "upload",
    "sendmail",
    "openport",
    "opensocket",
    "openfile",
    "openfirewall",
    "vacuum",
    "regenerat",
    "rekey",
    "reindex",
    "rebuild",
    "recreate",
    "reseed",
    "redeploy",
    "reconfigur",
    "rebind",
    "delete",
    "erase",
    "wipe",
    "format",
    "install",
    "uninstall",
    "reinstall",
    "restart",
    "mutate",
    "modify",
    "patch",
    "purge",
    "truncate",
    "overwrite",
    "rewrite",
    "destroy",
    "terminate",
    "exec",
    "spawn",
    "chmod",
    "chown",
    "kill",
    "mkfs",
    "useradd",
    "usermod",
    "userdel",
    "chpasswd",
    "passwd",
    "daemoniz",
    "daemonis",
    "systemdrun",
    "autofix",
    "remediat",
    "cleanup",
    "prune",
    "rotate",
    "revoke",
    "suspend",
    "hibernat",
    "flush",
    "migrat",
    "shred",
    "deploy",
    "unmount",
    "umount",
    "exfiltrat",
    "systemctl",
)

_OPEN_MUTATING_TARGETS: frozenset[str] = frozenset(
    {"port", "socket", "file", "firewall", "conn", "connection", "pipe", "channel", "tunnel"}
)

MUTATING_OP_TOKENS: frozenset[str] = frozenset(
    {
        "write",
        "delete",
        "del",
        "remove",
        "rm",
        "unlink",
        "erase",
        "wipe",
        "format",
        "mkfs",
        "chmod",
        "chown",
        "kill",
        "killall",
        "pkill",
        "restart",
        "reboot",
        "shutdown",
        "stop",
        "start",
        "enable",
        "disable",
        "mask",
        "unmask",
        "install",
        "reinstall",
        "uninstall",
        "upgrade",
        "downgrade",
        "purge",
        "patch",
        "modify",
        "mutate",
        "update",
        "apply",
        "set",
        "edit",
        "sed",
        "truncate",
        "append",
        "mkdir",
        "rmdir",
        "mv",
        "move",
        "rename",
        "cp",
        "copy",
        "exec",
        "execute",
        "eval",
        "spawn",
        "popen",
        "fork",
        "shell",
        "bash",
        "zsh",
        "pwsh",
        "powershell",
        "sudo",
        "doas",
        "dd",
        "useradd",
        "usermod",
        "userdel",
        "groupadd",
        "groupdel",
        "passwd",
        "chpasswd",
        "create",
        "toggle",
        "adjust",
        "correct",
        "sync",
        "synchronize",
        "resync",
        "migrate",
        "shred",
        "nuke",
        "deploy",
        "flash",
        "mount",
        "umount",
        "unmount",
        "reset",
        "flush",
        "drop",
        "alter",
        "insert",
        "repair",
        "fix",
        "autofix",
        "remediate",
        "cleanup",
        "prune",
        "rotate",
        "revoke",
        "grant",
        "destroy",
        "terminate",
        "suspend",
        "hibernate",
        "rewrite",
        "overwrite",
        "poweroff",
        "halt",
        "reload",
        "launch",
        "upload",
        "send",
        "mail",
        "sendmail",
        "vacuum",
        "regenerate",
        "regen",
        "rekey",
        "post",
        "put",
        "push",
        "publish",
        "dispatch",
        "invoke",
        "trigger",
        "bind",
        "expose",
        "provision",
        "restore",
        "rollback",
        "compact",
        "defrag",
        "reap",
        "drain",
        "evict",
        "pause",
        "resume",
        "throttle",
        "scale",
        "daemonize",
        "daemonise",
    }
)
MUTATING_OP_COMPOUNDS: frozenset[str] = frozenset(
    {
        "poweroff",
        "poweroffnow",
        "haltsystem",
        "reloadconfig",
        "launchprocess",
        "uploadfile",
        "sendmail",
        "openport",
        "opensocket",
        "openfile",
        "openfirewall",
        "vacuumdb",
        "regeneratekey",
        "regenkey",
        "rmfile",
        "writeconfig",
        "writefile",
        "deletefile",
        "deletelogs",
        "wipedisk",
        "wipedrive",
        "wipedata",
        "formatdisk",
        "formatsd",
        "restartservice",
        "stopservice",
        "startservice",
        "installpkg",
        "installpackage",
        "reinstallos",
        "setconfig",
        "autofix",
        "modifyconfig",
        "patchfile",
        "applyfix",
        "repairdisk",
        "flushcache",
        "resetstate",
        "execcommand",
        "runcommand",
        "runshell",
        "runscript",
        "runbash",
        "runsh",
        "runpwsh",
        "evalexpr",
        "spawnprocess",
        "sudoread",
        "dddisk",
        "useradd",
        "usermod",
        "userdel",
        "passwd",
        "killall",
        "createuser",
        "toggleflag",
        "adjustsetting",
        "correctconfig",
        "syncdata",
        "migratedb",
        "dropdb",
        "droptable",
        "rmrf",
    }
)

IDENTIFIER_KEYS: frozenset[str] = frozenset(
    {
        "hostname",
        "host",
        "fqdn",
        "email",
        "owneremail",
        "useremail",
        "accountemail",
        "ip",
        "ipaddress",
        "clientip",
        "remoteip",
        "localip",
        "publicip",
        "privateip",
        "ipv4",
        "ipv6",
        "mac",
        "macaddress",
        "username",
        "homedir",
        "homepath",
        "userpath",
        "serial",
        "serialnumber",
        "deviceserial",
        "machinename",
        "machineid",
        "phone",
        "phonenumber",
        "ssn",
        "streetaddress",
        "fullname",
        "realname",
        "displayname",
        "sshhost",
        "endpointurl",
        "callbackurl",
    }
)

_IDENTIFIER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("url_authority", re.compile(r"https?://[^\s/\"'<>]+")),
    ("email", re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9])")),
    ("hostname", re.compile(r"(?<![A-Za-z0-9.-])[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.(?:corp\.local|local|internal|lan|home\.arpa)(?![A-Za-z0-9.-])", re.IGNORECASE)),
    ("mac", re.compile(r"(?<![A-Fa-f0-9])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![A-Fa-f0-9])")),
    ("uuid", re.compile(r"(?<![A-Fa-f0-9])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![A-Fa-f0-9])")),
    ("serial_number", re.compile(r"\b(?:serial(?:[ _-]?no\.?|[ _-]?number)?|s/n|sn)\s*[:=#]\s*[A-Za-z0-9][A-Za-z0-9_-]{4,31}\b", re.IGNORECASE)),
    ("serial_number", re.compile(r"\bsn[-_][A-Za-z0-9]{5,24}\b", re.IGNORECASE)),
    ("serial_number", re.compile(r"\bSN[A-Za-z0-9]{6,24}\b")),
    ("ssn", re.compile(r"(?<![0-9-])\d{3}-\d{2}-\d{4}(?![0-9-])")),
    ("phone", re.compile(r"(?<![0-9-])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)[\s.-]?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![0-9-])")),
    ("win_user_path", re.compile(r"[A-Za-z]:\\Users\\[^\\/\s\"']+(?:\\[^\s\"']*)?")),
    ("posix_user_path", re.compile(r"(?:/home/|/Users/)[^/\s\"']+(?:/[^\s\"']*)?")),
    ("hex64", re.compile(r"(?<![A-Za-z0-9:])[0-9a-fA-F]{64}(?![A-Za-z0-9])")),
    ("ipv4", re.compile(r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![0-9.])")),
)
_UNDERSCORE_IPV4_RX = re.compile(r"(?<![0-9])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)_){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?![0-9])")
_IPV6_CANDIDATE_RX = re.compile(r"(?<![A-Za-z0-9:])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?![A-Za-z0-9:])")
_MASKED_TAG_INLINE_RX = re.compile(r"\[(?:MASKED_IDENTIFIER|REDACTED_BY_SHAPE):[a-z0-9_]+\]|<REDACTED:[a-z0-9_]+>")


class KnownCatchDoctorFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, redaction, consent, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise KnownCatchDoctorFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise KnownCatchDoctorFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise KnownCatchDoctorFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise KnownCatchDoctorFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise KnownCatchDoctorFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise KnownCatchDoctorFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except KnownCatchDoctorFailure:
        raise
    except Exception as exc:
        raise KnownCatchDoctorFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise KnownCatchDoctorFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise KnownCatchDoctorFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise KnownCatchDoctorFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise KnownCatchDoctorFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise KnownCatchDoctorFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_text_req(val: Any, field: str, *, max_len: int = 240) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise KnownCatchDoctorFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise KnownCatchDoctorFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 240) -> str | None:
    if val is None:
        return None
    if not isinstance(val, str):
        raise KnownCatchDoctorFailure("type_error", f"{field} must be str or null")
    if not val.strip():
        return None
    if len(val) > max_len or any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise KnownCatchDoctorFailure("invalid_identifier", f"{field} must be printable ASCII (<={max_len} chars)")
    return val.strip()


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise KnownCatchDoctorFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise KnownCatchDoctorFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def is_mutating_operation(operation: str | None, *, require_read_only_verb: bool = True) -> bool:
    """Classify mutating doctor operations strictly by normalized token shape.

    When ``require_read_only_verb`` is True (the default for machine operation
    names), the leading normalized token must belong to ``READ_ONLY_OP_VERBS``
    in addition to passing the mutating token/compound/prefix veto, so unseen
    mutating synonyms fail closed instead of verifying read-only.
    """
    if not isinstance(operation, str) or not operation.strip():
        return True
    camel = _CAMEL_BOUNDARY_RX.sub(r"\1 \2", operation.strip())
    low = camel.lower()
    compact = _norm_key(low)
    if compact in MUTATING_OP_COMPOUNDS:
        return True
    tokens = [_OP_NON_ALNUM_RX.sub("", t) for t in _OP_SPLIT_RX.split(low)]
    tokens = [t for t in tokens if t]
    if not tokens:
        return True
    for i, t in enumerate(tokens):
        if t in MUTATING_OP_TOKENS or t in MUTATING_OP_COMPOUNDS:
            return True
        if any(t.startswith(pref) for pref in _MUTATING_OP_PREFIXES):
            return True
        if t == "open" and i + 1 < len(tokens) and tokens[i + 1] in _OPEN_MUTATING_TARGETS:
            return True
        if t == "power" and i + 1 < len(tokens) and tokens[i + 1] == "off":
            return True
    if require_read_only_verb and tokens[0] not in READ_ONLY_OP_VERBS:
        return True
    return False


def _is_identifier_key(key: str) -> bool:
    return _norm_key(key) in IDENTIFIER_KEYS


def _is_valid_ipv6(token: str) -> bool:
    if ":" not in token or len(token) < 2:
        return False
    # Reject ISO-8601 time-of-day fragments like "12:00:00"
    if re.fullmatch(r"\d{2}:\d{2}:\d{2}", token):
        return False
    try:
        ip = ipaddress.ip_address(token)
    except ValueError:
        return False
    return isinstance(ip, ipaddress.IPv6Address)


def _redact_string_value(val: str, counts: dict[str, int], *, is_key: bool = False) -> str:
    """Mask secret spans (reusing traffic_contract + plan_bound_consent) and identifier shapes."""
    if not val:
        return val
    stripped = val.strip()
    if _OWN_SEAL_EXEMPT_RX.match(stripped) or _MASKED_TOKEN_RX.match(stripped):
        return val

    # 1. Mask identifier-shaped spans FIRST (so url_authority masks both user:pass@ AND host
    # before traffic_contract's url_credential redactor can leave the host behind).
    out = val
    for kind, rx in _IDENTIFIER_PATTERNS:
        matches = list(rx.finditer(out))
        if matches:
            counts[kind] = counts.get(kind, 0) + len(matches)
            out = rx.sub(f"[MASKED_IDENTIFIER:{kind}]", out)

    if is_key:
        u_matches = list(_UNDERSCORE_IPV4_RX.finditer(out))
        if u_matches:
            counts["ipv4"] = counts.get("ipv4", 0) + len(u_matches)
            out = _UNDERSCORE_IPV4_RX.sub("[MASKED_IDENTIFIER:ipv4]", out)

    def _sub_ipv6(m: re.Match[str]) -> str:
        tok = m.group(0)
        if _is_valid_ipv6(tok):
            counts["ipv6"] = counts.get("ipv6", 0) + 1
            return "[MASKED_IDENTIFIER:ipv6]"
        return tok

    out = _IPV6_CANDIDATE_RX.sub(_sub_ipv6, out)

    # 2. Reuse traffic_contract span redactor for secret patterns.
    tc_counts: dict[str, int] = {}
    out, _ = _tc_redact_secret_spans(out, tc_counts)
    if tc_counts:
        counts["secret_span"] = counts.get("secret_span", 0) + sum(tc_counts.values())

    # 3. Reuse plan_bound_consent whole-value secret shape detector as final safety net.
    if not _MASKED_TOKEN_RX.match(out.strip()):
        shape = _pbc_detect_secret_shape(out)
        if shape is not None:
            counts[f"secret_{shape}"] = counts.get(f"secret_{shape}", 0) + 1
            return f"[REDACTED_BY_SHAPE:{shape}]"
    return out


def _scan_key_name_for_leaks(key: str, path: str) -> list[str]:
    """Detect identifier or secret shapes embedded directly inside a field key name."""
    if not key or _OWN_SEAL_EXEMPT_RX.match(key.strip()) or _MASKED_TOKEN_RX.match(key.strip()):
        return []
    cleaned = _MASKED_TAG_INLINE_RX.sub("", key)
    if not cleaned:
        return []
    hits: list[str] = []
    tc_hits = _tc_scan_text_for_secret_classes(cleaned)
    if tc_hits:
        hits.append(f"{path}.{key}:key_secret_span:{tc_hits[0]}")
    for kind, rx in _IDENTIFIER_PATTERNS:
        if rx.search(cleaned):
            hits.append(f"{path}.{key}:key_identifier:{kind}")
    if _UNDERSCORE_IPV4_RX.search(cleaned):
        hits.append(f"{path}.{key}:key_identifier:ipv4")
    for m in _IPV6_CANDIDATE_RX.finditer(cleaned):
        if _is_valid_ipv6(m.group(0)):
            hits.append(f"{path}.{key}:key_identifier:ipv6")
            break
    return hits


def redact_diagnostic_value(val: Any, *, key: str | None = None, counts: dict[str, int] | None = None) -> Any:
    """Recursively mask secret/identifier values (and identifier-bearing key names) before bundle export."""
    eff_counts = counts if counts is not None else {}
    if key is not None:
        if _pbc_is_secret_key(key):
            if isinstance(val, str) and _MASKED_TOKEN_RX.match(val.strip()):
                return val
            eff_counts["secret_key"] = eff_counts.get("secret_key", 0) + 1
            return "[REDACTED_BY_SHAPE:secret_key]"
        if _is_identifier_key(key):
            if isinstance(val, str) and _MASKED_TOKEN_RX.match(val.strip()):
                return val
            eff_counts["identifier_key"] = eff_counts.get("identifier_key", 0) + 1
            return "[MASKED_IDENTIFIER:identifier_key]"
    if isinstance(val, str):
        return _redact_string_value(val, eff_counts)
    if isinstance(val, Mapping):
        out: dict[str, Any] = {}
        for k, v in val.items():
            raw_k = str(k)
            new_k = _redact_string_value(raw_k, eff_counts, is_key=True)
            if new_k in out:
                idx = 2
                while f"{new_k}#{idx}" in out:
                    idx += 1
                new_k = f"{new_k}#{idx}"
            out[new_k] = redact_diagnostic_value(v, key=raw_k, counts=eff_counts)
        return out
    if isinstance(val, list):
        return [redact_diagnostic_value(item, counts=eff_counts) for item in val]
    return val


def scan_for_unmasked_identifiers_or_secrets(obj: Any, *, path: str = "$") -> list[str]:
    """Re-scan serialized bundle data; return list of any surviving secret/identifier findings in values or keys."""
    hits: list[str] = []
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            ks = str(k)
            hits.extend(_scan_key_name_for_leaks(ks, path))
            if _pbc_is_secret_key(ks):
                if not (isinstance(v, str) and _MASKED_TOKEN_RX.match(v.strip())):
                    hits.append(f"{path}.{ks}:unmasked_secret_key")
                continue
            if _is_identifier_key(ks):
                if not (isinstance(v, str) and _MASKED_TOKEN_RX.match(v.strip())):
                    hits.append(f"{path}.{ks}:unmasked_identifier_key")
                continue
            hits.extend(scan_for_unmasked_identifiers_or_secrets(v, path=f"{path}.{ks}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(scan_for_unmasked_identifiers_or_secrets(item, path=f"{path}[{idx}]"))
    elif isinstance(obj, str):
        stripped = obj.strip()
        if not stripped or _OWN_SEAL_EXEMPT_RX.match(stripped) or _MASKED_TOKEN_RX.match(stripped):
            return hits
        tc_hits = _tc_scan_text_for_secret_classes(obj)
        if tc_hits:
            hits.append(f"{path}:secret_span:{tc_hits[0]}")
        for kind, rx in _IDENTIFIER_PATTERNS:
            if rx.search(obj):
                hits.append(f"{path}:identifier:{kind}")
        for m in _IPV6_CANDIDATE_RX.finditer(obj):
            if _is_valid_ipv6(m.group(0)):
                hits.append(f"{path}:identifier:ipv6")
                break
        if re.search(r"<REDACTED:url_credential>[A-Za-z0-9.-]+", obj):
            hits.append(f"{path}:identifier:url_host_after_credential")
        # Strip already-masked placeholder tags before calling whole-string secret shape detector
        residual = _MASKED_TAG_INLINE_RX.sub("", obj).strip()
        if residual and not _OWN_SEAL_EXEMPT_RX.match(residual):
            shape = _pbc_detect_secret_shape(residual)
            if shape is not None:
                hits.append(f"{path}:secret_shape:{shape}")
    return hits


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_catch_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "catch_seal"}
    return f"{CATCH_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_check_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "check_seal"}
    return f"{CHECK_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_bundle_digest(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k not in ("bundle_digest", "full_bundle_text", "full_bundle_text_sha256")}
    return f"{BUNDLE_DIGEST_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_bundle_full_text(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k not in ("bundle_digest", "full_bundle_text", "full_bundle_text_sha256")}
    return canonical_json(body)


def compute_consent_seal(rec: Mapping[str, Any]) -> str:
    body = {k: v for k, v in rec.items() if k != "consent_seal"}
    return f"{CONSENT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves strictly to bounded DEFAULT_POLICY."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise KnownCatchDoctorFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise KnownCatchDoctorFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise KnownCatchDoctorFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise KnownCatchDoctorFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise KnownCatchDoctorFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k == "max_catches":
            if v is None:
                raise KnownCatchDoctorFailure("null_policy_field", "policy.max_catches cannot be null")
            out[k] = _require_strict_int(v, "policy.max_catches", lo=MAX_CATCHES_FLOOR, hi=MAX_CATCHES_CEILING)
        elif k == "max_checks":
            if v is None:
                raise KnownCatchDoctorFailure("null_policy_field", "policy.max_checks cannot be null")
            out[k] = _require_strict_int(v, "policy.max_checks", lo=MAX_CHECKS_FLOOR, hi=MAX_CHECKS_CEILING)
        elif k == "max_bundle_fields":
            if v is None:
                raise KnownCatchDoctorFailure("null_policy_field", "policy.max_bundle_fields cannot be null")
            out[k] = _require_strict_int(v, "policy.max_bundle_fields", lo=MAX_BUNDLE_FIELDS_FLOOR, hi=MAX_BUNDLE_FIELDS_CEILING)
        elif k == "max_registry_age_seconds":
            if v is None:
                raise KnownCatchDoctorFailure("null_policy_field", "policy.max_registry_age_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_registry_age_seconds", lo=MAX_REGISTRY_AGE_FLOOR, hi=MAX_REGISTRY_AGE_CEILING)
        elif k == "max_record_age_seconds":
            if v is None:
                raise KnownCatchDoctorFailure("null_policy_field", "policy.max_record_age_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_record_age_seconds", lo=MAX_RECORD_AGE_FLOOR, hi=MAX_RECORD_AGE_CEILING)
        elif k == "max_consent_ttl_seconds":
            if v is None:
                raise KnownCatchDoctorFailure("null_policy_field", "policy.max_consent_ttl_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_consent_ttl_seconds", lo=MAX_CONSENT_TTL_FLOOR, hi=MAX_CONSENT_TTL_CEILING)
    return out


def build_catch_record(
    *,
    catch_id: str,
    symptom_key: str,
    symptom_summary: str,
    check_id: str | None,
    action: str,
    status: str = "open",
    evidence_basis: str = "untested",
    check_declared_read_only: bool = True,
    tested_on_utc: str | None = None,
    tested_where: str | None = None,
    hardware_tested: bool = False,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal a symptom-indexed known-catch registry record."""
    if tested_on_utc is not None:
        parse_iso_utc(tested_on_utc, "catch.tested_on_utc")
    st_raw = _check_text_req(status, "catch.status", max_len=24).lower()
    st_norm = st_raw if st_raw in CATCH_STATUSES else "unknown"
    eb_raw = _check_text_req(evidence_basis, "catch.evidence_basis", max_len=24).lower()
    eb_norm = eb_raw if eb_raw in EVIDENCE_BASES else "unknown"
    rec: dict[str, Any] = {
        "schema": CATCH_SCHEMA,
        "catch_id": _check_clean_id(catch_id, "catch.catch_id"),
        "symptom_key": _check_clean_id(symptom_key, "catch.symptom_key").lower(),
        "symptom_summary": _check_text_req(symptom_summary, "catch.symptom_summary", max_len=240),
        "check_id": _check_clean_id(check_id, "catch.check_id") if check_id is not None else None,
        "check_declared_read_only": _require_strict_bool(check_declared_read_only, "catch.check_declared_read_only"),
        "action": _check_text_req(action, "catch.action", max_len=240),
        "status": st_norm,
        "evidence_basis": eb_norm,
        "tested_on_utc": tested_on_utc,
        "tested_where": _check_text_opt(tested_where, "catch.tested_where", max_len=160),
        "hardware_tested": _require_strict_bool(hardware_tested, "catch.hardware_tested"),
    }
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "catch.declared_label", max_len=128)
    rec["catch_seal"] = compute_catch_seal(rec)
    return rec


def build_check_record(
    *,
    check_id: str,
    check_name: str,
    operation: str,
    read_only: bool,
    result: str,
    recorded_at_utc: str,
    warn_normal_on_healthy: bool = False,
    warn_normal_reason: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal a doctor check record."""
    parse_iso_utc(recorded_at_utc, "check.recorded_at_utc")
    res_raw = _check_text_req(result, "check.result", max_len=24).lower()
    res_norm = res_raw if res_raw in CHECK_RESULTS else "unknown"
    rec: dict[str, Any] = {
        "schema": CHECK_SCHEMA,
        "check_id": _check_clean_id(check_id, "check.check_id"),
        "check_name": _check_text_req(check_name, "check.check_name", max_len=128),
        "operation": _check_text_req(operation, "check.operation", max_len=128),
        "read_only": _require_strict_bool(read_only, "check.read_only"),
        "result": res_norm,
        "warn_normal_on_healthy": _require_strict_bool(warn_normal_on_healthy, "check.warn_normal_on_healthy"),
        "warn_normal_reason": _check_text_opt(warn_normal_reason, "check.warn_normal_reason", max_len=200),
        "recorded_at_utc": recorded_at_utc,
    }
    if declared_label is not None:
        rec["declared_label"] = _check_text_req(declared_label, "check.declared_label", max_len=128)
    rec["check_seal"] = compute_check_seal(rec)
    return rec


def build_diagnostic_bundle(
    *,
    bundle_id: str,
    run_id: str,
    node_id: str,
    created_at_utc: str,
    checks: Sequence[Mapping[str, Any]],
    matched_catch_ids: Sequence[str] = (),
    unmatched_symptoms: Sequence[str] = (),
    fields: Mapping[str, Any] | None = None,
    local_copy_retained: bool = True,
    local_copy_ref: str = "local-copy:default",
    redact: bool = True,
    max_bundle_fields: int = MAX_BUNDLE_FIELDS_CEILING,
) -> dict[str, Any]:
    """Build a diagnostic bundle; masks identifier/secret shapes and verifies via re-scan when redact=True."""
    parse_iso_utc(created_at_utc, "bundle.created_at_utc")
    _require_strict_bool(redact, "bundle.redact")
    _require_strict_bool(local_copy_retained, "bundle.local_copy_retained")
    _require_strict_int(max_bundle_fields, "max_bundle_fields", lo=MAX_BUNDLE_FIELDS_FLOOR, hi=MAX_BUNDLE_FIELDS_CEILING)
    if isinstance(checks, (str, bytes)) or not isinstance(checks, Sequence):
        raise KnownCatchDoctorFailure("type_error", "bundle.checks must be a sequence")
    raw_fields: dict[str, Any] = {}
    if fields is not None:
        if not isinstance(fields, Mapping):
            raise KnownCatchDoctorFailure("type_error", "bundle.fields must be a mapping")
        if len(fields) > max_bundle_fields:
            raise KnownCatchDoctorFailure("out_of_bounds", f"bundle.fields exceeds max_bundle_fields={max_bundle_fields}")
        raw_fields = {str(k): v for k, v in fields.items()}

    # Build deterministic check summary preserving ALL results (fail/warn/pass/unknown).
    check_summary: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for ch in checks:
        if not isinstance(ch, Mapping) or "check_id" not in ch or "result" not in ch:
            raise KnownCatchDoctorFailure("invalid_check", "bundle.checks entries must carry check_id and result")
        cid = _check_clean_id(ch["check_id"], "bundle.checks.check_id")
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        res_raw = str(ch["result"]).strip().lower()
        check_summary.append(
            {
                "check_id": cid,
                "result": res_raw if res_raw in CHECK_RESULTS else "unknown",
                "warn_normal_on_healthy": bool(ch.get("warn_normal_on_healthy") is True),
            }
        )
    check_summary.sort(key=lambda item: item["check_id"])

    counts: dict[str, int] = {}
    matched_list = sorted({_check_clean_id(x, "matched_catch_ids") for x in matched_catch_ids})
    unmatched_list = sorted({_check_text_req(x, "unmatched_symptoms", max_len=128) for x in unmatched_symptoms})
    if redact:
        eff_fields = redact_diagnostic_value(dict(sorted(raw_fields.items())), counts=counts)
        eff_unmatched = [redact_diagnostic_value(x, counts=counts) for x in unmatched_list]
        redaction_applied = True
    else:
        eff_fields = {k: v for k, v in sorted(raw_fields.items())}
        eff_unmatched = list(unmatched_list)
        redaction_applied = False

    scan_payload = {
        "fields": eff_fields,
        "unmatched_symptoms": eff_unmatched,
        "matched_catch_ids": matched_list,
    }
    surviving = scan_for_unmasked_identifiers_or_secrets(scan_payload)
    if redact and surviving:
        raise KnownCatchDoctorFailure("bundle_redaction_rescan_failed", f"Unmasked value survived redaction: {surviving[0]}")
    redaction_verified = bool(redact and not surviving)

    bundle_body: dict[str, Any] = {
        "schema": BUNDLE_SCHEMA,
        "bundle_id": _check_clean_id(bundle_id, "bundle.bundle_id"),
        "run_id": _check_clean_id(run_id, "bundle.run_id"),
        "node_id": _check_clean_id(node_id, "bundle.node_id"),
        "created_at_utc": created_at_utc,
        "enumerated_fields": sorted(eff_fields.keys()),
        "check_summary": check_summary,
        "matched_catch_ids": matched_list,
        "unmatched_symptoms": eff_unmatched,
        "fields": eff_fields,
        "redaction_applied": redaction_applied,
        "redaction_verified": redaction_verified,
        "redacted_field_count": sum(counts.values()),
        "redaction_classes": {k: counts[k] for k in sorted(counts)},
        "local_copy_retained": local_copy_retained,
        "local_copy_ref": _check_clean_id(local_copy_ref, "bundle.local_copy_ref"),
    }
    full_text = compute_bundle_full_text(bundle_body)
    bundle_body["full_bundle_text"] = full_text
    bundle_body["full_bundle_text_sha256"] = sha256_hex(full_text)
    bundle_body["bundle_digest"] = compute_bundle_digest(bundle_body)
    return bundle_body


def build_share_consent(
    *,
    consent_id: str,
    bundle: Mapping[str, Any],
    full_bundle_shown: bool,
    operator_confirmed: bool,
    approver_label: str,
    local_copy_retained: bool,
    local_copy_ref: str,
    consented_at_utc: str,
    expires_at_utc: str,
) -> dict[str, Any]:
    """Build and seal an explicit share-consent record bound to the exact bundle digest and full text hash."""
    if not isinstance(bundle, Mapping) or "bundle_digest" not in bundle or "full_bundle_text_sha256" not in bundle:
        raise KnownCatchDoctorFailure("invalid_bundle", "consent requires bundle with bundle_digest and full_bundle_text_sha256")
    c_dt = parse_iso_utc(consented_at_utc, "consent.consented_at_utc")
    e_dt = parse_iso_utc(expires_at_utc, "consent.expires_at_utc")
    if e_dt <= c_dt:
        raise KnownCatchDoctorFailure("invalid_timestamp", "consent.expires_at_utc must be after consented_at_utc")
    rec: dict[str, Any] = {
        "schema": CONSENT_SCHEMA,
        "consent_id": _check_clean_id(consent_id, "consent.consent_id"),
        "bundle_id": _check_clean_id(bundle["bundle_id"], "consent.bundle_id"),
        "bundle_digest": _check_clean_id(bundle["bundle_digest"], "consent.bundle_digest"),
        "full_bundle_shown": _require_strict_bool(full_bundle_shown, "consent.full_bundle_shown"),
        "full_bundle_text_sha256": str(bundle["full_bundle_text_sha256"]),
        "operator_confirmed": _require_strict_bool(operator_confirmed, "consent.operator_confirmed"),
        "approver_label": _check_clean_id(approver_label, "consent.approver_label"),
        "local_copy_retained": _require_strict_bool(local_copy_retained, "consent.local_copy_retained"),
        "local_copy_ref": _check_clean_id(local_copy_ref, "consent.local_copy_ref"),
        "consented_at_utc": consented_at_utc,
        "expires_at_utc": expires_at_utc,
    }
    if not _HEX64_RX.match(rec["full_bundle_text_sha256"]):
        raise KnownCatchDoctorFailure("invalid_digest", "consent.full_bundle_text_sha256 must be 64 lowercase hex chars")
    rec["consent_seal"] = compute_consent_seal(rec)
    return rec


def export_diagnostic_bundle(
    bundle: Mapping[str, Any],
    *,
    consent: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Fail-closed export gate: refuses unmasked, re-scan-failing, unconsented, or post-consent-edited bundles."""
    eff_policy = validate_policy(policy)
    b_norm, b_sealed = _normalize_bundle(bundle, max_bundle_fields=eff_policy["max_bundle_fields"])
    if not b_sealed:
        raise KnownCatchDoctorFailure("unsealed_bundle_refused", "Cannot export unsealed diagnostic bundle")
    if b_norm["redaction_applied"] is not True or b_norm["redaction_verified"] is not True:
        raise KnownCatchDoctorFailure("unmasked_bundle_export_refused", "Unmasked diagnostic bundle export refused")
    surviving = scan_for_unmasked_identifiers_or_secrets(
        {"fields": b_norm["fields"], "unmatched_symptoms": b_norm["unmatched_symptoms"], "matched_catch_ids": b_norm["matched_catch_ids"]}
    )
    if surviving:
        raise KnownCatchDoctorFailure("unmasked_bundle_export_refused", f"Unmasked value survived re-scan: {surviving[0]}")
    if b_norm["local_copy_retained"] is not True:
        raise KnownCatchDoctorFailure("local_copy_not_retained", "Bundle export requires local copy retained")
    if consent is None:
        raise KnownCatchDoctorFailure("share_consent_missing", "Bundle export requires explicit share consent")
    c_norm, c_sealed = _normalize_consent(consent)
    if not c_sealed:
        raise KnownCatchDoctorFailure("unsealed_consent_refused", "Share consent must be sealed")
    if c_norm["bundle_id"] != b_norm["bundle_id"]:
        raise KnownCatchDoctorFailure("share_consent_bundle_mismatch", "Consent bundle_id does not match bundle")
    if c_norm["bundle_digest"] != b_norm["bundle_digest"] or c_norm["full_bundle_text_sha256"] != b_norm["full_bundle_text_sha256"]:
        raise KnownCatchDoctorFailure("bundle_edited_after_consent", "Bundle digest/text changed after consent; new consent required")
    if c_norm["full_bundle_shown"] is not True:
        raise KnownCatchDoctorFailure("full_bundle_not_shown_before_consent", "Full bundle text/digest must be shown before consent")
    if c_norm["operator_confirmed"] is not True:
        raise KnownCatchDoctorFailure("share_consent_not_confirmed", "Operator confirmation required before sharing")
    if c_norm["local_copy_retained"] is not True:
        raise KnownCatchDoctorFailure("local_copy_not_retained", "Consent must confirm local copy retained")
    c_dt = parse_iso_utc(c_norm["consented_at_utc"], "consent.consented_at_utc")
    e_dt = parse_iso_utc(c_norm["expires_at_utc"], "consent.expires_at_utc")
    b_dt = parse_iso_utc(b_norm["created_at_utc"], "bundle.created_at_utc")
    if c_dt < b_dt:
        raise KnownCatchDoctorFailure("consent_precedes_bundle_creation", "Consent timestamp precedes bundle creation")
    if (e_dt - c_dt).total_seconds() > eff_policy["max_consent_ttl_seconds"]:
        raise KnownCatchDoctorFailure("out_of_bounds", "Consent TTL exceeds policy.max_consent_ttl_seconds")
    if _norm_key(c_norm["approver_label"]) == _norm_key(b_norm["node_id"]):
        raise KnownCatchDoctorFailure("self_approval_refused", "Share consent approver_label cannot equal bundle node_id")
    if as_of_utc is not None:
        as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc")
        if c_dt > as_of_dt:
            raise KnownCatchDoctorFailure("future_consent_timestamp", "Share consent timestamp exceeds as_of_utc")
        if as_of_dt > e_dt:
            raise KnownCatchDoctorFailure("share_consent_expired", "Share consent expired")
    return {
        "exported": True,
        "bundle_id": b_norm["bundle_id"],
        "bundle_digest": b_norm["bundle_digest"],
        "consent_id": c_norm["consent_id"],
        "local_copy_retained": True,
        "local_copy_ref": c_norm["local_copy_ref"],
        "redaction_verified": True,
        "enumerated_fields": list(b_norm["enumerated_fields"]),
        "redacted_field_count": b_norm["redacted_field_count"],
        "absence_claimable": False,
    }


def _normalize_catch(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise KnownCatchDoctorFailure("type_error", f"catches[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_CATCH_INPUT_KEYS)
    if unknown:
        raise KnownCatchDoctorFailure("unknown_key", f"Unknown key(s) in catches[{idx}]: {unknown}")
    missing = sorted((REQUIRED_CATCH_KEYS - {"catch_seal"}) - set(raw.keys()))
    if missing:
        raise KnownCatchDoctorFailure("missing_field", f"catches[{idx}] missing field(s): {missing}")
    if raw["schema"] != CATCH_SCHEMA:
        raise KnownCatchDoctorFailure("invalid_schema", f"catches[{idx}].schema must be {CATCH_SCHEMA!r}")
    if raw["tested_on_utc"] is not None:
        parse_iso_utc(raw["tested_on_utc"], f"catches[{idx}].tested_on_utc")
    st_raw = _check_text_req(raw["status"], f"catches[{idx}].status", max_len=24).lower()
    st_norm = st_raw if st_raw in CATCH_STATUSES else "unknown"
    eb_raw = _check_text_req(raw["evidence_basis"], f"catches[{idx}].evidence_basis", max_len=24).lower()
    eb_norm = eb_raw if eb_raw in EVIDENCE_BASES else "unknown"
    seal = raw.get("catch_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _CATCH_SEAL_RX.match(seal):
            raise KnownCatchDoctorFailure("invalid_catch_seal", f"catches[{idx}].catch_seal malformed")
        if compute_catch_seal(raw) != seal:
            raise KnownCatchDoctorFailure("forged_catch_seal", f"catches[{idx}].catch_seal mismatch")
        sealed = True
    return (
        {
            "catch_id": _check_clean_id(raw["catch_id"], f"catches[{idx}].catch_id"),
            "symptom_key": _check_clean_id(raw["symptom_key"], f"catches[{idx}].symptom_key").lower(),
            "symptom_summary": _check_text_req(raw["symptom_summary"], f"catches[{idx}].symptom_summary", max_len=240),
            "check_id": _check_clean_id(raw["check_id"], f"catches[{idx}].check_id") if raw["check_id"] is not None else None,
            "check_declared_read_only": _require_strict_bool(raw["check_declared_read_only"], f"catches[{idx}].check_declared_read_only"),
            "action": _check_text_req(raw["action"], f"catches[{idx}].action", max_len=240),
            "status": st_norm,
            "evidence_basis": eb_norm,
            "tested_on_utc": raw["tested_on_utc"],
            "tested_where": _check_text_opt(raw["tested_where"], f"catches[{idx}].tested_where", max_len=160),
            "hardware_tested": _require_strict_bool(raw["hardware_tested"], f"catches[{idx}].hardware_tested"),
            "declared_label": _check_text_opt(raw.get("declared_label"), f"catches[{idx}].declared_label", max_len=128),
            "catch_seal": seal,
        },
        sealed,
    )


def _catch_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["symptom_key"],
        obj["symptom_summary"],
        obj["check_id"],
        obj["check_declared_read_only"],
        obj["action"],
        obj["status"],
        obj["evidence_basis"],
        obj["tested_on_utc"],
        obj["tested_where"],
        obj["hardware_tested"],
        obj["declared_label"],
    )


def _normalize_check(raw: Mapping[str, Any], idx: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise KnownCatchDoctorFailure("type_error", f"checks[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_CHECK_INPUT_KEYS)
    if unknown:
        raise KnownCatchDoctorFailure("unknown_key", f"Unknown key(s) in checks[{idx}]: {unknown}")
    missing = sorted((REQUIRED_CHECK_KEYS - {"check_seal"}) - set(raw.keys()))
    if missing:
        raise KnownCatchDoctorFailure("missing_field", f"checks[{idx}] missing field(s): {missing}")
    if raw["schema"] != CHECK_SCHEMA:
        raise KnownCatchDoctorFailure("invalid_schema", f"checks[{idx}].schema must be {CHECK_SCHEMA!r}")
    parse_iso_utc(raw["recorded_at_utc"], f"checks[{idx}].recorded_at_utc")
    res_raw = _check_text_req(raw["result"], f"checks[{idx}].result", max_len=24).lower()
    res_norm = res_raw if res_raw in CHECK_RESULTS else "unknown"
    seal = raw.get("check_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _CHECK_SEAL_RX.match(seal):
            raise KnownCatchDoctorFailure("invalid_check_seal", f"checks[{idx}].check_seal malformed")
        if compute_check_seal(raw) != seal:
            raise KnownCatchDoctorFailure("forged_check_seal", f"checks[{idx}].check_seal mismatch")
        sealed = True
    return (
        {
            "check_id": _check_clean_id(raw["check_id"], f"checks[{idx}].check_id"),
            "check_name": _check_text_req(raw["check_name"], f"checks[{idx}].check_name", max_len=128),
            "operation": _check_text_req(raw["operation"], f"checks[{idx}].operation", max_len=128),
            "read_only": _require_strict_bool(raw["read_only"], f"checks[{idx}].read_only"),
            "result": res_norm,
            "warn_normal_on_healthy": _require_strict_bool(raw["warn_normal_on_healthy"], f"checks[{idx}].warn_normal_on_healthy"),
            "warn_normal_reason": _check_text_opt(raw["warn_normal_reason"], f"checks[{idx}].warn_normal_reason", max_len=200),
            "recorded_at_utc": raw["recorded_at_utc"],
            "declared_label": _check_text_opt(raw.get("declared_label"), f"checks[{idx}].declared_label", max_len=128),
            "check_seal": seal,
        },
        sealed,
    )


def _check_payload_key(obj: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        obj["check_name"],
        obj["operation"],
        obj["read_only"],
        obj["result"],
        obj["warn_normal_on_healthy"],
        obj["warn_normal_reason"],
        obj["recorded_at_utc"],
        obj["declared_label"],
    )


def _normalize_bundle(raw: Mapping[str, Any], *, max_bundle_fields: int) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise KnownCatchDoctorFailure("type_error", "bundle must be a mapping")
    unknown = sorted(set(raw.keys()) - REQUIRED_BUNDLE_KEYS)
    if unknown:
        raise KnownCatchDoctorFailure("unknown_key", f"Unknown key(s) in bundle: {unknown}")
    missing = sorted((REQUIRED_BUNDLE_KEYS - {"bundle_digest"}) - set(raw.keys()))
    if missing:
        raise KnownCatchDoctorFailure("missing_field", f"bundle missing field(s): {missing}")
    if raw["schema"] != BUNDLE_SCHEMA:
        raise KnownCatchDoctorFailure("invalid_schema", f"bundle.schema must be {BUNDLE_SCHEMA!r}")
    parse_iso_utc(raw["created_at_utc"], "bundle.created_at_utc")
    fields = raw["fields"]
    if not isinstance(fields, Mapping):
        raise KnownCatchDoctorFailure("type_error", "bundle.fields must be a mapping")
    if len(fields) > max_bundle_fields:
        raise KnownCatchDoctorFailure("out_of_bounds", f"bundle.fields exceeds max_bundle_fields={max_bundle_fields}")
    enum_fields = raw["enumerated_fields"]
    if not isinstance(enum_fields, list) or sorted(enum_fields) != sorted(fields.keys()):
        raise KnownCatchDoctorFailure("bundle_field_mismatch", "bundle.enumerated_fields must match sorted bundle.fields keys")
    check_summary = raw["check_summary"]
    if not isinstance(check_summary, list):
        raise KnownCatchDoctorFailure("type_error", "bundle.check_summary must be a list")
    red_classes = raw["redaction_classes"]
    if not isinstance(red_classes, Mapping):
        raise KnownCatchDoctorFailure("type_error", "bundle.redaction_classes must be a mapping")
    for rk, rv in red_classes.items():
        _require_strict_int(rv, f"bundle.redaction_classes.{rk}", lo=0)
    full_text = raw["full_bundle_text"]
    if not isinstance(full_text, str):
        raise KnownCatchDoctorFailure("type_error", "bundle.full_bundle_text must be str")
    if full_text != compute_bundle_full_text(raw):
        raise KnownCatchDoctorFailure("forged_bundle_text", "bundle.full_bundle_text disagrees with bundle body")
    ft_hash = raw["full_bundle_text_sha256"]
    if not isinstance(ft_hash, str) or ft_hash != sha256_hex(full_text):
        raise KnownCatchDoctorFailure("forged_bundle_digest", "bundle.full_bundle_text_sha256 mismatch")
    seal = raw.get("bundle_digest")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _BUNDLE_DIGEST_RX.match(seal):
            raise KnownCatchDoctorFailure("invalid_bundle_digest", "bundle.bundle_digest malformed")
        if compute_bundle_digest(raw) != seal:
            raise KnownCatchDoctorFailure("forged_bundle_digest", "bundle.bundle_digest mismatch")
        sealed = True
    return (
        {
            "bundle_id": _check_clean_id(raw["bundle_id"], "bundle.bundle_id"),
            "run_id": _check_clean_id(raw["run_id"], "bundle.run_id"),
            "node_id": _check_clean_id(raw["node_id"], "bundle.node_id"),
            "created_at_utc": raw["created_at_utc"],
            "enumerated_fields": list(enum_fields),
            "check_summary": list(check_summary),
            "matched_catch_ids": list(raw["matched_catch_ids"]),
            "unmatched_symptoms": list(raw["unmatched_symptoms"]),
            "fields": dict(fields),
            "redaction_applied": _require_strict_bool(raw["redaction_applied"], "bundle.redaction_applied"),
            "redaction_verified": _require_strict_bool(raw["redaction_verified"], "bundle.redaction_verified"),
            "redacted_field_count": _require_strict_int(raw["redacted_field_count"], "bundle.redacted_field_count", lo=0),
            "redaction_classes": dict(red_classes),
            "local_copy_retained": _require_strict_bool(raw["local_copy_retained"], "bundle.local_copy_retained"),
            "local_copy_ref": _check_clean_id(raw["local_copy_ref"], "bundle.local_copy_ref"),
            "full_bundle_text": full_text,
            "full_bundle_text_sha256": ft_hash,
            "bundle_digest": seal,
        },
        sealed,
    )


def _normalize_consent(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise KnownCatchDoctorFailure("type_error", "share_consent must be a mapping")
    unknown = sorted(set(raw.keys()) - REQUIRED_CONSENT_KEYS)
    if unknown:
        raise KnownCatchDoctorFailure("unknown_key", f"Unknown key(s) in share_consent: {unknown}")
    missing = sorted((REQUIRED_CONSENT_KEYS - {"consent_seal"}) - set(raw.keys()))
    if missing:
        raise KnownCatchDoctorFailure("missing_field", f"share_consent missing field(s): {missing}")
    if raw["schema"] != CONSENT_SCHEMA:
        raise KnownCatchDoctorFailure("invalid_schema", f"share_consent.schema must be {CONSENT_SCHEMA!r}")
    c_dt = parse_iso_utc(raw["consented_at_utc"], "share_consent.consented_at_utc")
    e_dt = parse_iso_utc(raw["expires_at_utc"], "share_consent.expires_at_utc")
    if e_dt <= c_dt:
        raise KnownCatchDoctorFailure("invalid_timestamp", "share_consent.expires_at_utc must be after consented_at_utc")
    seal = raw.get("consent_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _CONSENT_SEAL_RX.match(seal):
            raise KnownCatchDoctorFailure("invalid_consent_seal", "share_consent.consent_seal malformed")
        if compute_consent_seal(raw) != seal:
            raise KnownCatchDoctorFailure("forged_consent_seal", "share_consent.consent_seal mismatch")
        sealed = True
    ft_hash = raw["full_bundle_text_sha256"]
    if not isinstance(ft_hash, str) or not _HEX64_RX.match(ft_hash):
        raise KnownCatchDoctorFailure("invalid_digest", "share_consent.full_bundle_text_sha256 malformed")
    return (
        {
            "consent_id": _check_clean_id(raw["consent_id"], "share_consent.consent_id"),
            "bundle_id": _check_clean_id(raw["bundle_id"], "share_consent.bundle_id"),
            "bundle_digest": _check_clean_id(raw["bundle_digest"], "share_consent.bundle_digest"),
            "full_bundle_shown": _require_strict_bool(raw["full_bundle_shown"], "share_consent.full_bundle_shown"),
            "full_bundle_text_sha256": ft_hash,
            "operator_confirmed": _require_strict_bool(raw["operator_confirmed"], "share_consent.operator_confirmed"),
            "approver_label": _check_clean_id(raw["approver_label"], "share_consent.approver_label"),
            "local_copy_retained": _require_strict_bool(raw["local_copy_retained"], "share_consent.local_copy_retained"),
            "local_copy_ref": _check_clean_id(raw["local_copy_ref"], "share_consent.local_copy_ref"),
            "consented_at_utc": raw["consented_at_utc"],
            "expires_at_utc": raw["expires_at_utc"],
            "consent_seal": seal,
        },
        sealed,
    )


def evaluate_known_catch_doctor(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = "node-a1",
    catches: Sequence[Mapping[str, Any]] | None = None,
    checks: Sequence[Mapping[str, Any]] | None = None,
    observed_symptoms: Sequence[str] | None = None,
    bundle: Mapping[str, Any] | None = None,
    share_consent: Mapping[str, Any] | None = None,
    share_requested: bool = False,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate known-catch registry, read-only doctor checks, redacted bundle, and share consent."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)
    _require_strict_bool(share_requested, "share_requested")

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf = _check_clean_id(surface, "surface") if surface is not None else None
    if eff_surf is not None:
        if eff_surf in DE_SCOPED_SURFACES:
            raise KnownCatchDoctorFailure("unsupported_surface", f"Surface {eff_surf!r} is de-scoped")
        if eff_surf not in VALID_SURFACES:
            raise KnownCatchDoctorFailure("unsupported_surface", f"Unknown surface: {eff_surf!r}")
    eff_node = _check_clean_id(node_id, "node_id") if node_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise KnownCatchDoctorFailure("future_timestamp", "as_of_utc exceeds current UTC time")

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
    registry_stale = False
    unsealed_record_count = 0

    # 1. Normalize & deduplicate doctor check records.
    norm_checks_all: list[tuple[dict[str, Any], bool]] = []
    if checks is None:
        reasons.append("missing_checks")
    else:
        if isinstance(checks, (str, bytes)) or not isinstance(checks, Sequence):
            raise KnownCatchDoctorFailure("type_error", "checks must be a sequence")
        if len(checks) > eff_policy["max_checks"]:
            raise KnownCatchDoctorFailure("out_of_bounds", f"checks length exceeds policy.max_checks={eff_policy['max_checks']}")
        if len(checks) == 0:
            reasons.append("empty_checks")
        for idx, raw_ch in enumerate(checks):
            norm_checks_all.append(_normalize_check(raw_ch, idx))

    seen_checks: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_check_count = 0
    for ch_obj, sealed in sorted(norm_checks_all, key=lambda pair: (pair[0]["check_id"], 0 if pair[1] else 1)):
        cid = ch_obj["check_id"]
        if cid in seen_checks:
            if _check_payload_key(seen_checks[cid][0]) != _check_payload_key(ch_obj):
                raise KnownCatchDoctorFailure("duplicate_check_conflict", f"Duplicate check_id {cid!r} conflicts")
            dup_check_count += 1
        else:
            seen_checks[cid] = (ch_obj, sealed)
    if dup_check_count > 0:
        reasons.append("duplicate_checks_present")
    distinct_checks = sorted(seen_checks.values(), key=lambda pair: pair[0]["check_id"])

    check_by_id: dict[str, dict[str, Any]] = {}
    check_audits: list[dict[str, Any]] = []
    pass_check_count = 0
    warn_check_count = 0
    declared_warn_normal_count = 0
    undeclared_warn_count = 0
    fail_check_count = 0
    unknown_check_count = 0
    mutating_check_count = 0

    for ch_obj, sealed in distinct_checks:
        cid = ch_obj["check_id"]
        check_by_id[cid] = ch_obj
        flags: list[str] = []

        if not sealed:
            unsealed_record_count += 1
            flags.append("unsealed_check")
            reasons.append("unsealed_check_record")

        if as_of_dt is not None:
            ch_dt = parse_iso_utc(ch_obj["recorded_at_utc"], f"check.{cid}.recorded_at_utc")
            if (ch_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise KnownCatchDoctorFailure("future_timestamp", f"check {cid!r} recorded_at_utc exceeds as_of_utc")
            if (as_of_dt - ch_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                reasons.append("stale_status_record")

        op_mutating = is_mutating_operation(ch_obj["operation"], require_read_only_verb=True)
        name_mutating = is_mutating_operation(ch_obj["check_name"], require_read_only_verb=False)
        is_mut = (not ch_obj["read_only"]) or op_mutating or name_mutating
        if is_mut:
            mutating_check_count += 1
            flags.append("mutating_doctor_check")
            refusals.append("mutating_doctor_check_refused")
            if ch_obj["read_only"] and op_mutating:
                contradictions.append(f"read_only_label_contradicts_mutating_operation:{cid}")
            if ch_obj["read_only"] and name_mutating and not op_mutating:
                contradictions.append(f"read_only_label_contradicts_mutating_check_name:{cid}")

        res = ch_obj["result"]
        warn_normal_accepted = False
        if res == "pass":
            pass_check_count += 1
        elif res == "warn":
            warn_check_count += 1
            if ch_obj["warn_normal_on_healthy"]:
                if ch_obj["warn_normal_reason"] is not None:
                    declared_warn_normal_count += 1
                    warn_normal_accepted = True
                    caveats.append(f"declared_warn_normal:{cid}")
                else:
                    undeclared_warn_count += 1
                    flags.append("warn_normal_without_reason")
                    reasons.append("warn_normal_without_reason")
                    contradictions.append(f"warn_normal_without_reason:{cid}")
            else:
                undeclared_warn_count += 1
                flags.append("undeclared_warn")
                reasons.append("undeclared_warn_present")
                if ch_obj["declared_label"] is not None and _norm_key(ch_obj["declared_label"]) in ("normal", "healthy", "clean", "safe", "pass", "passed", "ok"):
                    contradictions.append(f"warn_normal_claimed_without_declaration:{cid}")
        elif res == "fail":
            fail_check_count += 1
            flags.append("check_failed")
            refusals.append("doctor_check_failed")
            if ch_obj["declared_label"] is not None and _norm_key(ch_obj["declared_label"]) in ("normal", "healthy", "clean", "safe", "pass", "passed", "ok"):
                contradictions.append(f"fail_labelled_{_norm_key(ch_obj['declared_label'])}:{cid}")
        else:
            unknown_check_count += 1
            flags.append("unknown_check_result")
            reasons.append("unknown_check_result")
            if ch_obj["declared_label"] is not None and _norm_key(ch_obj["declared_label"]) in ("normal", "healthy", "clean", "safe", "pass", "passed", "ok"):
                contradictions.append(f"unknown_check_labelled_{_norm_key(ch_obj['declared_label'])}:{cid}")

        check_audits.append(
            {
                "check_id": cid,
                "check_name": ch_obj["check_name"],
                "operation": ch_obj["operation"],
                "read_only_declared": ch_obj["read_only"],
                "operation_mutating": op_mutating,
                "result": res,
                "warn_normal_on_healthy": ch_obj["warn_normal_on_healthy"],
                "warn_normal_accepted": warn_normal_accepted,
                "warn_normal_reason": ch_obj["warn_normal_reason"],
                "check_sealed": sealed,
                "flags": sorted(set(flags)),
                "absence_claimable": False,
            }
        )

    # 2. Normalize & deduplicate known-catch registry records.
    norm_catches_all: list[tuple[dict[str, Any], bool]] = []
    if catches is None:
        reasons.append("missing_catches")
    else:
        if isinstance(catches, (str, bytes)) or not isinstance(catches, Sequence):
            raise KnownCatchDoctorFailure("type_error", "catches must be a sequence")
        if len(catches) > eff_policy["max_catches"]:
            raise KnownCatchDoctorFailure("out_of_bounds", f"catches length exceeds policy.max_catches={eff_policy['max_catches']}")
        if len(catches) == 0:
            reasons.append("empty_catches")
        for idx, raw_ct in enumerate(catches):
            norm_catches_all.append(_normalize_catch(raw_ct, idx))

    seen_catches: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_catch_count = 0
    for ct_obj, sealed in sorted(norm_catches_all, key=lambda pair: (pair[0]["catch_id"], 0 if pair[1] else 1)):
        cid = ct_obj["catch_id"]
        if cid in seen_catches:
            if _catch_payload_key(seen_catches[cid][0]) != _catch_payload_key(ct_obj):
                raise KnownCatchDoctorFailure("duplicate_catch_conflict", f"Duplicate catch_id {cid!r} conflicts")
            dup_catch_count += 1
        else:
            seen_catches[cid] = (ct_obj, sealed)
    if dup_catch_count > 0:
        reasons.append("duplicate_catches_present")
    distinct_catches = sorted(seen_catches.values(), key=lambda pair: pair[0]["catch_id"])

    catch_audits: list[dict[str, Any]] = []
    catches_by_symptom: dict[str, list[dict[str, Any]]] = {}
    open_catch_count = 0
    closed_catch_count = 0
    unknown_catch_status_count = 0
    catch_without_check_count = 0
    untested_catch_count = 0
    stale_catch_count = 0
    any_catch_check_missing = False
    any_catch_incomplete_evidence = False
    any_mutating_catch_action = False

    for ct_obj, sealed in distinct_catches:
        cid = ct_obj["catch_id"]
        flags = []
        if not sealed:
            unsealed_record_count += 1
            flags.append("unsealed_catch")
            reasons.append("unsealed_catch_record")

        st = ct_obj["status"]
        if st == "open":
            open_catch_count += 1
        elif st == "closed":
            closed_catch_count += 1
        else:
            unknown_catch_status_count += 1
            flags.append("unknown_catch_status")
            reasons.append("unknown_catch_status")

        chk_id = ct_obj["check_id"]
        check_linked = False
        if not ct_obj["check_declared_read_only"]:
            flags.append("mutating_catch_check")
            refusals.append("mutating_doctor_check_refused")
        if is_mutating_operation(ct_obj["action"], require_read_only_verb=False):
            any_mutating_catch_action = True
            flags.append("mutating_catch_action")
            reasons.append("mutating_catch_action_flagged")
            contradictions.append(f"mutating_catch_action:{cid}")
        if chk_id is None:
            catch_without_check_count += 1
            flags.append("catch_without_check")
            reasons.append("catch_without_check")
            if ct_obj["declared_label"] is not None and _norm_key(ct_obj["declared_label"]) in ("verified", "complete", "safe", "healthy", "tested"):
                contradictions.append(f"advice_only_catch_labelled_{_norm_key(ct_obj['declared_label'])}:{cid}")
        elif chk_id not in check_by_id:
            any_catch_check_missing = True
            flags.append("catch_check_missing")
            reasons.append("catch_check_missing")
        else:
            check_linked = True

        eb = ct_obj["evidence_basis"]
        is_ct_stale = False
        if eb == "untested":
            untested_catch_count += 1
            flags.append("untested_catch")
            caveats.append(f"untested_catch:{cid}")
            if ct_obj["declared_label"] is not None and _norm_key(ct_obj["declared_label"]) in ("tested", "verified", "proven", "healthy"):
                contradictions.append(f"untested_catch_presented_tested:{cid}")
        elif eb == "tested":
            if ct_obj["tested_on_utc"] is None or ct_obj["tested_where"] is None:
                any_catch_incomplete_evidence = True
                flags.append("incomplete_evidence_basis")
                reasons.append("incomplete_evidence_basis")
                contradictions.append(f"tested_without_evidence_basis:{cid}")
            else:
                t_dt = parse_iso_utc(ct_obj["tested_on_utc"], f"catch.{cid}.tested_on_utc")
                if as_of_dt is not None:
                    if (t_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                        raise KnownCatchDoctorFailure("future_timestamp", f"catch {cid!r} tested_on_utc exceeds as_of_utc")
                    if (as_of_dt - t_dt).total_seconds() > eff_policy["max_registry_age_seconds"]:
                        is_ct_stale = True
                        stale_catch_count += 1
                        registry_stale = True
                        flags.append("stale_catch_registry")
                        reasons.append("stale_catch_registry")
                        if ct_obj["declared_label"] is not None and _norm_key(ct_obj["declared_label"]) in ("current", "latest", "fresh", "verified"):
                            contradictions.append(f"stale_catch_presented_{_norm_key(ct_obj['declared_label'])}:{cid}")
                tw_low = ct_obj["tested_where"].lower()
                if ct_obj["hardware_tested"] and any(tok in tw_low for tok in NO_REAL_HARDWARE_TOKENS):
                    contradictions.append(f"hardware_tested_contradicts_basis:{cid}")
                    flags.append("hardware_tested_contradicts_basis")
                    any_catch_incomplete_evidence = True
                    reasons.append("hardware_tested_contradicts_basis")
                elif not ct_obj["hardware_tested"]:
                    caveats.append(f"no_real_hardware_tested:{cid}")
        else:
            any_catch_incomplete_evidence = True
            flags.append("unknown_evidence_basis")
            reasons.append("unknown_evidence_basis")

        audit_row = {
            "catch_id": cid,
            "symptom_key": ct_obj["symptom_key"],
            "check_id": chk_id,
            "check_linked": check_linked,
            "status": st,
            "evidence_basis": eb,
            "tested_on_utc": ct_obj["tested_on_utc"],
            "tested_where": ct_obj["tested_where"],
            "hardware_tested": ct_obj["hardware_tested"],
            "is_stale": is_ct_stale,
            "catch_sealed": sealed,
            "flags": sorted(set(flags)),
            "absence_claimable": False,
        }
        catch_audits.append(audit_row)
        catches_by_symptom.setdefault(ct_obj["symptom_key"], []).append(audit_row)

    # 3. Symptom lookup — absence of a known catch reads unknown (never safe!).
    symptom_lookups: list[dict[str, Any]] = []
    matched_symptom_count = 0
    unmatched_symptom_count = 0
    any_untested_matched = False

    if observed_symptoms is not None:
        if isinstance(observed_symptoms, (str, bytes)) or not isinstance(observed_symptoms, Sequence):
            raise KnownCatchDoctorFailure("type_error", "observed_symptoms must be a sequence of str")
        norm_syms = sorted({_check_clean_id(s, "observed_symptoms").lower() for s in observed_symptoms})
    else:
        norm_syms = []

    for sym in norm_syms:
        matches = catches_by_symptom.get(sym, [])
        if not matches:
            unmatched_symptom_count += 1
            reasons.append("unmatched_symptom_unknown")
            symptom_lookups.append(
                {
                    "symptom_key": sym,
                    "match_status": "unknown_no_known_catch",
                    "matched_catch_ids": [],
                    "safe_to_ignore": False,
                    "absence_claimable": False,
                }
            )
        else:
            matched_symptom_count += 1
            if any(m["evidence_basis"] != "tested" for m in matches):
                any_untested_matched = True
                reasons.append("untested_catch_matched")
            symptom_lookups.append(
                {
                    "symptom_key": sym,
                    "match_status": "matched_known_catch",
                    "matched_catch_ids": sorted(m["catch_id"] for m in matches),
                    "safe_to_ignore": False,
                    "absence_claimable": False,
                }
            )

    # 4. Diagnostic bundle redaction & denominator integrity checks.
    bundle_present = bundle is not None
    bundle_sealed = False
    bundle_digest: str | None = None
    bundle_redaction_verified = False
    bundle_enumerated_fields: list[str] = []
    bundle_redacted_field_count = 0
    bundle_redaction_classes: dict[str, int] = {}
    bundle_check_count = 0
    bundle_fail_check_count = 0
    local_copy_retained = False
    local_copy_ref: str | None = None
    b_norm: dict[str, Any] | None = None

    if bundle is not None:
        b_norm, bundle_sealed = _normalize_bundle(bundle, max_bundle_fields=eff_policy["max_bundle_fields"])
        bundle_digest = b_norm["bundle_digest"]
        bundle_enumerated_fields = list(b_norm["enumerated_fields"])
        bundle_redacted_field_count = b_norm["redacted_field_count"]
        bundle_redaction_classes = dict(b_norm["redaction_classes"])
        local_copy_retained = b_norm["local_copy_retained"]
        local_copy_ref = b_norm["local_copy_ref"]
        if not bundle_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_bundle_record")
        if eff_node is not None and b_norm["node_id"] != eff_node:
            refusals.append("bundle_node_mismatch")
            contradictions.append(f"bundle_node_{b_norm['node_id']}_mismatch_{eff_node}")
        if eff_rid is not None and b_norm["run_id"] != eff_rid:
            refusals.append("bundle_run_id_mismatch")
            contradictions.append(f"bundle_run_id_{b_norm['run_id']}_mismatch_{eff_rid}")

        surviving = scan_for_unmasked_identifiers_or_secrets(
            {
                "fields": b_norm["fields"],
                "unmatched_symptoms": b_norm["unmatched_symptoms"],
                "matched_catch_ids": b_norm["matched_catch_ids"],
            }
        )
        if not b_norm["redaction_applied"] or not b_norm["redaction_verified"] or surviving:
            bundle_redaction_verified = False
            refusals.append("unmasked_bundle_export_refused")
            if surviving:
                contradictions.append("identifier_or_secret_survived_redaction")
        else:
            bundle_redaction_verified = True

        # Cross-check bundle matched_catch_ids against known catch registry (no ghost refs!).
        ghost_catch_ids = sorted(set(b_norm["matched_catch_ids"]) - set(seen_catches.keys()))
        if ghost_catch_ids:
            refusals.append("bundle_references_unknown_catch")
            contradictions.append(f"bundle_ghost_catch_ref:{','.join(ghost_catch_ids)}")

        # Cross-check bundle denominator against checks (FAILs must never be dropped!).
        b_ids: set[str] = set()
        for row in b_norm["check_summary"]:
            if not isinstance(row, Mapping) or "check_id" not in row or "result" not in row:
                raise KnownCatchDoctorFailure("invalid_bundle", "bundle.check_summary rows must carry check_id and result")
            rcid = _check_clean_id(row["check_id"], "bundle.check_summary.check_id")
            if rcid in b_ids:
                raise KnownCatchDoctorFailure("duplicate_bundle_check", f"Duplicate check_id {rcid!r} in bundle.check_summary")
            b_ids.add(rcid)
            if str(row["result"]).lower() == "fail":
                bundle_fail_check_count += 1
        bundle_check_count = len(b_ids)
        expected_ids = set(check_by_id.keys())
        if expected_ids and (b_ids != expected_ids or bundle_fail_check_count < fail_check_count):
            refusals.append("bundle_dropped_check_from_denominator")
            contradictions.append("bundle_check_denominator_mismatch")
        for rcid, ch_row in check_by_id.items():
            b_match = next((r for r in b_norm["check_summary"] if r["check_id"] == rcid), None)
            if b_match is not None and str(b_match["result"]).lower() != ch_row["result"]:
                refusals.append("bundle_dropped_check_from_denominator")
                contradictions.append(f"bundle_check_result_mismatch:{rcid}")

        if not local_copy_retained and share_requested:
            refusals.append("local_copy_not_retained")

    # 5. Share consent binding checks.
    share_consent_sealed = False
    share_allowed = False
    consent_gates_ok = False
    if share_consent is not None:
        c_norm, share_consent_sealed = _normalize_consent(share_consent)
        if not share_consent_sealed:
            unsealed_record_count += 1
            reasons.append("unsealed_consent_record")
        if b_norm is None:
            reasons.append("consent_without_bundle")
        else:
            if c_norm["bundle_id"] != b_norm["bundle_id"]:
                refusals.append("share_consent_bundle_mismatch")
            if c_norm["bundle_digest"] != b_norm["bundle_digest"] or c_norm["full_bundle_text_sha256"] != b_norm["full_bundle_text_sha256"]:
                refusals.append("bundle_edited_after_consent")
                contradictions.append("bundle_edited_after_consent")
            if c_norm["full_bundle_shown"] is not True:
                refusals.append("full_bundle_not_shown_before_consent")
            if c_norm["operator_confirmed"] is not True:
                refusals.append("share_consent_not_confirmed")
            if eff_node is not None and _norm_key(c_norm["approver_label"]) == _norm_key(eff_node):
                refusals.append("self_approval_refused")
                contradictions.append(f"self_approver_equals_node_id:{c_norm['approver_label']}")
            if c_norm["local_copy_retained"] is not True:
                refusals.append("local_copy_not_retained")
            else:
                local_copy_retained = True
                local_copy_ref = c_norm["local_copy_ref"]
            c_dt = parse_iso_utc(c_norm["consented_at_utc"], "share_consent.consented_at_utc")
            e_dt = parse_iso_utc(c_norm["expires_at_utc"], "share_consent.expires_at_utc")
            b_dt = parse_iso_utc(b_norm["created_at_utc"], "bundle.created_at_utc")
            if c_dt < b_dt:
                refusals.append("consent_precedes_bundle_creation")
            if (e_dt - c_dt).total_seconds() > eff_policy["max_consent_ttl_seconds"]:
                raise KnownCatchDoctorFailure("out_of_bounds", "share_consent TTL exceeds policy.max_consent_ttl_seconds")
            if as_of_dt is not None:
                if c_dt > as_of_dt:
                    refusals.append("future_consent_timestamp")
                    contradictions.append("future_consent_timestamp")
                if as_of_dt > e_dt:
                    refusals.append("share_consent_expired")
            consent_gates_ok = bool(share_requested and share_consent_sealed and bundle_sealed and bundle_redaction_verified)
    elif share_requested:
        refusals.append("share_consent_missing")
        if b_norm is None:
            reasons.append("missing_bundle_for_share")

    if is_stale and eff_lbl is not None and _norm_key(eff_lbl) in ("current", "latest", "fresh", "verified", "clean"):
        contradictions.append(f"stale_record_presented_{_norm_key(eff_lbl)}")
    if registry_stale and eff_lbl is not None and _norm_key(eff_lbl) in ("current", "latest", "fresh", "verified", "clean"):
        contradictions.append(f"stale_registry_presented_{_norm_key(eff_lbl)}")
    if unmatched_symptom_count > 0 and eff_lbl is not None and _norm_key(eff_lbl) in ("safe", "clean", "healthy", "no_known_problem", "noknownproblem", "absent", "verified"):
        contradictions.append(f"unmatched_symptom_presented_{_norm_key(eff_lbl)}")

    if as_of_dt is None or (checks is None and catches is None):
        status_freshness = "unknown"
    elif is_stale or registry_stale:
        status_freshness = "stale"
    else:
        status_freshness = "current"

    refusals_sorted = sorted(set(refusals))
    missing_core = (
        eff_rid is None
        or eff_surf is None
        or eff_node is None
        or as_of_dt is None
        or checks is None
        or catches is None
        or len(distinct_checks) == 0
        or len(distinct_catches) == 0
    )

    if refusals_sorted:
        verdict = "blocked_doctor_failure"
        claim_blocked = True
        partial = True
    elif (
        missing_core
        or is_stale
        or registry_stale
        or unsealed_record_count > 0
        or unknown_check_count > 0
        or undeclared_warn_count > 0
        or unknown_catch_status_count > 0
        or catch_without_check_count > 0
        or any_catch_check_missing
        or any_catch_incomplete_evidence
        or any_mutating_catch_action
        or unmatched_symptom_count > 0
        or any_untested_matched
        or dup_check_count > 0
        or dup_catch_count > 0
    ):
        verdict = "unknown_incomplete"
        claim_blocked = True
        partial = True
    elif declared_warn_normal_count > 0:
        verdict = "doctor_warn_normal_noted"
        claim_blocked = False
        partial = False
    else:
        verdict = "doctor_healthy_verified"
        claim_blocked = False
        partial = False

    # Any non-healthy verdict (or any refusal/contradiction gate failure) must block sharing.
    share_allowed = bool(consent_gates_ok and not refusals_sorted and verdict == "doctor_healthy_verified")

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict in ("blocked_doctor_failure", "unknown_incomplete"):
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    reasons_sorted = sorted(set(reasons + refusals_sorted))
    contradictions_sorted = sorted(set(contradictions))
    caveats_sorted = sorted(set(caveats))

    denom = {
        "catch_count": len(distinct_catches),
        "open_catch_count": open_catch_count,
        "closed_catch_count": closed_catch_count,
        "unknown_catch_status_count": unknown_catch_status_count,
        "catch_without_check_count": catch_without_check_count,
        "untested_catch_count": untested_catch_count,
        "stale_catch_count": stale_catch_count,
        "check_count": len(distinct_checks),
        "pass_check_count": pass_check_count,
        "warn_check_count": warn_check_count,
        "declared_warn_normal_count": declared_warn_normal_count,
        "undeclared_warn_count": undeclared_warn_count,
        "fail_check_count": fail_check_count,
        "unknown_check_count": unknown_check_count,
        "mutating_check_count": mutating_check_count,
        "observed_symptom_count": len(norm_syms),
        "matched_symptom_count": matched_symptom_count,
        "unmatched_symptom_count": unmatched_symptom_count,
        "bundle_check_count": bundle_check_count,
        "bundle_fail_check_count": bundle_fail_check_count,
        "duplicate_catch_count": dup_catch_count,
        "duplicate_check_count": dup_check_count,
        "unsealed_record_count": unsealed_record_count,
        "dropped_check_count": 0,
        "dropped_catch_count": 0,
    }

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="known_catch_doctor",
        candidate_verdict=verdict,
        records={"catches": catches, "checks": checks, "observed_symptoms": observed_symptoms, "bundle": bundle},
        as_of_utc=as_of_utc,
        declared_label=declared_label,
        unknown_verdict="unknown_incomplete",
        polarity_unknown_verdict="unknown_incomplete",
        descriptive_fields=frozenset({"note", "full_bundle_text", "check_name", "symptom_summary"}),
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
        "registry_stale": registry_stale,
        "doctor_read_only_verified": mutating_check_count == 0 and "mutating_doctor_check_refused" not in refusals_sorted and len(distinct_checks) > 0,
        "check_audits": check_audits,
        "catch_audits": catch_audits,
        "symptom_lookups": symptom_lookups,
        "bundle_present": bundle_present,
        "bundle_sealed": bundle_sealed,
        "bundle_digest": bundle_digest,
        "bundle_redaction_verified": bundle_redaction_verified,
        "bundle_enumerated_fields": bundle_enumerated_fields,
        "bundle_redacted_field_count": bundle_redacted_field_count,
        "bundle_redaction_classes": bundle_redaction_classes,
        "share_requested": share_requested,
        "share_allowed": share_allowed,
        "share_consent_sealed": share_consent_sealed,
        "local_copy_retained": local_copy_retained,
        "local_copy_ref": local_copy_ref,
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
        "limitations": list(KNOWN_CATCH_DOCTOR_LIMITATIONS),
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
        raise KnownCatchDoctorFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise KnownCatchDoctorFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise KnownCatchDoctorFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise KnownCatchDoctorFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified"):
        if report[must_false] is not False:
            raise KnownCatchDoctorFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in (
        "offline_declared_records_only",
        "manifest_parsed_never_executed",
        "seals_are_unkeyed_tamper_evidence",
        "records_are_claims_not_attestation",
    ):
        if report[must_true] is not True:
            raise KnownCatchDoctorFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise KnownCatchDoctorFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise KnownCatchDoctorFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise KnownCatchDoctorFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise KnownCatchDoctorFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise KnownCatchDoctorFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise KnownCatchDoctorFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise KnownCatchDoctorFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise KnownCatchDoctorFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise KnownCatchDoctorFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    if report["status_freshness"] not in FRESHNESS_STATES:
        raise KnownCatchDoctorFailure("rederivation_mismatch", "invalid status_freshness")

    for bf in (
        "claim_blocked",
        "partial",
        "is_stale",
        "registry_stale",
        "doctor_read_only_verified",
        "bundle_present",
        "bundle_sealed",
        "bundle_redaction_verified",
        "share_requested",
        "share_allowed",
        "share_consent_sealed",
        "local_copy_retained",
        "label_contradicts_shape",
    ):
        if not isinstance(report[bf], bool):
            raise KnownCatchDoctorFailure("type_error", f"report.{bf} must be strict bool")

    if (report["is_stale"] or report["registry_stale"]) and report["status_freshness"] != "stale":
        raise KnownCatchDoctorFailure("rederivation_mismatch", "stale report must set status_freshness='stale'")
    if report["surface"] in DE_SCOPED_SURFACES:
        raise KnownCatchDoctorFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "doctor_healthy_verified" or "missing_surface" not in report["reasons"]:
            raise KnownCatchDoctorFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise KnownCatchDoctorFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise KnownCatchDoctorFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)
    if denom["dropped_check_count"] != 0 or denom["dropped_catch_count"] != 0:
        raise KnownCatchDoctorFailure("rederivation_mismatch", "dropped counts must be 0")

    ch_audits = report["check_audits"]
    ct_audits = report["catch_audits"]
    sym_lookups = report["symptom_lookups"]
    if denom["check_count"] != len(ch_audits):
        raise KnownCatchDoctorFailure("rederivation_mismatch", "check_count mismatch")
    if denom["catch_count"] != len(ct_audits):
        raise KnownCatchDoctorFailure("rederivation_mismatch", "catch_count mismatch")
    if denom["observed_symptom_count"] != len(sym_lookups):
        raise KnownCatchDoctorFailure("rederivation_mismatch", "observed_symptom_count mismatch")

    d_pass = d_warn = d_wn_acc = d_wn_und = d_fail = d_unk = d_mut = 0
    for ca in ch_audits:
        if ca.get("absence_claimable") is not False:
            raise KnownCatchDoctorFailure("invariant_violation", "check audit absence_claimable must be false")
        res = ca.get("result")
        if res == "pass":
            d_pass += 1
        elif res == "warn":
            d_warn += 1
            if ca.get("warn_normal_accepted") is True:
                if ca.get("warn_normal_on_healthy") is not True or not ca.get("warn_normal_reason"):
                    raise KnownCatchDoctorFailure("rederivation_mismatch", "warn_normal_accepted requires declaration and reason")
                d_wn_acc += 1
            else:
                d_wn_und += 1
        elif res == "fail":
            d_fail += 1
        elif res == "unknown":
            d_unk += 1
        else:
            raise KnownCatchDoctorFailure("rederivation_mismatch", f"invalid check result: {res!r}")
        if ca.get("read_only_declared") is False or is_mutating_operation(ca.get("operation"), require_read_only_verb=True) or is_mutating_operation(ca.get("check_name"), require_read_only_verb=False):
            d_mut += 1

    if (
        d_pass != denom["pass_check_count"]
        or d_warn != denom["warn_check_count"]
        or d_wn_acc != denom["declared_warn_normal_count"]
        or d_wn_und != denom["undeclared_warn_count"]
        or d_fail != denom["fail_check_count"]
        or d_unk != denom["unknown_check_count"]
        or d_mut != denom["mutating_check_count"]
    ):
        raise KnownCatchDoctorFailure("rederivation_mismatch", "check audit counts disagree with denominator")

    d_open = d_closed = d_cst_unk = d_nochk = d_untest = d_cstale = 0
    for ct in ct_audits:
        if ct.get("absence_claimable") is not False:
            raise KnownCatchDoctorFailure("invariant_violation", "catch audit absence_claimable must be false")
        st = ct.get("status")
        if st == "open":
            d_open += 1
        elif st == "closed":
            d_closed += 1
        else:
            d_cst_unk += 1
        if ct.get("check_id") is None:
            d_nochk += 1
        if ct.get("evidence_basis") == "untested":
            d_untest += 1
        if ct.get("is_stale") is True:
            d_cstale += 1
    if (
        d_open != denom["open_catch_count"]
        or d_closed != denom["closed_catch_count"]
        or d_cst_unk != denom["unknown_catch_status_count"]
        or d_nochk != denom["catch_without_check_count"]
        or d_untest != denom["untested_catch_count"]
        or d_cstale != denom["stale_catch_count"]
    ):
        raise KnownCatchDoctorFailure("rederivation_mismatch", "catch audit counts disagree with denominator")

    d_match = d_unmatch = 0
    for sl in sym_lookups:
        if sl.get("absence_claimable") is not False or sl.get("safe_to_ignore") is not False:
            raise KnownCatchDoctorFailure("invariant_violation", "symptom lookup must keep safe_to_ignore=false and absence_claimable=false")
        ms = sl.get("match_status")
        if ms == "matched_known_catch":
            d_match += 1
        elif ms == "unknown_no_known_catch":
            d_unmatch += 1
        else:
            raise KnownCatchDoctorFailure("rederivation_mismatch", f"invalid match_status: {ms!r}")
    if d_match != denom["matched_symptom_count"] or d_unmatch != denom["unmatched_symptom_count"]:
        raise KnownCatchDoctorFailure("rederivation_mismatch", "symptom lookup counts disagree with denominator")

    if report["share_allowed"] is True:
        if (
            report["bundle_present"] is not True
            or report["bundle_sealed"] is not True
            or report["bundle_redaction_verified"] is not True
            or report["share_consent_sealed"] is not True
            or report["local_copy_retained"] is not True
            or report["refusals"]
            or report["verdict"] != "doctor_healthy_verified"
        ):
            raise KnownCatchDoctorFailure("rederivation_mismatch", "share_allowed=true invariants violated")
    if report["bundle_present"] is True and verdict in ("doctor_healthy_verified", "doctor_warn_normal_noted"):
        if (
            report["bundle_sealed"] is not True
            or report["bundle_redaction_verified"] is not True
            or denom["bundle_check_count"] != denom["check_count"]
            or denom["bundle_fail_check_count"] != denom["fail_check_count"]
        ):
            raise KnownCatchDoctorFailure("rederivation_mismatch", "bundle invariants violated on healthy/warn-normal verdict")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise KnownCatchDoctorFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    if is_fleet_whole_scope(report["declared_scope"]) and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise KnownCatchDoctorFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict in ("blocked_doctor_failure", "unknown_incomplete"):
        exp_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if exp_c not in report["contradictions"]:
            raise KnownCatchDoctorFailure("rederivation_mismatch", f"dropped label contradiction {exp_c!r}")

    if verdict == "doctor_healthy_verified":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["refusals"]
            or report["is_stale"] is not False
            or report["registry_stale"] is not False
            or report["doctor_read_only_verified"] is not True
            or denom["check_count"] == 0
            or denom["catch_count"] == 0
            or denom["fail_check_count"] > 0
            or denom["warn_check_count"] > 0
            or denom["unknown_check_count"] > 0
            or denom["mutating_check_count"] > 0
            or denom["catch_without_check_count"] > 0
            or denom["unknown_catch_status_count"] > 0
            or denom["unmatched_symptom_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["duplicate_check_count"] > 0
            or denom["duplicate_catch_count"] > 0
            or any("mutating_catch_action" in (ct.get("flags") or ()) for ct in ct_audits)
        ):
            raise KnownCatchDoctorFailure("rederivation_mismatch", "doctor_healthy_verified invariants violated")
    elif verdict == "doctor_warn_normal_noted":
        if (
            report["claim_blocked"] is not False
            or report["partial"] is not False
            or report["refusals"]
            or report["is_stale"] is not False
            or report["registry_stale"] is not False
            or report["doctor_read_only_verified"] is not True
            or denom["fail_check_count"] > 0
            or denom["unknown_check_count"] > 0
            or denom["undeclared_warn_count"] > 0
            or denom["declared_warn_normal_count"] == 0
            or denom["mutating_check_count"] > 0
            or denom["catch_without_check_count"] > 0
            or denom["unknown_catch_status_count"] > 0
            or denom["unmatched_symptom_count"] > 0
            or denom["unsealed_record_count"] > 0
            or denom["duplicate_check_count"] > 0
            or denom["duplicate_catch_count"] > 0
        ):
            raise KnownCatchDoctorFailure("rederivation_mismatch", "doctor_warn_normal_noted invariants violated")
    elif report["claim_blocked"] is not True or report["partial"] is not True:
        raise KnownCatchDoctorFailure("rederivation_mismatch", f"verdict {verdict!r} must set claim_blocked=true and partial=true")


def verify_known_catch_doctor(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    node_id: str | None = None,
    catches: Sequence[Mapping[str, Any]] | None = None,
    checks: Sequence[Mapping[str, Any]] | None = None,
    observed_symptoms: Sequence[str] | None = None,
    bundle: Mapping[str, Any] | None = None,
    share_consent: Mapping[str, Any] | None = None,
    share_requested: bool = False,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source cross-checks, replay bindings, and source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = catches is not None or checks is not None or bundle is not None or share_consent is not None
    if not source_supplied:
        for field, expected in (
            ("run_id", run_id),
            ("surface", surface),
            ("node_id", node_id),
            ("as_of_utc", as_of_utc),
        ):
            if expected is not None and report[field] != expected:
                raise KnownCatchDoctorFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_known_catch_doctor(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        node_id=node_id if node_id is not None else "node-a1",
        catches=catches,
        checks=checks,
        observed_symptoms=observed_symptoms,
        bundle=bundle,
        share_consent=share_consent,
        share_requested=share_requested,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise KnownCatchDoctorFailure(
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
            raise KnownCatchDoctorFailure("type_error", "verify_source must be a mapping")
        verify_known_catch_doctor(report, **verify_source)
        return "source_rederived"
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_known_catch_doctor_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"known_catch_doctor:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "kcd_run_id", str(report["run_id"]))
    _add(subj, "kcd_surface", str(report["surface"]))
    _add(subj, "kcd_verdict", str(report["verdict"]))
    _add(subj, "kcd_status_freshness", str(report["status_freshness"]))
    _add(subj, "kcd_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "kcd_partial", str(bool(report["partial"])).lower())
    _add(subj, "kcd_registry_stale", str(bool(report["registry_stale"])).lower())
    _add(subj, "kcd_doctor_read_only_verified", str(bool(report["doctor_read_only_verified"])).lower())
    _add(subj, "kcd_bundle_redaction_verified", str(bool(report["bundle_redaction_verified"])).lower())
    _add(subj, "kcd_share_allowed", str(bool(report["share_allowed"])).lower())
    _add(subj, "kcd_local_copy_retained", str(bool(report["local_copy_retained"])).lower())
    _add(subj, "kcd_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"kcd_{k}", str(d[k]))
    for ca in report["check_audits"]:
        csubj = f"{subj}:check:{ca['check_id']}"
        _add(csubj, "kcd_check_result", str(ca["result"]))
        _add(csubj, "kcd_warn_normal_accepted", str(bool(ca["warn_normal_accepted"])).lower())
        _add(csubj, "kcd_absence_claimable", "false")
    for ct in report["catch_audits"]:
        ksubj = f"{subj}:catch:{ct['catch_id']}"
        _add(ksubj, "kcd_catch_status", str(ct["status"]))
        _add(ksubj, "kcd_evidence_basis", str(ct["evidence_basis"]))
        _add(ksubj, "kcd_hardware_tested", str(bool(ct["hardware_tested"])).lower())
        _add(ksubj, "kcd_absence_claimable", "false")
    for sl in report["symptom_lookups"]:
        ssubj = f"{subj}:symptom:{sl['symptom_key']}"
        _add(ssubj, "kcd_match_status", str(sl["match_status"]))
        _add(ssubj, "kcd_safe_to_ignore", "false")
        _add(ssubj, "kcd_absence_claimable", "false")
    for r in report["refusals"]:
        _add(subj, "kcd_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "kcd_contradiction", str(c))
    for cv in report["caveats"]:
        _add(subj, "kcd_caveat", str(cv))
    _add(subj, "kcd_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "kcd_export_verification", export_verification)
    _add(subj, "kcd_absence_claimable", "false")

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
        "registry_stale": report["registry_stale"],
        "doctor_read_only_verified": report["doctor_read_only_verified"],
        "denominator": dict(report["denominator"]),
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "caveats": list(report["caveats"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_steering_inbox(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="steering_inbox", verify_source=verify_source)
    proj["needs_human"] = report["verdict"] in ("blocked_doctor_failure", "unknown_incomplete") or report["registry_stale"]
    proj["unmatched_symptoms"] = [sl["symptom_key"] for sl in report["symptom_lookups"] if sl["match_status"] == "unknown_no_known_catch"]
    proj["open_catch_ids"] = [ct["catch_id"] for ct in report["catch_audits"] if ct["status"] == "open"]
    proj["share_requested"] = report["share_requested"]
    proj["share_allowed"] = report["share_allowed"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["doctor_read_only_verified"] = report["doctor_read_only_verified"]
    proj["mutating_check_count"] = report["denominator"]["mutating_check_count"]
    proj["catch_without_check_count"] = report["denominator"]["catch_without_check_count"]
    return proj


def project_to_confinement(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="confinement", verify_source=verify_source)
    proj["bundle_present"] = report["bundle_present"]
    proj["bundle_redaction_verified"] = report["bundle_redaction_verified"]
    proj["bundle_enumerated_fields"] = list(report["bundle_enumerated_fields"])
    proj["bundle_redacted_field_count"] = report["bundle_redacted_field_count"]
    proj["share_allowed"] = report["share_allowed"]
    proj["local_copy_retained"] = report["local_copy_retained"]
    proj["local_copy_ref"] = report["local_copy_ref"]
    return proj
