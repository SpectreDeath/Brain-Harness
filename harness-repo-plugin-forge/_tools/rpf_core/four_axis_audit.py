"""4-axis repository architectural audit (structure, dependencies, docs/tests, security hygiene)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, sanitize_path

PRUNED_PARTS = frozenset({"test_ingested_plugins", "external", "node_modules"})
SILENT_SKIP_PARTS = frozenset({"__pycache__", ".pytest_cache", ".git"})


def run_four_axis_audit(repo_dir: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Score an external repository snapshot across 4 architectural axes with bridge pruning."""
    b = budgets or Budgets()
    root = Path(repo_dir)
    if not root.exists() or not root.is_dir():
        raise TargetFailure("access", f"Repository directory not found: {sanitize_path(root)}", operation="run_four_axis_audit", path=root)

    all_files = sorted(p for p in root.rglob("*") if p.is_file())
    kept: list[Path] = []
    pruned: list[str] = []
    for p in all_files:
        rel_parts = set(p.relative_to(root).parts[:-1])
        if rel_parts & SILENT_SKIP_PARTS:
            continue
        if rel_parts & PRUNED_PARTS:
            pruned.append(p.relative_to(root).as_posix())
        else:
            kept.append(p)

    omitted = max(0, len(kept) - b.max_files)
    scanned = kept[: b.max_files]
    rels = [p.relative_to(root).as_posix() for p in scanned]

    has_pkg_manifest = any(r.endswith(("pyproject.toml", "package.json", "plugin.json", "setup.py")) for r in rels)
    has_src_module = any(r.endswith((".py", ".ts", ".js", ".go", ".rs")) for r in rels)
    has_docs = any(r.lower().startswith("docs/") or r.lower().endswith("readme.md") for r in rels)
    has_tests = any(r.lower().startswith("tests/") or "test_" in r.lower() for r in rels)
    has_secrets = any(r.lower().endswith((".env", ".pem", ".key")) for r in rels)

    axes = {
        "structure": 1.0 if has_src_module else 0.0,
        "dependencies": 1.0 if has_pkg_manifest else 0.5,
        "docs_tests": round((0.5 if has_docs else 0.0) + (0.5 if has_tests else 0.0), 2),
        "security_hygiene": 0.0 if has_secrets else 1.0,
    }
    composite = round(sum(axes.values()) / len(axes), 4)

    data = {
        "repo_name": root.name,
        "scanned_files": len(scanned),
        "pruned_count": len(pruned),
        "pruned_samples": pruned[:10],
        "axes": axes,
        "composite_score": composite,
        "bridge_ready": composite >= 0.75 and axes["security_hygiene"] == 1.0,
    }
    cov = CoverageDeclaration(scope="four_axis_audit", status="partial" if omitted else "complete", truncated=bool(omitted), omitted_count=omitted)
    sigs = [make_signature("four_axis_audit", root.name, {"composite": composite, "pruned": len(pruned)})]
    return make_envelope(
        target_path=str(root),
        detected_kind="four_axis_repo_audit",
        facets={"four_axis_audit": make_facet("four_axis_audit", data, coverage=cov, item_count=len(scanned))},
        signatures=sigs,
        sha256=sha256_hex(f"{root.name}:{len(scanned)}:{composite}"),
    )
