"""Standalone verification gate for spawned harness documentation contracts."""

from __future__ import annotations

import pathlib
import re
import sys

REQUIRED_FILES = (
    "README.md",
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    "CONTEXT.md",
    "docs/USE_CASES.md",
    "docs/PROVENANCE.md",
    "docs/RUNBOOK.md",
    "dock.yaml",
)
SKIP_PARTS = frozenset({".git", ".harness", "__pycache__", ".venv", "node_modules"})
FENCE_RX = re.compile(r"```.*?```", re.DOTALL)
LINK_RX = re.compile(r"\[[^\]]*\]\((<[^>]+>|[^)\s]+)\)")
REQ_FIELD_STOP = ("external:", "target:", "provides:", "outputs:", "scope:", "constraints:")


def _check_card_requires(skills_dir: pathlib.Path, installed: set[str]) -> list[tuple[str, str]]:
    missing_deps: list[tuple[str, str]] = []
    for card in sorted(skills_dir.glob("*/CARD.md")):
        in_req = False
        for raw_line in card.read_text(encoding="utf-8", errors="replace").splitlines():
            clean = raw_line.strip().strip("│").strip()
            low = clean.lower()
            if low.startswith(("requires:", "require:")):
                in_req = True
                val = clean.split(":", 1)[1].strip()
            elif in_req:
                if (
                    not clean
                    or clean.startswith(("├", "─", "└", "```", "#"))
                    or any(low.startswith(p) for p in REQ_FIELD_STOP)
                    or re.match(r"^[A-Za-z][A-Za-z _-]+:", clean)
                ):
                    in_req = False
                    continue
                val = clean
            else:
                continue
            for m in re.finditer(r'"([^"]+)"|\x27([^\x27]+)\x27', val):
                dep = m.group(1) or m.group(2)
                if dep and dep not in installed:
                    missing_deps.append((card.parent.name, dep))
    return missing_deps


def main() -> int:
    root = pathlib.Path(".").resolve()
    missing = [r for r in REQUIRED_FILES if not (root / r).is_file() or not (root / r).read_text(encoding="utf-8").strip()]
    if missing:
        print(f"Missing or empty required docs: {missing}", file=sys.stderr)
        return 1

    skills_dir = root / ".agents" / "skills"
    if skills_dir.is_dir():
        skill_dirs = [d for d in sorted(skills_dir.iterdir()) if d.is_dir() and (d / "SKILL.md").is_file()]
        missing_cards = [d.name for d in skill_dirs if not (d / "CARD.md").is_file()]
        if missing_cards:
            print(f"Missing companion CARD.md files: {missing_cards}", file=sys.stderr)
            return 1
        missing_deps = _check_card_requires(skills_dir, {d.name for d in skill_dirs})
        if missing_deps:
            print(f"Unbundled CARD.md Requires dependencies: {missing_deps}", file=sys.stderr)
            return 1

    broken: list[tuple[str, str]] = []
    for md in root.rglob("*.md"):
        if any(part in SKIP_PARTS for part in md.relative_to(root).parts):
            continue
        cleaned = FENCE_RX.sub("", md.read_text(encoding="utf-8", errors="replace"))
        for m in LINK_RX.finditer(cleaned):
            target = m.group(1).strip("<>").split("#")[0]
            if not target or target.startswith(("http://", "https://", "mailto:", "#")) or "{" in target:
                continue
            if not (md.parent / target).exists():
                broken.append((md.relative_to(root).as_posix(), target))

    if broken:
        print(f"Broken relative documentation links: {broken}", file=sys.stderr)
        return 1

    print("DOCS_AUDIT_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
