"""AST monolith, nesting-depth & module-depth hotspot scanner (Rule 11 enforcement)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path

_IGNORE_PARTS = frozenset({".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache"})


def _max_nesting_depth(node: ast.AST, depth: int = 0) -> int:
    best = depth
    for child in ast.iter_child_nodes(node):
        nxt = depth + 1 if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)) else depth
        best = max(best, _max_nesting_depth(child, nxt))
    return best


def analyze_python_module_metrics(source_code: str, *, line_threshold: int = 200, source_label: str = "<module>") -> dict[str, Any]:
    """Compute LOC, max nesting depth, function lengths, and module depth ratio."""
    try:
        tree = ast.parse(source_code, filename=source_label)
    except SyntaxError as exc:
        raise TargetFailure("malformed", f"Syntax error at line {exc.lineno}: {exc.msg}", operation="analyze_python_module_metrics", path=source_label) from exc

    lines = len(source_code.splitlines())
    funcs: list[dict[str, Any]] = []
    public_count = 0
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            flen = max(1, end - node.lineno + 1)
            nest = _max_nesting_depth(node)
            if not node.name.startswith("_"):
                public_count += 1
            funcs.append({"name": node.name, "line": node.lineno, "length": flen, "max_nesting": nest})

    max_func_len = max((f["length"] for f in funcs), default=0)
    max_nest = max((f["max_nesting"] for f in funcs), default=0)
    is_monolith = lines > line_threshold
    shallow_warning = public_count > 5 and lines < public_count * 12

    return {
        "path": sanitize_path(source_label),
        "lines": lines,
        "exceeds_line_threshold": is_monolith,
        "excess_lines": max(0, lines - line_threshold),
        "function_count": len(funcs),
        "public_function_count": public_count,
        "max_function_lines": max_func_len,
        "max_nesting_depth": max_nest,
        "shallow_module_risk": shallow_warning,
        "functions": sorted(funcs, key=lambda x: (-x["length"], x["name"])),
    }


def scan_monolith_hotspots(
    target_path: str | Path,
    *,
    line_threshold: int = 200,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Scan a Python file or directory tree for Rule 11 monolith & nesting hotspots."""
    b = budgets or Budgets()
    root = Path(target_path)
    if not root.exists():
        raise TargetFailure("access", f"Path does not exist: {sanitize_path(root)}", operation="scan_monolith_hotspots", path=root)

    py_files = [root] if root.is_file() else sorted(
        p for p in root.rglob("*.py") if not any(part in _IGNORE_PARTS for part in p.parts)
    )
    omitted = max(0, len(py_files) - b.max_files)
    py_files = py_files[: b.max_files]

    modules: list[dict[str, Any]] = []
    hotspots: list[dict[str, Any]] = []
    for pf in py_files:
        src = bounded_read_text(pf, b.max_bytes, operation="scan_monolith_hotspots")
        metrics = analyze_python_module_metrics(src, line_threshold=line_threshold, source_label=str(pf))
        modules.append({k: v for k, v in metrics.items() if k != "functions"})
        if metrics["exceeds_line_threshold"] or metrics["max_nesting_depth"] >= 4 or metrics["shallow_module_risk"]:
            hotspots.append({k: v for k, v in metrics.items() if k != "functions"})

    hotspots.sort(key=lambda m: (-m["lines"], m["path"]))
    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="hotspots") if omitted else CoverageDeclaration.complete("hotspots")
    facets = {
        "monolith_hotspots": make_facet(
            "monolith_hotspots",
            {
                "line_threshold": line_threshold,
                "scanned_files": len(modules),
                "hotspot_count": len(hotspots),
                "hotspots": hotspots,
                "modules": modules,
            },
            coverage=cov,
            item_count=len(modules),
        )
    }
    return make_envelope(
        target_path=str(root),
        detected_kind="monolith_scan",
        facets=facets,
        signatures=[make_signature("rule11_scan", "clean" if not hotspots else "hotspots_found", {"hotspots": len(hotspots)})],
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps(modules, sort_keys=True)),
    )
