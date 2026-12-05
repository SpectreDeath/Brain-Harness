"""IoC ServiceKey DAG topological verifier & AST-to-manifest mirror auditor."""

from __future__ import annotations

import ast
from collections import defaultdict, deque
import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json, bounded_read_text


def audit_ioc_seam_dag(
    plugins: list[dict[str, Any]],
    *,
    source_label: str = "<ioc_dag>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Audit plugin ServiceKey provides/requires topology for cycles, duplicates, and dangling deps."""
    b = budgets or Budgets()
    if not isinstance(plugins, list):
        raise TargetFailure("malformed", "Plugin registry must be a list", operation="audit_ioc_seam_dag", path=source_label)

    items = plugins[: b.max_plugins]
    provider_map: dict[str, str] = {}
    duplicate_provides: list[dict[str, str]] = []
    plugin_names: set[str] = set()

    for p in items:
        pname = str(p.get("name") or "").strip()
        if not pname:
            continue
        plugin_names.add(pname)
        for svc in p.get("provides") or []:
            s_key = str(svc).strip()
            if s_key in provider_map:
                duplicate_provides.append({"service": s_key, "first": provider_map[s_key], "second": pname})
            else:
                provider_map[s_key] = pname

    adj: dict[str, set[str]] = defaultdict(set)
    indegree: dict[str, int] = {n: 0 for n in plugin_names}
    dangling: list[dict[str, str]] = []

    for p in items:
        pname = str(p.get("name") or "").strip()
        if not pname:
            continue
        for req in p.get("requires") or []:
            r_key = str(req).strip()
            prov = provider_map.get(r_key)
            if prov is None:
                dangling.append({"plugin": pname, "requires": r_key})
            elif prov != pname and pname not in adj[prov]:
                adj[prov].add(pname)
                indegree[pname] += 1

    # Kahn topological sort
    q = deque(sorted(n for n, deg in indegree.items() if deg == 0))
    topo_order: list[str] = []
    while q:
        cur = q.popleft()
        topo_order.append(cur)
        for nxt in sorted(adj.get(cur, ())):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                q.append(nxt)

    cyclic_nodes = sorted(n for n in plugin_names if n not in set(topo_order))
    valid = len(cyclic_nodes) == 0 and len(dangling) == 0 and len(duplicate_provides) == 0

    facets = {
        "ioc_seam_dag": make_facet(
            "ioc_seam_dag",
            {
                "valid": valid,
                "plugin_count": len(plugin_names),
                "service_count": len(provider_map),
                "topo_order": topo_order,
                "cyclic_nodes": cyclic_nodes,
                "dangling_requirements": dangling,
                "duplicate_provides": duplicate_provides,
            },
            coverage=CoverageDeclaration.complete("seam_dag"),
            item_count=len(plugin_names),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="ioc_seam_dag",
        facets=facets,
        signatures=[make_signature("ioc_dag", "acyclic" if not cyclic_nodes else "cyclic", {"plugins": len(plugin_names)})],
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps(items, sort_keys=True)),
    )


def audit_ast_manifest_mirror(
    source_code: str,
    declared_entrypoints: list[str],
    *,
    source_label: str = "<mirror>",
) -> dict[str, Any]:
    """Compare AST-defined top-level functions/methods against manifest-declared entrypoints."""
    try:
        tree = ast.parse(source_code, filename=source_label)
    except SyntaxError as exc:
        raise TargetFailure("malformed", f"Syntax error at line {exc.lineno}: {exc.msg}", operation="audit_ast_manifest_mirror", path=source_label) from exc

    defined_funcs = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_")
    }
    declared_set = {str(e).strip() for e in declared_entrypoints if str(e).strip()}
    missing_in_code = sorted(declared_set - defined_funcs)
    undocumented_public = sorted(defined_funcs - declared_set)

    facets = {
        "ast_mirror": make_facet(
            "ast_mirror",
            {
                "in_sync": len(missing_in_code) == 0,
                "declared_count": len(declared_set),
                "defined_public_count": len(defined_funcs),
                "missing_in_code": missing_in_code,
                "undocumented_public": undocumented_public,
            },
            coverage=CoverageDeclaration.complete("mirror"),
            item_count=len(declared_set) + len(defined_funcs),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="ast_mirror",
        facets=facets,
        signatures=[make_signature("ast_mirror", "in_sync" if not missing_in_code else "drifted", {"missing": len(missing_in_code)})],
        source_mode="static_analysis",
        sha256=sha256_hex(source_code),
    )


def audit_ioc_dag_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    data = bounded_read_json(path, b.max_bytes, operation="audit_ioc_dag_file")
    plugins = data.get("plugins") if isinstance(data, dict) else data
    return audit_ioc_seam_dag(plugins, source_label=str(path), budgets=b)


def audit_mirror_files(py_path: str | Path, manifest_path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    code = bounded_read_text(py_path, b.max_bytes, operation="audit_mirror_files")
    manifest = bounded_read_json(manifest_path, b.max_bytes, operation="audit_mirror_files")
    entrypoints = manifest.get("entrypoints") or []
    return audit_ast_manifest_mirror(code, entrypoints, source_label=str(py_path))
