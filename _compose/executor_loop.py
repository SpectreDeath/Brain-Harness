"""Bounded executor agent loop over gateway-routed models (Item 1, kilo #1).

Design invariants (stdlib only, no new dependencies, no vendor code):
* Calls go strictly through ``ModelChatService`` (sealed routing decision, SSRF/loopback guards,
  privacy binding on both prompt and history, paid-model refusal, gateway identity binding).
* Closed-set declared tools ONLY: ``read_file_excerpt``, ``replace_exact_unique``,
  ``run_named_test_suite``, ``git_status_readonly``, ``git_diff_readonly``. No general shell.
  Shell-spelling bypasses (quoting, env assignments, redirects, chaining, ``git -C``/``--git-dir``)
  are blocked, ledgered, and never executed.
* Exact-unique string replace only — NO unified-diff authoring by the model. Anchor occurring
  0 or 2+ times refuses cleanly leaving the tree untouched. Optional Python AST / required-name /
  no-new-import validation runs before write. Diffs for review come from ``git diff``.
* Read-only tool calls may execute in parallel; any mutating call serializes strictly.
* Approval gate: mutating steps require explicit human approval or a pre-approved scope declared
  at run start. Pre-approved (approve-always) scope is immutable — widening mid-run is refused.
* Stop conditions: ``done``, ``step_limit``, ``token_bound``, ``wall_clock_bound``, ``doom_loop``
  (canonical action signature catches relabelled repetitions and pauses for human review).
* Every step (including blocked, refused, paused) is recorded with ``actual_model`` (``None`` when
  absent, never filled from ``requested_model``) AND ``gateway_id`` so Kilo and OpenRouter runs
  are never misattributed.
* Verdicts: ``complete`` | ``partial`` | ``unknown`` | ``blocked``; ``absence_claimable`` is
  strictly ``False``; closed-set polarity demotes hedged claims to ``unknown``.
* Secret-shaped values are redacted before storage or display.
"""

from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import uuid

from . import agents_registry as ar
from . import edit_protocol as ep
from . import permission_evaluator as pe
from .io_guard import ComposeFailure, assert_confined_path
from .path_guards import filter_secret_diff_hunks, is_secret_file_path as _shared_is_secret_file_path
from . import model_chat as mc
from . import model_registry as mr

SCHEMA = "compose_core.executor_loop/1"
VERDICTS = frozenset({"complete", "partial", "unknown", "blocked"})
READ_ONLY_TOOLS = frozenset({"read_file_excerpt", "git_status_readonly", "git_diff_readonly"})
EDIT_TOOLS = frozenset({"replace_exact_unique", "replace_full_function", "apply_patch_envelope"})
MUTATING_TOOLS = EDIT_TOOLS | frozenset({"run_named_test_suite"})
DECLARED_TOOLS = READ_ONLY_TOOLS | MUTATING_TOOLS
APPROVAL_REQUIRED_TOOLS = MUTATING_TOOLS

# Closed-set named test suites ONLY (no arbitrary commands or arguments).
NAMED_TEST_SUITES: dict[str, tuple[str, ...]] = {
    "compose": ("tests/",),
    "model_chat": ("tests/test_model_chat.py",),
    "model_chat_ui": ("tests/test_model_chat_ui.py",),
    "model_ledger": ("tests/test_model_ledger.py",),
    "model_registry": ("tests/test_model_registry.py",),
    "executor_loop": ("tests/test_executor_loop.py",),
    "extractor": ("tests/test_tiny_specialist_extractor.py",),
}

DEFAULT_MAX_STEPS = 8
HARD_MAX_STEPS = 32
DEFAULT_MAX_TOTAL_TOKENS = 64_000
HARD_MAX_TOTAL_TOKENS = 500_000
DEFAULT_MAX_WALL_CLOCK_S = 180.0
HARD_MAX_WALL_CLOCK_S = 900.0
DEFAULT_DOOM_LOOP_THRESHOLD = 3
MAX_EXCERPT_LINES = 200
MAX_TOOL_OUTPUT_CHARS = 12_000
MAX_DIFF_CHARS = 24_000

_SHELL_BYPASS_RX = re.compile(
    r"(?:[;&|<>`\r\n]|\$\(|\$\{|['\"]|\b(?:cd|export|set|env|eval|exec|bash|sh|pwsh|powershell|cmd)\b|^[A-Za-z_][A-Za-z0-9_]*=|(?:\s|^)(?:-C|--git-dir|--work-tree|--exec|--ext-diff|--output|-c)\b)",
    re.IGNORECASE,
)

_SECRET_REDACT_RXS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\b(?:gh[pousr]_|xox[abp]-|AKIA|AIza)[A-Za-z0-9_\-]{12,}"),
    re.compile(r"([Bb]earer\s+)\S{8,}"),
    re.compile(r"(api[_-]?key[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}]{8,}", re.IGNORECASE),
    re.compile(r"(token[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}]{8,}", re.IGNORECASE),
)

_AFFIRMED_COMPLETE_RX = re.compile(
    r"^(?:complete|verified\s+complete|all\s+checks\s+passed|done\s+and\s+verified)$",
    re.IGNORECASE,
)
_HEDGED_RX = re.compile(
    r"\b(?:appears?|seems?|likely|probably|possibly|maybe|might|should\s+be|i\s+think|presumably|roughly|almost|mostly|looks?\s+like|believed?|assumed?)\b",
    re.IGNORECASE,
)

_JSON_BLOCK_RX = re.compile(r"```json\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_CODE_BLOCK_RX = re.compile(r"```[A-Za-z0-9_+\-]*\s*\n(.*?)```", re.DOTALL)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def redact_secrets(text: Any) -> str:
    """Redact key-shaped literals from any text before storing or displaying."""
    if text is None:
        return ""
    s = str(text)
    for rx in _SECRET_REDACT_RXS:
        if rx.groups:
            s = rx.sub(r"\1[REDACTED]", s)
        else:
            s = rx.sub("[REDACTED]", s)
    return s


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, list):
        return [_redact_obj(v) for v in obj]
    if isinstance(obj, dict):
        return {str(k): _redact_obj(v) for k, v in obj.items()}
    return obj


def _strict_pos_int(value: Any, name: str, *, lo: int, hi: int, default: int) -> int:
    if value is None:
        return default
    if not mr.is_strict_int(value) or value < lo or value > hi:
        raise ComposeFailure("selection", f"{name} must be an integer in [{lo}, {hi}]", operation="executor_loop")
    return value


def _strict_pos_float(value: Any, name: str, *, lo: float, hi: float, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ComposeFailure("selection", f"{name} must be a finite number", operation="executor_loop")
    f = float(value)
    if f < lo or f > hi:
        raise ComposeFailure("selection", f"{name} must be in [{lo}, {hi}]", operation="executor_loop")
    return f


def check_verdict_polarity(raw_status: Any) -> str:
    """Closed-set polarity gate: only exact affirmed completion tokens yield ``complete``."""
    if not isinstance(raw_status, str):
        return "unknown"
    cleaned = raw_status.strip()
    if not cleaned:
        return "unknown"
    if _HEDGED_RX.search(cleaned):
        return "unknown"
    if _AFFIRMED_COMPLETE_RX.fullmatch(cleaned):
        return "complete"
    low = cleaned.lower()
    if low == "blocked":
        return "blocked"
    if low == "partial":
        return "partial"
    return "unknown"


def is_secret_file_path(rel_or_abs: Path) -> bool:
    """Delegate to the single-source guard in ``path_guards`` (eliminates duplication with edit_protocol)."""
    return _shared_is_secret_file_path(rel_or_abs, block_git_dir=True)


def _confine_repo_path(workspace_root: Path, rel_path: Any) -> tuple[Path | None, str | None]:
    """Confine a relative path strictly inside ``workspace_root``; reject traversal, symlinks, secret files, and protected paths."""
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
    if is_secret_file_path(p):
        return None, "secret_file_blocked"
    if _SHELL_BYPASS_RX.search(raw):
        return None, "shell_spelling_blocked"
    root = workspace_root.resolve()
    candidate = root / p
    # Reject symlink escapes at the target or any parent between root and target.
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
    if is_secret_file_path(resolved.relative_to(root)):
        return None, "secret_file_blocked"
    try:
        assert_confined_path(resolved, operation="executor_loop")
    except ComposeFailure:
        return None, "protected_path_blocked"
    return resolved, None


def validate_python_replacement(
    new_source: str,
    old_source: str,
    *,
    required_names: list[str] | None = None,
    forbid_new_imports: bool = False,
) -> tuple[bool, str | None]:
    """Validate Python code before writing: ``ast.parse``, optional required names, optional no new imports."""
    try:
        new_tree = ast.parse(new_source)
    except SyntaxError as exc:
        return False, f"ast_syntax_error:line_{exc.lineno}"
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
    if forbid_new_imports:
        def _imports(src: str) -> set[str]:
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

        added = sorted(_imports(new_source) - _imports(old_source))
        if added:
            return False, f"new_imports_forbidden:{','.join(added[:5])}"
    return True, None


def _canonical_action_sig(tool: str, args: dict[str, Any]) -> str:
    """Canonical signature ignoring superficial relabel/note/step-id fields for doom-loop detection."""
    ignored = {"label", "note", "notes", "reason", "step_id", "attempt", "retry", "description", "thought"}
    filtered = {k: v for k, v in sorted(args.items()) if k not in ignored}
    raw = json.dumps({"tool": tool, "args": filtered}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def parse_agent_turn(content: str | None) -> dict[str, Any]:
    """Parse one bounded JSON action envelope from model output (verbatim fallback if unparseable)."""
    if not isinstance(content, str) or not content.strip():
        return {"action": "unknown", "reason": "empty_model_output"}
    m = _JSON_BLOCK_RX.search(content)
    raw_json = m.group(1) if m else None
    if raw_json is None:
        s = content.strip()
        if s.startswith("{") and s.endswith("}"):
            raw_json = s
    if raw_json is None:
        return {"action": "unknown", "reason": "no_json_action_block", "raw_text": content[:2000]}
    try:
        obj = json.loads(raw_json, parse_constant=lambda t: (_ for _ in ()).throw(ValueError(t)))
    except ValueError:
        return {"action": "unknown", "reason": "malformed_json_action"}
    if not isinstance(obj, dict):
        return {"action": "unknown", "reason": "action_not_object"}
    if "done" in obj and obj["done"] is True:
        return {
            "action": "done",
            "status": str(obj.get("status") or ""),
            "summary": str(obj.get("summary") or "")[:2000],
            "todos": obj.get("todos") if isinstance(obj.get("todos"), list) else None,
        }
    if "tool_calls" in obj and isinstance(obj["tool_calls"], list):
        return {
            "action": "tool_calls",
            "calls": obj["tool_calls"],
            "todos": obj.get("todos") if isinstance(obj.get("todos"), list) else None,
            "summary": str(obj.get("summary") or "")[:1000],
        }
    if isinstance(obj.get("tool"), str):
        return {
            "action": "tool_calls",
            "calls": [{"tool": obj["tool"], "args": obj.get("args") if isinstance(obj.get("args"), dict) else obj.get("args")}],
            "todos": obj.get("todos") if isinstance(obj.get("todos"), list) else None,
            "summary": str(obj.get("summary") or "")[:1000],
        }
    return {"action": "unknown", "reason": "unrecognized_action_shape"}


# --------------------------------------------------------------------------- Tool execution


def _run_git_readonly(workspace_root: Path, sub_args: list[str], *, timeout_s: float = 15.0) -> tuple[bool, str, str | None]:
    try:
        proc = subprocess.run(
            ["git", *sub_args],
            cwd=str(workspace_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, "", f"git_error:{type(exc).__name__}"
    out = redact_secrets(proc.stdout or "")
    if proc.returncode != 0:
        err = redact_secrets((proc.stderr or "").strip())[:500]
        return False, out[:MAX_TOOL_OUTPUT_CHARS], err or f"git_exit_{proc.returncode}"
    return True, out[:MAX_DIFF_CHARS], None


def _prepare_edit_tool(
    root: Path,
    tool: str,
    args: dict[str, Any],
    *,
    ledger_rows: list[dict[str, Any]] | None = None,
    endpoint_label: str = "",
) -> dict[str, Any]:
    if tool == "replace_exact_unique":
        paths = args.get("paths")
        if isinstance(paths, list) and len(paths) > 1:
            return ep.reject_multi_file_edit([str(p) for p in paths])
        req_names = args.get("required_names")
        if req_names is not None and (not isinstance(req_names, list) or not all(isinstance(n, str) for n in req_names)):
            return ep._refused_result(str(args.get("path") or ""), "malformed_args", "required_names must be a list of strings")
        forbid_imp = args.get("forbid_new_imports", False)
        if not mr.is_strict_bool(forbid_imp):
            return ep._refused_result(str(args.get("path") or ""), "malformed_args", "forbid_new_imports must be strict bool")
        allowed_imp = args.get("allowed_new_imports")
        if allowed_imp is not None and (not isinstance(allowed_imp, list) or not all(isinstance(n, str) for n in allowed_imp)):
            return ep._refused_result(str(args.get("path") or ""), "malformed_args", "allowed_new_imports must be a list of strings")
        allow_sr = args.get("allow_self_referential", False)
        if not mr.is_strict_bool(allow_sr):
            return ep._refused_result(str(args.get("path") or ""), "malformed_args", "allow_self_referential must be strict bool")
        return ep.prepare_exact_unique_edit(
            root,
            args.get("path"),
            args.get("old_string"),
            args.get("new_string"),
            required_names=req_names,
            forbid_new_imports=forbid_imp,
            allowed_new_imports=allowed_imp,
            allow_self_referential=allow_sr,
        )
    if tool == "replace_full_function":
        return ep.prepare_full_function_edit(
            root,
            args.get("path"),
            args.get("function_name"),
            args.get("new_function_source"),
            required_names=args.get("required_names") if isinstance(args.get("required_names"), list) else None,
            allowed_new_imports=args.get("allowed_new_imports") if isinstance(args.get("allowed_new_imports"), list) else None,
        )
    if tool == "apply_patch_envelope":
        return ep.prepare_patch_envelope_edit(
            root,
            args.get("path"),
            args.get("diff"),
            ledger_rows=ledger_rows or [],
            endpoint_label=endpoint_label,
        )
    return ep._refused_result("", "unknown_tool", f"not an edit tool: {tool}")


def _edit_result_to_tool_out(res: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": bool(res.get("ok")),
        "outcome": str(res.get("outcome") or "blocked"),
        "refusal_code": res.get("refusal_code"),
        "output": redact_secrets(res.get("detail") or res.get("refusal_code") or "")[:MAX_TOOL_OUTPUT_CHARS],
        "mutated": bool(res.get("mutated")),
        "pre_sha256": res.get("pre_sha256"),
        "post_sha256": res.get("post_sha256"),
        "diff": redact_secrets(res.get("diff") or "")[:MAX_DIFF_CHARS],
        "result_seal": res.get("result_seal"),
        "absence_claimable": False,
    }


def execute_declared_tool(
    workspace_root: Path,
    tool: Any,
    args: Any,
    *,
    pytest_runner: Callable[[Path, tuple[str, ...]], dict[str, Any]] | None = None,
    ledger_rows: list[dict[str, Any]] | None = None,
    endpoint_label: str = "",
) -> dict[str, Any]:
    """Execute one declared tool call safely. Unknown/malformed/escaped calls block cleanly."""
    if not isinstance(tool, str) or tool not in DECLARED_TOOLS:
        return {"ok": False, "outcome": "blocked", "refusal_code": "unknown_tool", "output": "", "mutated": False}
    if not isinstance(args, dict):
        return {"ok": False, "outcome": "blocked", "refusal_code": "malformed_args", "output": "", "mutated": False}

    root = workspace_root.resolve()

    if tool == "read_file_excerpt":
        target, perr = _confine_repo_path(root, args.get("path"))
        if perr or target is None:
            return {"ok": False, "outcome": "blocked", "refusal_code": perr or "invalid_path", "output": "", "mutated": False}
        if not target.is_file():
            return {"ok": False, "outcome": "failed", "refusal_code": "file_not_found", "output": "", "mutated": False}
        start_line = args.get("start_line", 1)
        end_line = args.get("end_line")
        if not mr.is_strict_int(start_line) or start_line < 1:
            return {"ok": False, "outcome": "blocked", "refusal_code": "malformed_args", "output": "", "mutated": False}
        if end_line is None:
            end_line = start_line + MAX_EXCERPT_LINES - 1
        elif not mr.is_strict_int(end_line) or end_line < start_line:
            return {"ok": False, "outcome": "blocked", "refusal_code": "malformed_args", "output": "", "mutated": False}
        end_line = min(end_line, start_line + MAX_EXCERPT_LINES - 1)
        try:
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return {"ok": False, "outcome": "failed", "refusal_code": "read_failed", "output": "", "mutated": False}
        excerpt = "\n".join(f"{i}: {line}" for i, line in enumerate(lines[start_line - 1 : end_line], start=start_line))
        return {
            "ok": True,
            "outcome": "completed",
            "refusal_code": None,
            "output": redact_secrets(excerpt)[:MAX_TOOL_OUTPUT_CHARS],
            "mutated": False,
        }

    if tool in EDIT_TOOLS:
        # All mutating edits route through the single edit_protocol module (never direct write).
        prop = _prepare_edit_tool(root, tool, args, ledger_rows=ledger_rows, endpoint_label=endpoint_label)
        if not prop.get("ok"):
            return _edit_result_to_tool_out(prop)
        applied = ep.apply_edit_proposal(root, prop)
        return _edit_result_to_tool_out(applied)

    if tool == "run_named_test_suite":
        suite = args.get("suite")
        if not isinstance(suite, str) or not suite.strip():
            return {"ok": False, "outcome": "blocked", "refusal_code": "malformed_args", "output": "", "mutated": False}
        raw_suite = suite.strip()
        if _SHELL_BYPASS_RX.search(raw_suite):
            return {"ok": False, "outcome": "blocked", "refusal_code": "shell_spelling_blocked", "output": "", "mutated": False}
        if raw_suite not in NAMED_TEST_SUITES:
            return {"ok": False, "outcome": "blocked", "refusal_code": "unknown_test_suite", "output": "", "mutated": False}
        targets = NAMED_TEST_SUITES[raw_suite]
        if pytest_runner is not None:
            res = pytest_runner(root, targets)
            ok = bool(res.get("ok"))
            return {
                "ok": ok,
                "outcome": "completed" if ok else "failed",
                "refusal_code": None if ok else str(res.get("refusal_code") or "tests_failed"),
                "output": redact_secrets(res.get("output") or "")[:MAX_TOOL_OUTPUT_CHARS],
                "mutated": False,
            }
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", *targets, "-q"],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120.0,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "outcome": "failed", "refusal_code": f"pytest_error:{type(exc).__name__}", "output": "", "mutated": False}
        out = redact_secrets((proc.stdout or "") + "\n" + (proc.stderr or ""))[:MAX_TOOL_OUTPUT_CHARS]
        ok = proc.returncode == 0
        return {
            "ok": ok,
            "outcome": "completed" if ok else "failed",
            "refusal_code": None if ok else f"pytest_exit_{proc.returncode}",
            "output": out,
            "mutated": False,
        }

    if tool == "git_status_readonly":
        if args:
            return {"ok": False, "outcome": "blocked", "refusal_code": "unexpected_args", "output": "", "mutated": False}
        ok, out, err = _run_git_readonly(root, ["status", "--short"])
        return {"ok": ok, "outcome": "completed" if ok else "failed", "refusal_code": err, "output": out, "mutated": False}

    if tool == "git_diff_readonly":
        sub = ["diff"]
        raw_path = args.get("path")
        if raw_path is not None:
            if not isinstance(raw_path, str):
                return {"ok": False, "outcome": "blocked", "refusal_code": "malformed_args", "output": "", "mutated": False}
            if _SHELL_BYPASS_RX.search(raw_path):
                return {"ok": False, "outcome": "blocked", "refusal_code": "shell_spelling_blocked", "output": "", "mutated": False}
            target, perr = _confine_repo_path(root, raw_path)
            if perr or target is None:
                return {"ok": False, "outcome": "blocked", "refusal_code": perr or "invalid_path", "output": "", "mutated": False}
            sub.extend(["--", raw_path.strip()])
        ok, out, err = _run_git_readonly(root, sub)
        return {"ok": ok, "outcome": "completed" if ok else "failed", "refusal_code": err, "output": filter_secret_diff_hunks(out), "mutated": False}

    return {"ok": False, "outcome": "blocked", "refusal_code": "unknown_tool", "output": "", "mutated": False}


# --------------------------------------------------------------------------- Run state & Manager


def compute_suite_tree_digest(workspace_root: Path, suite_name: str) -> str:
    """Compute SHA-256 over declared suite test files, conftest.py, and TRANSITIVE local ``_compose/*.py`` helpers."""
    targets = NAMED_TEST_SUITES.get(suite_name)
    if not targets:
        return ""
    h = hashlib.sha256()
    root = workspace_root.resolve()
    h.update(json.dumps(list(targets)).encode("utf-8"))
    entries: list[tuple[str, str, str]] = []
    helper_queue: list[str] = []
    seen_mods: set[str] = set()
    _imp_re = re.compile(
        r"from\s+_compose\s+import\s+([A-Za-z0-9_,\s]+)|from\s+_compose\.([A-Za-z0-9_]+)\s+import|from\s+\.([A-Za-z0-9_]+)\s+import|from\s+\.\s+import\s+([A-Za-z0-9_,\s]+)"
    )

    def _enqueue_mod(mod: str) -> None:
        m = mod.strip().split(" ")[0].strip()
        if m and m not in seen_mods:
            seen_mods.add(m)
            helper_queue.append(m)

    def _scan_py(fpath: Path, *, allow_relative: bool = False) -> None:
        try:
            txt = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        for m in _imp_re.finditer(txt):
            if m.group(2):
                _enqueue_mod(m.group(2))
            elif m.group(1):
                for tok in m.group(1).split(","):
                    _enqueue_mod(tok)
            elif allow_relative and m.group(3):
                _enqueue_mod(m.group(3))
            elif allow_relative and m.group(4):
                for tok in m.group(4).split(","):
                    _enqueue_mod(tok)

    for rel in targets:
        p = root / rel
        if p.is_symlink():
            entries.append((rel, "symlink", str(p.readlink() if hasattr(p, "readlink") else "")))
        elif p.is_file():
            entries.append((rel, "file", hashlib.sha256(p.read_bytes()).hexdigest()))
            if p.suffix.lower() == ".py":
                _scan_py(p)
            # Include sibling conftest.py if present.
            conf = p.parent / "conftest.py"
            if conf.is_file():
                entries.append((conf.relative_to(root).as_posix(), "file", hashlib.sha256(conf.read_bytes()).hexdigest()))
                _scan_py(conf)
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                crel = child.relative_to(root).as_posix()
                if child.is_symlink():
                    entries.append((crel, "symlink", str(child.readlink() if hasattr(child, "readlink") else "")))
                elif child.is_file():
                    entries.append((crel, "file", hashlib.sha256(child.read_bytes()).hexdigest()))
                    if child.suffix.lower() == ".py":
                        _scan_py(child)
        else:
            entries.append((rel, "missing", ""))
    # Root conftest.py if present.
    root_conf = root / "conftest.py"
    if root_conf.is_file():
        entries.append(("conftest.py", "file", hashlib.sha256(root_conf.read_bytes()).hexdigest()))
        _scan_py(root_conf)
    # Transitive closure over _compose/*.py helpers (cycle-safe BFS).
    while helper_queue:
        mod = helper_queue.pop(0)
        hp = root / "_compose" / f"{mod}.py"
        hrel = f"_compose/{mod}.py"
        if hp.is_symlink():
            entries.append((hrel, "symlink", str(hp.readlink() if hasattr(hp, "readlink") else "")))
        elif hp.is_file():
            entries.append((hrel, "file", hashlib.sha256(hp.read_bytes()).hexdigest()))
            _scan_py(hp, allow_relative=True)
    for row in sorted(set(entries)):
        h.update(json.dumps(row).encode("utf-8"))
    return h.hexdigest()


def _frozen_scope_rules(run: dict[str, Any]) -> list[dict[str, Any]]:
    """Express frozen pre-approval scope as declared rules (never a bypass around the evaluator)."""
    scope = run["frozen_approval_scope"]
    rules: list[dict[str, Any]] = []
    for t in scope.get("tools", []):
        if t in EDIT_TOOLS:
            for p in scope.get("paths", []):
                rules.append({"decision": "allow", "tool": t, "path_glob": p})
        else:
            rules.append({"decision": "allow", "tool": t})
    return rules


def _build_step_prompt(run: dict[str, Any]) -> str:
    todo_lines = [f"- [{t.get('status', 'pending')}] {t.get('title', '')}" for t in run["todos"]]
    recent = run["steps"][-4:]
    recent_lines = [
        f"step {s['step_n']}: tool={s.get('tool')} outcome={s.get('outcome')} code={s.get('refusal_code')} output={str(s.get('output_summary') or '')[:300]}"
        for s in recent
    ]
    return (
        f"Task: {run['task']}\n"
        f"Data class: {run['data_class']}\n"
        f"Allowed tools (JSON action envelope only; NO unified diffs, NO shell): {sorted(DECLARED_TOOLS)}\n"
        f"Named test suites: {sorted(NAMED_TEST_SUITES)}\n"
        f"Step {run['steps_completed'] + 1}/{run['bounds']['max_steps']}\n"
        f"Todo state:\n" + ("\n".join(todo_lines) if todo_lines else "- (none)") + "\n"
        "Recent steps:\n" + ("\n".join(recent_lines) if recent_lines else "- (none)") + "\n"
        "Respond with a single ```json block containing either "
        '{"tool":"...","args":{...},"todos":[...]} or {"done":true,"status":"complete","summary":"..."}.'
    )


REQUIRED_A11Y_GATES: tuple[str, ...] = (
    "tab_role_semantics",
    "labeled_controls",
    "live_regions",
    "offline_html",
    "inert_escaping",
    "may_train_disclosure",
    "secret_redaction_ui",
)


def check_a11y_gates(gates: Any) -> dict[str, Any]:
    """Fail-closed UI/UX accessibility & safety gate evaluator.

    Rejects missing, empty, null, NaN, int, and string-boolean (``"true"``/``"false"``) values.
    Every required gate must be strict Python ``True``.
    """
    if not isinstance(gates, dict) or not gates:
        return {
            "passed": False,
            "verdict": "blocked",
            "reason": "gates_missing_or_empty",
            "failed_gates": list(REQUIRED_A11Y_GATES),
            "absence_claimable": False,
        }
    failed: list[str] = []
    for name in REQUIRED_A11Y_GATES:
        val = gates.get(name)
        if type(val) is not bool or val is not True:
            failed.append(name)
    return {
        "passed": len(failed) == 0,
        "verdict": "complete" if not failed else "blocked",
        "reason": "ok" if not failed else "gates_failed",
        "failed_gates": failed,
        "absence_claimable": False,
    }


def verdict_fixture() -> dict[str, Any]:
    """Generic honest complete/partial/unknown/blocked reference fixture (field-by-field)."""
    base = {
        "schema": SCHEMA,
        "absence_claimable": False,
        "gateway_id": "kilo",
        "requested_model": "kilo-auto/free",
    }
    return {
        "schema": SCHEMA,
        "cases": {
            "complete": {
                **base,
                "verdict": "complete",
                "status": "done",
                "actual_model": "pool-member-example",
                "actual_model_source": "response",
                "stop_reason": "done",
                "steps_completed": 3,
                "mutations_applied": 1,
                "doom_loop_triggered": False,
                "refusal_code": None,
            },
            "partial": {
                **base,
                "verdict": "partial",
                "status": "stopped_limit",
                "actual_model": "pool-member-example",
                "actual_model_source": "response",
                "stop_reason": "step_limit",
                "steps_completed": 8,
                "mutations_applied": 1,
                "doom_loop_triggered": False,
                "refusal_code": "step_limit",
            },
            "unknown": {
                **base,
                "verdict": "unknown",
                "status": "paused_doom_loop",
                "actual_model": None,
                "actual_model_source": "absent",
                "stop_reason": "doom_loop",
                "steps_completed": 3,
                "mutations_applied": 0,
                "doom_loop_triggered": True,
                "refusal_code": "doom_loop_detected",
            },
            "blocked": {
                **base,
                "verdict": "blocked",
                "status": "blocked",
                "actual_model": None,
                "actual_model_source": "absent",
                "stop_reason": "refused",
                "steps_completed": 1,
                "mutations_applied": 0,
                "doom_loop_triggered": False,
                "refusal_code": "shell_spelling_blocked",
            },
        },
    }


class ExecutorManager:
    """Thread-safe bounded executor loop manager bound to one workspace and ``ModelChatService``."""

    def __init__(
        self,
        workspace_root: str | Path,
        model_chat_service: mc.ModelChatService,
        *,
        pytest_runner: Callable[[Path, tuple[str, ...]], dict[str, Any]] | None = None,
        clock: Callable[[], datetime] | None = None,
        permission_config_path: Path | None = None,
        headless: bool | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.mc_service = model_chat_service
        self.pytest_runner = pytest_runner
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.permission_config_path = permission_config_path
        self.permission_config = pe.load_permission_config(self.workspace_root, config_path=permission_config_path)
        self._headless_override = headless
        self._lock = threading.RLock()
        self._runs: dict[str, dict[str, Any]] = {}

    def _gate_context(self, run: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
        """Rules + headless flag the executor's evaluator used; handed to the model_chat gate so both agree."""
        cfg = pe.load_permission_config(self.workspace_root, config_path=self.permission_config_path)
        headless = cfg["headless"] if self._headless_override is None else self._headless_override
        if cfg["status"] == "invalid":
            return [{"decision": "deny", "tool": "model_send"}], bool(headless)
        return ar.intersect_agent_permissions(run.get("agent_record"), list(cfg["rules"]) + _frozen_scope_rules(run)), bool(headless)

    def _evaluate_and_ledger(
        self,
        run: dict[str, Any],
        *,
        tool: str,
        path: str | None = None,
        command: str | None = None,
        may_train: bool = False,
        expected_config_sha256: str | None = None,
    ) -> dict[str, Any]:
        """Single production wiring through ``permission_evaluator``; ledgers every decision."""
        cfg = pe.load_permission_config(self.workspace_root, config_path=self.permission_config_path)
        if cfg["status"] == "invalid":
            dec = pe._make_decision(
                "deny",
                f"invalid_permission_config:{cfg['errors'][0] if cfg['errors'] else 'parse_error'}",
                tool=tool,
                path=path,
                command=command,
                endpoint=run["endpoint"],
                config_sha256="",
            )
        elif expected_config_sha256 is not None and cfg["config_sha256"] != expected_config_sha256:
            # Mid-session permission config file drift voids prior approvals and re-asks.
            headless = cfg["headless"] if self._headless_override is None else self._headless_override
            dec = pe._make_decision(
                "deny" if headless else "ask",
                "config_changed_reask",
                tool=tool,
                path=path,
                command=command,
                endpoint=run["endpoint"],
                config_sha256=cfg["config_sha256"],
            )
        else:
            combined_rules = ar.intersect_agent_permissions(
                run.get("agent_record"),
                list(cfg["rules"]) + _frozen_scope_rules(run),
            )
            headless = cfg["headless"] if self._headless_override is None else self._headless_override
            dec = pe.evaluate_permission(
                tool=tool,
                path=path,
                command=command,
                endpoint=run["endpoint"],
                may_train=may_train,
                data_class=run["data_class"],
                rules=combined_rules,
                headless=headless,
                auto_mode=bool(cfg.get("auto_mode")),
                sandbox=cfg.get("sandbox"),
            )
        run.setdefault("permission_ledger", []).append(dec)
        return dec

    def start_run(self, body: Any, *, auto_run: bool = True) -> dict[str, Any]:
        """Validate declaration, freeze approval scope, and optionally execute bounded steps."""
        if not isinstance(body, dict):
            raise ComposeFailure("malformed", "Executor run body must be a JSON object", operation="executor_start")
        task = body.get("task")
        if not isinstance(task, str) or not task.strip():
            raise ComposeFailure("selection", "task must be a non-empty string", operation="executor_start")
        data_class = body.get("data_class")
        if not isinstance(data_class, str) or data_class not in mc.DATA_CLASSES:
            raise ComposeFailure("selection", f"data_class must be one of {sorted(mc.DATA_CLASSES)}", operation="executor_start")
        endpoint = body.get("endpoint")
        if not isinstance(endpoint, str) or not endpoint.strip():
            raise ComposeFailure("selection", "endpoint is required", operation="executor_start")
        model_id = body.get("model_id")
        if model_id is not None and (not isinstance(model_id, str) or not model_id.strip()):
            raise ComposeFailure("selection", "model_id must be a non-empty string when provided", operation="executor_start")
        task_class = body.get("task_class", "execute")
        if not isinstance(task_class, str) or task_class not in mc.VALID_TASK_CLASSES:
            raise ComposeFailure("selection", f"task_class must be one of {sorted(mc.VALID_TASK_CLASSES)}", operation="executor_start")
        use_history = body.get("use_history", True)
        if not mr.is_strict_bool(use_history):
            raise ComposeFailure("selection", "use_history must be a strict boolean", operation="executor_start")

        agent_name = body.get("agent", "code")
        invoke_as = body.get("invoke_as", "primary")
        if not isinstance(agent_name, str) or not agent_name.strip():
            raise ComposeFailure("selection", "agent must be a non-empty string", operation="executor_start")
        loaded_agents = ar.load_agents(self.workspace_root)
        agent_rec = loaded_agents["agents"].get(agent_name.strip())
        ok_inv, inv_err = ar.validate_agent_invocation(agent_rec, invoke_as=str(invoke_as))
        if not ok_inv or agent_rec is None:
            raise ComposeFailure("selection", f"Agent unavailable: {inv_err}", operation="executor_start")

        req_max_steps = _strict_pos_int(body.get("max_steps"), "max_steps", lo=1, hi=HARD_MAX_STEPS, default=DEFAULT_MAX_STEPS)
        max_steps = min(req_max_steps, int(agent_rec["steps"]))

        # Item 0.3: resolve agent.model at run start through roster-bound validation (never silent override).
        body_model = model_id.strip() if isinstance(model_id, str) else None
        agent_model = agent_rec.get("model")
        if agent_model is not None and body_model is not None and body_model != agent_model:
            raise ComposeFailure("selection", f"model_id {body_model!r} conflicts with agent model {agent_model!r} (agent_model_conflict)", operation="executor_start")
        resolved_model = agent_model if agent_model is not None else body_model
        ep_dict = next((e for e in self.mc_service.registry["endpoints"] if e["label"] == endpoint.strip()), None)
        if ep_dict is not None and agent_model is not None:
            disc_cur = self.mc_service.store.models.get(ep_dict["label"])
            disc_ids: set[str] | None = None
            if disc_cur is not None:
                fetched_cur = mr.parse_utc(disc_cur.get("fetched_at_utc"))
                if fetched_cur is not None and 0 <= (self.clock() - fetched_cur).total_seconds() <= self.mc_service.registry["settings"]["models_cache_max_age_s"]:
                    disc_ids = {m["id"] for m in disc_cur.get("models", []) if isinstance(m, dict) and isinstance(m.get("id"), str)}
            ok_m, m_err = ar.validate_agent_model(agent_rec, ep_dict, discovered_ids=disc_ids)
            if not ok_m:
                raise ComposeFailure("selection", f"Agent model refused: {m_err}", operation="executor_start")

        # Item 0.6: capture permission config state at RUN START (absent has its own marker digest).
        run_cfg = pe.load_permission_config(self.workspace_root, config_path=self.permission_config_path)
        max_total_tokens = _strict_pos_int(
            body.get("max_total_tokens"), "max_total_tokens", lo=1, hi=HARD_MAX_TOTAL_TOKENS, default=DEFAULT_MAX_TOTAL_TOKENS
        )
        max_tokens_per_step = _strict_pos_int(
            body.get("max_tokens_per_step"), "max_tokens_per_step", lo=1, hi=mc.MAX_TOKENS_CEILING, default=1024
        )
        max_wall_clock_s = _strict_pos_float(
            body.get("max_wall_clock_s"), "max_wall_clock_s", lo=0.5, hi=HARD_MAX_WALL_CLOCK_S, default=DEFAULT_MAX_WALL_CLOCK_S
        )
        doom_threshold = _strict_pos_int(
            body.get("doom_loop_threshold"), "doom_loop_threshold", lo=2, hi=10, default=DEFAULT_DOOM_LOOP_THRESHOLD
        )

        raw_scope = body.get("pre_approved_scope") or {}
        if not isinstance(raw_scope, dict):
            raise ComposeFailure("selection", "pre_approved_scope must be an object", operation="executor_start")
        pre_tools_raw = raw_scope.get("tools", [])
        pre_paths_raw = raw_scope.get("paths", [])
        pre_allowed_names = DECLARED_TOOLS | frozenset({"model_send"})
        if not isinstance(pre_tools_raw, list) or not all(isinstance(t, str) and t in pre_allowed_names for t in pre_tools_raw):
            raise ComposeFailure("selection", "pre_approved_scope.tools must be declared tool names", operation="executor_start")
        if not isinstance(pre_paths_raw, list) or not all(isinstance(p, str) and p.strip() for p in pre_paths_raw):
            raise ComposeFailure("selection", "pre_approved_scope.paths must be relative path strings", operation="executor_start")
        norm_paths: list[str] = []
        for p in pre_paths_raw:
            _, perr = _confine_repo_path(self.workspace_root, p)
            if perr:
                raise ComposeFailure("access", f"pre_approved_scope path rejected: {perr}", operation="executor_start")
            norm_paths.append(p.strip().replace("\\", "/"))

        todos_raw = body.get("todos", [])
        if not isinstance(todos_raw, list):
            raise ComposeFailure("selection", "todos must be a list", operation="executor_start")
        todos = [
            {"title": redact_secrets(t.get("title") if isinstance(t, dict) else str(t))[:200], "status": str(t.get("status") if isinstance(t, dict) else "pending")}
            for t in todos_raw[:32]
        ]

        run_id = f"exec-{uuid.uuid4().hex[:12]}"
        run: dict[str, Any] = {
            "schema": SCHEMA,
            "run_id": run_id,
            "created_at_utc": _utc_iso(self.clock()),
            "started_monotonic": time.monotonic(),
            "task": redact_secrets(task.strip())[:4000],
            "task_class": task_class,
            "data_class": data_class,
            "agent": agent_rec["name"],
            "agent_mode": agent_rec["mode"],
            "agent_definition_digest": agent_rec["definition_digest"],
            "agent_record": agent_rec,
            "endpoint": endpoint.strip(),
            "model_id": resolved_model,
            "use_history": use_history,
            "gateway_id": None,
            "status": "running",
            "verdict": "unknown",
            "stop_reason": None,
            "absence_claimable": False,
            "bounds": {
                "max_steps": max_steps,
                "max_total_tokens": max_total_tokens,
                "max_tokens_per_step": max_tokens_per_step,
                "max_wall_clock_s": max_wall_clock_s,
                "doom_loop_threshold": doom_threshold,
            },
            # Frozen immutable scope snapshot — cannot widen mid-run!
            "frozen_approval_scope": {
                "tools": sorted(set(pre_tools_raw)),
                "paths": sorted(set(norm_paths)),
            },
            "todos": todos,
            "steps": [],
            "steps_completed": 0,
            "total_prompt_tokens": 0,
            "total_output_tokens": 0,
            "total_tokens": 0,
            "mutations_applied": 0,
            "doom_loop_counts": {},
            "doom_loop_triggered": False,
            "pending_approval": None,
            "permission_ledger": [],
            "config_sha256": run_cfg.get("config_sha256", pe.ABSENT_CONFIG_DIGEST),
            "history_privacy": {
                "total_turns": 0, "included_turns": 0, "excluded_privacy": 0,
                "truncated": 0, "excluded_turns": 0, "truncation_reason": None, "reconciled": True,
            },
            "refusal_code": None,
            "refusal_detail": "",
            "last_summary": "",
        }
        with self._lock:
            self._runs[run_id] = run

        if auto_run:
            while True:
                out = self.step_run(run_id)
                if out["status"] != "running":
                    break
        return self.get_run(run_id)

    def attempt_widen_scope(self, run_id: str, new_scope: dict[str, Any]) -> dict[str, Any]:
        """Always refuse widening of a run's frozen pre-approved scope."""
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise ComposeFailure("selection", f"Unknown run_id {run_id!r}", operation="executor_scope")
            step = {
                "step_id": f"{run_id}-s{len(run['steps']) + 1}",
                "step_n": len(run["steps"]) + 1,
                "at_utc": _utc_iso(self.clock()),
                "tool": "approve_scope_widen",
                "args_summary": _redact_obj(new_scope),
                "requested_model": run["model_id"],
                "actual_model": None,
                "actual_model_source": "absent",
                "gateway_id": run["gateway_id"],
                "endpoint": run["endpoint"],
                "prompt_tokens": 0,
                "output_tokens": 0,
                "wall_clock_s": 0.0,
                "outcome": "refused",
                "refusal_code": "approve_scope_widening_refused",
                "output_summary": "approve-always scope is frozen at run start and cannot widen mid-run",
            }
            run["steps"].append(step)
            return {"status": "refused", "refusal_code": "approve_scope_widening_refused", "scope": dict(run["frozen_approval_scope"])}

    def step_run(self, run_id: str) -> dict[str, Any]:
        """Advance a running executor loop by at most one model turn."""
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise ComposeFailure("selection", f"Unknown run_id {run_id!r}", operation="executor_step")
            if run["status"] != "running":
                return self.get_run(run_id)
            # Strict bound checks BEFORE calling the model (never overrun by 1).
            if run["steps_completed"] >= run["bounds"]["max_steps"]:
                run["status"] = "stopped_limit"
                run["stop_reason"] = "step_limit"
                run["refusal_code"] = "step_limit"
                run["verdict"] = "partial" if run["steps_completed"] > 0 else "unknown"
                return self.get_run(run_id)
            if run["total_tokens"] >= run["bounds"]["max_total_tokens"]:
                run["status"] = "stopped_limit"
                run["stop_reason"] = "token_bound"
                run["refusal_code"] = "token_bound"
                run["verdict"] = "partial" if run["steps_completed"] > 0 else "unknown"
                return self.get_run(run_id)
            elapsed = time.monotonic() - run["started_monotonic"]
            if elapsed >= run["bounds"]["max_wall_clock_s"]:
                run["status"] = "stopped_limit"
                run["stop_reason"] = "wall_clock_bound"
                run["refusal_code"] = "wall_clock_bound"
                run["verdict"] = "partial" if run["steps_completed"] > 0 else "unknown"
                return self.get_run(run_id)
            prompt = _build_step_prompt(run)
            step_n = run["steps_completed"] + 1
            ep_dict = next((e for e in self.mc_service.registry["endpoints"] if e["label"] == run["endpoint"]), None)
            is_ext = bool(ep_dict.get("may_train")) if ep_dict else False
            # Item 0.4: evaluate model_send BEFORE any provider POST (Plan/Ask deny = zero POSTs).
            send_perm = self._evaluate_and_ledger(
                run,
                tool="model_send",
                may_train=is_ext,
                expected_config_sha256=run.get("config_sha256"),
            )
            if send_perm["decision"] == "deny":
                run["steps"].append({
                    "step_id": f"{run_id}-s{len(run['steps']) + 1}",
                    "step_n": step_n,
                    "at_utc": _utc_iso(self.clock()),
                    "requested_model": run["model_id"],
                    "actual_model": None,
                    "actual_model_source": "absent",
                    "gateway_id": run["gateway_id"],
                    "endpoint": run["endpoint"],
                    "prompt_tokens": 0,
                    "output_tokens": 0,
                    "wall_clock_s": 0.0,
                    "tool": "model_send",
                    "args_summary": {},
                    "outcome": "blocked",
                    "refusal_code": send_perm["reason_code"],
                    "output_summary": f"model_send blocked by permission evaluator: {send_perm['reason_code']}",
                })
                run["status"] = "blocked"
                run["stop_reason"] = send_perm["reason_code"]
                run["refusal_code"] = send_perm["reason_code"]
                run["verdict"] = "blocked"
                return self.get_run(run_id)
            if send_perm["decision"] == "ask" and not run.get("_approved_send_once", False):
                prompt_digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
                step_id = f"{run_id}-s{len(run['steps']) + 1}"
                run["pending_approval"] = {
                    "step_id": step_id,
                    "tool": "model_send",
                    "args": {"endpoint": run["endpoint"], "model_id": run["model_id"], "prompt_digest": prompt_digest},
                    "raw_args": {"endpoint": run["endpoint"], "model_id": run["model_id"], "prompt_digest": prompt_digest, "_prompt": prompt},
                    "pre_sha256": prompt_digest,
                    "post_sha256": prompt_digest,
                    "diff": "",
                    "permission_decision": send_perm,
                    "config_sha256": run.get("config_sha256"),
                    "agent_definition_digest": run.get("agent_definition_digest"),
                    "requested_at_utc": _utc_iso(self.clock()),
                    "base_step": {
                        "step_id": step_id,
                        "step_n": step_n,
                        "at_utc": _utc_iso(self.clock()),
                        "requested_model": run["model_id"],
                        "actual_model": None,
                        "actual_model_source": "absent",
                        "gateway_id": run["gateway_id"],
                        "endpoint": run["endpoint"],
                        "prompt_tokens": 0,
                        "output_tokens": 0,
                        "wall_clock_s": 0.0,
                    },
                }
                run["steps"].append({
                    **run["pending_approval"]["base_step"],
                    "tool": "model_send",
                    "args_summary": {"endpoint": run["endpoint"], "model_id": run["model_id"], "prompt_digest": prompt_digest[:12]},
                    "outcome": "paused_approval",
                    "refusal_code": "human_approval_required",
                    "output_summary": f"awaiting human approve/reject for model_send ({send_perm['reason_code']})",
                })
                run["status"] = "paused_approval"
                run["stop_reason"] = "human_approval_required"
                run["verdict"] = "partial" if run["mutations_applied"] > 0 else "unknown"
                return self.get_run(run_id)
            req_body = {
                "request_id": f"{run_id}-s{step_n}-{uuid.uuid4().hex[:6]}",
                "task_class": run["task_class"],
                "data_class": run["data_class"],
                "prompt": prompt,
                "endpoint": run["endpoint"],
                "model_id": run["model_id"],
                "task_id": run_id,
                "max_tokens": run["bounds"]["max_tokens_per_step"],
                "max_loops": 1,
                "max_attempts": 1,
                "use_history": run["use_history"],
            }

        t0 = time.monotonic()
        gate_rules, gate_headless = self._gate_context(run)
        approved_once = bool(run.pop("_approved_send_once", False))
        res = self.mc_service.send(
            req_body,
            gate_rules=gate_rules,
            gate_headless=gate_headless,
            gate_config_sha256=str(run.get("config_sha256") or ""),
            gate_agent_digest=str(run.get("agent_definition_digest") or ""),
            pre_approved=approved_once,
        )
        wall_s = round(time.monotonic() - t0, 3)
        chat_run = res.get("run") or {}
        reply = res.get("reply")

        with self._lock:
            run["steps_completed"] += 1
            run["gateway_id"] = chat_run.get("gateway_id") or run["gateway_id"]
            if isinstance(chat_run.get("history_privacy"), dict):
                run["history_privacy"] = dict(chat_run["history_privacy"])
            pt = chat_run.get("prompt_tokens") if mr.is_strict_int(chat_run.get("prompt_tokens")) else 0
            ot = chat_run.get("output_tokens") if mr.is_strict_int(chat_run.get("output_tokens")) else 0
            run["total_prompt_tokens"] += pt
            run["total_output_tokens"] += ot
            run["total_tokens"] = run["total_prompt_tokens"] + run["total_output_tokens"]

            base_step = {
                "step_id": f"{run_id}-s{len(run['steps']) + 1}",
                "step_n": step_n,
                "at_utc": _utc_iso(self.clock()),
                "requested_model": chat_run.get("requested_model") or run["model_id"],
                "actual_model": chat_run.get("actual_model"),
                "actual_model_source": chat_run.get("actual_model_source") or "absent",
                "gateway_id": chat_run.get("gateway_id") or run["gateway_id"],
                "endpoint": chat_run.get("called_endpoint") or chat_run.get("picked_endpoint") or run["endpoint"],
                "prompt_tokens": pt,
                "output_tokens": ot,
                "wall_clock_s": wall_s,
            }

            if chat_run.get("outcome") != "completed" or reply is None:
                code = str(chat_run.get("refusal_code") or chat_run.get("outcome") or "model_call_failed")
                run["steps"].append({
                    **base_step,
                    "tool": None,
                    "args_summary": {},
                    "outcome": str(chat_run.get("outcome") or "failed"),
                    "refusal_code": code,
                    "output_summary": redact_secrets(chat_run.get("refusal_detail") or code)[:500],
                })
                run["status"] = "blocked" if chat_run.get("outcome") == "refused" else ("rate_limited" if chat_run.get("outcome") == "rate_limited" else "failed")
                run["stop_reason"] = code
                run["refusal_code"] = code
                run["refusal_detail"] = redact_secrets(chat_run.get("refusal_detail") or "")[:500]
                run["verdict"] = "blocked" if run["status"] == "blocked" else "unknown"
                return self.get_run(run_id)

            parsed = parse_agent_turn(reply.get("content"))
            if isinstance(parsed.get("todos"), list):
                run["todos"] = [
                    {"title": redact_secrets(t.get("title") if isinstance(t, dict) else str(t))[:200], "status": str(t.get("status") if isinstance(t, dict) else "pending")}
                    for t in parsed["todos"][:32]
                ]

            if parsed["action"] == "done":
                verdict = check_verdict_polarity(parsed.get("status"))
                run["last_summary"] = redact_secrets(parsed.get("summary") or "")[:2000]
                run["steps"].append({
                    **base_step,
                    "tool": "done",
                    "args_summary": {"status": redact_secrets(parsed.get("status"))},
                    "outcome": "completed" if verdict == "complete" else verdict,
                    "refusal_code": None if verdict == "complete" else "non_affirmed_or_hedged_status",
                    "output_summary": run["last_summary"][:500],
                })
                run["status"] = "done" if verdict == "complete" else verdict
                run["stop_reason"] = "done" if verdict == "complete" else "hedged_or_unknown_status"
                run["verdict"] = verdict
                return self.get_run(run_id)

            if parsed["action"] != "tool_calls" or not parsed.get("calls"):
                run["steps"].append({
                    **base_step,
                    "tool": None,
                    "args_summary": {},
                    "outcome": "unknown",
                    "refusal_code": str(parsed.get("reason") or "invalid_agent_output"),
                    "output_summary": redact_secrets(reply.get("content") or "")[:500],
                })
                run["status"] = "unknown"
                run["stop_reason"] = str(parsed.get("reason") or "invalid_agent_output")
                run["verdict"] = "unknown"
                return self.get_run(run_id)

            calls = parsed["calls"]
            # Check if every call is strictly read-only -> evaluate ALL first, then execute ONLY allowed calls in parallel.
            all_ro = all(
                isinstance(c, dict) and isinstance(c.get("tool"), str) and c["tool"] in READ_ONLY_TOOLS
                for c in calls
            )
            if all_ro and len(calls) > 1:
                allowed_batch: list[dict[str, Any]] = []
                for c in calls:
                    tname = c["tool"]
                    targs = c.get("args") if isinstance(c.get("args"), dict) else {}
                    perm = self._evaluate_and_ledger(
                        run,
                        tool=tname,
                        path=targs.get("path") if isinstance(targs.get("path"), str) else None,
                        expected_config_sha256=run.get("config_sha256"),
                    )
                    if perm["decision"] == "deny":
                        doom = self._record_tool_step(
                            run, base_step, c,
                            {"ok": False, "outcome": "blocked", "refusal_code": perm["reason_code"], "output": perm["reason_code"], "mutated": False},
                        )
                        if doom:
                            return self.get_run(run_id)
                    elif perm["decision"] == "ask":
                        step_id = f"{run_id}-s{len(run['steps']) + 1}"
                        run["pending_approval"] = {
                            "step_id": step_id,
                            "tool": tname,
                            "args": _redact_obj(targs),
                            "raw_args": targs,
                            "pre_sha256": None,
                            "post_sha256": None,
                            "diff": "",
                            "permission_decision": perm,
                            "config_sha256": run.get("config_sha256"),
                            "agent_definition_digest": run.get("agent_definition_digest"),
                            "requested_at_utc": _utc_iso(self.clock()),
                            "base_step": dict(base_step),
                        }
                        run["steps"].append({
                            **base_step,
                            "step_id": step_id,
                            "tool": tname,
                            "args_summary": _redact_obj(targs),
                            "outcome": "paused_approval",
                            "refusal_code": "human_approval_required",
                            "output_summary": f"awaiting human approve/reject ({tname})",
                        })
                        run["status"] = "paused_approval"
                        run["stop_reason"] = "human_approval_required"
                        run["verdict"] = "partial" if run["mutations_applied"] > 0 else "unknown"
                        return self.get_run(run_id)
                    else:
                        allowed_batch.append(c)
                if allowed_batch:
                    with ThreadPoolExecutor(max_workers=min(4, len(allowed_batch))) as pool:
                        futures = [
                            (c, pool.submit(execute_declared_tool, self.workspace_root, c.get("tool"), c.get("args"), pytest_runner=self.pytest_runner))
                            for c in allowed_batch
                        ]
                        results = [(c, f.result()) for c, f in futures]
                    for c, tr in results:
                        self._record_tool_step(run, base_step, c, tr)
                return self.get_run(run_id)

            # Mutating or mixed batch: serialize strictly one by one.
            for c in calls:
                if not isinstance(c, dict):
                    self._record_tool_step(
                        run,
                        base_step,
                        {"tool": None, "args": {}},
                        {"ok": False, "outcome": "blocked", "refusal_code": "malformed_call", "output": "", "mutated": False},
                    )
                    continue
                tname = c.get("tool")
                targs = c.get("args")
                if not isinstance(tname, str) or not isinstance(targs, dict):
                    self._record_tool_step(
                        run,
                        base_step,
                        c,
                        {"ok": False, "outcome": "blocked", "refusal_code": "malformed_call", "output": "", "mutated": False},
                    )
                    continue
                # Route EVERY tool call (read-only, edit, suite) through the single permission_evaluator.
                perm = self._evaluate_and_ledger(
                    run,
                    tool=tname,
                    path=targs.get("path") if isinstance(targs.get("path"), str) else None,
                    command=targs.get("suite") if tname == "run_named_test_suite" and isinstance(targs.get("suite"), str) else None,
                    expected_config_sha256=run.get("config_sha256"),
                )
                if perm["decision"] == "deny":
                    doom = self._record_tool_step(
                        run,
                        base_step,
                        c,
                        {"ok": False, "outcome": "blocked", "refusal_code": perm["reason_code"], "output": perm["reason_code"], "mutated": False},
                    )
                    if doom:
                        return self.get_run(run_id)
                    continue
                if perm["decision"] == "ask":
                    if tname in EDIT_TOOLS:
                        # Prepare hash-bound proposal FIRST via edit_protocol (touches zero bytes on disk).
                        prop = _prepare_edit_tool(self.workspace_root, tname, targs, endpoint_label=run["endpoint"])
                        if not prop.get("ok"):
                            doom = self._record_tool_step(run, base_step, c, _edit_result_to_tool_out(prop))
                            if doom:
                                return self.get_run(run_id)
                            continue
                        step_id = f"{run_id}-s{len(run['steps']) + 1}"
                        run["pending_approval"] = {
                            "step_id": step_id,
                            "tool": tname,
                            "args": _redact_obj(targs),
                            "raw_args": targs,
                            "proposal": prop,
                            "pre_sha256": prop.get("pre_sha256"),
                            "post_sha256": prop.get("post_sha256"),
                            "diff": redact_secrets(prop.get("diff") or "")[:MAX_DIFF_CHARS],
                            "result_seal": prop.get("result_seal"),
                            "permission_decision": perm,
                            "config_sha256": run.get("config_sha256"),
                            "agent_definition_digest": run.get("agent_definition_digest"),
                            "requested_at_utc": _utc_iso(self.clock()),
                            "base_step": dict(base_step),
                        }
                    elif tname == "run_named_test_suite":
                        # Named test suite approval binds suite name + target definition digest + workspace tree digest.
                        suite_name = str(targs.get("suite") or "").strip()
                        if suite_name not in NAMED_TEST_SUITES:
                            doom = self._record_tool_step(
                                run,
                                base_step,
                                c,
                                {"ok": False, "outcome": "blocked", "refusal_code": "unknown_test_suite", "output": "", "mutated": False},
                            )
                            if doom:
                                return self.get_run(run_id)
                            continue
                        suite_digest = hashlib.sha256(json.dumps(list(NAMED_TEST_SUITES[suite_name])).encode("utf-8")).hexdigest()
                        suite_tree_digest = compute_suite_tree_digest(self.workspace_root, suite_name)
                        step_id = f"{run_id}-s{len(run['steps']) + 1}"
                        run["pending_approval"] = {
                            "step_id": step_id,
                            "tool": tname,
                            "args": _redact_obj(targs),
                            "raw_args": targs,
                            "suite_name": suite_name,
                            "suite_digest": suite_digest,
                            "suite_tree_digest": suite_tree_digest,
                            "pre_sha256": suite_tree_digest,
                            "post_sha256": suite_tree_digest,
                            "diff": "",
                            "permission_decision": perm,
                            "config_sha256": run.get("config_sha256"),
                            "agent_definition_digest": run.get("agent_definition_digest"),
                            "requested_at_utc": _utc_iso(self.clock()),
                            "base_step": dict(base_step),
                        }
                    else:
                        # Read-only tool ask pauses for human approval (never executes under ask).
                        step_id = f"{run_id}-s{len(run['steps']) + 1}"
                        run["pending_approval"] = {
                            "step_id": step_id,
                            "tool": tname,
                            "args": _redact_obj(targs),
                            "raw_args": targs,
                            "pre_sha256": None,
                            "post_sha256": None,
                            "diff": "",
                            "permission_decision": perm,
                            "config_sha256": run.get("config_sha256"),
                            "agent_definition_digest": run.get("agent_definition_digest"),
                            "requested_at_utc": _utc_iso(self.clock()),
                            "base_step": dict(base_step),
                        }
                    run["steps"].append({
                        **base_step,
                        "step_id": step_id,
                        "tool": tname,
                        "args_summary": _redact_obj(targs),
                        "outcome": "paused_approval",
                        "refusal_code": "human_approval_required",
                        "pre_sha256": run["pending_approval"].get("pre_sha256"),
                        "post_sha256": run["pending_approval"].get("post_sha256"),
                        "output_summary": f"awaiting human approve/reject ({tname})",
                    })
                    run["status"] = "paused_approval"
                    run["stop_reason"] = "human_approval_required"
                    run["verdict"] = "partial" if run["mutations_applied"] > 0 else "unknown"
                    return self.get_run(run_id)

                tr = execute_declared_tool(self.workspace_root, tname, targs, pytest_runner=self.pytest_runner)
                doom = self._record_tool_step(run, base_step, c, tr)
                if doom:
                    return self.get_run(run_id)

            # Post-step token bound check
            if run["total_tokens"] > run["bounds"]["max_total_tokens"]:
                run["status"] = "stopped_limit"
                run["stop_reason"] = "token_bound"
                run["refusal_code"] = "token_bound"
                run["verdict"] = "partial"
        return self.get_run(run_id)

    def _record_tool_step(self, run: dict[str, Any], base_step: dict[str, Any], call: dict[str, Any], tr: dict[str, Any]) -> bool:
        tname = call.get("tool")
        targs = call.get("args") if isinstance(call.get("args"), dict) else {}
        if tr.get("mutated"):
            run["mutations_applied"] += 1
        run["steps"].append({
            **base_step,
            "step_id": f"{run['run_id']}-s{len(run['steps']) + 1}",
            "tool": tname if isinstance(tname, str) else None,
            "args_summary": _redact_obj(targs),
            "outcome": str(tr.get("outcome") or "unknown"),
            "refusal_code": tr.get("refusal_code"),
            "output_summary": redact_secrets(tr.get("output") or "")[:1000],
        })
        if not tr.get("ok") and isinstance(tname, str):
            sig = _canonical_action_sig(tname, targs)
            cnt = int(run["doom_loop_counts"].get(sig, 0)) + 1
            run["doom_loop_counts"][sig] = cnt
            if cnt >= run["bounds"]["doom_loop_threshold"]:
                run["doom_loop_triggered"] = True
                run["status"] = "paused_doom_loop"
                run["stop_reason"] = "doom_loop"
                run["refusal_code"] = "doom_loop_detected"
                run["verdict"] = "unknown"
                return True
        return False

    def approve_step(
        self,
        run_id: str,
        step_id: str,
        *,
        approve: Any,
        reviewer: str = "human",
        expected_pre_sha256: str | None = None,
        expected_post_sha256: str | None = None,
    ) -> dict[str, Any]:
        """Approve or reject a paused mutating step bound to pre/post SHA-256 hashes. Strict bool required."""
        if not mr.is_strict_bool(approve):
            raise ComposeFailure("selection", "approve must be a strict boolean", operation="executor_approve")
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise ComposeFailure("selection", f"Unknown run_id {run_id!r}", operation="executor_approve")
            pend = run.get("pending_approval")
            if not pend or pend.get("step_id") != step_id:
                raise ComposeFailure("selection", "No matching pending approval step", operation="executor_approve")
            run["pending_approval"] = None
            clean_rev = redact_secrets(reviewer)[:64] if isinstance(reviewer, str) and reviewer.strip() else "human"
            if not approve:
                run["steps"].append({
                    **pend["base_step"],
                    "step_id": f"{run_id}-s{len(run['steps']) + 1}",
                    "tool": pend["tool"],
                    "args_summary": pend["args"],
                    "outcome": "rejected_by_human",
                    "refusal_code": "human_rejected",
                    "output_summary": f"rejected by {clean_rev}",
                })
                run["status"] = "stopped"
                run["stop_reason"] = "human_rejected"
                run["verdict"] = "partial" if run["mutations_applied"] > 0 else "blocked"
                return self.get_run(run_id)
            tname = pend["tool"]
            targs = pend["raw_args"]
            base_step = pend["base_step"]
            proposal = pend.get("proposal")

        # Item 0.5 & 0.6: re-verify config digest (incl. absent<->present) and agent definition digest at approve time.
        cur_cfg = pe.load_permission_config(self.workspace_root, config_path=self.permission_config_path)
        exp_cfg_sha = pend.get("config_sha256")
        if cur_cfg["status"] == "invalid":
            tr = {"ok": False, "outcome": "blocked", "refusal_code": "invalid_permission_config", "output": "permission config invalid at approve time", "mutated": False}
        elif exp_cfg_sha is not None and cur_cfg.get("config_sha256") != exp_cfg_sha:
            tr = {"ok": False, "outcome": "blocked", "refusal_code": "config_changed_reask", "output": "permission config changed after pause; approval void, re-ask required", "mutated": False}
        else:
            exp_agent_dig = pend.get("agent_definition_digest")
            cur_agents = ar.load_agents(self.workspace_root)
            cur_agent = cur_agents["agents"].get(run.get("agent", "code"))
            if exp_agent_dig is not None and (cur_agent is None or cur_agent.get("definition_digest") != exp_agent_dig):
                tr = {"ok": False, "outcome": "blocked", "refusal_code": "agent_definition_drifted", "output": "agent definition changed after pause; approval void", "mutated": False}
            elif isinstance(proposal, dict):
                applied = ep.apply_edit_proposal(
                    self.workspace_root,
                    proposal,
                    expected_pre_sha256=expected_pre_sha256 or pend.get("pre_sha256"),
                    expected_post_sha256=expected_post_sha256 or pend.get("post_sha256"),
                )
                tr = _edit_result_to_tool_out(applied)
            elif tname == "run_named_test_suite":
                suite_name = str(targs.get("suite") or "").strip()
                expected_suite = pend.get("suite_name")
                expected_digest = pend.get("suite_digest")
                expected_tree_digest = pend.get("suite_tree_digest")
                if suite_name != expected_suite or suite_name not in NAMED_TEST_SUITES:
                    tr = {"ok": False, "outcome": "blocked", "refusal_code": "suite_approval_mismatch", "output": "approval bound to a different suite", "mutated": False}
                else:
                    cur_digest = hashlib.sha256(json.dumps(list(NAMED_TEST_SUITES[suite_name])).encode("utf-8")).hexdigest()
                    cur_tree_digest = compute_suite_tree_digest(self.workspace_root, suite_name)
                    if cur_digest != expected_digest:
                        tr = {"ok": False, "outcome": "blocked", "refusal_code": "suite_definition_drifted", "output": "suite definition changed after approval", "mutated": False}
                    elif expected_tree_digest and cur_tree_digest != expected_tree_digest:
                        tr = {"ok": False, "outcome": "blocked", "refusal_code": "suite_tree_drifted_approval_void", "output": "suite input files changed after approval; re-ask required", "mutated": False}
                    else:
                        tr = execute_declared_tool(self.workspace_root, tname, targs, pytest_runner=self.pytest_runner)
            elif tname == "model_send":
                # Approve-once for model_send: verify endpoint + model_id + exact approved prompt digest!
                approved_prompt = targs.get("_prompt") if isinstance(targs.get("_prompt"), str) else ""
                cur_prompt_digest = hashlib.sha256(approved_prompt.encode("utf-8")).hexdigest()
                if (
                    targs.get("endpoint") != run["endpoint"]
                    or targs.get("model_id") != run["model_id"]
                    or targs.get("prompt_digest") != cur_prompt_digest
                ):
                    tr = {"ok": False, "outcome": "blocked", "refusal_code": "send_approval_mismatch", "output": "approval does not match current send", "mutated": False}
                else:
                    run["_approved_send_once"] = True
                    run["status"] = "running"
                    run["stop_reason"] = None
                    return self.step_run(run_id)
            else:
                tr = execute_declared_tool(self.workspace_root, tname, targs, pytest_runner=self.pytest_runner)
        with self._lock:
            self._record_tool_step(run, base_step, {"tool": tname, "args": targs}, tr)
            if run["status"] == "paused_approval":
                if tr.get("ok"):
                    run["status"] = "running"
                    run["stop_reason"] = None
                else:
                    run["status"] = "blocked"
                    run["stop_reason"] = str(tr.get("refusal_code") or "apply_refused")
                    run["refusal_code"] = tr.get("refusal_code")
                    run["verdict"] = "blocked"
        return self.get_run(run_id)

    def stop_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise ComposeFailure("selection", f"Unknown run_id {run_id!r}", operation="executor_stop")
            run["pending_approval"] = None
            run["status"] = "stopped"
            run["stop_reason"] = "human_stopped"
            if run["verdict"] == "unknown" and run["mutations_applied"] > 0:
                run["verdict"] = "partial"
            return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise ComposeFailure("selection", f"Unknown run_id {run_id!r}", operation="executor_get")
            snap = {k: v for k, v in run.items() if k not in ("started_monotonic", "doom_loop_counts", "agent_record")}
            if snap.get("pending_approval"):
                pa = dict(snap["pending_approval"])
                pa.pop("raw_args", None)
                pa.pop("base_step", None)
                pa.pop("proposal", None)
                snap["pending_approval"] = pa
        ok_diff, diff_text, _ = _run_git_readonly(self.workspace_root, ["diff"])
        snap["git_diff"] = filter_secret_diff_hunks(diff_text) if ok_diff else ""
        snap["elapsed_s"] = round(time.monotonic() - run["started_monotonic"], 3)
        return snap

    def list_runs(self) -> dict[str, Any]:
        with self._lock:
            items = [
                {
                    "run_id": r["run_id"],
                    "created_at_utc": r["created_at_utc"],
                    "task": r["task"][:120],
                    "endpoint": r["endpoint"],
                    "gateway_id": r["gateway_id"],
                    "status": r["status"],
                    "verdict": r["verdict"],
                    "steps_completed": r["steps_completed"],
                    "mutations_applied": r["mutations_applied"],
                    "total_tokens": r["total_tokens"],
                    "absence_claimable": False,
                }
                for r in self._runs.values()
            ]
        return {"schema": SCHEMA, "runs": items, "count": len(items)}
