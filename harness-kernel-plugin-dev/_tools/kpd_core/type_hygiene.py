"""Pure-stdlib AST auditor for Python boundary type annotations, Any leaks, and type suppressions."""

from __future__ import annotations

import ast
import io
from pathlib import Path
import re
import tokenize
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path

_BLIND_TYPE_IGNORE_RE = re.compile(r"#\s*type:\s*ignore\b(?!\s*\[[^\]]+\])")


def _decorator_name(dec: ast.expr) -> str:
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        return target.attr
    return ""


def _collect_typing_aliases(tree: ast.Module) -> tuple[set[str], set[str], set[str]]:
    """Return ``(typing_module_aliases, cast_names, any_names)`` imported from ``typing``."""
    mod_aliases: set[str] = {"typing"}
    cast_names: set[str] = set()
    any_names: set[str] = {"Any"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "typing":
                    mod_aliases.add(alias.asname or "typing")
        elif isinstance(node, ast.ImportFrom) and node.module == "typing":
            for alias in node.names:
                local = alias.asname or alias.name
                if alias.name == "cast":
                    cast_names.add(local)
                elif alias.name == "Any":
                    any_names.add(local)
    return mod_aliases, cast_names, any_names


def _contains_any_annotation(node: ast.expr | None, mod_aliases: set[str], any_names: set[str]) -> bool:
    if node is None:
        return False
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and sub.id in any_names:
            return True
        if isinstance(sub, ast.Attribute) and sub.attr == "Any":
            if isinstance(sub.value, ast.Name) and sub.value.id in mod_aliases:
                return True
    return False


def _is_typing_cast(node: ast.Call, mod_aliases: set[str], cast_names: set[str]) -> bool:
    func = node.func
    if isinstance(func, ast.Name) and func.id in cast_names:
        return True
    if isinstance(func, ast.Attribute) and func.attr == "cast":
        return isinstance(func.value, ast.Name) and func.value.id in mod_aliases
    return False


def _iter_target_functions(tree: ast.Module, *, include_private: bool) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef, bool]]:
    targets: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef, bool]] = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if include_private or not stmt.name.startswith("_"):
                targets.append((stmt.name, stmt, False))
        elif isinstance(stmt, ast.ClassDef):
            if not include_private and stmt.name.startswith("_"):
                continue
            for member in stmt.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if include_private or member.name == "__init__" or not member.name.startswith("_"):
                        targets.append((f"{stmt.name}.{member.name}", member, True))
    return targets


def _audit_function_signature(
    qualname: str,
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    is_method: bool,
    loc: str,
    mod_aliases: set[str],
    any_names: set[str],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    is_static = any(_decorator_name(d) == "staticmethod" for d in fn.decorator_list)
    positional = list(fn.args.posonlyargs) + list(fn.args.args)
    params: list[ast.arg] = []
    for idx, arg in enumerate(positional):
        if idx == 0 and is_method and not is_static and arg.arg in {"self", "cls"}:
            continue
        params.append(arg)
    params.extend(fn.args.kwonlyargs)
    if fn.args.vararg is not None:
        params.append(fn.args.vararg)
    if fn.args.kwarg is not None:
        params.append(fn.args.kwarg)

    for param in params:
        if param.annotation is None:
            findings.append({
                "rule_id": "KPD-TYPE-001",
                "symbol": qualname,
                "parameter": param.arg,
                "line": param.lineno,
                "location": loc,
                "message": f"`{qualname}` parameter `{param.arg}` is missing a type annotation.",
            })
        elif _contains_any_annotation(param.annotation, mod_aliases, any_names):
            findings.append({
                "rule_id": "KPD-TYPE-003",
                "symbol": qualname,
                "parameter": param.arg,
                "line": param.lineno,
                "location": loc,
                "message": f"`{qualname}` parameter `{param.arg}` leaks `Any` across a typed boundary.",
            })

    if fn.returns is None:
        findings.append({
            "rule_id": "KPD-TYPE-002",
            "symbol": qualname,
            "line": fn.lineno,
            "location": loc,
            "message": f"`{qualname}` is missing a return type annotation.",
        })
    elif _contains_any_annotation(fn.returns, mod_aliases, any_names):
        findings.append({
            "rule_id": "KPD-TYPE-003",
            "symbol": qualname,
            "line": fn.returns.lineno,
            "location": loc,
            "message": f"`{qualname}` return annotation leaks `Any` across a typed boundary.",
        })
    return findings


def _scan_blind_type_ignores(source_code: str, *, loc: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source_code).readline)
        for tok in tokens:
            if tok.type == tokenize.COMMENT and _BLIND_TYPE_IGNORE_RE.search(tok.string):
                findings.append({
                    "rule_id": "KPD-TYPE-005",
                    "line": tok.start[0],
                    "location": loc,
                    "message": "Blind `# type: ignore` without specific mypy/pyright `[error-code]`.",
                })
    except tokenize.TokenError:
        pass
    return findings


def audit_python_type_hygiene(
    source_code: str,
    *,
    include_private: bool = False,
    source_label: str = "<python>",
) -> dict[str, Any]:
    """Audit Python source AST for missing boundary annotations, Any leaks, casts, and blind ignores."""
    try:
        tree = ast.parse(source_code, filename=source_label)
    except SyntaxError as exc:
        raise TargetFailure(
            "malformed",
            f"Syntax error at line {exc.lineno}: {exc.msg}",
            operation="audit_python_type_hygiene",
            path=source_label,
        ) from exc

    loc = sanitize_path(source_label)
    mod_aliases, cast_names, any_names = _collect_typing_aliases(tree)
    targets = _iter_target_functions(tree, include_private=include_private)

    findings: list[dict[str, Any]] = []
    for qualname, fn, is_method in targets:
        findings.extend(
            _audit_function_signature(
                qualname,
                fn,
                is_method=is_method,
                loc=loc,
                mod_aliases=mod_aliases,
                any_names=any_names,
            )
        )

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_typing_cast(node, mod_aliases, cast_names):
            findings.append({
                "rule_id": "KPD-TYPE-004",
                "line": node.lineno,
                "location": loc,
                "message": "Unchecked `typing.cast()` bypasses static type verification; narrow explicitly instead.",
            })

    findings.extend(_scan_blind_type_ignores(source_code, loc=loc))
    findings.sort(key=lambda item: (int(item.get("line") or 0), str(item.get("rule_id") or "")))

    by_rule: dict[str, int] = {}
    for item in findings:
        rid = str(item["rule_id"])
        by_rule[rid] = by_rule.get(rid, 0) + 1

    data = {
        "compliant": len(findings) == 0,
        "include_private": include_private,
        "checked_function_count": len(targets),
        "finding_count": len(findings),
        "by_rule": by_rule,
        "findings": findings,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="python_type_hygiene",
        facets={
            "type_hygiene": make_facet(
                "type_hygiene",
                data,
                coverage=CoverageDeclaration.complete("dataclass"),
                item_count=len(targets) + len(findings),
            )
        },
        signatures=[
            make_signature(
                "type_hygiene",
                "compliant" if not findings else "findings",
                {"checked_functions": len(targets), "finding_count": len(findings)},
            )
        ],
        source_mode="static_analysis",
        sha256=sha256_hex(source_code),
    )


def audit_python_type_file(
    path: str | Path,
    *,
    include_private: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Bounded read wrapper around ``audit_python_type_hygiene``."""
    b = budgets or Budgets()
    return audit_python_type_hygiene(
        bounded_read_text(path, b.max_bytes, operation="audit_python_type_file"),
        include_private=include_private,
        source_label=str(path),
    )
