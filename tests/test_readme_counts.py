"""Verify README.md ecosystem scale counts match live repository state."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from harness.cli import main as cli_main
from harness.services.skill_graph.scanner import scan_skills_catalog

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _extract_int(pattern: str, text: str, label: str) -> int:
    match = re.search(pattern, text)
    assert match is not None, f"Could not find {label} pattern {pattern!r} in README.md"
    return int(match.group(1))


def _entrypoint_count(plugin_json: Path) -> int:
    data = json.loads(plugin_json.read_text(encoding="utf-8"))
    items = data.get("entrypoints") or data.get("tools") or []
    return len(items)


@pytest.mark.unit
def test_readme_ecosystem_counts_match_repo() -> None:
    readme = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")

    # Parse documented numbers from README.md
    doc_canon_plugins = _extract_int(r"\*\*(\d+)\s+Canonical Harness Plugins\*\*", readme, "canonical plugins")
    doc_ext_bundles = _extract_int(r"\+\s*(\d+)\s+external\s+Pocock\s+skill\s+bundle", readme, "external bundles")
    doc_ext_eps = _extract_int(r"external\s+Pocock\s+skill\s+bundle\s+with\s+(\d+)\s+entrypoints", readme, "external entrypoints")
    doc_total_eps = _extract_int(r"\*\*(\d+)\s+tool entrypoints\*\*", readme, "total entrypoints")
    doc_skills = _extract_int(r"\*\*(\d+)\s+Workspace Skills packages", readme, "workspace skills")
    doc_graph_nodes = _extract_int(r"\((\d+)\s+Skill Graph nodes\)", readme, "skill graph nodes")
    doc_cli_groups = _extract_int(r"\*\*(\d+)\s+Canonical CLI Command Groups\*\*", readme, "CLI command groups")
    doc_kis = _extract_int(r"\*\*(\d+)\s+Knowledge Items\*\*", readme, "knowledge items")

    # Derive live counts from repository
    plugins_dir = _REPO_ROOT / "plugins"
    canon_plugins = [p for p in plugins_dir.rglob("plugin.json") if "external" not in p.relative_to(plugins_dir).parts]
    canon_eps = sum(_entrypoint_count(p) for p in canon_plugins)

    ext_dir = plugins_dir / "external"
    ext_manifests = [p for p in ext_dir.glob("*/plugin.json") if p.is_file()]
    ext_eps = sum(_entrypoint_count(p) for p in ext_manifests)

    workspace_skills = sum(1 for p in (_REPO_ROOT / ".agents" / "skills").glob("*/SKILL.md"))
    discovered, *_ = scan_skills_catalog(str(_REPO_ROOT))
    cli_groups = sum(1 for cmd in cli_main.commands.values() if hasattr(cmd, "commands"))

    ki_root = _REPO_ROOT / ".harness" / "knowledge"
    kis = [p for p in ki_root.rglob("*.md") if p.name not in {"README.md", "INDEX.md"}]

    assert doc_canon_plugins == len(canon_plugins)
    assert doc_ext_bundles == len(ext_manifests)
    assert doc_ext_eps == ext_eps
    assert doc_total_eps == canon_eps + ext_eps
    assert doc_skills == workspace_skills
    assert doc_graph_nodes == len(discovered)
    assert doc_cli_groups == cli_groups
    assert doc_kis == len(kis)
