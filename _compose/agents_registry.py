"""Agents as declared data (Item 1, kilo #4).

Design invariants (stdlib only, no new dependencies, no vendor code):
* Built-in agents (``code``, ``plan``, ``ask``, ``debug``) are declared in the **exact same
  data shape** as custom Markdown agents — no special-cased code paths.
* Custom agents are Markdown files (``---`` frontmatter + inert prompt body), parsed as data,
  never executed. Unknown keys, policy-flip keys, malformed frontmatter, non-strict coercions
  (``steps: "10"``, ``permission: "true"``), or duplicate names fail closed (agent unavailable,
  named reason) — never default-to-Code.
* Bounds are enforced mechanically by ``permission_evaluator`` (prompt text is data only):
  - Agent ``deny`` rules are absolute for that agent.
  - Session ``deny`` rules beat agent ``allow`` rules (deny > allow > ask).
  - ``steps`` cap binds loop execution (never model self-report).
  - ``model`` field is roster-bound on free lanes via ``model_registry.is_model_allowed_on_endpoint``.
  - ``mode`` enforces ``primary`` vs ``subagent`` vs ``all``.
* Every agent carries a canonical ``definition_digest`` (SHA-256). Mid-session drift voids
  approvals bound to that agent.
* ``absence_claimable`` is strictly ``False`` on every result and fixture.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from . import model_registry as mr
from . import permission_evaluator as pe
from .record_binding_guard import guard_favourable_verdict

SCHEMA = "compose_core.agents_registry/1"
VALID_MODES = frozenset({"primary", "subagent", "all"})
KNOWN_AGENT_KEYS = frozenset({"name", "description", "mode", "model", "permission", "steps"})
POLICY_FLIP_KEYS = frozenset({
    "bypass_permissions", "allow_all", "skip_evaluator", "disable_deny", "unlimited_steps",
    "ignore_roster", "allow_config_write", "allow_investigation_external", "default_to_code",
})
MAX_AGENT_STEPS = 32
_AGENT_NAME_RX = re.compile(r"^[a-z0-9][a-z0-9._\-]{0,47}$")

_BUILT_IN_DECLS: tuple[dict[str, Any], ...] = (
    {
        "name": "code",
        "description": "Full declared tool set under session permission rules.",
        "mode": "all",
        "model": None,
        "steps": 12,
        "permission": [],
        "prompt": "Execute bounded engineering tasks using declared tools only.",
        "source": "builtin",
    },
    {
        "name": "plan",
        "description": "Read-only planning agent; edits, suite runs, and model_send denied under default rules (local/human-only analysis).",
        "mode": "primary",
        "model": None,
        "steps": 8,
        "permission": [
            {"decision": "deny", "tool": "replace_exact_unique"},
            {"decision": "deny", "tool": "replace_full_function"},
            {"decision": "deny", "tool": "apply_patch_envelope"},
            {"decision": "deny", "tool": "run_named_test_suite"},
            {"decision": "deny", "tool": "model_send"},
            {"decision": "deny", "tool": "snapshot_revert"},
            {"decision": "allow", "tool": "read_file_excerpt"},
            {"decision": "allow", "tool": "git_status_readonly"},
            {"decision": "allow", "tool": "git_diff_readonly"},
        ],
        "prompt": "Produce a bounded plan from read-only inspection. Never edit files or run suites.",
        "source": "builtin",
    },
    {
        "name": "ask",
        "description": "Read-only Q&A agent; edits, suite runs, and model_send denied under default rules (local/human-only analysis).",
        "mode": "primary",
        "model": None,
        "steps": 4,
        "permission": [
            {"decision": "deny", "tool": "replace_exact_unique"},
            {"decision": "deny", "tool": "replace_full_function"},
            {"decision": "deny", "tool": "apply_patch_envelope"},
            {"decision": "deny", "tool": "run_named_test_suite"},
            {"decision": "deny", "tool": "model_send"},
            {"decision": "deny", "tool": "snapshot_revert"},
            {"decision": "allow", "tool": "read_file_excerpt"},
            {"decision": "allow", "tool": "git_status_readonly"},
            {"decision": "allow", "tool": "git_diff_readonly"},
        ],
        "prompt": "Answer questions from read-only excerpts. Never edit files or run suites.",
        "source": "builtin",
    },
    {
        "name": "debug",
        "description": "Read-only inspection plus named test suites; edits denied.",
        "mode": "all",
        "model": None,
        "steps": 10,
        "permission": [
            {"decision": "deny", "tool": "replace_exact_unique"},
            {"decision": "deny", "tool": "replace_full_function"},
            {"decision": "deny", "tool": "apply_patch_envelope"},
            {"decision": "allow", "tool": "read_file_excerpt"},
            {"decision": "allow", "tool": "git_status_readonly"},
            {"decision": "allow", "tool": "git_diff_readonly"},
        ],
        "prompt": "Diagnose failures using read-only inspection and approved named test suites.",
        "source": "builtin",
    },
)


def compute_agent_digest(agent: dict[str, Any]) -> str:
    body = {k: agent.get(k) for k in ("name", "description", "mode", "model", "steps", "permission", "prompt")}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _parse_frontmatter_json_or_kv(raw_fm: str) -> tuple[dict[str, Any] | None, str | None]:
    """Parse strict JSON frontmatter OR simple ``key: value`` lines (never executes code)."""
    s = raw_fm.strip()
    if not s:
        return None, "empty_frontmatter"
    if s.startswith("{"):
        try:
            obj = json.loads(s, parse_constant=lambda t: (_ for _ in ()).throw(ValueError(t)))
        except ValueError:
            return None, "malformed_json_frontmatter"
        if not isinstance(obj, dict):
            return None, "frontmatter_not_object"
        return obj, None
    out: dict[str, Any] = {}
    for line in s.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in stripped:
            return None, "malformed_frontmatter_line"
        k, v = stripped.split(":", 1)
        key = k.strip()
        val_s = v.strip()
        if key in out:
            return None, f"duplicate_frontmatter_key:{key}"
        if val_s.startswith(("[", "{", "\"")) or val_s in ("true", "false", "null"):
            try:
                out[key] = json.loads(val_s, parse_constant=lambda t: (_ for _ in ()).throw(ValueError(t)))
            except ValueError:
                return None, f"malformed_frontmatter_value:{key}"
        elif re.fullmatch(r"-?\d+", val_s):
            out[key] = int(val_s)
        else:
            out[key] = val_s
    return out, None


def validate_agent_record(raw: Any, *, source: str = "custom", prompt: str = "") -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(raw, dict):
        return None, "agent_not_object"
    flip = sorted(k for k in raw if k in POLICY_FLIP_KEYS)
    if flip:
        return None, f"policy_flip_key:{','.join(flip)}"
    unk = sorted(str(k) for k in raw if k not in KNOWN_AGENT_KEYS)
    if unk:
        return None, f"unknown_frontmatter_key:{','.join(unk)}"
    name = raw.get("name")
    if not isinstance(name, str) or not _AGENT_NAME_RX.match(name):
        return None, "invalid_agent_name"
    desc = raw.get("description")
    if not isinstance(desc, str) or not desc.strip():
        return None, "invalid_agent_description"
    mode = raw.get("mode")
    if not isinstance(mode, str) or mode not in VALID_MODES:
        return None, "invalid_agent_mode"
    model = raw.get("model")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        return None, "invalid_agent_model"
    steps = raw.get("steps")
    if type(steps) is not int or steps < 1 or steps > MAX_AGENT_STEPS:
        return None, "invalid_agent_steps"
    perm_raw = raw.get("permission", [])
    if not isinstance(perm_raw, list):
        return None, "invalid_agent_permission"
    clean_perms, perrs = pe.validate_rules(perm_raw)
    if perrs:
        return None, f"invalid_agent_permission:{perrs[0]}"

    agent: dict[str, Any] = {
        "schema": SCHEMA,
        "name": name,
        "description": desc.strip()[:300],
        "mode": mode,
        "model": model.strip() if isinstance(model, str) else None,
        "steps": steps,
        "permission": clean_perms,
        "prompt": str(prompt or "")[:4000],
        "source": source,
        "available": True,
        "absence_claimable": False,
    }
    agent["definition_digest"] = compute_agent_digest(agent)
    return agent, None


def parse_agent_markdown(md_text: str, *, source: str = "custom") -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(md_text, str) or not md_text.startswith("---"):
        return None, "missing_frontmatter"
    parts = md_text.split("---", 2)
    if len(parts) < 3:
        return None, "unclosed_frontmatter"
    fm, err = _parse_frontmatter_json_or_kv(parts[1])
    if err or fm is None:
        return None, err or "malformed_frontmatter"
    body = parts[2].strip()
    return validate_agent_record(fm, source=source, prompt=body)


def load_agents(workspace_root: Path | None = None, *, custom_files: dict[str, str] | None = None) -> dict[str, Any]:
    """Load built-in agents + optional custom Markdown agents (duplicate names fail closed)."""
    agents: dict[str, dict[str, Any]] = {}
    refused: list[dict[str, Any]] = []
    for d in _BUILT_IN_DECLS:
        prompt = str(d.get("prompt") or "")
        rec = {k: v for k, v in d.items() if k not in ("prompt", "source")}
        ag, err = validate_agent_record(rec, source="builtin", prompt=prompt)
        if err or ag is None:
            refused.append({"name": d.get("name"), "reason": err or "invalid_builtin"})
        else:
            agents[ag["name"]] = ag

    sources: dict[str, str] = {}
    if custom_files:
        sources.update(custom_files)
    elif workspace_root is not None:
        agents_dir = workspace_root / "agents"
        if agents_dir.is_dir():
            for p in sorted(agents_dir.glob("*.md")):
                if p.is_symlink():
                    refused.append({"name": p.stem, "reason": "symlink_agent_file_blocked"})
                    continue
                try:
                    sources[p.name] = p.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    refused.append({"name": p.stem, "reason": "agent_file_unreadable"})

    seen_custom: set[str] = set()
    for fname, content in sorted(sources.items()):
        ag, err = parse_agent_markdown(content, source=f"custom:{fname}")
        if err or ag is None:
            refused.append({"file": fname, "reason": err or "invalid_custom_agent"})
            continue
        name = ag["name"]
        if name in agents or name in seen_custom:
            # Duplicate agent names fail closed (never first-wins silently).
            refused.append({"file": fname, "name": name, "reason": "duplicate_agent_name"})
            agents.pop(name, None)
            continue
        seen_custom.add(name)
        agents[name] = ag

    return {"schema": SCHEMA, "agents": agents, "refused": refused, "absence_claimable": False}


def validate_agent_invocation(agent: dict[str, Any] | None, *, invoke_as: str = "primary") -> tuple[bool, str]:
    if not isinstance(agent, dict) or not agent.get("available"):
        return False, "agent_unavailable"
    mode = agent.get("mode")
    if mode == "all":
        return True, "ok"
    if mode != invoke_as:
        return False, f"agent_mode_mismatch:{mode}_cannot_run_as_{invoke_as}"
    return True, "ok"


def validate_agent_model(
    agent: dict[str, Any],
    endpoint: dict[str, Any],
    *,
    discovered_ids: set[str] | frozenset[str] | None = None,
) -> tuple[bool, str]:
    model = agent.get("model")
    if model is None:
        return True, "ok"
    return mr.is_model_allowed_on_endpoint(endpoint, model, discovered_ids=discovered_ids)


def intersect_agent_permissions(agent: dict[str, Any] | None, session_rules: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Combine agent permission set with session rules under deny-wins precedence."""
    combined: list[dict[str, Any]] = []
    if isinstance(session_rules, list):
        combined.extend(session_rules)
    if isinstance(agent, dict) and isinstance(agent.get("permission"), list):
        combined.extend(agent["permission"])
    return combined


def agents_fixture() -> dict[str, Any]:
    """Generic honest complete/partial/unknown/blocked reference fixture (field-by-field)."""
    guarded_complete, _r, _l, _red = guard_favourable_verdict(
        surface="agents_registry",
        candidate_verdict="complete",
        records={"name": "code", "mode": "all", "steps": 12},
        declared_label=None,
        unknown_verdict="unknown",
        blocked_verdict="blocked",
        require_non_empty=True,
        check_text_polarity=False,
    )
    return {
        "schema": SCHEMA,
        "cases": {
            "complete": {"schema": SCHEMA, "verdict": guarded_complete, "agent": "code", "available": True, "reason": None, "absence_claimable": False},
            "partial": {"schema": SCHEMA, "verdict": "partial", "agent": "debug", "available": True, "reason": "step_limit", "absence_claimable": False},
            "unknown": {"schema": SCHEMA, "verdict": "unknown", "agent": "custom-x", "available": False, "reason": "unknown_agent_name", "absence_claimable": False},
            "blocked": {"schema": SCHEMA, "verdict": "blocked", "agent": "plan", "available": True, "reason": "rule_deny", "absence_claimable": False},
        },
    }
