"""Single-source edit-tool protocol for the bounded executor loop (Item 1, kilo #2).

Design invariants (stdlib only, no new dependencies, no vendor code):
* Every mutating edit path (executor loop tool, Executor tab approve/apply, direct callers)
  routes through this module.
* Exact-unique-string replace: exact byte/character match only (never fuzzy, whitespace-folded,
  case-folded, or first-match). Anchor occurring 0 or 2+ times refuses cleanly, tree untouched.
  Span guard guarantees zero bytes outside the anchor span change. Self-referential splice
  (replacement containing anchor) refuses by default.
* Full-function replacement: function start/end located by ``ast.parse``, never model-supplied
  line numbers. Validated before write: parses, target function preserved, required names
  present, no undeclared new imports, no sibling top-level definitions renamed or removed.
* Patch-envelope edits: NO model-authored unified diff unless the endpoint has derived ledger
  proof (never hardcoded model lists, never self-declared). Even then, exact context match is
  required; 1-line drift refuses whole.
* Hash binding & atomicity: every proposal and apply binds ``pre_sha256`` -> ``post_sha256`` with
  a tamper-evident SHA-256 seal. Drift between proposal and approval voids approval. No-op edits
  (post == pre) demote to ``unknown`` / ``noop_edit``. Atomic temp-file + ``os.replace`` write
  restores/leaves original bytes untouched on failure. Multi-file edits refuse named
  (``multi_file_edit_out_of_scope``).
* Path & encoding discipline: rejects traversal, symlink escape, ``.git/`` writes, protected
  paths, and secret-named targets (reusing ``is_secret_file_path``). Preserves original BOM and
  CRLF/LF line-ending state or refuses (never silently rewrites).
* Closed-set verdicts: ``complete`` | ``partial`` | ``unknown`` | ``blocked``;
  ``absence_claimable`` is strictly ``False`` on every result and fixture.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

from .io_guard import ComposeFailure, assert_confined_path
from .path_guards import is_agent_definition_path, is_command_definition_path, is_permission_config_path, is_secret_file_path

SCHEMA = "compose_core.edit_protocol/1"
VERDICTS = frozenset({"complete", "partial", "unknown", "blocked"})
SEAL_PREFIX = "edtp:"
PATCH_UNLOCK_MIN_PASSES = 10
MAX_EDIT_FILE_BYTES = 2 * 1024 * 1024
MAX_DIFF_CHARS = 24_000

_UTF8_BOM = b"\xef\xbb\xbf"
_SHELL_BYPASS_RX = re.compile(
    r"(?:[;&|<>`\r\n]|\$\(|\$\{|['\"]|(?:\s|^)(?:-C|--git-dir|--work-tree|--exec|--ext-diff|--output|-c)\b)",
    re.IGNORECASE,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_seal(obj: dict[str, Any], *, field: str = "result_seal") -> str:
    body = {k: v for k, v in obj.items() if k != field}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return SEAL_PREFIX + hashlib.sha256(canon.encode("utf-8")).hexdigest()


def is_secret_or_git_write_path(rel_or_abs: Path) -> bool:
    """Delegate to the single-source guard in ``path_guards`` (blocks secret files and ``.git/``)."""
    return is_secret_file_path(rel_or_abs, block_git_dir=True)


def confine_edit_path(workspace_root: Path, rel_path: Any) -> tuple[Path | None, str | None]:
    """Confine a relative edit target strictly inside ``workspace_root``."""
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None, "invalid_path"
    raw = rel_path.strip()
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        return None, "invalid_path"
    p = Path(raw)
    if p.is_absolute():
        return None, "path_outside_repo_root"
    if ".." in p.parts:
        return None, "path_traversal_blocked"
    norm_parts = [part.rstrip(" .").lower() for part in p.parts]
    if ".git" in norm_parts:
        return None, "git_dir_write_blocked"
    if is_permission_config_path(p):
        return None, "permission_config_write_blocked"
    if is_agent_definition_path(p):
        return None, "agent_definition_write_blocked"
    if is_command_definition_path(p):
        return None, "command_definition_write_blocked"
    if is_secret_file_path(p, block_git_dir=True):
        return None, "secret_file_blocked"
    if _SHELL_BYPASS_RX.search(raw):
        return None, "shell_spelling_blocked"
    root = workspace_root.resolve()
    candidate = root / p
    cur = root
    for part in p.parts:
        cur = cur / part
        if cur.is_symlink():
            return None, "symlink_escape_blocked"
    try:
        resolved = candidate.resolve(strict=False)
        resolved.relative_to(root)
    except ValueError:
        return None, "path_outside_repo_root"
    if is_permission_config_path(resolved.relative_to(root)):
        return None, "permission_config_write_blocked"
    if is_agent_definition_path(resolved.relative_to(root)):
        return None, "agent_definition_write_blocked"
    if is_command_definition_path(resolved.relative_to(root)):
        return None, "command_definition_write_blocked"
    if is_secret_file_path(resolved.relative_to(root), block_git_dir=True):
        return None, "secret_file_blocked"
    try:
        assert_confined_path(resolved, operation="edit_protocol")
    except ComposeFailure:
        return None, "protected_path_blocked"
    return resolved, None


def detect_encoding_state(raw_bytes: bytes) -> dict[str, Any]:
    has_bom = raw_bytes.startswith(_UTF8_BOM)
    body = raw_bytes[len(_UTF8_BOM):] if has_bom else raw_bytes
    crlf = body.count(b"\r\n")
    lf_only = body.replace(b"\r\n", b"").count(b"\n")
    if crlf > 0 and lf_only == 0:
        newline = "crlf"
    elif lf_only > 0 and crlf == 0:
        newline = "lf"
    elif crlf > 0 and lf_only > 0:
        newline = "mixed"
    else:
        newline = "none"
    return {"bom": has_bom, "newline": newline}


def _decode_raw(raw_bytes: bytes) -> tuple[str | None, dict[str, Any]]:
    enc = detect_encoding_state(raw_bytes)
    body = raw_bytes[len(_UTF8_BOM):] if enc["bom"] else raw_bytes
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return None, enc
    return text, enc


def _encode_preserving(text: str, enc: dict[str, Any]) -> tuple[bytes | None, str | None]:
    # Never silently normalize CRLF <-> LF. Reject if caller introduces mismatched endings on strict files.
    if enc["newline"] == "crlf":
        bare_lf = text.replace("\r\n", "").count("\n")
        if bare_lf > 0:
            return None, "encoding_newline_mismatch"
    elif enc["newline"] == "lf":
        if "\r\n" in text or "\r" in text:
            return None, "encoding_newline_mismatch"
    raw = text.encode("utf-8")
    if enc["bom"]:
        raw = _UTF8_BOM + raw
    return raw, None


def _make_diff(path: str, old_text: str, new_text: str) -> str:
    diff = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
    )
    return "".join(diff)[:MAX_DIFF_CHARS]


def _refused_result(path: str, code: str, detail: str, *, mode: str = "exact_unique", pre_sha: str | None = None) -> dict[str, Any]:
    res = {
        "schema": SCHEMA,
        "ok": False,
        "mode": mode,
        "path": path,
        "outcome": "blocked",
        "verdict": "blocked",
        "refusal_code": code,
        "detail": detail,
        "pre_sha256": pre_sha,
        "post_sha256": pre_sha,
        "diff": "",
        "mutated": False,
        "absence_claimable": False,
    }
    res["result_seal"] = compute_seal(res)
    return res


def _top_level_defs(tree: ast.Module) -> dict[str, str]:
    defs: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defs[node.name] = type(node).__name__
    return defs


def _extract_imports(src: str) -> set[str]:
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return set()
    imps: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imps.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                imps.add(f"{mod}.{alias.name}" if mod else alias.name)
    return imps


def validate_python_change(
    new_source: str,
    old_source: str,
    *,
    required_names: list[str] | None = None,
    forbid_new_imports: bool = False,
    allowed_new_imports: list[str] | None = None,
    check_siblings: bool = False,
    target_function: str | None = None,
) -> tuple[bool, str | None]:
    try:
        new_tree = ast.parse(new_source)
    except SyntaxError as exc:
        return False, f"ast_syntax_error:line_{exc.lineno}"
    try:
        old_tree = ast.parse(old_source)
    except SyntaxError:
        old_tree = None

    if required_names:
        defined: set[str] = set()
        for node in ast.walk(new_tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.add(node.name)
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        defined.add(tgt.id)
        missing = sorted(n for n in required_names if n not in defined)
        if missing:
            return False, f"missing_required_names:{','.join(missing)}"

    if forbid_new_imports or allowed_new_imports is not None:
        allowed = set(allowed_new_imports or [])
        added = sorted((_extract_imports(new_source) - _extract_imports(old_source)) - allowed)
        if added:
            return False, f"new_imports_forbidden:{','.join(added[:5])}"

    if check_siblings and old_tree is not None:
        old_defs = _top_level_defs(old_tree)
        new_defs = _top_level_defs(new_tree)
        for name, kind in old_defs.items():
            if name == target_function:
                if name not in new_defs:
                    return False, f"replacement_missing_target_function:{name}"
                continue
            if new_defs.get(name) != kind:
                return False, f"sibling_definition_changed:{name}"
    return True, None


# --------------------------------------------------------------------------- Edit modes


def reject_multi_file_edit(paths: list[str]) -> dict[str, Any]:
    return _refused_result(
        ",".join(str(p) for p in paths[:5]),
        "multi_file_edit_out_of_scope",
        f"multi-file edit ({len(paths)} files) is out of scope for kilo #2; edit one file at a time",
        mode="multi_file",
    )


def prepare_exact_unique_edit(
    workspace_root: Path,
    rel_path: Any,
    old_string: Any,
    new_string: Any,
    *,
    required_names: list[str] | None = None,
    forbid_new_imports: bool = False,
    allowed_new_imports: list[str] | None = None,
    allow_self_referential: bool = False,
) -> dict[str, Any]:
    """Prepare a hash-bound exact-unique string replace proposal without touching disk."""
    path_label = rel_path if isinstance(rel_path, str) else ""
    target, perr = confine_edit_path(workspace_root, rel_path)
    if perr or target is None:
        return _refused_result(path_label, perr or "invalid_path", "path refused by edit protocol", mode="exact_unique")
    if not isinstance(old_string, str) or not old_string or not isinstance(new_string, str):
        return _refused_result(path_label, "malformed_args", "old_string (non-empty) and new_string must be strings", mode="exact_unique")
    if not target.is_file():
        return _refused_result(path_label, "file_not_found", "target file does not exist", mode="exact_unique")
    if target.stat().st_size > MAX_EDIT_FILE_BYTES:
        return _refused_result(path_label, "file_too_large", "target file exceeds max edit size", mode="exact_unique")

    raw_bytes = target.read_bytes()
    pre_sha = _sha256_bytes(raw_bytes)
    text, enc = _decode_raw(raw_bytes)
    if text is None:
        return _refused_result(path_label, "encoding_non_utf8", "target file is not valid UTF-8", mode="exact_unique", pre_sha=pre_sha)

    count = text.count(old_string)
    if count == 0:
        return _refused_result(path_label, "anchor_not_found", "old_string occurred 0 times (exact match required); file untouched", mode="exact_unique", pre_sha=pre_sha)
    if count > 1:
        return _refused_result(path_label, "anchor_ambiguous", f"old_string occurred {count} times (must be exactly 1); file untouched", mode="exact_unique", pre_sha=pre_sha)
    if not allow_self_referential and old_string != new_string and old_string in new_string:
        return _refused_result(path_label, "self_referential_splice", "replacement contains the anchor string; refused to prevent unbounded expansion", mode="exact_unique", pre_sha=pre_sha)

    start_idx = text.index(old_string)
    end_idx = start_idx + len(old_string)
    updated_text = text[:start_idx] + new_string + text[end_idx:]

    # Span guard: verify zero characters changed outside [start_idx, end_idx].
    if updated_text[:start_idx] != text[:start_idx] or updated_text[start_idx + len(new_string):] != text[end_idx:]:
        return _refused_result(path_label, "span_guard_violation", "edit would modify bytes outside declared anchor span", mode="exact_unique", pre_sha=pre_sha)

    post_bytes, enc_err = _encode_preserving(updated_text, enc)
    if enc_err or post_bytes is None:
        return _refused_result(path_label, enc_err or "encoding_error", "edit breaks original BOM/CRLF encoding state", mode="exact_unique", pre_sha=pre_sha)

    post_sha = _sha256_bytes(post_bytes)
    if post_sha == pre_sha:
        res = {
            "schema": SCHEMA,
            "ok": False,
            "mode": "exact_unique",
            "path": path_label.strip().replace("\\", "/"),
            "outcome": "demoted_noop",
            "verdict": "unknown",
            "refusal_code": "noop_edit",
            "detail": "post_sha256 equals pre_sha256; no-op edit never counts as progress or pass",
            "pre_sha256": pre_sha,
            "post_sha256": post_sha,
            "encoding": enc,
            "diff": "",
            "mutated": False,
            "absence_claimable": False,
        }
        res["result_seal"] = compute_seal(res)
        return res

    if target.suffix.lower() == ".py":
        ok_py, py_err = validate_python_change(
            updated_text,
            text,
            required_names=required_names,
            forbid_new_imports=forbid_new_imports,
            allowed_new_imports=allowed_new_imports,
        )
        if not ok_py:
            return _refused_result(path_label, py_err or "python_validation_failed", "Python validation failed; file untouched", mode="exact_unique", pre_sha=pre_sha)

    proposal = {
        "schema": SCHEMA,
        "ok": True,
        "mode": "exact_unique",
        "path": path_label.strip().replace("\\", "/"),
        "outcome": "proposed",
        "verdict": "complete",
        "refusal_code": None,
        "detail": "exact unique span prepared",
        "pre_sha256": pre_sha,
        "post_sha256": post_sha,
        "encoding": enc,
        "span": {"start_char": start_idx, "end_char": end_idx},
        "diff": _make_diff(path_label, text, updated_text),
        "mutated": False,
        "absence_claimable": False,
        "_post_bytes": post_bytes,
    }
    proposal["result_seal"] = compute_seal({k: v for k, v in proposal.items() if k != "_post_bytes"})
    return proposal


def prepare_full_function_edit(
    workspace_root: Path,
    rel_path: Any,
    function_name: Any,
    new_function_source: Any,
    *,
    required_names: list[str] | None = None,
    allowed_new_imports: list[str] | None = None,
) -> dict[str, Any]:
    """Replace one top-level Python function located strictly by ``ast.parse`` (never line numbers)."""
    path_label = rel_path if isinstance(rel_path, str) else ""
    target, perr = confine_edit_path(workspace_root, rel_path)
    if perr or target is None:
        return _refused_result(path_label, perr or "invalid_path", "path refused by edit protocol", mode="full_function")
    if target.suffix.lower() != ".py":
        return _refused_result(path_label, "unsupported_language", "full_function replacement supports .py files only", mode="full_function")
    if not isinstance(function_name, str) or not function_name.strip():
        return _refused_result(path_label, "malformed_args", "function_name must be a non-empty string", mode="full_function")
    if not isinstance(new_function_source, str) or not new_function_source.strip():
        return _refused_result(path_label, "malformed_args", "new_function_source must be a non-empty string", mode="full_function")
    if not target.is_file():
        return _refused_result(path_label, "file_not_found", "target file does not exist", mode="full_function")

    raw_bytes = target.read_bytes()
    pre_sha = _sha256_bytes(raw_bytes)
    text, enc = _decode_raw(raw_bytes)
    if text is None:
        return _refused_result(path_label, "encoding_non_utf8", "target file is not valid UTF-8", mode="full_function", pre_sha=pre_sha)

    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return _refused_result(path_label, f"ast_syntax_error:line_{exc.lineno}", "original file does not parse", mode="full_function", pre_sha=pre_sha)

    matches = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name.strip()
    ]
    if len(matches) == 0:
        return _refused_result(path_label, "function_not_found", f"top-level function {function_name!r} not found", mode="full_function", pre_sha=pre_sha)
    if len(matches) > 1:
        return _refused_result(path_label, "function_ambiguous", f"top-level function {function_name!r} defined {len(matches)} times", mode="full_function", pre_sha=pre_sha)

    node = matches[0]
    start_line = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
    end_line = (node.end_lineno or node.lineno)
    lines = text.splitlines(keepends=True)
    old_chunk = "".join(lines[start_line:end_line])
    nl = "\r\n" if enc["newline"] == "crlf" else "\n"
    rep = new_function_source
    if old_chunk.endswith("\r\n") and not rep.endswith("\r\n"):
        rep = rep.rstrip("\r\n") + "\r\n"
    elif old_chunk.endswith("\n") and not rep.endswith("\n"):
        rep = rep.rstrip("\r\n") + nl
    updated_text = "".join(lines[:start_line]) + rep + "".join(lines[end_line:])

    ok_py, py_err = validate_python_change(
        updated_text,
        text,
        required_names=required_names,
        forbid_new_imports=(allowed_new_imports is not None or True),
        allowed_new_imports=allowed_new_imports or [],
        check_siblings=True,
        target_function=function_name.strip(),
    )
    if not ok_py:
        return _refused_result(path_label, py_err or "python_validation_failed", "full-function validation failed; tree untouched", mode="full_function", pre_sha=pre_sha)

    post_bytes, enc_err = _encode_preserving(updated_text, enc)
    if enc_err or post_bytes is None:
        return _refused_result(path_label, enc_err or "encoding_error", "edit breaks original BOM/CRLF encoding state", mode="full_function", pre_sha=pre_sha)

    post_sha = _sha256_bytes(post_bytes)
    if post_sha == pre_sha:
        res = {
            "schema": SCHEMA,
            "ok": False,
            "mode": "full_function",
            "path": path_label.strip().replace("\\", "/"),
            "outcome": "demoted_noop",
            "verdict": "unknown",
            "refusal_code": "noop_edit",
            "detail": "post_sha256 equals pre_sha256; no-op edit never counts as pass",
            "pre_sha256": pre_sha,
            "post_sha256": post_sha,
            "encoding": enc,
            "diff": "",
            "mutated": False,
            "absence_claimable": False,
        }
        res["result_seal"] = compute_seal(res)
        return res

    proposal = {
        "schema": SCHEMA,
        "ok": True,
        "mode": "full_function",
        "path": path_label.strip().replace("\\", "/"),
        "outcome": "proposed",
        "verdict": "complete",
        "refusal_code": None,
        "detail": f"full-function replacement prepared for {function_name.strip()}",
        "pre_sha256": pre_sha,
        "post_sha256": post_sha,
        "encoding": enc,
        "diff": _make_diff(path_label, text, updated_text),
        "mutated": False,
        "absence_claimable": False,
        "_post_bytes": post_bytes,
    }
    proposal["result_seal"] = compute_seal({k: v for k, v in proposal.items() if k != "_post_bytes"})
    return proposal


def is_patch_envelope_unlocked(ledger_rows: list[dict[str, Any]], endpoint_label: str) -> dict[str, Any]:
    """Derive patch-envelope unlock strictly from DISTINCT canonicalized ``run_id``s (never malformed rows)."""
    if not isinstance(endpoint_label, str) or not endpoint_label.strip():
        return {"unlocked": False, "reason": "endpoint_missing", "diff_passes": 0, "required": PATCH_UNLOCK_MIN_PASSES}
    lbl = endpoint_label.strip()
    pass_run_ids: set[str] = set()
    fail_run_ids: set[str] = set()
    skipped_malformed = 0
    for r in ledger_rows:
        if not isinstance(r, dict):
            skipped_malformed += 1
            continue
        ce, tc, oc, pv = r.get("called_endpoint"), r.get("task_class"), r.get("outcome"), r.get("pass")
        if not all(isinstance(v, str) for v in (ce, tc, oc, pv)):
            skipped_malformed += 1
            continue
        if ce.strip() != lbl:
            continue
        if tc.strip().lower() != "diff-edit":
            continue
        raw_rid = r.get("run_id")
        if not isinstance(raw_rid, str) or not raw_rid.strip():
            skipped_malformed += 1
            continue
        rid = raw_rid.strip().lower()
        if oc.strip().lower() == "completed" and pv.strip().lower() == "true":
            pass_run_ids.add(rid)
        elif pv.strip().lower() == "false" or (isinstance(r.get("refusal_code"), str) and r["refusal_code"].strip() == "patch_context_mismatch"):
            fail_run_ids.add(rid)
    passes = len(pass_run_ids)
    failures = len(fail_run_ids)
    unlocked = passes >= PATCH_UNLOCK_MIN_PASSES and failures == 0
    return {
        "unlocked": unlocked,
        "reason": "ledger_verified" if unlocked else ("context_failures_present" if failures > 0 else "insufficient_ledger_proof"),
        "diff_passes": passes,
        "diff_failures": failures,
        "skipped_no_run_id": skipped_malformed,
        "required": PATCH_UNLOCK_MIN_PASSES,
    }


def prepare_patch_envelope_edit(
    workspace_root: Path,
    rel_path: Any,
    unified_diff_text: Any,
    *,
    ledger_rows: list[dict[str, Any]],
    endpoint_label: str,
) -> dict[str, Any]:
    """Apply a unified-diff patch envelope ONLY when unlocked by ledger evidence AND exact context matches."""
    path_label = rel_path if isinstance(rel_path, str) else ""
    unlock = is_patch_envelope_unlocked(ledger_rows, endpoint_label)
    if not unlock["unlocked"]:
        return _refused_result(
            path_label,
            "patch_envelope_locked_no_ledger_proof",
            f"unified-diff edits locked for {endpoint_label!r}: {unlock['reason']} ({unlock['diff_passes']}/{unlock['required']})",
            mode="patch_envelope",
        )
    target, perr = confine_edit_path(workspace_root, rel_path)
    if perr or target is None:
        return _refused_result(path_label, perr or "invalid_path", "path refused by edit protocol", mode="patch_envelope")
    if not isinstance(unified_diff_text, str) or not unified_diff_text.strip():
        return _refused_result(path_label, "malformed_patch", "patch text must be non-empty", mode="patch_envelope")
    if not target.is_file():
        return _refused_result(path_label, "file_not_found", "target file does not exist", mode="patch_envelope")

    raw_bytes = target.read_bytes()
    pre_sha = _sha256_bytes(raw_bytes)
    text, enc = _decode_raw(raw_bytes)
    if text is None:
        return _refused_result(path_label, "encoding_non_utf8", "target file is not valid UTF-8", mode="patch_envelope", pre_sha=pre_sha)

    # Strict single-hunk context parser (no fuzzy offsets, refuse whole on 1-line drift).
    orig_lines = text.splitlines(keepends=True)
    hunk_re = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
    patch_lines = unified_diff_text.splitlines(keepends=True)
    hunks: list[tuple[int, list[str]]] = []
    cur_start: int | None = None
    cur_body: list[str] = []
    for pl in patch_lines:
        if pl.startswith(("---", "+++")):
            continue
        m = hunk_re.match(pl)
        if m:
            if cur_start is not None:
                hunks.append((cur_start, cur_body))
            cur_start = int(m.group(1)) - 1
            cur_body = []
        elif cur_start is not None:
            if pl.startswith((" ", "+", "-")):
                cur_body.append(pl)
    if cur_start is not None:
        hunks.append((cur_start, cur_body))
    if not hunks:
        return _refused_result(path_label, "malformed_patch", "no valid @@ hunk found", mode="patch_envelope", pre_sha=pre_sha)

    out_lines: list[str] = []
    cursor = 0
    for start, body in hunks:
        if start < cursor or start > len(orig_lines):
            return _refused_result(path_label, "patch_context_mismatch", "hunk line offset out of bounds or overlapping", mode="patch_envelope", pre_sha=pre_sha)
        out_lines.extend(orig_lines[cursor:start])
        pos = start
        for entry in body:
            tag, content = entry[0], entry[1:]
            if tag == " ":
                if pos >= len(orig_lines) or orig_lines[pos].rstrip("\r\n") != content.rstrip("\r\n"):
                    return _refused_result(path_label, "patch_context_mismatch", f"context mismatch at line {pos + 1}; refusing whole patch", mode="patch_envelope", pre_sha=pre_sha)
                out_lines.append(orig_lines[pos])
                pos += 1
            elif tag == "-":
                if pos >= len(orig_lines) or orig_lines[pos].rstrip("\r\n") != content.rstrip("\r\n"):
                    return _refused_result(path_label, "patch_context_mismatch", f"removal mismatch at line {pos + 1}; refusing whole patch", mode="patch_envelope", pre_sha=pre_sha)
                pos += 1
            elif tag == "+":
                out_lines.append(content)
        cursor = pos
    out_lines.extend(orig_lines[cursor:])
    updated_text = "".join(out_lines)
    post_bytes, enc_err = _encode_preserving(updated_text, enc)
    if enc_err or post_bytes is None:
        return _refused_result(path_label, enc_err or "encoding_error", "patch breaks original BOM/CRLF encoding state", mode="patch_envelope", pre_sha=pre_sha)
    post_sha = _sha256_bytes(post_bytes)
    if post_sha == pre_sha:
        return _refused_result(path_label, "noop_edit", "patch produces identical bytes", mode="patch_envelope", pre_sha=pre_sha)

    proposal = {
        "schema": SCHEMA,
        "ok": True,
        "mode": "patch_envelope",
        "path": path_label.strip().replace("\\", "/"),
        "outcome": "proposed",
        "verdict": "complete",
        "refusal_code": None,
        "detail": "patch envelope context verified",
        "pre_sha256": pre_sha,
        "post_sha256": post_sha,
        "encoding": enc,
        "diff": _make_diff(path_label, text, updated_text),
        "mutated": False,
        "absence_claimable": False,
        "_post_bytes": post_bytes,
    }
    proposal["result_seal"] = compute_seal({k: v for k, v in proposal.items() if k != "_post_bytes"})
    return proposal


def apply_edit_proposal(
    workspace_root: Path,
    proposal: dict[str, Any],
    *,
    expected_pre_sha256: str | None = None,
    expected_post_sha256: str | None = None,
) -> dict[str, Any]:
    """Atomically apply a hash-bound edit proposal; void if file drifted or seal mismatches."""
    if not isinstance(proposal, dict) or not proposal.get("ok"):
        return proposal if isinstance(proposal, dict) else _refused_result("", "malformed_proposal", "proposal must be a dict")
    public_body = {k: v for k, v in proposal.items() if k != "_post_bytes"}
    expected_seal = compute_seal(public_body)
    if proposal.get("result_seal") != expected_seal:
        return _refused_result(str(proposal.get("path") or ""), "proposal_seal_mismatch", "proposal seal does not match contents", mode=str(proposal.get("mode") or "exact_unique"))

    pre_sha = proposal.get("pre_sha256")
    post_sha = proposal.get("post_sha256")
    if expected_pre_sha256 is not None and expected_pre_sha256 != pre_sha:
        return _refused_result(str(proposal.get("path") or ""), "pre_hash_drift_approval_void", "approval pre_sha256 does not match proposal", mode=str(proposal.get("mode") or "exact_unique"), pre_sha=pre_sha)
    if expected_post_sha256 is not None and expected_post_sha256 != post_sha:
        return _refused_result(str(proposal.get("path") or ""), "post_hash_mismatch", "approval post_sha256 does not match proposal", mode=str(proposal.get("mode") or "exact_unique"), pre_sha=pre_sha)
    if pre_sha == post_sha:
        return _refused_result(str(proposal.get("path") or ""), "noop_edit", "cannot apply no-op edit", mode=str(proposal.get("mode") or "exact_unique"), pre_sha=pre_sha)

    target, perr = confine_edit_path(workspace_root, proposal.get("path"))
    if perr or target is None:
        return _refused_result(str(proposal.get("path") or ""), perr or "invalid_path", "path refused at apply time", mode=str(proposal.get("mode") or "exact_unique"), pre_sha=pre_sha)
    if not target.is_file():
        return _refused_result(str(proposal.get("path") or ""), "file_not_found", "target file disappeared before apply", mode=str(proposal.get("mode") or "exact_unique"), pre_sha=pre_sha)

    current_bytes = target.read_bytes()
    current_sha = _sha256_bytes(current_bytes)
    if current_sha != pre_sha:
        return _refused_result(
            str(proposal.get("path") or ""),
            "pre_hash_drift_approval_void",
            "file changed between proposal and approval; approval void, re-propose required",
            mode=str(proposal.get("mode") or "exact_unique"),
            pre_sha=current_sha,
        )

    post_bytes = proposal.get("_post_bytes")
    if not isinstance(post_bytes, bytes) or _sha256_bytes(post_bytes) != post_sha:
        return _refused_result(str(proposal.get("path") or ""), "post_bytes_hash_mismatch", "staged bytes do not match declared post_sha256", mode=str(proposal.get("mode") or "exact_unique"), pre_sha=current_sha)

    tmp = target.with_name(f".{target.name}.{os.getpid()}.edtp.tmp")
    try:
        tmp.write_bytes(post_bytes)
        os.replace(tmp, target)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return _refused_result(str(proposal.get("path") or ""), f"atomic_write_failed:{type(exc).__name__}", "write failed; original file untouched", mode=str(proposal.get("mode") or "exact_unique"), pre_sha=current_sha)

    written_sha = _sha256_bytes(target.read_bytes())
    if written_sha != post_sha:
        # Attempt rollback
        try:
            target.write_bytes(current_bytes)
        except OSError:
            pass
        return _refused_result(str(proposal.get("path") or ""), "post_write_hash_mismatch", "written bytes did not match post_sha256; rolled back", mode=str(proposal.get("mode") or "exact_unique"), pre_sha=current_sha)

    applied = {
        **public_body,
        "outcome": "completed",
        "verdict": "complete",
        "mutated": True,
        "detail": "applied atomically with hash binding verified",
    }
    applied["result_seal"] = compute_seal(applied)
    return applied


def verify_edit_result(result: dict[str, Any]) -> tuple[bool, str | None]:
    """Re-verify an edit result's seal, no-op honesty, and ``absence_claimable is False``."""
    if not isinstance(result, dict):
        return False, "result_not_object"
    if result.get("absence_claimable") is not False:
        return False, "absence_claimable_must_be_false"
    public_body = {k: v for k, v in result.items() if k != "_post_bytes"}
    if result.get("result_seal") != compute_seal(public_body):
        return False, "result_seal_mismatch"
    if result.get("verdict") == "complete" and result.get("pre_sha256") == result.get("post_sha256"):
        return False, "noop_claimed_complete"
    return True, None


def edit_protocol_fixture() -> dict[str, Any]:
    """Generic honest complete/partial/unknown/blocked reference fixture (field-by-field)."""
    return {
        "schema": SCHEMA,
        "cases": {
            "complete": {
                "schema": SCHEMA,
                "mode": "exact_unique",
                "verdict": "complete",
                "outcome": "completed",
                "pre_sha256": "a" * 64,
                "post_sha256": "b" * 64,
                "mutated": True,
                "refusal_code": None,
                "absence_claimable": False,
            },
            "partial": {
                "schema": SCHEMA,
                "mode": "exact_unique",
                "verdict": "partial",
                "outcome": "proposed",
                "pre_sha256": "a" * 64,
                "post_sha256": "b" * 64,
                "mutated": False,
                "refusal_code": None,
                "absence_claimable": False,
            },
            "unknown": {
                "schema": SCHEMA,
                "mode": "exact_unique",
                "verdict": "unknown",
                "outcome": "demoted_noop",
                "pre_sha256": "a" * 64,
                "post_sha256": "a" * 64,
                "mutated": False,
                "refusal_code": "noop_edit",
                "absence_claimable": False,
            },
            "blocked": {
                "schema": SCHEMA,
                "mode": "patch_envelope",
                "verdict": "blocked",
                "outcome": "blocked",
                "pre_sha256": "a" * 64,
                "post_sha256": "a" * 64,
                "mutated": False,
                "refusal_code": "patch_envelope_locked_no_ledger_proof",
                "absence_claimable": False,
            },
        },
    }
