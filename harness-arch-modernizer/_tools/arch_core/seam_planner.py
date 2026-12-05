"""Cohesive function-cluster split planner & characterization test gate."""

from __future__ import annotations

import ast
from collections import defaultdict
import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text


def plan_monolith_decomposition(
    source_code: str,
    *,
    characterization_tests: list[str] | None = None,
    source_label: str = "<monolith>",
) -> dict[str, Any]:
    """Identify cohesive internal call clusters and propose facade-preserving module splits."""
    try:
        tree = ast.parse(source_code, filename=source_label)
    except SyntaxError as exc:
        raise TargetFailure("malformed", f"Syntax error at line {exc.lineno}: {exc.msg}", operation="plan_monolith_decomposition", path=source_label) from exc

    top_defs: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            top_defs[node.name] = node

    adj: dict[str, set[str]] = {name: set() for name in top_defs}
    for name, node in top_defs.items():
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and sub.id in top_defs and sub.id != name:
                adj[name].add(sub.id)
                adj[sub.id].add(name)

    visited: set[str] = set()
    clusters: list[dict[str, Any]] = []
    for name in sorted(top_defs):
        if name in visited:
            continue
        comp: list[str] = []
        stack = [name]
        visited.add(name)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb in sorted(adj[cur]):
                if nb not in visited:
                    visited.add(nb)
                    stack.append(nb)
        comp.sort()
        total_lines = sum(max(1, (getattr(top_defs[c], "end_lineno", top_defs[c].lineno) or top_defs[c].lineno) - top_defs[c].lineno + 1) for c in comp)
        clusters.append({
            "proposed_module": f"part_{len(clusters) + 1:02d}_{comp[0].lstrip('_')[:24]}.py",
            "symbols": comp,
            "estimated_lines": total_lines,
        })

    tests_declared = [str(t) for t in (characterization_tests or []) if str(t).strip()]
    safe_to_refactor = len(tests_declared) > 0

    facets = {
        "decomposition_plan": make_facet(
            "decomposition_plan",
            {
                "symbol_count": len(top_defs),
                "cluster_count": len(clusters),
                "clusters": clusters,
                "preserve_facade_reexports": sorted(s for s in top_defs if not s.startswith("_")),
                "characterization_tests": tests_declared,
                "safe_to_refactor": safe_to_refactor,
            },
            coverage=CoverageDeclaration.complete("split_plan"),
            item_count=len(clusters),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="decomposition_plan",
        facets=facets,
        signatures=[make_signature("split_plan", "ready" if safe_to_refactor else "blocked_no_characterization", {"clusters": len(clusters)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(clusters, sort_keys=True)),
    )


def plan_decomposition_file(
    path: str | Path,
    *,
    characterization_tests: list[str] | None = None,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    b = budgets or Budgets()
    return plan_monolith_decomposition(
        bounded_read_text(path, b.max_bytes, operation="plan_decomposition_file"),
        characterization_tests=characterization_tests,
        source_label=str(path),
    )
