"""Raw session recall core — deterministic parse -> chunk -> index, zero summarization at ingest.

Concept mined from ``huggingface/funes`` (trending-shortlist-2026-12-26 #5):
- Independent pure-stdlib implementation; no code copied, no new dependencies,
  no embeddings, no LLM summarization at ingest.
- Declared-roots / CDC-lite ingest pattern (reusing ``_compose.root_watch``).
- Exact-term literal inverted index + typed filters, reproducible index digest.
- Recall returns verbatim original passages with provenance (executor claim,
  session id, turn index, timestamp or unknown) and same-session surrounding turns.
- Distinct surfaces & verdicts:
  * Internal recall boundary (``internal_declared_boundary``): returns verbatim
    passages with secret-scan flags attached (never silently redacted).
  * External export boundary (``external_export_boundary``): fail-closed
    secret-scan gate holds back any flagged block WHOLE, never redacts-and-ships,
    and holds ALL blocks on scan error or timeout.
- KG export emits session/turn references and digests ONLY — never passage text.
- Tamper-evident seals (``srdg:``, ``srix:``, ``srsl:``, ``srrs:``, ``srex:``) are
  UNKEYED SHA-256 checksums, not keyed cryptographic signatures. Verifiers
  re-derive passages and provenance directly from the corpus/index and reject
  disagreements including re-sealed forgeries.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
from typing import Any
import unicodedata

from .root_watch import diff_root_snapshots, snapshot_root

TURN_SCHEMA = "session_recall.turn/1"
CORPUS_SCHEMA = "session_recall.corpus/1"
INDEX_SCHEMA = "session_recall.index/1"
QUERY_SCHEMA = "session_recall.query/1"
RESULT_SCHEMA = "session_recall.result/1"
EXPORT_SCHEMA = "session_recall.export/1"
POLICY_SCHEMA = "session_recall.policy/1"
KG_TRIPLES_SCHEMA = "mem_core.kg_triples/1"
PATCHBAY_HANDOFF_SCHEMA = "session_recall.patchbay_handoff/1"
PROMOTION_EVIDENCE_SCHEMA = "session_recall.promotion_evidence/1"

DIGEST_PREFIX_PASSAGE = "srdg:"
DIGEST_PREFIX_INDEX = "srix:"
SEAL_PREFIX_INDEX = "srsl:"
SEAL_PREFIX_RESULT = "srrs:"
SEAL_PREFIX_EXPORT = "srex:"
SEAL_PREFIX_CORPUS = "srcp:"

INTERNAL_BOUNDARY = "internal_declared_boundary"
EXTERNAL_BOUNDARY = "external_export_boundary"

RANKING_METHOD = "exact_term_frequency_with_field_structure"
QUERY_MODE = "exact_term_literal"
UNICODE_POLICY = "nfc_casefold_exact_no_homoglyph_folding"
EXECUTOR_TRUST_CLASS = "recorded_claim_not_attestation"
SCAN_SCOPE_LIMIT = (
    "stdlib_regex_plus_metadata_keys_plus_immediate_adjacent_turn_join; "
    "base64/hex/rot13/arbitrary_spaced_or_multi_hop_split_secrets_not_exhaustively_detected"
)

DEFAULT_MAX_FILES = 2_000
MAX_FILES_CEILING = 10_000
DEFAULT_MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES_CEILING = 128 * 1024 * 1024
DEFAULT_MAX_TURN_BYTES = 65_536
MAX_TURN_BYTES_CEILING = 262_144
DEFAULT_MAX_TURNS_PER_SESSION = 5_000
MAX_TURNS_PER_SESSION_CEILING = 20_000
DEFAULT_MAX_TURN_INDEX = 1_000_000
MAX_TURN_INDEX_CEILING = 10_000_000
DEFAULT_MAX_QUERY_LIMIT = 50
MAX_QUERY_LIMIT_CEILING = 200
DEFAULT_MAX_CONTEXT_TURNS = 5
MAX_CONTEXT_TURNS_CEILING = 20
DEFAULT_SCAN_TIMEOUT_SECONDS = 2.0
MAX_SCAN_TIMEOUT_CEILING_SECONDS = 10.0

SESSION_RECALL_LIMITATIONS: tuple[str, ...] = (
    "Exact-term literal retrieval only (no semantic or embedding recall; embeddings require a separate dependency approval).",
    "No summarization at ingest: passages are stored and recalled verbatim; oversize turns/sessions are counted skipped, never truncated.",
    "no_hits never proves a topic was never discussed (absence_claimable is always false).",
    f"Secret-scan gate scope: {SCAN_SCOPE_LIMIT}; held_absence_claimable is always false.",
    "Unkeyed SHA-256 seals (srdg:/srcp:/srix:/srsl:/srrs:/srex:) provide tamper-evidence against accidental edits, not keyed cryptographic signatures; verify_recall_result re-derives passages from the index/corpus.",
    "Executor labels, session labels (clean/public/verified), and timestamps are recorded claims, not cryptographic attestation.",
    "Unicode handling uses NFC normalization and casefold without homoglyph/confusable folding.",
    "KG export carries session/turn references and digests only, never passage text by default.",
    "Patchbay/memory-promotion interplay passes recalled passages as inert evidence only; promotion still requires existing grove A/B CI gates.",
)

DEFAULT_POLICY: dict[str, Any] = {
    "max_files": DEFAULT_MAX_FILES,
    "max_total_bytes": DEFAULT_MAX_TOTAL_BYTES,
    "max_turn_bytes": DEFAULT_MAX_TURN_BYTES,
    "max_turns_per_session": DEFAULT_MAX_TURNS_PER_SESSION,
    "max_turn_index": DEFAULT_MAX_TURN_INDEX,
    "max_query_limit": DEFAULT_MAX_QUERY_LIMIT,
    "max_context_turns": DEFAULT_MAX_CONTEXT_TURNS,
    "scan_timeout_seconds": DEFAULT_SCAN_TIMEOUT_SECONDS,
}

ALLOWED_POLICY_KEYS = frozenset(DEFAULT_POLICY) | {"schema"}
ALLOWED_ROOT_KEYS = frozenset({"root_id", "path", "trust_state", "quarantined", "quarantine_reason", "max_files", "max_bytes"})
ALLOWED_QUERY_KEYS = frozenset(
    {
        "schema",
        "query",
        "filters",
        "limit",
        "context_before",
        "context_after",
    }
)
ALLOWED_FILTER_KEYS = frozenset({"executor", "session_id", "date_from", "date_to", "role"})
ALLOWED_EXPORT_OPTIONS_KEYS = frozenset({"export_id", "purpose", "destination_boundary"})
ALLOWED_INGEST_OPTIONS_KEYS = frozenset({"policy", "corpus_id"})

_TRUSTED_STATES = frozenset({"local_trusted", "workspace_or_trusted_root", "trusted"})
_SESSION_EXTS = frozenset({".json", ".jsonl"})

# Exact-term tokenizer: Unicode word characters (letters, digits, underscore).
# Regex/glob metacharacters in queries are NEVER compiled as regex/glob; whitespace
# chunks containing metacharacters are matched literally and never stripped into sub-tokens.
_TOKEN_RX = re.compile(r"\w+", re.UNICODE)
_REGEX_GLOB_META_RX = re.compile(r"[\[\]\(\)\{\}\*\?\^\$\|\\+]")

# Secret-key substrings aligned with portal_core.connections._SECRET_KEY_SUBSTRINGS
# (no cross-import into harness.* inside _compose/).
_SECRET_KEY_SUBSTRINGS: tuple[str, ...] = (
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "pwd",
    "api_key",
    "apikey",
    "private_key",
    "privatekey",
    "signing_key",
    "encryption_key",
    "ssh_key",
    "master_key",
    "authkey",
    "auth_key",
    "xauth",
    "x_auth",
    "cookie",
    "otp",
    "dsn",
    "connection_string",
    "database_url",
    "cert_pem",
    "credential",
    "authorization",
    "access_key",
    "bearer",
)
_SECRET_KEY_COMPACT: tuple[str, ...] = tuple(
    dict.fromkeys(re.sub(r"[^a-z0-9]+", "", s.lower()) for s in _SECRET_KEY_SUBSTRINGS)
)
_BARE_AUTH_KEY_RX = re.compile(r"(?:^|[_-])(?:auth|jwt)(?:$|[_-])")

# Secret value patterns (pure stdlib regex; fail-closed on detected class).
_SECRET_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("api_sk_token", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("private_key_pem", re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-+/=]{16,}")),
    ("uri_credential", re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    (
        "secret_assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token|"
            r"private[_-]?key|client[_-]?secret|signing[_-]?key)\s*[:=]\s*['\"]?[A-Za-z0-9._\-+/=]{8,}['\"]?"
        ),
    ),
)

_HEX64_RX = re.compile(r"^[0-9a-f]{64}$")


class SessionRecallFailure(ValueError):
    """Typed fail-closed error raised by raw session recall operations."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256_hex(data: str | bytes) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _passage_digest(text: str) -> str:
    return DIGEST_PREFIX_PASSAGE + _sha256_hex(text.encode("utf-8"))


def _seal(prefix: str, body: Mapping[str, Any], *, omit_keys: tuple[str, ...] = ()) -> str:
    omitted = set(omit_keys)
    core = {k: v for k, v in body.items() if k not in omitted}
    return prefix + _sha256_hex(_canonical_json(core))


def _reject_json_constant(token: str) -> Any:
    raise SessionRecallFailure("non_finite_json_constant", f"Non-finite JSON constant rejected: {token!r}")


def strict_loads(raw_text: str) -> Any:
    """Parse JSON strictly rejecting NaN/Infinity/-Infinity and non-string input."""
    if not isinstance(raw_text, str):
        raise SessionRecallFailure("malformed_json", f"Expected JSON string, got {type(raw_text).__name__}")
    try:
        return json.loads(raw_text, parse_constant=_reject_json_constant)
    except SessionRecallFailure:
        raise
    except ValueError as exc:
        raise SessionRecallFailure("malformed_json", f"Invalid JSON: {exc}") from exc


def _reject_unknown_keys(mapping: Mapping[str, Any], allowed: frozenset[str], *, context: str) -> None:
    if not isinstance(mapping, Mapping):
        raise SessionRecallFailure("malformed_object", f"{context} must be a mapping")
    bad = sorted(k for k in mapping if not isinstance(k, str) or k not in allowed)
    if bad:
        raise SessionRecallFailure("unknown_key", f"Unknown key(s) in {context}: {bad}")


def _require_strict_int(
    value: Any,
    *,
    field: str,
    minimum: int,
    maximum: int,
    allow_none: bool = False,
) -> int | None:
    if value is None:
        if allow_none:
            return None
        raise SessionRecallFailure("type_error", f"{field} must be an integer, got null")
    if isinstance(value, bool) or not isinstance(value, int):
        raise SessionRecallFailure("type_error", f"{field} must be a strict int (not bool/str/float), got {type(value).__name__}")
    if value < minimum or value > maximum:
        raise SessionRecallFailure("out_of_bounds", f"{field} out of bounds [{minimum}, {maximum}]: {value}")
    return value


def _require_strict_float(
    value: Any,
    *,
    field: str,
    minimum: float,
    maximum: float,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SessionRecallFailure("type_error", f"{field} must be a finite number, got {type(value).__name__}")
    num = float(value)
    if not math.isfinite(num):
        raise SessionRecallFailure("type_error", f"{field} must be finite, got {value!r}")
    if num < minimum or num > maximum:
        raise SessionRecallFailure("out_of_bounds", f"{field} out of bounds [{minimum}, {maximum}]: {num}")
    return num


def _require_strict_bool(value: Any, *, field: str) -> bool:
    if not isinstance(value, bool):
        raise SessionRecallFailure("type_error", f"{field} must be a strict bool, got {type(value).__name__}")
    return value


def _parse_utc_iso(value: Any) -> tuple[str | None, str, str | None]:
    """Return ``(normalized_utc_z, state, error_reason)`` without inventing timestamps."""
    if value is None:
        return None, "unknown", None
    if isinstance(value, bool) or not isinstance(value, str):
        return None, "unknown", f"invalid_timestamp_type:{type(value).__name__}"
    raw = value.strip()
    if not raw:
        return None, "unknown", None
    if "T" not in raw and "t" not in raw and " " not in raw:
        return None, "unknown", "date_only_timestamp_rejected"
    if raw.endswith(("Z", "z")):
        raw_iso = raw[:-1] + "+00:00"
    else:
        raw_iso = raw
    try:
        dt = datetime.fromisoformat(raw_iso)
    except ValueError:
        return None, "unknown", "invalid_iso8601_timestamp"
    if dt.tzinfo is None:
        return None, "unknown", "naive_timestamp_missing_timezone"
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "bounded", None


def normalize_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and materialize recall policy; ``policy=None`` never weakens defaults."""
    if policy is None:
        return {"schema": POLICY_SCHEMA, **DEFAULT_POLICY}
    if not isinstance(policy, Mapping):
        raise SessionRecallFailure("type_error", f"policy must be a mapping or null, got {type(policy).__name__}")
    _reject_unknown_keys(policy, ALLOWED_POLICY_KEYS, context="policy")
    if "schema" in policy and policy["schema"] is not None and policy["schema"] != POLICY_SCHEMA:
        raise SessionRecallFailure("invalid_schema", f"policy.schema must be {POLICY_SCHEMA!r}")

    out: dict[str, Any] = {"schema": POLICY_SCHEMA}
    out["max_files"] = _require_strict_int(
        policy.get("max_files", DEFAULT_MAX_FILES), field="policy.max_files", minimum=1, maximum=MAX_FILES_CEILING
    )
    out["max_total_bytes"] = _require_strict_int(
        policy.get("max_total_bytes", DEFAULT_MAX_TOTAL_BYTES),
        field="policy.max_total_bytes",
        minimum=1,
        maximum=MAX_TOTAL_BYTES_CEILING,
    )
    out["max_turn_bytes"] = _require_strict_int(
        policy.get("max_turn_bytes", DEFAULT_MAX_TURN_BYTES),
        field="policy.max_turn_bytes",
        minimum=1,
        maximum=MAX_TURN_BYTES_CEILING,
    )
    out["max_turns_per_session"] = _require_strict_int(
        policy.get("max_turns_per_session", DEFAULT_MAX_TURNS_PER_SESSION),
        field="policy.max_turns_per_session",
        minimum=1,
        maximum=MAX_TURNS_PER_SESSION_CEILING,
    )
    out["max_turn_index"] = _require_strict_int(
        policy.get("max_turn_index", DEFAULT_MAX_TURN_INDEX),
        field="policy.max_turn_index",
        minimum=0,
        maximum=MAX_TURN_INDEX_CEILING,
    )
    out["max_query_limit"] = _require_strict_int(
        policy.get("max_query_limit", DEFAULT_MAX_QUERY_LIMIT),
        field="policy.max_query_limit",
        minimum=1,
        maximum=MAX_QUERY_LIMIT_CEILING,
    )
    out["max_context_turns"] = _require_strict_int(
        policy.get("max_context_turns", DEFAULT_MAX_CONTEXT_TURNS),
        field="policy.max_context_turns",
        minimum=0,
        maximum=MAX_CONTEXT_TURNS_CEILING,
    )
    out["scan_timeout_seconds"] = _require_strict_float(
        policy.get("scan_timeout_seconds", DEFAULT_SCAN_TIMEOUT_SECONDS),
        field="policy.scan_timeout_seconds",
        minimum=0.05,
        maximum=MAX_SCAN_TIMEOUT_CEILING_SECONDS,
    )
    return out


def _tokenize_exact(text: str) -> list[str]:
    """Deterministic literal exact-term tokenizer (NFC + casefold, no homoglyph folding)."""
    norm = unicodedata.normalize("NFC", text).casefold()
    return _TOKEN_RX.findall(norm)


def _tokenize_query_literal(text: str) -> tuple[list[str], list[str]]:
    """Tokenize a query literally without ever compiling or stripping regex/glob metacharacters.

    Whitespace-delimited chunks containing regex/glob metacharacters are preserved as literal
    keys (so ``[a-z]+`` never degrades into ``["a", "z"]`` and ``.*`` never matches everything).
    """
    norm = unicodedata.normalize("NFC", text).casefold()
    terms: list[str] = []
    meta_tokens: list[str] = []
    for chunk in norm.split():
        if _REGEX_GLOB_META_RX.search(chunk):
            meta_tokens.append(chunk)
            terms.append(chunk)
        else:
            terms.extend(_TOKEN_RX.findall(chunk))
    return sorted(set(terms)), sorted(set(meta_tokens))


def _is_secret_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    low = key.lower()
    if any(s in low for s in _SECRET_KEY_SUBSTRINGS):
        return True
    compact = re.sub(r"[^a-z0-9]+", "", low)
    if any(s in compact for s in _SECRET_KEY_COMPACT):
        return True
    return bool(_BARE_AUTH_KEY_RX.search(low))


def _scan_text_patterns(text: str) -> list[str]:
    hits: list[str] = []
    for name, rx in _SECRET_VALUE_PATTERNS:
        if rx.search(text):
            hits.append(name)
    return hits


def _scan_value_recursive(obj: Any, *, key_path: str = "") -> list[str]:
    """Scan strings AND mapping keys recursively for secret shapes."""
    hits: list[str] = []
    if isinstance(obj, str):
        for name in _scan_text_patterns(obj):
            hits.append(name)
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            sub_path = f"{key_path}.{k}" if key_path else str(k)
            if _is_secret_key(k) and v not in (None, "", [], {}):
                hits.append(f"secret_metadata_key:{k}")
            hits.extend(_scan_text_patterns(str(k)))
            hits.extend(_scan_value_recursive(v, key_path=sub_path))
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            hits.extend(_scan_value_recursive(item, key_path=f"{key_path}[{idx}]"))
    return sorted(set(hits))


def scan_block_for_secrets(
    block: Mapping[str, Any],
    *,
    adjacent_texts: Sequence[str] = (),
    timeout_seconds: float = DEFAULT_SCAN_TIMEOUT_SECONDS,
    _scanner: Callable[[Mapping[str, Any], Sequence[str]], Any] | None = None,
) -> dict[str, Any]:
    """Fail-closed secret scanner over passage text, provenance, metadata, and immediate adjacent turns.

    Returns ``status`` in ``{"clean_within_scan_scope", "flagged", "scan_error"}``.
    Never echoes matched secret values; returns hit class names only.
    """
    t_limit = _require_strict_float(
        timeout_seconds,
        field="timeout_seconds",
        minimum=0.05,
        maximum=MAX_SCAN_TIMEOUT_CEILING_SECONDS,
    )
    started = time.monotonic()
    try:
        if _scanner is not None:
            raw_hits = _scanner(block, adjacent_texts)
            if time.monotonic() - started > t_limit:
                return {
                    "status": "scan_error",
                    "hit_classes": ["secret_scan_timeout"],
                    "scan_error": "secret_scan_timeout",
                    "scan_scope_limit": SCAN_SCOPE_LIMIT,
                }
            if not isinstance(raw_hits, (list, tuple, set, frozenset)) or not all(isinstance(x, str) and x.strip() for x in raw_hits):
                return {
                    "status": "scan_error",
                    "hit_classes": ["secret_scan_malformed_verdict"],
                    "scan_error": "secret_scan_malformed_verdict",
                    "scan_scope_limit": SCAN_SCOPE_LIMIT,
                }
            hits = sorted({x.strip() for x in raw_hits})
        else:
            hits_set: set[str] = set()
            text = block.get("text")
            if isinstance(text, str):
                hits_set.update(_scan_text_patterns(text))
            elif text is not None:
                hits_set.update(_scan_value_recursive(text))

            # Scan provenance and metadata fields too (shape over label).
            prov = block.get("provenance")
            if isinstance(prov, Mapping):
                hits_set.update(_scan_value_recursive(prov))
            meta = block.get("metadata")
            if isinstance(meta, Mapping):
                hits_set.update(_scan_value_recursive(meta))
            for extra_key in ("session_id", "executor", "role", "claimed_labels", "source_rel_path"):
                if extra_key in block and block[extra_key] is not None:
                    hits_set.update(_scan_value_recursive(block[extra_key]))

            # Immediate adjacent-turn join check catches secrets split across one turn boundary.
            if isinstance(text, str) and adjacent_texts:
                base_hits = set(_scan_text_patterns(text))
                for adj in adjacent_texts:
                    if not isinstance(adj, str) or not adj:
                        continue
                    adj_base = set(_scan_text_patterns(adj))
                    for combo in (text + adj, adj + text, text + " " + adj, adj + " " + text):
                        combo_hits = set(_scan_text_patterns(combo))
                        for new_cls in combo_hits - base_hits - adj_base:
                            hits_set.add(f"split_across_turns:{new_cls}")

            if time.monotonic() - started > t_limit:
                return {
                    "status": "scan_error",
                    "hit_classes": ["secret_scan_timeout"],
                    "scan_error": "secret_scan_timeout",
                    "scan_scope_limit": SCAN_SCOPE_LIMIT,
                }
            hits = sorted(hits_set)
    except Exception as exc:  # fail-closed: any scanner error holds everything
        return {
            "status": "scan_error",
            "hit_classes": ["secret_scan_error"],
            "scan_error": f"{type(exc).__name__}",
            "scan_scope_limit": SCAN_SCOPE_LIMIT,
        }

    if hits:
        return {
            "status": "flagged",
            "hit_classes": hits,
            "scan_error": None,
            "scan_scope_limit": SCAN_SCOPE_LIMIT,
        }
    return {
        "status": "clean_within_scan_scope",
        "hit_classes": [],
        "scan_error": None,
        "scan_scope_limit": SCAN_SCOPE_LIMIT,
    }


def _normalize_declared_roots(
    roots: Sequence[str | Path | Mapping[str, Any]] | None,
    *,
    policy: Mapping[str, Any],
) -> list[dict[str, Any]]:
    if roots is None:
        return []
    if isinstance(roots, (str, bytes, Path)) or not isinstance(roots, Sequence):
        raise SessionRecallFailure("type_error", "roots must be a sequence of declared root paths or root descriptors")
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(roots):
        if isinstance(item, Mapping):
            _reject_unknown_keys(item, ALLOWED_ROOT_KEYS, context=f"roots[{idx}]")
            raw_id = item.get("root_id")
            raw_path = item.get("path")
            if not isinstance(raw_id, str) or not raw_id.strip():
                raise SessionRecallFailure("malformed_root", f"roots[{idx}].root_id must be a non-empty string")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise SessionRecallFailure("malformed_root", f"roots[{idx}].path must be a non-empty string")
            rid = raw_id.strip()
            if rid in seen_ids:
                raise SessionRecallFailure("duplicate_root_id", f"Duplicate declared root_id {rid!r}")
            quarantined = item.get("quarantined", False)
            if not isinstance(quarantined, bool):
                raise SessionRecallFailure("type_error", f"roots[{idx}].quarantined must be a strict bool")
            trust_state = item.get("trust_state")
            if trust_state is not None and not isinstance(trust_state, str):
                raise SessionRecallFailure("type_error", f"roots[{idx}].trust_state must be a string or null")
            if isinstance(trust_state, str) and trust_state.strip().lower() not in _TRUSTED_STATES:
                quarantined = True
            r_max_files = _require_strict_int(
                item.get("max_files", policy["max_files"]),
                field=f"roots[{idx}].max_files",
                minimum=1,
                maximum=MAX_FILES_CEILING,
            )
            r_max_bytes = _require_strict_int(
                item.get("max_bytes", policy["max_total_bytes"]),
                field=f"roots[{idx}].max_bytes",
                minimum=1,
                maximum=MAX_TOTAL_BYTES_CEILING,
            )
            p_raw = Path(raw_path.strip())
            q_reason = item.get("quarantine_reason") or (trust_state if quarantined else None)
        elif isinstance(item, (str, Path)):
            p_raw = Path(item)
            if not str(p_raw).strip():
                raise SessionRecallFailure("malformed_root", f"roots[{idx}] path must be non-empty")
            rid = f"root-{idx}"
            quarantined = False
            q_reason = None
            r_max_files = int(policy["max_files"])
            r_max_bytes = int(policy["max_total_bytes"])
        else:
            raise SessionRecallFailure("type_error", f"roots[{idx}] must be a path or root descriptor mapping")
        seen_ids.add(rid)
        real_root = Path(os.path.realpath(str(p_raw)))
        out.append(
            {
                "root_id": rid,
                "path": real_root,
                "quarantined": quarantined,
                "quarantine_reason": str(q_reason) if q_reason is not None else None,
                "max_files": min(int(r_max_files), int(policy["max_files"])),
                "max_bytes": min(int(r_max_bytes), int(policy["max_total_bytes"])),
            }
        )
    out.sort(key=lambda r: r["root_id"])
    return out


def _normalize_claimed_labels(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        val = raw.strip()
        return [val] if val else []
    if isinstance(raw, Sequence) and not isinstance(raw, (bytes, bytearray)):
        return sorted({str(x).strip() for x in raw if isinstance(x, str) and x.strip()})
    return []


def _parse_single_turn(
    raw: Any,
    *,
    default_session_id: str | None,
    default_executor: str | None,
    default_labels: list[str],
    source_root_id: str,
    source_rel_path: str,
    record_ref: str,
    policy: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    """Deterministically parse one raw turn record without summarizing or rewriting text."""
    if raw is None:
        return None, {"ref": record_ref, "reason": "null_turn"}
    if not isinstance(raw, Mapping):
        return None, {"ref": record_ref, "reason": f"invalid_turn_type:{type(raw).__name__}"}

    text = raw.get("text")
    if text is None:
        text = raw.get("content")
    if text is None:
        return None, {"ref": record_ref, "reason": "missing_or_null_passage_text"}
    if not isinstance(text, str):
        return None, {"ref": record_ref, "reason": f"invalid_passage_text_type:{type(text).__name__}"}
    text_bytes = len(text.encode("utf-8"))
    if text_bytes > int(policy["max_turn_bytes"]):
        return None, {"ref": record_ref, "reason": "oversize_turn"}

    partial_reasons: list[str] = []

    raw_sid = raw.get("session_id", default_session_id)
    session_id: str | None
    if raw_sid is None:
        session_id = None
        partial_reasons.append("missing_session_id")
    elif not isinstance(raw_sid, str) or not raw_sid.strip():
        session_id = None
        partial_reasons.append("invalid_session_id")
    else:
        session_id = raw_sid.strip()

    raw_exec = raw.get("executor", raw.get("agent", default_executor))
    executor: str | None
    if raw_exec is None:
        executor = None
        partial_reasons.append("missing_executor")
    elif not isinstance(raw_exec, str) or not raw_exec.strip():
        executor = None
        partial_reasons.append("invalid_executor")
    else:
        executor = raw_exec.strip()

    raw_tidx = raw.get("turn_index")
    turn_index: int | None
    if raw_tidx is None:
        turn_index = None
        partial_reasons.append("missing_turn_index")
    elif isinstance(raw_tidx, bool) or not isinstance(raw_tidx, int):
        return None, {"ref": record_ref, "reason": f"invalid_turn_index_type:{type(raw_tidx).__name__}"}
    elif raw_tidx < 0 or raw_tidx > int(policy["max_turn_index"]):
        return None, {"ref": record_ref, "reason": "invalid_turn_index_range"}
    else:
        turn_index = raw_tidx

    ts_raw = raw.get("timestamp")
    ts_utc, ts_state, ts_err = _parse_utc_iso(ts_raw)
    if ts_err is not None:
        partial_reasons.append(ts_err)
    elif ts_utc is None:
        partial_reasons.append("unknown_timestamp")

    raw_role = raw.get("role")
    role: str | None
    if raw_role is None:
        role = None
        partial_reasons.append("missing_role")
    elif not isinstance(raw_role, str) or not raw_role.strip():
        role = None
        partial_reasons.append("invalid_role")
    else:
        role = raw_role.strip()

    claimed_labels = sorted(set(default_labels) | set(_normalize_claimed_labels(raw.get("labels"))))
    raw_meta = raw.get("metadata")
    metadata = copy.deepcopy(dict(raw_meta)) if isinstance(raw_meta, Mapping) else {}

    # Preserve passage text verbatim — ZERO rewriting, ZERO summarization, ZERO truncation.
    p_digest = _passage_digest(text)
    prov_status = "partial" if partial_reasons else "complete"
    slot_key = f"{session_id if session_id is not None else f'unknown_session:{source_root_id}:{source_rel_path}'}"
    turn: dict[str, Any] = {
        "schema": TURN_SCHEMA,
        "slot_key": slot_key,
        "session_id": session_id,
        "turn_index": turn_index,
        "executor": executor,
        "executor_trust": EXECUTOR_TRUST_CLASS,
        "timestamp": ts_utc,
        "timestamp_state": ts_state,
        "timestamp_error": ts_err,
        "role": role,
        "text": text,
        "text_bytes": text_bytes,
        "passage_digest": p_digest,
        "source_root_id": source_root_id,
        "source_rel_path": source_rel_path,
        "record_ref": record_ref,
        "claimed_labels": claimed_labels,
        "metadata": metadata,
        "provenance_status": prov_status,
        "partial_reasons": sorted(set(partial_reasons)),
        "has_conflict": False,
        "conflicting_digests": [],
    }
    return turn, None


def _extract_turns_from_payload(
    payload: Any,
    *,
    source_root_id: str,
    source_rel_path: str,
    policy: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    turns: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    def _parse_session_obj(obj: Mapping[str, Any], prefix: str) -> None:
        sid = obj.get("session_id")
        sid_val = sid.strip() if isinstance(sid, str) and sid.strip() else None
        exec_raw = obj.get("executor", obj.get("agent"))
        exec_val = exec_raw.strip() if isinstance(exec_raw, str) and exec_raw.strip() else None
        labels = _normalize_claimed_labels(obj.get("labels"))
        raw_turns = obj.get("turns")
        if not isinstance(raw_turns, list):
            skipped.append({"ref": prefix, "reason": "missing_or_invalid_turns_list"})
            return
        if not raw_turns:
            skipped.append({"ref": prefix, "reason": "empty_turns_list"})
            return
        if len(raw_turns) > int(policy["max_turns_per_session"]):
            excess = len(raw_turns) - int(policy["max_turns_per_session"])
            skipped.append({"ref": prefix, "reason": f"oversize_session:dropped_excess={excess}"})
            raw_turns = raw_turns[: int(policy["max_turns_per_session"])]
        for idx, t_raw in enumerate(raw_turns):
            parsed, err = _parse_single_turn(
                t_raw,
                default_session_id=sid_val,
                default_executor=exec_val,
                default_labels=labels,
                source_root_id=source_root_id,
                source_rel_path=source_rel_path,
                record_ref=f"{prefix}.turns[{idx}]",
                policy=policy,
            )
            if err is not None:
                skipped.append(err)
            elif parsed is not None:
                turns.append(parsed)

    base_ref = f"{source_root_id}:{source_rel_path}"
    if isinstance(payload, Mapping):
        if "sessions" in payload:
            sessions = payload["sessions"]
            if not isinstance(sessions, list):
                skipped.append({"ref": base_ref, "reason": "invalid_sessions_list"})
            else:
                for s_idx, s_obj in enumerate(sessions):
                    if not isinstance(s_obj, Mapping):
                        skipped.append({"ref": f"{base_ref}.sessions[{s_idx}]", "reason": "invalid_session_object"})
                    else:
                        _parse_session_obj(s_obj, f"{base_ref}.sessions[{s_idx}]")
        elif "turns" in payload:
            _parse_session_obj(payload, base_ref)
        elif "text" in payload or "content" in payload:
            parsed, err = _parse_single_turn(
                payload,
                default_session_id=None,
                default_executor=None,
                default_labels=[],
                source_root_id=source_root_id,
                source_rel_path=source_rel_path,
                record_ref=base_ref,
                policy=policy,
            )
            if err is not None:
                skipped.append(err)
            elif parsed is not None:
                turns.append(parsed)
        else:
            skipped.append({"ref": base_ref, "reason": "unsupported_record_shape"})
    elif isinstance(payload, list):
        for idx, item in enumerate(payload):
            if isinstance(item, Mapping) and "turns" in item:
                _parse_session_obj(item, f"{base_ref}[{idx}]")
            else:
                parsed, err = _parse_single_turn(
                    item,
                    default_session_id=None,
                    default_executor=None,
                    default_labels=[],
                    source_root_id=source_root_id,
                    source_rel_path=source_rel_path,
                    record_ref=f"{base_ref}[{idx}]",
                    policy=policy,
                )
                if err is not None:
                    skipped.append(err)
                elif parsed is not None:
                    turns.append(parsed)
    else:
        skipped.append({"ref": base_ref, "reason": f"unsupported_root_json_type:{type(payload).__name__}"})
    return turns, skipped


def ingest_corpus(
    roots: Sequence[str | Path | Mapping[str, Any]] | None,
    *,
    policy: Mapping[str, Any] | None = None,
    corpus_id: str = "session-corpus-1",
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Ingest raw session records strictly from declared roots with zero summarization."""
    if options is not None:
        _reject_unknown_keys(options, ALLOWED_INGEST_OPTIONS_KEYS, context="ingest_options")
    eff_policy = normalize_policy(policy)
    if not isinstance(corpus_id, str) or not corpus_id.strip():
        raise SessionRecallFailure("type_error", "corpus_id must be a non-empty string")

    norm_roots = _normalize_declared_roots(roots, policy=eff_policy)
    root_snapshots: dict[str, dict[str, Any]] = {}
    raw_turns: list[dict[str, Any]] = []
    skipped_records: list[dict[str, str]] = []
    quarantined_roots: list[str] = []

    for r in norm_roots:
        rid = r["root_id"]
        rpath: Path = r["path"]
        if r["quarantined"]:
            quarantined_roots.append(rid)
            skipped_records.append({"ref": rid, "reason": f"root_quarantined:{r['quarantine_reason'] or 'quarantined'}"})
            continue
        try:
            snap = snapshot_root(rpath, root_id=rid, max_files=r["max_files"], max_bytes=r["max_bytes"])
        except Exception as exc:
            msg = str(exc)
            if "path_escape" in msg:
                raise SessionRecallFailure("path_escape", msg) from exc
            raise SessionRecallFailure("root_unreadable", msg) from exc
        if snap.get("truncated"):
            skipped_records.append({"ref": rid, "reason": "root_snapshot_truncated"})
        root_snapshots[rid] = snap

        for rel in sorted(snap["files"]):
            meta = snap["files"][rel]
            if meta.get("kind") in ("symlink_file", "symlink_dir", "broken_symlink", "special", "empty_dir", "skipped_dir"):
                continue
            fpath = rpath / rel
            if fpath.suffix.lower() not in _SESSION_EXTS:
                continue
            try:
                content = fpath.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                skipped_records.append({"ref": f"{rid}:{rel}", "reason": f"file_read_error:{type(exc).__name__}"})
                continue

            if fpath.suffix.lower() == ".jsonl":
                for line_no, line in enumerate(content.splitlines(), 1):
                    if not line.strip():
                        continue
                    try:
                        obj = strict_loads(line)
                    except SessionRecallFailure as exc:
                        skipped_records.append({"ref": f"{rid}:{rel}:L{line_no}", "reason": exc.code})
                        continue
                    t_list, s_list = _extract_turns_from_payload(
                        obj,
                        source_root_id=rid,
                        source_rel_path=f"{rel}#L{line_no}",
                        policy=eff_policy,
                    )
                    raw_turns.extend(t_list)
                    skipped_records.extend(s_list)
            else:
                try:
                    obj = strict_loads(content)
                except SessionRecallFailure as exc:
                    skipped_records.append({"ref": f"{rid}:{rel}", "reason": exc.code})
                    continue
                t_list, s_list = _extract_turns_from_payload(
                    obj,
                    source_root_id=rid,
                    source_rel_path=rel,
                    policy=eff_policy,
                )
                raw_turns.extend(t_list)
                skipped_records.extend(s_list)

    # Deduplicate exact duplicates declaredly; surface same-(session, turn) differing text as conflicts.
    turns_by_key: dict[tuple[str, int], dict[str, Any]] = {}
    turns_without_index: list[dict[str, Any]] = []
    duplicate_refs: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    for t in sorted(
        raw_turns,
        key=lambda x: (
            x["slot_key"],
            x["turn_index"] if x["turn_index"] is not None else -1,
            x["source_root_id"],
            x["source_rel_path"],
            x["passage_digest"],
        ),
    ):
        if t["session_id"] is not None and t["turn_index"] is not None:
            key = (t["session_id"], t["turn_index"])
            if key not in turns_by_key:
                turns_by_key[key] = t
            else:
                existing = turns_by_key[key]
                if existing["passage_digest"] == t["passage_digest"]:
                    duplicate_refs.append(
                        {
                            "session_id": key[0],
                            "turn_index": key[1],
                            "passage_digest": t["passage_digest"],
                            "duplicate_ref": t["record_ref"],
                            "kept_ref": existing["record_ref"],
                        }
                    )
                else:
                    existing["has_conflict"] = True
                    c_digests = sorted(set(existing["conflicting_digests"]) | {existing["passage_digest"], t["passage_digest"]})
                    existing["conflicting_digests"] = c_digests
                    conflicts.append(
                        {
                            "session_id": key[0],
                            "turn_index": key[1],
                            "primary_digest": existing["passage_digest"],
                            "conflicting_digest": t["passage_digest"],
                            "primary_ref": existing["record_ref"],
                            "conflicting_ref": t["record_ref"],
                            "reason": "same_session_turn_different_text",
                        }
                    )
        else:
            turns_without_index.append(t)

    turns = sorted(
        list(turns_by_key.values()) + turns_without_index,
        key=lambda x: (
            x["slot_key"],
            x["turn_index"] if x["turn_index"] is not None else 10**9,
            x["passage_digest"],
            x["record_ref"],
        ),
    )

    sessions = sorted({t["session_id"] for t in turns if t["session_id"] is not None})
    partial_turn_count = sum(1 for t in turns if t["provenance_status"] != "complete")
    has_partial = (not norm_roots) or bool(skipped_records) or bool(quarantined_roots) or bool(conflicts) or partial_turn_count > 0 or not turns
    coverage_status = "partial" if has_partial else "complete"
    corpus_status = (
        "no_roots"
        if not norm_roots
        else "empty"
        if not turns
        else "partial"
        if coverage_status == "partial"
        else "ok"
    )

    root_tree_pairs = [[rid, root_snapshots[rid]["tree_sha256"]] for rid in sorted(root_snapshots)]
    digest_body = {
        "schema": CORPUS_SCHEMA,
        "policy": eff_policy,
        "root_trees": root_tree_pairs,
        "turns": turns,
        "skipped_records": skipped_records,
        "duplicate_refs": duplicate_refs,
        "conflicts": conflicts,
    }
    corpus_digest = _seal(SEAL_PREFIX_CORPUS, digest_body)

    return {
        "schema": CORPUS_SCHEMA,
        "corpus_id": corpus_id.strip(),
        "corpus_status": corpus_status,
        "coverage_status": coverage_status,
        "policy": eff_policy,
        "declared_root_ids": [r["root_id"] for r in norm_roots],
        "quarantined_roots": sorted(quarantined_roots),
        "root_snapshots": root_snapshots,
        "session_ids": sessions,
        "session_count": len(sessions),
        "turn_count": len(turns),
        "partial_turn_count": partial_turn_count,
        "skipped_count": len(skipped_records),
        "skipped_records": skipped_records,
        "duplicate_count": len(duplicate_refs),
        "duplicate_refs": duplicate_refs,
        "conflict_count": len(conflicts),
        "conflicts": conflicts,
        "turns": turns,
        "summarized_at_ingest": False,
        "absence_claimable": False,
        "corpus_digest": corpus_digest,
    }


def build_session_index(
    corpus_or_roots: Mapping[str, Any] | Sequence[str | Path | Mapping[str, Any]] | None,
    *,
    policy: Mapping[str, Any] | None = None,
    index_id: str = "session-index-1",
) -> dict[str, Any]:
    """Build a reproducible exact-term inverted index over raw turns (zero summarization)."""
    if not isinstance(index_id, str) or not index_id.strip():
        raise SessionRecallFailure("type_error", "index_id must be a non-empty string")
    if isinstance(corpus_or_roots, Mapping) and corpus_or_roots.get("schema") == CORPUS_SCHEMA:
        corpus = corpus_or_roots
        eff_policy = normalize_policy(policy if policy is not None else corpus.get("policy"))
    else:
        eff_policy = normalize_policy(policy)
        corpus = ingest_corpus(corpus_or_roots, policy=eff_policy)

    turns: list[dict[str, Any]] = copy.deepcopy(corpus["turns"])
    inverted_index: dict[str, list[dict[str, Any]]] = {}
    turn_term_counts: list[dict[str, int]] = []

    for pos, t in enumerate(turns):
        tokens = _tokenize_exact(t["text"])
        tf = Counter(tokens)
        turn_term_counts.append(dict(sorted(tf.items())))
        for term in sorted(tf):
            inverted_index.setdefault(term, []).append({"pos": pos, "tf": tf[term]})

    # Sort postings deterministically.
    for term in list(inverted_index):
        inverted_index[term].sort(key=lambda item: (item["pos"], item["tf"]))

    core_index = {
        "schema": INDEX_SCHEMA,
        "policy": eff_policy,
        "query_mode": QUERY_MODE,
        "unicode_policy": UNICODE_POLICY,
        "corpus_digest": corpus["corpus_digest"],
        "corpus_status": corpus["corpus_status"],
        "coverage_status": corpus["coverage_status"],
        "declared_root_ids": list(corpus["declared_root_ids"]),
        "root_tree_digests": {rid: snap["tree_sha256"] for rid, snap in sorted(corpus["root_snapshots"].items())},
        "session_ids": list(corpus["session_ids"]),
        "turn_count": len(turns),
        "partial_turn_count": corpus["partial_turn_count"],
        "skipped_count": corpus["skipped_count"],
        "duplicate_count": corpus["duplicate_count"],
        "conflict_count": corpus["conflict_count"],
        "conflicts": list(corpus["conflicts"]),
        "turns": turns,
        "inverted_index": inverted_index,
        "summarized_at_ingest": False,
    }
    index_digest = _seal(DIGEST_PREFIX_INDEX, core_index)

    index_obj: dict[str, Any] = {
        "schema": INDEX_SCHEMA,
        "index_id": index_id.strip(),
        "index_digest": index_digest,
        "corpus_digest": corpus["corpus_digest"],
        "corpus_status": corpus["corpus_status"],
        "coverage_status": corpus["coverage_status"],
        "query_mode": QUERY_MODE,
        "unicode_policy": UNICODE_POLICY,
        "policy": eff_policy,
        "declared_root_ids": list(corpus["declared_root_ids"]),
        "quarantined_roots": list(corpus["quarantined_roots"]),
        "root_snapshots": copy.deepcopy(corpus["root_snapshots"]),
        "session_ids": list(corpus["session_ids"]),
        "session_count": corpus["session_count"],
        "turn_count": len(turns),
        "vocab_size": len(inverted_index),
        "partial_turn_count": corpus["partial_turn_count"],
        "skipped_count": corpus["skipped_count"],
        "skipped_records": copy.deepcopy(corpus["skipped_records"]),
        "duplicate_count": corpus["duplicate_count"],
        "duplicate_refs": copy.deepcopy(corpus["duplicate_refs"]),
        "conflict_count": corpus["conflict_count"],
        "conflicts": copy.deepcopy(corpus["conflicts"]),
        "turns": turns,
        "inverted_index": inverted_index,
        "summarized_at_ingest": False,
        "absence_claimable": False,
    }
    index_obj["index_seal"] = _seal(SEAL_PREFIX_INDEX, index_obj)
    return index_obj


def verify_index_seal(index: Mapping[str, Any]) -> None:
    """Verify index seal and recompute ``index_digest`` and per-turn passage digests."""
    if not isinstance(index, Mapping) or index.get("schema") != INDEX_SCHEMA:
        raise SessionRecallFailure("invalid_index_schema", f"Expected schema {INDEX_SCHEMA!r}")
    declared_seal = index.get("index_seal")
    if not isinstance(declared_seal, str) or not declared_seal.startswith(SEAL_PREFIX_INDEX):
        raise SessionRecallFailure("missing_index_seal", "Index missing valid srsl: seal")
    expected_seal = _seal(SEAL_PREFIX_INDEX, index, omit_keys=("index_seal",))
    if declared_seal != expected_seal:
        raise SessionRecallFailure("index_seal_mismatch", "Index seal verification failed")

    # Re-verify every turn's verbatim passage digest (catches post-index text mutation even if re-sealed!).
    turns = index.get("turns")
    if not isinstance(turns, list):
        raise SessionRecallFailure("malformed_index", "Index 'turns' must be a list")
    for idx, t in enumerate(turns):
        if not isinstance(t, Mapping) or not isinstance(t.get("text"), str):
            raise SessionRecallFailure("malformed_index", f"Index turns[{idx}] malformed")
        actual_pd = _passage_digest(t["text"])
        if t.get("passage_digest") != actual_pd:
            raise SessionRecallFailure(
                "passage_digest_mismatch",
                f"Turn {idx} passage text disagrees with recorded passage_digest",
            )

    core_index = {
        "schema": INDEX_SCHEMA,
        "policy": index.get("policy"),
        "query_mode": index.get("query_mode"),
        "unicode_policy": index.get("unicode_policy"),
        "corpus_digest": index.get("corpus_digest"),
        "corpus_status": index.get("corpus_status"),
        "coverage_status": index.get("coverage_status"),
        "declared_root_ids": index.get("declared_root_ids"),
        "root_tree_digests": {rid: snap["tree_sha256"] for rid, snap in sorted((index.get("root_snapshots") or {}).items())},
        "session_ids": index.get("session_ids"),
        "turn_count": len(turns),
        "partial_turn_count": index.get("partial_turn_count"),
        "skipped_count": index.get("skipped_count"),
        "duplicate_count": index.get("duplicate_count"),
        "conflict_count": index.get("conflict_count"),
        "conflicts": index.get("conflicts"),
        "turns": turns,
        "inverted_index": index.get("inverted_index"),
        "summarized_at_ingest": index.get("summarized_at_ingest"),
    }
    expected_digest = _seal(DIGEST_PREFIX_INDEX, core_index)
    if index.get("index_digest") != expected_digest:
        raise SessionRecallFailure("index_digest_mismatch", "Index digest mismatch against index contents")


def check_index_freshness(
    index: Mapping[str, Any],
    live_roots: Sequence[str | Path | Mapping[str, Any]] | None,
) -> dict[str, Any]:
    """CDC-lite freshness check comparing indexed root snapshots against live declared roots."""
    verify_index_seal(index)
    if live_roots is None:
        return {
            "freshness": "UNCHECKED_OFFLINE",
            "stale_detected": False,
            "changed_roots": [],
            "added": [],
            "modified": [],
            "removed": [],
        }
    policy = normalize_policy(index.get("policy"))
    norm_roots = _normalize_declared_roots(live_roots, policy=policy)
    old_snaps: dict[str, dict[str, Any]] = index.get("root_snapshots") or {}
    live_ids = {r["root_id"] for r in norm_roots}
    old_ids = set(old_snaps)

    changed_roots: list[str] = []
    added: list[str] = []
    modified: list[str] = []
    removed: list[str] = []

    for missing_rid in sorted(old_ids - live_ids):
        changed_roots.append(missing_rid)
        removed.append(f"{missing_rid}:*")
    for extra_rid in sorted(live_ids - old_ids):
        changed_roots.append(extra_rid)
        added.append(f"{extra_rid}:*")

    for r in norm_roots:
        rid = r["root_id"]
        if r["quarantined"]:
            changed_roots.append(rid)
            modified.append(f"{rid}:quarantined")
            continue
        try:
            cur_snap = snapshot_root(r["path"], root_id=rid, max_files=r["max_files"], max_bytes=r["max_bytes"])
        except Exception as exc:
            changed_roots.append(rid)
            modified.append(f"{rid}:unreadable:{type(exc).__name__}")
            continue
        diff = diff_root_snapshots(old_snaps.get(rid), cur_snap)
        if diff["changed"] or cur_snap.get("truncated"):
            changed_roots.append(rid)
            added.extend(f"{rid}:{p}" for p in diff["added"])
            modified.extend(f"{rid}:{p}" for p in diff["modified"])
            removed.extend(f"{rid}:{p}" for p in diff["removed"])
            if cur_snap.get("truncated"):
                modified.append(f"{rid}:truncated")

    changed_roots = sorted(set(changed_roots))
    stale = bool(changed_roots)
    return {
        "freshness": "STALE" if stale else "FRESH",
        "stale_detected": stale,
        "changed_roots": changed_roots,
        "added": sorted(added),
        "modified": sorted(modified),
        "removed": sorted(removed),
    }


def refresh_index(
    old_index: Mapping[str, Any],
    live_roots: Sequence[str | Path | Mapping[str, Any]],
    *,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Refresh an index against live declared roots, returning old/new digest and CDC-lite diff."""
    freshness = check_index_freshness(old_index, live_roots)
    eff_policy = normalize_policy(policy if policy is not None else old_index.get("policy"))
    new_index = build_session_index(live_roots, policy=eff_policy, index_id=str(old_index.get("index_id") or "session-index-1"))
    return {
        "old_index_digest": old_index["index_digest"],
        "new_index_digest": new_index["index_digest"],
        "digest_changed": old_index["index_digest"] != new_index["index_digest"],
        "freshness_before": freshness,
        "index": new_index,
    }


def _validate_filters(filters: Mapping[str, Any] | None) -> dict[str, Any]:
    if filters is None:
        return {"executor": None, "session_id": None, "date_from": None, "date_to": None, "role": None}
    if not isinstance(filters, Mapping):
        raise SessionRecallFailure("type_error", f"filters must be a mapping or null, got {type(filters).__name__}")
    _reject_unknown_keys(filters, ALLOWED_FILTER_KEYS, context="query.filters")

    out: dict[str, Any] = {}
    for key in ("executor", "session_id", "role"):
        val = filters.get(key)
        if val is None:
            out[key] = None
        elif not isinstance(val, str):
            raise SessionRecallFailure("type_error", f"filters.{key} must be a string or null, got {type(val).__name__}")
        else:
            out[key] = val.strip() if val.strip() else None

    for key in ("date_from", "date_to"):
        val = filters.get(key)
        if val is None:
            out[key] = None
        else:
            utc_str, _, err = _parse_utc_iso(val)
            if err is not None or utc_str is None:
                raise SessionRecallFailure("invalid_filter_timestamp", f"filters.{key}: {err or 'empty'}")
            out[key] = utc_str

    if out["date_from"] and out["date_to"] and out["date_from"] > out["date_to"]:
        raise SessionRecallFailure("invalid_date_range", "filters.date_from must be <= filters.date_to")
    return out


def _matches_filters(turn: Mapping[str, Any], filters: Mapping[str, Any]) -> tuple[bool, bool]:
    """Return ``(matches, excluded_due_to_unknown_timestamp)``."""
    if filters["executor"] is not None and turn.get("executor") != filters["executor"]:
        return False, False
    if filters["session_id"] is not None and turn.get("session_id") != filters["session_id"]:
        return False, False
    if filters["role"] is not None and turn.get("role") != filters["role"]:
        return False, False
    if filters["date_from"] is not None or filters["date_to"] is not None:
        ts = turn.get("timestamp")
        if ts is None:
            return False, True
        if filters["date_from"] is not None and ts < filters["date_from"]:
            return False, False
        if filters["date_to"] is not None and ts > filters["date_to"]:
            return False, False
    return True, False


def _context_window(
    turns: Sequence[Mapping[str, Any]],
    match_pos: int,
    *,
    before: int,
    after: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool, bool]:
    """Retrieve surrounding turns strictly within the SAME session_id (never cross-session)."""
    target = turns[match_pos]
    target_sid = target.get("session_id")
    if target_sid is None:
        # Anonymous turns with missing session_id never bleed across neighbors.
        return [], [], before > 0, after > 0

    same_session_positions = [
        i for i, t in enumerate(turns)
        if t.get("session_id") == target_sid and t.get("turn_index") is not None
    ]
    same_session_positions.sort(key=lambda i: (int(turns[i]["turn_index"]), i))
    if match_pos not in same_session_positions:
        return [], [], before > 0, after > 0

    loc = same_session_positions.index(match_pos)
    start_loc = max(0, loc - before)
    end_loc = min(len(same_session_positions), loc + after + 1)
    before_truncated = (loc - before) < 0
    after_truncated = (loc + after + 1) > len(same_session_positions)

    def _brief(pos: int) -> dict[str, Any]:
        t = turns[pos]
        return {
            "session_id": t["session_id"],
            "turn_index": t["turn_index"],
            "executor": t["executor"],
            "timestamp": t["timestamp"],
            "role": t["role"],
            "text": t["text"],
            "passage_digest": t["passage_digest"],
            "provenance_status": t["provenance_status"],
        }

    ctx_before = [_brief(p) for p in same_session_positions[start_loc:loc]]
    ctx_after = [_brief(p) for p in same_session_positions[loc + 1 : end_loc]]
    return ctx_before, ctx_after, before_truncated, after_truncated


def _passage_provenance(turn: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "session_id": turn["session_id"],
        "turn_index": turn["turn_index"],
        "executor": turn["executor"],
        "executor_trust": EXECUTOR_TRUST_CLASS,
        "timestamp": turn["timestamp"],
        "timestamp_state": turn["timestamp_state"],
        "role": turn["role"],
        "source_root_id": turn["source_root_id"],
        "source_rel_path": turn["source_rel_path"],
        "claimed_labels": list(turn.get("claimed_labels") or []),
        "provenance_status": turn["provenance_status"],
        "partial_reasons": list(turn.get("partial_reasons") or []),
    }


def recall_sessions(
    index: Mapping[str, Any],
    query_spec: str | Mapping[str, Any] | None,
    *,
    live_roots: Sequence[str | Path | Mapping[str, Any]] | None = None,
    filters: Mapping[str, Any] | None = None,
    limit: int | None = None,
    context_before: int | None = None,
    context_after: int | None = None,
    policy: Mapping[str, Any] | None = None,
    _scanner: Callable[[Mapping[str, Any], Sequence[str]], Any] | None = None,
) -> dict[str, Any]:
    """Recall verbatim original passages with provenance and same-session surrounding turns."""
    verify_index_seal(index)
    eff_policy = normalize_policy(policy if policy is not None else index.get("policy"))

    if isinstance(query_spec, Mapping):
        _reject_unknown_keys(query_spec, ALLOWED_QUERY_KEYS, context="query")
        if "schema" in query_spec and query_spec["schema"] is not None and query_spec["schema"] != QUERY_SCHEMA:
            raise SessionRecallFailure("invalid_schema", f"query.schema must be {QUERY_SCHEMA!r}")
        raw_query = query_spec.get("query")
        eff_filters = _validate_filters(filters if filters is not None else query_spec.get("filters"))
        eff_limit = _require_strict_int(
            limit if limit is not None else query_spec.get("limit", 10),
            field="query.limit",
            minimum=1,
            maximum=int(eff_policy["max_query_limit"]),
        )
        eff_before = _require_strict_int(
            context_before if context_before is not None else query_spec.get("context_before", 0),
            field="query.context_before",
            minimum=0,
            maximum=int(eff_policy["max_context_turns"]),
        )
        eff_after = _require_strict_int(
            context_after if context_after is not None else query_spec.get("context_after", 0),
            field="query.context_after",
            minimum=0,
            maximum=int(eff_policy["max_context_turns"]),
        )
    elif query_spec is None or isinstance(query_spec, str):
        raw_query = query_spec
        eff_filters = _validate_filters(filters)
        eff_limit = _require_strict_int(
            10 if limit is None else limit,
            field="query.limit",
            minimum=1,
            maximum=int(eff_policy["max_query_limit"]),
        )
        eff_before = _require_strict_int(
            0 if context_before is None else context_before,
            field="query.context_before",
            minimum=0,
            maximum=int(eff_policy["max_context_turns"]),
        )
        eff_after = _require_strict_int(
            0 if context_after is None else context_after,
            field="query.context_after",
            minimum=0,
            maximum=int(eff_policy["max_context_turns"]),
        )
    else:
        raise SessionRecallFailure("type_error", f"query must be a string, mapping, or null, got {type(query_spec).__name__}")

    if raw_query is not None and not isinstance(raw_query, str):
        raise SessionRecallFailure("type_error", f"query text must be a string or null, got {type(raw_query).__name__}")

    query_text = (raw_query or "").strip()
    query_terms, metachar_tokens = _tokenize_query_literal(query_text) if query_text else ([], [])

    freshness = check_index_freshness(index, live_roots)
    turns: list[dict[str, Any]] = index["turns"]
    inv: dict[str, list[dict[str, Any]]] = index["inverted_index"]

    norm_query_spec = {
        "schema": QUERY_SCHEMA,
        "query": raw_query,
        "terms": query_terms,
        "literal_metachar_tokens": metachar_tokens,
        "query_mode": QUERY_MODE,
        "unicode_policy": UNICODE_POLICY,
        "filters": eff_filters,
        "limit": eff_limit,
        "context_before": eff_before,
        "context_after": eff_after,
    }

    unknown_ts_excluded = 0
    candidate_hits: dict[int, dict[str, Any]] = {}

    if query_terms:
        for term in query_terms:
            for posting in inv.get(term, ()):
                pos = int(posting["pos"])
                tf = int(posting["tf"])
                entry = candidate_hits.setdefault(pos, {"tf_sum": 0, "matched_terms": set()})
                entry["tf_sum"] += tf
                entry["matched_terms"].add(term)

        scored: list[tuple[float, int, dict[str, Any]]] = []
        for pos, info in candidate_hits.items():
            t = turns[pos]
            ok, unk_ts = _matches_filters(t, eff_filters)
            if unk_ts:
                unknown_ts_excluded += 1
            if not ok:
                continue
            term_coverage = len(info["matched_terms"])
            # Declared simple score: exact matched term count (primary) + raw tf sum (tie-break).
            score = round(term_coverage * 100.0 + float(info["tf_sum"]), 4)
            scored.append((score, pos, info))
        scored.sort(key=lambda item: (-item[0], turns[item[1]]["slot_key"], turns[item[1]]["turn_index"] if turns[item[1]]["turn_index"] is not None else 10**9, item[1]))
    else:
        scored = []

    selected = scored[:eff_limit]
    passages: list[dict[str, Any]] = []
    sessions_drawn_from: set[str] = set()
    internal_secret_flagged_count = 0

    for score, pos, info in selected:
        t = turns[pos]
        if t.get("session_id") is not None:
            sessions_drawn_from.add(t["session_id"])
        ctx_before, ctx_after, b_trunc, a_trunc = _context_window(turns, pos, before=eff_before, after=eff_after)
        adj_texts = [c["text"] for c in ctx_before[-1:]] + [c["text"] for c in ctx_after[:1]]
        # Also include immediate raw neighbors inside same session for split-secret flagging.
        raw_b, raw_a, _, _ = _context_window(turns, pos, before=1, after=1)
        scan_adj = list({*(adj_texts), *(c["text"] for c in raw_b), *(c["text"] for c in raw_a)})
        scan = scan_block_for_secrets(
            {
                "text": t["text"],
                "provenance": _passage_provenance(t),
                "metadata": t.get("metadata") or {},
                "session_id": t["session_id"],
                "executor": t["executor"],
                "role": t["role"],
                "claimed_labels": t.get("claimed_labels") or [],
                "source_rel_path": t["source_rel_path"],
            },
            adjacent_texts=scan_adj,
            timeout_seconds=float(eff_policy["scan_timeout_seconds"]),
            _scanner=_scanner,
        )
        if scan["status"] != "clean_within_scan_scope":
            internal_secret_flagged_count += 1
        passages.append(
            {
                "session_id": t["session_id"],
                "turn_index": t["turn_index"],
                "text": t["text"],
                "passage_digest": t["passage_digest"],
                "score": score,
                "matched_terms": sorted(info["matched_terms"]),
                "tf_sum": info["tf_sum"],
                "provenance": _passage_provenance(t),
                "has_conflict": bool(t.get("has_conflict")),
                "conflicting_digests": list(t.get("conflicting_digests") or []),
                "surrounding_before": ctx_before,
                "surrounding_after": ctx_after,
                "context_before_truncated": b_trunc,
                "context_after_truncated": a_trunc,
                "secret_scan_status": scan["status"],
                "secret_hit_classes": scan["hit_classes"],
                "secret_scan_error": scan["scan_error"],
            }
        )

    no_hits = len(passages) == 0
    if not query_terms:
        recall_status = "no_hits"
        no_hit_reason = "empty_or_non_token_query"
    elif no_hits:
        recall_status = "no_hits"
        no_hit_reason = "no_matching_exact_terms"
    else:
        recall_status = "hits"
        no_hit_reason = None

    result: dict[str, Any] = {
        "schema": RESULT_SCHEMA,
        "boundary": INTERNAL_BOUNDARY,
        "query_spec": norm_query_spec,
        "index_digest": index["index_digest"],
        "corpus_digest": index["corpus_digest"],
        "index_freshness": freshness["freshness"],
        "stale_detected": freshness["stale_detected"],
        "stale_details": freshness if freshness["stale_detected"] else None,
        "coverage_status": index["coverage_status"],
        "skipped_count": index["skipped_count"],
        "conflict_count": index["conflict_count"],
        "unknown_timestamp_excluded_count": unknown_ts_excluded,
        "recall_status": recall_status,
        "no_hit_reason": no_hit_reason,
        "hit_count": len(passages),
        "total_matched_count": len(scored),
        "truncated_by_limit": len(scored) > len(passages),
        "sessions_drawn_from": sorted(sessions_drawn_from),
        "ranking_method": RANKING_METHOD,
        "ranking_is_relevance_proof": False,
        "internal_secret_flagged_count": internal_secret_flagged_count,
        "scan_scope_limit": SCAN_SCOPE_LIMIT,
        "absence_claimable": False,
        "held_absence_claimable": False,
        "passages": passages,
    }
    result["result_seal"] = _seal(SEAL_PREFIX_RESULT, result)
    return result


def verify_recall_result(
    result: Mapping[str, Any],
    index: Mapping[str, Any],
) -> None:
    """Verify seal AND re-derive every passage, digest, provenance, and context turn from ``index``.

    Rejects supplied recall results whose passages or provenance disagree with the index/corpus,
    even if the result was re-sealed with a valid ``srrs:<sha256>``.
    """
    verify_index_seal(index)
    if not isinstance(result, Mapping) or result.get("schema") != RESULT_SCHEMA:
        raise SessionRecallFailure("invalid_result_schema", f"Expected schema {RESULT_SCHEMA!r}")
    declared_seal = result.get("result_seal")
    if not isinstance(declared_seal, str) or not declared_seal.startswith(SEAL_PREFIX_RESULT):
        raise SessionRecallFailure("missing_result_seal", "Recall result missing valid srrs: seal")
    expected_seal = _seal(SEAL_PREFIX_RESULT, result, omit_keys=("result_seal",))
    if declared_seal != expected_seal:
        raise SessionRecallFailure("result_seal_mismatch", "Recall result seal mismatch")

    if result.get("index_digest") != index.get("index_digest"):
        raise SessionRecallFailure("index_digest_mismatch", "Recall result index_digest does not match supplied index")
    if result.get("corpus_digest") != index.get("corpus_digest"):
        raise SessionRecallFailure("corpus_digest_mismatch", "Recall result corpus_digest does not match supplied index")
    if result.get("absence_claimable") is not False:
        raise SessionRecallFailure("invariant_violation", "absence_claimable must strictly be false")
    if result.get("held_absence_claimable") is not False:
        raise SessionRecallFailure("invariant_violation", "held_absence_claimable must strictly be false")
    if result.get("ranking_is_relevance_proof") is not False:
        raise SessionRecallFailure("invariant_violation", "ranking_is_relevance_proof must strictly be false")

    eff_policy = normalize_policy(index.get("policy"))
    turns: list[dict[str, Any]] = index["turns"]
    by_sid_tidx: dict[tuple[str | None, int | None, str], tuple[int, dict[str, Any]]] = {}
    for pos, t in enumerate(turns):
        by_sid_tidx[(t["session_id"], t["turn_index"], t["passage_digest"])] = (pos, t)

    passages = result.get("passages")
    if not isinstance(passages, list):
        raise SessionRecallFailure("malformed_result", "result.passages must be a list")
    if result.get("hit_count") != len(passages):
        raise SessionRecallFailure("hit_count_mismatch", "result.hit_count disagrees with len(passages)")

    q_spec = result.get("query_spec")
    if not isinstance(q_spec, Mapping):
        raise SessionRecallFailure("malformed_result", "result.query_spec must be an object")
    ctx_b = _require_strict_int(
        q_spec.get("context_before", 0),
        field="query_spec.context_before",
        minimum=0,
        maximum=int(eff_policy["max_context_turns"]),
    )
    ctx_a = _require_strict_int(
        q_spec.get("context_after", 0),
        field="query_spec.context_after",
        minimum=0,
        maximum=int(eff_policy["max_context_turns"]),
    )

    for i, p in enumerate(passages):
        if not isinstance(p, Mapping):
            raise SessionRecallFailure("malformed_result", f"passages[{i}] must be an object")
        text = p.get("text")
        if not isinstance(text, str):
            raise SessionRecallFailure("malformed_result", f"passages[{i}].text must be a string")
        actual_pd = _passage_digest(text)
        if p.get("passage_digest") != actual_pd:
            raise SessionRecallFailure("passage_digest_mismatch", f"passages[{i}] text disagrees with passage_digest")

        lookup_key = (p.get("session_id"), p.get("turn_index"), actual_pd)
        if lookup_key not in by_sid_tidx:
            raise SessionRecallFailure(
                "passage_not_in_corpus",
                f"passages[{i}] ({p.get('session_id')}, {p.get('turn_index')}) not found in index/corpus",
            )
        pos, src_turn = by_sid_tidx[lookup_key]
        if p.get("provenance") != _passage_provenance(src_turn):
            raise SessionRecallFailure(
                "provenance_mismatch",
                f"passages[{i}] provenance disagrees with corpus record",
            )
        exp_before, exp_after, _, _ = _context_window(turns, pos, before=int(ctx_b), after=int(ctx_a))
        if p.get("surrounding_before") != exp_before or p.get("surrounding_after") != exp_after:
            raise SessionRecallFailure(
                "context_mismatch",
                f"passages[{i}] surrounding context disagrees with corpus",
            )


def _export_gate(
    result: Mapping[str, Any],
    *,
    index: Mapping[str, Any],
    purpose: str = "external_export",
    options: Mapping[str, Any] | None = None,
    _scanner: Callable[[Mapping[str, Any], Sequence[str]], Any] | None = None,
) -> dict[str, Any]:
    """Fail-closed secret-scan gate over recall passages for any external export surface."""
    if options is not None:
        _reject_unknown_keys(options, ALLOWED_EXPORT_OPTIONS_KEYS, context="export_options")
    verify_recall_result(result, index)
    eff_policy = normalize_policy(index.get("policy"))
    turns = index["turns"]

    # Map (session_id, turn_index, passage_digest) -> pos for raw neighbor split-secret scanning.
    pos_map = {(t["session_id"], t["turn_index"], t["passage_digest"]): i for i, t in enumerate(turns)}

    exported_blocks: list[dict[str, Any]] = []
    held_blocks: list[dict[str, Any]] = []
    scan_error_triggered = False

    passages = result["passages"]
    pending_verdicts: list[tuple[Mapping[str, Any], dict[str, Any]]] = []
    for p in passages:
        key = (p["session_id"], p["turn_index"], p["passage_digest"])
        pos = pos_map.get(key)
        adj: list[str] = []
        if pos is not None:
            raw_b, raw_a, _, _ = _context_window(turns, pos, before=1, after=1)
            adj.extend(c["text"] for c in raw_b)
            adj.extend(c["text"] for c in raw_a)
        # Also include surrounding turns carried directly inside the recall record.
        adj.extend(c["text"] for c in (p.get("surrounding_before") or []))
        adj.extend(c["text"] for c in (p.get("surrounding_after") or []))

        verdict = scan_block_for_secrets(
            {
                "text": p["text"],
                "provenance": p["provenance"],
                "metadata": turns[pos].get("metadata") if pos is not None else {},
                "session_id": p["session_id"],
                "executor": p["provenance"].get("executor"),
                "role": p["provenance"].get("role"),
                "claimed_labels": p["provenance"].get("claimed_labels") or [],
                "source_rel_path": p["provenance"].get("source_rel_path"),
            },
            adjacent_texts=adj,
            timeout_seconds=float(eff_policy["scan_timeout_seconds"]),
            _scanner=_scanner,
        )
        if verdict["status"] == "scan_error":
            scan_error_triggered = True
        pending_verdicts.append((p, verdict))

    # Fail-closed invariant: if ANY scan errored/timed out, HOLD EVERYTHING.
    if scan_error_triggered:
        for p, verdict in pending_verdicts:
            held_blocks.append(
                {
                    "session_id": p["session_id"],
                    "turn_index": p["turn_index"],
                    "passage_digest": p["passage_digest"],
                    "held_whole": True,
                    "reason_class": sorted(set(verdict["hit_classes"]) | {"secret_scan_error_hold_all"}),
                    "claimed_labels": list(p["provenance"].get("claimed_labels") or []),
                    "label_overridden_by_shape": bool(p["provenance"].get("claimed_labels")),
                }
            )
    else:
        for p, verdict in pending_verdicts:
            if verdict["status"] == "flagged":
                held_blocks.append(
                    {
                        "session_id": p["session_id"],
                        "turn_index": p["turn_index"],
                        "passage_digest": p["passage_digest"],
                        "held_whole": True,
                        "reason_class": verdict["hit_classes"],
                        "claimed_labels": list(p["provenance"].get("claimed_labels") or []),
                        "label_overridden_by_shape": bool(p["provenance"].get("claimed_labels")),
                    }
                )
            else:
                exported_blocks.append(
                    {
                        "session_id": p["session_id"],
                        "turn_index": p["turn_index"],
                        "text": p["text"],
                        "passage_digest": p["passage_digest"],
                        "provenance": copy.deepcopy(p["provenance"]),
                        "has_conflict": p["has_conflict"],
                        "conflicting_digests": list(p["conflicting_digests"]),
                        "secret_scan_status": verdict["status"],
                    }
                )

    export_verdict = (
        "held_all_due_to_scan_error"
        if scan_error_triggered
        else "partial_held"
        if held_blocks
        else "no_blocks"
        if not exported_blocks
        else "exported_within_scan_scope"
    )
    export_id = str((options or {}).get("export_id") or f"export-{result['index_digest'][5:17]}")
    out: dict[str, Any] = {
        "schema": EXPORT_SCHEMA,
        "export_id": export_id,
        "purpose": str((options or {}).get("purpose") or purpose),
        "boundary": EXTERNAL_BOUNDARY,
        "index_digest": result["index_digest"],
        "corpus_digest": result["corpus_digest"],
        "source_result_seal": result["result_seal"],
        "export_verdict": export_verdict,
        "scan_error_hold_all": scan_error_triggered,
        "input_block_count": len(passages),
        "exported_count": len(exported_blocks),
        "held_count": len(held_blocks),
        "held_blocks": held_blocks,
        "exported_blocks": exported_blocks,
        "redacted_and_shipped": False,
        "scan_scope_limit": SCAN_SCOPE_LIMIT,
        "held_absence_claimable": False,
        "absence_claimable": False,
    }
    out["export_seal"] = _seal(SEAL_PREFIX_EXPORT, out)
    return out


def export_recall_bundle(
    result: Mapping[str, Any],
    *,
    index: Mapping[str, Any],
    options: Mapping[str, Any] | None = None,
    _scanner: Callable[[Mapping[str, Any], Sequence[str]], Any] | None = None,
) -> dict[str, Any]:
    """Export recalled passages across the external boundary through the fail-closed secret-scan gate."""
    return _export_gate(result, index=index, purpose="recall_bundle_export", options=options, _scanner=_scanner)


def export_session_kg_triples(
    result: Mapping[str, Any],
    *,
    index: Mapping[str, Any],
    options: Mapping[str, Any] | None = None,
    _scanner: Callable[[Mapping[str, Any], Sequence[str]], Any] | None = None,
) -> dict[str, Any]:
    """Export session/turn references and digests ONLY to KG (never passage text by default)."""
    if options is not None:
        _reject_unknown_keys(options, ALLOWED_EXPORT_OPTIONS_KEYS, context="kg_export_options")
    gated = _export_gate(result, index=index, purpose="kg_reference_export", options=options, _scanner=_scanner)
    triples: list[dict[str, Any]] = []
    root = f"srix:{result['index_digest'][5:21]}"
    prov = result["result_seal"]

    triples.append({"subject": root, "predicate": "session_recall_export_verdict", "object": gated["export_verdict"], "provenance": prov, "inferred": False})
    triples.append({"subject": root, "predicate": "session_recall_exported_count", "object": str(gated["exported_count"]), "provenance": prov, "inferred": False})
    triples.append({"subject": root, "predicate": "session_recall_held_count", "object": str(gated["held_count"]), "provenance": prov, "inferred": False})
    triples.append({"subject": root, "predicate": "session_recall_text_included", "object": "false", "provenance": prov, "inferred": False})
    triples.append({"subject": root, "predicate": "session_recall_absence_claimable", "object": "false", "provenance": prov, "inferred": False})

    for blk in gated["exported_blocks"]:
        sid = blk["session_id"] if blk["session_id"] is not None else "unknown"
        tidx = str(blk["turn_index"]) if blk["turn_index"] is not None else "unknown"
        turn_node = f"turn:{sid}:{tidx}:{blk['passage_digest'][5:17]}"
        triples.append({"subject": root, "predicate": "recalled_turn_ref", "object": turn_node, "provenance": prov, "inferred": False})
        triples.append({"subject": turn_node, "predicate": "passage_digest", "object": blk["passage_digest"], "provenance": prov, "inferred": False})
        if blk["provenance"].get("executor") is not None:
            triples.append({"subject": turn_node, "predicate": "executor_claim", "object": str(blk["provenance"]["executor"]), "provenance": prov, "inferred": False})
        if blk["provenance"].get("timestamp") is not None:
            triples.append({"subject": turn_node, "predicate": "recorded_timestamp", "object": str(blk["provenance"]["timestamp"]), "provenance": prov, "inferred": False})

    for hblk in gated["held_blocks"]:
        sid = hblk["session_id"] if hblk["session_id"] is not None else "unknown"
        tidx = str(hblk["turn_index"]) if hblk["turn_index"] is not None else "unknown"
        hnode = f"held_turn:{sid}:{tidx}:{hblk['passage_digest'][5:17]}"
        triples.append({"subject": root, "predicate": "held_turn_ref", "object": hnode, "provenance": prov, "inferred": False})
        triples.append({"subject": hnode, "predicate": "held_reason_class", "object": ",".join(hblk["reason_class"]), "provenance": prov, "inferred": False})

    return {
        "schema": KG_TRIPLES_SCHEMA,
        "subject": root,
        "boundary": EXTERNAL_BOUNDARY,
        "text_included": False,
        "exported_count": gated["exported_count"],
        "held_count": gated["held_count"],
        "export_verdict": gated["export_verdict"],
        "held_absence_claimable": False,
        "absence_claimable": False,
        "triple_count": len(triples),
        "triples": triples,
    }


def export_patchbay_handoff(
    result: Mapping[str, Any],
    *,
    index: Mapping[str, Any],
    options: Mapping[str, Any] | None = None,
    _scanner: Callable[[Mapping[str, Any], Sequence[str]], Any] | None = None,
) -> dict[str, Any]:
    """Export gated session/turn reference nodes for Patchbay session graph ingestion (inert data only)."""
    gated = _export_gate(result, index=index, purpose="patchbay_session_graph_handoff", options=options, _scanner=_scanner)
    nodes: list[dict[str, Any]] = []
    for i, blk in enumerate(gated["exported_blocks"]):
        sid = blk["session_id"] or "unknown"
        tidx = blk["turn_index"] if blk["turn_index"] is not None else i
        nodes.append(
            {
                "id": f"turn:{sid}:{tidx}",
                "type": "step",
                "label": f"{sid}#t{tidx}",
                "step_key": "raw_session_turn_ref",
                "inputs_hash": blk["passage_digest"],
                "session_id": blk["session_id"],
                "turn_index": blk["turn_index"],
                "executor_claim": blk["provenance"].get("executor"),
                "passage_digest": blk["passage_digest"],
            }
        )
    return {
        "schema": PATCHBAY_HANDOFF_SCHEMA,
        "boundary": EXTERNAL_BOUNDARY,
        "data_only": True,
        "executable": False,
        "text_included": False,
        "export_verdict": gated["export_verdict"],
        "exported_count": gated["exported_count"],
        "held_count": gated["held_count"],
        "held_blocks": gated["held_blocks"],
        "nodes": nodes,
        "held_absence_claimable": False,
        "absence_claimable": False,
    }


def export_promotion_evidence(
    result: Mapping[str, Any],
    *,
    index: Mapping[str, Any],
    memory_id: str,
    statement: str,
    options: Mapping[str, Any] | None = None,
    _scanner: Callable[[Mapping[str, Any], Sequence[str]], Any] | None = None,
) -> dict[str, Any]:
    """Package recalled passages as inert evidence for memory promotion (NEVER auto-promoted).

    Caller MUST pass the resulting candidate record through ``mem_core.promotion.create_promotion_proposal``
    and ``evaluate_promotion_gate`` (grove A/B Student-t CI gate).
    """
    if not isinstance(memory_id, str) or not memory_id.strip():
        raise SessionRecallFailure("type_error", "memory_id must be a non-empty string")
    if not isinstance(statement, str) or not statement.strip():
        raise SessionRecallFailure("type_error", "statement must be a non-empty string")
    gated = _export_gate(result, index=index, purpose="promotion_evidence_candidate", options=options, _scanner=_scanner)
    # Fail closed: if statement itself carries a secret, refuse promotion evidence packaging.
    stmt_scan = scan_block_for_secrets({"text": statement}, _scanner=_scanner)
    if stmt_scan["status"] != "clean_within_scan_scope":
        raise SessionRecallFailure(
            "secret_in_statement",
            f"Promotion evidence statement blocked by secret scan: {stmt_scan['hit_classes']}",
        )
    if not gated["exported_blocks"]:
        raise SessionRecallFailure(
            "no_clean_evidence",
            "Cannot create promotion evidence candidate: zero blocks passed the fail-closed secret-scan gate",
        )
    evidence_refs = [
        {
            "session_id": blk["session_id"],
            "turn_index": blk["turn_index"],
            "passage_digest": blk["passage_digest"],
            "executor_claim": blk["provenance"].get("executor"),
        }
        for blk in gated["exported_blocks"]
    ]
    return {
        "schema": PROMOTION_EVIDENCE_SCHEMA,
        "boundary": EXTERNAL_BOUNDARY,
        "auto_promoted": False,
        "requires_grove_ab_gate": True,
        "export_verdict": gated["export_verdict"],
        "held_count": gated["held_count"],
        "held_blocks": gated["held_blocks"],
        "memory": {
            "memory_id": memory_id.strip(),
            "statement": statement.strip(),
            "provenance": {
                "source_ref": result["result_seal"],
                "evidence_id": result["result_seal"],
                "observed_at_utc": None,
                "supporting_turns": evidence_refs,
            },
        },
        "held_absence_claimable": False,
        "absence_claimable": False,
    }
