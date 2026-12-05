"""AGENTS.md line-cap, Rule 44 skill description budget & markdown link drift auditor."""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path

_LINK_RX = re.compile(r"\[[^\]]*\]\((<[^>]+>|[^)\s]+)\)")
_FENCE_RX = re.compile(r"```.*?```", re.DOTALL)


def _extract_frontmatter_desc(text: str) -> str:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for line in lines[1:40]:
        if line.strip() == "---":
            break
        if line.lower().startswith("description:"):
            return line.split(":", 1)[1].strip().strip("\"'")
    return ""


def audit_context_budgets(
    harness_dir: str | Path,
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Audit AGENTS.md line cap, SKILL.md description budgets & relative markdown links."""
    b = budgets or Budgets()
    root = Path(harness_dir)
    if not root.is_dir():
        raise TargetFailure("selection", f"Expected directory, got {sanitize_path(root)}", operation="audit_context_budgets", path=root)

    agents_md = root / "AGENTS.md"
    agents_lines = len(bounded_read_text(agents_md, b.max_bytes).splitlines()) if agents_md.is_file() else 0
    agents_chars = len(bounded_read_text(agents_md, b.max_bytes)) if agents_md.is_file() else 0

    violations: list[dict[str, Any]] = []
    if not agents_md.is_file():
        violations.append({"rule_id": "CTX-001", "message": "Missing AGENTS.md entry file."})
    elif agents_lines > b.agents_max_lines:
        violations.append({"rule_id": "CTX-002", "message": f"AGENTS.md has {agents_lines} lines > cap {b.agents_max_lines}."})

    skill_audits: list[dict[str, Any]] = []
    skills_dir = root / ".agents" / "skills"
    if skills_dir.is_dir():
        for sk in sorted(skills_dir.iterdir()):
            sm = sk / "SKILL.md"
            if not sm.is_file():
                continue
            txt = bounded_read_text(sm, b.max_bytes)
            desc = _extract_frontmatter_desc(txt)
            skill_audits.append({"skill": sk.name, "desc_chars": len(desc), "total_chars": len(txt)})
            if len(desc) > b.skill_desc_max_chars:
                violations.append({"rule_id": "CTX-R44", "message": f"Skill `{sk.name}` description {len(desc)} chars > {b.skill_desc_max_chars}."})

    broken_links: list[dict[str, str]] = []
    for md in sorted(root.rglob("*.md")):
        if any(p in (".git", ".venv", "node_modules", "__pycache__") for p in md.parts):
            continue
        cleaned = _FENCE_RX.sub("", bounded_read_text(md, b.max_bytes))
        for m in _LINK_RX.finditer(cleaned):
            tgt = m.group(1).strip("<>").split("#")[0]
            if not tgt or tgt.startswith(("http://", "https://", "mailto:", "#")) or "{" in tgt:
                continue
            if not (md.parent / tgt).exists():
                broken_links.append({"file": sanitize_path(md, root), "target": tgt})

    facets = {
        "context_budget_audit": make_facet(
            "context_budget_audit",
            {
                "compliant": len(violations) == 0 and len(broken_links) == 0,
                "agents_lines": agents_lines,
                "agents_est_tokens": max(1, agents_chars // 4),
                "skill_count": len(skill_audits),
                "broken_link_count": len(broken_links),
                "violation_count": len(violations),
                "violations": violations,
                "broken_links": broken_links,
            },
            coverage=CoverageDeclaration.complete("prompt_budget"),
            item_count=len(skill_audits) + 1,
        )
    }
    return make_envelope(
        target_path=str(root),
        detected_kind="context_budget_audit",
        facets=facets,
        signatures=[make_signature("ctx_budget", "clean" if not (violations or broken_links) else "bloat_or_drift", {"lines": agents_lines})],
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps({"lines": agents_lines, "skills": skill_audits}, sort_keys=True)),
    )
