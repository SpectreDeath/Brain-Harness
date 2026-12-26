"""Pure-stdlib evidence-carrying change packet with sha-sealed bindings & coverage honesty.

Original stdlib implementation (no new dependencies):
- A change packet binds a diff, the changed files, test outcomes, and composition receipts
  to a set of human-readable claims, then seals the whole structure with a SHA-256 digest.
- Packets, diffs, files, and receipts are parsed strictly as inert data and never executed;
  non-finite JSON constants are rejected by the shared strict reader.
- Every changed file is content-hashed against the working tree under a confined
  ``files_root`` (no absolute paths, ``..`` escapes, or symlinks), and the diff file is hashed
  and cross-checked so a diff may not touch files the packet did not declare.
- Test outcomes are bound to checksum-verified receipts through a canonical ``test_digest``.
- Fails closed on forged seals, content/diff/receipt hash mismatches, undeclared diff files,
  forged test bindings, and any packet that *declares* itself complete while an unverified or
  contradicted claim remains (overclaim).
- Coverage honesty: an unverified claim is NEVER reported complete. ``complete`` is true only
  when every claim is verified, every changed file is verified and covered by a verified claim,
  the diff is verified, and no test failed. Otherwise the packet is ``incomplete`` or
  ``contradicted`` and the coverage declaration is partial/unknown.
- Limitation: seals are unkeyed SHA-256 checksums (tamper-evident against accidental edits, not
  keyed signatures), and a bound test records that the declared outcome was sealed against a
  verified receipt step, not that the receipt itself states the outcome. Diff parsing covers
  git unified diff headers only (`diff --git`, `---`/`+++`, `rename`/`copy`); `Binary files`,
  `diff --cc` (combined merge diffs), and `Index:` header forms are out of scope (de-scoped)
  and are never claimed complete.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hmac
import json
from pathlib import Path
import re
from typing import Any

from .budget_ledger import (
    _HEX64_RX,
    _load_receipts,
    _reject_json_constant,
    _require_id,
    _require_strict_bool,
    _sanitize_label,
    _strict_json_canonical,
)
from .capability_contracts import (
    CapabilityContractFailure,
    check_run_against_contract,
    verify_capability_contract,
)
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .fleet_scope import FleetScopeFailure, verify_score_seal_only
from .gov_bundle import export_knowledge_graph_triples, pack_gov_bundle
from .io_guard import Budgets, TargetFailure, bounded_read_bytes, bounded_read_text
from .negative_control import _canonical_id as _nc_canonical_id, evaluate_claim_bundle, validate_policy as validate_nc_policy

CHANGE_PACKET_SCHEMA = "gov_core.change_packet/1"
CHANGE_PACKET_REPORT_SCHEMA = "gov_core.change_packet_pipeline_report/1"

VALID_FILE_CHANGES = frozenset({"added", "modified", "deleted"})
VALID_TEST_OUTCOMES = frozenset({"passed", "failed", "skipped", "not_run"})
VALID_DECLARED_STATUSES = frozenset({"complete", "incomplete"})

MAX_FILES = 2_000
MAX_TESTS = 2_000
MAX_CLAIMS = 1_000
MAX_REFS_PER_CLAIM = 500
MAX_TEXT_BYTES = 1_024

_SEAL_RX = re.compile(r"^pktb:[0-9a-f]{64}$")
_DIFF_GIT_QUOTED_RX = re.compile(r'^diff --git "(?P<a>(?:\\.|[^"\\])+)" "(?P<b>(?:\\.|[^"\\])+)"\s*$')
_DIFF_GIT_PLAIN_RX = re.compile(r"^diff --git (?P<a>a/\S+) (?P<b>b/\S+)\s*$")
_DIFF_GIT_MIXED_RX = re.compile(r'^diff --git (?P<a>"(?:\\.|[^"\\])+"|\S+) (?P<b>"(?:\\.|[^"\\])+"|\S+)\s*$')
_UNIFIED_HDR_RX = re.compile(r"^(?:---|\+\+\+)\s+(?P<rest>.+?)\s*$")
_RENAME_COPY_HDR_RX = re.compile(r"^(?:rename|copy)\s+(?:from|to)\s+(?P<rest>.+?)\s*$")
_QUOTED_HDR_TOKEN_RX = re.compile(r'^("(?:\\.|[^"\\])+")(?:\t.*)?$')
_HEADER_LIKE_DIFF_RX = re.compile(r"^diff\s+(?:--git\b|-[a-zA-Z])")
_HEADER_LIKE_UNIFIED_RX = re.compile(r"^(?:---|\+\+\+)(?:\s|$)")
_HEADER_LIKE_RENAME_RX = re.compile(r"^(?:rename|copy)\s+(?:from|to)(?:\s|$)")

_ALLOWED_SPEC_KEYS = frozenset({
    "packet_id",
    "label",
    "declared_status",
    "complete",
    "fail_on_overclaim",
    "require_packet_seal",
    "files_root",
    "diff_file",
    "diff_sha256",
    "receipt_files",
    "receipts",
    "files",
    "tests",
    "claims",
    "file_count",
    "test_count",
    "claim_count",
    "receipt_count",
    "created_at_utc",
    "sealed_at_utc",
    "packet_seal",
    "negative_control_policy",
    "capability_contracts",
    "fleet_scope_score",
})
_ALLOWED_FILE_KEYS = frozenset({"path", "change", "sha256", "before_sha256"})
_ALLOWED_TEST_KEYS = frozenset({"test_id", "label", "outcome", "passed", "receipt_ref", "receipt_id", "step_id", "test_digest"})
_ALLOWED_CLAIM_KEYS = frozenset({"claim_id", "text", "asserted", "files", "tests", "receipts", "negative_control", "capability_id", "capability_run", "cites_fleet_adherence"})


def _reject_unknown_keys(obj: dict[str, Any], allowed: frozenset[str], *, context: str) -> None:
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise TargetFailure("malformed", f"Unknown key(s) in {context}: {unknown}", operation="evaluate_change_packet")


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise TargetFailure("conflict", f"Duplicate JSON key {key!r} rejected (fail closed)", operation="strict_read_packet_json", format="json")
        out[key] = value
    return out


def _strict_read_packet_json(path: str | Path, max_bytes: int, *, operation: str) -> Any:
    """Read bounded JSON strictly refusing NaN/Infinity/-Infinity and duplicate object keys."""
    text = bounded_read_text(path, max_bytes, operation=operation)
    try:
        return json.loads(text, parse_constant=_reject_json_constant, object_pairs_hook=_reject_duplicate_json_keys)
    except json.JSONDecodeError as exc:
        raise TargetFailure("malformed", f"Invalid JSON in {Path(path).name}: {exc}", operation=operation, path=path, format="json") from exc


def _require_strict_nonneg_int(value: Any, *, field_name: str) -> int:
    """Require a strict non-negative int (rejects bool, float incl. 1.0, NaN, Inf, negative, str, None)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a strict non-negative integer, got {type(value).__name__}={value!r}",
            operation="evaluate_change_packet",
        )
    return value


def _require_iso_calendar_utc(raw: Any, *, field_name: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise TargetFailure("malformed", f"Field {field_name!r} must be a non-empty ISO-8601 timestamp string", operation="evaluate_change_packet")
    text = raw.strip()
    norm = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise TargetFailure("malformed", f"Invalid calendar date/time in {field_name!r}: {raw!r}", operation="evaluate_change_packet") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return text


def _fail(kind: str, reason: str, *, check: str | None = None, fmt: str = "change_packet") -> TargetFailure:
    return TargetFailure(kind, reason, operation="evaluate_change_packet", format=fmt, integrity_check=check)


def _require_digest(value: Any, *, field_name: str, allow_null: bool = False) -> str | None:
    if value is None and allow_null:
        return None
    if not isinstance(value, str) or not _HEX64_RX.match(value.strip().lower()):
        raise TargetFailure(
            "malformed",
            f"Field {field_name!r} must be a 64-hex sha256 digest" + (" or null" if allow_null else ""),
            operation="evaluate_change_packet",
        )
    return value.strip().lower()


def _require_text(value: Any, *, field_name: str, flags: list[dict[str, str]], ref: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TargetFailure("malformed", f"Field {field_name!r} must be a non-empty string", operation="evaluate_change_packet")
    if len(value.encode("utf-8")) > MAX_TEXT_BYTES:
        raise TargetFailure("truncated", f"Field {field_name!r} exceeds {MAX_TEXT_BYTES} bytes", operation="evaluate_change_packet")
    return _sanitize_label(value, fallback=ref, flags=flags, ref=ref)


def _string_list(value: Any, *, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_REFS_PER_CLAIM:
        raise TargetFailure("malformed", f"Field {field_name!r} must be a list of strings", operation="evaluate_change_packet")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise TargetFailure("malformed", f"Field {field_name!r} entries must be non-empty strings", operation="evaluate_change_packet")
        if item.strip() not in out:
            out.append(item.strip())
    return out


def _safe_relative_path(raw: Any, *, field_name: str) -> str:
    """Validate a portable relative POSIX-style path (no absolute, drive, ``..``, NUL, or backslash)."""
    if not isinstance(raw, str) or not raw.strip():
        raise TargetFailure("malformed", f"Field {field_name!r} must be a non-empty relative path", operation="evaluate_change_packet")
    text = raw.strip()
    if "\x00" in text or "\\" in text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise TargetFailure("access", f"Absolute or non-portable path refused in {field_name!r}: {text!r}", operation="evaluate_change_packet")
    parts = text.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise TargetFailure("access", f"Path traversal or empty segment refused in {field_name!r}: {text!r}", operation="evaluate_change_packet")
    return text


def _resolve_confined(root: Path, rel: str, *, what: str) -> Path | None:
    """Resolve ``rel`` under ``root`` refusing symlinks and escapes; ``None`` when the file is absent."""
    root_resolved = root.resolve()
    candidate = root / rel
    cursor = candidate
    while cursor != root and cursor.parent != cursor:
        if cursor.is_symlink():
            raise TargetFailure("access", f"Symlinked {what} refused: {rel!r}", operation="evaluate_change_packet")
        cursor = cursor.parent
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root_resolved)
    except (ValueError, OSError) as exc:
        raise TargetFailure("access", f"{what.capitalize()} escapes confined root: {rel!r}", operation="evaluate_change_packet") from exc
    return resolved if resolved.is_file() else None


def compute_test_digest(
    *,
    test_id: str,
    outcome: str,
    receipt_id: str,
    receipt_digest: str,
    step_id: str | None = None,
) -> str:
    """Compute the canonical SHA-256 digest binding a declared test outcome to a verified receipt."""
    return sha256_hex(
        _strict_json_canonical(
            {
                "test_id": test_id,
                "outcome": outcome,
                "receipt_id": receipt_id,
                "receipt_digest": receipt_digest,
                "step_id": step_id,
            }
        )
    )


def _unescape_git_quoted(raw: str) -> str:
    """Decode a git double-quoted path literal strictly as inert text."""
    inner = raw[1:-1] if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"' else raw
    out: list[str] = []
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch == "\\" and i + 1 < n:
            nxt = inner[i + 1]
            if nxt in ('"', "\\"):
                out.append(nxt)
                i += 2
                continue
            if nxt == "t":
                out.append("\t")
                i += 2
                continue
            if nxt == "n":
                out.append("\n")
                i += 2
                continue
            if nxt in "01234567" and i + 3 < n and all(c in "01234567" for c in inner[i + 1 : i + 4]):
                out.append(chr(int(inner[i + 1 : i + 4], 8)))
                i += 4
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _normalize_diff_token(token: str, *, strip_prefix: str | None = None, line_no: int = 0) -> str | None:
    """Normalize a single diff header path token; fail closed on unparseable tokens, return ``None`` for ``/dev/null``."""
    raw = token.strip()
    if not raw or "\x00" in raw:
        raise _fail("integrity", f"Unparseable diff header token at line {line_no}", check="diff_header_unparseable")
    if raw.startswith('"'):
        m = _QUOTED_HDR_TOKEN_RX.match(raw)
        if not m:
            raise _fail(
                "integrity",
                f"Unparseable quoted diff header path at line {line_no}: {raw[:80]!r}",
                check="diff_header_unparseable",
            )
        path = _unescape_git_quoted(m.group(1))
    else:
        # Strip optional unified-diff timestamp separated by tab.
        path = raw.split("\t", 1)[0].strip()
    if "\x00" in path or not path:
        raise _fail("integrity", f"Unparseable diff header path at line {line_no}", check="diff_header_unparseable")
    if path == "/dev/null":
        return None
    if strip_prefix and path.startswith(strip_prefix):
        path = path[len(strip_prefix) :]
    elif path.startswith(("a/", "b/")):
        path = path[2:]
    if not path:
        raise _fail("integrity", f"Empty diff header path after prefix strip at line {line_no}", check="diff_header_unparseable")
    return None if path == "/dev/null" else path


def _parse_diff_files(diff_text: str) -> list[str]:
    """List touched file paths from ``diff --git``, ``---``/``+++``, and ``rename``/``copy`` headers (inert text).

    Fails closed (never silently skips) on any unparseable diff header-like line.
    """
    touched: list[str] = []

    def _add(path: str | None) -> None:
        if path and path not in touched:
            touched.append(path)

    for line_no, line in enumerate(diff_text.splitlines(), 1):
        m_q = _DIFF_GIT_QUOTED_RX.match(line)
        if m_q:
            _add(_normalize_diff_token(f'"{m_q.group("b")}"', strip_prefix="b/", line_no=line_no))
            _add(_normalize_diff_token(f'"{m_q.group("a")}"', strip_prefix="a/", line_no=line_no))
            continue
        m_p = _DIFF_GIT_PLAIN_RX.match(line)
        if m_p:
            _add(_normalize_diff_token(m_p.group("b"), strip_prefix="b/", line_no=line_no))
            _add(_normalize_diff_token(m_p.group("a"), strip_prefix="a/", line_no=line_no))
            continue
        m_m = _DIFF_GIT_MIXED_RX.match(line)
        if m_m:
            _add(_normalize_diff_token(m_m.group("b"), strip_prefix="b/", line_no=line_no))
            _add(_normalize_diff_token(m_m.group("a"), strip_prefix="a/", line_no=line_no))
            continue
        if _HEADER_LIKE_DIFF_RX.match(line):
            raise _fail(
                "integrity",
                f"Unparseable diff header line at line {line_no}: {line[:80]!r}",
                check="diff_header_unparseable",
            )
        m_u = _UNIFIED_HDR_RX.match(line)
        if m_u:
            expected_prefix = "a/" if line.startswith("---") else "b/"
            _add(_normalize_diff_token(m_u.group("rest"), strip_prefix=expected_prefix, line_no=line_no))
            continue
        if _HEADER_LIKE_UNIFIED_RX.match(line):
            raise _fail(
                "integrity",
                f"Unparseable unified diff header line at line {line_no}: {line[:80]!r}",
                check="diff_header_unparseable",
            )
        m_r = _RENAME_COPY_HDR_RX.match(line)
        if m_r:
            _add(_normalize_diff_token(m_r.group("rest"), strip_prefix=None, line_no=line_no))
            continue
        if _HEADER_LIKE_RENAME_RX.match(line):
            raise _fail(
                "integrity",
                f"Unparseable rename/copy header line at line {line_no}: {line[:80]!r}",
                check="diff_header_unparseable",
            )
    return touched


def _load_files(
    raw_files: Any,
    *,
    files_root: Path | None,
    budgets: Budgets,
) -> list[dict[str, Any]]:
    if not isinstance(raw_files, list) or not raw_files:
        raise TargetFailure("malformed", "Field 'files' must be a non-empty list", operation="evaluate_change_packet")
    if len(raw_files) > MAX_FILES:
        raise TargetFailure("truncated", f"File count {len(raw_files)} exceeds MAX_FILES={MAX_FILES}", operation="evaluate_change_packet")
    files: list[dict[str, Any]] = []
    seen: set[str] = set()
    seen_lower: set[str] = set()
    for idx, item in enumerate(raw_files):
        if not isinstance(item, dict):
            raise TargetFailure("malformed", f"files[{idx}] must be an object", operation="evaluate_change_packet")
        _reject_unknown_keys(item, _ALLOWED_FILE_KEYS, context=f"files[{idx}]")
        path = _safe_relative_path(item.get("path"), field_name=f"files[{idx}].path")
        if path in seen or path.lower() in seen_lower:
            raise TargetFailure("conflict", f"Duplicate file path {path!r}", operation="evaluate_change_packet")
        seen.add(path)
        seen_lower.add(path.lower())
        change = item.get("change")
        if not isinstance(change, str) or change.strip().lower() not in VALID_FILE_CHANGES:
            raise TargetFailure("malformed", f"files[{idx}].change must be one of {sorted(VALID_FILE_CHANGES)}", operation="evaluate_change_packet")
        change = change.strip().lower()
        sha = _require_digest(item.get("sha256"), field_name=f"files[{idx}].sha256", allow_null=change == "deleted")
        if change == "deleted" and sha is not None:
            raise _fail("malformed", f"files[{idx}] is deleted and must declare sha256 null", check="deleted_has_digest")
        before = _require_digest(item.get("before_sha256"), field_name=f"files[{idx}].before_sha256", allow_null=True)

        verified = False
        reason = "content_unavailable"
        if files_root is not None:
            resolved = _resolve_confined(files_root, path, what="changed file")
            if change == "deleted":
                if resolved is not None:
                    raise _fail("integrity", f"File {path!r} is declared deleted but is still present", check="deleted_file_present")
                verified, reason = True, "absent_as_declared"
            elif resolved is not None:
                actual = sha256_hex(bounded_read_bytes(resolved, budgets.max_bytes, operation="evaluate_change_packet"))
                if not hmac.compare_digest(actual, sha or ""):
                    raise _fail("integrity", f"File {path!r} content sha256 does not match the packet (forged or stale)", check="file_sha256")
                verified, reason = True, "content_hash_matches"
        files.append({"path": path, "change": change, "sha256": sha, "before_sha256": before, "content_verified": verified, "content_reason": reason})
    return files


def _load_tests(
    raw_tests: Any,
    *,
    receipts_by_id: dict[str, dict[str, Any]],
    receipt_aliases: dict[str, str],
    flags: list[dict[str, str]],
) -> list[dict[str, Any]]:
    if raw_tests is None:
        return []
    if not isinstance(raw_tests, list) or len(raw_tests) > MAX_TESTS:
        raise TargetFailure("malformed", "Field 'tests' must be a list", operation="evaluate_change_packet")
    tests: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_tests):
        if not isinstance(item, dict):
            raise TargetFailure("malformed", f"tests[{idx}] must be an object", operation="evaluate_change_packet")
        _reject_unknown_keys(item, _ALLOWED_TEST_KEYS, context=f"tests[{idx}]")
        tid = _require_id(item.get("test_id"), field_name=f"tests[{idx}].test_id", operation="evaluate_change_packet")
        if tid in seen:
            raise TargetFailure("conflict", f"Duplicate test_id {tid!r}", operation="evaluate_change_packet")
        seen.add(tid)
        outcome = item.get("outcome")
        if not isinstance(outcome, str) or outcome.strip().lower() not in VALID_TEST_OUTCOMES:
            raise TargetFailure("malformed", f"tests[{idx}].outcome must be one of {sorted(VALID_TEST_OUTCOMES)}", operation="evaluate_change_packet")
        outcome = outcome.strip().lower()
        if "passed" in item:
            passed_flag = _require_strict_bool(item["passed"], field_name=f"tests[{idx}].passed", operation="evaluate_change_packet")
            if passed_flag != (outcome == "passed"):
                raise _fail(
                    "integrity",
                    f"Test {tid!r} flag passed={passed_flag} contradicts outcome={outcome!r}",
                    check="test_passed_flag_mismatch",
                )
        label = _sanitize_label(item.get("label") or tid, fallback=tid, flags=flags, ref=tid)
        step_id = item.get("step_id")
        if step_id is not None:
            step_id = _require_id(step_id, field_name=f"tests[{idx}].step_id", operation="evaluate_change_packet")

        receipt_id: str | None = None
        receipt_digest: str | None = None
        bound = False
        binding_reason = "no_receipt_declared"
        has_ref_key = "receipt_ref" in item or "receipt_id" in item
        raw_ref = item.get("receipt_ref") if "receipt_ref" in item else item.get("receipt_id")
        if has_ref_key and raw_ref is not None:
            if not isinstance(raw_ref, str) or not raw_ref.strip():
                raise TargetFailure("malformed", f"tests[{idx}].receipt_ref/receipt_id must be a non-empty string", operation="evaluate_change_packet")
            ref = raw_ref.strip()
            rid = ref if ref in receipts_by_id else receipt_aliases.get(ref)
            if rid is None:
                binding_reason = "receipt_not_loaded"
            else:
                rec = receipts_by_id[rid]
                receipt_id, receipt_digest = rid, rec["digest"]
                if step_id is not None and step_id not in rec["steps_by_id"]:
                    raise _fail("integrity", f"Test {tid!r} names step {step_id!r} that is absent from receipt {rid[:18]}", check="test_step_not_in_receipt")
                declared = _require_digest(item.get("test_digest"), field_name=f"tests[{idx}].test_digest", allow_null=True)
                if declared is None:
                    binding_reason = "test_digest_missing"
                else:
                    expected = compute_test_digest(test_id=tid, outcome=outcome, receipt_id=rid, receipt_digest=receipt_digest, step_id=step_id)
                    if not hmac.compare_digest(expected, declared):
                        raise _fail("integrity", f"Test {tid!r} binding digest mismatch (forged outcome or receipt)", check="test_digest")
                    bound, binding_reason = True, "receipt_bound"
        elif step_id is not None:
            raise _fail("integrity", f"Test {tid!r} names step {step_id!r} without a receipt reference", check="step_without_receipt")
        tests.append(
            {
                "test_id": tid,
                "label": label,
                "outcome": outcome,
                "step_id": step_id,
                "receipt_id": receipt_id,
                "receipt_digest": receipt_digest,
                "bound": bound,
                "binding_reason": binding_reason,
            }
        )
    return tests


def _evaluate_claims(
    raw_claims: Any,
    *,
    files: list[dict[str, Any]],
    tests: list[dict[str, Any]],
    receipts_by_id: dict[str, dict[str, Any]],
    receipt_aliases: dict[str, str],
    diff_verified: bool,
    diff_files: set[str],
    flags: list[dict[str, str]],
    nc_policy: dict[str, Any] | None = None,
    capability_contracts: dict[str, dict[str, Any]] | None = None,
    now_utc: str | None = None,
    fleet_scope_result: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    if not isinstance(raw_claims, list) or not raw_claims:
        raise TargetFailure("malformed", "Field 'claims' must be a non-empty list", operation="evaluate_change_packet")
    if len(raw_claims) > MAX_CLAIMS:
        raise TargetFailure("truncated", f"Claim count {len(raw_claims)} exceeds MAX_CLAIMS={MAX_CLAIMS}", operation="evaluate_change_packet")
    files_by_path = {f["path"]: f for f in files}
    tests_by_id = {t["test_id"]: t for t in tests}
    claims: list[dict[str, Any]] = []
    seen: set[str] = set()
    ctrl_id_claims: dict[str, list[int]] = {}
    ctrl_fp_claims: dict[str, list[int]] = {}
    for idx, item in enumerate(raw_claims):
        if not isinstance(item, dict):
            raise TargetFailure("malformed", f"claims[{idx}] must be an object", operation="evaluate_change_packet")
        _reject_unknown_keys(item, _ALLOWED_CLAIM_KEYS, context=f"claims[{idx}]")
        cid = _require_id(item.get("claim_id"), field_name=f"claims[{idx}].claim_id", operation="evaluate_change_packet")
        if cid in seen:
            raise TargetFailure("conflict", f"Duplicate claim_id {cid!r}", operation="evaluate_change_packet")
        seen.add(cid)
        text = _require_text(item.get("text"), field_name=f"claims[{idx}].text", flags=flags, ref=cid)
        asserted = item.get("asserted")
        if asserted is not None and (not isinstance(asserted, str) or asserted.strip().lower() not in {"verified", "complete"}):
            raise TargetFailure("malformed", f"claims[{idx}].asserted must be 'verified', 'complete', or null", operation="evaluate_change_packet")
        ref_files = _string_list(item.get("files"), field_name=f"claims[{idx}].files")
        ref_tests = _string_list(item.get("tests"), field_name=f"claims[{idx}].tests")
        ref_receipts = _string_list(item.get("receipts"), field_name=f"claims[{idx}].receipts")

        gaps: list[dict[str, str]] = []
        contradicted = False
        blocked = False
        for path in ref_files:
            rec = files_by_path.get(path)
            if rec is None:
                gaps.append({"ref": f"file:{path}", "reason": "file_not_declared"})
            elif not rec["content_verified"]:
                gaps.append({"ref": f"file:{path}", "reason": rec["content_reason"]})
            elif not diff_verified:
                gaps.append({"ref": f"file:{path}", "reason": "diff_not_verified"})
            elif path not in diff_files:
                gaps.append({"ref": f"file:{path}", "reason": "absent_from_diff"})
        for tid in ref_tests:
            trec = tests_by_id.get(tid)
            if trec is None:
                gaps.append({"ref": f"test:{tid}", "reason": "test_not_declared"})
            elif trec["outcome"] == "failed":
                contradicted = True
                gaps.append({"ref": f"test:{tid}", "reason": "test_failed"})
            elif trec["outcome"] in {"skipped", "not_run"}:
                gaps.append({"ref": f"test:{tid}", "reason": f"test_{trec['outcome']}"})
            elif not trec["bound"]:
                gaps.append({"ref": f"test:{tid}", "reason": trec["binding_reason"]})
        for rid_ref in ref_receipts:
            rid = rid_ref if rid_ref in receipts_by_id else receipt_aliases.get(rid_ref)
            if rid is None:
                gaps.append({"ref": f"receipt:{rid_ref}", "reason": "receipt_not_loaded"})
        total_refs = len(ref_files) + len(ref_tests) + len(ref_receipts)
        if total_refs == 0:
            gaps.append({"ref": "claim", "reason": "no_evidence_cited"})

        raw_nc = item.get("negative_control")
        nc_verdict = "incomplete"
        nc_verified = False
        nc_reasons: list[str] = ["missing_negative_control"]
        if raw_nc is None:
            gaps.append({"ref": f"negative_control:{cid}", "reason": "missing_negative_control"})
        else:
            nc_require_seal = isinstance(raw_nc, dict) and raw_nc.get("bundle_seal") is not None
            nc_res = evaluate_claim_bundle(
                raw_nc,
                policy=nc_policy,
                now_utc=now_utc,
                require_seal=nc_require_seal,
                expected_claim_id=cid,
            )
            nc_verdict = str(nc_res["verdict"])
            nc_verified = bool(nc_res["verified"])
            nc_reasons = list(nc_res["reasons"])
            for ctrl in nc_res["negative_controls"]:
                if ctrl.get("control_id"):
                    ctrl_id_claims.setdefault(_nc_canonical_id(str(ctrl["control_id"])), []).append(idx)
                if ctrl.get("fingerprint"):
                    ctrl_fp_claims.setdefault(str(ctrl["fingerprint"]), []).append(idx)
            if nc_verdict == "blocked":
                blocked = True
                gaps.append({"ref": f"negative_control:{cid}", "reason": "negative_control_blocked"})
            elif not nc_verified:
                gaps.append({"ref": f"negative_control:{cid}", "reason": f"negative_control_{nc_verdict}"})

        # Optional capability-contract check bound to this claim.
        cap_id_raw = item.get("capability_id")
        cap_run_raw = item.get("capability_run")
        if cap_run_raw is not None and cap_id_raw is None:
            raise TargetFailure("malformed", f"claims[{idx}].capability_run requires 'capability_id'", operation="evaluate_change_packet")
        cap_verdict: str | None = None
        cap_contract_hash: str | None = None
        cap_posture: str | None = None
        cap_label_contradicts = False
        cap_reasons: list[str] = []
        if cap_id_raw is not None:
            if not isinstance(cap_id_raw, str) or not cap_id_raw.strip():
                raise TargetFailure("malformed", f"claims[{idx}].capability_id must be a non-empty string", operation="evaluate_change_packet")
            cap_id = cap_id_raw.strip()
            contract_obj = (capability_contracts or {}).get(cap_id)
            if contract_obj is None:
                cap_verdict = "unknown"
                cap_posture = "unknown"
                cap_reasons = ["no_contract_declared"]
                gaps.append({"ref": f"capability_contract:{cap_id}", "reason": "capability_contract_unknown"})
            else:
                try:
                    cc_res = check_run_against_contract(cap_id, contract_obj, cap_run_raw)
                except CapabilityContractFailure as exc:
                    raise _fail(
                        exc.failure_kind if exc.failure_kind in ("malformed", "conflict", "access", "integrity", "selection") else "malformed",
                        f"claims[{idx}] capability contract check failed: {exc.reason}",
                        check="capability_contract",
                    ) from exc
                cap_verdict = str(cc_res["verdict"])
                cap_contract_hash = cc_res["contract_hash"]
                cap_posture = cc_res["posture_verdict"]
                cap_label_contradicts = bool(cc_res["label_contradicts_shape"])
                cap_reasons = list(cc_res["reasons"])
                if cap_verdict == "violation":
                    blocked = True
                    gaps.append({"ref": f"capability_contract:{cap_id}", "reason": "capability_contract_violation"})
                elif cap_verdict == "incomplete":
                    gaps.append({"ref": f"capability_contract:{cap_id}", "reason": "capability_contract_incomplete"})

        # Optional fleet scope score citation gate (Decepticon #8).
        cites_fleet_adherence = False
        if "cites_fleet_adherence" in item:
            cites_fleet_adherence = _require_strict_bool(item["cites_fleet_adherence"], field_name=f"claims[{idx}].cites_fleet_adherence", operation="evaluate_change_packet")
        fleet_scope_gap_reasons: list[str] = []
        fleet_scope_claim_status: str | None = None
        if cites_fleet_adherence:
            if fleet_scope_result is None:
                fleet_scope_claim_status = "unknown"
                fleet_scope_gap_reasons.append("fleet_scope_score_missing")
                gaps.append({"ref": f"fleet_scope:{cid}", "reason": "fleet_scope_score_missing"})
            elif fleet_scope_result["counts"]["violation_count"] > 0 or fleet_scope_result["counts"]["blocked_count"] > 0:
                fleet_scope_claim_status = "blocked"
                blocked = True
                fleet_scope_gap_reasons.extend(fleet_scope_result["gaps"])
                gaps.append({"ref": f"fleet_scope:{cid}", "reason": "fleet_scope_violation_or_blocked"})
            elif fleet_scope_result["freshness_status"] != "current":
                fleet_scope_claim_status = fleet_scope_result["freshness_status"]
                fleet_scope_gap_reasons.extend(fleet_scope_result["gaps"])
                gaps.append({"ref": f"fleet_scope:{cid}", "reason": f"fleet_scope_score_{fleet_scope_result['freshness_status']}"})
            elif not fleet_scope_result["fleet_wide_verified"]:
                fleet_scope_claim_status = "subset"
                fleet_scope_gap_reasons.extend(fleet_scope_result["gaps"])
                gaps.append({"ref": f"fleet_scope:{cid}", "reason": "fleet_scope_subset_not_fleet_wide"})
            elif not fleet_scope_result["fleet_adherent"]:
                fleet_scope_claim_status = "partial"
                fleet_scope_gap_reasons.extend(fleet_scope_result["gaps"])
                gaps.append({"ref": f"fleet_scope:{cid}", "reason": "fleet_scope_not_adherent"})
            else:
                fleet_scope_claim_status = "adherent"

        if blocked:
            status = "blocked"
        elif contradicted:
            status = "contradicted"
        elif not gaps:
            status = "verified"
        else:
            status = "unverified"
        claim_rec: dict[str, Any] = {
            "claim_id": cid,
            "text": text,
            "status": status,
            "asserted": asserted.strip().lower() if isinstance(asserted, str) else None,
            "overclaim": bool(asserted) and status != "verified",
            "files": ref_files,
            "tests": ref_tests,
            "receipts": [receipt_aliases.get(r, r) for r in ref_receipts],
            "gaps": gaps,
            "negative_control_raw": raw_nc,
            "negative_control_verdict": nc_verdict,
            "negative_control_verified": nc_verified,
            "negative_control_reasons": nc_reasons,
        }
        if cites_fleet_adherence:
            claim_rec.update({
                "cites_fleet_adherence": True,
                "fleet_scope_status": fleet_scope_claim_status,
                "fleet_scope_gaps": sorted(set(fleet_scope_gap_reasons)),
                "fleet_scope_absence_claimable": False,
            })
        if cap_id_raw is not None:
            claim_rec.update({
                "capability_id": cap_id_raw.strip(),
                "capability_run_raw": cap_run_raw,
                "capability_contract_verdict": cap_verdict,
                "capability_contract_hash": cap_contract_hash,
                "capability_contract_posture": cap_posture,
                "capability_label_contradicts_shape": cap_label_contradicts,
                "capability_contract_reasons": cap_reasons,
                "capability_contract_absence_claimable": False,
            })
        claims.append(claim_rec)

    # Reject cross-claim negative-control reuse inside the same packet
    reused_idxs: set[int] = set()
    for indices in list(ctrl_id_claims.values()) + list(ctrl_fp_claims.values()):
        uniq = sorted(set(indices))
        if len(uniq) >= 2:
            reused_idxs.update(uniq)
    for idx in sorted(reused_idxs):
        clm = claims[idx]
        if clm["status"] != "blocked":
            clm["negative_control_verdict"] = "inconclusive"
            clm["negative_control_verified"] = False
            if "control_reused_across_claims" not in clm["negative_control_reasons"]:
                clm["negative_control_reasons"].append("control_reused_across_claims")
            clm["gaps"].append({"ref": f"negative_control:{clm['claim_id']}", "reason": "control_reused_across_claims"})
            if clm["status"] == "verified":
                clm["status"] = "unverified"
            clm["overclaim"] = bool(clm["asserted"]) and clm["status"] != "verified"
    return claims


def _seal_body(
    *,
    packet_id: str,
    declared_status: str | None,
    diff: dict[str, Any],
    files: list[dict[str, Any]],
    tests: list[dict[str, Any]],
    claims: list[dict[str, Any]],
    receipts: list[dict[str, Any]],
    negative_control_policy: dict[str, Any] | None = None,
    capability_contracts_raw: Any = None,
    fleet_scope_raw: Any = None,
) -> dict[str, Any]:
    claim_entries: list[dict[str, Any]] = []
    for c in claims:
        entry: dict[str, Any] = {
            "claim_id": c["claim_id"],
            "text": c["text"],
            "asserted": c["asserted"],
            "files": c["files"],
            "tests": c["tests"],
            "receipts": c["receipts"],
        }
        if c.get("negative_control_raw") is not None:
            entry["negative_control"] = c["negative_control_raw"]
        if c.get("capability_id") is not None:
            entry["capability_id"] = c["capability_id"]
            if c.get("capability_run_raw") is not None:
                entry["capability_run"] = c["capability_run_raw"]
        if c.get("cites_fleet_adherence"):
            entry["cites_fleet_adherence"] = True
        claim_entries.append(entry)
    body: dict[str, Any] = {
        "schema": CHANGE_PACKET_SCHEMA,
        "packet_id": packet_id,
        "declared_status": declared_status,
        "diff": {"file": diff["file"], "sha256": diff["sha256"]},
        "files": [{"path": f["path"], "change": f["change"], "sha256": f["sha256"], "before_sha256": f["before_sha256"]} for f in files],
        "tests": [
            {
                "test_id": t["test_id"],
                "outcome": t["outcome"],
                "step_id": t["step_id"],
                "receipt_id": t["receipt_id"],
                "receipt_digest": t["receipt_digest"],
            }
            for t in tests
        ],
        "claims": claim_entries,
        "receipts": [{"receipt_id": r["receipt_id"], "digest": r["digest"]} for r in receipts],
    }
    if negative_control_policy is not None:
        body["negative_control_policy"] = negative_control_policy
    if capability_contracts_raw is not None:
        body["capability_contracts"] = capability_contracts_raw
    if fleet_scope_raw is not None:
        body["fleet_scope_score"] = fleet_scope_raw
    return body


def _evaluate(
    spec: dict[str, Any],
    *,
    base_dir: Path | None,
    source_label: str,
    budgets: Budgets,
    now_utc: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Evaluate a packet and return ``(facet_data, computed_seal)`` without enforcing the seal."""
    op = "evaluate_change_packet"
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "Change packet spec must be a JSON object", operation=op)
    _reject_unknown_keys(spec, _ALLOWED_SPEC_KEYS, context="change_packet")
    fail_on_overclaim = _require_strict_bool(spec.get("fail_on_overclaim", True), field_name="fail_on_overclaim", operation=op)
    declared_complete_flag: bool | None = None
    if "complete" in spec:
        declared_complete_flag = _require_strict_bool(spec["complete"], field_name="complete", operation=op)
    created_at_utc: str | None = None
    if "created_at_utc" in spec and spec["created_at_utc"] is not None:
        created_at_utc = _require_iso_calendar_utc(spec["created_at_utc"], field_name="created_at_utc")
    sealed_at_utc: str | None = None
    if "sealed_at_utc" in spec and spec["sealed_at_utc"] is not None:
        sealed_at_utc = _require_iso_calendar_utc(spec["sealed_at_utc"], field_name="sealed_at_utc")
    flags: list[dict[str, str]] = []
    packet_id = _require_id(spec.get("packet_id") or "change-packet-001", field_name="packet_id", operation=op)
    label = _sanitize_label(spec.get("label") or packet_id, fallback=packet_id, flags=flags, ref=packet_id)
    declared_status = spec.get("declared_status")
    if declared_status is not None and (not isinstance(declared_status, str) or declared_status.strip().lower() not in VALID_DECLARED_STATUSES):
        raise TargetFailure("malformed", f"Field 'declared_status' must be one of {sorted(VALID_DECLARED_STATUSES)} or null", operation=op)
    declared_status = declared_status.strip().lower() if isinstance(declared_status, str) else None

    if "receipt_files" in spec and spec["receipt_files"] is None:
        raise TargetFailure("malformed", "Field 'receipt_files' must be a list", operation=op)
    if "receipts" in spec and spec["receipts"] is None:
        raise TargetFailure("malformed", "Field 'receipts' must be a list or object", operation=op)
    receipts_by_id, receipt_aliases = _load_receipts(spec, base_dir=base_dir, budgets=budgets, operation=op)

    files_root: Path | None = None
    raw_root = spec.get("files_root")
    if raw_root is not None:
        if not isinstance(raw_root, str) or not raw_root.strip():
            raise TargetFailure("malformed", "Field 'files_root' must be a non-empty relative path", operation=op)
        if base_dir is None:
            raise _fail("integrity", "Cannot resolve files_root without a manifest directory", check="files_root_base_dir")
        files_root = base_dir if raw_root == "." else base_dir / _safe_relative_path(raw_root, field_name="files_root")
        if not files_root.is_dir():
            raise _fail("integrity", f"files_root {raw_root!r} is not a directory", check="files_root_missing")
        try:
            files_root.resolve().relative_to(base_dir.resolve())
        except ValueError as exc:
            raise TargetFailure("access", f"files_root escapes manifest directory: {raw_root!r}", operation=op) from exc
    files = _load_files(spec.get("files"), files_root=files_root, budgets=budgets)

    # Diff binding: hash the diff file, then require it to touch only declared files.
    raw_diff = spec.get("diff_file")
    diff: dict[str, Any] = {"file": None, "sha256": None, "verified": False, "reason": "no_diff_declared", "touched": []}
    diff_files: set[str] = set()
    if raw_diff is not None:
        diff_rel = _safe_relative_path(raw_diff, field_name="diff_file")
        diff_sha = _require_digest(spec.get("diff_sha256"), field_name="diff_sha256")
        diff["file"], diff["sha256"] = diff_rel, diff_sha
        if base_dir is None:
            diff["reason"] = "content_unavailable"
        else:
            resolved = _resolve_confined(base_dir, diff_rel, what="diff file")
            if resolved is None:
                diff["reason"] = "content_unavailable"
            else:
                diff_bytes = bounded_read_bytes(resolved, budgets.max_bytes, operation=op)
                if not hmac.compare_digest(sha256_hex(diff_bytes), diff_sha or ""):
                    raise _fail("integrity", "Diff file sha256 does not match the packet (forged or stale diff)", check="diff_sha256")
                touched = _parse_diff_files(diff_bytes.decode("utf-8", errors="replace"))
                declared_paths = {f["path"] for f in files}
                undeclared = sorted(set(touched) - declared_paths)
                if undeclared:
                    raise _fail(
                        "integrity",
                        f"Diff touches files not declared in the packet: {undeclared[:5]}",
                        check="diff_undeclared_files",
                    )
                diff_files = set(touched)
                diff.update({"verified": True, "reason": "content_hash_matches", "touched": sorted(touched)})
    elif spec.get("diff_sha256") is not None:
        raise TargetFailure("malformed", "Field 'diff_sha256' requires 'diff_file'", operation=op)

    nc_policy_raw = spec.get("negative_control_policy") if "negative_control_policy" in spec else None
    nc_policy = validate_nc_policy(nc_policy_raw, field_name="negative_control_policy") if nc_policy_raw is not None else None
    cap_contracts_raw = spec.get("capability_contracts") if "capability_contracts" in spec else None
    cap_contracts_map: dict[str, dict[str, Any]] = {}
    if cap_contracts_raw is not None:
        if isinstance(cap_contracts_raw, dict):
            raw_items = list(cap_contracts_raw.items())
        elif isinstance(cap_contracts_raw, list):
            raw_items = [(None, c) for c in cap_contracts_raw]
        else:
            raise TargetFailure("malformed", "Field 'capability_contracts' must be a dict or list of contracts", operation=op)
        for exp_cid, c_obj in raw_items:
            try:
                verified_c = verify_capability_contract(c_obj, expected_capability_id=exp_cid)
            except CapabilityContractFailure as exc:
                raise _fail(
                    exc.failure_kind if exc.failure_kind in ("malformed", "conflict", "access", "integrity", "selection") else "malformed",
                    f"Invalid capability_contracts entry: {exc.reason}",
                    check="capability_contracts",
                ) from exc
            cid_key = verified_c["capability_id"]
            if cid_key in cap_contracts_map:
                raise TargetFailure("conflict", f"Duplicate capability contract for {cid_key!r}", operation=op)
            cap_contracts_map[cid_key] = verified_c
    fleet_scope_raw = spec.get("fleet_scope_score") if "fleet_scope_score" in spec else None
    fleet_scope_result: dict[str, Any] | None = None
    if fleet_scope_raw is not None:
        try:
            fleet_scope_result = verify_score_seal_only(
                fleet_scope_raw,
                expected_as_of_utc=now_utc,
                require_fleet_wide=True,
                operation=op,
            )
        except FleetScopeFailure as exc:
            raise _fail(
                exc.failure_kind if exc.failure_kind in ("malformed", "conflict", "access", "integrity", "selection") else "integrity",
                f"Invalid fleet_scope_score: {exc.reason}",
                check="fleet_scope_score",
            ) from exc
    tests = _load_tests(spec.get("tests"), receipts_by_id=receipts_by_id, receipt_aliases=receipt_aliases, flags=flags)
    claims = _evaluate_claims(
        spec.get("claims"),
        files=files,
        tests=tests,
        receipts_by_id=receipts_by_id,
        receipt_aliases=receipt_aliases,
        diff_verified=diff["verified"],
        diff_files=diff_files,
        flags=flags,
        nc_policy=nc_policy,
        capability_contracts=cap_contracts_map if cap_contracts_raw is not None else None,
        now_utc=now_utc,
        fleet_scope_result=fleet_scope_result,
    )

    # Cross-check optional declared counts strictly against actual collections.
    actual_counts = {
        "file_count": len(files),
        "test_count": len(tests),
        "claim_count": len(claims),
        "receipt_count": len(receipts_by_id),
    }
    for count_key, actual_val in actual_counts.items():
        if count_key in spec:
            declared_val = _require_strict_nonneg_int(spec[count_key], field_name=count_key)
            if declared_val != actual_val:
                raise _fail(
                    "integrity",
                    f"Declared {count_key}={declared_val} does not match actual count {actual_val}",
                    check="count_mismatch",
                )

    verified_claim_files = {p for c in claims if c["status"] == "verified" for p in c["files"]}
    for f in files:
        f["diff_covered"] = f["path"] in diff_files
        f["claimed"] = f["path"] in verified_claim_files
    unclaimed_files = sorted(f["path"] for f in files if not f["claimed"])
    files_not_in_diff = sorted(f["path"] for f in files if not f["diff_covered"]) if diff["verified"] else sorted(f["path"] for f in files)
    failed_tests = sorted(t["test_id"] for t in tests if t["outcome"] == "failed")
    unbound_passed_tests = sorted(t["test_id"] for t in tests if t["outcome"] == "passed" and not t["bound"])
    bound_passed_tests = sorted(t["test_id"] for t in tests if t["outcome"] == "passed" and t["bound"])
    not_run_tests = sorted(t["test_id"] for t in tests if t["outcome"] in {"skipped", "not_run"})
    unverified_claims = [c["claim_id"] for c in claims if c["status"] == "unverified"]
    contradicted_claims = [c["claim_id"] for c in claims if c["status"] == "contradicted"]
    blocked_claims = [c["claim_id"] for c in claims if c["status"] == "blocked"]
    missing_nc_claims = [c["claim_id"] for c in claims if c["negative_control_raw"] is None]
    unverified_nc_claims = [c["claim_id"] for c in claims if not c["negative_control_verified"]]
    contract_violation_claims = [c["claim_id"] for c in claims if c.get("capability_contract_verdict") == "violation"]
    contract_incomplete_claims = [c["claim_id"] for c in claims if c.get("capability_contract_verdict") == "incomplete"]
    contract_unknown_claims = [c["claim_id"] for c in claims if c.get("capability_contract_verdict") == "unknown"]
    any_cap_contract_cited = any("capability_id" in c for c in claims) or cap_contracts_raw is not None
    any_fleet_scope_cited = any(c.get("cites_fleet_adherence") for c in claims) or fleet_scope_raw is not None
    fleet_scope_incomplete_claims = [c["claim_id"] for c in claims if c.get("cites_fleet_adherence") and c.get("fleet_scope_status") != "adherent"]
    overclaims = [c["claim_id"] for c in claims if c["overclaim"]]
    unverified_files = sorted(f["path"] for f in files if not f["content_verified"])

    # Empty or missing tests, zero bound passing tests, any missing/failing negative control,
    # any violation/incomplete/unknown capability contract, or unverified/stale/subset fleet scope
    # citation can NEVER read complete.
    complete = not (
        unverified_claims
        or contradicted_claims
        or blocked_claims
        or unverified_nc_claims
        or contract_violation_claims
        or contract_incomplete_claims
        or contract_unknown_claims
        or fleet_scope_incomplete_claims
        or unclaimed_files
        or files_not_in_diff
        or not bound_passed_tests
        or failed_tests
        or unbound_passed_tests
        or not_run_tests
        or unverified_files
        or not diff["verified"]
    )
    if blocked_claims:
        status = "blocked"
    elif failed_tests or contradicted_claims:
        status = "contradicted"
    elif complete:
        status = "verified"
    else:
        status = "incomplete"

    if (declared_status == "complete" or declared_complete_flag is True) and not complete:
        overclaims.append("packet")
    if overclaims and fail_on_overclaim:
        raise _fail(
            "integrity",
            f"Overclaim rejected (fail closed): unverified/contradicted evidence declared complete: {overclaims[:5]}",
            check="overclaim",
        )

    receipt_summary = [
        {"receipt_id": r["receipt_id"], "digest": r["digest"], "checksum_verified": r["checksum_verified"], "step_count": r["step_count"]}
        for r in sorted(receipts_by_id.values(), key=lambda x: x["receipt_id"])
    ]
    seal_payload = _seal_body(
        packet_id=packet_id,
        declared_status=declared_status,
        diff=diff,
        files=files,
        tests=tests,
        claims=claims,
        receipts=receipt_summary,
        negative_control_policy=nc_policy_raw,
        capability_contracts_raw=cap_contracts_raw,
        fleet_scope_raw=fleet_scope_raw,
    )
    if created_at_utc is not None:
        seal_payload["created_at_utc"] = created_at_utc
    if sealed_at_utc is not None:
        seal_payload["sealed_at_utc"] = sealed_at_utc
    seal = "pktb:" + sha256_hex(_strict_json_canonical(seal_payload))
    exported_claims = [{k: v for k, v in c.items() if k not in ("negative_control_raw", "capability_run_raw")} for c in claims]
    data = {
        "schema": CHANGE_PACKET_SCHEMA,
        "packet_id": packet_id,
        "label": label,
        "status": status,
        "complete": complete,
        "absence_claimable": False if (any_cap_contract_cited or any_fleet_scope_cited) else complete,
        "negative_control_absence_claimable": False,
        "capability_contract_absence_claimable": False,
        "fleet_scope_absence_claimable": False,
        "fleet_scope_incomplete_claims": fleet_scope_incomplete_claims,
        "fleet_scope_summary": (
            {
                "score_seal": fleet_scope_result["score_seal"],
                "freshness_status": fleet_scope_result["freshness_status"],
                "fleet_adherent": fleet_scope_result["fleet_adherent"],
                "fleet_wide_verified": fleet_scope_result["fleet_wide_verified"],
                "denominator": fleet_scope_result["denominator"],
                "score_interval": fleet_scope_result["score_interval"],
                "unmeasured_count": fleet_scope_result["unmeasured_count"],
                "gaps": fleet_scope_result["gaps"],
                "absence_claimable": False,
            }
            if fleet_scope_result is not None
            else None
        ),
        "contract_violation_claims": contract_violation_claims,
        "contract_incomplete_claims": contract_incomplete_claims,
        "contract_unknown_claims": contract_unknown_claims,
        "declared_status": declared_status,
        "overclaims": sorted(set(overclaims)),
        "data_only": True,
        "executable": False,
        "source": source_label,
        "diff": diff,
        "file_count": len(files),
        "test_count": len(tests),
        "claim_count": len(claims),
        "receipt_count": len(receipt_summary),
        "verified_claim_count": sum(1 for c in claims if c["status"] == "verified"),
        "unverified_claims": unverified_claims,
        "contradicted_claims": contradicted_claims,
        "blocked_claims": blocked_claims,
        "missing_negative_control_claims": missing_nc_claims,
        "unverified_negative_control_claims": unverified_nc_claims,
        "unclaimed_files": unclaimed_files,
        "files_not_in_diff": files_not_in_diff,
        "unverified_files": unverified_files,
        "failed_tests": failed_tests,
        "not_run_tests": not_run_tests,
        "unbound_passed_tests": unbound_passed_tests,
        "files": files,
        "tests": tests,
        "claims": exported_claims,
        "receipts": receipt_summary,
        "packet_seal": seal,
        "created_at_utc": created_at_utc,
        "sealed_at_utc": sealed_at_utc,
        "flagged_inert_patterns": flags,
    }
    return data, seal


def compute_packet_seal(
    spec: dict[str, Any],
    *,
    base_dir: Path | None = None,
    budgets: Budgets | None = None,
    now_utc: str | None = None,
) -> str:
    """Compute the canonical ``pktb:`` seal for a packet spec (used to seal fixtures; never trusts a declared seal)."""
    _, seal = _evaluate(
        {**spec, "fail_on_overclaim": False},
        base_dir=base_dir,
        source_label="<seal>",
        budgets=budgets or Budgets(),
        now_utc=now_utc,
    )
    return seal


def evaluate_change_packet(
    spec: dict[str, Any],
    *,
    base_dir: Path | None = None,
    source_label: str = "<change_packet>",
    budgets: Budgets | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Verify a sealed change packet and report claim/coverage honesty as a ``gov_core.envelope/1``."""
    op = "evaluate_change_packet"
    b = budgets or Budgets()
    require_seal = _require_strict_bool(spec.get("require_packet_seal", True) if isinstance(spec, dict) else True, field_name="require_packet_seal", operation=op)
    data, seal = _evaluate(spec, base_dir=base_dir, source_label=source_label, budgets=b, now_utc=now_utc)

    declared_seal = spec.get("packet_seal")
    if declared_seal is None:
        if require_seal:
            raise _fail("integrity", "Unsealed change packet rejected (fail closed: 'packet_seal' required)", check="packet_seal_missing")
        seal_verified = False
    else:
        if not isinstance(declared_seal, str) or not _SEAL_RX.match(declared_seal.strip().lower()):
            raise TargetFailure("malformed", "Field 'packet_seal' must be 'pktb:<64 hex>'", operation=op)
        if not hmac.compare_digest(declared_seal.strip().lower(), seal):
            raise _fail("integrity", "Packet seal mismatch (forged or edited packet; fail closed)", check="packet_seal")
        seal_verified = True
    data["seal_verified"] = seal_verified

    omitted = (
        len(data["unverified_claims"])
        + len(data["contradicted_claims"])
        + len(data["blocked_claims"])
        + len(data["unverified_negative_control_claims"])
        + len(data["unclaimed_files"])
        + len(data["files_not_in_diff"])
        + len(data["unverified_files"])
        + len(data["failed_tests"])
        + len(data["not_run_tests"])
        + len(data["unbound_passed_tests"])
        + (0 if data["test_count"] > 0 else 1)
        + (0 if data["diff"]["verified"] else 1)
    )
    has_partial_evidence = (
        data["verified_claim_count"] > 0
        or any(f["content_verified"] for f in data["files"])
        or data["diff"]["verified"]
        or any(t["outcome"] == "passed" and t["bound"] for t in data["tests"])
    )
    if data["complete"] and seal_verified:
        coverage = CoverageDeclaration.complete("change_packet")
    elif has_partial_evidence:
        coverage = CoverageDeclaration(scope="change_packet", status="partial", omitted_count=max(1, omitted))
    else:
        coverage = CoverageDeclaration(scope="change_packet", status="unknown", omitted_count=max(1, omitted))
    if not seal_verified:
        data["complete"] = False
        data["absence_claimable"] = False
        if data["status"] == "verified":
            data["status"] = "incomplete"

    limitations = [
        "Packets, diffs, files, and receipts are parsed strictly as inert data and never executed.",
        "An unverified, blocked, or contradicted claim is never reported complete; 'complete' requires every claim, negative control, file, diff, and test binding verified.",
        "Seals are unkeyed SHA-256 checksums (tamper-evident, not keyed signatures); a bound test attests a sealed declared outcome against a verified receipt step.",
        "Diff parsing covers git unified diff only (diff --git, ---/+++, rename/copy headers); Binary files, diff --cc combined merge diffs, and Index: header forms are out of scope (declared residual) and are never claimed complete.",
        "Negative-control quality is declared (not judged semantically), unkeyed seals are tamper-evident checksums (not keyed signatures), and a discriminating control proves the checker can fail on that failure class rather than universal claim truth.",
    ]
    if data["missing_negative_control_claims"]:
        limitations.append(
            f"Missing negative control (packet cannot read complete): {', '.join(data['missing_negative_control_claims'])}."
        )
    non_missing_unv = [
        cid for cid in data["unverified_negative_control_claims"] if cid not in data["missing_negative_control_claims"]
    ]
    if non_missing_unv:
        limitations.append(
            f"Unverified or blocked negative control (packet cannot read complete): {', '.join(non_missing_unv)}."
        )
    if data["fleet_scope_incomplete_claims"]:
        limitations.append(
            f"Fleet adherence claim lacks a current, verified, full-fleet adherent scope score (packet cannot read complete): {', '.join(data['fleet_scope_incomplete_claims'])}."
        )

    facet = make_facet("change_packet", data, coverage=coverage, item_count=data["claim_count"])
    return make_envelope(
        target_path=source_label,
        detected_kind="change_packet",
        facets={"change_packet": facet},
        signatures=[
            make_signature(
                "change_packet",
                data["status"],
                {
                    "claims": data["claim_count"],
                    "verified_claims": data["verified_claim_count"],
                    "blocked_claims": len(data["blocked_claims"]),
                    "missing_negative_controls": len(data["missing_negative_control_claims"]),
                    "files": data["file_count"],
                    "coverage_status": coverage.status,
                },
            )
        ],
        limitations=limitations,
        source_mode="offline_capture",
        sha256=seal.split(":", 1)[1],
    )


def run_change_packet_manifest(
    manifest_path: str | Path,
    *,
    budgets: Budgets | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Load a change packet manifest strictly, verify it, pack a sealed bundle, and export KG triples."""
    b = budgets or Budgets()
    mp = Path(manifest_path)
    spec = _strict_read_packet_json(mp, b.max_bytes, operation="run_change_packet_manifest")
    env = evaluate_change_packet(spec, base_dir=mp.parent, source_label=str(mp), budgets=b, now_utc=now_utc)
    data = env["facets"]["change_packet"]["data"]
    coverage = env["facets"]["change_packet"]["coverage"]
    bundle = pack_gov_bundle([env], case_id=data["packet_id"], notes="Evidence-carrying change packet verification")
    kg_triples = export_knowledge_graph_triples(bundle)
    return {
        "schema": CHANGE_PACKET_REPORT_SCHEMA,
        "case_id": data["packet_id"],
        "packet_id": data["packet_id"],
        "label": data["label"],
        "status": data["status"],
        "complete": data["complete"],
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "packet_seal": data["packet_seal"],
        "seal_verified": data["seal_verified"],
        "claim_count": data["claim_count"],
        "verified_claim_count": data["verified_claim_count"],
        "unverified_claims": data["unverified_claims"],
        "contradicted_claims": data["contradicted_claims"],
        "blocked_claims": data["blocked_claims"],
        "missing_negative_control_claims": data["missing_negative_control_claims"],
        "unverified_negative_control_claims": data["unverified_negative_control_claims"],
        "unclaimed_files": data["unclaimed_files"],
        "file_count": data["file_count"],
        "test_count": data["test_count"],
        "receipt_count": data["receipt_count"],
        "absence_claimable": data["absence_claimable"],
        "negative_control_absence_claimable": False,
        "coverage": coverage,
        "limitations": env["limitations"],
        "data_only": True,
        "executable": False,
        "flagged_inert_patterns": data["flagged_inert_patterns"],
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }


__all__ = [
    "CHANGE_PACKET_REPORT_SCHEMA",
    "CHANGE_PACKET_SCHEMA",
    "compute_packet_seal",
    "compute_test_digest",
    "evaluate_change_packet",
    "run_change_packet_manifest",
]
