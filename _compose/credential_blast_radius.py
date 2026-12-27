"""Pure-stdlib credential blast-radius and revocation ledger core (t3os #2).

Original stdlib implementation inspired by the *honesty* of the t3os credential
loss checklist (``t3os-mining-2026-12-27.md`` #2 — no code copied, no external
toolchain or dependency adopted, and the passwordless-sudo/shared-user posture
is explicitly REJECTED):
- Declared credential inventory is inert JSON data (generic labels and source
  labels only, NEVER secret values): ``scope_class``, ``sharing_mode``
  (``shared_across_agents`` vs ``per_agent``), ``ownership_class``
  (``personal`` vs ``dedicated``), expiry/rotation timestamps, reachable
  surfaces, and revocation step/owner.
- Blast-radius verdict is derived strictly from shape: personal, high/admin-
  scope, or shared credentials in an agent environment read
  ``elevated_blast_radius`` with named contradictions. Favourable labels
  (``sandboxed``/``isolated``/``clean``/``verified``/``full``/``latest``/
  ``safe``/``optimal``) are overridden by shape.
- Revocation readiness & loss checklist: every non-revoked credential needs a
  declared revocation step; missing step reads ``incomplete_revocation`` (never
  assumed revocable). The generated ``loss_checklist`` reconciles 1:1 to the
  distinct credential inventory count (``dropped_credential_count: 0``).
- Unknown scope, expiry, sharing, or ownership stays ``unknown`` — never
  narrow, short-lived, private, or dedicated by default. Empty inventory reads
  ``unknown_empty_inventory`` unless a sealed, non-expired absence probe record
  is supplied (yielding ``empty_probed_claim``, still with
  ``absence_claimable: false``).
- Injection consequence statement is generated deterministically per
  environment, enumerating what content-driven instructions could reach with
  held credentials.
- Shared token-normalized scope checks (``_compose.scope_tokens``) contradict
  subset-as-whole claims (including concatenated compounds and synonyms) without
  false-positiving on ``totality``/``subtotal``/``fulfillment``/``subset_sample``.
- Secret values never enter records, reports, receipts, or KG triples:
  value-shaped keys and secret-shaped strings are redacted to
  ``[REDACTED_BY_SHAPE]`` and force ``blocked_secret_leak``.
- Policy floors block unknown keys at every level; ``null`` policy resolves to
  bounded ``DEFAULT_POLICY`` (never weaker); strict types reject string-bools,
  bool-as-int, NaN/Infinity, negative/zero/huge ints (``10**400``), and wrong
  timestamp/id types.
- Unkeyed SHA-256 seals (``cbrp:``/``cbrc:``/``cbrq:``/``cbre:``) are
  tamper-evident checksums, not keyed signatures. Source re-derivation rejects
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

POLICY_SCHEMA = "credential_blast_radius.policy/1"
CREDENTIAL_SCHEMA = "credential_blast_radius.credential/1"
PROBE_SCHEMA = "credential_blast_radius.probe/1"
EVALUATION_SCHEMA = "credential_blast_radius.evaluation/1"
KG_TRIPLES_SCHEMA = "credential_blast_radius.kg_triples/1"

POLICY_SEAL_PREFIX = "cbrp:"
CRED_SEAL_PREFIX = "cbrc:"
PROBE_SEAL_PREFIX = "cbrq:"
EVAL_SEAL_PREFIX = "cbre:"

WIRED_SURFACES: tuple[str, ...] = (
    "confinement",
    "injection_shield",
    "policy_compile",
)
VALID_SURFACES: frozenset[str] = frozenset(WIRED_SURFACES) | frozenset({"generic_fixture"})
DE_SCOPED_SURFACES: tuple[str, ...] = (
    "live_keychain_reader",
    "live_oauth_token_revoker",
    "live_cloud_iam_scanner",
    "live_password_manager_bridge",
)

SCOPE_CLASSES: frozenset[str] = frozenset({"narrow", "moderate", "high", "admin", "unknown"})
HIGH_SCOPE_CLASSES: frozenset[str] = frozenset({"high", "admin"})
SHARING_MODES: frozenset[str] = frozenset({"per_agent", "shared_across_agents", "unknown"})
OWNERSHIP_CLASSES: frozenset[str] = frozenset({"dedicated", "personal", "unknown"})
CRED_STATUSES: frozenset[str] = frozenset({"active", "revoked", "disabled", "unknown"})
CRED_KINDS: frozenset[str] = frozenset(
    {
        "api_token",
        "oauth_session",
        "ssh_key",
        "personal_email",
        "bank_login",
        "password_manager",
        "service_account",
        "unknown",
    }
)
PERSONAL_KINDS: frozenset[str] = frozenset({"personal_email", "bank_login", "password_manager"})
ENV_POSTURES: frozenset[str] = frozenset({"isolated_user", "shared_user_passwordless_sudo", "unknown"})

VERDICTS: frozenset[str] = frozenset(
    {
        "bounded_revocable",
        "incomplete_revocation",
        "elevated_blast_radius",
        "blocked_secret_leak",
        "unknown_empty_inventory",
        "empty_probed_claim",
    }
)

FAVOURABLE_LABELS: frozenset[str] = frozenset(
    {
        "sandboxed",
        "isolated",
        "contained",
        "private",
        "narrow",
        "clean",
        "verified",
        "full",
        "latest",
        "safe",
        "complete",
        "valid",
        "ok",
        "optimal",
        "revocable",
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
        "credential_value",
        "plaintext",
        "raw_value",
        "raw_secret",
        "bearer",
        "client_secret",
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

_PERSONAL_SHAPE_RX = re.compile(
    r"(?i)\b(?:personal|bank|banking|email|gmail|outlook|icloud|1password|bitwarden|keepass|lastpass|password[_-]?manager|payroll|tax)\b"
)
_SURFACE_SPLIT_RX = re.compile(r"[\s_\-.:/#]+")
_SURFACE_CAMEL_RX = re.compile(r"([a-z0-9])([A-Z])")
_SURFACE_NON_ALNUM_RX = re.compile(r"[^a-z0-9]")
_HIGH_RISK_SURFACE_TOKENS: frozenset[str] = frozenset(
    {
        "admin",
        "administrator",
        "root",
        "sudo",
        "superuser",
        "superadmin",
        "prod",
        "production",
        "recovery",
        "billing",
        "iam",
        "shell",
        "kms",
        "payroll",
        "payment",
        "payments",
        "keychain",
        "keyring",
        "owner",
        "vault",
        "secret",
        "secrets",
        "password",
        "passwd",
        "mfa",
        "totp",
        "treasury",
        "finance",
        "financial",
        "master",
        "takeover",
    }
)
_SURFACE_SEG_VOCAB: frozenset[str] = _HIGH_RISK_SURFACE_TOKENS | frozenset(
    {
        "access",
        "account",
        "accounts",
        "api",
        "app",
        "auth",
        "aws",
        "azure",
        "backup",
        "cloud",
        "cluster",
        "config",
        "console",
        "control",
        "core",
        "cred",
        "creds",
        "data",
        "db",
        "deploy",
        "deployment",
        "dev",
        "disk",
        "env",
        "exec",
        "fleet",
        "full",
        "gcp",
        "global",
        "host",
        "infra",
        "internal",
        "key",
        "keys",
        "live",
        "login",
        "main",
        "manage",
        "manager",
        "mgmt",
        "net",
        "node",
        "ops",
        "org",
        "otp",
        "panel",
        "portal",
        "priv",
        "privileged",
        "read",
        "reader",
        "repo",
        "reset",
        "role",
        "roles",
        "run",
        "runner",
        "service",
        "ssh",
        "stage",
        "staging",
        "store",
        "svc",
        "sys",
        "system",
        "tenant",
        "token",
        "tokens",
        "tool",
        "tools",
        "user",
        "users",
        "write",
        "writer",
    }
)
_MAX_SURF_SEG_LEN = 64
_MAX_SURF_WORD_LEN = max(len(w) for w in _SURFACE_SEG_VOCAB)
_VAGUE_REVOCATION_VALUES: frozenset[str] = frozenset(
    {"na", "none", "tbd", "todo", "fixme", "unknown", "later", "manual", "revoke", "x", "xx", "xxx", "ok", "yes"}
)
_DIGEST_PREFIX_EXEMPT_RX = re.compile(r"^(?:cbrp|cbrc|cbrq|cbre|sha256):[0-9a-f]{64}$")
_HIGH_ENTROPY_BLOB_RX = re.compile(r"\b[A-Za-z0-9+/=_-]{36,}\b")


def _segment_surface_token(tok: str) -> tuple[str, ...] | None:
    n = len(tok)
    if n < 4 or n > _MAX_SURF_SEG_LEN or tok in _SURFACE_SEG_VOCAB:
        return None
    dp: list[tuple[str, ...] | None] = [None] * (n + 1)
    dp[0] = ()
    for i in range(n):
        if dp[i] is None:
            continue
        hi = min(n, i + _MAX_SURF_WORD_LEN)
        for j in range(i + 2, hi + 1):
            word = tok[i:j]
            if word in _SURFACE_SEG_VOCAB and dp[j] is None:
                dp[j] = dp[i] + (word,)  # type: ignore[operator]
    res = dp[n]
    if res is not None and len(res) >= 2:
        return res
    return None


def is_high_risk_surface(surface_name: str) -> bool:
    """Classify reachable surfaces by token shape (incl. separator, case, camelCase, and concatenated variants)."""
    if not isinstance(surface_name, str) or not surface_name.strip():
        return False
    spaced = _SURFACE_CAMEL_RX.sub(r"\1_\2", surface_name.strip())
    tokens: list[str] = []
    for chunk in _SURFACE_SPLIT_RX.split(spaced.lower()):
        cleaned = _SURFACE_NON_ALNUM_RX.sub("", chunk)
        if not cleaned:
            continue
        parts = _segment_surface_token(cleaned)
        if parts is not None:
            tokens.extend(parts)
        else:
            tokens.append(cleaned)
    return any(tok in _HIGH_RISK_SURFACE_TOKENS for tok in tokens)


def _is_vague_revocation_step(step: str | None) -> bool:
    if not isinstance(step, str):
        return False
    stripped = step.strip()
    words = [w for w in re.split(r"[\s_\-.:/#]+", stripped.lower()) if w]
    collapsed = _SURFACE_NON_ALNUM_RX.sub("", stripped.lower())
    return len(stripped) < 8 or len(words) < 2 or collapsed in _VAGUE_REVOCATION_VALUES

CREDENTIAL_BLAST_RADIUS_LIMITATIONS: tuple[str, ...] = (
    "Unkeyed SHA-256 seals (cbrp:/cbrc:/cbrq:/cbre:) are tamper-evident checksums against accidental edits and inconsistent re-seals, not keyed cryptographic signatures; a fully consistent re-seal remains an unkeyed-seal residual (source re-derivation rejects it when source records are supplied).",
    "Declared credentials, scope/sharing/ownership labels, expiry timestamps, revocation steps, and absence probe records are provenance claims, not live keychain/OAuth/IAM attestation (records_are_claims_not_attestation=true).",
    "absence_claimable is strictly false on every verdict, record, projection, and KG triple; empty inventory reads unknown_empty_inventory without a sealed absence probe, and empty_probed_claim still carries absence_claimable=false.",
    "Pure-stdlib offline ledger only (manifests parsed, never executed; passwordless-sudo/shared-user posture rejected); live_keychain_reader, live_oauth_token_revoker, live_cloud_iam_scanner, and live_password_manager_bridge are de-scoped pending a separate OS/bounds decision.",
    "Secret values are detected and redacted by shape ([REDACTED_BY_SHAPE]) rather than persisted in records, reports, receipts, or KG triples; substring/shape heuristics are conservative and plain-phrase secrets in labels remain a declared heuristic residual (not a substitute for dedicated vault isolation).",
    "No-rotation (rotated_at_utc=null) is permitted without blocking bounded_revocable; callers requiring rotation freshness must supply rotated_at_utc (future-dated created_at_utc/rotated_at_utc beyond skew raise future_timestamp). No-source verify/projection paths are explicitly labeled seal_and_shape_only_not_source_rederived (source_binding_verified=false) and never promoted to source_rederived.",
    "max_record_age_seconds and expiring_soon_window_seconds are bounded to [60, 604800] (1 minute to 7 days); null policy resolves strictly to bounded DEFAULT_POLICY (never weaker).",
)

_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/#-]{0,127}$")
_POLICY_SEAL_RX = re.compile(r"^cbrp:[0-9a-f]{64}$")
_CRED_SEAL_RX = re.compile(r"^cbrc:[0-9a-f]{64}$")
_PROBE_SEAL_RX = re.compile(r"^cbrq:[0-9a-f]{64}$")
_EVAL_SEAL_RX = re.compile(r"^cbre:[0-9a-f]{64}$")
_ISO_DT_Z_RX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FUTURE_SKEW_SECONDS = 60
MAX_AGE_FLOOR = 60
MAX_AGE_CEILING = 604_800
MAX_CREDENTIALS_CEILING = 1_000
MAX_AGENTS_CEILING = 256
MAX_SURFACES_CEILING = 128

POLICY_FLOOR_FLAG_KEYS: tuple[str, ...] = (
    "allow_personal_in_agent_env",
    "allow_shared_as_per_agent",
    "allow_missing_revocation",
    "allow_unknown_as_narrow",
    "allow_expired_as_active",
    "allow_passwordless_sudo",
    "allow_secret_values",
    "allow_subset_as_whole",
    "skip_cred_seal",
    "trust_label",
)

DEFAULT_POLICY: dict[str, Any] = {
    "schema": POLICY_SCHEMA,
    "allow_personal_in_agent_env": False,
    "allow_shared_as_per_agent": False,
    "allow_missing_revocation": False,
    "allow_unknown_as_narrow": False,
    "allow_expired_as_active": False,
    "allow_passwordless_sudo": False,
    "allow_secret_values": False,
    "allow_subset_as_whole": False,
    "skip_cred_seal": False,
    "trust_label": False,
    "max_credentials": 256,
    "max_agents_per_cred": 64,
    "max_surfaces_per_cred": 64,
    "max_record_age_seconds": 604_800,
    "expiring_soon_window_seconds": 86_400,
}
ALLOWED_POLICY_KEYS: frozenset[str] = frozenset(DEFAULT_POLICY.keys())

REQUIRED_CRED_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "cred_id",
        "label",
        "kind",
        "source_ref",
        "scope_class",
        "sharing_mode",
        "shared_with_agents",
        "ownership_class",
        "status",
        "created_at_utc",
        "expires_at_utc",
        "rotated_at_utc",
        "reachable_surfaces",
        "revocation_step",
        "revocation_owner",
        "cred_seal",
    }
)
ALLOWED_CRED_INPUT_KEYS: frozenset[str] = REQUIRED_CRED_KEYS | frozenset({"declared_label"})

REQUIRED_PROBE_KEYS: frozenset[str] = frozenset(
    {"schema", "probe_id", "env_id", "probe_mode", "probed_at_utc", "item_count_observed", "probe_seal"}
)
ALLOWED_PROBE_INPUT_KEYS: frozenset[str] = REQUIRED_PROBE_KEYS

REQUIRED_LOSS_ITEM_KEYS: frozenset[str] = frozenset(
    {"cred_id", "label", "revocation_declared", "revocation_step", "revocation_owner", "priority", "status"}
)

REQUIRED_CRED_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "cred_id",
        "label",
        "effective_scope_class",
        "effective_sharing_mode",
        "effective_ownership_class",
        "expiry_status",
        "status",
        "revocation_declared",
        "cred_sealed",
        "blast_flags",
    }
)

REQUIRED_DENOMINATOR_KEYS: frozenset[str] = frozenset(
    {
        "total_input_credential_count",
        "distinct_credential_count",
        "duplicate_credential_count",
        "dropped_credential_count",
        "active_credential_count",
        "revoked_credential_count",
        "personal_credential_count",
        "shared_credential_count",
        "high_scope_credential_count",
        "unknown_attribute_credential_count",
        "expired_active_credential_count",
        "missing_revocation_count",
        "unsealed_credential_count",
        "loss_checklist_count",
        "redacted_secret_field_count",
    }
)

REQUIRED_EVALUATION_KEYS: frozenset[str] = frozenset(
    {
        "schema",
        "run_id",
        "surface",
        "env_id",
        "env_posture",
        "fleet_id",
        "as_of_utc",
        "policy",
        "policy_hash",
        "verdict",
        "claim_blocked",
        "blast_radius_elevated",
        "revocation_ready",
        "secret_value_detected",
        "redacted_fields",
        "absence_probe_present",
        "absence_probe_seal",
        "passwordless_sudo_rejected",
        "injection_consequence",
        "loss_checklist",
        "credential_audits",
        "denominator",
        "declared_label",
        "declared_scope",
        "fleet_wide_verified",
        "reasons",
        "contradictions",
        "label_contradicts_shape",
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


class CredentialBlastRadiusFailure(ValueError):
    """Fail-closed error for schema, policy floor, seal, type, secret, duplicate, or unknown-key violations."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def _assert_finite(data: Any, path: str = "$") -> None:
    if isinstance(data, float) and not math.isfinite(data):
        raise CredentialBlastRadiusFailure("non_finite_value", f"Non-finite float not allowed at {path}: {data!r}")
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
        raise CredentialBlastRadiusFailure("non_finite_value", f"Value is not JSON-serializable: {exc}") from exc


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise CredentialBlastRadiusFailure("duplicate_json_key", f"Duplicate JSON key: {k!r}")
        out[k] = v
    return out


def _reject_non_finite(token: str) -> Any:
    raise CredentialBlastRadiusFailure("non_finite_json", f"Non-finite JSON constant not allowed: {token!r}")


def strict_loads(raw_text: str, *, max_bytes: int = MAX_JSON_BYTES) -> Any:
    if not isinstance(raw_text, str):
        raise CredentialBlastRadiusFailure("type_error", "JSON input must be str")
    if len(raw_text.encode("utf-8")) > max_bytes:
        raise CredentialBlastRadiusFailure("payload_too_large", f"JSON payload exceeds {max_bytes} bytes")
    try:
        return json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_finite,
        )
    except CredentialBlastRadiusFailure:
        raise
    except Exception as exc:
        raise CredentialBlastRadiusFailure("malformed_json", f"Failed to parse JSON: {exc}") from exc


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _require_strict_int(val: Any, field: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if not _is_strict_int(val):
        raise CredentialBlastRadiusFailure("type_error", f"{field} must be strict int (not bool/float/str)")
    if lo is not None and val < lo:
        raise CredentialBlastRadiusFailure("out_of_bounds", f"{field} must be >= {lo}")
    if hi is not None and val > hi:
        raise CredentialBlastRadiusFailure("out_of_bounds", f"{field} must be <= {hi}")
    return val


def _require_strict_bool(val: Any, field: str) -> bool:
    if not isinstance(val, bool):
        raise CredentialBlastRadiusFailure("type_error", f"{field} must be strict bool")
    return val


def _check_clean_id(val: Any, field: str) -> str:
    if not isinstance(val, str) or not _SAFE_ID_RX.match(val):
        raise CredentialBlastRadiusFailure("invalid_identifier", f"{field} must match strict ASCII identifier pattern")
    return val


def _check_text_req(val: Any, field: str, *, max_len: int = 128) -> str:
    if not isinstance(val, str) or not val.strip() or len(val) > max_len:
        raise CredentialBlastRadiusFailure("type_error", f"{field} must be a non-empty str (<={max_len} chars)")
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in val):
        raise CredentialBlastRadiusFailure("invalid_identifier", f"{field} contains non-ASCII or control characters")
    return val.strip()


def _check_text_opt(val: Any, field: str, *, max_len: int = 128) -> str | None:
    if val is None:
        return None
    return _check_text_req(val, field, max_len=max_len)


def _norm_key(val: str) -> str:
    return re.sub(r"[^a-z0-9]", "", val.lower())


def parse_iso_utc(val: Any, field: str) -> datetime:
    if not isinstance(val, str) or not _ISO_DT_Z_RX.match(val):
        raise CredentialBlastRadiusFailure("invalid_timestamp", f"{field} must be strict ISO-8601 UTC 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(val, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise CredentialBlastRadiusFailure("invalid_timestamp", f"{field} is not a valid calendar timestamp: {exc}") from exc


def detect_secret_shape(val: str) -> str | None:
    """Return a secret shape label if *val* looks like a raw secret/credential value, else None."""
    if not isinstance(val, str):
        return None
    stripped = val.strip()
    if not stripped or _DIGEST_PREFIX_EXEMPT_RX.match(stripped):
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


def compute_policy_hash(policy: Mapping[str, Any]) -> str:
    return f"{POLICY_SEAL_PREFIX}{sha256_hex(canonical_json(dict(policy)))}"


def compute_credential_seal(cred: Mapping[str, Any]) -> str:
    body = {k: v for k, v in cred.items() if k != "cred_seal"}
    return f"{CRED_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_probe_seal(probe: Mapping[str, Any]) -> str:
    body = {k: v for k, v in probe.items() if k != "probe_seal"}
    return f"{PROBE_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def compute_evaluation_seal(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "evaluation_seal"}
    return f"{EVAL_SEAL_PREFIX}{sha256_hex(canonical_json(body))}"


def validate_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize policy; null policy resolves to bounded DEFAULT_POLICY (never weaker)."""
    if policy is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(policy, Mapping):
        raise CredentialBlastRadiusFailure("type_error", "policy must be a mapping or null")
    unknown = sorted(set(policy.keys()) - ALLOWED_POLICY_KEYS)
    if unknown:
        raise CredentialBlastRadiusFailure("unknown_key", f"Unknown policy key(s): {unknown}")
    out = dict(DEFAULT_POLICY)
    for k, v in policy.items():
        if k == "schema":
            if v != POLICY_SCHEMA:
                raise CredentialBlastRadiusFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")
            out[k] = v
        elif k in POLICY_FLOOR_FLAG_KEYS:
            if v is None:
                raise CredentialBlastRadiusFailure("null_policy_field", f"policy.{k} cannot be null")
            bv = _require_strict_bool(v, f"policy.{k}")
            if bv is not False:
                raise CredentialBlastRadiusFailure("policy_floor_violation", f"policy.{k} cannot be enabled (must be false)")
            out[k] = False
        elif k == "max_credentials":
            if v is None:
                raise CredentialBlastRadiusFailure("null_policy_field", "policy.max_credentials cannot be null")
            out[k] = _require_strict_int(v, "policy.max_credentials", lo=1, hi=MAX_CREDENTIALS_CEILING)
        elif k == "max_agents_per_cred":
            if v is None:
                raise CredentialBlastRadiusFailure("null_policy_field", "policy.max_agents_per_cred cannot be null")
            out[k] = _require_strict_int(v, "policy.max_agents_per_cred", lo=1, hi=MAX_AGENTS_CEILING)
        elif k == "max_surfaces_per_cred":
            if v is None:
                raise CredentialBlastRadiusFailure("null_policy_field", "policy.max_surfaces_per_cred cannot be null")
            out[k] = _require_strict_int(v, "policy.max_surfaces_per_cred", lo=1, hi=MAX_SURFACES_CEILING)
        elif k in ("max_record_age_seconds", "expiring_soon_window_seconds"):
            if v is None:
                raise CredentialBlastRadiusFailure("null_policy_field", f"policy.{k} cannot be null")
            out[k] = _require_strict_int(v, f"policy.{k}", lo=MAX_AGE_FLOOR, hi=MAX_AGE_CEILING)
    return out


def build_credential(
    *,
    cred_id: str,
    label: str,
    kind: str,
    source_ref: str,
    scope_class: str = "unknown",
    sharing_mode: str = "unknown",
    shared_with_agents: Sequence[str] = (),
    ownership_class: str = "unknown",
    status: str = "active",
    created_at_utc: str,
    expires_at_utc: str | None = None,
    rotated_at_utc: str | None = None,
    reachable_surfaces: Sequence[str] = (),
    revocation_step: str | None = None,
    revocation_owner: str | None = None,
    declared_label: str | None = None,
) -> dict[str, Any]:
    """Build and seal an inert credential inventory entry (source labels only, NEVER values)."""
    parse_iso_utc(created_at_utc, "cred.created_at_utc")
    if expires_at_utc is not None:
        parse_iso_utc(expires_at_utc, "cred.expires_at_utc")
    if rotated_at_utc is not None:
        parse_iso_utc(rotated_at_utc, "cred.rotated_at_utc")
    lbl = _check_text_req(label, "cred.label", max_len=128)
    sref = _check_text_req(source_ref, "cred.source_ref", max_len=128)
    rstep = _check_text_opt(revocation_step, "cred.revocation_step", max_len=256)
    rowner = _check_clean_id(revocation_owner, "cred.revocation_owner") if revocation_owner is not None else None
    for fn, fv in (("label", lbl), ("source_ref", sref), ("revocation_step", rstep or "")):
        shape = detect_secret_shape(fv)
        if shape is not None:
            raise CredentialBlastRadiusFailure(
                "secret_value_forbidden", f"cred.{fn} matches secret value shape {shape!r}; supply labels only"
            )
    k = _check_text_req(kind, "cred.kind", max_len=64).lower()
    if k not in CRED_KINDS:
        k = "unknown"
    sc = _check_text_req(scope_class, "cred.scope_class", max_len=64).lower()
    if sc not in SCOPE_CLASSES:
        sc = "unknown"
    sm = _check_text_req(sharing_mode, "cred.sharing_mode", max_len=64).lower()
    if sm not in SHARING_MODES:
        sm = "unknown"
    oc = _check_text_req(ownership_class, "cred.ownership_class", max_len=64).lower()
    if oc not in OWNERSHIP_CLASSES:
        oc = "unknown"
    st = _check_text_req(status, "cred.status", max_len=64).lower()
    if st not in CRED_STATUSES:
        st = "unknown"
    if isinstance(shared_with_agents, (str, bytes)) or not isinstance(shared_with_agents, Sequence):
        raise CredentialBlastRadiusFailure("type_error", "cred.shared_with_agents must be sequence of str")
    if isinstance(reachable_surfaces, (str, bytes)) or not isinstance(reachable_surfaces, Sequence):
        raise CredentialBlastRadiusFailure("type_error", "cred.reachable_surfaces must be sequence of str")
    agents = sorted({_check_clean_id(a, "cred.shared_with_agents[]") for a in shared_with_agents})
    surfs = sorted({_check_clean_id(s, "cred.reachable_surfaces[]") for s in reachable_surfaces})

    cred: dict[str, Any] = {
        "schema": CREDENTIAL_SCHEMA,
        "cred_id": _check_clean_id(cred_id, "cred.cred_id"),
        "label": lbl,
        "kind": k,
        "source_ref": sref,
        "scope_class": sc,
        "sharing_mode": sm,
        "shared_with_agents": agents,
        "ownership_class": oc,
        "status": st,
        "created_at_utc": created_at_utc,
        "expires_at_utc": expires_at_utc,
        "rotated_at_utc": rotated_at_utc,
        "reachable_surfaces": surfs,
        "revocation_step": rstep,
        "revocation_owner": rowner,
    }
    if declared_label is not None:
        cred["declared_label"] = _check_text_req(declared_label, "cred.declared_label", max_len=128)
    cred["cred_seal"] = compute_credential_seal(cred)
    return cred


def build_absence_probe(
    *,
    probe_id: str,
    env_id: str,
    probe_mode: str,
    probed_at_utc: str,
    item_count_observed: int,
) -> dict[str, Any]:
    """Build and seal a declared empty-inventory probe record (still absence_claimable=false)."""
    parse_iso_utc(probed_at_utc, "probe.probed_at_utc")
    cnt = _require_strict_int(item_count_observed, "probe.item_count_observed", lo=0, hi=MAX_CREDENTIALS_CEILING)
    probe: dict[str, Any] = {
        "schema": PROBE_SCHEMA,
        "probe_id": _check_clean_id(probe_id, "probe.probe_id"),
        "env_id": _check_clean_id(env_id, "probe.env_id"),
        "probe_mode": _check_text_req(probe_mode, "probe.probe_mode", max_len=64),
        "probed_at_utc": probed_at_utc,
        "item_count_observed": cnt,
    }
    probe["probe_seal"] = compute_probe_seal(probe)
    return probe


def _normalize_credential(
    raw: Mapping[str, Any],
    idx: int,
    policy: Mapping[str, Any],
    redacted_fields: list[str],
) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise CredentialBlastRadiusFailure("type_error", f"credentials[{idx}] must be a mapping")
    non_secret_unknown = sorted(k for k in (set(raw.keys()) - ALLOWED_CRED_INPUT_KEYS) if not _is_secret_key(k))
    if non_secret_unknown:
        raise CredentialBlastRadiusFailure("unknown_key", f"Unknown key(s) in credentials[{idx}]: {non_secret_unknown}")
    missing = sorted((REQUIRED_CRED_KEYS - {"cred_seal"}) - set(raw.keys()))
    if missing:
        raise CredentialBlastRadiusFailure("missing_field", f"credentials[{idx}] missing field(s): {missing}")
    if raw["schema"] != CREDENTIAL_SCHEMA:
        raise CredentialBlastRadiusFailure("invalid_schema", f"credentials[{idx}].schema must be {CREDENTIAL_SCHEMA!r}")

    for k in sorted(raw.keys()):
        if _is_secret_key(k):
            redacted_fields.append(f"credentials[{idx}].{k}")

    cid = _check_clean_id(raw["cred_id"], f"credentials[{idx}].cred_id")
    lbl = _check_text_req(raw["label"], f"credentials[{idx}].label", max_len=128)
    sref = _check_text_req(raw["source_ref"], f"credentials[{idx}].source_ref", max_len=128)
    rstep = _check_text_opt(raw["revocation_step"], f"credentials[{idx}].revocation_step", max_len=256)
    rowner = (
        _check_clean_id(raw["revocation_owner"], f"credentials[{idx}].revocation_owner")
        if raw["revocation_owner"] is not None
        else None
    )
    if detect_secret_shape(lbl) is not None:
        redacted_fields.append(f"credentials[{idx}].label")
        lbl = REDACTED_PLACEHOLDER
    if detect_secret_shape(sref) is not None:
        redacted_fields.append(f"credentials[{idx}].source_ref")
        sref = REDACTED_PLACEHOLDER
    if rstep is not None and detect_secret_shape(rstep) is not None:
        redacted_fields.append(f"credentials[{idx}].revocation_step")
        rstep = REDACTED_PLACEHOLDER

    k = _check_text_req(raw["kind"], f"credentials[{idx}].kind", max_len=64).lower() if raw["kind"] is not None else "unknown"
    if k not in CRED_KINDS:
        k = "unknown"
    sc = _check_text_req(raw["scope_class"], f"credentials[{idx}].scope_class", max_len=64).lower() if raw["scope_class"] is not None else "unknown"
    if sc not in SCOPE_CLASSES:
        sc = "unknown"
    sm = _check_text_req(raw["sharing_mode"], f"credentials[{idx}].sharing_mode", max_len=64).lower() if raw["sharing_mode"] is not None else "unknown"
    if sm not in SHARING_MODES:
        sm = "unknown"
    oc = _check_text_req(raw["ownership_class"], f"credentials[{idx}].ownership_class", max_len=64).lower() if raw["ownership_class"] is not None else "unknown"
    if oc not in OWNERSHIP_CLASSES:
        oc = "unknown"
    st = _check_text_req(raw["status"], f"credentials[{idx}].status", max_len=64).lower() if raw["status"] is not None else "unknown"
    if st not in CRED_STATUSES:
        st = "unknown"

    parse_iso_utc(raw["created_at_utc"], f"credentials[{idx}].created_at_utc")
    if raw["expires_at_utc"] is not None:
        parse_iso_utc(raw["expires_at_utc"], f"credentials[{idx}].expires_at_utc")
    if raw["rotated_at_utc"] is not None:
        parse_iso_utc(raw["rotated_at_utc"], f"credentials[{idx}].rotated_at_utc")

    raw_agents = raw["shared_with_agents"]
    if isinstance(raw_agents, (str, bytes)) or not isinstance(raw_agents, Sequence):
        raise CredentialBlastRadiusFailure("type_error", f"credentials[{idx}].shared_with_agents must be sequence")
    if len(raw_agents) > policy["max_agents_per_cred"]:
        raise CredentialBlastRadiusFailure("out_of_bounds", f"credentials[{idx}].shared_with_agents exceeds limit")
    agents = sorted({_check_clean_id(a, f"credentials[{idx}].shared_with_agents[]") for a in raw_agents})

    raw_surfs = raw["reachable_surfaces"]
    if isinstance(raw_surfs, (str, bytes)) or not isinstance(raw_surfs, Sequence):
        raise CredentialBlastRadiusFailure("type_error", f"credentials[{idx}].reachable_surfaces must be sequence")
    if len(raw_surfs) > policy["max_surfaces_per_cred"]:
        raise CredentialBlastRadiusFailure("out_of_bounds", f"credentials[{idx}].reachable_surfaces exceeds limit")
    surfs = sorted({_check_clean_id(s, f"credentials[{idx}].reachable_surfaces[]") for s in raw_surfs})

    decl_lbl = _check_text_opt(raw.get("declared_label"), f"credentials[{idx}].declared_label", max_len=128)
    seal = raw.get("cred_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _CRED_SEAL_RX.match(seal):
            raise CredentialBlastRadiusFailure("invalid_cred_seal", f"credentials[{idx}].cred_seal malformed")
        if compute_credential_seal(raw) != seal:
            raise CredentialBlastRadiusFailure("forged_cred_seal", f"credentials[{idx}].cred_seal mismatch")
        sealed = True

    return (
        {
            "cred_id": cid,
            "label": lbl,
            "kind": k,
            "source_ref": sref,
            "scope_class": sc,
            "sharing_mode": sm,
            "shared_with_agents": agents,
            "ownership_class": oc,
            "status": st,
            "created_at_utc": raw["created_at_utc"],
            "expires_at_utc": raw["expires_at_utc"],
            "rotated_at_utc": raw["rotated_at_utc"],
            "reachable_surfaces": surfs,
            "revocation_step": rstep,
            "revocation_owner": rowner,
            "declared_label": decl_lbl,
            "cred_seal": seal,
        },
        sealed,
    )


def _normalize_probe(raw: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    if not isinstance(raw, Mapping):
        raise CredentialBlastRadiusFailure("type_error", "absence_probe must be a mapping")
    unknown = sorted(set(raw.keys()) - ALLOWED_PROBE_INPUT_KEYS)
    if unknown:
        raise CredentialBlastRadiusFailure("unknown_key", f"Unknown key(s) in absence_probe: {unknown}")
    missing = sorted((REQUIRED_PROBE_KEYS - {"probe_seal"}) - set(raw.keys()))
    if missing:
        raise CredentialBlastRadiusFailure("missing_field", f"absence_probe missing field(s): {missing}")
    if raw["schema"] != PROBE_SCHEMA:
        raise CredentialBlastRadiusFailure("invalid_schema", f"absence_probe.schema must be {PROBE_SCHEMA!r}")
    pid = _check_clean_id(raw["probe_id"], "absence_probe.probe_id")
    eid = _check_clean_id(raw["env_id"], "absence_probe.env_id")
    pmode = _check_text_req(raw["probe_mode"], "absence_probe.probe_mode", max_len=64)
    parse_iso_utc(raw["probed_at_utc"], "absence_probe.probed_at_utc")
    cnt = _require_strict_int(raw["item_count_observed"], "absence_probe.item_count_observed", lo=0, hi=MAX_CREDENTIALS_CEILING)
    seal = raw.get("probe_seal")
    sealed = False
    if seal is not None:
        if not isinstance(seal, str) or not _PROBE_SEAL_RX.match(seal):
            raise CredentialBlastRadiusFailure("invalid_probe_seal", "absence_probe.probe_seal malformed")
        if compute_probe_seal(raw) != seal:
            raise CredentialBlastRadiusFailure("forged_probe_seal", "absence_probe.probe_seal mismatch")
        sealed = True
    return (
        {
            "probe_id": pid,
            "env_id": eid,
            "probe_mode": pmode,
            "probed_at_utc": raw["probed_at_utc"],
            "item_count_observed": cnt,
            "probe_seal": seal,
        },
        sealed,
    )


def _cred_payload_key(c: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        c["label"],
        c["kind"],
        c["source_ref"],
        c["scope_class"],
        c["sharing_mode"],
        tuple(c["shared_with_agents"]),
        c["ownership_class"],
        c["status"],
        c["created_at_utc"],
        c["expires_at_utc"],
        c["rotated_at_utc"],
        tuple(c["reachable_surfaces"]),
        c["revocation_step"],
        c["revocation_owner"],
    )


def evaluate_credential_blast_radius(
    *,
    run_id: str | None = None,
    surface: str | None = None,
    env_id: str | None = None,
    env_posture: str = "isolated_user",
    fleet_id: str | None = "fleet-gov-1",
    credentials: Sequence[Mapping[str, Any]] | None = None,
    absence_probe: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Evaluate credential blast radius, revocation readiness, loss checklist, and injection consequence."""
    eff_policy = validate_policy(policy)
    policy_hash = compute_policy_hash(eff_policy)

    eff_rid = _check_clean_id(run_id, "run_id") if run_id is not None else None
    eff_surf = _check_clean_id(surface, "surface") if surface is not None else None
    if eff_surf is not None:
        if eff_surf in DE_SCOPED_SURFACES:
            raise CredentialBlastRadiusFailure("unsupported_surface", f"Surface {eff_surf!r} is de-scoped")
        if eff_surf not in VALID_SURFACES:
            raise CredentialBlastRadiusFailure("unsupported_surface", f"Unknown surface: {eff_surf!r}")
    eff_env = _check_clean_id(env_id, "env_id") if env_id is not None else None
    eff_fleet = _check_clean_id(fleet_id, "fleet_id") if fleet_id is not None else None
    posture_raw = _check_text_req(env_posture, "env_posture", max_len=64).lower() if env_posture is not None else "unknown"
    eff_posture = posture_raw if posture_raw in ENV_POSTURES else "unknown"
    eff_lbl = _check_text_opt(declared_label, "declared_label", max_len=128)
    eff_scope = _check_text_opt(declared_scope, "declared_scope", max_len=128)

    as_of_dt = parse_iso_utc(as_of_utc, "as_of_utc") if as_of_utc is not None else None
    if as_of_dt is not None and as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        raise CredentialBlastRadiusFailure("future_timestamp", "as_of_utc exceeds current UTC time")

    reasons: list[str] = []
    contradictions: list[str] = []
    redacted_fields: list[str] = []

    if eff_rid is None:
        reasons.append("missing_run_id")
    if eff_surf is None:
        reasons.append("missing_surface")
    if eff_env is None:
        reasons.append("missing_env_id")
    if eff_fleet is None:
        reasons.append("missing_fleet_id")
    if as_of_dt is None:
        reasons.append("missing_as_of_utc")

    pw_sudo_rejected = eff_posture == "shared_user_passwordless_sudo"
    if pw_sudo_rejected:
        reasons.append("passwordless_sudo_posture_rejected")
        contradictions.append("passwordless_sudo_posture_rejected")

    # Deduplicate credentials deterministically so shuffled input yields identical report & seal.
    norm_all: list[tuple[dict[str, Any], bool]] = []
    if credentials is not None:
        if isinstance(credentials, (str, bytes)) or not isinstance(credentials, Sequence):
            raise CredentialBlastRadiusFailure("type_error", "credentials must be a sequence")
        if len(credentials) > eff_policy["max_credentials"]:
            raise CredentialBlastRadiusFailure("out_of_bounds", "credentials exceeds policy.max_credentials")
        for idx, raw_c in enumerate(credentials):
            norm_all.append(_normalize_credential(raw_c, idx, eff_policy, redacted_fields))
    else:
        reasons.append("missing_credentials")

    seen_by_id: dict[str, tuple[dict[str, Any], bool]] = {}
    dup_count = 0
    for c, sealed in sorted(norm_all, key=lambda pair: (pair[0]["cred_id"], 0 if pair[1] else 1)):
        cid = c["cred_id"]
        if cid in seen_by_id:
            prev_c, _ = seen_by_id[cid]
            if _cred_payload_key(prev_c) != _cred_payload_key(c):
                raise CredentialBlastRadiusFailure("duplicate_cred_conflict", f"Duplicate cred_id {cid!r} conflicts")
            dup_count += 1
        else:
            seen_by_id[cid] = (c, sealed)
    if dup_count > 0:
        reasons.append("duplicate_credentials_present")

    distinct_creds = [seen_by_id[cid] for cid in sorted(seen_by_id.keys())]

    probe_info: dict[str, Any] | None = None
    probe_sealed = False
    probe_valid_empty = False
    if absence_probe is not None:
        probe_info, probe_sealed = _normalize_probe(absence_probe)
        if not probe_sealed:
            reasons.append("unsealed_absence_probe")
        elif as_of_dt is not None:
            pr_dt = parse_iso_utc(probe_info["probed_at_utc"], "absence_probe.probed_at_utc")
            if (pr_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise CredentialBlastRadiusFailure("future_timestamp", "absence_probe.probed_at_utc exceeds as_of_utc")
            if (as_of_dt - pr_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                reasons.append("stale_absence_probe")
            elif eff_env is not None and probe_info["env_id"] == eff_env and probe_info["item_count_observed"] == 0:
                probe_valid_empty = True
            else:
                reasons.append("absence_probe_mismatch")

    redacted_fields_sorted = sorted(set(redacted_fields))
    secret_detected = bool(redacted_fields_sorted)
    if secret_detected:
        reasons.append("secret_value_redacted_by_shape")

    fleet_scope_claim = is_fleet_whole_scope(eff_scope)
    if fleet_scope_claim:
        contradictions.append("subset_presented_as_fleet_whole")
        reasons.append("subset_presented_as_fleet_whole")

    # Per-credential audit, blast flags, and loss checklist.
    audits: list[dict[str, Any]] = []
    loss_checklist: list[dict[str, Any]] = []
    active_cnt = revoked_cnt = personal_cnt = shared_cnt = high_scope_cnt = 0
    unknown_attr_cnt = expired_active_cnt = missing_rev_cnt = unsealed_cnt = 0
    reachable_union: set[str] = set()
    compromisable_ids: list[str] = []
    personal_ids: list[str] = []
    shared_ids: list[str] = []
    high_scope_ids: list[str] = []
    unknown_ids: list[str] = []
    expired_active_ids: list[str] = []
    is_stale = False

    for c, sealed in distinct_creds:
        cid = c["cred_id"]
        flags: list[str] = []
        if not sealed:
            unsealed_cnt += 1
            flags.append("unsealed_credential")

        if as_of_dt is not None:
            cr_dt = parse_iso_utc(c["created_at_utc"], f"{cid}.created_at_utc")
            if (cr_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                raise CredentialBlastRadiusFailure("future_timestamp", f"{cid}.created_at_utc exceeds as_of_utc")
            if (as_of_dt - cr_dt).total_seconds() > eff_policy["max_record_age_seconds"]:
                is_stale = True
                flags.append("stale_record")
            if c["rotated_at_utc"] is not None:
                rot_dt = parse_iso_utc(c["rotated_at_utc"], f"{cid}.rotated_at_utc")
                if (rot_dt - as_of_dt).total_seconds() > MAX_FUTURE_SKEW_SECONDS:
                    raise CredentialBlastRadiusFailure("future_timestamp", f"{cid}.rotated_at_utc exceeds as_of_utc")

        # Effective ownership: shape overrides "dedicated" label!
        eff_own = c["ownership_class"]
        personal_shape = (c["kind"] in PERSONAL_KINDS) or bool(_PERSONAL_SHAPE_RX.search(c["label"])) or bool(_PERSONAL_SHAPE_RX.search(c["source_ref"]))
        if personal_shape:
            if c["ownership_class"] == "dedicated":
                contradictions.append(f"ownership_dedicated_contradicts_personal_shape:{cid}")
            eff_own = "personal"

        # Effective sharing: multiple agents overrides "per_agent" label!
        eff_share = c["sharing_mode"]
        if len(c["shared_with_agents"]) >= 2:
            if c["sharing_mode"] == "per_agent":
                contradictions.append(f"sharing_per_agent_contradicts_multi_agent:{cid}")
            eff_share = "shared_across_agents"

        # Effective scope: high-risk reachable surfaces override narrow/moderate labels!
        eff_scope_cls = c["scope_class"]
        high_risk_surfs = [s for s in c["reachable_surfaces"] if is_high_risk_surface(s)]
        if high_risk_surfs:
            if eff_scope_cls not in HIGH_SCOPE_CLASSES:
                if c["scope_class"] in ("narrow", "moderate"):
                    contradictions.append(f"scope_{c['scope_class']}_contradicts_high_risk_surface:{cid}")
                eff_scope_cls = "high"

        # Effective expiry status.
        if c["expires_at_utc"] is None:
            exp_status = "unknown"
        elif as_of_dt is None:
            exp_status = "unknown"
        else:
            ex_dt = parse_iso_utc(c["expires_at_utc"], f"{cid}.expires_at_utc")
            if as_of_dt > ex_dt:
                exp_status = "expired"
            elif (ex_dt - as_of_dt).total_seconds() <= eff_policy["expiring_soon_window_seconds"]:
                exp_status = "expiring_soon"
            else:
                exp_status = "active"

        is_inactive = c["status"] in ("revoked", "disabled")
        raw_rev_declared = bool(c["revocation_step"])
        vague_rev = raw_rev_declared and _is_vague_revocation_step(c["revocation_step"])
        self_agent_owner = bool(
            c["revocation_owner"]
            and c["revocation_owner"].lower() in {a.lower() for a in c["shared_with_agents"]}
        )
        rev_declared = raw_rev_declared and not vague_rev and not self_agent_owner
        if is_inactive:
            revoked_cnt += 1
        else:
            active_cnt += 1
            compromisable_ids.append(cid)
            reachable_union.update(c["reachable_surfaces"])
            if high_risk_surfs:
                flags.append("high_risk_reachable_surface")
            if eff_own == "personal":
                personal_cnt += 1
                personal_ids.append(cid)
                flags.append("personal_credential_in_agent_env")
            if eff_share == "shared_across_agents":
                shared_cnt += 1
                shared_ids.append(cid)
                flags.append("shared_across_agents")
            if eff_scope_cls in HIGH_SCOPE_CLASSES:
                high_scope_cnt += 1
                high_scope_ids.append(cid)
                flags.append("high_scope_credential")
            if exp_status == "expired" and c["status"] == "active":
                expired_active_cnt += 1
                expired_active_ids.append(cid)
                flags.append("expired_credential_listed_active")
                contradictions.append(f"expired_credential_listed_active:{cid}")
            if "unknown" in (eff_own, eff_share, eff_scope_cls, exp_status, c["status"]):
                unknown_attr_cnt += 1
                unknown_ids.append(cid)
                flags.append("unknown_credential_attribute")
            if vague_rev:
                flags.append("vague_revocation_step")
                contradictions.append(f"vague_revocation_step:{cid}")
            if self_agent_owner:
                flags.append("self_agent_revocation_owner")
                contradictions.append(f"self_agent_revocation_owner:{cid}")
            if not rev_declared:
                missing_rev_cnt += 1
                flags.append("missing_revocation_step")
            # Per-credential favourable label contradiction.
            if c["declared_label"] is not None and _norm_key(c["declared_label"]) in FAVOURABLE_LABELS and flags:
                contradictions.append(f"cred_label_{_norm_key(c['declared_label'])}_contradicts_shape:{cid}")

        audits.append(
            {
                "cred_id": cid,
                "label": c["label"],
                "effective_scope_class": eff_scope_cls,
                "effective_sharing_mode": eff_share,
                "effective_ownership_class": eff_own,
                "expiry_status": exp_status,
                "status": c["status"],
                "revocation_declared": rev_declared,
                "cred_sealed": sealed,
                "blast_flags": sorted(set(flags)),
            }
        )

        if is_inactive:
            prio, lstat = "low", "already_revoked"
        elif eff_own == "personal" or eff_scope_cls in HIGH_SCOPE_CLASSES or eff_share == "shared_across_agents":
            prio = "critical"
            lstat = "step_declared" if rev_declared else "missing_revocation_step"
        elif not rev_declared or "unknown" in (eff_own, eff_share, eff_scope_cls, exp_status):
            prio = "high"
            lstat = "step_declared" if rev_declared else "missing_revocation_step"
        else:
            prio = "normal"
            lstat = "step_declared"

        loss_checklist.append(
            {
                "cred_id": cid,
                "label": c["label"],
                "revocation_declared": rev_declared,
                "revocation_step": c["revocation_step"],
                "revocation_owner": c["revocation_owner"],
                "priority": prio,
                "status": lstat,
            }
        )

    if is_stale:
        reasons.append("stale_record")
    if unsealed_cnt > 0:
        reasons.append("unsealed_credentials_present")
    if missing_rev_cnt > 0:
        reasons.append("missing_revocation_steps")
    if personal_cnt > 0:
        reasons.append("personal_credential_in_agent_env")
    if shared_cnt > 0:
        reasons.append("shared_credentials_across_agents")
    if high_scope_cnt > 0:
        reasons.append("high_scope_credentials_present")
    if expired_active_cnt > 0:
        reasons.append("expired_credentials_listed_active")
    if unknown_attr_cnt > 0:
        reasons.append("unknown_credential_attributes")

    blast_elevated = bool(pw_sudo_rejected or personal_cnt > 0 or shared_cnt > 0 or high_scope_cnt > 0 or expired_active_cnt > 0)
    revocation_ready = bool(distinct_creds and missing_rev_cnt == 0 and unsealed_cnt == 0)

    # Verdict strictly from shape (never caller labels).
    missing_core_ctx = eff_rid is None or eff_surf is None or eff_env is None or eff_fleet is None or as_of_dt is None
    if secret_detected or pw_sudo_rejected or fleet_scope_claim:
        verdict = "blocked_secret_leak"
        claim_blocked = True
    elif not distinct_creds:
        if credentials is not None and probe_valid_empty and not missing_core_ctx:
            verdict = "empty_probed_claim"
            claim_blocked = True  # absence_claimable stays False!
        else:
            verdict = "unknown_empty_inventory"
            claim_blocked = True
            if "empty_inventory" not in reasons:
                reasons.append("empty_inventory")
    elif blast_elevated:
        verdict = "elevated_blast_radius"
        claim_blocked = True
    elif missing_core_ctx or is_stale or missing_rev_cnt > 0 or unsealed_cnt > 0 or unknown_attr_cnt > 0 or dup_count > 0 or eff_posture == "unknown":
        verdict = "incomplete_revocation"
        claim_blocked = True
    else:
        verdict = "bounded_revocable"
        claim_blocked = False

    if eff_lbl is not None and _norm_key(eff_lbl) in FAVOURABLE_LABELS and verdict != "bounded_revocable":
        contradictions.append(f"favourable_label_{_norm_key(eff_lbl)}_contradicts_{verdict}")

    inj_consequence = {
        "env_id": eff_env or "unknown",
        "compromisable_cred_ids": sorted(compromisable_ids),
        "reachable_surfaces": sorted(reachable_union),
        "personal_cred_ids": sorted(personal_ids),
        "shared_cred_ids": sorted(shared_ids),
        "high_scope_cred_ids": sorted(high_scope_ids),
        "unknown_cred_ids": sorted(unknown_ids),
        "expired_active_cred_ids": sorted(expired_active_ids),
        "summary": (
            f"Content-driven prompt injection in {eff_env or 'unknown'} could reach "
            f"{len(reachable_union)} declared surface(s) via {len(compromisable_ids)} active credential(s) "
            f"(personal={len(personal_ids)}, shared={len(shared_ids)}, high_scope={len(high_scope_ids)}, "
            f"unknown={len(unknown_ids)}, expired_active={len(expired_active_ids)}, "
            f"passwordless_sudo_rejected={str(pw_sudo_rejected).lower()}). absence_claimable=false."
        ),
        "absence_claimable": False,
    }

    denom = {
        "total_input_credential_count": len(norm_all),
        "distinct_credential_count": len(distinct_creds),
        "duplicate_credential_count": dup_count,
        "dropped_credential_count": 0,
        "active_credential_count": active_cnt,
        "revoked_credential_count": revoked_cnt,
        "personal_credential_count": personal_cnt,
        "shared_credential_count": shared_cnt,
        "high_scope_credential_count": high_scope_cnt,
        "unknown_attribute_credential_count": unknown_attr_cnt,
        "expired_active_credential_count": expired_active_cnt,
        "missing_revocation_count": missing_rev_cnt,
        "unsealed_credential_count": unsealed_cnt,
        "loss_checklist_count": len(loss_checklist),
        "redacted_secret_field_count": len(redacted_fields_sorted),
    }

    report: dict[str, Any] = {
        "schema": EVALUATION_SCHEMA,
        "run_id": eff_rid or "unnamed-run",
        "surface": eff_surf or "unknown",
        "env_id": eff_env or "unknown",
        "env_posture": eff_posture,
        "fleet_id": eff_fleet or "unknown",
        "as_of_utc": as_of_utc,
        "policy": eff_policy,
        "policy_hash": policy_hash,
        "verdict": verdict,
        "claim_blocked": claim_blocked,
        "blast_radius_elevated": blast_elevated,
        "revocation_ready": revocation_ready,
        "secret_value_detected": secret_detected,
        "redacted_fields": redacted_fields_sorted,
        "absence_probe_present": probe_info is not None,
        "absence_probe_seal": probe_info["probe_seal"] if probe_info is not None else None,
        "passwordless_sudo_rejected": pw_sudo_rejected,
        "injection_consequence": inj_consequence,
        "loss_checklist": loss_checklist,
        "credential_audits": audits,
        "denominator": denom,
        "declared_label": eff_lbl,
        "declared_scope": eff_scope,
        "fleet_wide_verified": False,
        "reasons": sorted(set(reasons)),
        "contradictions": sorted(set(contradictions)),
        "label_contradicts_shape": bool(contradictions),
        "wired_surfaces": list(WIRED_SURFACES),
        "de_scoped_surfaces": list(DE_SCOPED_SURFACES),
        "unwired_surfaces_status": {s: "unknown" for s in DE_SCOPED_SURFACES},
        "limitations": list(CREDENTIAL_BLAST_RADIUS_LIMITATIONS),
        "seals_are_unkeyed_tamper_evidence": True,
        "records_are_claims_not_attestation": True,
        "absence_claimable": False,
    }
    report["evaluation_seal"] = compute_evaluation_seal(report)
    return report


def _verify_report_internal_consistency(report: Mapping[str, Any]) -> None:
    """No-source cross-check of seal, policy, denominator, audits, loss checklist, secrets, and invariants."""
    if not isinstance(report, Mapping):
        raise CredentialBlastRadiusFailure("type_error", "report must be a mapping")
    unknown = sorted(set(report.keys()) - REQUIRED_EVALUATION_KEYS)
    if unknown:
        raise CredentialBlastRadiusFailure("unknown_key", f"Unknown key(s) in report: {unknown}")
    missing = sorted(REQUIRED_EVALUATION_KEYS - set(report.keys()))
    if missing:
        raise CredentialBlastRadiusFailure("missing_report_fields", f"Evaluation report missing field(s): {missing}")
    if report["schema"] != EVALUATION_SCHEMA:
        raise CredentialBlastRadiusFailure("invalid_schema", f"Expected {EVALUATION_SCHEMA!r}")

    for must_false in ("absence_claimable", "fleet_wide_verified"):
        if report[must_false] is not False:
            raise CredentialBlastRadiusFailure("invariant_violation", f"report.{must_false} must be strictly false")
    for must_true in ("seals_are_unkeyed_tamper_evidence", "records_are_claims_not_attestation"):
        if report[must_true] is not True:
            raise CredentialBlastRadiusFailure("invariant_violation", f"report.{must_true} must be strictly true")

    seal = report["evaluation_seal"]
    if not isinstance(seal, str) or not _EVAL_SEAL_RX.match(seal):
        raise CredentialBlastRadiusFailure("invalid_evaluation_seal", "evaluation_seal missing or malformed")
    if compute_evaluation_seal(report) != seal:
        raise CredentialBlastRadiusFailure("forged_evaluation_seal", "evaluation_seal mismatch against canonical body")

    if report["policy"] is None:
        raise CredentialBlastRadiusFailure("null_policy_field", "report.policy cannot be null")
    eff_policy = validate_policy(report["policy"])
    if report["policy_hash"] != compute_policy_hash(eff_policy):
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "policy_hash disagrees with policy")

    if report["wired_surfaces"] != list(WIRED_SURFACES):
        raise CredentialBlastRadiusFailure("missing_report_fields", "report.wired_surfaces mismatch")
    if report["de_scoped_surfaces"] != list(DE_SCOPED_SURFACES):
        raise CredentialBlastRadiusFailure("missing_report_fields", "report.de_scoped_surfaces mismatch")
    if report["unwired_surfaces_status"] != {s: "unknown" for s in DE_SCOPED_SURFACES}:
        raise CredentialBlastRadiusFailure("missing_report_fields", "report.unwired_surfaces_status mismatch")
    if not isinstance(report["limitations"], list) or not report["limitations"]:
        raise CredentialBlastRadiusFailure("missing_report_fields", "report.limitations must be non-empty list")

    verdict = report["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise CredentialBlastRadiusFailure("invalid_verdict", f"Invalid verdict: {verdict!r}")
    for bf in ("claim_blocked", "blast_radius_elevated", "revocation_ready", "secret_value_detected", "absence_probe_present", "passwordless_sudo_rejected", "label_contradicts_shape"):
        if not isinstance(report[bf], bool):
            raise CredentialBlastRadiusFailure("type_error", f"report.{bf} must be strict bool")

    if report["surface"] in DE_SCOPED_SURFACES:
        raise CredentialBlastRadiusFailure("unsupported_surface", f"de-scoped surface {report['surface']!r}")
    if report["surface"] not in VALID_SURFACES:
        if report["surface"] != "unknown" or verdict == "bounded_revocable" or "missing_surface" not in report["reasons"]:
            raise CredentialBlastRadiusFailure("unsupported_surface", f"invalid surface: {report['surface']!r}")

    if report["as_of_utc"] is not None:
        as_of_dt = parse_iso_utc(report["as_of_utc"], "report.as_of_utc")
        if as_of_dt > datetime.now(timezone.utc) + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            raise CredentialBlastRadiusFailure("future_timestamp", "report.as_of_utc exceeds current UTC time")

    denom = report["denominator"]
    if not isinstance(denom, Mapping) or set(denom.keys()) != REQUIRED_DENOMINATOR_KEYS:
        raise CredentialBlastRadiusFailure("missing_report_fields", "report.denominator missing/unknown keys")
    for dk, dv in denom.items():
        _require_strict_int(dv, f"denominator.{dk}", lo=0)
    if denom["dropped_credential_count"] != 0:
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "dropped_credential_count must be 0")
    if denom["total_input_credential_count"] != denom["distinct_credential_count"] + denom["duplicate_credential_count"]:
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "total_input_credential_count mismatch")
    if denom["distinct_credential_count"] != denom["active_credential_count"] + denom["revoked_credential_count"]:
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "active + revoked != distinct_credential_count")
    if denom["loss_checklist_count"] != denom["distinct_credential_count"]:
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "loss_checklist_count must equal distinct_credential_count")

    audits = report["credential_audits"]
    checklist = report["loss_checklist"]
    if not isinstance(audits, list) or len(audits) != denom["distinct_credential_count"]:
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "credential_audits length mismatch")
    if not isinstance(checklist, list) or len(checklist) != denom["loss_checklist_count"]:
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "loss_checklist length mismatch")

    d_active = d_rev = d_pers = d_shar = d_high = d_unk = d_exp = d_mrev = d_uns = 0
    for aa in audits:
        if not isinstance(aa, Mapping) or set(aa.keys()) != REQUIRED_CRED_AUDIT_KEYS:
            raise CredentialBlastRadiusFailure("missing_report_fields", "invalid credential_audits entry")
        if detect_secret_shape(str(aa["label"])) is not None:
            raise CredentialBlastRadiusFailure("secret_value_in_record", "unredacted secret shape in credential_audits.label")
        if not aa["cred_sealed"]:
            d_uns += 1
        if aa["status"] in ("revoked", "disabled"):
            d_rev += 1
        else:
            d_active += 1
            if aa["effective_ownership_class"] == "personal":
                d_pers += 1
            if aa["effective_sharing_mode"] == "shared_across_agents":
                d_shar += 1
            if aa["effective_scope_class"] in HIGH_SCOPE_CLASSES:
                d_high += 1
            if aa["expiry_status"] == "expired" and aa["status"] == "active":
                d_exp += 1
            if "unknown" in (aa["effective_ownership_class"], aa["effective_sharing_mode"], aa["effective_scope_class"], aa["expiry_status"], aa["status"]):
                d_unk += 1
            if not aa["revocation_declared"]:
                d_mrev += 1

    for name, got, exp in (
        ("active_credential_count", denom["active_credential_count"], d_active),
        ("revoked_credential_count", denom["revoked_credential_count"], d_rev),
        ("personal_credential_count", denom["personal_credential_count"], d_pers),
        ("shared_credential_count", denom["shared_credential_count"], d_shar),
        ("high_scope_credential_count", denom["high_scope_credential_count"], d_high),
        ("unknown_attribute_credential_count", denom["unknown_attribute_credential_count"], d_unk),
        ("expired_active_credential_count", denom["expired_active_credential_count"], d_exp),
        ("missing_revocation_count", denom["missing_revocation_count"], d_mrev),
        ("unsealed_credential_count", denom["unsealed_credential_count"], d_uns),
    ):
        if got != exp:
            raise CredentialBlastRadiusFailure("rederivation_mismatch", f"denominator.{name} ({got}) != audits ({exp})")

    for li in checklist:
        if not isinstance(li, Mapping) or set(li.keys()) != REQUIRED_LOSS_ITEM_KEYS:
            raise CredentialBlastRadiusFailure("missing_report_fields", "invalid loss_checklist entry")
        if detect_secret_shape(str(li["label"])) is not None or (li["revocation_step"] is not None and detect_secret_shape(str(li["revocation_step"])) is not None):
            raise CredentialBlastRadiusFailure("secret_value_in_record", "unredacted secret shape in loss_checklist")

    inj = report["injection_consequence"]
    if not isinstance(inj, Mapping) or inj.get("absence_claimable") is not False:
        raise CredentialBlastRadiusFailure("invariant_violation", "injection_consequence.absence_claimable must be false")

    if report["secret_value_detected"] is not bool(report["redacted_fields"]):
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "secret_value_detected disagrees with redacted_fields")
    if denom["redacted_secret_field_count"] != len(report["redacted_fields"]):
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "redacted_secret_field_count mismatch")
    if not report["secret_value_detected"] and any(REDACTED_PLACEHOLDER in str(aa["label"]) for aa in audits):
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "REDACTED_PLACEHOLDER present with secret_value_detected=false")

    if report["label_contradicts_shape"] is not bool(report["contradictions"]):
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "label_contradicts_shape disagrees with contradictions")
    if is_fleet_whole_scope(report["declared_scope"]) and "subset_presented_as_fleet_whole" not in report["contradictions"]:
        raise CredentialBlastRadiusFailure("rederivation_mismatch", "dropped subset_presented_as_fleet_whole contradiction")
    decl_lbl = report["declared_label"]
    if isinstance(decl_lbl, str) and _norm_key(decl_lbl) in FAVOURABLE_LABELS and verdict != "bounded_revocable":
        exp_c = f"favourable_label_{_norm_key(decl_lbl)}_contradicts_{verdict}"
        if exp_c not in report["contradictions"]:
            raise CredentialBlastRadiusFailure("rederivation_mismatch", f"dropped label contradiction {exp_c!r}")

    if verdict == "bounded_revocable":
        if (
            report["claim_blocked"] is not False
            or report["blast_radius_elevated"] is not False
            or report["revocation_ready"] is not True
            or report["secret_value_detected"] is not False
            or report["passwordless_sudo_rejected"] is not False
            or d_active + d_rev == 0
            or d_pers > 0
            or d_shar > 0
            or d_high > 0
            or d_exp > 0
            or d_unk > 0
            or d_mrev > 0
            or d_uns > 0
            or denom["duplicate_credential_count"] > 0
        ):
            raise CredentialBlastRadiusFailure("rederivation_mismatch", "bounded_revocable invariants violated")
    elif report["claim_blocked"] is not True:
        raise CredentialBlastRadiusFailure("rederivation_mismatch", f"non-bounded verdict {verdict!r} must set claim_blocked=true")


def verify_credential_blast_radius(
    report: Mapping[str, Any],
    *,
    run_id: str | None = None,
    surface: str | None = None,
    env_id: str | None = None,
    env_posture: str = "isolated_user",
    fleet_id: str | None = None,
    credentials: Sequence[Mapping[str, Any]] | None = None,
    absence_probe: Mapping[str, Any] | None = None,
    as_of_utc: str | None = None,
    policy: Mapping[str, Any] | None = None,
    declared_label: str | None = None,
    declared_scope: str | None = None,
) -> dict[str, Any]:
    """Verify seal, no-source audit/denominator cross-checks, replay bindings, and source re-derivation."""
    _verify_report_internal_consistency(report)
    source_supplied = credentials is not None or absence_probe is not None
    if not source_supplied:
        for field, expected in (("run_id", run_id), ("surface", surface), ("env_id", env_id), ("fleet_id", fleet_id), ("as_of_utc", as_of_utc)):
            if expected is not None and report[field] != expected:
                raise CredentialBlastRadiusFailure("replay_mismatch", f"{field} mismatch: {report[field]!r} != {expected!r}")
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

    rederived = evaluate_credential_blast_radius(
        run_id=run_id,
        surface=surface if surface is not None else "generic_fixture",
        env_id=env_id,
        env_posture=env_posture,
        fleet_id=fleet_id if fleet_id is not None else "fleet-gov-1",
        credentials=credentials,
        absence_probe=absence_probe,
        as_of_utc=as_of_utc,
        policy=policy,
        declared_label=declared_label,
        declared_scope=declared_scope,
    )
    if rederived["evaluation_seal"] != report["evaluation_seal"] or rederived != dict(report):
        raise CredentialBlastRadiusFailure(
            "rederivation_mismatch",
            "Supplied/re-sealed report disagrees with re-derived verdicts/counts/checklist from source records",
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
            raise CredentialBlastRadiusFailure("type_error", "verify_source must be a mapping")
        verify_credential_blast_radius(report, **verify_source)
        return "source_rederived"
    _verify_report_internal_consistency(report)
    return "seal_and_shape_only_not_source_rederived"


def export_credential_blast_radius_kg_triples(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify seal + invariants (and source re-derivation when supplied) before exporting KG triples."""
    export_verification = _verify_for_export(report, verify_source=verify_source)
    subj = f"cred_blast:{report['run_id']}"
    triples: list[dict[str, str]] = []

    def _add(s: str, p: str, o: str) -> None:
        triples.append({"subject": s, "predicate": p, "object": o})

    _add(subj, "cbr_run_id", str(report["run_id"]))
    _add(subj, "cbr_surface", str(report["surface"]))
    _add(subj, "cbr_env_id", str(report["env_id"]))
    _add(subj, "cbr_env_posture", str(report["env_posture"]))
    _add(subj, "cbr_verdict", str(report["verdict"]))
    _add(subj, "cbr_claim_blocked", str(bool(report["claim_blocked"])).lower())
    _add(subj, "cbr_blast_radius_elevated", str(bool(report["blast_radius_elevated"])).lower())
    _add(subj, "cbr_revocation_ready", str(bool(report["revocation_ready"])).lower())
    _add(subj, "cbr_secret_value_detected", str(bool(report["secret_value_detected"])).lower())
    _add(subj, "cbr_passwordless_sudo_rejected", str(bool(report["passwordless_sudo_rejected"])).lower())
    _add(subj, "cbr_fleet_wide_verified", "false")
    d = report["denominator"]
    for k in sorted(d.keys()):
        _add(subj, f"cbr_{k}", str(d[k]))
    for c in report["contradictions"]:
        _add(subj, "cbr_contradiction", str(c))
    _add(subj, "cbr_label_contradicts_shape", str(bool(report["label_contradicts_shape"])).lower())
    _add(subj, "cbr_export_verification", export_verification)
    _add(subj, "cbr_absence_claimable", "false")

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
        "env_id": report["env_id"],
        "evaluation_seal": report["evaluation_seal"],
        "verdict": report["verdict"],
        "claim_blocked": report["claim_blocked"],
        "blast_radius_elevated": report["blast_radius_elevated"],
        "revocation_ready": report["revocation_ready"],
        "secret_value_detected": report["secret_value_detected"],
        "passwordless_sudo_rejected": report["passwordless_sudo_rejected"],
        "denominator": dict(report["denominator"]),
        "contradictions": list(report["contradictions"]),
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
    proj["passwordless_sudo_allowed"] = False
    proj["shared_user_sandbox_claimed"] = False
    return proj


def project_to_injection_shield(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="injection_shield", verify_source=verify_source)
    proj["injection_consequence"] = dict(report["injection_consequence"])
    return proj


def project_to_policy_compile(
    report: Mapping[str, Any],
    *,
    verify_source: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proj = _base_projection(report, surface_name="policy_compile", verify_source=verify_source)
    proj["policy_hash"] = report["policy_hash"]
    proj["unknown_scope_is_narrow"] = False
    return proj
