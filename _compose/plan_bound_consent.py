"""Pure-stdlib plan-bound consent core for irreversible and account-touching actions (t3os #1).

Original stdlib implementation inspired by the *concept* of plan-bound consent
(``t3os-mining-2026-12-27.md`` #1 — no code copied, no external toolchain or
dependency adopted):
- A plan is inert, sealed JSON data (``pbpn:``) over ordered actions classified
  as ``reversible`` / ``irreversible`` / ``account_touching`` / ``unknown``,
  bound target identities (generic label + kind/transport/size/model/
  serial_digest shape -> ``pbid:`` digest), a copied-items table (what + source
  label, never secret values), expiry, and declared scope. Plans are parsed,
  never executed.
- A consent record (``pbcn:``) binds ``plan_digest`` +
  ``target_identity_digests`` + ``action_ids_covered`` +
  ``action_classes_covered`` + ``approver_label`` + timestamps. Execution
  checks refuse on target mismatch (including same label with changed identity
  digest), plan edit after consent, expired consent/plan, unnamed action,
  action class escalated after consent, unknown action class, standing/blanket
  consent for irreversible/account-touching classes, self-approval, multiple
  internal disk targets for destructive plans, USB/removable destructive
  targets, and secret value shapes — each refusal named, never silent proceed.
- Empty plan / all-reversible plan reads ``no_consent_needed`` ONLY when shape
  proves it (valid, sealed, non-expired, no unknown class, no secret values,
  no scope contradiction). Unknown action class is strictly ``unknown``, never
  reversible-by-default.
- Secret values never enter plan, consent, evaluation report, receipt, or KG
  triples: value-shaped keys and secret-shaped strings in copied-items or
  metadata are held/redacted by shape (``[REDACTED_BY_SHAPE]``) and block
  approval/execution. Favourable labels (``approved``/``safe``/``clean``/
  ``verified``/``full``/``latest``/``optimal``) are overridden by shape with
  contradictions named.
- Shared token-normalized scope checks (``_compose.scope_tokens``) contradict
  subset-as-whole claims (including concatenated forms like ``fleetwhole`` and
  ``datasetwhole`` without false-positiving on ``totality``/``subtotal``).
- Policy floors block unknown keys at every level; ``null`` policy resolves to
  bounded ``DEFAULT_POLICY`` (never weaker); strict types reject string-bools,
  bool-as-int, NaN/Infinity, negative/zero/huge ints (``10**400``), and wrong
  timestamp/id types.
- Unkeyed SHA-256 seals (``pbpl:``/``pbid:``/``pbpn:``/``pbcn:``/``pbex:``)
  are tamper-evident checksums against accidental edits and inconsistent
  re-seals, not keyed cryptographic signatures. Source re-derivation rejects
  even fully consistent re-seals when source records are supplied.
- ``absence_claimable`` is strictly ``False`` on every verdict, record,
  projection, and KG triple.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re
from typing import Any

from .scope_tokens import is_fleet_whole_scope
from .record_binding_guard import guard_favourable_verdict as _rbg_guard_favourable

POLICY_SCHEMA = "plan_bound_consent.policy/1"
TARGET_SCHEMA = "plan_bound_consent.target/1"
ACTION_SCHEMA = "plan_bound_consent.action/1"
COPIED_ITEM_SCHEMA = "plan_bound_consent.copied_item/1"
PLAN_SCHEMA = "plan_bound_consent.plan/1"
CONSENT_SCHEMA = "plan_bound_consent.consent/1"
EVALUATION_SCHEMA = "plan_bound_consent.evaluation/1"
KG_TRIPLES_SCHEMA = "plan_bound_consent.kg_triples/1"

POLICY_SEAL_PREFIX = "pbpl:"
TARGET_DIGEST_PREFIX = "pbid:"
PLAN_DIGEST_PREFIX = "pbpn:"
CONSENT_SEAL_PREFIX = "pbcn:"
EVAL_SEAL_PREFIX = "pbex:"

WIRED_SURFACES: tuple[str, ...] = (
    "approval_store",
    "preflight_plan",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_disk_partitioner",
    "live_credential_keychain",
    "live_cloud_iam_mutator",
    "live_os_installer",
)

REVERSIBLE_CLASS = "reversible"
ACCOUNT_TOUCHING_CLASS = "account_touching"
IRREVERSIBLE_CLASS = "irreversible"
UNKNOWN_CLASS = "unknown"

KNOWN_ACTION_CLASSES: frozenset[str] = frozenset(
    {REVERSIBLE_CLASS, ACCOUNT_TOUCHING_CLASS, IRREVERSIBLE_CLASS}
)
CONSENT_REQUIRED_CLASSES: frozenset[str] = frozenset({ACCOUNT_TOUCHING_CLASS, IRREVERSIBLE_CLASS})
ACTION_CLASS_RANK: dict[str, int] = {
    REVERSIBLE_CLASS: 0,
    ACCOUNT_TOUCHING_CLASS: 1,
    IRREVERSIBLE_CLASS: 2,
    UNKNOWN_CLASS: 3,
}

TARGET_KINDS: frozenset[str] = frozenset(
    {"disk", "account", "repository", "database", "bucket", "service", "unknown"}
)
TARGET_TRANSPORTS: frozenset[str] = frozenset(
    {"internal", "network", "usb", "removable", "external", "thunderbolt", "virtual", "unknown"}
)
REMOVABLE_TRANSPORTS: frozenset[str] = frozenset({"usb", "removable"})
EXTERNAL_TRANSPORTS: frozenset[str] = frozenset({"external", "thunderbolt"})

_OP_SPLIT_RX = re.compile(r"[\s_\-.:/]+")
_CAMEL_BOUNDARY_RX = re.compile(r"([a-z0-9])([A-Z])")
_OP_NON_ALNUM_RX = re.compile(r"[^a-z0-9]")
_DESTRUCTIVE_OP_TOKENS: frozenset[str] = frozenset(
    {
        "wipe",
        "format",
        "erase",
        "delete",
        "destroy",
        "purge",
        "shred",
        "repartition",
        "partition",
        "mkfs",
        "dd",
        "fdisk",
        "parted",
        "gdisk",
        "diskpart",
        "drop",
        "truncate",
        "rm",
        "rmdir",
        "unlink",
        "overwrite",
        "zero",
        "nuke",
        "flash",
        "clobber",
        "install",
        "reinstall",
        "reimage",
        "factory",
        "provision",
        "reprovision",
        "bootstrap",
        "deploy",
        "redeploy",
    }
)
_ACCOUNT_OP_TOKENS: frozenset[str] = frozenset(
    {
        "login",
        "logout",
        "password",
        "passwd",
        "credential",
        "credentials",
        "token",
        "tokens",
        "apikey",
        "ssh",
        "oauth",
        "iam",
        "sudo",
        "chmod",
        "chown",
        "grant",
        "revoke",
        "rotate",
        "keychain",
        "keyring",
    }
)
_OP_SEG_VOCAB: frozenset[str] = (
    _DESTRUCTIVE_OP_TOKENS
    | _ACCOUNT_OP_TOKENS
    | frozenset(
        {
            "account",
            "accounts",
            "all",
            "auth",
            "backup",
            "bios",
            "boot",
            "cache",
            "card",
            "check",
            "clean",
            "config",
            "cred",
            "creds",
            "data",
            "database",
            "db",
            "device",
            "dir",
            "disk",
            "drive",
            "dry",
            "email",
            "env",
            "factory",
            "fast",
            "file",
            "files",
            "filesystem",
            "firmware",
            "force",
            "fs",
            "full",
            "get",
            "hard",
            "home",
            "image",
            "info",
            "inspect",
            "key",
            "keys",
            "list",
            "log",
            "logs",
            "mail",
            "meta",
            "metadata",
            "now",
            "off",
            "os",
            "out",
            "part",
            "plan",
            "profile",
            "read",
            "repo",
            "reset",
            "root",
            "run",
            "secret",
            "secrets",
            "sector",
            "session",
            "show",
            "slot",
            "state",
            "status",
            "store",
            "system",
            "table",
            "target",
            "uefi",
            "upgrade",
            "user",
            "vault",
            "view",
            "volume",
            "write",
        }
    )
)
_MAX_OP_SEG_LEN = 64
_MAX_OP_SEG_WORD_LEN = max(len(w) for w in _OP_SEG_VOCAB)
_DESTRUCTIVE_DESC_RX = re.compile(
    r"(?i)\b(?:wipe|format|erase|delete|destroy|purge|shred|repartition|partition|irreversibl\w*|mkfs|drop\s+(?:table|database)|truncate|overwrite|zero\s+out|factory\s*reset|nuke|clobber|reinstall|reimage|install\s+(?:os|image|system|bootloader|firmware|disk)|upgrade\s+os|provision|bootstrap|deploy)\b"
)

CONSENT_SCOPES: frozenset[str] = frozenset({"single_plan", "standing_blanket"})

VERDICTS: frozenset[str] = frozenset(
    {
        "no_consent_needed",
        "approved_bound",
        "blocked_refused",
        "unknown_incomplete",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "approved",
        "safe",
        "clean",
        "verified",
        "full",
        "latest",
        "complete",
        "valid",
        "ok",
        "optimal",
        "trusted",
        "authorized",
        "go",
    }
)

REDACTED_PLACEHOLDER = "[REDACTED_BY_SHAPE]"

SECRET_VALUE_KEYS: frozenset[str] = frozenset(
    {
        "value",
        "secret",
        "secretvalue",
        "secret_value",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "password",
        "passwd",
        "passphrase",
        "private_key",
        "privatekey",
        "api_key",
        "apikey",
        "access_key",
        "secret_key",
        "credential",
        "credential_value",
        "plaintext",
        "raw_value",
        "raw_secret",
        "bearer",
        "client_secret",
        "ssh_key",
    }
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("ssh_public_key_blob", re.compile(r"\bssh-(?:rsa|ed25519|ecdsa)\s+[A-Za-z0-9+/=]{20,}")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b")),
    ("openai_like_key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    (
        "kv_secret_assignment",
        re.compile(r"(?i)\b(?:password|passwd|secret|token|api[_-]?key|bearer|private[_-]?key)\s*[:=]\s*\S{6,}"),
    ),
)

_DIGEST_PREFIX_EXEMPT_RX = re.compile(r"^(?:pbpl|pbid|pbpn|pbcn|pbex|sha256):[0-9a-f]{64}$")
_HEX64_RX = re.compile(r"^(?:sha256:)?[0-9a-f]{64}$")
_HIGH_ENTROPY_BLOB_RX = re.compile(r"\b[A-Za-z0-9+/=_-]{36,}\b")

PLAN_BOUND_CONSENT_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (pbpl:/pbid:/pbpn:/pbcn:/pbex:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Recorded plans, target identities, approver labels, timestamps, and copied-item source labels are provenance claims, not live OS/keychain/hardware attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, projection, and KG triple; unknown action classes stay unknown (never reversible-by-default), and missing/empty/null inputs read unknown_incomplete unless shape proves an empty sealed reversible plan.",
    "Pure-stdlib offline plan parsing and consent verification only (plans are parsed, never executed); live_disk_partitioner, live_credential_keychain, live_cloud_iam_mutator, and live_os_installer are de-scoped pending a separate OS/bounds decision.",
    "Standing/blanket consent for irreversible or account_touching action classes is unconditionally refused; every changed target identity digest (even with identical label) requires a new plan and new consent.",
    "Secret values are detected and redacted by shape ([REDACTED_BY_SHAPE]) rather than persisted in plans, consents, reports, receipts, or KG triples; substring/shape heuristics are conservative and not a substitute for dedicated vault isolation.",
    "max_consent_ttl_seconds is bounded to [60, 604800] (1 minute to 7 days); null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_SAFE_LABEL_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/# -]{0,127}$")
_POLICY_SEAL_RX = re.compile(r"^pbpl:[0-9a-f]{64}$")
_TARGET_DIGEST_RX = re.compile(r"^pbid:[0-9a-f]{64}$")
_PLAN_DIGEST_RX = re.compile(r"^pbpn:[0-9a-f]{64}$")
_CONSENT_SEAL_RX = re.compile(r"^pbcn:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^pbex:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_TTL_FLOOR = 60
MAX_TTL_CEILING = 604_800
MAX_ACTIONS_CEILING = 1_000
MAX_TARGETS_CEILING = 256
MAX_COPIED_ITEMS_CEILING = 512
MAX_SIZE_BYTES = 10**18

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_blanket_irreversible",
    "allow_target_mismatch",
    "allow_unnamed_action",
    "allow_expired_consent",
    "allow_unknown_as_reversible",
    "allow_self_approval",
    "allow_multiple_internal_disks",
    "allow_usb_destructive_target",
    "allow_secret_values",
    "allow_subset_as_whole",
    "skip_plan_seal",
    "skip_consent_seal",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_blanket_irreversible": False,
    "allow_target_mismatch": False,
    "allow_unnamed_action": False,
    "allow_expired_consent": False,
    "allow_unknown_as_reversible": False,
    "allow_self_approval": False,
    "allow_multiple_internal_disks": False,
    "allow_usb_destructive_target": False,
    "allow_secret_values": False,
    "allow_subset_as_whole": False,
    "skip_plan_seal": False,
    "skip_consent_seal": False,
    "trust_label": False,
    "max_actions": 256,
    "max_targets": 64,
    "max_copied_items": 128,
    "max_consent_ttl_seconds": 86_400,
    "max_record_age_seconds": 604_800,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_TARGET_KEYS: frozenset[str] = frozenset(
    {"schema", "label", "kind", "transport", "size_bytes", "model", "serial_digest", "identity_digest"}
)
ALLOWED_TARGET_INPUT_KEYS: frozenset[str] = REQUIRED_TARGET_KEYS

REQUIRED_ACTION_KEYS: frozenset[str] = frozenset(
    {"schema", "action_id", "order", "operation", "action_class", "target_label", "target_identity_digest", "description"}
)
ALLOWED_ACTION_INPUT_KEYS: frozenset[str] = REQUIRED_ACTION_KEYS | frozenset({"reversible_rollback_ref"})

REQUIRED_COPIED_ITEM_KEYS: frozenset[str] = frozenset({"schema", "item_id", "what", "source"})
ALLOWED_COPIED_ITEM_INPUT_KEYS: frozenset[str] = REQUIRED_COPIED_ITEM_KEYS

REQUIRED_PLAN_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "plan_id",
        "requester_label",
        "created_at_utc",
        "expires_at_utc",
        "targets",
        "actions",
        "copied_items",
        "plan_digest",
    }
)
ALLOWED_PLAN_INPUT_KEYS: frozenset[str] = REQUIRED_PLAN_KEYS | frozenset({"declared_label", "declared_scope"})

REQUIRED_CONSENT_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "consent_id",
        "consent_scope",
        "plan_id",
        "plan_digest",
        "target_identity_digests",
        "action_ids_covered",
        "action_classes_covered",
        "approver_label",
        "approved_at_utc",
        "expires_at_utc",
        "consent_seal",
    }
)
ALLOWED_CONSENT_INPUT_KEYS: frozenset[str] = REQUIRED_CONSENT_KEYS | frozenset({"declared_label", "declared_scope"})

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "total_plan_action_count",
        "distinct_plan_action_count",
        "duplicate_plan_action_count",
        "reversible_action_count",
        "account_touching_action_count",
        "irreversible_action_count",
        "unknown_class_action_count",
        "requested_action_count",
        "distinct_requested_action_count",
        "duplicate_requested_action_count",
        "dropped_action_count",
        "target_count",
        "copied_item_count",
        "redacted_secret_field_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "fleet_id",
        "as_of_utc",
        "plan_id",
        "plan_digest",
        "plan_sealed",
        "consent_id",
        "consent_seal",
        "consent_sealed",
        "consent_scope",
        "requester_label",
        "approver_label",
        "target_identity_digests",
        "plan_expires_at_utc",
        "consent_expires_at_utc",
        "policy",
        "policy_hash",
        "verdict",
        "proceed_allowed",
        "consent_required",
        "claim_blocked",
        "secret_value_detected",
        "redacted_fields",
        "refusals",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "denominator",
        "action_audits",
        "copied_items_sanitized",
        "plan_parsed_never_executed",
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

REQUIRED_ACTION_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "action_id",
        "operation",
        "plan_class",
        "requested_class",
        "target_label",
        "plan_target_digest",
        "requested_target_digest",
        "status",
        "refusals",
    }
)


class PlanBoundConsentFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, secret, duplicate, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise PlanBoundConsentFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise PlanBoundConsentFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise PlanBoundConsentFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise PlanBoundConsentFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise PlanBoundConsentFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise PlanBoundConsentFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except PlanBoundConsentFailure:
        raise
    except Exception as exc:
        raise PlanBoundConsentFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise PlanBoundConsentFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise PlanBoundConsentFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise PlanBoundConsentFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise PlanBoundConsentFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise PlanBoundConsentFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_text_req(val: Any, field: str, *, max_len: int = 128) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise PlanBoundConsentFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise PlanBoundConsentFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 128) -> str | None:
    if val is None:
        return None
    return _check_text_req(val, field, max_len=max_len)


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise PlanBoundConsentFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise PlanBoundConsentFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def detect_secret_shape(val: str) -> str | None:
    """Return a secret shape label if *val* looks like a raw secret/credential value, else None."""
    if not isinstance(val, str):
        return None
    stripped = val.strip()
    if not stripped or _DIGEST_PREFIX_EXEMPT_RX.match(stripped) or _HEX64_RX.match(stripped):
        return None
    for shape_name, rx in _SECRET_PATTERNS:
        if rx.search(stripped):
            return shape_name
    for m in _HIGH_ENTROPY_BLOB_RX.finditer(stripped):
        blob = m.group(0)
        has_lower = any(c.islower() for c in blob)
        has_upper = any(c.isupper() for c in blob)
        has_digit = any(c.isdigit() for c in blob)
        if (has_lower and has_upper and has_digit) or (len(blob) >= 48 and sum((has_lower, has_upper, has_digit)) >= 2):
            return "high_entropy_secret_blob"
    return None


def _is_secret_key(key: str) -> bool:
    norm = re.sub(r"[^a-z0-9_]", "", key.lower())
    compact = norm.replace("_", "")
    return norm in SECRET_VALUE_KEYS or compact in SECRET_VALUE_KEYS


def _segment_op_token(tok: str) -> tuple[str, ...] | None:
    n = len(tok)
    if n < 4 or n > _MAX_OP_SEG_LEN or tok in _OP_SEG_VOCAB:
        return None
    dp: list[tuple[str, ...] | None] = [None] * (n + 1)
    dp[0] = ()
    for i in range(n):
        if dp[i] is None:
            continue
        hi = min(n, i + _MAX_OP_SEG_WORD_LEN)
        for j in range(i + 2, hi + 1):
            word = tok[i:j]
            if word in _OP_SEG_VOCAB and dp[j] is None:
                dp[j] = dp[i] + (word,)  # type: ignore[operator]
    res = dp[n]
    if res is not None and len(res) >= 2:
        return res
    return None


def _expanded_op_tokens(operation: str) -> set[str]:
    spaced = _CAMEL_BOUNDARY_RX.sub(r"\1_\2", operation.strip())
    tokens: set[str] = set()
    for chunk in _OP_SPLIT_RX.split(spaced.lower()):
        cleaned = _OP_NON_ALNUM_RX.sub("", chunk)
        if not cleaned:
            continue
        parts = _segment_op_token(cleaned)
        if parts is not None:
            tokens.update(parts)
        else:
            tokens.add(cleaned)
    return tokens


def classify_effective_action_class(declared_class: str, operation: str, description: str) -> tuple[str, str | None]:
    """Infer destructive/account-touching class from operation and description shape.

    Never downgrades a declared class; elevates when operation/description shape
    (including separator, case, camelCase, and concatenated compound variants)
    is strictly higher risk than the caller-declared class.
    """
    op_tokens = _expanded_op_tokens(operation)
    inferred: str | None = None
    if (
        (op_tokens & _DESTRUCTIVE_OP_TOKENS)
        or ({"upgrade", "os"} <= op_tokens)
        or ({"hard", "reset"} <= op_tokens)
        or _DESTRUCTIVE_DESC_RX.search(description)
    ):
        inferred = IRREVERSIBLE_CLASS
    elif op_tokens & _ACCOUNT_OP_TOKENS:
        inferred = ACCOUNT_TOUCHING_CLASS
    if declared_class == UNKNOWN_CLASS:
        return UNKNOWN_CLASS, inferred
    if inferred is not None and ACTION_CLASS_RANK[inferred] > ACTION_CLASS_RANK[declared_class]:
        return inferred, inferred
    return declared_class, inferred


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_target_identity_digest(target: Mapping[str, Any]) -> str:
    body = {
        "kind": target["kind"],
        "transport": target["transport"],
        "size_bytes": target["size_bytes"],
        "model": target["model"],
        "serial_digest": target["serial_digest"],
    }
    return f"{TARGET_DIGEST_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_plan_digest(plan: Mapping[str, Any]) -> str:
    body = {k: v for k, v in plan.items() if k != "plan_digest"}
    return f"{PLAN_DIGEST_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_consent_seal(consent: Mapping[str, Any]) -> str:
    body = {k: v for k, v in consent.items() if k != "consent_seal"}
    return f"{CONSENT_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves to bounded DEFAULT_POLICY (never weaker)."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise PlanBoundConsentFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise PlanBoundConsentFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise PlanBoundConsentFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise PlanBoundConsentFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise PlanBoundConsentFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k == "max_actions":
            if v is None:
                raise PlanBoundConsentFailure("null_policy_field", "policy.max_actions cannot be null")
            out[k] = _require_strict_int(v, "policy.max_actions", lo=1, hi=MAX_ACTIONS_CEILING)
        elif k == "max_targets":
            if v is None:
                raise PlanBoundConsentFailure("null_policy_field", "policy.max_targets cannot be null")
            out[k] = _require_strict_int(v, "policy.max_targets", lo=1, hi=MAX_TARGETS_CEILING)
        elif k == "max_copied_items":
            if v is None:
                raise PlanBoundConsentFailure("null_policy_field", "policy.max_copied_items cannot be null")
            out[k] = _require_strict_int(v, "policy.max_copied_items", lo=1, hi=MAX_COPIED_ITEMS_CEILING)
        elif k == "max_consent_ttl_seconds":
            if v is None:
                raise PlanBoundConsentFailure("null_policy_field", "policy.max_consent_ttl_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_consent_ttl_seconds", lo=MAX_TTL_FLOOR, hi=MAX_TTL_CEILING)
        elif k == "max_record_age_seconds":
            if v is None:
                raise PlanBoundConsentFailure("null_policy_field", "policy.max_record_age_seconds cannot be null")
            out[k] = _require_strict_int(v, "policy.max_record_age_seconds", lo=MAX_TTL_FLOOR, hi=MAX_TTL_CEILING)
    return out


def build_target_identity(
    *,
    label: str,
    kind: str,
    transport: str = "internal",
    size_bytes: int | None = None,
    model: str | None = None,
    serial_digest: str | None = None,
) -> dict[str, Any]:
    """Build a target identity bound by digest over its physical/logical shape (never label alone)."""
    lbl = _check_text_req(label, "target.label", max_len=128)
    k = _check_text_req(kind, "target.kind", max_len=32).lower()
    if k not in TARGET_KINDS:
        k = "unknown"
    tr = _check_text_req(transport, "target.transport", max_len=32).lower()
    if tr not in TARGET_TRANSPORTS:
        tr = "unknown"
    sz = _require_strict_int(size_bytes, "target.size_bytes", lo=0, hi=MAX_SIZE_BYTES) if size_bytes is not None else None
    mdl = _check_text_opt(model, "target.model", max_len=128)
    sd: str | None = None
    if serial_digest is not None:
        if not isinstance(serial_digest, str) or not _HEX64_RX.match(serial_digest):
            raise PlanBoundConsentFailure(
                "invalid_serial_digest", "target.serial_digest must be 64-hex SHA-256 (optional 'sha256:' prefix)"
            )
        sd = serial_digest if serial_digest.startswith("sha256:") else f"sha256:{serial_digest}"
    target: dict[str, Any] = {
        "schema": TARGET_SCHEMA,
        "label": lbl,
        "kind": k,
        "transport": tr,
        "size_bytes": sz,
        "model": mdl,
        "serial_digest": sd,
    }
    target["identity_digest"] = compute_target_identity_digest(target)
    return target


def build_copied_item(*, item_id: str, what: str, source: str) -> dict[str, Any]:
    """Build a copied-item record (what + source label only; secret value shapes refused)."""
    iid = _check_clean_id(item_id, "copied_item.item_id")
    w = _check_text_req(what, "copied_item.what", max_len=128)
    src = _check_text_req(source, "copied_item.source", max_len=128)
    for field_name, val in (("what", w), ("source", src)):
        shape = detect_secret_shape(val)
        if shape is not None:
            raise PlanBoundConsentFailure(
                "secret_value_forbidden",
                f"copied_item.{field_name} matches secret value shape {shape!r}; supply source label only",
            )
    return {"schema": COPIED_ITEM_SCHEMA, "item_id": iid, "what": w, "source": src}


def build_action(
    *,
    action_id: str,
    order: int,
    operation: str,
    action_class: str,
    target: Mapping[str, Any],
    description: str,
    reversible_rollback_ref: str | None = None,
) -> dict[str, Any]:
    """Build an ordered plan action bound to a target identity digest.

    Unknown action classes normalize strictly to ``"unknown"`` (never reversible-by-default).
    """
    aid = _check_clean_id(action_id, "action.action_id")
    ord_i = _require_strict_int(order, "action.order", lo=0, hi=MAX_ACTIONS_CEILING)
    op = _check_clean_id(operation, "action.operation")
    cls_raw = _check_text_req(action_class, "action.action_class", max_len=64).lower()
    cls = cls_raw if cls_raw in KNOWN_ACTION_CLASSES else UNKNOWN_CLASS
    if not isinstance(target, Mapping) or "label" not in target or "identity_digest" not in target:
        raise PlanBoundConsentFailure("type_error", "action.target must be a built target identity mapping")
    t_lbl = _check_text_req(target["label"], "action.target.label", max_len=128)
    t_dig = target["identity_digest"]
    if not isinstance(t_dig, str) or not _TARGET_DIGEST_RX.match(t_dig):
        raise PlanBoundConsentFailure("invalid_target_digest", "action.target.identity_digest malformed")
    desc = _check_text_req(description, "action.description", max_len=256)
    shape = detect_secret_shape(desc)
    if shape is not None:
        raise PlanBoundConsentFailure("secret_value_forbidden", f"action.description matches secret shape {shape!r}")
    out: dict[str, Any] = {
        "schema": ACTION_SCHEMA,
        "action_id": aid,
        "order": ord_i,
        "operation": op,
        "action_class": cls,
        "target_label": t_lbl,
        "target_identity_digest": t_dig,
        "description": desc,
    }
    if reversible_rollback_ref is not None:
        out["reversible_rollback_ref"] = _check_clean_id(reversible_rollback_ref, "action.reversible_rollback_ref")
    return out


def build_plan(
    *,
    plan_id: str,
    requester_label: str,
    created_at_utc: str,
    expires_at_utc: str,
    targets: Sequence[Mapping[str, Any]],
    actions: Sequence[Mapping[str, Any]],
    copied_items: Sequence[Mapping[str, Any]] = (),
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Build and seal an inert plan over ordered actions, bound targets, and copied-item source labels."""
    created_dt = parse_iso_utc(created_at_utc, "plan.created_at_utc")
    expires_dt = parse_iso_utc(expires_at_utc, "plan.expires_at_utc")
    if expires_dt < created_dt:
        raise PlanBoundConsentFailure("invalid_expiry", "plan.expires_at_utc cannot precede created_at_utc")
    plan: dict[str, Any] = {
        "schema": PLAN_SCHEMA,
        "plan_id": _check_clean_id(plan_id, "plan.plan_id"),
        "requester_label": _check_clean_id(requester_label, "plan.requester_label"),
        "created_at_utc": created_at_utc,
        "expires_at_utc": expires_at_utc,
        "targets": [dict(t) for t in targets],
        "actions": [dict(a) for a in actions],
        "copied_items": [dict(ci) for ci in copied_items],
    }
    if declared_label is not None:
        plan["declared_label"] = _check_text_req(declared_label, "plan.declared_label", max_len=128)
    if declared_scope is not None:
        plan["declared_scope"] = _check_text_req(declared_scope, "plan.declared_scope", max_len=128)
    plan["plan_digest"] = compute_plan_digest(plan)
    return plan


def build_consent(
    *,
    consent_id: str,
    plan: Mapping[str, Any],
    approver_label: str,
    approved_at_utc: str,
    expires_at_utc: str,
    consent_scope: str = "single_plan",
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Build and seal a consent record strictly bound to a plan digest, target digests, and action IDs."""
    if not isinstance(plan, Mapping) or "plan_digest" not in plan:
        raise PlanBoundConsentFailure("type_error", "consent requires a sealed plan mapping")
    pd = plan["plan_digest"]
    if not isinstance(pd, str) or not _PLAN_DIGEST_RX.match(pd):
        raise PlanBoundConsentFailure("invalid_plan_digest", "plan.plan_digest missing or malformed")
    if compute_plan_digest(plan) != pd:
        raise PlanBoundConsentFailure("forged_plan_digest", "plan.plan_digest mismatch against canonical plan body")
    app_dt = parse_iso_utc(approved_at_utc, "consent.approved_at_utc")
    exp_dt = parse_iso_utc(expires_at_utc, "consent.expires_at_utc")
    if exp_dt < app_dt:
        raise PlanBoundConsentFailure("invalid_expiry", "consent.expires_at_utc cannot precede approved_at_utc")
    cs = _check_text_req(consent_scope, "consent.consent_scope", max_len=64).lower()
    if cs not in CONSENT_SCOPES:
        raise PlanBoundConsentFailure("invalid_consent_scope", f"Invalid consent_scope: {consent_scope!r}")

    t_digs = sorted({str(t["identity_digest"]) for t in plan.get("targets", []) if isinstance(t, Mapping) and "identity_digest" in t})
    a_ids = sorted({str(a["action_id"]) for a in plan.get("actions", []) if isinstance(a, Mapping) and "action_id" in a})
    a_classes = sorted(
        {
            (str(a["action_class"]).lower() if str(a["action_class"]).lower() in KNOWN_ACTION_CLASSES else UNKNOWN_CLASS)
            for a in plan.get("actions", [])
            if isinstance(a, Mapping) and "action_class" in a
        }
    )
    consent: dict[str, Any] = {
        "schema": CONSENT_SCHEMA,
        "consent_id": _check_clean_id(consent_id, "consent.consent_id"),
        "consent_scope": cs,
        "plan_id": _check_clean_id(plan["plan_id"], "consent.plan_id"),
        "plan_digest": pd,
        "target_identity_digests": t_digs,
        "action_ids_covered": a_ids,
        "action_classes_covered": a_classes,
        "approver_label": _check_clean_id(approver_label, "consent.approver_label"),
        "approved_at_utc": approved_at_utc,
        "expires_at_utc": expires_at_utc,
    }
    if declared_label is not None:
        consent["declared_label"] = _check_text_req(declared_label, "consent.declared_label", max_len=128)
    if declared_scope is not None:
        consent["declared_scope"] = _check_text_req(declared_scope, "consent.declared_scope", max_len=128)
    consent["consent_seal"] = compute_consent_seal(consent)
    return consent


def _normalize_target(raw: Mapping[str, Any], idx: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise PlanBoundConsentFailure("type_error", f"plan.targets[{idx}] must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_TARGET_INPUT_KEYS)
    if unknown:
        raise PlanBoundConsentFailure("unknown_key", f"Unknown key(s) in plan.targets[{idx}]: {unknown}")
    missing = sorted(REQUIRED_TARGET_KEYS - set(raw.keys()))
    if missing:
        raise PlanBoundConsentFailure("missing_field", f"plan.targets[{idx}] missing field(s): {missing}")
    if raw["schema"] != TARGET_SCHEMA:
        raise PlanBoundConsentFailure("invalid_schema", f"plan.targets[{idx}].schema must be {TARGET_SCHEMA!r}")
    lbl = _check_text_req(raw["label"], f"plan.targets[{idx}].label", max_len=128)
    k = _check_text_req(raw["kind"], f"plan.targets[{idx}].kind", max_len=32).lower()
    if k not in TARGET_KINDS:
        k = "unknown"
    tr = _check_text_req(raw["transport"], f"plan.targets[{idx}].transport", max_len=32).lower()
    if tr not in TARGET_TRANSPORTS:
        tr = "unknown"
    sz = (
        _require_strict_int(raw["size_bytes"], f"plan.targets[{idx}].size_bytes", lo=0, hi=MAX_SIZE_BYTES)
        if raw["size_bytes"] is not None
        else None
    )
    mdl = _check_text_opt(raw["model"], f"plan.targets[{idx}].model", max_len=128)
    sd = raw["serial_digest"]
    if sd is not None:
        if not isinstance(sd, str) or not _HEX64_RX.match(sd):
            raise PlanBoundConsentFailure("invalid_serial_digest", f"plan.targets[{idx}].serial_digest malformed")
        sd = sd if sd.startswith("sha256:") else f"sha256:{sd}"
    norm = {"label": lbl, "kind": k, "transport": tr, "size_bytes": sz, "model": mdl, "serial_digest": sd}
    exp_dig = compute_target_identity_digest(norm)
    dig = raw["identity_digest"]
    if not isinstance(dig, str) or not _TARGET_DIGEST_RX.match(dig):
        raise PlanBoundConsentFailure("invalid_target_digest", f"plan.targets[{idx}].identity_digest malformed")
    if dig != exp_dig:
        raise PlanBoundConsentFailure(
            "forged_target_digest", f"plan.targets[{idx}].identity_digest disagrees with target shape"
        )
    norm["identity_digest"] = dig
    return norm


def _sanitize_copied_items(
    raw_items: Sequence[Mapping[str, Any]],
    *,
    max_items: int,
    redacted_fields: list[str],
) -> list[dict[str, str]]:
    if isinstance(raw_items, (str, bytes)) or not isinstance(raw_items, Sequence):
        raise PlanBoundConsentFailure("type_error", "plan.copied_items must be a sequence")
    if len(raw_items) > max_items:
        raise PlanBoundConsentFailure("out_of_bounds", f"copied_items count {len(raw_items)} exceeds {max_items}")
    out: list[dict[str, str]] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, Mapping):
            raise PlanBoundConsentFailure("type_error", f"plan.copied_items[{idx}] must be a mapping")
        non_secret_unknown = sorted(k for k in (set(item.keys()) - ALLOWED_COPIED_ITEM_INPUT_KEYS) if not _is_secret_key(k))
        if non_secret_unknown:
            raise PlanBoundConsentFailure("unknown_key", f"Unknown key(s) in plan.copied_items[{idx}]: {non_secret_unknown}")
        missing = sorted(REQUIRED_COPIED_ITEM_KEYS - set(item.keys()))
        if missing:
            raise PlanBoundConsentFailure("missing_field", f"plan.copied_items[{idx}] missing field(s): {missing}")
        if item["schema"] != COPIED_ITEM_SCHEMA:
            raise PlanBoundConsentFailure("invalid_schema", f"plan.copied_items[{idx}].schema must be {COPIED_ITEM_SCHEMA!r}")
        iid = _check_clean_id(item["item_id"], f"plan.copied_items[{idx}].item_id")
        w = _check_text_req(item["what"], f"plan.copied_items[{idx}].what", max_len=128)
        src = _check_text_req(item["source"], f"plan.copied_items[{idx}].source", max_len=128)
        for k in sorted(item.keys()):
            if _is_secret_key(k):
                redacted_fields.append(f"plan.copied_items[{idx}].{k}")
        if detect_secret_shape(w) is not None:
            redacted_fields.append(f"plan.copied_items[{idx}].what")
            w = REDACTED_PLACEHOLDER
        if detect_secret_shape(src) is not None:
            redacted_fields.append(f"plan.copied_items[{idx}].source")
            src = REDACTED_PLACEHOLDER
        out.append({"item_id": iid, "what": w, "source": src})
    return out


def _normalize_action(raw: Mapping[str, Any], path: str, redacted_fields: list[str]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise PlanBoundConsentFailure("type_error", f"{path} must be a mapping")
    non_secret_unknown = sorted(k for k in (set(raw.keys()) - ALLOWED_ACTION_INPUT_KEYS) if not _is_secret_key(k))
    if non_secret_unknown:
        raise PlanBoundConsentFailure("unknown_key", f"Unknown key(s) in {path}: {non_secret_unknown}")
    missing = sorted(REQUIRED_ACTION_KEYS - set(raw.keys()))
    if missing:
        raise PlanBoundConsentFailure("missing_field", f"{path} missing field(s): {missing}")
    if raw["schema"] != ACTION_SCHEMA:
        raise PlanBoundConsentFailure("invalid_schema", f"{path}.schema must be {ACTION_SCHEMA!r}")
    aid = _check_clean_id(raw["action_id"], f"{path}.action_id")
    ord_i = _require_strict_int(raw["order"], f"{path}.order", lo=0, hi=MAX_ACTIONS_CEILING)
    op = _check_clean_id(raw["operation"], f"{path}.operation")
    cls_raw = _check_text_req(raw["action_class"], f"{path}.action_class", max_len=64).lower()
    cls = cls_raw if cls_raw in KNOWN_ACTION_CLASSES else UNKNOWN_CLASS
    t_lbl = _check_text_req(raw["target_label"], f"{path}.target_label", max_len=128)
    t_dig = raw["target_identity_digest"]
    if not isinstance(t_dig, str) or not _TARGET_DIGEST_RX.match(t_dig):
        raise PlanBoundConsentFailure("invalid_target_digest", f"{path}.target_identity_digest malformed")
    desc = _check_text_req(raw["description"], f"{path}.description", max_len=256)
    for k in sorted(raw.keys()):
        if _is_secret_key(k):
            redacted_fields.append(f"{path}.{k}")
    if detect_secret_shape(desc) is not None:
        redacted_fields.append(f"{path}.description")
        desc = REDACTED_PLACEHOLDER
    return {
        "action_id": aid,
        "order": ord_i,
        "operation": op,
        "action_class": cls,
        "target_label": t_lbl,
        "target_identity_digest": t_dig,
        "description": desc,
    }


def _action_payload_key(act: Mapping[str, Any]) -> tuple[Any, ...]:
    return (act["operation"], act["action_class"], act["target_label"], act["target_identity_digest"], act["description"])


def _normalize_plan(
    raw: Mapping[str, Any],
    policy: Mapping[str, Any],
    redacted_fields: list[str],
) -> tuple[dict[str, Any], bool, list[dict[str, Any]], int]:
    """Validate and normalize plan; returns (plan_info, plan_sealed, distinct_actions, dup_count)."""
    if not isinstance(raw, Mapping):
        raise PlanBoundConsentFailure("type_error", "plan must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_PLAN_INPUT_KEYS)
    if unknown:
        raise PlanBoundConsentFailure("unknown_key", f"Unknown key(s) in plan: {unknown}")
    required_no_dig = REQUIRED_PLAN_KEYS - {"plan_digest"}
    missing = sorted(required_no_dig - set(raw.keys()))
    if missing:
        raise PlanBoundConsentFailure("missing_field", f"plan missing required field(s): {missing}")
    if raw["schema"] != PLAN_SCHEMA:
        raise PlanBoundConsentFailure("invalid_schema", f"plan.schema must be {PLAN_SCHEMA!r}")
    pid = _check_clean_id(raw["plan_id"], "plan.plan_id")
    req_lbl = _check_clean_id(raw["requester_label"], "plan.requester_label")
    created_dt = parse_iso_utc(raw["created_at_utc"], "plan.created_at_utc")
    expires_dt = parse_iso_utc(raw["expires_at_utc"], "plan.expires_at_utc")
    if expires_dt < created_dt:
        raise PlanBoundConsentFailure("invalid_expiry", "plan.expires_at_utc cannot precede created_at_utc")

    raw_targets = raw["targets"]
    if isinstance(raw_targets, (str, bytes)) or not isinstance(raw_targets, Sequence):
        raise PlanBoundConsentFailure("type_error", "plan.targets must be a sequence")
    if len(raw_targets) > policy["max_targets"]:
        raise PlanBoundConsentFailure("out_of_bounds", f"plan.targets exceeds {policy['max_targets']}")
    norm_targets = [_normalize_target(t, idx) for idx, t in enumerate(raw_targets)]

    raw_actions = raw["actions"]
    if isinstance(raw_actions, (str, bytes)) or not isinstance(raw_actions, Sequence):
        raise PlanBoundConsentFailure("type_error", "plan.actions must be a sequence")
    if len(raw_actions) > policy["max_actions"]:
        raise PlanBoundConsentFailure("out_of_bounds", f"plan.actions exceeds {policy['max_actions']}")
    norm_actions_all = [_normalize_action(a, f"plan.actions[{idx}]", redacted_fields) for idx, a in enumerate(raw_actions)]
    seen_acts: dict[str, dict[str, Any]] = {}
    dup_count = 0
    for act in sorted(norm_actions_all, key=lambda x: (x["order"], x["action_id"])):
        aid = act["action_id"]
        if aid in seen_acts:
            if _action_payload_key(seen_acts[aid]) != _action_payload_key(act):
                raise PlanBoundConsentFailure("duplicate_action_conflict", f"Duplicate plan action_id {aid!r} conflicts")
            dup_count += 1
        else:
            seen_acts[aid] = act
    distinct_actions = sorted(seen_acts.values(), key=lambda x: (x["order"], x["action_id"]))

    sanitized_copied = _sanitize_copied_items(
        raw["copied_items"], max_items=policy["max_copied_items"], redacted_fields=redacted_fields
    )
    decl_lbl = _check_text_opt(raw.get("declared_label"), "plan.declared_label", max_len=128)
    decl_scope = _check_text_opt(raw.get("declared_scope"), "plan.declared_scope", max_len=128)

    pd = raw.get("plan_digest")
    plan_sealed = False
    if pd is not None:
        if not isinstance(pd, str) or not _PLAN_DIGEST_RX.match(pd):
            raise PlanBoundConsentFailure("invalid_plan_digest", "plan.plan_digest malformed")
        if compute_plan_digest(raw) != pd:
            raise PlanBoundConsentFailure("forged_plan_digest", "plan.plan_digest mismatch against canonical plan body")
        plan_sealed = True

    return (
        {
            "plan_id": pid,
            "requester_label": req_lbl,
            "created_at_utc": raw["created_at_utc"],
            "expires_at_utc": raw["expires_at_utc"],
            "targets": norm_targets,
            "copied_items_sanitized": sanitized_copied,
            "declared_label": decl_lbl,
            "declared_scope": decl_scope,
            "plan_digest": pd,
            "total_action_count": len(norm_actions_all),
        },
        plan_sealed,
        distinct_actions,
        dup_count,
    )


def _normalize_consent(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise PlanBoundConsentFailure("type_error", "consent must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_CONSENT_INPUT_KEYS)
    if unknown:
        raise PlanBoundConsentFailure("unknown_key", f"Unknown key(s) in consent: {unknown}")
    required_no_seal = REQUIRED_CONSENT_KEYS - {"consent_seal"}
    missing = sorted(required_no_seal - set(raw.keys()))
    if missing:
        raise PlanBoundConsentFailure("missing_field", f"consent missing required field(s): {missing}")
    if raw["schema"] != CONSENT_SCHEMA:
        raise PlanBoundConsentFailure("invalid_schema", f"consent.schema must be {CONSENT_SCHEMA!r}")
    cid = _check_clean_id(raw["consent_id"], "consent.consent_id")
    cs = _check_text_req(raw["consent_scope"], "consent.consent_scope", max_len=64).lower()
    if cs not in CONSENT_SCOPES:
        raise PlanBoundConsentFailure("invalid_consent_scope", f"Invalid consent_scope: {raw['consent_scope']!r}")
    pid = _check_clean_id(raw["plan_id"], "consent.plan_id")
    pd = raw["plan_digest"]
    if not isinstance(pd, str) or not _PLAN_DIGEST_RX.match(pd):
        raise PlanBoundConsentFailure("invalid_plan_digest", "consent.plan_digest malformed")
    t_digs = raw["target_identity_digests"]
    if not isinstance(t_digs, list) or not all(isinstance(x, str) and _TARGET_DIGEST_RX.match(x) for x in t_digs):
        raise PlanBoundConsentFailure("invalid_target_digest", "consent.target_identity_digests malformed")
    a_ids = raw["action_ids_covered"]
    if not isinstance(a_ids, list) or not all(isinstance(x, str) and _SAFE_ID_RX.match(x) for x in a_ids):
        raise PlanBoundConsentFailure("invalid_identifier", "consent.action_ids_covered malformed")
    a_cls = raw["action_classes_covered"]
    if not isinstance(a_cls, list) or not all(isinstance(x, str) for x in a_cls):
        raise PlanBoundConsentFailure("type_error", "consent.action_classes_covered must be list of str")
    norm_cls = sorted({(x.lower() if x.lower() in KNOWN_ACTION_CLASSES else UNKNOWN_CLASS) for x in a_cls})
    app_lbl = _check_clean_id(raw["approver_label"], "consent.approver_label")
    app_dt = parse_iso_utc(raw["approved_at_utc"], "consent.approved_at_utc")
    exp_dt = parse_iso_utc(raw["expires_at_utc"], "consent.expires_at_utc")
    if exp_dt < app_dt:
        raise PlanBoundConsentFailure("invalid_expiry", "consent.expires_at_utc cannot precede approved_at_utc")
    decl_lbl = _check_text_opt(raw.get("declared_label"), "consent.declared_label", max_len=128)
    decl_scope = _check_text_opt(raw.get("declared_scope"), "consent.declared_scope", max_len=128)

    seal = raw.get("consent_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _CONSENT_SEAL_RX.match(seal):
            raise PlanBoundConsentFailure("invalid_consent_seal", "consent.consent_seal malformed")
        if compute_consent_seal(raw) != seal:
            raise PlanBoundConsentFailure("forged_consent_seal", "consent.consent_seal mismatch against canonical body")
        sealed = True

    return (
        {
            "consent_id": cid,
            "consent_scope": cs,
            "plan_id": pid,
            "plan_digest": pd,
            "target_identity_digests": sorted(set(t_digs)),
            "action_ids_covered": sorted(set(a_ids)),
            "action_classes_covered": norm_cls,
            "approver_label": app_lbl,
            "approved_at_utc": raw["approved_at_utc"],
            "expires_at_utc": raw["expires_at_utc"],
            "declared_label": decl_lbl,
            "declared_scope": decl_scope,
            "consent_seal": seal,
        },
        sealed,
    )


def evaluate_plan_consent(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = "fleet-gov-1",
    plan: Mapping[str, Any] | None = None,
    consent: Mapping[str, Any] | None = None,
    requested_actions: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate plan-bound consent against target identities, expiry, action classes, and secret shape."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf = _check_clean_id(surface, "surface") if surface is not None else None
    if eff_surf is not None:
        if eff_surf in DE_SCOPED_SURFACES:
            raise PlanBoundConsentFailure("unsupported_surface", f"Surface {eff_surf!r} is de-scoped")
        if eff_surf not in VALID_SURFACES:
            raise PlanBoundConsentFailure("unsupported_surface", f"Unknown surface: {eff_surf!r}")
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise PlanBoundConsentFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    refusals: list[str] = []
    reasons: list[str] = []
    contradictions: list[str] = []
    redacted_fields: list[str] = []

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if eff_fleet is None:
        reasons.append("missing_fleet_id")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")

    plan_info: dict[str, Any] | None = None
    plan_sealed = False
    plan_actions: list[dict[str, Any]] = []
    plan_dup_count = 0
    if plan is not None:
        plan_info, plan_sealed, plan_actions, plan_dup_count = _normalize_plan(plan, eff_policy, redacted_fields)
        if eff_lbl is None:
            eff_lbl = plan_info["declared_label"]
        if eff_scope is None:
            eff_scope = plan_info["declared_scope"]
        if not plan_sealed:
            refusals.append("unsealed_plan")
            reasons.append("unsealed_plan")
        if plan_dup_count > 0:
            refusals.append("duplicate_action_in_plan")
            reasons.append("duplicate_action_in_plan")
    else:
        reasons.append("missing_plan")

    consent_info: dict[str, Any] | None = None
    consent_sealed = False
    if consent is not None:
        consent_info, consent_sealed = _normalize_consent(consent)
        if eff_lbl is None:
            eff_lbl = consent_info["declared_label"]
        if eff_scope is None:
            eff_scope = consent_info["declared_scope"]
        if not consent_sealed:
            refusals.append("unsealed_consent")
            reasons.append("unsealed_consent")

    # Normalize requested actions (or default to the plan's declared actions).
    req_dup_count = 0
    req_raw_count = 0
    req_actions: list[dict[str, Any]] = []
    if requested_actions is not None:
        if isinstance(requested_actions, (str, bytes)) or not isinstance(requested_actions, Sequence):
            raise PlanBoundConsentFailure("type_error", "requested_actions must be a sequence")
        if len(requested_actions) > eff_policy["max_actions"]:
            raise PlanBoundConsentFailure("out_of_bounds", "requested_actions exceeds policy.max_actions")
        req_raw_count = len(requested_actions)
        norm_req = [_normalize_action(a, f"requested_actions[{idx}]", redacted_fields) for idx, a in enumerate(requested_actions)]
        seen_req: dict[str, dict[str, Any]] = {}
        for act in sorted(norm_req, key=lambda x: (x["order"], x["action_id"])):
            aid = act["action_id"]
            if aid in seen_req:
                if _action_payload_key(seen_req[aid]) != _action_payload_key(act):
                    raise PlanBoundConsentFailure("duplicate_action_conflict", f"Duplicate requested action_id {aid!r} conflicts")
                req_dup_count += 1
            else:
                seen_req[aid] = act
        req_actions = sorted(seen_req.values(), key=lambda x: (x["order"], x["action_id"]))
        if req_dup_count > 0:
            refusals.append("duplicate_action_in_request")
            reasons.append("duplicate_action_in_request")
    elif plan_info is not None:
        req_actions = list(plan_actions)
        req_raw_count = len(plan_actions)

    redacted_fields_sorted = sorted(set(redacted_fields))
    secret_detected = bool(redacted_fields_sorted)
    if secret_detected:
        refusals.append("secret_value_in_record")
        reasons.append("secret_value_redacted_by_shape")

    fleet_scope_claim = is_fleet_whole_scope(eff_scope)
    if fleet_scope_claim:
        contradictions.append("subset_presented_as_fleet_whole")
        refusals.append("subset_presented_as_fleet_whole")
        reasons.append("subset_presented_as_fleet_whole")

    # Plan timestamp/expiry checks.
    is_stale = False
    if plan_info is not None and as_of_dt is not None:
        p_created = parse_iso_utc(plan_info["created_at_utc"], "plan.created_at_utc")
        p_expires = parse_iso_utc(plan_info["expires_at_utc"], "plan.expires_at_utc")
        if (p_created - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
            raise PlanBoundConsentFailure("future_timestamp", "plan.created_at_utc exceeds as_of_utc")
        if (as_of_dt - p_created).total_seconds() > eff_policy["max_record_age_seconds"]:
            is_stale = True
            refusals.append("stale_record")
            reasons.append("stale_record")
        if as_of_dt > p_expires:
            refusals.append("plan_expired")
            reasons.append("plan_expired")

    # Count plan classes and check target safety invariants.
    plan_by_id = {a["action_id"]: a for a in plan_actions}
    targets_by_label = {t["label"]: t for t in (plan_info["targets"] if plan_info else [])}
    targets_by_digest = {t["identity_digest"]: t for t in (plan_info["targets"] if plan_info else [])}

    cnt_rev = sum(1 for a in plan_actions if a["action_class"] == REVERSIBLE_CLASS)
    cnt_acct = sum(1 for a in plan_actions if a["action_class"] == ACCOUNT_TOUCHING_CLASS)
    cnt_irrev = sum(1 for a in plan_actions if a["action_class"] == IRREVERSIBLE_CLASS)
    cnt_unk = sum(1 for a in plan_actions if a["action_class"] == UNKNOWN_CLASS)

    if plan_info is not None:
        # Target integrity: every plan action must reference a declared target with matching identity_digest.
        for a in plan_actions:
            t_match = targets_by_label.get(a["target_label"])
            if t_match is None or t_match["identity_digest"] != a["target_identity_digest"]:
                refusals.append("target_identity_mismatch")
                reasons.append(f"plan_action_target_mismatch:{a['action_id']}")
        # Shape-governed action classification: never trust reversible label over destructive op/description!
        eff_plan_classes: dict[str, str] = {}
        for a in plan_actions:
            eff_cls, inferred_cls = classify_effective_action_class(a["action_class"], a["operation"], a["description"])
            eff_plan_classes[a["action_id"]] = eff_cls
            if inferred_cls is not None and a["action_class"] != UNKNOWN_CLASS and ACTION_CLASS_RANK[inferred_cls] > ACTION_CLASS_RANK[a["action_class"]]:
                refusals.append("action_class_contradicts_shape")
                refusals.append("action_class_escalated")
                c_msg = f"action_class_{a['action_class']}_contradicts_shape_{inferred_cls}:{a['action_id']}"
                contradictions.append(c_msg)
                reasons.append(c_msg)
        # Destructive/irreversible disk guardrails: refuse multiple internal disks or USB/removable/external/thunderbolt targets.
        irrev_targets = [
            targets_by_digest[a["target_identity_digest"]]
            for a in plan_actions
            if eff_plan_classes.get(a["action_id"], a["action_class"]) == IRREVERSIBLE_CLASS
            and a["target_identity_digest"] in targets_by_digest
        ]
        internal_disk_digests = {
            t["identity_digest"] for t in irrev_targets if t["kind"] == "disk" and t["transport"] == "internal"
        }
        if len(internal_disk_digests) > 1:
            refusals.append("multiple_internal_targets_refused")
            reasons.append("multiple_internal_targets_refused")
        if any(t["transport"] in REMOVABLE_TRANSPORTS for t in irrev_targets):
            refusals.append("usb_target_refused")
            reasons.append("usb_target_refused")
        if any(t["transport"] in EXTERNAL_TRANSPORTS for t in irrev_targets):
            refusals.append("external_target_refused")
            reasons.append("external_target_refused")
        if cnt_unk > 0:
            refusals.append("unknown_action_class")
            reasons.append("unknown_action_class")
    else:
        eff_plan_classes = {}

    # Determine whether consent is required from shape (never from labels).
    has_plan_shape_consent = any(
        eff_plan_classes.get(a["action_id"], a["action_class"]) in (CONSENT_REQUIRED_CLASSES | {UNKNOWN_CLASS})
        for a in plan_actions
    )
    has_req_consent_class = any(
        classify_effective_action_class(a["action_class"], a["operation"], a["description"])[0]
        in (CONSENT_REQUIRED_CLASSES | {UNKNOWN_CLASS})
        for a in req_actions
    )
    consent_required = bool(
        (cnt_acct + cnt_irrev + cnt_unk > 0) or has_plan_shape_consent or has_req_consent_class
    )

    # Check consent bindings if consent is present.
    if consent_info is not None:
        if as_of_dt is not None:
            c_app = parse_iso_utc(consent_info["approved_at_utc"], "consent.approved_at_utc")
            c_exp = parse_iso_utc(consent_info["expires_at_utc"], "consent.expires_at_utc")
            if (c_app - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise PlanBoundConsentFailure("future_timestamp", "consent.approved_at_utc exceeds as_of_utc")
            if (c_exp - c_app).total_seconds() > eff_policy["max_consent_ttl_seconds"]:
                refusals.append("consent_ttl_exceeded")
                reasons.append("consent_ttl_exceeded")
            if as_of_dt > c_exp:
                refusals.append("consent_expired")
                reasons.append("consent_expired")
        if consent_info["consent_scope"] != "single_plan" and (consent_required or consent_info["action_classes_covered"]):
            if any(c in (CONSENT_REQUIRED_CLASSES | {UNKNOWN_CLASS}) for c in consent_info["action_classes_covered"]) or consent_required:
                refusals.append("blanket_standing_consent_refused")
                reasons.append("blanket_standing_consent_refused")
        if plan_info is not None:
            c_app_dt = parse_iso_utc(consent_info["approved_at_utc"], "consent.approved_at_utc")
            p_cre_dt = parse_iso_utc(plan_info["created_at_utc"], "plan.created_at_utc")
            if c_app_dt < p_cre_dt:
                refusals.append("consent_before_plan_created")
                reasons.append("consent_before_plan_created")
            if consent_info["approver_label"].lower() == plan_info["requester_label"].lower():
                refusals.append("self_approval_refused")
                reasons.append("self_approval_refused")
            if consent_info["plan_digest"] != plan_info["plan_digest"]:
                refusals.append("plan_digest_mismatch")
                reasons.append("plan_digest_mismatch")
            if consent_info["plan_id"] != plan_info["plan_id"]:
                refusals.append("plan_id_mismatch")
                reasons.append("plan_id_mismatch")
            plan_target_digs = sorted({t["identity_digest"] for t in plan_info["targets"]})
            if consent_info["target_identity_digests"] != plan_target_digs:
                refusals.append("target_identity_mismatch")
                reasons.append("target_identity_mismatch")
            # Replay guard: consent for an empty plan used on a non-empty plan/request.
            if not consent_info["action_ids_covered"] and (plan_actions or req_actions):
                refusals.append("empty_plan_consent_replayed_on_nonempty")
                reasons.append("empty_plan_consent_replayed_on_nonempty")

    # Per-action execution audit.
    action_audits: list[dict[str, Any]] = []
    for req_a in req_actions:
        aid = req_a["action_id"]
        a_refs: list[str] = []
        plan_a = plan_by_id.get(aid)
        req_eff_cls, req_inferred = classify_effective_action_class(
            req_a["action_class"], req_a["operation"], req_a["description"]
        )
        if req_inferred is not None and req_a["action_class"] != UNKNOWN_CLASS and ACTION_CLASS_RANK[req_inferred] > ACTION_CLASS_RANK[req_a["action_class"]]:
            a_refs.append("action_class_contradicts_shape")
            a_refs.append("action_class_escalated")
            c_msg = f"action_class_{req_a['action_class']}_contradicts_shape_{req_inferred}:{aid}"
            if c_msg not in contradictions:
                contradictions.append(c_msg)
        if req_a["action_class"] == UNKNOWN_CLASS:
            a_refs.append("unknown_action_class")
        if plan_a is None:
            a_refs.append("unnamed_action")
            if plan_info is not None and not plan_actions:
                a_refs.append("empty_plan_consent_replayed_on_nonempty")
        else:
            if req_a["target_identity_digest"] != plan_a["target_identity_digest"]:
                a_refs.append("target_identity_mismatch")
            if req_a["operation"] != plan_a["operation"]:
                a_refs.append("plan_action_modified_after_consent")
            if ACTION_CLASS_RANK[req_eff_cls] > ACTION_CLASS_RANK[plan_a["action_class"]]:
                a_refs.append("action_class_escalated")
        if consent_info is not None:
            if aid not in consent_info["action_ids_covered"]:
                a_refs.append("unnamed_action")
            if req_a["target_identity_digest"] not in consent_info["target_identity_digests"]:
                a_refs.append("target_identity_mismatch")
            if req_eff_cls in CONSENT_REQUIRED_CLASSES and req_eff_cls not in consent_info["action_classes_covered"]:
                a_refs.append("action_class_escalated")
        a_refs_sorted = sorted(set(a_refs))
        for rc in a_refs_sorted:
            if rc not in refusals:
                refusals.append(rc)
        action_audits.append(
            {
                "action_id": aid,
                "operation": req_a["operation"],
                "plan_class": plan_a["action_class"] if plan_a is not None else None,
                "requested_class": req_a["action_class"],
                "target_label": req_a["target_label"],
                "plan_target_digest": plan_a["target_identity_digest"] if plan_a is not None else None,
                "requested_target_digest": req_a["target_identity_digest"],
                "status": "refused" if a_refs_sorted else ("allowed_bound" if (consent_info is not None or not consent_required) else "consent_required"),
                "refusals": a_refs_sorted,
            }
        )

    if consent_required and consent_info is None and plan_info is not None:
        refusals.append("missing_consent")
        reasons.append("missing_consent")

    refusals_sorted = sorted(set(refusals))
    denom = {
        "total_plan_action_count": plan_info["total_action_count"] if plan_info is not None else 0,
        "distinct_plan_action_count": len(plan_actions),
        "duplicate_plan_action_count": plan_dup_count,
        "reversible_action_count": cnt_rev,
        "account_touching_action_count": cnt_acct,
        "irreversible_action_count": cnt_irrev,
        "unknown_class_action_count": cnt_unk,
        "requested_action_count": req_raw_count,
        "distinct_requested_action_count": len(req_actions),
        "duplicate_requested_action_count": req_dup_count,
        "dropped_action_count": 0,
        "target_count": len(plan_info["targets"]) if plan_info is not None else 0,
        "copied_item_count": len(plan_info["copied_items_sanitized"]) if plan_info is not None else 0,
        "redacted_secret_field_count": len(redacted_fields_sorted),
    }

    # Verdict strictly from shape (never caller labels).
    missing_core_ctx = eff_rid is None or eff_surf is None or eff_fleet is None or as_of_dt is None or plan_info is None
    if refusals_sorted:
        verdict = "blocked_refused"
        proceed_allowed = False
        claim_blocked = True
    elif missing_core_ctx or is_stale:
        verdict = "unknown_incomplete"
        proceed_allowed = False
        claim_blocked = True
    elif not consent_required:
        verdict = "no_consent_needed"
        proceed_allowed = True
        claim_blocked = False
    elif consent_info is not None and consent_sealed:
        verdict = "approved_bound"
        proceed_allowed = True
        claim_blocked = False
    else:
        verdict = "unknown_incomplete"
        proceed_allowed = False
        claim_blocked = True

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and not proceed_allowed:
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    verdict, _rbg_fav_fs, _rbg_safe_lbl, _rbg_lbl_red = _rbg_guard_favourable(
        surface="plan_bound_consent",
        candidate_verdict=verdict,
        records={"plan": plan, "consent": consent, "requested_actions": requested_actions},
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
        "fleet_id": eff_fleet or "unknown",
        "as_of_utc": as_of_utc,
        "plan_id": plan_info["plan_id"] if plan_info is not None else "unknown",
        "plan_digest": plan_info["plan_digest"] if plan_info is not None else None,
        "plan_sealed": plan_sealed,
        "consent_id": consent_info["consent_id"] if consent_info is not None else None,
        "consent_seal": consent_info["consent_seal"] if consent_info is not None else None,
        "consent_sealed": consent_sealed,
        "consent_scope": consent_info["consent_scope"] if consent_info is not None else None,
        "requester_label": plan_info["requester_label"] if plan_info is not None else None,
        "approver_label": consent_info["approver_label"] if consent_info is not None else None,
        "target_identity_digests": sorted({t["identity_digest"] for t in (plan_info["targets"] if plan_info else [])}),
        "plan_expires_at_utc": plan_info["expires_at_utc"] if plan_info is not None else None,
        "consent_expires_at_utc": consent_info["expires_at_utc"] if consent_info is not None else None,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "proceed_allowed": proceed_allowed,
        "consent_required": consent_required,
        "claim_blocked": claim_blocked,
        "secret_value_detected": secret_detected,
        "redacted_fields": redacted_fields_sorted,
        "refusals": refusals_sorted,
        "reasons": sorted(set(reasons + refusals_sorted)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "denominator": denom,
        "action_audits": action_audits,
        "copied_items_sanitized": plan_info["copied_items_sanitized"] if plan_info is not None else [],
        "plan_parsed_never_executed": True,
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(PLAN_BOUND_CONSENT_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """No-source cross-check of seal, policy, denominator, action audits, refusals, contradictions, and invariants."""
    if not isinstance(report, Mapping):
        raise PlanBoundConsentFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise PlanBoundConsentFailure("unknown_key", f"Unknown key(s) in evaluation report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise PlanBoundConsentFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise PlanBoundConsentFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified"):
        if report[must_false] is not False:
            raise PlanBoundConsentFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in ("plan_parsed_never_executed", "seals_are_unkeyed_tamper_evidence", "records_are_claims_not_attestation"):
        if report[must_true] is not True:
            raise PlanBoundConsentFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise PlanBoundConsentFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise PlanBoundConsentFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise PlanBoundConsentFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise PlanBoundConsentFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise PlanBoundConsentFailure("missing_report_fields", "report.wired_surfaces must match WIRED_SURFACES")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise PlanBoundConsentFailure("missing_report_fields", "report.de_scoped_surfaces must match DE_SCOPED_SURFACES")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise PlanBoundConsentFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"] or not all(
        isinstance(x, str) and x.strip() for x in report["limitations"]
    ):
        raise PlanBoundConsentFailure("missing_report_fields", "report.limitations must be non-empty list of str")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise PlanBoundConsentFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("proceed_allowed", "consent_required", "claim_blocked", "plan_sealed", "consent_sealed", "secret_value_detected", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise PlanBoundConsentFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise PlanBoundConsentFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or report["proceed_allowed"] is not False or "missing_surface" not in report["reasons"]:
            raise PlanBoundConsentFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    as_of_dt: datetime | None = None
    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise PlanBoundConsentFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    # Cross-check denominator and action audits.
    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise PlanBoundConsentFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)
    if denom["dropped_action_count"] != 0:
        raise PlanBoundConsentFailure("rederivation_mismatch", "dropped_action_count must be 0")
    if denom["total_plan_action_count"] != denom["distinct_plan_action_count"] + denom["duplicate_plan_action_count"]:
        raise PlanBoundConsentFailure("rederivation_mismatch", "total_plan_action_count mismatch")
    if denom["distinct_plan_action_count"] != (
        denom["reversible_action_count"]
        + denom["account_touching_action_count"]
        + denom["irreversible_action_count"]
        + denom["unknown_class_action_count"]
    ):
        raise PlanBoundConsentFailure("rederivation_mismatch", "plan action class counts do not sum to distinct_plan_action_count")
    if denom["requested_action_count"] != denom["distinct_requested_action_count"] + denom["duplicate_requested_action_count"]:
        raise PlanBoundConsentFailure("rederivation_mismatch", "requested_action_count mismatch")

    audits = report["action_audits"]
    if not isinstance(audits, list) or len(audits) != denom["distinct_requested_action_count"]:
        raise PlanBoundConsentFailure("rederivation_mismatch", "action_audits length disagrees with denominator")
    audit_refusals: set[str] = set()
    for aa in audits:
        if not isinstance(aa, Mapping) or set(aa.keys()) != REQUIRED_ACTION_AUDIT_KEYS:
            raise PlanBoundConsentFailure("missing_report_fields", "invalid action_audits entry")
        if aa["requested_class"] not in (KNOWN_ACTION_CLASSES | {UNKNOWN_CLASS}):
            raise PlanBoundConsentFailure("rederivation_mismatch", "invalid requested_class in action_audits")
        if not isinstance(aa["refusals"], list) or not all(isinstance(r, str) for r in aa["refusals"]):
            raise PlanBoundConsentFailure("type_error", "action_audits[].refusals must be list of str")
        audit_refusals.update(aa["refusals"])
        if aa["status"] == "refused" and not aa["refusals"]:
            raise PlanBoundConsentFailure("rederivation_mismatch", "refused audit missing refusal code")
        if aa["status"] != "refused" and aa["refusals"]:
            raise PlanBoundConsentFailure("rederivation_mismatch", "audit has refusals but status is not refused")

    refusals = report["refusals"]
    if not isinstance(refusals, list) or not all(isinstance(r, str) and r.strip() for r in refusals):
        raise PlanBoundConsentFailure("type_error", "report.refusals must be list of non-empty str")
    if not audit_refusals.issubset(set(refusals)):
        raise PlanBoundConsentFailure("rederivation_mismatch", "action audit refusals dropped from report.refusals")

    # No raw secrets in sanitized copied items.
    copied = report["copied_items_sanitized"]
    if not isinstance(copied, list) or len(copied) != denom["copied_item_count"]:
        raise PlanBoundConsentFailure("rederivation_mismatch", "copied_items_sanitized count mismatch")
    for ci in copied:
        if not isinstance(ci, Mapping) or set(ci.keys()) != {"item_id", "what", "source"}:
            raise PlanBoundConsentFailure("missing_report_fields", "invalid copied_items_sanitized entry")
        if detect_secret_shape(str(ci["what"])) is not None or detect_secret_shape(str(ci["source"])) is not None:
            raise PlanBoundConsentFailure("secret_value_in_record", "unredacted secret shape in copied_items_sanitized")

    if report["secret_value_detected"] is not bool(report["redacted_fields"]):
        raise PlanBoundConsentFailure("rederivation_mismatch", "secret_value_detected disagrees with redacted_fields")
    if denom["redacted_secret_field_count"] != len(report["redacted_fields"]):
        raise PlanBoundConsentFailure("rederivation_mismatch", "redacted_secret_field_count mismatch")
    if report["secret_value_detected"] and "secret_value_in_record" not in refusals:
        raise PlanBoundConsentFailure("rederivation_mismatch", "secret_value_detected missing refusal code")
    if not report["secret_value_detected"] and any(
        REDACTED_PLACEHOLDER in (str(ci["what"]), str(ci["source"])) for ci in copied
    ):
        raise PlanBoundConsentFailure("rederivation_mismatch", "REDACTED_PLACEHOLDER present with secret_value_detected=false")
    if report["plan_sealed"] and (not isinstance(report["plan_digest"], str) or not _PLAN_DIGEST_RX.match(report["plan_digest"])):
        raise PlanBoundConsentFailure("rederivation_mismatch", "plan_sealed=true requires valid plan_digest")
    if report["consent_sealed"] and (not isinstance(report["consent_seal"], str) or not _CONSENT_SEAL_RX.match(report["consent_seal"])):
        raise PlanBoundConsentFailure("rederivation_mismatch", "consent_sealed=true requires valid consent_seal")
    if report["verdict"] == "blocked_refused" and not set(refusals).issubset(set(report["reasons"])):
        raise PlanBoundConsentFailure("rederivation_mismatch", "blocked_refused refusals missing from reasons")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise PlanBoundConsentFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    if is_fleet_whole_scope(report["declared_scope"]) and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise PlanBoundConsentFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and not report["proceed_allowed"]:
        exp_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if exp_c not in report["contradictions"]:
            raise PlanBoundConsentFailure("rederivation_mismatch", f"dropped label contradiction {exp_c!r}")

    if verdict == "approved_bound":
        if (
            report["proceed_allowed"] is not True
            or report["claim_blocked"] is not False
            or refusals
            or not report["plan_sealed"]
            or not report["consent_sealed"]
            or report["consent_scope"] != "single_plan"
            or report["secret_value_detected"]
            or denom["unknown_class_action_count"] > 0
            or (report["requester_label"] and report["approver_label"] and report["requester_label"].lower() == report["approver_label"].lower())
        ):
            raise PlanBoundConsentFailure("rederivation_mismatch", "approved_bound invariants violated")
        if as_of_dt is not None:
            if report["plan_expires_at_utc"] is not None and as_of_dt > parse_iso_utc(report["plan_expires_at_utc"], "plan_expires_at_utc"):
                raise PlanBoundConsentFailure("rederivation_mismatch", "approved_bound on expired plan")
            if report["consent_expires_at_utc"] is not None and as_of_dt > parse_iso_utc(report["consent_expires_at_utc"], "consent_expires_at_utc"):
                raise PlanBoundConsentFailure("rederivation_mismatch", "approved_bound on expired consent")
    elif verdict == "no_consent_needed":
        if (
            report["proceed_allowed"] is not True
            or report["claim_blocked"] is not False
            or report["consent_required"] is not False
            or refusals
            or not report["plan_sealed"]
            or denom["irreversible_action_count"] > 0
            or denom["account_touching_action_count"] > 0
            or denom["unknown_class_action_count"] > 0
            or report["secret_value_detected"]
        ):
            raise PlanBoundConsentFailure("rederivation_mismatch", "no_consent_needed invariants violated")
    else:
        if report["proceed_allowed"] is not False or report["claim_blocked"] is not True:
            raise PlanBoundConsentFailure("rederivation_mismatch", f"verdict {verdict!r} must block proceed")
        if verdict == "blocked_refused" and not refusals:
            raise PlanBoundConsentFailure("rederivation_mismatch", "blocked_refused requires named refusal(s)")


def verify_plan_consent(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    fleet_id: str | None = None,
    plan: Mapping[str, Any] | None = None,
    consent: Mapping[str, Any] | None = None,
    requested_actions: Sequence[Mapping[str, Any]] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source invariants, replay bindings, and full source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = plan is not None or consent is not None or requested_actions is not None
    if not source_supplied:
        for field, expected in (("run_id", run_id), ("surface", surface), ("fleet_id", fleet_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise PlanBoundConsentFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_plan_consent(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        plan=plan,
        consent=consent,
        requested_actions=requested_actions,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise PlanBoundConsentFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed report disagrees with re-derived verdicts/refusals/counts from source records",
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
            raise PlanBoundConsentFailure("type_error", "verify_source must be a mapping")
        verify_plan_consent(report, **verify_source)
        return "source_rederived"
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_plan_consent_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"plan_consent:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "pbc_run_id", str(report["run_id"]))
    _add(subj, "pbc_surface", str(report["surface"]))
    _add(subj, "pbc_plan_id", str(report["plan_id"]))
    if report["plan_digest"] is not None:
        _add(subj, "pbc_plan_digest", str(report["plan_digest"]))
    if report["consent_id"] is not None:
        _add(subj, "pbc_consent_id", str(report["consent_id"]))
    if report["consent_scope"] is not None:
        _add(subj, "pbc_consent_scope", str(report["consent_scope"]))
    _add(subj, "pbc_verdict", str(report["verdict"]))
    _add(subj, "pbc_proceed_allowed", str(bool(report["proceed_allowed"])).lower())
    _add(subj, "pbc_consent_required", str(bool(report["consent_required"])).lower())
    _add(subj, "pbc_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "pbc_secret_value_detected", str(bool(report["secret_value_detected"])).lower())
    _add(subj, "pbc_plan_parsed_never_executed", "true")
    _add(subj, "pbc_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"pbc_{k}", str(d[k]))
    for r in report["refusals"]:
        _add(subj, "pbc_refusal", str(r))
    for c in report["contradictions"]:
        _add(subj, "pbc_contradiction", str(c))
    _add(subj, "pbc_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "pbc_export_verification", export_verification)
    _add(subj, "pbc_absence_claimable", "false")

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
        "plan_id": report["plan_id"],
        "plan_digest": report["plan_digest"],
        "consent_id": report["consent_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "proceed_allowed": report["proceed_allowed"],
        "consent_required": report["consent_required"],
        "claim_blocked": report["claim_blocked"],
        "secret_value_detected": report["secret_value_detected"],
        "refusals": list(report["refusals"]),
        "contradictions": list(report["contradictions"]),
        "denominator": dict(report["denominator"]),
        "export_verification": export_verification,
        "source_binding_verified": export_verification == "source_rederived",
        "plan_parsed_never_executed": True,
        "seals_are_unkeyed_tamper_evidence": True,
        "absence_claimable": False,
    }


def project_to_approval_store(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="approval_store", verify_source=verify_source)
    proj["blanket_irreversible_allowed"] = False
    proj["self_approval_allowed"] = False
    return proj


def project_to_preflight_plan(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="preflight_plan", verify_source=verify_source)
    proj["target_identity_digests"] = list(report["target_identity_digests"])
    proj["pre_execution_refused"] = not report["proceed_allowed"]
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["unknown_action_is_reversible"] = False
    return proj
