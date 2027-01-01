"""Derived routing and send-surface inventories (AST call-site audit, both directions).

Stdlib only. Never counts an unused import as a live caller, never maps routes by
substring matching, and never declares ``all_model_sends_gated: true`` from import
shape alone.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

TRACKED_SURFACES: tuple[str, ...] = (
    "context_compaction",
    "subagent_worktree",
    "session_protocol",
)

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

_RAW_TRANSPORT_MODULES: frozenset[str] = frozenset({"http.client", "urllib.request", "urllib", "socket", "requests", "httpx"})


def _iter_compose_py(workspace_root: Path) -> list[Path]:
    compose_dir = workspace_root / "_compose"
    if not compose_dir.is_dir():
        return []
    return sorted(p for p in compose_dir.glob("*.py") if p.is_file() and not p.name.startswith("__"))


def _parse_module(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None


def _build_alias_maps(tree: ast.Module) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """Return ``(module_aliases, symbol_aliases)`` mapping local alias -> target compose module."""
    mod_aliases: dict[str, str] = {}
    sym_aliases: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level == 1 and not node.module:
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    local = alias.asname or alias.name
                    mod_aliases[local] = alias.name
                continue
            mod = ""
            if node.level == 1 and node.module:
                mod = node.module.split(".")[0]
            elif node.module and node.module.startswith("_compose."):
                mod = node.module.split(".")[1]
            if mod:
                for alias in node.names:
                    local = alias.asname or alias.name
                    if alias.name == "*":
                        continue
                    sym_aliases[local] = (mod, alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("_compose."):
                    target_mod = alias.name.split(".")[1]
                    local = alias.asname or target_mod
                    mod_aliases[local] = target_mod
    return mod_aliases, sym_aliases


def _called_compose_targets(node: ast.AST, mod_aliases: dict[str, str], sym_aliases: dict[str, tuple[str, str]]) -> set[tuple[str, str]]:
    """Return set of ``(module_name, symbol_name)`` actually invoked via ``ast.Call`` inside ``node``."""
    called: set[tuple[str, str]] = set()
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Call):
            continue
        fn = sub.func
        if isinstance(fn, ast.Name) and fn.id in sym_aliases:
            called.add(sym_aliases[fn.id])
        elif isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
            if fn.value.id in mod_aliases:
                called.add((mod_aliases[fn.value.id], fn.attr))
            elif fn.value.id in sym_aliases:
                called.add((sym_aliases[fn.value.id][0], f"{sym_aliases[fn.value.id][1]}.{fn.attr}"))
    return called


def _extract_dashboard_routes(
    dashboard_path: Path,
    mod_aliases: dict[str, str],
    sym_aliases: dict[str, tuple[str, str]],
) -> dict[str, list[dict[str, Any]]]:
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
                        targets = sorted({m for m, _s in _called_compose_targets(v_node, mod_aliases, sym_aliases)})
                        out[method].append(
                            {
                                "route": route,
                                "method": method,
                                "fixture_only": is_fixture,
                                "called_modules": targets,
                                "handler_src": ast.unparse(v_node) if hasattr(ast, "unparse") else "",
                            }
                        )
    return out


def build_routing_inventory(workspace_root: str | Path) -> dict[str, Any]:
    """Generate bidirectional routing/caller inventory from actual ``ast.Call`` sites."""
    root = Path(workspace_root).resolve()
    files = _iter_compose_py(root)
    call_callers_of: dict[str, list[str]] = {m: [] for m in AUDITED_MODULES}
    import_only_of: dict[str, list[str]] = {m: [] for m in AUDITED_MODULES}
    dash_mod_aliases: dict[str, str] = {}
    dash_sym_aliases: dict[str, tuple[str, str]] = {}

    for f in files:
        tree = _parse_module(f)
        if tree is None:
            continue
        stem = f.stem
        mod_a, sym_a = _build_alias_maps(tree)
        if stem == "dashboard":
            dash_mod_aliases, dash_sym_aliases = mod_a, sym_a
        imported = set(mod_a.values()) | {m for m, _s in sym_a.values()}
        called = {m for m, _s in _called_compose_targets(tree, mod_a, sym_a)}
        for dep in imported:
            if dep in call_callers_of and dep != stem:
                if dep in called:
                    call_callers_of[dep].append(stem)
                else:
                    import_only_of[dep].append(stem)

    routes = _extract_dashboard_routes(root / "_compose" / "dashboard.py", dash_mod_aliases, dash_sym_aliases)
    all_routes = routes["GET"] + routes["POST"]
    fixture_routes = [r["route"] for r in all_routes if r["fixture_only"]]

    surface_status: dict[str, dict[str, Any]] = {}
    for surf in TRACKED_SURFACES:
        callers = sorted(set(call_callers_of.get(surf, [])))
        live_callers = [c for c in callers if c != "dashboard"]
        # Exact call-site route mapping (never substring match on route path).
        surface_routes = sorted(r["route"] for r in all_routes if surf in r.get("called_modules", []))
        is_live = bool(live_callers)
        surface_status[surf] = {
            "status": "live_wired" if is_live else "de_scoped_fixture_only",
            "live_callers": live_callers,
            "all_call_site_callers": callers,
            "import_only_refs": sorted(set(import_only_of.get(surf, []))),
            "routes": surface_routes,
            "fixture_only": not is_live,
        }

    return {
        "schema": "compose_core.routing_inventory/2",
        "derivation": "ast_call_site_with_alias_resolution",
        "routes": routes,
        "fixture_routes": sorted(fixture_routes),
        "callers_of": {k: sorted(set(v)) for k, v in sorted(call_callers_of.items())},
        "import_only_of": {k: sorted(set(v)) for k, v in sorted(import_only_of.items())},
        "surfaces": surface_status,
        "absence_claimable": False,
    }


def _extract_http_method_from_call(call: ast.Call) -> str | None:
    """Inspect ``HttpRequest(...)`` / ``http_request(...)`` call kwargs for HTTP method literal."""
    for kw in call.keywords:
        if kw.arg == "method" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
            return kw.value.value.upper()
    return None


def build_send_surface_inventory(workspace_root: str | Path) -> dict[str, Any]:
    """Generate bidirectional inventory of every transport / HTTP call site in ``_compose/*.py``."""
    root = Path(workspace_root).resolve()
    files = _iter_compose_py(root)
    raw_transport_users: dict[str, list[str]] = {}
    gated_post_callers: list[str] = []
    ungated_http_callers: list[str] = []
    ungated_post_callers: list[str] = []
    gate_defined_in: list[str] = []

    process_egress_users: dict[str, list[str]] = {}
    dynamic_import_unknown: list[str] = []
    _OS_EGRESS_FUNCS = frozenset({
        "system", "popen", "execv", "execl", "execlp", "execvp", "execve", "execle", "execvpe",
        "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe",
        "posix_spawn", "posix_spawnp",
    })
    _RAW_TOPLEVEL = frozenset({"requests", "httpx", "socket"})
    for f in files:
        tree = _parse_module(f)
        if tree is None:
            continue
        stem = f.stem
        mod_a, sym_a = _build_alias_maps(tree)

        raw_hits: set[str] = set()
        proc_hits: set[str] = set()
        os_aliases: set[str] = set()
        pty_aliases: set[str] = set()
        importlib_aliases: set[str] = set()
        from_import_module: set[str] = set()
        from_os_egress: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    top = a.name.split(".")[0]
                    if a.name in _RAW_TRANSPORT_MODULES or top in _RAW_TOPLEVEL:
                        raw_hits.add(a.name)
                    elif a.name == "subprocess" or top == "subprocess":
                        proc_hits.add("subprocess")
                    elif a.name == "os" or top == "os":
                        os_aliases.add(a.asname or "os")
                    elif a.name == "pty" or top == "pty":
                        pty_aliases.add(a.asname or "pty")
                    elif a.name == "importlib" or top == "importlib":
                        importlib_aliases.add(a.asname or "importlib")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if node.module in _RAW_TRANSPORT_MODULES or node.module.startswith(("urllib.request", "http.client")) or top in _RAW_TOPLEVEL:
                    raw_hits.add(node.module)
                elif node.module == "subprocess" or top == "subprocess":
                    proc_hits.add("subprocess")
                elif node.module == "os":
                    for a in node.names:
                        if a.name in _OS_EGRESS_FUNCS:
                            local = a.asname or a.name
                            from_os_egress[local] = f"os.{a.name}"
                            proc_hits.add(f"os.{a.name}")
                elif node.module == "pty":
                    for a in node.names:
                        if a.name == "spawn":
                            proc_hits.add("pty.spawn")
                elif node.module == "importlib":
                    for a in node.names:
                        if a.name == "import_module":
                            from_import_module.add(a.asname or a.name)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
                if fn.value.id in os_aliases and fn.attr in _OS_EGRESS_FUNCS:
                    proc_hits.add(f"os.{fn.attr}")
                elif fn.value.id in pty_aliases and fn.attr == "spawn":
                    proc_hits.add("pty.spawn")
                elif fn.value.id in importlib_aliases and fn.attr == "import_module" and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        t = arg0.value.split(".")[0]
                        if t == "subprocess":
                            proc_hits.add("importlib:subprocess")
                        elif t in _RAW_TOPLEVEL or arg0.value in _RAW_TRANSPORT_MODULES:
                            raw_hits.add(f"importlib:{arg0.value}")
                    else:
                        dynamic_import_unknown.append(stem)
            elif isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Call):
                # Chained dynamic import call, e.g. __import__("os").system("...")
                inner = fn.value
                if (
                    isinstance(inner.func, ast.Name)
                    and inner.func.id in ("__import__", *from_import_module)
                    and inner.args
                    and isinstance(inner.args[0], ast.Constant)
                    and inner.args[0].value == "os"
                    and fn.attr in _OS_EGRESS_FUNCS
                ):
                    proc_hits.add(f"dynamic_os.{fn.attr}")
            elif isinstance(fn, ast.Name):
                if fn.id in from_os_egress:
                    proc_hits.add(from_os_egress[fn.id])
                elif fn.id in from_import_module and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        t = arg0.value.split(".")[0]
                        if t == "subprocess":
                            proc_hits.add("importlib:subprocess")
                        elif t in _RAW_TOPLEVEL or arg0.value in _RAW_TRANSPORT_MODULES:
                            raw_hits.add(f"importlib:{arg0.value}")
                    else:
                        dynamic_import_unknown.append(stem)
                elif fn.id == "getattr" and len(node.args) >= 2 and isinstance(node.args[0], ast.Name):
                    target_name = node.args[0].id
                    attr_node = node.args[1]
                    if target_name in os_aliases:
                        if isinstance(attr_node, ast.Constant) and isinstance(attr_node.value, str):
                            if attr_node.value in _OS_EGRESS_FUNCS:
                                proc_hits.add(f"getattr:os.{attr_node.value}")
                        else:
                            dynamic_import_unknown.append(stem)
                    elif target_name in pty_aliases:
                        if isinstance(attr_node, ast.Constant) and attr_node.value == "spawn":
                            proc_hits.add("getattr:pty.spawn")
                        elif not isinstance(attr_node, ast.Constant):
                            dynamic_import_unknown.append(stem)
                elif fn.id == "__import__" and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        t = arg0.value.split(".")[0]
                        if t == "subprocess":
                            proc_hits.add("__import__:subprocess")
                        elif t in _RAW_TOPLEVEL or arg0.value in _RAW_TRANSPORT_MODULES:
                            raw_hits.add(f"__import__:{arg0.value}")
                    else:
                        dynamic_import_unknown.append(stem)
        if raw_hits and stem != "model_http":
            raw_transport_users[stem] = sorted(raw_hits)
        if proc_hits:
            process_egress_users[stem] = sorted(proc_hits)

        if any(isinstance(n, ast.FunctionDef) and n.name == "_gate_send" for n in ast.walk(tree)):
            gate_defined_in.append(stem)

        # Check actual calls to model_http.http_request (including aliased imports) and HttpRequest(method=...).
        http_calls = [
            (m, s)
            for m, s in _called_compose_targets(tree, mod_a, sym_a)
            if m == "model_http" and s in ("http_request", "HttpRequest")
        ]
        # Also detect direct self._transport / transport(...) invocations.
        uses_transport_callable = False
        has_post_literal = False
        calls_gate_send = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and node.func.attr == "_gate_send":
                    calls_gate_send = True
                if isinstance(node.func, ast.Attribute) and node.func.attr == "transport":
                    uses_transport_callable = True
                if _extract_http_method_from_call(node) == "POST":
                    has_post_literal = True

        if http_calls or uses_transport_callable:
            if has_post_literal or uses_transport_callable:
                if calls_gate_send:
                    gated_post_callers.append(stem)
                else:
                    ungated_post_callers.append(stem)
            else:
                ungated_http_callers.append(stem)

    raw_bypasses = sorted(raw_transport_users.keys())
    proc_callers = sorted(process_egress_users.keys())
    all_post_gated = (not raw_bypasses) and (not ungated_post_callers) and (gate_defined_in == ["model_chat"])
    all_http_gated = all_post_gated and (not ungated_http_callers)
    all_egress_gated = all_http_gated and (not proc_callers) and (not dynamic_import_unknown)
    ungated_http_scope = {
        caller: ("get_discovery_only" if caller == "model_registry" else "unknown_method")
        for caller in sorted(set(ungated_http_callers))
    }
    return {
        "schema": "compose_core.send_surface_inventory/7",
        "derivation": "ast_call_site_and_method_audit",
        "scan_scope": "_compose/*.py_only",
        "unscanned_scope": ["harness-*", "scripts", "external_processes"],
        "raw_transport_users": dict(sorted(raw_transport_users.items())),
        "raw_transport_bypasses": raw_bypasses,
        "process_egress_users": dict(sorted(process_egress_users.items())),
        "process_egress_callers": proc_callers,
        "dynamic_import_unknown": sorted(set(dynamic_import_unknown)),
        "gated_post_callers": sorted(set(gated_post_callers)),
        "ungated_post_callers": sorted(set(ungated_post_callers)),
        "ungated_http_callers": sorted(set(ungated_http_callers)),
        "ungated_http_scope": ungated_http_scope,
        "gate_defined_in": sorted(set(gate_defined_in)),
        "all_model_post_sends_gated": all_post_gated,
        "all_http_callers_gated": all_http_gated,
        "all_egress_mechanisms_gated": all_egress_gated,
        "claim_scope": (
            "compose_only_model_post_sends_excludes_get_discovery_and_subprocess"
            if (all_post_gated and not all_egress_gated)
            else "compose_only_all_http_and_egress"
        ),
        "absence_claimable": False,
    }
