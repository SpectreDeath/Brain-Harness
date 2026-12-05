"""Pure-stdlib SKILL.md and CARD.md compliance linter for Agent Skills."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path

_NEGATIVE_RE = re.compile(r"\b(do not|don't|never|avoid|outside scope|not use for)\b", re.IGNORECASE)


def _parse_frontmatter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" in line:
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip().strip("\"'")
    return meta


def lint_skill_dir(skill_dir: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Lint SKILL.md frontmatter, negative boundaries, line/description budgets, and CARD.md ASCII pipe format."""
    b = budgets or Budgets()
    root = Path(skill_dir)
    if not root.exists() or not root.is_dir():
        raise TargetFailure("access", f"Skill directory does not exist: {sanitize_path(root)}", operation="lint_skill_dir", path=root)

    skill_md = root / "SKILL.md"
    if not skill_md.is_file():
        raise TargetFailure("malformed", f"Missing SKILL.md in {sanitize_path(root)}", operation="lint_skill_dir", path=skill_md)

    skill_text = bounded_read_text(skill_md, b.max_bytes, operation="skill_read")
    meta = _parse_frontmatter(skill_text)
    line_count = len(skill_text.splitlines())
    violations: list[dict[str, Any]] = []

    name = meta.get("name", "")
    desc = meta.get("description", "")
    if not name:
        violations.append({"rule": "frontmatter_name", "severity": "error", "detail": "Missing YAML frontmatter name"})
    if not desc:
        violations.append({"rule": "frontmatter_description", "severity": "error", "detail": "Missing YAML frontmatter description"})
    elif len(desc) > b.desc_max_chars:
        violations.append({"rule": "CTX-R44", "severity": "error", "detail": f"Description length {len(desc)} exceeds {b.desc_max_chars}"})
    if line_count > b.skill_max_lines:
        violations.append({"rule": "skill_max_lines", "severity": "error", "detail": f"SKILL.md line count {line_count} exceeds {b.skill_max_lines}"})

    has_negative_boundary = bool(_NEGATIVE_RE.search(skill_text))
    if not has_negative_boundary:
        violations.append({"rule": "negative_boundary", "severity": "error", "detail": "Missing explicit negative scope / do-not-use boundary"})

    card_path = root / "CARD.md"
    has_card = card_path.is_file()
    card_ascii = True
    card_pipe_valid = False
    if has_card:
        card_text = bounded_read_text(card_path, b.max_bytes, operation="card_read")
        card_ascii = card_text.isascii()
        if not card_ascii:
            violations.append({"rule": "card_ascii", "severity": "error", "detail": "CARD.md contains non-ASCII characters"})
        if len(card_text.encode("utf-8")) > b.card_max_bytes:
            violations.append({"rule": "card_budget", "severity": "error", "detail": "CARD.md exceeds byte cap"})
        card_pipe_valid = any("|" in ln for ln in card_text.splitlines())
        if not card_pipe_valid:
            violations.append({"rule": "card_pipes", "severity": "error", "detail": "CARD.md lacks compact pipe metadata lines"})

    compliant = len(violations) == 0
    data = {
        "skill_name": name or root.name,
        "line_count": line_count,
        "description_chars": len(desc),
        "has_negative_boundary": has_negative_boundary,
        "has_card": has_card,
        "card_ascii": card_ascii,
        "card_pipe_valid": card_pipe_valid,
        "violations": violations,
        "compliant": compliant,
    }
    sigs = [make_signature("skill_lint", name or root.name, {"compliant": compliant, "violations": len(violations)})]
    return make_envelope(
        target_path=str(root),
        detected_kind="skill_lint_report",
        facets={"skill_lint": make_facet("skill_lint", data, coverage=CoverageDeclaration.complete("skill_lint"), item_count=1)},
        signatures=sigs,
        sha256=sha256_hex(f"{root.name}:{line_count}:{len(desc)}:{compliant}"),
    )
