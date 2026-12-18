"""5-part harness structural diagnostics & 4-gate behavioral pipeline audit."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import sys
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure, sanitize_path

_DOCK_SECRET_PATTERNS = (
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(
        r"(?im)^\s*(?:api[_-]?key|secret|password|token)\s*:\s*['\"]?(?!\$\{|\$\(|<|changeme|placeholder)[A-Za-z0-9_./+=-]{8,}['\"]?\s*$"
    ),
)
_ALLOWED_CORE_NON_STDLIB = frozenset({"_compose"})


def _dock_is_credential_free(dock_path: Path) -> bool:
    if not dock_path.is_file():
        return False
    text = dock_path.read_text(encoding="utf-8", errors="replace")
    return not any(rx.search(text) for rx in _DOCK_SECRET_PATTERNS)


def _core_is_pure_stdlib(tools_dir: Path) -> bool:
    if not tools_dir.is_dir():
        return False
    core_dirs = sorted(d for d in tools_dir.iterdir() if d.is_dir() and d.name.endswith("_core"))
    if not core_dirs:
        return False
    core_pkg_names = {d.name for d in core_dirs}
    stdlib = sys.stdlib_module_names
    for core_dir in core_dirs:
        for py_file in sorted(core_dir.rglob("*.py")):
            try:
                tree = ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            except SyntaxError:
                return False
            guarded: set[int] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Try) and node.handlers:
                    for stmt in node.body:
                        for sub in ast.walk(stmt):
                            if isinstance(sub, (ast.Import, ast.ImportFrom)):
                                guarded.add(id(sub))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    if id(node) in guarded:
                        continue
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        if top == "harness" or (top not in stdlib and top not in core_pkg_names and top not in _ALLOWED_CORE_NON_STDLIB):
                            return False
                elif isinstance(node, ast.ImportFrom):
                    if node.level > 0:
                        continue
                    mod = node.module or ""
                    top = mod.split(".", 1)[0]
                    if top == "harness":
                        return False
                    if id(node) in guarded:
                        continue
                    if top and top not in stdlib and top not in core_pkg_names and top not in _ALLOWED_CORE_NON_STDLIB:
                        return False
    return True


def diagnose_harness_directory(harness_dir: str | Path) -> dict[str, Any]:
    """Audit a materialized harness directory against the 5-part architecture and 4 behavioral gates."""
    root = Path(harness_dir)
    if not root.is_dir():
        raise TargetFailure("selection", f"Expected harness directory, got {sanitize_path(root)}", operation="diagnose_harness_directory", path=root)

    p1_instruction = (root / "AGENTS.md").is_file() and (root / "CONTEXT.md").is_file() and (root / "README.md").is_file()
    p2_seams = (root / "_tools").is_dir() and (root / ".agents" / "skills").is_dir()
    p3_gates = (root / "tests").is_dir() and any((root / "tests").glob("test_*.py"))
    p4_provenance = (root / "docs" / "PROVENANCE.md").is_file() and (root / ".harness").is_dir()
    p5_boundary = (root / "dock.yaml").is_file()

    parts = {
        "P1_instruction_contract": p1_instruction,
        "P2_tool_seams": p2_seams,
        "P3_verification_gates": p3_gates,
        "P4_memory_provenance": p4_provenance,
        "P5_boundary_isolation": p5_boundary,
    }
    has_fixtures = (root / "fixtures").is_dir()

    gates = {
        "G1_credential_free_dock": _dock_is_credential_free(root / "dock.yaml"),
        "G2_deterministic_fixtures": has_fixtures,
        "G3_drift_telemetry": (root / ".harness" / "spawn_tree_digest.json").is_file(),
        "G4_pure_stdlib_core": _core_is_pure_stdlib(root / "_tools"),
    }
    score = round((sum(parts.values()) + sum(gates.values())) / (len(parts) + len(gates)), 4)

    facets = {
        "harness_diagnostics": make_facet(
            "harness_diagnostics",
            {
                "harness_name": root.name,
                "five_parts": parts,
                "four_gates": gates,
                "maturity_score": score,
                "all_5_parts_present": all(parts.values()),
                "all_4_gates_present": all(gates.values()),
            },
            coverage=CoverageDeclaration.complete("diagnostics"),
            item_count=len(parts) + len(gates),
        )
    }
    return make_envelope(
        target_path=str(root),
        detected_kind="harness_diagnostics",
        facets=facets,
        signatures=[make_signature("5part_4gate", root.name, {"score": score})],
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps({"parts": parts, "gates": gates}, sort_keys=True)),
    )
