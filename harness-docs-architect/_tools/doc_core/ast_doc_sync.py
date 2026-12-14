"""AST public-symbol extraction and markdown API doc synchronization check."""

from __future__ import annotations

import ast
from pathlib import Path
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_text, sanitize_path

_CODE_REF_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)(?:\([^)]*\))?`")
_HEADING_SYM_RE = re.compile(r"^#{1,6}\s+(?:`?([A-Za-z_][A-Za-z0-9_]*)`?)(?:\([^)]*\))?\s*$", re.MULTILINE)


def extract_public_symbols(py_source: str, *, source_label: str = "<source>") -> list[dict[str, Any]]:
    """Extract public classes, functions, and methods from Python source using stdlib ast."""
    try:
        tree = ast.parse(py_source)
    except SyntaxError as exc:
        raise TargetFailure("malformed", f"Python syntax error in {source_label}: {exc}", operation="extract_public_symbols", path=source_label) from exc

    symbols: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            args = [a.arg for a in node.args.args]
            symbols.append({
                "kind": "function",
                "name": node.name,
                "qualname": node.name,
                "args": args,
                "has_docstring": bool(ast.get_docstring(node)),
                "lineno": node.lineno,
            })
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            symbols.append({
                "kind": "class",
                "name": node.name,
                "qualname": node.name,
                "args": [],
                "has_docstring": bool(ast.get_docstring(node)),
                "lineno": node.lineno,
            })
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and not sub.name.startswith("_"):
                    args = [a.arg for a in sub.args.args if a.arg != "self"]
                    symbols.append({
                        "kind": "method",
                        "name": sub.name,
                        "qualname": f"{node.name}.{sub.name}",
                        "args": args,
                        "has_docstring": bool(ast.get_docstring(sub)),
                        "lineno": sub.lineno,
                    })
    return symbols


def extract_documented_symbols(markdown_text: str) -> set[str]:
    """Collect symbol names referenced in markdown headings or inline code spans."""
    found: set[str] = set()
    for match in _CODE_REF_RE.finditer(markdown_text):
        found.add(match.group(1))
    for match in _HEADING_SYM_RE.finditer(markdown_text):
        found.add(match.group(1))
    return found


def check_ast_doc_sync(
    python_paths: list[str | Path],
    doc_paths: list[str | Path],
    *,
    budgets: Budgets | None = None,
    source_label: str = "doc:ast_sync",
) -> dict[str, Any]:
    """Compare public AST symbols across Python modules against Markdown reference docs."""
    b = budgets or Budgets()
    if not python_paths:
        raise TargetFailure("selection", "At least one Python source file is required", operation="check_ast_doc_sync")

    all_symbols: list[dict[str, Any]] = []
    for p in python_paths[: b.max_files]:
        path_obj = Path(p)
        src = bounded_read_text(path_obj, b.max_bytes, operation="ast_read")
        for sym in extract_public_symbols(src, source_label=str(path_obj)):
            all_symbols.append({**sym, "file": sanitize_path(path_obj)})

    doc_refs: set[str] = set()
    for dp in doc_paths[: b.max_files]:
        doc_txt = bounded_read_text(dp, b.max_bytes, operation="doc_read")
        doc_refs |= extract_documented_symbols(doc_txt)

    public_names = {s["name"] for s in all_symbols}
    documented = sorted(public_names & doc_refs)
    undocumented = sorted(public_names - doc_refs)
    missing_docstrings = sorted({s["qualname"] for s in all_symbols if not s["has_docstring"]})
    # Stale candidates: PascalCase or snake_case names explicitly declared as headings but absent from AST
    heading_refs: set[str] = set()
    for dp in doc_paths[: b.max_files]:
        heading_refs |= {m.group(1) for m in _HEADING_SYM_RE.finditer(bounded_read_text(dp, b.max_bytes, operation="doc_heading_read"))}
    stale_doc_symbols = sorted(name for name in heading_refs if name not in public_names and not name.isupper())

    sync_ratio = round(len(documented) / len(public_names), 4) if public_names else 1.0
    compliant = len(undocumented) == 0 and len(stale_doc_symbols) == 0
    findings = _build_ranked_drift_findings(all_symbols, doc_paths[: b.max_files], b, public_names)

    data = {
        "module_count": len(python_paths[: b.max_files]),
        "doc_count": len(doc_paths[: b.max_files]),
        "symbol_count": len(public_names),
        "documented_count": len(documented),
        "undocumented_symbols": undocumented,
        "stale_doc_symbols": stale_doc_symbols,
        "missing_docstring_symbols": missing_docstrings,
        "sync_ratio": sync_ratio,
        "compliant": compliant,
        "ranked_findings": findings,
    }
    truncated = len(python_paths) > b.max_files or len(doc_paths) > b.max_files
    cov = CoverageDeclaration(scope="ast_doc_sync", status="partial" if truncated else "complete", truncated=truncated, omitted_count=max(0, len(python_paths) - b.max_files))
    sigs = [make_signature("ast_sync", f"sync_ratio={sync_ratio}", {"compliant": compliant})]
    return make_envelope(
        target_path=source_label,
        detected_kind="ast_doc_sync_report",
        facets={"ast_doc_sync": make_facet("ast_doc_sync", data, coverage=cov, item_count=len(public_names))},
        signatures=sigs,
        sha256=sha256_hex(f"{source_label}:{len(public_names)}:{sync_ratio}"),
    )


def _build_ranked_drift_findings(
    all_symbols: list[dict[str, Any]],
    doc_paths: list[str | Path],
    budgets: Budgets,
    public_names: set[str],
) -> list[dict[str, Any]]:
    doc_refs: set[str] = set()
    heading_locations: dict[str, list[dict[str, Any]]] = {}
    for dp in doc_paths:
        doc_txt = bounded_read_text(dp, budgets.max_bytes, operation="doc_drift_read")
        doc_refs |= extract_documented_symbols(doc_txt)
        clean_dp = sanitize_path(dp)
        for line_no, line in enumerate(doc_txt.splitlines(), start=1):
            m = _HEADING_SYM_RE.match(line)
            if m:
                sym = m.group(1)
                if sym not in public_names and not sym.isupper():
                    heading_locations.setdefault(sym, []).append({"file": clean_dp, "line": line_no})

    findings: list[dict[str, Any]] = []
    for sym in all_symbols:
        name = sym["name"]
        if name not in doc_refs:
            ev_count = 2 if not sym["has_docstring"] else 1
            findings.append(
                {
                    "finding_kind": "undocumented_public_symbol",
                    "severity": "high",
                    "severity_rank": 0,
                    "symbol": sym["qualname"],
                    "file": sym["file"],
                    "line": sym["lineno"],
                    "evidence_count": ev_count,
                    "evidence": [f"{sym['file']}:{sym['lineno']} ({sym['kind']} {sym['qualname']})"],
                    "recommendation": f"Document public symbol {sym['qualname']!r} declared at {sym['file']}:{sym['lineno']}.",
                }
            )
        elif not sym["has_docstring"]:
            findings.append(
                {
                    "finding_kind": "missing_docstring",
                    "severity": "low",
                    "severity_rank": 2,
                    "symbol": sym["qualname"],
                    "file": sym["file"],
                    "line": sym["lineno"],
                    "evidence_count": 1,
                    "evidence": [f"{sym['file']}:{sym['lineno']} lacks docstring"],
                    "recommendation": f"Add concise docstring to {sym['qualname']!r} at {sym['file']}:{sym['lineno']}.",
                }
            )

    for stale_sym, locs in heading_locations.items():
        findings.append(
            {
                "finding_kind": "stale_doc_heading",
                "severity": "medium",
                "severity_rank": 1,
                "symbol": stale_sym,
                "file": locs[0]["file"],
                "line": locs[0]["line"],
                "evidence_count": len(locs),
                "evidence": [f"{loc['file']}:{loc['line']}" for loc in locs],
                "recommendation": f"Remove or update stale doc heading {stale_sym!r} absent from AST.",
            }
        )

    findings.sort(key=lambda f: (f["severity_rank"], -f["evidence_count"], f["symbol"], f["file"], f["line"]))
    return findings


def ranked_drift_findings(
    python_paths: list[str | Path],
    doc_paths: list[str | Path],
    *,
    budgets: Budgets | None = None,
    source_label: str = "<ranked_drift>",
) -> dict[str, Any]:
    """Return priority- & evidence-ranked AST-vs-doc drift findings without truncation caps."""
    b = budgets or Budgets()
    if not python_paths:
        raise TargetFailure("selection", "At least one Python file is required", operation="ranked_drift_findings")
    if not doc_paths:
        raise TargetFailure("selection", "At least one doc file is required", operation="ranked_drift_findings")

    all_symbols: list[dict[str, Any]] = []
    for p in python_paths[: b.max_files]:
        path_obj = Path(p)
        src = bounded_read_text(path_obj, b.max_bytes, operation="ast_read")
        for sym in extract_public_symbols(src, source_label=str(path_obj)):
            all_symbols.append({**sym, "file": sanitize_path(path_obj)})

    public_names = {s["name"] for s in all_symbols}
    findings = _build_ranked_drift_findings(all_symbols, list(doc_paths[: b.max_files]), b, public_names)
    data = {
        "finding_count": len(findings),
        "high_count": sum(1 for f in findings if f["severity"] == "high"),
        "medium_count": sum(1 for f in findings if f["severity"] == "medium"),
        "low_count": sum(1 for f in findings if f["severity"] == "low"),
        "findings": findings,
    }
    truncated = len(python_paths) > b.max_files or len(doc_paths) > b.max_files
    cov = CoverageDeclaration(scope="ast_doc_sync", status="partial" if truncated else "complete", truncated=truncated, omitted_count=max(0, len(python_paths) - b.max_files))
    return make_envelope(
        target_path=source_label,
        detected_kind="ranked_drift_findings",
        facets={"ranked_drift": make_facet("ranked_drift", data, coverage=cov, item_count=len(findings))},
        signatures=[make_signature("ranked_drift", f"findings={len(findings)}", {"high": data["high_count"], "medium": data["medium_count"]})],
        sha256=sha256_hex(f"{source_label}:{len(findings)}"),
    )
