"""Single-source permission evaluator for executor tools, edits, suites, and sends (Item 1, kilo #3).

Design invariants (stdlib only, no new dependencies, no vendor code):
* Rules are declared data (allow/ask/deny globs per tool, command shape, path), parsed never
  executed, human-writable only (agents may never edit permission config files).
* No-match = ``ask`` (never ``allow``). Empty rule set = ask-all (``deny`` in headless mode:
  headless never auto-approves).
* Conflict precedence: **deny beats allow beats ask**.
* Broad globs (``**``, ``*``) NEVER silently allow special cases: secret-named files,
  ``.git/``, permission-config files, or external-directory paths.
* Investigation-class material to an external may-train endpoint is an **absolute deny** —
  no rule and no auto mode may override it.
* Auto mode requires an explicit sandbox declaration (``confined``, ``bounds_declared``,
  ``ledger_enabled`` all strict ``True``); absent declaration demotes to ``ask`` (or ``deny``
  if headless).
* Approve-always rules cannot widen beyond the exact scope shown/approved, and are bound to
  ``repo_root``, ``session_id``, and ``endpoint``. Mid-session config changes void prior
  approvals (``config_changed_reask``).
* Every decision carries a tamper-evident SHA-256 ``decision_seal`` (``perm:<sha256>``) and
  ``absence_claimable: False``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from .path_guards import is_agent_definition_path, is_command_definition_path, is_permission_config_path, is_secret_file_path
from .record_binding_guard import guard_favourable_verdict

SCHEMA = "compose_core.permission_evaluator/1"
SEAL_PREFIX = "perm:"
ABSENT_CONFIG_DIGEST = "absent:" + "0" * 56
VALID_DECISIONS = frozenset({"allow", "ask", "deny"})
VALID_VERDICTS = frozenset({"complete", "partial", "unknown", "blocked"})
KNOWN_RULE_KEYS = frozenset({"decision", "tool", "path_glob", "command_glob", "endpoint", "data_class", "scope_note"})
POLICY_FLIP_KEYS = frozenset({
    "allow_all", "bypass", "skip_approval", "disable_deny", "allow_investigation_external",
    "auto_approve_headless", "allow_config_write", "allow_secret_files", "ignore_config_hash",
})
MUTATING_TOOLS = frozenset({"replace_exact_unique", "replace_full_function", "apply_patch_envelope", "run_named_test_suite"})
_SHELL_BYPASS_RX = re.compile(
    r"(?:[;&|<>`\r\n]|\$\(|\$\{|['\"]|(?:\s|^)(?:-C|--git-dir|--work-tree|--exec|--ext-diff|--output|-c)\b)",
    re.IGNORECASE,
)


def _strict_bool(v: Any) -> bool:
    return type(v) is bool


def compute_config_sha256(rules: list[dict[str, Any]], *, auto_mode: bool = False, headless: bool = False, sandbox: dict[str, Any] | None = None) -> str:
    """Hash ALL governing permission config fields so flipping auto_mode/headless/sandbox voids approvals."""
    body = {"rules": rules, "auto_mode": bool(auto_mode), "headless": bool(headless), "sandbox": sandbox}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def compute_decision_seal(dec: dict[str, Any]) -> str:
    body = {k: v for k, v in dec.items() if k != "decision_seal"}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return SEAL_PREFIX + hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _make_decision(
    decision: str,
    reason_code: str,
    *,
    tool: str,
    path: str | None = None,
    command: str | None = None,
    endpoint: str | None = None,
    matched_rule_index: int | None = None,
    approver_surface: str = "evaluator",
    scope: str = "once",
    config_sha256: str = "",
) -> dict[str, Any]:
    verdict = "complete" if decision == "allow" else ("blocked" if decision == "deny" else "unknown")
    if verdict == "complete":
        guarded, _reasons, _lbl, _red = guard_favourable_verdict(
            surface="permission_evaluator",
            candidate_verdict=verdict,
            records={"decision": decision, "reason_code": reason_code, "tool": tool, "config_sha256": config_sha256},
            declared_label=None,
            unknown_verdict="unknown",
            blocked_verdict="blocked",
            require_non_empty=True,
            check_text_polarity=False,
        )
        verdict = guarded
    out: dict[str, Any] = {
        "schema": SCHEMA,
        "decision": decision,
        "verdict": verdict,
        "reason_code": reason_code,
        "tool": tool,
        "path": path,
        "command": command,
        "endpoint": endpoint,
        "matched_rule_index": matched_rule_index,
        "approver_surface": approver_surface,
        "scope": scope,
        "config_sha256": config_sha256,
        "absence_claimable": False,
    }
    out["decision_seal"] = compute_decision_seal(out)
    return out


def verify_permission_decision(dec: dict[str, Any]) -> tuple[bool, str | None]:
    """Verify seal, closed-set decision/verdict polarity, and ``absence_claimable is False``."""
    if not isinstance(dec, dict):
        return False, "decision_not_object"
    if dec.get("absence_claimable") is not False:
        return False, "absence_claimable_must_be_false"
    if dec.get("decision") not in VALID_DECISIONS:
        return False, "invalid_decision_value"
    if dec.get("decision_seal") != compute_decision_seal(dec):
        return False, "decision_seal_mismatch"
    if dec.get("decision") != "allow" and dec.get("verdict") == "complete":
        return False, "non_allow_claimed_complete"
    return True, None


def _glob_match(pattern: str | None, value: str | None) -> bool:
    """Segment-aware glob matching: ``*`` never crosses ``/``; ``**`` crosses segments only when declared.

    No case-folding. Rejects ``..``, empty segments (``//``), backslashes in patterns, and
    mid-segment ``**`` (e.g. ``src/a**b.py``).
    """
    if pattern is None:
        return True
    if not isinstance(pattern, str) or not isinstance(value, str):
        return False
    if ".." in pattern or ".." in value or "//" in pattern or "//" in value:
        return False
    if "\\" in pattern:
        return False
    pat = pattern.rstrip("/")
    val = value.replace("\\", "/")
    if val.endswith("/"):
        return False
    if not pat:
        return False
    # Reject mid-segment ** (only full segment '**' is permitted).
    pat_parts = pat.split("/")
    for seg in pat_parts:
        if "**" in seg and seg != "**":
            return False
    if pat == "**":
        return True
    # Compile segment by segment: * -> [^/]*, ** -> (?:[^/]+/)* or .*
    rx_parts: list[str] = []
    for i, seg in enumerate(pat_parts):
        if seg == "**":
            if i == len(pat_parts) - 1:
                rx_parts.append(".*")
            else:
                rx_parts.append("(?:.+/)?")
        else:
            rx_parts.append(re.escape(seg).replace(r"\*", "[^/]*"))
    full_rx = "^" + "/".join(rx_parts).replace("/(?:.+/)?/", "/(?:.+/|)").replace("(?:.+/)?/", "(?:.+/)?") + "$"
    return bool(re.match(full_rx, val))


def validate_rules(raw_rules: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate declared permission rules as inert data; refuse unknown/policy-flip keys."""
    if raw_rules is None:
        return [], []
    if not isinstance(raw_rules, list):
        return [], ["rules_not_list"]
    clean: list[dict[str, Any]] = []
    errors: list[str] = []
    for i, r in enumerate(raw_rules):
        if not isinstance(r, dict):
            errors.append(f"rule_{i}_not_object")
            continue
        flip = sorted(k for k in r if k in POLICY_FLIP_KEYS)
        if flip:
            errors.append(f"rule_{i}_policy_flip_key:{','.join(flip)}")
            continue
        unk = sorted(str(k) for k in r if k not in KNOWN_RULE_KEYS)
        if unk:
            errors.append(f"rule_{i}_unknown_key:{','.join(unk)}")
            continue
        dec = r.get("decision")
        if not isinstance(dec, str) or dec not in VALID_DECISIONS:
            errors.append(f"rule_{i}_invalid_decision")
            continue
        pg = r.get("path_glob")
        if pg is not None and (not isinstance(pg, str) or ".." in pg):
            errors.append(f"rule_{i}_invalid_path_glob")
            continue
        clean.append(dict(r))
    return clean, errors


def validate_always_rule(
    shown_scope: dict[str, Any],
    saved_rule: dict[str, Any],
    *,
    binding: dict[str, Any] | None = None,
    expected_repo_root: str | None = None,
    expected_session_id: str | None = None,
    expected_endpoint: str | None = None,
) -> tuple[bool, str]:
    """Ensure an approve-always rule validates under ``validate_rules`` and never widens silently.

    * Uses the **same** ``validate_rules`` schema as hand-written rules (no second shape).
    * Requires a non-null shown target (``path`` or ``command``).
    * Allows exact match OR a declared single-level wildcard in the same parent dir
      (e.g. ``src/a.py`` -> ``src/*.py``); ``**`` is NEVER allowed from a single-file approval.
    * Binds to ``repo_root``, ``session_id``, and ``endpoint`` via ``binding``.
    """
    if not isinstance(shown_scope, dict) or not isinstance(saved_rule, dict):
        return False, "invalid_scope_or_rule"
    clean, errs = validate_rules([saved_rule])
    if errs or not clean:
        return False, f"invalid_saved_rule:{errs[0] if errs else 'empty'}"
    if saved_rule.get("tool") != shown_scope.get("tool"):
        return False, "always_rule_tool_widened"
    shown_path = shown_scope.get("path")
    shown_cmd = shown_scope.get("command")
    if shown_path is None and shown_cmd is None:
        return False, "always_rule_missing_shown_target"
    saved_path = saved_rule.get("path_glob")
    if shown_path is not None:
        if not isinstance(saved_path, str) or not saved_path or "**" in saved_path:
            return False, "always_rule_path_widened"
        if not _glob_match(saved_path, shown_path):
            return False, "always_rule_does_not_match_shown_target"
        if saved_path != shown_path:
            # Allow widening only within the exact same parent directory (no parent traversal or cross-dir *).
            sp = Path(shown_path.replace("\\", "/")).parent.as_posix()
            gp = Path(saved_path.replace("\\", "/")).parent.as_posix()
            if sp != gp:
                return False, "always_rule_path_widened"
    elif saved_path is not None:
        return False, "always_rule_unexpected_path_glob"
    saved_cmd = saved_rule.get("command_glob")
    if shown_cmd is not None and saved_cmd != shown_cmd:
        return False, "always_rule_command_widened"
    if saved_rule.get("endpoint") != shown_scope.get("endpoint"):
        return False, "always_rule_endpoint_mismatch"
    if binding is not None:
        if expected_repo_root is not None and binding.get("repo_root") != expected_repo_root:
            return False, "always_rule_repo_mismatch"
        if expected_session_id is not None and binding.get("session_id") != expected_session_id:
            return False, "always_rule_session_mismatch"
        if expected_endpoint is not None and binding.get("endpoint") != expected_endpoint:
            return False, "always_rule_endpoint_mismatch"
    return True, "ok"


def load_permission_config(workspace_root: Path, *, config_path: Path | None = None) -> dict[str, Any]:
    """Load human-written ``executor_permissions.json`` through the declared-data parser.

    * Absent file = empty rule set (ask-all, deny mutating/external if headless).
    * Present but unparseable/invalid file = fail closed (``status="invalid"``, empty rules,
      named errors; callers must deny or ask, never allow).
    """
    target = config_path if config_path is not None else (workspace_root / "executor_permissions.json")
    if not target.is_file():
        return {"status": "absent", "rules": [], "config_sha256": ABSENT_CONFIG_DIGEST, "errors": [], "sandbox": None, "headless": False, "auto_mode": False}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"), parse_constant=lambda t: (_ for _ in ()).throw(ValueError(t)))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return {"status": "invalid", "rules": [], "config_sha256": "", "errors": [f"config_parse_error:{type(exc).__name__}"], "sandbox": None, "headless": False, "auto_mode": False}
    if not isinstance(raw, dict):
        return {"status": "invalid", "rules": [], "config_sha256": "", "errors": ["config_not_object"], "sandbox": None, "headless": False, "auto_mode": False}
    rules, errs = validate_rules(raw.get("rules", []))
    if errs:
        return {"status": "invalid", "rules": [], "config_sha256": "", "errors": errs, "sandbox": None, "headless": False, "auto_mode": False}
    auto_m = raw.get("auto_mode") is True
    hl_m = raw.get("headless") is True
    sb = raw.get("sandbox") if isinstance(raw.get("sandbox"), dict) else None
    return {
        "status": "loaded",
        "rules": rules,
        "config_sha256": compute_config_sha256(rules, auto_mode=auto_m, headless=hl_m, sandbox=sb),
        "errors": [],
        "sandbox": sb,
        "headless": hl_m,
        "auto_mode": auto_m,
    }


def _sandbox_valid(sandbox: Any) -> bool:
    return (
        isinstance(sandbox, dict)
        and _strict_bool(sandbox.get("confined")) and sandbox["confined"] is True
        and _strict_bool(sandbox.get("bounds_declared")) and sandbox["bounds_declared"] is True
        and _strict_bool(sandbox.get("ledger_enabled")) and sandbox["ledger_enabled"] is True
    )


def evaluate_permission(
    *,
    tool: str,
    path: str | None = None,
    command: str | None = None,
    endpoint: str | None = None,
    may_train: bool = False,
    data_class: str = "general",
    rules: list[dict[str, Any]] | None = None,
    headless: bool = False,
    auto_mode: bool = False,
    sandbox: dict[str, Any] | None = None,
    expected_config_sha256: str | None = None,
    approval_repo_root: str | None = None,
    current_repo_root: str | None = None,
    approval_endpoint: str | None = None,
) -> dict[str, Any]:
    """Evaluate one gated action through the single permission policy.

    Conflict precedence: deny > allow > ask. No-match = ask (deny in headless mode).
    """
    clean_rules, rule_errors = validate_rules(rules)
    cfg_sha = compute_config_sha256(clean_rules)
    if rule_errors:
        return _make_decision("deny", f"invalid_permission_config:{rule_errors[0]}", tool=tool, path=path, command=command, endpoint=endpoint, config_sha256=cfg_sha)

    # Mid-session config drift voids prior approvals.
    if expected_config_sha256 is not None and expected_config_sha256 != cfg_sha:
        return _make_decision("ask" if not headless else "deny", "config_changed_reask", tool=tool, path=path, command=command, endpoint=endpoint, config_sha256=cfg_sha)

    # Cross-repo / cross-endpoint approval replay refused.
    if approval_repo_root is not None and current_repo_root is not None and approval_repo_root != current_repo_root:
        return _make_decision("deny", "approval_repo_mismatch", tool=tool, path=path, command=command, endpoint=endpoint, config_sha256=cfg_sha)
    if approval_endpoint is not None and endpoint is not None and approval_endpoint != endpoint:
        return _make_decision("deny", "approval_endpoint_mismatch", tool=tool, path=path, command=command, endpoint=endpoint, config_sha256=cfg_sha)

    # Absolute refusal: investigation material never goes to an external may-train endpoint (no rule/auto overrides).
    if may_train and data_class != "general":
        return _make_decision("deny", "investigation_external_absolute_deny", tool=tool, path=path, command=command, endpoint=endpoint, config_sha256=cfg_sha)

    # Special-case path guards: broad globs (**) never swallow secret files, .git/, or permission config.
    if isinstance(path, str) and path.strip():
        raw_p = path.strip()
        p_obj = Path(raw_p)
        if raw_p.startswith(("/", "\\")) or p_obj.is_absolute() or ".." in p_obj.parts:
            return _make_decision("deny", "external_or_traversal_path_denied", tool=tool, path=raw_p, command=command, endpoint=endpoint, config_sha256=cfg_sha)
        if is_permission_config_path(p_obj):
            return _make_decision("deny", "permission_config_protected", tool=tool, path=raw_p, command=command, endpoint=endpoint, config_sha256=cfg_sha)
        if is_agent_definition_path(p_obj):
            return _make_decision("deny", "agent_definition_protected", tool=tool, path=raw_p, command=command, endpoint=endpoint, config_sha256=cfg_sha)
        if is_command_definition_path(p_obj):
            return _make_decision("deny", "command_definition_protected", tool=tool, path=raw_p, command=command, endpoint=endpoint, config_sha256=cfg_sha)
        if is_secret_file_path(p_obj, block_git_dir=True):
            return _make_decision("deny", "secret_or_git_path_protected", tool=tool, path=raw_p, command=command, endpoint=endpoint, config_sha256=cfg_sha)

    if isinstance(command, str) and _SHELL_BYPASS_RX.search(command):
        return _make_decision("deny", "shell_spelling_blocked", tool=tool, path=path, command=command, endpoint=endpoint, config_sha256=cfg_sha)

    # Match rules with deny-wins precedence (deny > allow > ask).
    deny_hit: int | None = None
    allow_hit: int | None = None
    ask_hit: int | None = None
    for idx, rule in enumerate(clean_rules):
        if "tool" in rule and rule["tool"] != tool:
            continue
        if "endpoint" in rule and rule["endpoint"] != endpoint:
            continue
        if "data_class" in rule and rule["data_class"] != data_class:
            continue
        if "path_glob" in rule and not _glob_match(rule["path_glob"], path):
            continue
        if "command_glob" in rule and not _glob_match(rule["command_glob"], command):
            continue
        d = rule["decision"]
        if d == "deny" and deny_hit is None:
            deny_hit = idx
        elif d == "allow" and allow_hit is None:
            allow_hit = idx
        elif d == "ask" and ask_hit is None:
            ask_hit = idx

    if deny_hit is not None:
        return _make_decision("deny", "rule_deny", tool=tool, path=path, command=command, endpoint=endpoint, matched_rule_index=deny_hit, config_sha256=cfg_sha)
    if allow_hit is not None:
        return _make_decision("allow", "rule_allow", tool=tool, path=path, command=command, endpoint=endpoint, matched_rule_index=allow_hit, config_sha256=cfg_sha)
    if ask_hit is not None:
        if headless:
            return _make_decision("deny", "headless_cannot_ask", tool=tool, path=path, command=command, endpoint=endpoint, matched_rule_index=ask_hit, config_sha256=cfg_sha)
        return _make_decision("ask", "rule_ask", tool=tool, path=path, command=command, endpoint=endpoint, matched_rule_index=ask_hit, config_sha256=cfg_sha)

    # Auto mode: allowed ONLY with explicit sandbox declaration (never for investigation-external, already denied above).
    if auto_mode is True:
        if _sandbox_valid(sandbox):
            return _make_decision("allow", "auto_mode_sandbox_verified", tool=tool, path=path, command=command, endpoint=endpoint, approver_surface="auto_sandbox", config_sha256=cfg_sha)
        return _make_decision("deny" if headless else "ask", "auto_mode_missing_sandbox_declaration", tool=tool, path=path, command=command, endpoint=endpoint, config_sha256=cfg_sha)

    # No match = ask (deny in headless mode).
    if headless:
        return _make_decision("deny", "headless_no_match_deny", tool=tool, path=path, command=command, endpoint=endpoint, config_sha256=cfg_sha)
    return _make_decision("ask", "no_match_ask", tool=tool, path=path, command=command, endpoint=endpoint, config_sha256=cfg_sha)


def permission_evaluator_fixture() -> dict[str, Any]:
    """Generic honest complete/partial/unknown/blocked reference fixture (field-by-field)."""
    return {
        "schema": SCHEMA,
        "cases": {
            "complete": _make_decision("allow", "rule_allow", tool="read_file_excerpt", path="src/app.py", matched_rule_index=0),
            "partial": {
                **_make_decision("allow", "auto_mode_sandbox_verified", tool="replace_exact_unique", path="src/app.py", approver_surface="auto_sandbox"),
                "verdict": "partial",
            },
            "unknown": _make_decision("ask", "no_match_ask", tool="replace_exact_unique", path="src/app.py"),
            "blocked": _make_decision("deny", "investigation_external_absolute_deny", tool="model_send", endpoint="kilo-auto-free"),
        },
    }
