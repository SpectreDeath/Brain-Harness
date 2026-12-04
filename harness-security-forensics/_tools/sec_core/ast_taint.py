"""Pure-stdlib Python AST security taint & sink visitor (zero target code execution)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, redact_sensitive_text, sanitize_path


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parts: list[str] = [func.attr]
        cur = func.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


class _AstSecurityVisitor(ast.NodeVisitor):
    def __init__(self, target_label: str) -> None:
        self.target = target_label
        self.findings: list[dict[str, Any]] = []

    def _add(self, rule_id: str, severity: str, node: ast.AST, message: str) -> None:
        clean_msg, _ = redact_sensitive_text(message)
        self.findings.append({
            "rule_id": rule_id,
            "severity": severity,
            "location": self.target,
            "line": getattr(node, "lineno", 0),
            "col": getattr(node, "col_offset", 0),
            "message": clean_msg,
            "source": "ast_taint",
        })

    def visit_Call(self, node: ast.Call) -> None:
        cname = _call_name(node)
        if cname in ("eval", "exec", "compile"):
            self._add("SEC-AST-001", "high", node, f"Dynamic code execution sink `{cname}()` detected.")
        elif cname in ("os.system", "os.popen"):
            self._add("SEC-AST-002", "high", node, f"OS shell execution sink `{cname}()` detected.")
        elif cname.startswith("subprocess.") and cname.split(".")[-1] in ("run", "Popen", "call", "check_output", "check_call"):
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    self._add("SEC-AST-003", "high", node, f"`{cname}(..., shell=True)` permits shell injection.")
        elif cname in ("pickle.loads", "pickle.load", "marshal.loads", "marshal.load"):
            self._add("SEC-AST-004", "high", node, f"Unsafe binary deserialization sink `{cname}()` detected.")
        elif cname == "yaml.load":
            has_safe_loader = any(
                kw.arg == "Loader" and isinstance(kw.value, ast.Attribute) and kw.value.attr in ("SafeLoader", "CSafeLoader")
                for kw in node.keywords
            )
            if not has_safe_loader:
                self._add("SEC-AST-005", "high", node, "`yaml.load()` without SafeLoader allows arbitrary object instantiation.")
        elif cname.endswith(".execute") and node.args:
            arg0 = node.args[0]
            if isinstance(arg0, ast.JoinedStr) or (isinstance(arg0, ast.BinOp) and isinstance(arg0.op, (ast.Add, ast.Mod))):
                self._add("SEC-AST-006", "high", node, "SQL query built via string formatting/concatenation inside `.execute()`.")
        elif cname in ("xml.etree.ElementTree.fromstring", "ET.fromstring", "minidom.parseString"):
            self._add("SEC-AST-007", "medium", node, f"Stdlib XML parser `{cname}()` should be guarded against DOCTYPE/ENTITY expansion.")
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str) and len(node.value) >= 16:
            _, hits = redact_sensitive_text(node.value)
            if hits:
                self._add("SEC-AST-008", "high", node, f"Potential hardcoded credential literal matched rule(s): {hits}")
        self.generic_visit(node)


def scan_python_ast(source_code: str, *, source_label: str = "<python>") -> dict[str, Any]:
    """Statically parse and inspect Python source without importing or executing it."""
    try:
        tree = ast.parse(source_code, filename=source_label)
    except SyntaxError as exc:
        raise TargetFailure("malformed", f"Python syntax error at line {exc.lineno}: {exc.msg}", operation="scan_python_ast", path=source_label, format="python") from exc

    visitor = _AstSecurityVisitor(sanitize_path(source_label))
    visitor.visit(tree)

    sev_counts = {"high": 0, "medium": 0, "low": 0}
    for f in visitor.findings:
        sev_counts[f["severity"]] = sev_counts.get(f["severity"], 0) + 1

    facets = {
        "ast_taint_findings": make_facet(
            "ast_taint_findings",
            {
                "finding_count": len(visitor.findings),
                "severity_counts": sev_counts,
                "findings": visitor.findings,
            },
            coverage=CoverageDeclaration.complete("ast"),
            item_count=len(visitor.findings),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="python_ast",
        facets=facets,
        signatures=[make_signature("ast_taint", "clean" if not visitor.findings else "findings_detected", {"count": len(visitor.findings)})],
        source_mode="static_analysis",
        sha256=sha256_hex(source_code),
        size_bytes=len(source_code.encode("utf-8")),
    )


def scan_python_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    text = bounded_read_text(path, b.max_bytes, operation="scan_python_file")
    return scan_python_ast(text, source_label=str(path))
