"""Derived routing and send-surface inventories (AST-generated from code, both directions).

Stdlib only. Never hand-maintained lists that can drift from code.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

# Surfaces explicitly evaluated in Kilo completion fold-2 Item 0.
TRACKED_SURFACES: tuple[str, ...] = (
    "context_compaction",
    "subagent_worktree",
    "session_protocol",
)

# All kilo companion modules audited for production callers.
AUDITED_MODULES: tuple[str, ...] = (
    "edit_protocol",
    "permission_evaluator",
    "agents_registry",
    "turn_snapshot",
    "context_compaction",
    "subagent_worktree",
    "session_protocol",
    "executor_loop",
    "model_chat",
    "model_registry",
    "model_http",
)


def _iter_compose_py(workspace_root: Path) -> list[Path]:
    compose_dir = workspace_root / "_compose"
    return sorted(p for p in compose_dir.glob("*.py") if p.is_file() and not p.name.startswith("__"))


def _parse_module(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None


def _imported_compose_modules(tree: ast.Module) -> set[str]:
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level == 1 and node.module:
                mods.add(node.module.split(".")[0])
            elif node.module and node.module.startswith("_compose."):
                mods.add(node.module.split(".")[1])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("_compose."):
                    mods.add(alias.name.split(".")[1])
    return mods


def _extract_dashboard_routes(dashboard_path: Path) -> dict[str, list[dict[str, Any]]]:
    tree = _parse_module(dashboard_path)
    out: dict[str, list[dict[str, Any]]] = {"GET": [], "POST": []}
    if tree is None:
        return out
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef) or node.name != "DashboardRequestHandler":
            continue
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and isinstance(stmt.value, ast.Dict):
                if stmt.target.id == "_GET_ROUTES":
                    method = "GET"
                elif stmt.target.id == "_POST_ROUTES":
                    method = "POST"
                else:
                    continue
                for k_node, v_node in zip(stmt.value.keys, stmt.value.values, strict=False):
                    if isinstance(k_node, ast.Constant) and isinstance(k_node.value, str):
                        route = k_node.value
                        is_fixture = route.endswith("-fixture") or route.endswith("/fixture")
                        out[method].append(
                            {
                                "route": route,
                                "method": method,
                                "fixture_only": is_fixture,
                                "handler_src": ast.unparse(v_node) if hasattr(ast, "unparse") else "",
                            }
                        )
    return out


def build_routing_inventory(workspace_root: str | Path) -> dict[str, Any]:
    """Generate bidirectional routing/caller inventory from ``_compose/*.py`` ASTs."""
    root = Path(workspace_root).resolve()
    files = _iter_compose_py(root)
    imports_by_module: dict[str, set[str]] = {}
    for f in files:
        tree = _parse_module(f)
        if tree is None:
            continue
        imports_by_module[f.stem] = _imported_compose_modules(tree)

    # Reverse map: module -> list of callers
    callers_of: dict[str, list[str]] = {m: [] for m in AUDITED_MODULES}
    for caller, deps in sorted(imports_by_module.items()):
        for dep in deps:
            if dep in callers_of and dep != caller:
                callers_of[dep].append(caller)

    routes = _extract_dashboard_routes(root / "_compose" / "dashboard.py")
    fixture_routes = [r["route"] for r in routes["GET"] + routes["POST"] if r["fixture_only"]]

    surface_status: dict[str, dict[str, Any]] = {}
    for surf in TRACKED_SURFACES:
        callers = sorted(callers_of.get(surf, []))
        live_callers = [c for c in callers if c != "dashboard"]
        surface_routes = [r["route"] for r in routes["GET"] + routes["POST"] if surf.split("_")[0] in r["route"]]
        is_live = bool(live_callers)
        surface_status[surf] = {
            "status": "live_wired" if is_live else "de_scoped_fixture_only",
            "live_callers": live_callers,
            "all_callers": callers,
            "routes": surface_routes,
            "fixture_only": not is_live,
        }

    return {
        "schema": "compose_core.routing_inventory/1",
        "routes": routes,
        "fixture_routes": sorted(fixture_routes),
        "callers_of": {k: sorted(v) for k, v in sorted(callers_of.items())},
        "surfaces": surface_status,
        "absence_claimable": False,
    }


def build_send_surface_inventory(workspace_root: str | Path) -> dict[str, Any]:
    """Generate bidirectional inventory of every module that can issue HTTP/model POST calls."""
    root = Path(workspace_root).resolve()
    files = _iter_compose_py(root)
    http_client_users: list[str] = []
    model_http_callers: list[str] = []
    mc_send_callers: list[str] = []
    gate_defined_in: list[str] = []

    for f in files:
        tree = _parse_module(f)
        if tree is None:
            continue
        stem = f.stem
        deps = _imported_compose_modules(tree)
        if "model_http" in deps:
            model_http_callers.append(stem)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(a.name in ("http.client", "urllib.request") for a in node.names):
                if stem not in http_client_users:
                    http_client_users.append(stem)
            if isinstance(node, ast.ImportFrom) and node.module in ("http.client", "urllib.request"):
                if stem not in http_client_users:
                    http_client_users.append(stem)
            if isinstance(node, ast.FunctionDef) and node.name == "_gate_send":
                if stem not in gate_defined_in:
                    gate_defined_in.append(stem)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "send":
                if isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "mc_service":
                    if stem not in mc_send_callers:
                        mc_send_callers.append(stem)
                elif isinstance(node.func.value, ast.Call) and ast.unparse(node.func.value).endswith("_require_mc()"):
                    if stem not in mc_send_callers:
                        mc_send_callers.append(stem)

    # Check whether every HTTP transport caller goes through model_http (no raw bypass).
    raw_http_bypasses = sorted(m for m in http_client_users if m != "model_http")
    return {
        "schema": "compose_core.send_surface_inventory/1",
        "http_client_users": sorted(http_client_users),
        "raw_http_bypasses": raw_http_bypasses,
        "model_http_callers": sorted(model_http_callers),
        "mc_send_callers": sorted(mc_send_callers),
        "gate_defined_in": sorted(gate_defined_in),
        "all_model_sends_gated": (not raw_http_bypasses) and (gate_defined_in == ["model_chat"]),
        "absence_claimable": False,
    }
