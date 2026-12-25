"""Pure-stdlib fleet budget ledger with receipt-bound debits & coverage honesty.

Original stdlib implementation (no new dependencies):
- Parses manifests, receipts, and debits strictly as inert JSON data (never executed),
  rejecting non-finite JSON constants (`NaN`, `Infinity`, `-Infinity`).
- Declares budgets per `harness` and/or `run` scope with `cap_pct`, `max_tokens`, and
  `max_loops` limits.
- Binds every debit to a checksum-verified receipt (`compose_core.receipt/1` `compb:`
  or payload-sealed `sha256`) and a canonical `debit_digest` (plus optional `step_id`
  and `harness` cross-checks against the receipt's `steps`).
- Fails closed on over-budget spend (even when other debits are unknown), forged or
  unbound debits, unverified/missing receipts, symlink/path escapes, string/bool/NaN/
  Infinity/negative/float-for-int amounts, and duplicate declarations.
- Reports balance and coverage honestly: unknown spend is NEVER treated as zero;
  `remaining` is `null` whenever spend coverage is incomplete, and
  `absence_claimable` is strictly `false` when any spend or receipt step is uncovered.
- Redacts local paths and strips control characters from labels; flags suspicious
  exec/directive patterns as inert data.
"""

from __future__ import annotations

import hmac
import json
import math
from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_text

BUDGET_LEDGER_SCHEMA = "gov_core.budget_ledger/1"
BUDGET_REPORT_SCHEMA = "gov_core.budget_ledger_pipeline_report/1"

VALID_SCOPE_TYPES = frozenset({"harness", "run"})
VALID_SPEND_COVERAGE = frozenset({"complete", "partial", "unknown"})
VALID_DEBIT_SPEND_STATUS = frozenset({"known", "partial", "unknown"})
DIMENSION_SPECS: tuple[tuple[str, str], ...] = (
    ("cap_pct", "spend_pct"),
    ("max_tokens", "tokens"),
    ("max_loops", "loops"),
)

MAX_BUDGETS = 1_000
MAX_DEBITS = 10_000
MAX_RECEIPTS = 1_000
MAX_LABEL_BYTES = 256
MAX_ID_BYTES = 160

_CONTROL_CHAR_RX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HEX64_RX = re.compile(r"^[0-9a-f]{64}$")
_COMPB_RX = re.compile(r"^compb:[0-9a-f]{64}$")
_PREFIXED_DIGEST_RX = re.compile(r"^[a-z][a-z0-9_]{1,16}:[0-9a-f]{64}$")
_SAFE_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,159}$")
_LOCAL_PATH_RX = re.compile(r"(?i)(?:[A-Za-z]:\\|/Users/|/home/[^/\s]+/)[^\s\"']*")

_SUSPICIOUS_EXEC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("python_eval_exec", re.compile(r"\b(?:eval|exec|compile)\s*\(", re.IGNORECASE)),
    ("python_import", re.compile(r"\b__import__\s*\(", re.IGNORECASE)),
    ("subprocess_or_os_system", re.compile(r"\b(?:subprocess|os\.system|os\.popen|shutil\.rmtree)\b", re.IGNORECASE)),
    ("shell_command_subst", re.compile(r"\$\([^)]+\)|`[^`]+`")),
    ("html_script_tag", re.compile(r"<\s*script\b", re.IGNORECASE)),
    ("prompt_directive_override", re.compile(r"\bignore\s+(?:all\s+)?previous\s+instructions\b", re.IGNORECASE)),
)


def _strip_control_chars(text: str) -> str:
    return _CONTROL_CHAR_RX.sub("", text)


def _scan_inert_patterns(text: str) -> list[str]:
    return [name for name, pattern in _SUSPICIOUS_EXEC_PATTERNS if pattern.search(text)]


def _sanitize_label(raw: Any, *, fallback: str, flags: list[dict[str, str]], ref: str) -> str:
    """Return a bounded, inert, generic plain-text label with local paths redacted."""
    text = str(raw if raw is not None else "").strip()
    if not text:
        return fallback
    cleaned = _strip_control_chars(text)
    if _LOCAL_PATH_RX.search(cleaned):
        cleaned = _LOCAL_PATH_RX.sub("<path>", cleaned)
    hits = _scan_inert_patterns(cleaned)
    if hits:
        flags.append({"ref": ref, "patterns": ",".join(hits), "action": "kept_as_inert_data"})
    encoded = cleaned.encode("utf-8")
    if len(encoded) > MAX_LABEL_BYTES:
        cleaned = encoded[:MAX_LABEL_BYTES].decode("utf-8", errors="ignore").rstrip()
    return cleaned or fallback


def _strict_json_canonical(data: Any) -> str:
    try:
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except ValueError as exc:
        raise TargetFailure("malformed", f"Non-finite JSON value rejected: {exc}", operation="budget_ledger") from exc


def _reject_json_constant(token: str) -> Any:
    raise TargetFailure(
        "malformed",
        f"Non-finite JSON numeric constant rejected (fail closed): {token}",
        operation="strict_read_json",
        format="json",
    )


def strict_read_json(path: str | Path, max_bytes: int, *, operation: str = "strict_read_json") -> Any:
    """Read bounded JSON strictly refusing NaN, Infinity, and -Infinity constants."""
    text = bounded_read_text(path, max_bytes, operation=operation)
    try:
        return json.loads(text, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise TargetFailure(
            "malformed",
            f"Invalid JSON in {Path(path).name}: {exc}",
            operation=operation,
            path=path,
            format="json",
        ) from exc


def _require_id(raw: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(raw, str):
        raise TargetFailure("malformed", f"Field {field_name!r} must be a non-empty string", operation=operation)
    val = _strip_control_chars(raw).strip()
    if not val or len(val.encode("utf-8")) > MAX_ID_BYTES:
        raise TargetFailure("malformed", f"Field {field_name!r} is empty or exceeds {MAX_ID_BYTES} bytes", operation=operation)
    if not _SAFE_ID_RX.match(val):
        raise TargetFailure("malformed", f"Field {field_name!r} contains disallowed characters: {val!r}", operation=operation)
    return val


def _require_strict_bool(value: Any, *, field_name: str, operation: str) -> bool:
    if not isinstance(value, bool):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a strict boolean (true/false), got {type(value).__name__}",
            operation=operation,
        )
    return value


def _require_scope_type(raw: Any, *, field_name: str, operation: str) -> str:
    if not isinstance(raw, str):
        raise TargetFailure("malformed", f"Field {field_name!r} must be one of {sorted(VALID_SCOPE_TYPES)}", operation=operation)
    val = raw.strip().lower()
    if val not in VALID_SCOPE_TYPES:
        raise TargetFailure(
            "malformed",
            f"Invalid {field_name!r} value {raw!r}; expected one of {sorted(VALID_SCOPE_TYPES)}",
            operation=operation,
        )
    return val


def _require_optional_pct(value: Any, *, field_name: str, operation: str) -> float | None:
    """Validate an optional finite percentage in [0.0, 100.0] (rejects bool, str, NaN, Inf, negatives, >100)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a finite number in [0, 100] or null, got {type(value).__name__}",
            operation=operation,
        )
    num = float(value)
    if not math.isfinite(num) or num < 0.0 or num > 100.0:
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a finite number in [0, 100], got {value!r}",
            operation=operation,
        )
    return round(num, 6)


def _require_optional_nonneg_int(value: Any, *, field_name: str, operation: str) -> int | None:
    """Validate an optional non-negative strict integer (rejects bool, float, str, NaN, Inf, negatives)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a non-negative integer or null, got {type(value).__name__}",
            operation=operation,
        )
    if value < 0:
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be >= 0, got {value!r}",
            operation=operation,
        )
    return value


def _is_valid_digest_token(token: str) -> bool:
    return bool(_HEX64_RX.match(token) or _COMPB_RX.match(token) or _PREFIXED_DIGEST_RX.match(token))


def _resolve_receipt_path(base_dir: Path, raw_ref: str, *, operation: str) -> Path:
    """Resolve a receipt file path confined inside ``base_dir`` without following symlinks outside it."""
    if not raw_ref or "\x00" in raw_ref:
        raise TargetFailure("malformed", "Receipt path reference is empty or contains NUL", operation=operation)
    rel = Path(raw_ref)
    if rel.is_absolute():
        raise TargetFailure("access", f"Absolute receipt path refused: {raw_ref!r}", operation=operation)
    base_resolved = base_dir.resolve()
    candidate = base_dir / rel
    if candidate.is_symlink():
        raise TargetFailure("access", f"Symlinked receipt file refused: {raw_ref!r}", operation=operation)
    for parent in candidate.parents:
        if parent == base_resolved:
            break
        if parent.is_relative_to(base_resolved) and parent.is_symlink():
            raise TargetFailure("access", f"Symlinked receipt directory refused: {raw_ref!r}", operation=operation)
    try:
        resolved = candidate.resolve()
        resolved.relative_to(base_resolved)
    except (ValueError, OSError) as exc:
        raise TargetFailure("access", f"Receipt path escapes manifest directory: {raw_ref!r}", operation=operation) from exc
    if not resolved.is_file():
        raise TargetFailure("integrity", f"Missing required receipt file: {raw_ref!r}", operation=operation, format="receipt")
    return resolved


def _verify_and_normalize_receipt(
    receipt_obj: Any,
    *,
    expected_ref: str | None = None,
    operation: str = "evaluate_budget_ledger",
) -> dict[str, Any]:
    """Validate a receipt dict and require a verifiable canonical digest."""
    if not isinstance(receipt_obj, dict):
        raise TargetFailure("malformed", "Receipt record must be a JSON object", operation=operation, format="receipt")
    receipt_id = str(receipt_obj.get("receipt_id") or receipt_obj.get("bundle_id") or "").strip()
    if not receipt_id or not _is_valid_digest_token(receipt_id):
        raise TargetFailure(
            "integrity",
            f"Receipt {expected_ref or '<inline>'!r} missing valid digest receipt_id",
            operation=operation,
            format="receipt",
            integrity_check="receipt_id_format",
        )

    is_compb = bool(_COMPB_RX.match(receipt_id))
    declared_sha = receipt_obj.get("sha256")
    payload_verified = False
    payload_obj: Any = None
    if declared_sha is not None:
        if not isinstance(declared_sha, str):
            raise TargetFailure("integrity", f"Receipt {receipt_id!r} has malformed sha256 digest", operation=operation, format="receipt")
        dsha = declared_sha.strip().lower()
        if not _HEX64_RX.match(dsha):
            raise TargetFailure("integrity", f"Receipt {receipt_id!r} has malformed sha256 digest", operation=operation, format="receipt")
        if "payload" in receipt_obj:
            payload_obj = receipt_obj["payload"]
            if not isinstance(payload_obj, dict) or not payload_obj:
                raise TargetFailure(
                    "integrity",
                    f"Receipt {receipt_id!r} payload must be a non-empty JSON object (fail closed)",
                    operation=operation,
                    format="receipt",
                    integrity_check="payload_empty_or_invalid",
                )
            actual_sha = sha256_hex(_strict_json_canonical(payload_obj))
            if not hmac.compare_digest(actual_sha, dsha):
                raise TargetFailure(
                    "integrity",
                    f"Receipt {receipt_id!r} payload sha256 mismatch",
                    operation=operation,
                    format="receipt",
                    integrity_check="payload_sha256",
                )
            if not is_compb:
                rid_hex = receipt_id.split(":", 1)[1].lower() if ":" in receipt_id else receipt_id.lower()
                if not hmac.compare_digest(rid_hex, dsha):
                    raise TargetFailure(
                        "integrity",
                        f"Receipt {receipt_id!r} digest does not match payload sha256 (arbitrary hex rejected)",
                        operation=operation,
                        format="receipt",
                        integrity_check="receipt_id_payload_mismatch",
                    )
            payload_verified = True

    outer_steps = receipt_obj.get("steps")
    if outer_steps is not None and not isinstance(outer_steps, list):
        raise TargetFailure("malformed", f"Receipt {receipt_id!r} field 'steps' must be a list", operation=operation, format="receipt")

    if is_compb:
        if str(receipt_obj.get("schema") or "") == "compose_core.receipt/1" and isinstance(outer_steps, list):
            core_body = {k: v for k, v in receipt_obj.items() if k != "receipt_id"}
            expected_id = "compb:" + sha256_hex(_strict_json_canonical(core_body))
            if not hmac.compare_digest(expected_id, receipt_id):
                raise TargetFailure(
                    "integrity",
                    f"Composition receipt checksum mismatch for {receipt_id[:18]}",
                    operation=operation,
                    format="receipt",
                    integrity_check="receipt_id",
                )
            checksum_verified = True
            steps = outer_steps
        else:
            checksum_verified = False
            steps = None
    else:
        checksum_verified = payload_verified
        if payload_verified:
            assert isinstance(payload_obj, dict)
            payload_steps = payload_obj.get("steps")
            if payload_steps is not None and not isinstance(payload_steps, list):
                raise TargetFailure("malformed", f"Receipt {receipt_id!r} payload field 'steps' must be a list", operation=operation, format="receipt")
            if outer_steps is not None and (payload_steps is None or outer_steps != payload_steps):
                raise TargetFailure(
                    "integrity",
                    f"Receipt {receipt_id!r} outer 'steps' are not covered by payload sha256 (fail closed)",
                    operation=operation,
                    format="receipt",
                    integrity_check="payload_steps_unsealed",
                )
            steps = payload_steps
        else:
            steps = None

    if not checksum_verified:
        raise TargetFailure(
            "integrity",
            f"Unverified receipt {receipt_id!r} rejected (fail closed: requires verifiable compb or payload sha256)",
            operation=operation,
            format="receipt",
            integrity_check="receipt_checksum_verified",
        )

    step_budget_verdict: str | None = None
    step_budget_steps_used: float | None = None
    if (
        payload_verified
        and isinstance(payload_obj, dict)
        and str(payload_obj.get("schema") or "") == "gov_core.step_budget_ledger/1"
    ):
        from .step_budget import verify_step_budget_ledger

        verified_sb = verify_step_budget_ledger(payload_obj, require_seal=True)
        step_budget_verdict = str(verified_sb["verdict"])
        step_budget_steps_used = float(verified_sb["steps_used"])
        # Internal tool steps are verified by verify_step_budget_ledger, not compose-recipe steps.
        steps = None

    steps_by_id: dict[str, dict[str, Any]] = {}
    step_entries_by_id: dict[str, list[dict[str, Any]]] = {}
    duplicate_step_counts: dict[str, int] = {}
    anonymous_step_indices: list[int] = []
    if isinstance(steps, list):
        for idx, st in enumerate(steps):
            if not isinstance(st, dict):
                raise TargetFailure("malformed", f"Receipt {receipt_id!r} step at index {idx} must be an object", operation=operation, format="receipt")
            raw_sid = st.get("step_id") if "step_id" in st else st.get("id")
            if raw_sid is None or (isinstance(raw_sid, str) and not raw_sid.strip()):
                anonymous_step_indices.append(idx)
                continue
            sid = _require_id(raw_sid, field_name=f"receipt[{receipt_id}].steps[{idx}].step_id", operation=operation)
            if sid in steps_by_id:
                duplicate_step_counts[sid] = duplicate_step_counts.get(sid, 0) + 1
                step_entries_by_id[sid].append(st)
            else:
                steps_by_id[sid] = st
                step_entries_by_id[sid] = [st]

    return {
        "receipt_id": receipt_id,
        "schema": str(receipt_obj.get("schema") or "generic_receipt/1"),
        "checksum_verified": True,
        "digest": sha256_hex(_strict_json_canonical(receipt_obj)),
        "steps_by_id": steps_by_id,
        "step_entries_by_id": step_entries_by_id,
        "step_count": len(steps) if isinstance(steps, list) else 0,
        "duplicate_step_counts": duplicate_step_counts,
        "duplicate_step_count": sum(duplicate_step_counts.values()),
        "anonymous_step_indices": anonymous_step_indices,
        "anonymous_step_count": len(anonymous_step_indices),
        "has_steps": isinstance(steps, list),
        "step_budget_verdict": step_budget_verdict,
        "step_budget_steps_used": step_budget_steps_used,
    }


def normalize_spend_status(
    spend_status: Any,
    *,
    spend_pct: float | None,
    tokens: int | None,
    loops: int | None,
    operation: str = "normalize_spend_status",
) -> str:
    """Return the effective debit spend status: explicit value, else derived (`unknown` if all amounts null, else `known`)."""
    if spend_status is None:
        return "unknown" if all(v is None for v in (spend_pct, tokens, loops)) else "known"
    if not isinstance(spend_status, str) or spend_status.strip().lower() not in VALID_DEBIT_SPEND_STATUS:
        raise TargetFailure(
            "malformed",
            f"Invalid spend_status {spend_status!r}; expected one of {sorted(VALID_DEBIT_SPEND_STATUS)}",
            operation=operation,
        )
    return spend_status.strip().lower()


def debit_binding_payload(
    *,
    debit_id: str,
    scope_type: str,
    scope_id: str,
    receipt_id: str,
    receipt_digest: str,
    spend_pct: float | None = None,
    tokens: int | None = None,
    loops: int | None = None,
    step_id: str | None = None,
    spend_status: str | None = None,
) -> dict[str, Any]:
    """Build the canonical debit binding object hashed into ``debit_digest`` (includes normalized spend_status)."""
    op = "debit_binding_payload"
    norm_pct = _require_optional_pct(spend_pct, field_name="spend_pct", operation=op)
    norm_tokens = _require_optional_nonneg_int(tokens, field_name="tokens", operation=op)
    norm_loops = _require_optional_nonneg_int(loops, field_name="loops", operation=op)
    norm_status = normalize_spend_status(spend_status, spend_pct=norm_pct, tokens=norm_tokens, loops=norm_loops, operation=op)
    if not isinstance(receipt_digest, str) or not _HEX64_RX.match(receipt_digest.strip().lower()):
        raise TargetFailure("malformed", "Field 'receipt_digest' must be a 64-hex sha256 digest", operation=op)
    return {
        "debit_id": _require_id(debit_id, field_name="debit_id", operation=op),
        "scope_type": _require_scope_type(scope_type, field_name="scope_type", operation=op),
        "scope_id": _require_id(scope_id, field_name="scope_id", operation=op),
        "receipt_id": _require_id(receipt_id, field_name="receipt_id", operation=op),
        "receipt_digest": receipt_digest.strip().lower(),
        "spend_pct": norm_pct,
        "tokens": norm_tokens,
        "loops": norm_loops,
        "spend_status": norm_status,
        "step_id": _require_id(step_id, field_name="step_id", operation=op) if step_id is not None else None,
    }


def compute_debit_digest(
    *,
    debit_id: str,
    scope_type: str,
    scope_id: str,
    receipt_id: str,
    receipt_digest: str,
    spend_pct: float | None = None,
    tokens: int | None = None,
    loops: int | None = None,
    step_id: str | None = None,
    spend_status: str | None = None,
) -> str:
    """Compute the SHA-256 hex digest binding a debit record to a verified receipt."""
    payload = debit_binding_payload(
        debit_id=debit_id,
        scope_type=scope_type,
        scope_id=scope_id,
        receipt_id=receipt_id,
        receipt_digest=receipt_digest,
        spend_pct=spend_pct,
        tokens=tokens,
        loops=loops,
        step_id=step_id,
        spend_status=spend_status,
    )
    return sha256_hex(_strict_json_canonical(payload))


def receipt_canonical_digest(receipt_obj: dict[str, Any]) -> str:
    """Return the canonical SHA-256 hex digest of a receipt dict (used for debit binding)."""
    if not isinstance(receipt_obj, dict):
        raise TargetFailure("malformed", "Receipt must be a JSON object", operation="receipt_canonical_digest")
    return sha256_hex(_strict_json_canonical(receipt_obj))


def _load_receipts(
    spec: dict[str, Any],
    *,
    base_dir: Path | None,
    budgets: Budgets,
    operation: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    receipts_by_id: dict[str, dict[str, Any]] = {}
    receipt_aliases: dict[str, str] = {}

    raw_receipt_files = spec.get("receipt_files") or []
    if not isinstance(raw_receipt_files, list):
        raise TargetFailure("malformed", "Field 'receipt_files' must be a list", operation=operation)
    if len(raw_receipt_files) > MAX_RECEIPTS:
        raise TargetFailure("truncated", f"receipt_files exceeds limit {MAX_RECEIPTS}", operation=operation)
    for rf in raw_receipt_files:
        if not isinstance(rf, str) or not rf.strip():
            raise TargetFailure("malformed", "Each entry in 'receipt_files' must be a non-empty relative path", operation=operation)
        if base_dir is None:
            raise TargetFailure("integrity", f"Cannot resolve receipt file {rf!r} without base_dir", operation=operation, format="receipt")
        resolved = _resolve_receipt_path(base_dir, rf.strip(), operation=operation)
        rec_obj = strict_read_json(resolved, budgets.max_bytes, operation=operation)
        norm = _verify_and_normalize_receipt(rec_obj, expected_ref=rf.strip(), operation=operation)
        receipts_by_id[norm["receipt_id"]] = norm
        receipt_aliases[rf.strip()] = norm["receipt_id"]

    raw_receipts = spec.get("receipts") or []
    if isinstance(raw_receipts, dict):
        if len(raw_receipts) > MAX_RECEIPTS:
            raise TargetFailure("truncated", f"receipts exceeds limit {MAX_RECEIPTS}", operation=operation)
        for alias, rec_obj in raw_receipts.items():
            norm = _verify_and_normalize_receipt(rec_obj, expected_ref=str(alias), operation=operation)
            receipts_by_id[norm["receipt_id"]] = norm
            receipt_aliases[str(alias)] = norm["receipt_id"]
    elif isinstance(raw_receipts, list):
        if len(raw_receipts) > MAX_RECEIPTS:
            raise TargetFailure("truncated", f"receipts exceeds limit {MAX_RECEIPTS}", operation=operation)
        for rec_obj in raw_receipts:
            norm = _verify_and_normalize_receipt(rec_obj, operation=operation)
            receipts_by_id[norm["receipt_id"]] = norm
    else:
        raise TargetFailure("malformed", "Field 'receipts' must be a list or object", operation=operation)

    return receipts_by_id, receipt_aliases


def evaluate_budget_ledger(
    spec: dict[str, Any],
    *,
    base_dir: Path | None = None,
    source_label: str = "<budget_ledger>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Evaluate declared fleet budgets against receipt-bound debits with honest balance & coverage."""
    op = "evaluate_budget_ledger"
    b = budgets or Budgets()
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "Budget ledger spec must be a JSON object", operation=op)

    require_debit_binding = _require_strict_bool(spec.get("require_debit_binding", True), field_name="require_debit_binding", operation=op)
    fail_on_over_budget = _require_strict_bool(spec.get("fail_on_over_budget", True), field_name="fail_on_over_budget", operation=op)

    flags: list[dict[str, str]] = []
    ledger_id = _require_id(spec.get("ledger_id") or "fleet-ledger-001", field_name="ledger_id", operation=op)
    ledger_label = _sanitize_label(spec.get("label") or ledger_id, fallback=ledger_id, flags=flags, ref=ledger_id)

    # 1. Load & checksum-verify receipts.
    receipts_by_id, receipt_aliases = _load_receipts(spec, base_dir=base_dir, budgets=b, operation=op)

    # 2. Parse declared budgets per (scope_type, scope_id).
    raw_budgets = spec.get("budgets")
    if not isinstance(raw_budgets, list) or not raw_budgets:
        raise TargetFailure("malformed", "Field 'budgets' must be a non-empty list of budget declarations", operation=op)
    if len(raw_budgets) > MAX_BUDGETS:
        raise TargetFailure("truncated", f"Budget count {len(raw_budgets)} exceeds MAX_BUDGETS={MAX_BUDGETS}", operation=op)

    declared_budgets: dict[tuple[str, str], dict[str, Any]] = {}
    for idx, item in enumerate(raw_budgets):
        if not isinstance(item, dict):
            raise TargetFailure("malformed", f"Budget entry at index {idx} must be an object", operation=op)
        stype = _require_scope_type(item.get("scope_type"), field_name=f"budgets[{idx}].scope_type", operation=op)
        sid = _require_id(item.get("scope_id"), field_name=f"budgets[{idx}].scope_id", operation=op)
        skey = (stype, sid)
        if skey in declared_budgets:
            raise TargetFailure("conflict", f"Duplicate budget declaration for {stype}:{sid}", operation=op)
        blabel = _sanitize_label(item.get("label") or f"{stype}:{sid}", fallback=f"{stype}:{sid}", flags=flags, ref=f"{stype}:{sid}")
        cap_pct = _require_optional_pct(item.get("cap_pct"), field_name=f"budgets[{idx}].cap_pct", operation=op)
        max_tokens = _require_optional_nonneg_int(item.get("max_tokens"), field_name=f"budgets[{idx}].max_tokens", operation=op)
        max_loops = _require_optional_nonneg_int(item.get("max_loops"), field_name=f"budgets[{idx}].max_loops", operation=op)
        if cap_pct is None and max_tokens is None and max_loops is None:
            raise TargetFailure(
                "malformed",
                f"Budget {stype}:{sid} must declare at least one limit (cap_pct, max_tokens, or max_loops)",
                operation=op,
            )
        expected_debits = _require_optional_nonneg_int(
            item.get("expected_debit_count"),
            field_name=f"budgets[{idx}].expected_debit_count",
            operation=op,
        )
        raw_scov = item.get("spend_coverage", "complete")
        if not isinstance(raw_scov, str) or raw_scov.strip().lower() not in VALID_SPEND_COVERAGE:
            raise TargetFailure(
                "malformed",
                f"Budget {stype}:{sid} invalid spend_coverage {raw_scov!r}; expected one of {sorted(VALID_SPEND_COVERAGE)}",
                operation=op,
            )
        declared_budgets[skey] = {
            "scope_type": stype,
            "scope_id": sid,
            "label": blabel,
            "limits": {
                "cap_pct": cap_pct,
                "max_tokens": max_tokens,
                "max_loops": max_loops,
            },
            "expected_debit_count": expected_debits,
            "declared_spend_coverage": raw_scov.strip().lower(),
        }

    # 3. Validate and bind debits to checksum-verified receipts.
    raw_debits = spec.get("debits")
    if raw_debits is None:
        raw_debits = []
    if not isinstance(raw_debits, list):
        raise TargetFailure("malformed", "Field 'debits' must be a list", operation=op)
    if len(raw_debits) > MAX_DEBITS:
        raise TargetFailure("truncated", f"Debit count {len(raw_debits)} exceeds MAX_DEBITS={MAX_DEBITS}", operation=op)

    debits: list[dict[str, Any]] = []
    seen_debit_ids: set[str] = set()
    seen_step_claims: set[tuple[str, str, str, str]] = set()
    debits_by_scope: dict[tuple[str, str], list[dict[str, Any]]] = {k: [] for k in declared_budgets}
    covered_receipt_steps: set[tuple[str, str]] = set()
    unverified_binding_count = 0

    for idx, item in enumerate(raw_debits):
        if not isinstance(item, dict):
            raise TargetFailure("malformed", f"Debit entry at index {idx} must be an object", operation=op)
        did = _require_id(item.get("debit_id"), field_name=f"debits[{idx}].debit_id", operation=op)
        if did in seen_debit_ids:
            raise TargetFailure("conflict", f"Duplicate debit_id {did!r}", operation=op)
        seen_debit_ids.add(did)

        stype = _require_scope_type(item.get("scope_type"), field_name=f"debits[{idx}].scope_type", operation=op)
        sid = _require_id(item.get("scope_id"), field_name=f"debits[{idx}].scope_id", operation=op)
        skey = (stype, sid)
        if skey not in declared_budgets:
            raise TargetFailure(
                "integrity",
                f"Debit {did!r} targets undeclared budget scope {stype}:{sid} (fail closed)",
                operation=op,
                format="budget_ledger",
                integrity_check="undeclared_budget_scope",
            )
        dlabel = _sanitize_label(item.get("label") or did, fallback=did, flags=flags, ref=did)

        raw_rec_ref = item.get("receipt_ref") or item.get("receipt_id")
        if not isinstance(raw_rec_ref, str) or not raw_rec_ref.strip():
            raise TargetFailure(
                "integrity",
                f"Debit {did!r} missing required receipt_id/receipt_ref (fail closed)",
                operation=op,
                format="receipt",
                integrity_check="debit_receipt_required",
            )
        ref_str = raw_rec_ref.strip()
        if ref_str in receipts_by_id:
            rec_norm = receipts_by_id[ref_str]
        elif ref_str in receipt_aliases:
            rec_norm = receipts_by_id[receipt_aliases[ref_str]]
        elif base_dir is not None and ref_str.endswith(".json"):
            resolved_p = _resolve_receipt_path(base_dir, ref_str, operation=op)
            rec_obj = strict_read_json(resolved_p, b.max_bytes, operation=op)
            rec_norm = _verify_and_normalize_receipt(rec_obj, expected_ref=ref_str, operation=op)
            receipts_by_id[rec_norm["receipt_id"]] = rec_norm
            receipt_aliases[ref_str] = rec_norm["receipt_id"]
        else:
            raise TargetFailure(
                "integrity",
                f"Debit {did!r} references missing or unverified receipt {ref_str!r} (fail closed)",
                operation=op,
                format="receipt",
                integrity_check="debit_receipt_present",
            )

        raw_spend_status = item.get("spend_status")
        if raw_spend_status is not None and (
            not isinstance(raw_spend_status, str) or raw_spend_status.strip().lower() not in VALID_DEBIT_SPEND_STATUS
        ):
            raise TargetFailure(
                "malformed",
                f"Debit {did!r} invalid spend_status {raw_spend_status!r}; expected one of {sorted(VALID_DEBIT_SPEND_STATUS)}",
                operation=op,
            )

        spend_pct = _require_optional_pct(item.get("spend_pct"), field_name=f"debits[{idx}].spend_pct", operation=op)
        tokens = _require_optional_nonneg_int(item.get("tokens"), field_name=f"debits[{idx}].tokens", operation=op)
        loops = _require_optional_nonneg_int(item.get("loops"), field_name=f"debits[{idx}].loops", operation=op)

        spend_status = normalize_spend_status(raw_spend_status, spend_pct=spend_pct, tokens=tokens, loops=loops, operation=op)

        if spend_status == "unknown" and any(v is not None for v in (spend_pct, tokens, loops)):
            raise TargetFailure(
                "malformed",
                f"Debit {did!r} declares spend_status='unknown' but supplies numeric amount(s); unknown spend must be null, never 0",
                operation=op,
            )

        sb_verdict = rec_norm.get("step_budget_verdict")
        if sb_verdict is not None:
            if sb_verdict == "unknown":
                if spend_status != "unknown" or any(v is not None for v in (spend_pct, tokens, loops)):
                    raise TargetFailure(
                        "integrity",
                        f"Debit {did!r} bound to unbudgeted step-budget run (verdict=unknown) must declare spend_status='unknown' with null amounts",
                        operation=op,
                        format="budget_ledger",
                        integrity_check="step_budget_debit_honesty",
                    )
            elif sb_verdict in ("terminated_without_summary", "terminated_gracefully", "incomplete"):
                if spend_status == "known":
                    raise TargetFailure(
                        "integrity",
                        f"Debit {did!r} bound to {sb_verdict} step-budget run cannot debit as complete/known spend",
                        operation=op,
                        format="budget_ledger",
                        integrity_check="step_budget_debit_honesty",
                    )
                supplied_nums = [v for v in (spend_pct, tokens, loops) if v is not None]
                if spend_status == "partial" and supplied_nums and all(float(v) == 0.0 for v in supplied_nums):
                    raise TargetFailure(
                        "integrity",
                        f"Debit {did!r} bound to {sb_verdict} step-budget run cannot debit zero spend",
                        operation=op,
                        format="budget_ledger",
                        integrity_check="step_budget_debit_honesty",
                    )

        raw_step_id = item.get("step_id")
        step_id: str | None = None
        if raw_step_id is not None:
            step_id = _require_id(raw_step_id, field_name=f"debits[{idx}].step_id", operation=op)
            if not rec_norm["has_steps"]:
                raise TargetFailure(
                    "integrity",
                    f"Forged debit {did!r}: step_id {step_id!r} cannot be claimed on stepless receipt {rec_norm['receipt_id']!r}",
                    operation=op,
                    format="budget_ledger",
                    integrity_check="forged_debit_step",
                )
            step_entries = rec_norm["step_entries_by_id"].get(step_id)
            if not step_entries:
                raise TargetFailure(
                    "integrity",
                    f"Forged debit {did!r}: step_id {step_id!r} not present in receipt {rec_norm['receipt_id']!r}",
                    operation=op,
                    format="budget_ledger",
                    integrity_check="forged_debit_step",
                )
            if stype == "harness":
                for step_entry in step_entries:
                    step_harness = step_entry.get("harness")
                    if step_harness is not None and str(step_harness).strip() and str(step_harness).strip() != sid:
                        raise TargetFailure(
                            "integrity",
                            f"Forged debit {did!r}: receipt step {step_id!r} belongs to harness {str(step_harness)!r}, not {sid!r}",
                            operation=op,
                            format="budget_ledger",
                            integrity_check="forged_debit_harness",
                        )
            claim_key = (stype, sid, rec_norm["receipt_id"], step_id)
            if claim_key in seen_step_claims:
                raise TargetFailure(
                    "integrity",
                    f"Step replay rejected: debit {did!r} reuses receipt step {step_id!r} for {stype}:{sid} (fail closed)",
                    operation=op,
                    format="budget_ledger",
                    integrity_check="step_replay",
                )
            seen_step_claims.add(claim_key)
            covered_receipt_steps.add((rec_norm["receipt_id"], step_id))

        expected_digest = compute_debit_digest(
            debit_id=did,
            scope_type=stype,
            scope_id=sid,
            receipt_id=rec_norm["receipt_id"],
            receipt_digest=rec_norm["digest"],
            spend_pct=spend_pct,
            tokens=tokens,
            loops=loops,
            step_id=step_id,
            spend_status=spend_status,
        )
        raw_digest = item.get("debit_digest")
        binding_verified = False
        if raw_digest is not None:
            if not isinstance(raw_digest, str) or not _HEX64_RX.match(raw_digest.strip().lower()):
                raise TargetFailure(
                    "integrity",
                    f"Forged debit {did!r}: malformed debit_digest (expected 64-hex sha256)",
                    operation=op,
                    format="budget_ledger",
                    integrity_check="debit_binding",
                )
            if not hmac.compare_digest(raw_digest.strip().lower(), expected_digest):
                raise TargetFailure(
                    "integrity",
                    f"Forged debit {did!r}: debit_digest mismatch against receipt {rec_norm['receipt_id'][:18]}",
                    operation=op,
                    format="budget_ledger",
                    integrity_check="debit_binding",
                )
            binding_verified = True
        elif require_debit_binding:
            raise TargetFailure(
                "integrity",
                f"Unbound debit {did!r}: missing required debit_digest (fail closed)",
                operation=op,
                format="budget_ledger",
                integrity_check="debit_binding",
            )
        else:
            unverified_binding_count += 1

        debit_out = {
            "debit_id": did,
            "scope_type": stype,
            "scope_id": sid,
            "label": dlabel,
            "receipt_id": rec_norm["receipt_id"],
            "receipt_digest": rec_norm["digest"],
            "step_id": step_id,
            "spend_pct": spend_pct,
            "tokens": tokens,
            "loops": loops,
            "spend_status": spend_status,
            "debit_digest": expected_digest,
            "binding_verified": binding_verified,
        }
        debits.append(debit_out)
        debits_by_scope[skey].append(debit_out)

    # 4. Identify uncovered, anonymous, and duplicate steps inside loaded receipts (coverage honesty).
    uncovered_receipt_steps: list[dict[str, str]] = []
    anonymous_receipt_steps: list[dict[str, Any]] = []
    duplicate_receipt_steps: list[dict[str, Any]] = []
    for rid in sorted(receipts_by_id):
        rec_norm = receipts_by_id[rid]
        if rec_norm["has_steps"]:
            for sid in sorted(rec_norm["steps_by_id"]):
                if (rid, sid) not in covered_receipt_steps:
                    uncovered_receipt_steps.append({
                        "receipt_id": rid,
                        "step_id": sid,
                        "harness": str(rec_norm["steps_by_id"][sid].get("harness") or ""),
                    })
            for step_idx in rec_norm["anonymous_step_indices"]:
                anonymous_receipt_steps.append({"receipt_id": rid, "step_index": step_idx})
            for sid in sorted(rec_norm["duplicate_step_counts"]):
                duplicate_receipt_steps.append({
                    "receipt_id": rid,
                    "step_id": sid,
                    "extra_count": rec_norm["duplicate_step_counts"][sid],
                })
    receipt_step_issue_count = (
        len(uncovered_receipt_steps)
        + len(anonymous_receipt_steps)
        + sum(item["extra_count"] for item in duplicate_receipt_steps)
    )

    # 5. Compute per-budget balances and over-budget violations honestly.
    balances: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    total_unknown_debit_dims = 0
    total_partial_debits = 0
    total_missing_debits = 0
    any_known_spend = False
    any_unknown_declared = False

    for skey in sorted(declared_budgets):
        bdef = declared_budgets[skey]
        scope_debits = debits_by_scope[skey]
        partial_debit_count = sum(1 for d in scope_debits if d["spend_status"] == "partial")
        total_partial_debits += partial_debit_count
        missing_debit_count = 0
        if bdef["expected_debit_count"] is not None and len(scope_debits) < bdef["expected_debit_count"]:
            missing_debit_count = bdef["expected_debit_count"] - len(scope_debits)
            total_missing_debits += missing_debit_count
        declared_cov = bdef["declared_spend_coverage"]
        if declared_cov == "unknown":
            any_unknown_declared = True

        dim_results: dict[str, dict[str, Any]] = {}
        scope_balance_known = True
        scope_spend_statuses: set[str] = set()

        for limit_key, debit_key in DIMENSION_SPECS:
            limit = bdef["limits"][limit_key]
            if limit is None:
                continue
            known_vals = [d[debit_key] for d in scope_debits if d[debit_key] is not None]
            unknown_count = sum(1 for d in scope_debits if d[debit_key] is None)
            total_unknown_debit_dims += unknown_count
            if known_vals:
                any_known_spend = True
                known_sum: int | float | None = round(sum(known_vals), 6) if limit_key == "cap_pct" else int(sum(known_vals))
            elif unknown_count > 0 or partial_debit_count > 0 or missing_debit_count > 0 or declared_cov != "complete":
                # Unknown spend MUST be None, never 0.
                known_sum = None
            else:
                known_sum = 0.0 if limit_key == "cap_pct" else 0

            dim_complete = (
                unknown_count == 0
                and partial_debit_count == 0
                and missing_debit_count == 0
                and receipt_step_issue_count == 0
                and declared_cov == "complete"
                and all(d["binding_verified"] for d in scope_debits)
            )
            if not dim_complete:
                scope_balance_known = False
                dim_status = "unknown" if known_sum is None else "partial"
                remaining: int | float | None = None
                utilization_pct: float | None = None
            else:
                dim_status = "complete"
                assert known_sum is not None
                remaining = round(float(limit) - float(known_sum), 6) if limit_key == "cap_pct" else int(limit) - int(known_sum)
                if float(limit) > 0.0:
                    utilization_pct = round((float(known_sum) / float(limit)) * 100.0, 2)
                else:
                    utilization_pct = 0.0 if float(known_sum) == 0.0 else None

            scope_spend_statuses.add(dim_status)

            exceeded = False
            if known_sum is not None:
                cmp_known = round(float(known_sum), 6) if limit_key == "cap_pct" else known_sum
                cmp_limit = round(float(limit), 6) if limit_key == "cap_pct" else limit
                if cmp_known > cmp_limit:
                    exceeded = True
                    overage = round(float(cmp_known) - float(cmp_limit), 6) if limit_key == "cap_pct" else int(cmp_known) - int(cmp_limit)
                    violations.append({
                        "scope_type": bdef["scope_type"],
                        "scope_id": bdef["scope_id"],
                        "dimension": limit_key,
                        "limit": limit,
                        "known_spend": known_sum,
                        "overage": overage,
                        "spend_status": dim_status,
                    })

            dim_results[limit_key] = {
                "limit": limit,
                "known_spend": known_sum,
                "remaining": remaining,
                "utilization_pct": utilization_pct,
                "balance_known": dim_complete,
                "spend_status": dim_status,
                "known_debit_count": len(known_vals),
                "unknown_debit_count": unknown_count,
                "partial_debit_count": partial_debit_count,
                "exceeded": exceeded,
            }

        if scope_spend_statuses == {"complete"}:
            scope_cov_status = "complete"
        elif "complete" in scope_spend_statuses or "partial" in scope_spend_statuses:
            scope_cov_status = "partial"
        else:
            scope_cov_status = "unknown"

        balances.append({
            "scope_type": bdef["scope_type"],
            "scope_id": bdef["scope_id"],
            "label": bdef["label"],
            "debit_count": len(scope_debits),
            "partial_debit_count": partial_debit_count,
            "expected_debit_count": bdef["expected_debit_count"],
            "missing_debit_count": missing_debit_count,
            "balance_known": scope_balance_known,
            "coverage_status": scope_cov_status,
            "dimensions": dim_results,
        })

    # 6. Fail closed on any over-budget violation.
    if violations and fail_on_over_budget:
        summary = "; ".join(
            f"{v['scope_type']}:{v['scope_id']} {v['dimension']} known_spend={v['known_spend']} > limit={v['limit']} (over by {v['overage']})"
            for v in violations
        )
        raise TargetFailure(
            "integrity",
            f"Over-budget spend rejected (fail closed): {summary}",
            operation=op,
            format="budget_ledger",
            integrity_check="budget_exceeded",
        )

    omitted_total = (
        total_unknown_debit_dims
        + total_partial_debits
        + total_missing_debits
        + receipt_step_issue_count
        + unverified_binding_count
    )
    if omitted_total == 0 and not any_unknown_declared and all(bal["coverage_status"] == "complete" for bal in balances):
        ledger_coverage = CoverageDeclaration.complete("budget_ledger")
    elif any_known_spend or (balances and any(bal["coverage_status"] == "partial" for bal in balances)):
        ledger_coverage = CoverageDeclaration(scope="budget_ledger", status="partial", omitted_count=max(1, omitted_total))
    else:
        ledger_coverage = CoverageDeclaration(scope="budget_ledger", status="unknown", omitted_count=max(1, omitted_total))

    status = "over_budget" if violations else "within_budget"
    receipt_refs_summary = [
        {
            "receipt_id": r["receipt_id"],
            "schema": r["schema"],
            "checksum_verified": r["checksum_verified"],
            "digest": r["digest"],
            "step_count": r["step_count"],
            "anonymous_step_count": r["anonymous_step_count"],
            "duplicate_step_count": r["duplicate_step_count"],
        }
        for r in sorted(receipts_by_id.values(), key=lambda x: x["receipt_id"])
    ]

    facet_data: dict[str, Any] = {
        "schema": BUDGET_LEDGER_SCHEMA,
        "ledger_id": ledger_id,
        "label": ledger_label,
        "status": status,
        "spend_complete": ledger_coverage.absence_claimable,
        "absence_claimable": ledger_coverage.absence_claimable,
        "data_only": True,
        "executable": False,
        "require_debit_binding": require_debit_binding,
        "budget_count": len(balances),
        "debit_count": len(debits),
        "receipt_count": len(receipt_refs_summary),
        "unknown_spend_dimension_count": total_unknown_debit_dims,
        "partial_debit_count": total_partial_debits,
        "missing_debit_count": total_missing_debits,
        "unverified_binding_count": unverified_binding_count,
        "uncovered_receipt_steps": uncovered_receipt_steps,
        "anonymous_receipt_steps": anonymous_receipt_steps,
        "duplicate_receipt_steps": duplicate_receipt_steps,
        "violation_count": len(violations),
        "violations": violations,
        "receipts": receipt_refs_summary,
        "balances": balances,
        "debits": debits,
        "flagged_inert_patterns": flags,
    }
    facets = {
        "budget_ledger": make_facet(
            "budget_ledger",
            facet_data,
            coverage=ledger_coverage,
            item_count=len(balances),
        )
    }
    digest_input = _strict_json_canonical({
        "ledger_id": ledger_id,
        "balances": balances,
        "debits": debits,
        "receipts": receipt_refs_summary,
        "uncovered_receipt_steps": uncovered_receipt_steps,
    })
    return make_envelope(
        target_path=source_label,
        detected_kind="budget_ledger",
        facets=facets,
        signatures=[
            make_signature(
                "budget_ledger",
                status,
                {
                    "budgets": len(balances),
                    "debits": len(debits),
                    "violations": len(violations),
                    "coverage_status": ledger_coverage.status,
                },
            )
        ],
        limitations=[
            "Manifests, receipts, and debits are parsed strictly as inert JSON data and never executed.",
            "Unknown spend is represented as null (never zero); remaining balance is null whenever coverage is partial or unknown.",
        ],
        source_mode="offline_capture",
        sha256=sha256_hex(digest_input),
    )


def run_budget_ledger_manifest(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Load a budget ledger manifest strictly, evaluate balances, pack a sealed bundle, and export KG triples."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    spec = strict_read_json(mp, b.max_bytes, operation="run_budget_ledger_manifest")
    env = evaluate_budget_ledger(spec, base_dir=mp.parent, source_label=str(mp), budgets=b)
    ledger_data = env["facets"]["budget_ledger"]["data"]
    coverage = env["facets"]["budget_ledger"]["coverage"]
    bundle = pack_gov_bundle([env], case_id=ledger_data["ledger_id"], notes="Fleet budget ledger evaluation")
    kg_triples = export_knowledge_graph_triples(bundle)
    return {
        "schema": BUDGET_REPORT_SCHEMA,
        "case_id": ledger_data["ledger_id"],
        "ledger_id": ledger_data["ledger_id"],
        "label": ledger_data["label"],
        "status": ledger_data["status"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "budget_count": ledger_data["budget_count"],
        "debit_count": ledger_data["debit_count"],
        "receipt_count": ledger_data["receipt_count"],
        "unknown_spend_dimension_count": ledger_data["unknown_spend_dimension_count"],
        "partial_debit_count": ledger_data["partial_debit_count"],
        "uncovered_receipt_step_count": len(ledger_data["uncovered_receipt_steps"]),
        "anonymous_receipt_step_count": len(ledger_data["anonymous_receipt_steps"]),
        "duplicate_receipt_step_count": sum(item["extra_count"] for item in ledger_data["duplicate_receipt_steps"]),
        "unverified_binding_count": ledger_data["unverified_binding_count"],
        "violation_count": ledger_data["violation_count"],
        "spend_complete": ledger_data["spend_complete"],
        "absence_claimable": ledger_data["absence_claimable"],
        "coverage": coverage,
        "data_only": True,
        "executable": False,
        "balances": ledger_data["balances"],
        "flagged_inert_patterns": ledger_data["flagged_inert_patterns"],
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


__all__ = [
    "BUDGET_LEDGER_SCHEMA",
    "BUDGET_REPORT_SCHEMA",
    "DIMENSION_SPECS",
    "VALID_SCOPE_TYPES",
    "compute_debit_digest",
    "debit_binding_payload",
    "normalize_spend_status",
    "evaluate_budget_ledger",
    "receipt_canonical_digest",
    "run_budget_ledger_manifest",
    "strict_read_json",
]
