"""Zero-execution Python AST operational resilience & cascading-failure auditor (stdlib only)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path

_HTTP_MODULES = frozenset({"requests", "httpx"})
_HTTP_METHODS = frozenset({"get", "post", "put", "delete", "patch", "head", "request", "options"})
_HTTP_CLIENT_CTORS = frozenset({"Client", "AsyncClient", "Session"})
_MUTATING_METHODS = frozenset({"post", "put", "patch"})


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


def _has_kw(node: ast.Call, name: str) -> bool:
    return any(kw.arg == name for kw in node.keywords)


class _AstResilienceVisitor(ast.NodeVisitor):
    def __init__(self, target_label: str) -> None:
        self.target = target_label
        self.findings: list[dict[str, Any]] = []
        self._loop_depth = 0
        self._loop_has_http: list[bool] = []
        self._loop_has_mutating_http: list[bool] = []
        self._loop_sleeps: list[ast.Call] = []

    def _add(self, rule_id: str, severity: str, node: ast.AST, message: str) -> None:
        self.findings.append({
            "rule_id": rule_id,
            "severity": severity,
            "location": self.target,
            "line": getattr(node, "lineno", 0),
            "col": getattr(node, "col_offset", 0),
            "message": message,
            "source": "ast_resilience",
        })

    def _inspect_loop(self, node: ast.For | ast.AsyncFor | ast.While) -> None:
        self._loop_depth += 1
        prev_http = list(self._loop_has_http)
        prev_mut = list(self._loop_has_mutating_http)
        prev_sleeps = list(self._loop_sleeps)
        self._loop_has_http = []
        self._loop_has_mutating_http = []
        self._loop_sleeps = []

        self.generic_visit(node)

        has_http = any(self._loop_has_http)
        has_mut = any(self._loop_has_mutating_http)
        loop_src = ast.unparse(node) if hasattr(ast, "unparse") else ""
        has_backoff = any(op in loop_src for op in ("**", "<<", "backoff")) or bool(re_sleep_mul(loop_src))
        has_jitter = any(tok in loop_src.lower() for tok in ("random", "uniform", "randint", "jitter"))

        if has_http and self._loop_sleeps and not (has_backoff and has_jitter):
            for sleep_node in self._loop_sleeps:
                self._add(
                    "SEC-REL-002",
                    "medium",
                    sleep_node,
                    "Retry loop sleeps without exponential backoff + jitter; risks coordinated retry storm under outages.",
                )
        if has_mut and "idempoten" not in loop_src.lower():
            self._add(
                "SEC-REL-003",
                "medium",
                node,
                "Retry loop performs HTTP state-mutating request without an explicit idempotency key/header.",
            )

        self._loop_depth -= 1
        self._loop_has_http = prev_http + ([True] if has_http else [])
        self._loop_has_mutating_http = prev_mut + ([True] if has_mut else [])
        self._loop_sleeps = prev_sleeps

    def visit_For(self, node: ast.For) -> None:
        self._inspect_loop(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._inspect_loop(node)

    def visit_While(self, node: ast.While) -> None:
        self._inspect_loop(node)

    def visit_Call(self, node: ast.Call) -> None:
        cname = _call_name(node)
        parts = cname.split(".")

        is_http_req = (
            (len(parts) == 2 and parts[0] in _HTTP_MODULES and parts[1] in _HTTP_METHODS)
            or cname in ("urllib.request.urlopen", "urlopen")
        )
        is_client_ctor = len(parts) == 2 and parts[0] in _HTTP_MODULES and parts[1] in _HTTP_CLIENT_CTORS

        if (is_http_req or is_client_ctor) and not _has_kw(node, "timeout"):
            self._add(
                "SEC-REL-001",
                "high",
                node,
                f"Blocking call `{cname}()` omits `timeout=`; a stalled downstream can exhaust all worker slots (cascading failure).",
            )

        if self._loop_depth > 0:
            if is_http_req or (len(parts) == 2 and parts[1] in _HTTP_METHODS and parts[0] in ("session", "client", "resp")):
                self._loop_has_http.append(True)
                if parts[-1] in _MUTATING_METHODS:
                    self._loop_has_mutating_http.append(True)
            if cname in ("time.sleep", "asyncio.sleep", "sleep"):
                self._loop_sleeps.append(node)

        self.generic_visit(node)


def re_sleep_mul(src: str) -> bool:
    for line in src.splitlines():
        if "sleep(" in line and "*" in line:
            return True
    return False


def scan_python_resilience(source_code: str, *, source_label: str = "<python>") -> dict[str, Any]:
    """Audit Python source passively for missing HTTP timeouts, un-jittered retry loops & non-idempotent retries."""
    try:
        tree = ast.parse(source_code, filename=source_label)
    except SyntaxError as exc:
        raise TargetFailure("malformed", f"Python syntax error at line {exc.lineno}: {exc.msg}", operation="scan_python_resilience", path=source_label, format="python") from exc

    visitor = _AstResilienceVisitor(sanitize_path(source_label))
    visitor.visit(tree)

    sev_counts = {"high": 0, "medium": 0, "low": 0}
    for f in visitor.findings:
        sev_counts[f["severity"]] = sev_counts.get(f["severity"], 0) + 1

    facets = {
        "resilience_findings": make_facet(
            "resilience_findings",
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
        detected_kind="python_resilience_ast",
        facets=facets,
        signatures=[make_signature("ast_resilience", "clean" if not visitor.findings else "findings_detected", {"count": len(visitor.findings)})],
        source_mode="static_analysis",
        sha256=sha256_hex(source_code),
        size_bytes=len(source_code.encode("utf-8")),
    )


def scan_python_resilience_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    text = bounded_read_text(path, b.max_bytes, operation="scan_python_resilience_file")
    return scan_python_resilience(text, source_label=str(path))
