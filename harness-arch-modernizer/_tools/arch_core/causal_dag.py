"""AST import causal DAG mapper, cycle detector, instability & blast-radius calculator."""

from __future__ import annotations

import ast
from collections import defaultdict, deque
import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path

_IGNORE_PARTS = frozenset({".git", ".venv", "node_modules", "__pycache__", ".pytest_cache"})


def _extract_imports(source_code: str) -> list[str]:
    tree = ast.parse(source_code)
    mods: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.append(node.module)
    return mods


def _find_cycles(adj: dict[str, set[str]]) -> list[list[str]]:
    state: dict[str, int] = {}
    cycles: list[list[str]] = []

    def _dfs(node: str, stack: list[str]) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(adj.get(node, ())):
            st = state.get(nxt, 0)
            if st == 1:
                idx = stack.index(nxt)
                cycles.append(stack[idx:] + [nxt])
            elif st == 0:
                _dfs(nxt, stack)
        stack.pop()
        state[node] = 2

    for n in sorted(adj):
        if state.get(n, 0) == 0:
            _dfs(n, [])
    return cycles


def map_causal_dependency_dag(
    target_dir: str | Path,
    *,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Build an internal module import DAG, compute fan-in/fan-out, instability, blast radius & cycles."""
    b = budgets or Budgets()
    root = Path(target_dir)
    if not root.is_dir():
        raise TargetFailure("selection", f"Expected directory for causal DAG mapping: {sanitize_path(root)}", operation="map_causal_dependency_dag", path=root)

    py_files = sorted(
        p for p in root.rglob("*.py") if not any(part in _IGNORE_PARTS for part in p.parts)
    )[: b.max_files]

    mod_to_path: dict[str, Path] = {}
    for pf in py_files:
        rel = pf.relative_to(root).with_suffix("")
        parts = list(rel.parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        mod_name = ".".join(parts) if parts else root.name
        mod_to_path[mod_name] = pf

    adj: dict[str, set[str]] = {m: set() for m in mod_to_path}
    rev: dict[str, set[str]] = defaultdict(set)

    for mod, pf in mod_to_path.items():
        src = bounded_read_text(pf, b.max_bytes, operation="map_causal_dependency_dag")
        pkg_prefix = root.name + "."
        for imp in _extract_imports(src):
            stripped = imp[len(pkg_prefix):] if imp.startswith(pkg_prefix) else imp
            for cand in mod_to_path:
                if (
                    imp == cand
                    or stripped == cand
                    or imp.startswith(cand + ".")
                    or stripped.startswith(cand + ".")
                    or imp.endswith("." + cand)
                    or cand.endswith("." + imp)
                ):
                    if cand != mod:
                        adj[mod].add(cand)
                        rev[cand].add(mod)

    cycles = _find_cycles(adj)
    node_metrics: list[dict[str, Any]] = []
    for mod in sorted(adj):
        fan_out = len(adj[mod])
        fan_in = len(rev.get(mod, ()))
        instability = round(fan_out / (fan_in + fan_out), 4) if (fan_in + fan_out) > 0 else 0.0

        # Blast radius: reverse BFS of modules transitively depending on `mod`
        visited: set[str] = {mod}
        q = deque([mod])
        while q:
            cur = q.popleft()
            for dep in rev.get(cur, ()):
                if dep not in visited:
                    visited.add(dep)
                    q.append(dep)
        blast = sorted(visited - {mod})
        node_metrics.append({
            "module": mod,
            "fan_in": fan_in,
            "fan_out": fan_out,
            "instability": instability,
            "blast_radius_count": len(blast),
            "impacted_modules": blast,
            "imports": sorted(adj[mod]),
        })

    edges = [{"from": src, "to": dst} for src in sorted(adj) for dst in sorted(adj[src])]
    facets = {
        "causal_dag": make_facet(
            "causal_dag",
            {
                "module_count": len(mod_to_path),
                "edge_count": len(edges),
                "acyclic": len(cycles) == 0,
                "cycle_count": len(cycles),
                "cycles": cycles,
                "edges": edges,
                "nodes": sorted(node_metrics, key=lambda n: (-n["blast_radius_count"], n["module"])),
            },
            coverage=CoverageDeclaration.complete("causal_dag"),
            item_count=len(mod_to_path),
        )
    }
    return make_envelope(
        target_path=str(root),
        detected_kind="causal_dag",
        facets=facets,
        signatures=[make_signature("causal_dag", "acyclic" if not cycles else "cyclic", {"modules": len(mod_to_path), "edges": len(edges)})],
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps(edges, sort_keys=True)),
    )
