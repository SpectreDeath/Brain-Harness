"""AST auditor for Rule 12 slotted/frozen dataclasses, Rule 57 imports & Rule 50 path hygiene."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path


def _is_dataclass_decorator(dec: ast.expr) -> tuple[bool, bool, bool]:
    """Return ``(is_dataclass, has_slots, has_frozen)``."""
    name = ""
    keywords: list[ast.keyword] = []
    if isinstance(dec, ast.Name):
        name = dec.id
    elif isinstance(dec, ast.Attribute):
        name = dec.attr
    elif isinstance(dec, ast.Call):
        if isinstance(dec.func, ast.Name):
            name = dec.func.id
        elif isinstance(dec.func, ast.Attribute):
            name = dec.func.attr
        keywords = dec.keywords
    if name != "dataclass":
        return False, False, False
    has_slots = any(kw.arg == "slots" and isinstance(kw.value, ast.Constant) and kw.value.value is True for kw in keywords)
    has_frozen = any(kw.arg == "frozen" and isinstance(kw.value, ast.Constant) and kw.value.value is True for kw in keywords)
    return True, has_slots, has_frozen


def audit_python_architecture(source_code: str, *, source_label: str = "<python>") -> dict[str, Any]:
    """Audit Python source AST for Rule 12 (slots/frozen dataclasses) and wildcard imports."""
    try:
        tree = ast.parse(source_code, filename=source_label)
    except SyntaxError as exc:
        raise TargetFailure("malformed", f"Syntax error at line {exc.lineno}: {exc.msg}", operation="audit_python_architecture", path=source_label) from exc

    dataclasses_found: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    loc = sanitize_path(source_label)

    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                is_dc, has_slots, has_frozen = _is_dataclass_decorator(dec)
                if is_dc:
                    has_post_init = any(
                        isinstance(b, ast.FunctionDef) and b.name == "__post_init__"
                        for b in node.body
                    )
                    dataclasses_found.append({
                        "class": node.name,
                        "line": node.lineno,
                        "slots": has_slots,
                        "frozen": has_frozen,
                        "has_post_init": has_post_init,
                    })
                    if not has_slots:
                        violations.append({"rule_id": "RULE12-SLOTS", "line": node.lineno, "location": loc, "message": f"Dataclass `{node.name}` missing `slots=True`."})
                    if not has_frozen:
                        violations.append({"rule_id": "RULE12-FROZEN", "line": node.lineno, "location": loc, "message": f"Dataclass `{node.name}` missing `frozen=True`."})
        elif isinstance(node, ast.ImportFrom):
            if any(alias.name == "*" for alias in node.names):
                violations.append({"rule_id": "RULE57-WILDCARD", "line": node.lineno, "location": loc, "message": f"Wildcard import `from {node.module} import *` violates qualified-import invariant."})

    facets = {
        "dataclass_audit": make_facet(
            "dataclass_audit",
            {
                "compliant": len(violations) == 0,
                "dataclass_count": len(dataclasses_found),
                "dataclasses": dataclasses_found,
                "violation_count": len(violations),
                "violations": violations,
            },
            coverage=CoverageDeclaration.complete("dataclass"),
            item_count=len(dataclasses_found) + len(violations),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="python_architecture",
        facets=facets,
        signatures=[make_signature("rule12_audit", "compliant" if not violations else "violations", {"dataclasses": len(dataclasses_found)})],
        source_mode="static_analysis",
        sha256=sha256_hex(source_code),
    )


def audit_python_arch_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    return audit_python_architecture(bounded_read_text(path, b.max_bytes, operation="audit_python_arch_file"), source_label=str(path))
